"""Desktop library operations against real Chroma storage and isolated paths."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from mempalace_evolve import MemPalace
from mempalace_evolve.desktop import DesktopError, DesktopStore


@pytest.fixture
def send(palace):
    store = DesktopStore(palace)
    return lambda op, **kwargs: store.dispatch({"op": op, **kwargs})


def test_save_edit_search_and_favorite(send):
    item = send("save", content="项目 uses SQLite", room=" 工作 ", tags=["代码", "代码", "sql"])[
        "item"
    ]
    assert item["room"] == "工作" and item["tags"] == ["代码", "sql"]
    assert send("list", q="项目 sqlite 代码")["items"] == [item]
    assert send("list", q="SQLite", mode="semantic")["items"] == [item]
    send("favorite", id=item["id"], favorite=True)
    updated = send("save", id=item["id"], room="笔记", content="新计划\n分阶段实施", tags=[])[
        "item"
    ]
    assert updated["created"] == item["created"]
    assert updated["favorite"] and updated["tags"] == []
    data = send("list", favorite=True)
    assert data["count"] == data["favorites"] == data["total"] == 1
    assert data["rooms"] == [{"name": "笔记", "count": 1}]
    assert data["items"] == [updated]
    assert not send("list", q="SQLite")["items"]
    send("favorite", id=item["id"], favorite=False)
    assert not send("list", favorite=True)["items"]
    send("delete", id=item["id"])
    assert not send("list")["items"]
    with pytest.raises(DesktopError):
        send("delete", id=item["id"])


@pytest.mark.parametrize(("room", "label"), [("general", "常规"), ("playground", "交互记录")])
def test_search_localized_legacy_category(send, room, label):
    note = send("save", content="旧版记录", room=room)["item"]
    send("save", content="其他分类的记录", room="工作")
    assert send("list", q=label)["items"] == [note]
    assert send("list", q=room)["items"] == [note]


def test_pagination_and_category_filter(send):
    for number in range(5):
        send("save", content=f"笔记 {number}", room="笔记" if number < 4 else "计划")
    page = send("list", room="笔记", offset=1, limit=2)
    assert page["total"] == 4 and page["count"] == 5
    assert [item["content"] for item in page["items"]] == ["笔记 2", "笔记 1"]
    assert not send("list", offset=5)["items"]


def test_legacy_tags_and_chinese_delimiters(palace, send):
    palace.remember("旧元数据", metadata={"tags": 2026})
    assert send("list")["items"][0]["tags"] == ["2026"]
    note = send("save", content="分隔标签", tags=["工作，个人", " 工作 "])["item"]
    assert note["tags"] == ["工作", "个人"]


def test_moving_legacy_memory_keeps_both_categories_writable(palace, send):
    first = palace.remember("same text", room="alpha")
    send("save", id=first, content="same text", room="beta")
    batch = palace.batch_remember(
        [{"content": "same text", "room": room} for room in ("alpha", "beta", "alpha")]
    )
    assert (batch.stored, batch.duplicates) == (1, 2)
    assert batch.ids[0] != first and batch.ids[0] == batch.ids[2] and batch.ids[1] == first
    assert send("list", room="alpha")["total"] == 1
    assert send("list", room="beta")["total"] == 1


def test_expired_and_other_wing_records_are_not_accessible(palace, send, tmp_path):
    with MemPalace(palace.path, wing="elsewhere") as other:
        foreign_id = other.remember("shared test", room="errors")
        expired_id = palace.remember("expired test", ttl=30)
        palace._collection.update(ids=[expired_id], metadatas=[{"expire_at": 1.0}])
        for key in (foreign_id, expired_id):
            for op in ("delete", "save", "favorite"):
                with pytest.raises(DesktopError):
                    send(op, id=key, content="modified", favorite=True)
        send("save", content="own test")
        rows = send("list", q="test", mode="semantic")
        assert [row["content"] for row in rows["items"]] == ["own test"]
        file = tmp_path / "backup.json"
        assert send("export", path=str(file))["count"] == 1
        assert [
            row["content"] for row in json.loads(file.read_text(encoding="utf-8"))["memories"]
        ] == ["own test"]
        assert other.stats()["total"] == 1


@pytest.mark.parametrize("batch", [True, False])
def test_edit_legacy_memory_then_store_original_again(palace, send, batch):
    old = palace.remember("old text", source="notes.txt", tags=["legacy"], ttl=3600)
    replacement = send("save", id=old, content="new text", room="general")["item"]
    assert replacement["id"] == old and replacement["tags"] == ["legacy"]
    stored = palace.export()["memories"][0]
    assert stored["source_file"] == "notes.txt" and stored["metadata"]["expire_at"] > 0
    if batch:
        result = palace.batch_remember([{"content": "old text"}, {"content": "new text"}])
        assert (result.stored, result.duplicates) == (1, 1)
        assert result.ids[1] == old
        added = result.ids[0]
    else:
        added = palace.remember("old text")
    assert added != old
    assert palace.remember("old text") == added
    assert palace.batch_remember([{"content": "old text"}]).ids == [added]
    assert {row["id"]: row["content"] for row in send("list")["items"]} == {
        old: "new text",
        added: "old text",
    }


def test_export_import_legacy_and_desktop_data(palace, send, tmp_path):
    palace.remember("旧版", source="archive", metadata={"priority": "high"})
    send("save", content="桌面版 🚀", room="计划", tags=["保留"], favorite=True)
    backup = tmp_path / "中文 备份.json"
    assert send("export", path=str(backup)) == {"count": 2}
    with MemPalace(palace.path, wing="target") as other:
        store = DesktopStore(other)
        request = {"op": "import", "path": str(backup)}
        assert store.dispatch(request) == {"count": 2, "skipped": 0}
        assert store.dispatch(request) == {"count": 0, "skipped": 2}
        data = store.dispatch({"op": "list", "favorite": True})
        assert data["items"][0]["content"] == "桌面版 🚀"
        assert data["items"][0]["tags"] == ["保留"]
        imported = other.export()["memories"]
        assert all(record["wing"] == "target" for record in imported)
        assert next(m for m in imported if m["content"] == "旧版")["metadata"]["priority"] == "high"


def test_invalid_backup_does_not_partially_import(send, tmp_path):
    file = tmp_path / "records.json"
    for invalid in ("{", '{"a":1}', '[{"content":"valid"},{"content":"  "}]'):
        file.write_text(invalid, encoding="utf-8")
        with pytest.raises(DesktopError):
            send("import", path=str(file))
        assert send("list")["count"] == 0
    with pytest.raises(DesktopError):
        send("export", path="relative.json")


def test_duplicate_and_blank_entries_leave_existing_data_intact(send):
    send("save", content="first")
    item = send("save", content="second")["item"]
    for changes in ({"content": "first"}, {"content": " "}, {"content": "test", "room": ""}):
        with pytest.raises(DesktopError):
            send("save", id=item["id"], **changes)
    assert {i["content"] for i in send("list")["items"]} == {"first", "second"}


def test_desktop_pipe_roundtrip_across_restarts(tmp_path):
    env = dict(os.environ, MEMPALACE_PATH=str(tmp_path / "独立 测试"), MEMPALACE_WING="demo")
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")

    def run(*requests):
        lines = [json.dumps(r, ensure_ascii=False) for r in requests]
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "mempalace_evolve.desktop"],
            input="\n".join(lines + ['{"op":"quit"}']) + "\n",
            capture_output=True,
            encoding="utf-8",
            env=env,
            timeout=60,
            check=True,
        )
        replies = list(map(json.loads, result.stdout.splitlines()))
        assert len(replies) == len(requests) + 1 and replies[-1]["ok"]
        return replies[:-1]

    bad, saved = run({"op": "bad"}, {"op": "save", "content": "中文\n测试"})
    assert not bad["ok"] and bad["error"]
    assert saved["ok"] and saved["item"]["content"] == "中文\n测试"
    found, health = run({"op": "list", "q": "中文"}, {"op": "health"})
    assert found["wing"] == "demo" and found["items"] == [saved["item"]]
    assert health["ok"] and health["message"]
