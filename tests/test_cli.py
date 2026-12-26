"""Tests for CLI command dispatch."""

from __future__ import annotations

import json


class FakePalace:
    calls: list[tuple[str, dict]] = []

    def __init__(self, palace_path=None):
        self.palace_path = palace_path

    def purge_expired(self, **kwargs):
        self.calls.append(("purge_expired", kwargs))
        return {"purged": 1}

    def compress_old_memories(self, **kwargs):
        self.calls.append(("compress_old_memories", kwargs))
        return {"rooms_compressed": 1}

    def consolidate(self, **kwargs):
        self.calls.append(("consolidate", kwargs))
        return {"status": "success"}


def _run_cli(monkeypatch, capsys, argv):
    from mempalace_evolve import cli
    import mempalace_evolve.sdk as sdk

    FakePalace.calls = []
    monkeypatch.setattr(sdk, "MemPalace", FakePalace)
    monkeypatch.setattr("sys.argv", ["mempalace", *argv])

    cli.main()
    return json.loads(capsys.readouterr().out)


def test_cli_purge_dispatches_to_sdk(monkeypatch, capsys):
    result = _run_cli(
        monkeypatch,
        capsys,
        ["purge", "--ttl-days", "3", "--ttl-summary", "9", "--palace", "tmp-palace"],
    )

    assert result == {"purged": 1}
    assert FakePalace.calls == [
        ("purge_expired", {"ttl_days": 3, "ttl_summary_days": 9}),
    ]


def test_cli_compress_dispatches_to_sdk(monkeypatch, capsys):
    result = _run_cli(
        monkeypatch,
        capsys,
        ["compress", "--after-days", "2", "--max-chars", "123"],
    )

    assert result == {"rooms_compressed": 1}
    assert FakePalace.calls == [
        ("compress_old_memories", {"compress_after_days": 2, "max_chars": 123}),
    ]


def test_cli_consolidate_dispatches_to_sdk(monkeypatch, capsys):
    result = _run_cli(monkeypatch, capsys, ["consolidate", "--dry-run"])

    assert result == {"status": "success"}
    assert FakePalace.calls == [
        ("consolidate", {"dry_run": True}),
    ]


def test_cli_serve_forwards_wing(monkeypatch):
    from mempalace_evolve import cli
    import mempalace_evolve.sdk as sdk
    import mempalace_evolve.adapters.rest_api as rest_api

    calls = []
    monkeypatch.setattr(sdk, "MemPalace", FakePalace)
    monkeypatch.setattr(
        rest_api,
        "serve",
        lambda **kwargs: calls.append(kwargs),
    )
    monkeypatch.setattr(
        "sys.argv",
        ["mempalace", "serve", "--wing", "project-alpha", "--palace", "tmp-palace"],
    )

    cli.main()

    assert calls == [
        {
            "host": "127.0.0.1",
            "port": 8765,
            "palace_path": "tmp-palace",
            "wing": "project-alpha",
            "api_key": None,
        }
    ]


def test_rest_serve_forwards_wing_to_app(monkeypatch, tmp_path):
    import uvicorn
    from mempalace_evolve.adapters import rest_api

    captured = {}
    fake_app = object()
    monkeypatch.setattr(
        rest_api,
        "create_app",
        lambda *args, **kwargs: captured.update(create=(args, kwargs)) or fake_app,
    )
    monkeypatch.setattr(
        uvicorn,
        "run",
        lambda app, host, port: captured.update(run=(app, host, port)),
    )

    rest_api.serve(
        host="127.0.0.1",
        port=9876,
        palace_path=str(tmp_path),
        wing="project-beta",
        api_key="secret",
    )

    assert captured["create"] == (
        (str(tmp_path),),
        {"wing": "project-beta", "api_key": "secret"},
    )
    assert captured["run"] == (fake_app, "127.0.0.1", 9876)


