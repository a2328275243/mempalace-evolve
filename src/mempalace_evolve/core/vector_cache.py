"""Per-library persistent document-vector cache. Chroma remains authoritative."""

from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import stat
from collections.abc import Iterable, Mapping
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

Key = tuple[str, str, bytes]
_LOG = logging.getLogger("mempalace.vector_cache")
_APP_ID = 0x4D504543  # MPEC
_SCHEMA = 1
_BLOCK = 400  # below SQLite's historical variable limit
_MAX_BYTES = 384 * 1024 * 1024
_MAX_DIM = 8192


def _digest(text: str) -> bytes:
    return hashlib.sha256(text.encode("utf-8")).digest()


def _signature(key: Key) -> bytes:
    model, note_id, content_digest = key
    return hashlib.sha256(_digest(model) + _digest(note_id) + content_digest).digest()


def _payload(signature: bytes, raw: bytes) -> bytes:
    return hashlib.sha256(signature + raw).digest() + raw


class VectorCache:
    """Disposable cache for one library. Reads never discover or authorize records.

    Keys consist of the versioned encoder name, record ID and SHA-256 of a chunk.
    Only digests and little-endian float32 document embeddings reach the cache file.
    Each call owns its SQLite connection so processes can share this cache safely.
    """

    def __init__(
        self, root: Path | str | None, *, enabled: bool | None = None, max_entries: int = 100_000
    ):
        if enabled is None:
            enabled = os.getenv("MEMPALACE_VECTOR_CACHE", "on").strip().lower() not in {
                "0",
                "off",
                "false",
                "no",
                "disabled",
            }
        self._has_root = bool(root)
        self.enabled = bool(enabled and self._has_root and max_entries > 0)
        self.path = Path(root or ".") / "vector-cache.sqlite3"
        self.max_entries = max_entries

    @contextmanager
    def _db(self, *, create=False):
        # Do not follow a link to another library or overwrite an unrelated file.
        path = self.path
        for suffix in ("", "-wal", "-shm", "-journal"):
            candidate = path.with_name(path.name + suffix)
            # A sibling SQLite transaction can remove its journal at any time.
            # Test one metadata snapshot, not a sequence of path predicates.
            try:
                info = candidate.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                raise OSError("Unexpected cache path")
        if create:
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)

        uri = path.absolute().as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, timeout=0.5, uri=True)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA temp_store=MEMORY")
            if create:
                db.execute("PRAGMA page_size=8192")
                page_size = db.execute("PRAGMA page_size").fetchone()[0]
                db.execute(f"PRAGMA max_page_count={_MAX_BYTES // page_size}")
                db.execute("PRAGMA synchronous=NORMAL")
                db.execute("BEGIN IMMEDIATE")
            identity = db.execute("PRAGMA application_id").fetchone()[0]
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if (
                create
                and identity == version == 0
                and not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            ):
                db.execute(f"PRAGMA application_id={_APP_ID}")
                db.execute(f"PRAGMA user_version={_SCHEMA}")
                db.execute(
                    "CREATE TABLE vectors(signature BLOB UNIQUE NOT NULL,"
                    " note BLOB NOT NULL, payload BLOB NOT NULL)"
                )
                db.execute("CREATE INDEX note_lookup ON vectors(note)")
            elif identity != _APP_ID or version != _SCHEMA:
                raise sqlite3.DatabaseError("Unsupported vector cache")
            yield db

    def lookup(self, keys: Iterable[Key], dimension: int) -> dict[Key, np.ndarray]:
        """Read only requested, dimension-checked, intact vectors. Failures are misses."""
        if not self.enabled or not 0 < dimension <= _MAX_DIM:
            return {}
        import numpy as np

        wanted = {_signature(k): k for k in keys}
        signatures = list(wanted)
        hits = {}
        try:
            if not self.path.is_file():
                return hits
            with self._db() as db:
                for pos in range(0, len(wanted), _BLOCK):
                    chunk = signatures[pos : pos + _BLOCK]
                    marks = ",".join("?" for _ in chunk)
                    sql = f"SELECT signature,payload FROM vectors WHERE signature IN ({marks})"
                    for sig, payload in db.execute(sql, chunk):
                        if not isinstance(payload, bytes) or len(payload) != 32 + 4 * dimension:
                            continue
                        if payload[:32] != hashlib.sha256(sig + payload[32:]).digest():
                            continue
                        vec = np.frombuffer(payload, dtype="<f4", offset=32)
                        if np.isfinite(vec).all():
                            hits[wanted[sig]] = vec.astype(np.float32, copy=True)
        except (sqlite3.Error, OSError) as exc:
            _LOG.debug("Vector cache read skipped (%s)", type(exc).__name__)
        return hits

    def put(self, entries: Mapping[Key, np.ndarray]) -> None:
        """Store a batch atomically, evicting the oldest insertions above capacity."""
        if not self.enabled or not entries:
            return
        import numpy as np

        def rows():
            for key, value in entries.items():
                vector = np.asarray(value, dtype="<f4")
                if (
                    vector.ndim != 1
                    or not 0 < vector.size <= _MAX_DIM
                    or not np.isfinite(vector).all()
                ):
                    continue
                sig = _signature(key)
                yield sig, _digest(key[1]), _payload(sig, vector.tobytes())

        try:
            with self._db(create=True) as db:
                db.executemany(
                    "INSERT OR REPLACE INTO vectors(signature,note,payload) VALUES(?,?,?)", rows()
                )
                count = db.execute("SELECT COUNT(*) FROM vectors").fetchone()[0]
                if count > self.max_entries:
                    db.execute(
                        "DELETE FROM vectors WHERE rowid IN (SELECT rowid FROM vectors "
                        "ORDER BY rowid LIMIT ?)",
                        (count - self.max_entries,),
                    )
        except (sqlite3.Error, OSError) as exc:
            _LOG.debug("Vector cache write skipped (%s)", type(exc).__name__)

    def _retire(self, ids: Iterable[str], *, keep=False) -> int:
        if not self.enabled or ids is None:
            return 0
        try:
            if not self.path.is_file():
                return 0
            with self._db() as db:
                if isinstance(ids, str):
                    ids = (ids,)
                db.execute("CREATE TEMP TABLE selected(note BLOB PRIMARY KEY) WITHOUT ROWID")
                db.executemany(
                    "INSERT OR IGNORE INTO selected VALUES(?)", ((_digest(i),) for i in ids)
                )
                operator = "NOT IN" if keep else "IN"
                return db.execute(
                    f"DELETE FROM vectors WHERE note {operator} (SELECT note FROM selected)"
                ).rowcount
        except (sqlite3.Error, OSError) as exc:
            _LOG.debug("Vector cache eviction skipped (%s)", type(exc).__name__)
            return 0

    def invalidate(self, ids: Iterable[str]) -> int:
        """Evict every model and chunk belonging to these record IDs."""
        return self._retire(ids)

    def prune(self, live_ids: Iterable[str]) -> int:
        """Evict unknown IDs. Pass a full library inventory, never a filtered wing."""
        return self._retire(live_ids, keep=True)

    def clear(self, *, strict: bool = False) -> int:
        """Explicitly clear old vectors even when automatic caching is disabled."""
        if not self._has_root:
            return 0
        try:
            if not self.path.exists() and not self.path.is_symlink():
                return 0
            with self._db() as db:
                removed = db.execute("DELETE FROM vectors").rowcount
                db.commit()
                # Logical deletion is already committed. Reclaim disk space when possible.
                try:
                    db.execute("VACUUM")
                except sqlite3.Error as exc:
                    _LOG.debug("Vector cache compaction skipped (%s)", type(exc).__name__)
                return removed
        except (sqlite3.Error, OSError) as exc:
            if strict:
                raise ValueError("清理失败，请确认缓存文件可写且未被占用，检查后再试。") from None
            _LOG.debug("Vector cache clear skipped (%s)", type(exc).__name__)
            return 0
