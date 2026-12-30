"""On-demand per-user owner for a local palace. JSON-only IPC, no TCP listener."""

from __future__ import annotations

import hashlib
import json
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener, wait
from pathlib import Path

from mempalace_evolve.desktop import DesktopError, DesktopStore
from mempalace_evolve.sdk import MemPalace

# Only methods used by the adapters are callable via the SDK proxy.
_METHODS = frozenset(
    "remember recall revise context_for forget batch_remember batch_recall batch_forget recall_stream "
    "query_entity query_entity_v2 query_path add_fact get_due_for_review mark_reviewed "
    "snooze_memory score_memories top_memories find_similar purge_expired "
    "compress_old_memories consolidate count_memories list_rooms count_triples "
    "evolve digest export preview_context resume_project save_checkpoint review_queue "
    "resolve_conflict version_history restore_version memory_info feedback".split()
)
_MAX_MESSAGE = 64 * 1024 * 1024
_READY = b"mempalace/1"
_WINDOWS = os.name == "nt"


def _runtime(root: Path) -> Path:
    # Never save credentials, socket names or process locks in a backup.
    name = hashlib.sha256(os.fsencode(os.path.normcase(root))).hexdigest()[:24]
    if _WINDOWS:
        home = Path(os.environ.get("LOCALAPPDATA") or Path.home())
        base = home / "MemPalace Evolve" / "IPC"
    else:
        # Keep paths short for macOS AF_UNIX. Refuse a pre-existing foreign directory.
        base = Path("/tmp") / f"mempalace-{os.getuid()}"
    for directory in (base, base / name):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = directory.stat()
        if directory.is_symlink() or (
            not _WINDOWS and (info.st_uid != os.getuid() or info.st_mode & 0o077)
        ):
            raise DesktopError("本地服务运行目录权限异常。")
    return base / name


@contextmanager
def _owner(folder: Path):
    """One OS-held lock per user and canonical data directory, released on crash."""
    with (folder / "owner.lock").open("a+b") as f:
        try:
            if _WINDOWS:
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
        else:
            yield True


def _encode(obj):
    raw = json.dumps(obj, ensure_ascii=False, allow_nan=False, default=str).encode("utf-8")
    if len(raw) > _MAX_MESSAGE:
        raise DesktopError("单次请求或结果过大，请分批操作。")
    return raw


