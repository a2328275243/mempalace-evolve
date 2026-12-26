"""Smoke checks for release metadata, offline models and MCP launch commands."""

import json
import sys
from pathlib import Path

from mempalace_evolve import __version__, cli


def test_api_and_package_versions_match(tmp_palace):
    from mempalace_evolve.adapters.rest_api import create_app

    assert create_app(tmp_palace).version == __version__
    project = Path(__file__).resolve().parents[1] / "pyproject.toml"
    assert f'version = "{__version__}"' in project.read_text(encoding="utf-8").splitlines()


def test_mcp_config_uses_absolute_interpreter_and_selected_wing(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("MEMPALACE_LAUNCHER", raising=False)
    monkeypatch.setenv("MEMPALACE_WING", "my-project")
    monkeypatch.setenv("MEMPALACE_PATH", str(tmp_path))
    cli.main(["mcp-config"])
    entry = json.loads(capsys.readouterr().out)["mcpServers"]["mempalace"]
    assert entry["command"] == sys.executable
    assert entry["args"] == ["-m", "mempalace_evolve.adapters.mcp_server"]
    assert entry["env"] == {
        "MEMPALACE_PATH": str(tmp_path.resolve()),
        "MEMPALACE_WING": "my-project",
    }
    launcher = str(tmp_path / "MemPalace Evolve" / "MemPalace.exe")
    monkeypatch.setenv("MEMPALACE_LAUNCHER", launcher)
    cli.main(["mcp-config"])
    entry = json.loads(capsys.readouterr().out)["mcpServers"]["mempalace"]
    assert entry["command"] == launcher and entry["args"] == ["mcp"]
    assert not list(tmp_path.iterdir())


def test_offline_model_directory_is_scoped_to_instance(tmp_path, monkeypatch):
    from chromadb.utils.embedding_functions import ONNXMiniLM_L6_V2
    from mempalace_evolve.core.embeddings import CachedEmbeddingFunction

    original = ONNXMiniLM_L6_V2.DOWNLOAD_PATH
    monkeypatch.setenv("MEMPALACE_EMBEDDING_BACKEND", "auto")
    monkeypatch.setenv("MEMPALACE_MODEL_DIR", str(tmp_path))
    ef = CachedEmbeddingFunction()
    assert not ef.is_fallback
    assert ef._onnx_ef.DOWNLOAD_PATH == tmp_path.resolve()
    assert ONNXMiniLM_L6_V2.DOWNLOAD_PATH == original