def test_server_entrypoint_forwards_cli_options(monkeypatch):
    from mempalace_evolve import cli
    from mempalace_evolve.adapters import rest_api

    options = {}
    monkeypatch.setattr(rest_api, "serve", lambda **kwargs: options.update(kwargs))
    monkeypatch.setattr(
        "sys.argv",
        [
            "mempalace-server",
            "--host",
            "127.0.0.1",
            "--port",
            "9876",
            "--palace",
            "tmp-palace",
            "--wing",
            "project-gamma",
            "--api-key",
            "test-key",
        ],
    )

    cli.serve_main()

    assert options == {
        "host": "127.0.0.1",
        "port": 9876,
        "palace_path": "tmp-palace",
        "wing": "project-gamma",
        "api_key": "test-key",
    }


def test_sources_reads_default_ingest_manifest(tmp_path, monkeypatch, capsys):
    from mempalace_evolve import cli

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "notes.md").write_text("Project notes for testing ingestion.", encoding="utf-8")

    cli.main(["ingest", str(docs)])
    assert "1 indexed" in capsys.readouterr().out
    cli.main(["sources", "list"])
    assert "notes.md" in capsys.readouterr().out
    cli.main(["sources", "stats"])
    assert "Indexed: 1, Stale: 0, Total: 1" in capsys.readouterr().out


def test_top_and_review_display_stored_memory(tmp_palace, capsys):
    from mempalace_evolve import MemPalace, cli

    content = "The application uses SQLite for durable storage."
    with MemPalace(tmp_palace) as palace:
        drawer_id = palace.remember(content, metadata={"recall_count": 3})

    cli.main(["top", "1", "--palace", tmp_palace])
    assert content in capsys.readouterr().out
    cli.main(["review", "--palace", tmp_palace])
    due = capsys.readouterr().out
    assert content in due and drawer_id in due and "1.00 days" in due
    cli.main(["review", "--mark", drawer_id, "--palace", tmp_palace])
    assert "as reviewed" in capsys.readouterr().out
    cli.main(["review", "--palace", tmp_palace])
    assert "Memories due for review: 0" in capsys.readouterr().out


def test_doctor_and_demo_release_temporary_palaces(tmp_path, monkeypatch, capsys):
    import tempfile

    import pytest

    from mempalace_evolve import cli

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with pytest.raises(SystemExit) as status:
        cli.main(["doctor"])
    assert status.value.code == 0
    assert "4/4" in capsys.readouterr().out
    assert not list(tmp_path.glob("mempalace_doctor_*"))

    cli.main(["demo"])
    output = capsys.readouterr().out
    assert "(no match)" not in output
    assert "stores_data_in" in output and "Summary" in output
    assert not list(tmp_path.glob("mempalace_demo_*"))


def test_doctor_only_suggests_offline_mode_for_embedding_failures(monkeypatch, capsys):
    from unittest.mock import Mock

    from mempalace_evolve.core import embeddings
    from mempalace_evolve.doctor import run_doctor
    from mempalace_evolve.sdk import MemPalace

    ef = embeddings.CachedEmbeddingFunction()
    ef._onnx_ef = Mock(side_effect=TimeoutError("private download URL"))
    monkeypatch.setattr(embeddings, "_EF_INSTANCE", ef)

    assert not run_doctor()
    out = capsys.readouterr().out
    assert "TimeoutError" in out and "MEMPALACE_EMBEDDING_BACKEND=hash" in out
    assert "private download URL" not in str(embeddings.get_ef_status())

    # A previous embedding failure must not obscure a separate storage issue.
    monkeypatch.setattr(MemPalace, "remember", Mock(side_effect=OSError("disk full")))
    assert not run_doctor()
    out = capsys.readouterr().out
    assert "disk full" in out and "MEMPALACE_EMBEDDING_BACKEND" not in out

    ef._onnx_ef = Mock(return_value=[[1.0]])
    ef(["retry"])
    assert embeddings.get_ef_status()["inference_error"] is None