def _spawn(root: Path):
    env = os.environ.copy()
    env["MEMPALACE_ROOT"] = env["MEMPALACE_PATH"] = str(root)
    # Global helpers in the SDK must not write outside this library.
    env["MEMPALACE_ADAPTIVE_BASELINES_PATH"] = str(root / "adaptive_baselines.json")
    return subprocess.Popen(
        [sys.executable, "-B", "-X", "utf8", "-m", "mempalace_evolve.local_service"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
        close_fds=True,
        start_new_session=not _WINDOWS,
        creationflags=subprocess.CREATE_NO_WINDOW if _WINDOWS else 0,
    )


class DesktopClient:
    """A persistent connection to the single writer, shared by one adapter process."""

    def __init__(self, palace_path=None, wing=None):
        path = palace_path or os.getenv("MEMPALACE_PATH") or os.getenv("MEMPALACE_ROOT")
        self.path = Path(path or Path.home() / ".mempalace").expanduser().resolve()
        self.wing = wing or os.getenv("MEMPALACE_WING") or "global"
        self._lock = threading.Lock()
        self._connection = None
        self._started = None

    def _connect(self):
        config = _runtime(self.path) / "endpoint.json"
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            conn = None
            try:
                meta = json.loads(config.read_text(encoding="utf-8"))
                address = meta["address"]
                if _WINDOWS:
                    if not address.startswith(r"\\.\pipe\mempalace-"):
                        raise DesktopError("本地服务管道地址无效。")
                elif address != str(config.parent / "socket"):
                    raise DesktopError("本地服务套接字地址无效。")
                conn = Client(
                    address,
                    family="AF_PIPE" if _WINDOWS else "AF_UNIX",
                    authkey=bytes.fromhex(meta["key"]),
                )
                if not conn.poll(30):
                    conn.close()
                    raise DesktopError("本地服务繁忙，请稍后再试。")
                if conn.recv_bytes(64) == _READY:
                    return conn
                conn.close()
            except (AuthenticationError, OSError, EOFError, ValueError, KeyError, TypeError):
                if conn is not None:
                    conn.close()
            # Multiple launches are harmless: only the lock holder may open Chroma.
            if self._started is None or self._started.poll() is not None:
                self._started = _spawn(self.path)
            time.sleep(0.12)
        raise DesktopError("启动本地记忆服务超时，请检查安装和数据目录。")

    def _call(self, payload):
        # The launcher is a local process setting. Desktop, REST and MCP arguments
        # stay nested, and cannot override the private transport field.
        launcher = os.getenv("MEMPALACE_LAUNCHER") if _WINDOWS else None
        data = _encode({**payload, "wing": self.wing, "_launcher": launcher})
        with self._lock:
            if self._connection is None:
                self._connection = self._connect()
            try:
                self._connection.send_bytes(data)
                if not self._connection.poll(1800):
                    raise TimeoutError
                response = json.loads(self._connection.recv_bytes(_MAX_MESSAGE))
            except (EOFError, OSError, ValueError) as exc:
                self._connection.close()
                self._connection = None
                # Retrying a write without knowing its outcome could duplicate it.
                raise DesktopError("服务连接中断，请先刷新记忆库再重试。") from exc
        if "error" in response:
            raise DesktopError(response["error"])
        return response["result"]

    def dispatch(self, request: dict) -> dict:
        data = self._call({"desktop": request})
        if request.get("op") in ("project_switch", "project_create"):
            self.wing = data["wing"]
        return data

    def __getattr__(self, method):
        if method not in _METHODS:
            raise AttributeError(method)

        def invoke(*args, **kwargs):
            return self._call({"method": method, "args": args, "kwargs": kwargs})

        return invoke

    def close(self):
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None


class _Owner:
    """Database handles stay on the service's single request-processing thread."""

    def __init__(self, root: Path):
        self.root = root
        self.palace = None
        self.revision = 0

    def close(self):
        if self.palace is not None:
            from mempalace_evolve.core.chroma_helper import close_client

            self.palace.close()
            self.palace = None
            close_client(str(self.root / "palace"))

    def dispatch(self, req, clients):
        from .core.cross_encoder import launcher_scope

        with launcher_scope(req.get("_launcher")):
            return self._dispatch(req, clients)

    def _dispatch(self, req, clients):
        wing = req["wing"]
        if not isinstance(wing, str) or not wing.strip():
            raise DesktopError("无效的记忆分组。")
        if req.get("desktop", {}).get("op") == "service_status":
            return {
                "pid": os.getpid(),
                "path": str(self.root),
                "wing": wing,
                "clients": clients,
                "revision": self.revision,
            }
        if self.palace is None or self.palace.wing != wing:
            if self.palace is not None:
                self.palace.close()
            self.palace = MemPalace(self.root, wing=wing, llm_enabled=False)
        palace = self.palace
        if "desktop" in req:
            command = req["desktop"]
            op = command.get("op")
            if op in ("backup_full", "restore_full"):
                from mempalace_evolve.backup import backup_full, restore_full

                palace._get_collection().count()  # initialize an empty library, too
                self.close()
                fn = backup_full if op == "backup_full" else restore_full
                return fn(self.root, command.get("path"))
            from .project_ui import MUTATIONS

            result = DesktopStore(palace).dispatch(command)
            if op in MUTATIONS or op in (
                "save",
                "delete",
                "favorite",
                "revert",
                "restore",
                "import",
                "import_documents",
            ):
                self.revision += 1
            if op in ("list", "dashboard"):
                result["revision"] = self.revision
            return result
        method = req["method"]
        if method not in _METHODS:
            raise DesktopError("此操作未开放。")
        if method == "export" and (req["args"] or set(req["kwargs"]) - {"format"}):
            raise DesktopError("仅支持读取导出数据。")
        value = getattr(palace, method)(*req["args"], **req["kwargs"])
        if method in {
            "remember",
            "revise",
            "save_checkpoint",
            "resolve_conflict",
            "restore_version",
            "feedback",
            "batch_remember",
            "forget",
            "batch_forget",
            "add_fact",
            "evolve",
            "digest",
            "purge_expired",
            "compress_old_memories",
            "consolidate",
        }:
            self.revision += 1
            from mempalace_evolve.library import record_activity

            record_activity(DesktopStore(palace), "客户端更新", method)
        if method == "recall_stream":
            return list(value)
        if hasattr(value, "model_dump"):
            return value.model_dump()
        return value


def _accept(listener, pending):
    while True:
        try:
            pending.put(listener.accept())
        except (AuthenticationError, EOFError, ConnectionError):
            continue
        except OSError:
            return


def _serve(listener, owner):
    pending = queue.Queue()
    threading.Thread(target=_accept, args=(listener, pending), daemon=True).start()
    clients = set()
    idle = 15
    try:
        while True:
            try:
                while True:
                    conn = pending.get(timeout=idle if not clients else 0)
                    if len(clients) >= 50:
                        conn.close()
                        continue
                    try:
                        conn.send_bytes(_READY)
                        clients.add(conn)
                        idle = 1
                    except OSError:
                        conn.close()
            except queue.Empty:
                if not clients:
                    return
            for conn in wait(clients, timeout=0.08):
                try:
                    data = conn.recv_bytes(_MAX_MESSAGE)
                    try:
                        response = _encode(
                            {"result": owner.dispatch(json.loads(data), len(clients))}
                        )
                    except DesktopError as e:
                        response = _encode({"error": str(e)})
                    except Exception:
                        response = _encode(
                            {"error": "本地服务操作失败，请检查输入、存储空间和数据目录。"}
                        )
                    conn.send_bytes(response)
                except (OSError, EOFError):
                    conn.close()
                    clients.remove(conn)
    finally:
        for conn in clients:
            conn.close()
        owner.close()


def main():
    root = Path(os.environ["MEMPALACE_ROOT"]).resolve()
    folder = _runtime(root)
    with _owner(folder) as granted:
        if not granted:
            return
        endpoint = folder / "endpoint.json"
        if _WINDOWS:
            address = rf"\\.\pipe\mempalace-{secrets.token_hex(24)}"
        else:
            address = str(folder / "socket")
            Path(address).unlink(missing_ok=True)
        key = secrets.token_bytes(32)
        with Listener(address, authkey=key) as listener:
            tmp = folder / "endpoint.tmp"
            tmp.write_text(json.dumps({"address": address, "key": key.hex()}), encoding="utf-8")
            tmp.replace(endpoint)
            try:
                _serve(listener, _Owner(root))
            finally:
                endpoint.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
