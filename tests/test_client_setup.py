"""MCP registration tests with synthetic user roots and an isolated data directory."""

import json
import sys
from pathlib import Path

import pytest
import tomlkit

from mempalace_evolve import client_setup
from mempalace_evolve.desktop import DesktopError


@pytest.fixture
def send(tmp_path, monkeypatch):
    root = tmp_path / "临时 用户"
    root.mkdir()
    monkeypatch.setattr(Path, "home", lambda: root)
    for env in ("USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(env, str(root))
    for env in ("CODEX_HOME", "COPILOT_HOME", "CLAUDE_CONFIG_DIR", "MEMPALACE_LAUNCHER"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("MEMPALACE_PATH", str(tmp_path / "记忆 库"))
    monkeypatch.setenv("MEMPALACE_WING", "临时组")
    return lambda op, **kwargs: client_setup.dispatch(None, {"op": "client_" + op, **kwargs})


def test_scan_and_preview_never_write(send, tmp_path):
    rows = send("list")["clients"]
    assert {r["id"] for r in rows} == {
        "cursor",
        "claude_desktop",
        "claude_code",
        "codex",
        "copilot",
    }
    for row in rows:
        assert Path(row["path"]).is_relative_to(tmp_path)
        assert not row["configured"]
        assert row["preview"] == send("preview", client=row["id"])["preview"]
        assert not Path(row["path"]).exists()
        assert "临时组" in row["preview"] and "记忆 库" in row["preview"]
    with pytest.raises(DesktopError):
        send("connect", client="../other", confirmed=True)
    for action in ("connect", "disconnect"):
        with pytest.raises(DesktopError):
            send(action, client="cursor", confirmed=1)
    assert not list((tmp_path / "临时 用户").iterdir())


@pytest.mark.parametrize("client", ["cursor", "claude_desktop", "claude_code", "codex", "copilot"])
def test_configuration_preserves_other_servers_and_backups(send, client, tmp_path):
    target = Path(send("preview", client=client)["path"])
    target.parent.mkdir(parents=True, exist_ok=True)
    codex = client == "codex"
    key = "mcp_servers" if codex else "mcpServers"
    unrelated = {"setting": "example", key: {"other": {"command": "token-not-for-preview"}}}
    encode = tomlkit.dumps if codex else json.dumps
    parse = tomlkit.parse if codex else json.loads
    old = (("# keep this\n" if codex else "") + encode(unrelated)).encode()
    target.write_bytes(old)
    assert "token-not-for-preview" not in str(send("list"))
    result = send("connect", client=client, confirmed=True)
    assert result["configured"] and result["detected"]
    assert Path(result["backup"]).read_bytes() == old
    raw = target.read_text(encoding="utf-8")
    if codex:
        assert "# keep this" in raw
    current = parse(raw)
    assert current[key]["other"] == unrelated[key]["other"]
    entry = current[key]["mempalace"]
    assert entry["command"] == sys.executable
    assert entry["env"]["MEMPALACE_WING"] == "临时组"
    assert entry["env"]["MEMPALACE_PATH"] == str((tmp_path / "记忆 库").resolve())
    if client in {"claude_code", "copilot"}:
        assert entry["type"] == "stdio"
    if client == "copilot":
        assert entry["tools"] == ["*"]
    assert not send("connect", client=client, confirmed=True)["backup"]
    original = target.read_bytes()
    disabled = send("disconnect", client=client, confirmed=True)
    assert not disabled["configured"]
    assert Path(disabled["backup"]).read_bytes() == original
    assert parse(target.read_text(encoding="utf-8")) == unrelated
    assert not send("disconnect", client=client, confirmed=True)["backup"]


def test_copilot_update_preserves_tool_selection(send, tmp_path, monkeypatch):
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path / "copilot"))
    target = Path(send("preview", client="copilot")["path"])
    assert target == tmp_path / "copilot" / "mcp-config.json"
    target.parent.mkdir()
    target.write_text(
        '{"mcpServers":{"mempalace":{"command":"mempalace-mcp","tools":["recall"]}}}',
        encoding="utf-8",
    )
    assert send("connect", client="copilot", confirmed=True)["configured"]
    assert json.loads(target.read_text(encoding="utf-8"))["mcpServers"]["mempalace"]["tools"] == [
        "recall"
    ]


def test_old_path_updates_keep_per_client_settings(send, tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex custom"))
    target = Path(send("preview", client="codex")["path"])
    assert target == tmp_path / "codex custom" / "config.toml"
    target.parent.mkdir()
    target.write_text(
        '[mcp_servers.mempalace]\ncommand = "mempalace-mcp"\nstartup_timeout_sec = 25\n'
        '[mcp_servers.mempalace.env]\nCUSTOM = "ok"\n',
        encoding="utf-8",
    )
    launch = tmp_path / "MemPalace.exe"
    cli = tmp_path / "MemPalace-CLI.exe"
    cli.touch()
    monkeypatch.setenv("MEMPALACE_LAUNCHER", str(launch))
    assert send("connect", client="codex", confirmed=True)["configured"]
    entry = tomlkit.parse(target.read_text(encoding="utf-8"))["mcp_servers"]["mempalace"]
    assert entry["command"] == str(cli.resolve())
    assert entry["args"] == ["mcp"]
    assert entry["env"]["CUSTOM"] == "ok"
    assert entry["startup_timeout_sec"] == 25


@pytest.mark.parametrize(
    "client,content",
    [
        ("cursor", "invalid JSON"),
        ("cursor", '{"mcpServers": {}, "mcpServers": {}}'),
        ("claude_code", '{"mcpServers":[] }'),
        ("codex", "[mcp_servers.invalid"),
        ("claude_desktop", '{"mcpServers":{"mempalace":{"command":"other"}}}'),
    ],
)
def test_invalid_and_conflicting_entries_untouched(send, client, content):
    target = Path(send("preview", client=client)["path"])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content.encode())
    for op in ("connect", "disconnect"):
        with pytest.raises(DesktopError):
            send(op, client=client, confirmed=True)
    assert target.read_bytes() == content.encode()
    assert not list(target.parent.glob("*.bak"))


def test_create_new_file_and_reject_raced_update(send):
    result = send("connect", client="cursor", confirmed=True)
    target = Path(result["path"])
    assert result["configured"] and not result["backup"]
    assert json.loads(target.read_text(encoding="utf-8"))["mcpServers"]["mempalace"]
    with pytest.raises(DesktopError):
        client_setup._commit(target, b"older value", b"{}")
    assert json.loads(target.read_text(encoding="utf-8"))["mcpServers"]["mempalace"]


def test_codex_disconnect_when_last_server_is_removed(send):
    result = send("connect", client="codex", confirmed=True)
    target = Path(result["path"])
    assert result["configured"]
    target.write_text('model = "test"\n' + target.read_text(encoding="utf-8"), encoding="utf-8")
    result = send("disconnect", client="codex", confirmed=True)
    assert not result["configured"]
    assert tomlkit.parse(target.read_text(encoding="utf-8")) == {"model": "test"}


def test_actual_mcp_probe_does_not_write_client_configuration(send):
    result = send("test", client="cursor")
    assert result["count"] >= 3
    assert not Path(result["path"]).exists()
