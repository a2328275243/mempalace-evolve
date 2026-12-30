"""Offline snapshots of the live library. The service closes all handles first."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import stat
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from mempalace_evolve.desktop import DesktopError

_FORMAT = "mempalace-library-v1"
_DB = {"knowledge_graph.sqlite3", "library.sqlite3", "palace/chroma.sqlite3"}
_CONFIG = {".mempalace_manifest.json", "adaptive_baselines.json", "mempalace.yaml", "mempal.yaml"}
_INDEX = re.compile(
    r"palace/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}/"
    r"(?:data_level0\.bin|length\.bin|header\.bin|link_lists\.bin|index_metadata\.pickle)"
)
_MANIFEST = "snapshot.json"
_CHUNK = 1024 * 1024


_PRIVATE_GRAPH = re.compile(r"project-graph-[a-f0-9]{64}\.sqlite3")


def _database(name):
    return name in _DB or bool(_PRIVATE_GRAPH.fullmatch(name))


def _managed(name: str) -> bool:
    # Do not unpack arbitrary paths, absolute names, symlinks or other user files.
    return _database(name) or name in _CONFIG or bool(_INDEX.fullmatch(name))


def _checked(root: Path, name: str) -> Path:
    path = root / name
    for part in (path, *path.parents):
        if part == root:
            break
        if part.is_symlink() or (part.exists() and part.resolve() != part):
            raise DesktopError("数据目录中含有链接，已取消操作。")
    if path.exists() and not path.is_file():
        raise DesktopError("数据文件路径已被其他目录占用。")
    return path


def _files(root: Path, *, sidecars=False):
    graphs = {
        p.name for p in root.glob("project-graph-*.sqlite3") if _PRIVATE_GRAPH.fullmatch(p.name)
    }
    for name in sorted(_DB | _CONFIG | graphs):
        path = _checked(root, name)
        if path.is_file():
            yield name
        if sidecars and _database(name):
            for suffix in ("-wal", "-shm", "-journal"):
                if _checked(root, name + suffix).is_file():
                    yield name + suffix
    if (root / "palace").is_dir():
        for path in sorted((root / "palace").glob("*/*")):
            name = path.relative_to(root).as_posix()
            if _INDEX.fullmatch(name) and _checked(root, name).is_file():
                yield name


def _transfer(source, destination):
    digest = hashlib.sha256()
    while chunk := source.read(_CHUNK):
        destination.write(chunk)
        digest.update(chunk)
    return digest.hexdigest()


def _embedding():
    from mempalace_evolve.core.embeddings import get_ef_status

    return "hash" if get_ef_status()["fallback"] else "minilm-l6-v2"


def _snapshot(root: Path, target: Path) -> None:
    if not (root / "palace/chroma.sqlite3").is_file():
        raise DesktopError("没有找到向量数据库，未生成备份。")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".mpe-backup-") as scratch:
        temp = Path(scratch)
        archive = temp / "library.zip"
        hashes = {}
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=4) as z:
            for name in _files(root):
                src = root / name
                if _database(name):
                    # SQLite backup includes committed WAL pages but no transient lock files.
                    out = temp / src.name
                    with (
                        closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as raw,
                        closing(sqlite3.connect(out)) as snap,
                    ):
                        raw.backup(snap)
                    src = out
                with src.open("rb") as inp, z.open(name, "w", force_zip64=True) as member:
                    hashes[name] = _transfer(inp, member)
            manifest = {"format": _FORMAT, "embedding": _embedding(), "files": hashes}
            z.writestr(_MANIFEST, json.dumps(manifest, sort_keys=True))
        archive.replace(target)


def _verify_and_unpack(path: Path, stage: Path) -> None:
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        if (
            len(names) != len(set(names))
            or _MANIFEST not in names
            or z.getinfo(_MANIFEST).file_size > 8 * 1024 * 1024
            or "palace/chroma.sqlite3" not in names
            or any(n != _MANIFEST and not _managed(n) for n in names)
        ):
            raise DesktopError("备份结构无效或包含不支持的文件。")
        meta = json.loads(z.read(_MANIFEST))
        if (
            not isinstance(meta, dict)
            or meta.get("format") != _FORMAT
            or not isinstance(meta.get("files"), dict)
            or set(meta["files"]) != set(names) - {_MANIFEST}
        ):
            raise DesktopError("备份清单无效，无法恢复。")
        if meta.get("embedding") != _embedding():
            raise DesktopError("备份使用了不同的向量模型，请切换到原模型后再恢复。")
        size = sum(info.file_size for info in z.infolist())
        if size > shutil.disk_usage(stage).free:
            raise DesktopError("本机可用空间不足，无法解开备份。")
        for name, expected in meta["files"].items():
            if stat.S_ISLNK(z.getinfo(name).external_attr >> 16):
                raise DesktopError("不允许恢复含链接的备份。")
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(name) as member, target.open("xb") as out:
                if _transfer(member, out) != expected:
                    raise DesktopError("备份文件校验失败，当前数据未更改。")
            if _database(name):
                with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)) as db:
                    if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                        raise DesktopError("备份中的数据库不完整。")
                    table = (
                        "collections"
                        if name == "palace/chroma.sqlite3"
                        else "triples"
                        if name == "knowledge_graph.sqlite3" or _PRIVATE_GRAPH.fullmatch(name)
                        else None
                    )
                    if (
                        table
                        and not db.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
                        ).fetchone()
                    ):
                        raise DesktopError("备份中的数据库类型无效。")


def _probe(root: Path):
    from mempalace_evolve.core.chroma_helper import close_client, get_collection

    path = str(root / "palace")
    try:
        collection = get_collection(path, create=False)
        if collection is None:
            raise DesktopError("未找到可用的向量集合。")
        collection.count()
        collection.get(limit=1, include=["metadatas"])
    finally:
        close_client(path)


def _swap(root: Path, stage: Path, old: Path) -> None:
    """Move only named library files, preserving unrelated files under the root."""
    originals = list(_files(root, sidecars=True))
    incoming = list(_files(stage, sidecars=True))
    for name in incoming:
        _checked(root, name)
    moved, installed = [], []
    try:
        for name in originals:
            (old / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).replace(old / name)
            moved.append(name)
        for name in incoming:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (stage / name).replace(root / name)
            installed.append(name)
        _probe(root)
    except Exception:
        for name in reversed(installed):
            (root / name).replace(stage / name)
        for name in moved:
            (old / name).replace(root / name)
        raise


def _path(path) -> Path:
    if (
        not isinstance(path, str)
        or not Path(path).is_absolute()
        or Path(path).suffix.lower() != ".zip"
    ):
        raise DesktopError("请选择完整备份的 ZIP 文件。")
    return Path(path)


def backup_full(root: Path, path: str) -> dict:
    """Export all wings, index files, graph, local history and service data."""
    target = _path(path)
    try:
        _snapshot(root, target)
    except (OSError, sqlite3.Error, zipfile.BadZipFile, RuntimeError) as e:
        raise DesktopError("无法备份，请检查剩余空间、文件占用和保存位置。") from e
    return {"message": f"完整备份已保存到 {target}", "path": str(target)}


def restore_full(root: Path, path: str) -> dict:
    """Validate first, then retain a pre-restore archive and replace managed files."""
    source = _path(path)
    if not source.is_file():
        raise DesktopError("找不到完整备份文件。")
    recovery = root / "Backups"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safety = recovery / f"恢复前-{stamp}-{uuid4().hex[:6]}.zip"
    try:
        with tempfile.TemporaryDirectory(dir=root, prefix=".mpe-restore-") as scratch:
            stage = Path(scratch) / "incoming"
            stage.mkdir()
            _verify_and_unpack(source, stage)
            _probe(stage)
            # Any open pre-restore edit must refetch the restored handoff.
            library = stage / "library.sqlite3"
            if library.is_file():
                with closing(sqlite3.connect(library)) as db:
                    if db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='checkpoints'"
                    ).fetchone():
                        db.execute("UPDATE checkpoints SET revision=lower(hex(randomblob(16)))")
                        db.commit()
            _snapshot(root, safety)
            _swap(root, stage, Path(scratch) / "previous")
            # Never transport derived vector data across a library restore.
            from mempalace_evolve.core.vector_cache import VectorCache

            VectorCache(root, enabled=True).clear()
    except (sqlite3.Error, OSError, zipfile.BadZipFile, ValueError, RuntimeError, KeyError) as e:
        if safety.is_file():
            raise DesktopError(f"恢复失败，恢复前备份位于 {safety}") from e
        raise DesktopError("无法读取完整备份，请确认 ZIP 完好、空间足够且文件未被占用。") from e
    return {
        "message": f"已恢复全部分组和知识图谱。恢复前备份位于 {safety}",
        "safety_path": str(safety),
    }
