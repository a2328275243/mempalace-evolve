"""Interactive playground command dispatch and storage configuration."""

from pathlib import Path
from unittest.mock import Mock, call

import pytest

from mempalace_evolve import MemPalace
from mempalace_evolve.playground import PalaceShell, run_playground


def test_only_explicit_commands_are_executed(capsys):
    palace = Mock()
    palace.remember.return_value = "drawer_id"
    palace.recall.return_value = []
    shell = PalaceShell(palace)
    prose = ["search engine migration", "quit smoking", "help with a project", "? 这是问题"]
    shell.cmdqueue = [
        *prose,
        "/search 数据库",
        "   ",
        "/seach 数据库",
        "/",
        "/help",
        "/quit",
    ]
    shell.cmdloop()

    assert palace.remember.call_args_list == [call(line, room="playground") for line in prose]
    palace.recall.assert_called_once_with("数据库", limit=5)
    output = capsys.readouterr().out
    assert output.count("未知命令") == 2
    assert "/help" in output and "/entity" in output


@pytest.mark.parametrize("command", ["/exit", "/quit", "EOF"])
def test_exit_does_not_save_text(command):
    palace = Mock()
    assert PalaceShell(palace).onecmd(command) is True
    palace.remember.assert_not_called()


def test_portable_storage_persists_after_eof(tmp_palace, monkeypatch, capsys):
    from mempalace_evolve.core.chroma_helper import get_pool_stats

    monkeypatch.setenv("MEMPALACE_PATH", tmp_palace)
    monkeypatch.setenv("MEMPALACE_WING", "portable")
    inputs = iter(
        ["项目使用 SQLite", "", "/search SQLite", "/fact 项目 使用 SQLite", "/entity 项目"]
    )

    def read_line(prompt):
        line = next(inputs, None)
        if line is None:
            raise EOFError
        return line

    monkeypatch.setattr("builtins.input", read_line)
    before = get_pool_stats()
    run_playground()
    assert get_pool_stats() == before
    output = capsys.readouterr().out
    assert tmp_palace in output and "portable" in output
    assert "项目使用 SQLite" in output and "─使用→ SQLite" in output
    with MemPalace(tmp_palace, wing="portable") as palace:
        assert palace.stats()["total"] == 1
        assert palace.recall("SQLite")[0]["content"] == "项目使用 SQLite"
        assert palace.query_entity("项目")[0]["object"] == "SQLite"


def test_explicit_path_overrides_environment(tmp_palace, monkeypatch, capsys):
    monkeypatch.setenv("MEMPALACE_PATH", str(Path(tmp_palace) / "unused"))
    monkeypatch.delenv("MEMPALACE_WING", raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt: "/quit")
    run_playground(tmp_palace)
    output = capsys.readouterr().out
    assert tmp_palace in output and "playground" in output
    assert not (Path(tmp_palace) / "unused").exists()


def test_standalone_defaults_and_interrupt(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("MEMPALACE_PATH", raising=False)
    monkeypatch.delenv("MEMPALACE_WING", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr("builtins.input", Mock(side_effect=KeyboardInterrupt))
    run_playground()
    output = capsys.readouterr().out
    assert str(tmp_path / ".mempalace" / "playground") in output
    assert "再见" in output
