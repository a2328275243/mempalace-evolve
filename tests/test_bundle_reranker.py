"""Cross-edition dispatch without real model files or account configuration."""

import json
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from mempalace_evolve import local_service as service
from mempalace_evolve.core import cross_encoder as ce


@pytest.mark.parametrize(
    "invalid",
    [
        None,
        "",
        r"relative\MemPalace.exe",
        r"Z:folder\MemPalace.exe",
        r"\\example.invalid\share\MemPalace.exe",
        r"\\?\Z:\bin\MemPalace.exe",
        r"\\.\pipe\MemPalace.exe",
        r"Z:\A\..\MemPalace.exe",
        r"Z:\NUL\MemPalace.exe",
        r"Z:\bad:stream\MemPalace.exe",
        r"Z:\App\other.exe",
    ],
)
def test_disallowed_locations_rejected_before_filesystem_access(invalid):
    with pytest.raises(ValueError):
        ce._launcher_path(invalid)


def test_per_request_model_scope_is_thread_safe_and_restored(tmp_path, monkeypatch):
    full = tmp_path / "full"
    full.mkdir()
    for name in ce.DIGESTS:
        (full / name).write_bytes(b"fixture")
    monkeypatch.setenv("MEMPALACE_EMBEDDING_BACKEND", "auto")
    monkeypatch.delenv("MEMPALACE_RERANKER_DIR", raising=False)
    monkeypatch.setattr(ce, "_bundle_dir", lambda value: tmp_path / value)
    marker = object()
    monkeypatch.setattr(ce, "_load", lambda *_: marker)
    owner = service._Owner(tmp_path)

    def dispatch(req, clients):
        if req.get("broken"):
            raise RuntimeError("failed request")
        return ce.get_reranker() is marker

    monkeypatch.setattr(owner, "_dispatch", dispatch)
    with ThreadPoolExecutor(4) as pool:
        choices = ["lite", "full", "full", "lite"] * 5
        assert list(pool.map(lambda x: owner.dispatch({"_launcher": x}, 2), choices)) == [
            name == "full" for name in choices
        ]
    with ce.launcher_scope("full"):
        with pytest.raises(RuntimeError):
            owner.dispatch({"_launcher": "lite", "broken": True}, 2)
        assert ce.get_reranker() is marker
    assert ce.get_reranker() is None


def test_local_launcher_setting_cannot_be_replaced_by_client_input(tmp_path, monkeypatch):
    class Connection:
        def send_bytes(self, raw):
            payload = json.loads(raw)
            assert payload["_launcher"] == "local"
            assert payload["wing"] == "w"

        def poll(self, timeout):
            return True

        def recv_bytes(self, size):
            return b'{"result": true}'

    monkeypatch.setattr(service, "_WINDOWS", True)
    monkeypatch.setenv("MEMPALACE_LAUNCHER", "local")
    client = service.DesktopClient(tmp_path, wing="w")
    client._connection = Connection()
    assert client._call({"_launcher": "untrusted", "wing": "other"})
    assert client.dispatch({"op": "list", "_launcher": "untrusted"})
    assert client.recall("q", _launcher="untrusted")


def test_windows_bundle_directory_selection(tmp_path, monkeypatch):
    import ctypes

    if os.name != "nt":
        with pytest.raises(ValueError, match="Windows launcher"):
            ce._bundle_dir(r"Z:\bundle\MemPalace.exe")
        return

    launcher = tmp_path / "bundle" / "MemPalace-CLI.exe"
    directory = launcher.parent / "models" / "mmarco"
    directory.mkdir(parents=True)
    launcher.touch()
    for name in ce.DIGESTS:
        (directory / name).touch()
    assert ce._bundle_dir(str(launcher)) == directory
    monkeypatch.setattr(ctypes.windll.kernel32, "GetDriveTypeW", lambda _: 4)
    with pytest.raises(ValueError, match="Local drive"):
        ce._bundle_dir(str(launcher))
