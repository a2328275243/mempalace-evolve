"""Service tests use separate Python processes and a standalone temporary library."""

import json
import os
import subprocess
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from mempalace_evolve.desktop import DesktopError
from mempalace_evolve.local_service import DesktopClient, _runtime


@pytest.fixture
def directory(tmp_path, monkeypatch):
    data = tmp_path / "独立 记忆库"
    monkeypatch.setenv("MEMPALACE_PATH", str(data))
    monkeypatch.setenv("MEMPALACE_ROOT", str(data))
    monkeypatch.setenv("MEMPALACE_WING", "alpha")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "runtime"))
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    return data


def test_concurrent_processes_share_one_owner_and_exit(directory):
    code = """
import json,sys
from mempalace_evolve.local_service import DesktopClient
client = DesktopClient()
info = client.dispatch(dict(op="service_status"))
print(json.dumps([info["pid"],client.remember(sys.argv[1])]))
client.close()
"""

    def store(i):
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-c", code, f"并发笔记{i}"],
            capture_output=True,
            check=True,
            text=True,
            encoding="utf-8",
            timeout=90,
        )
        return json.loads(result.stdout)

    with closing(DesktopClient()) as desktop:
        status = desktop.dispatch(dict(op="service_status"))
        assert "_launcher" not in status and "model_dir" not in status
        pid = status["pid"]
        assert pid != os.getpid()
        with ThreadPoolExecutor(3) as pool:
            results = list(pool.map(store, range(3)))
        assert {item[0] for item in results} == {pid}
        assert len({item[1] for item in results}) == 3
        assert desktop.dispatch(dict(op="service_status"))["revision"] == 3
        assert desktop.dispatch(dict(op="dashboard"))["revision"] == 3
        assert desktop.dispatch(dict(op="list"))["count"] == 3
        with pytest.raises(AttributeError):
            desktop._get_collection()
        with pytest.raises(DesktopError):
            desktop._call({"method": "close", "args": [], "kwargs": {}})
        assert desktop.count_memories() == 3

    endpoint = _runtime(directory.resolve()) / "endpoint.json"
    deadline = time.monotonic() + 12
    while endpoint.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not endpoint.exists()


def test_live_rest_and_desktop_share_data_across_wings(directory):
    from fastapi.testclient import TestClient

    from mempalace_evolve.adapters.rest_api import create_app

    app = create_app(str(directory), wing="alpha", api_key="test", shared=True)
    with (
        TestClient(app) as rest,
        closing(DesktopClient()) as gui,
        closing(DesktopClient(wing="other")) as other,
    ):
        assert rest.get("/stats").status_code == 401
        rest.headers["X-API-Key"] = "test"
        stored = rest.post("/remember", json={"content": "REST 中文数据"}).json()
        assert gui.dispatch(dict(op="list"))["items"][0]["id"] == stored["drawer_id"]
        gui.dispatch(dict(op="save", content="desktop note", room="desk"))
        assert rest.get("/stats").json()["total_memories"] == 2
        batch = rest.post("/recall/batch", json={"queries": ["desktop note"]}).json()
        assert batch["results"][0]["memories"][0]["content"] == "desktop note"
        other.remember("private note")
        assert (
            gui.dispatch(dict(op="service_status"))["pid"]
            == other.dispatch(dict(op="service_status"))["pid"]
        )
        assert gui.count_memories() == 2 and other.count_memories() == 1
        assert rest.post("/forget/" + stored["drawer_id"]).status_code == 200
        assert gui.count_memories() == 1 and not gui.dispatch(dict(op="list_trash"))["items"]


def test_snapshot_restores_vector_graph_history_and_pre_restore_copy(directory, tmp_path):
    archive = tmp_path / "完整 备份.zip"
    with closing(DesktopClient()) as a, closing(DesktopClient(wing="other")) as b:
        item = a.dispatch(dict(op="save", content="original", favorite=True))["item"]
        a.dispatch(dict(op="save", id=item["id"], content="updated"))
        trash = a.dispatch(dict(op="save", content="recoverable"))["item"]
        a.dispatch(dict(op="delete", id=trash["id"]))
        a.add_fact("Service", "uses", "Chroma")
        b.remember("other wing")
        unrelated = directory / "personal.txt"
        unrelated.write_text("private")
        a.dispatch(dict(op="backup_full", path=str(archive)))
        with zipfile.ZipFile(archive) as z:
            names = z.namelist()
            assert {"library.sqlite3", "knowledge_graph.sqlite3", "palace/chroma.sqlite3"} <= set(
                names
            )
            assert "personal.txt" not in names and "endpoint.json" not in names
        b.remember("later note")
        a.add_fact("Service", "uses", "SQLite")
        assert b.count_memories() == 2 and a.count_triples() == 2
        saved = b.dispatch(dict(op="restore_full", path=str(archive)))["safety_path"]
        assert Path(saved).is_file() and unrelated.read_text() == "private"
        assert b.count_memories() == 1 and a.count_triples() == 1
        assert a.recall("updated")[0]["drawer_id"] == item["id"]
        assert a.dispatch(dict(op="history", id=item["id"]))["items"][0]["content"] == "original"
        assert a.dispatch(dict(op="list_trash"))["count"] == 1
        a.dispatch(dict(op="restore_full", path=saved))
        assert b.count_memories() == 2 and a.count_triples() == 2
        assert unrelated.read_text() == "private"


def test_corrupt_or_unsafe_archive_cannot_replace_library(directory, tmp_path):
    valid = tmp_path / "good.zip"
    with closing(DesktopClient()) as gui:
        gui.remember("before snapshot")
        gui.dispatch(dict(op="backup_full", path=str(valid)))
        gui.remember("after snapshot")
        with zipfile.ZipFile(valid) as src:
            for attack in ("corrupt", "traversal"):
                bad = tmp_path / f"{attack}.zip"
                with zipfile.ZipFile(bad, "w") as out:
                    for name in src.namelist():
                        body = src.read(name)
                        if attack == "corrupt" and name.endswith(".sqlite3"):
                            body += b"tampered"
                        out.writestr(name, body)
                    if attack == "traversal":
                        out.writestr("../outside.txt", b"extra")
                with pytest.raises(DesktopError):
                    gui.dispatch(dict(op="restore_full", path=str(bad)))
                assert gui.count_memories() == 2
        assert not (directory / "outside.txt").exists()
        assert not (directory / "Backups").exists()


def test_failed_reopen_rolls_back_original_files(tmp_path, monkeypatch):
    from mempalace_evolve import backup

    source, stage = tmp_path / "current", tmp_path / "stage"
    source.mkdir()
    stage.mkdir()
    (source / "library.sqlite3").write_bytes(b"original")
    (stage / "library.sqlite3").write_bytes(b"incoming")
    (stage / "knowledge_graph.sqlite3").write_bytes(b"new")

    def fail(path):
        assert (path / "library.sqlite3").read_bytes() == b"incoming"
        raise OSError("simulated unavailable database")

    monkeypatch.setattr(backup, "_probe", fail)
    with pytest.raises(OSError, match="simulated"):
        backup._swap(source, stage, tmp_path / "old")
    assert (source / "library.sqlite3").read_bytes() == b"original"
    assert not (source / "knowledge_graph.sqlite3").exists()
