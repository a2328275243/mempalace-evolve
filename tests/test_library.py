"""Integration checks for the local desktop journal using real Chroma and SQLite."""

from datetime import date, datetime, timedelta, timezone

import pytest

from mempalace_evolve import MemPalace
from mempalace_evolve.desktop import DesktopError, DesktopStore


@pytest.fixture
def api(palace):
    store = DesktopStore(palace)

    def send(op, **kwargs):
        return store.dispatch(dict(op=op, **kwargs))

    return send


def _meta(palace, key):
    return palace._collection.get(ids=[key], include=["metadatas"])["metadatas"][0]


def test_history_revert_and_duplicate_protection(api, palace):
    key = palace.remember("数据库使用 SQLite", source="alpha.txt", ttl=3600)
    api("save", id=key, content="数据库使用 PostgreSQL", tags=["架构"], favorite=True, room="项目")
    version = api("history", id=key)["items"][0]
    assert version["content"] == "数据库使用 SQLite"
    assert version["favorite"] is False and version["room"] == "general"
    api("revert", id=key, version=version["version"])
    assert api("list")["items"][0]["content"] == version["content"]
    assert _meta(palace, key)["source_file"] == "alpha.txt"
    assert "expire_at" in _meta(palace, key)
    assert "favorite" not in _meta(palace, key)
    assert "tags" not in _meta(palace, key)
    backwards = api("history", id=key)["items"]
    assert len(backwards) == 2 and backwards[0]["favorite"]
    api("save", content=backwards[0]["content"], room="项目")
    with pytest.raises(DesktopError, match="已有"):
        api("revert", id=key, version=backwards[0]["version"])
    assert len(api("history", id=key)["items"]) == 2


def test_no_history_for_noop_or_failed_edit(api, palace, monkeypatch):
    key = api("save", content="不变")["item"]["id"]
    api("save", id=key, content="不变", tags=[], favorite=False)
    assert not api("history", id=key)["items"]

    def fail(**kwargs):
        raise OSError("write failed")

    monkeypatch.setattr(palace._collection, "update", fail)
    with pytest.raises(OSError):
        api("save", id=key, content="失败")
    assert not api("history", id=key)["items"]
    assert api("list")["items"][0]["content"] == "不变"


def test_auxiliary_log_failure_does_not_hide_live_notes(api, monkeypatch):
    from mempalace_evolve import library

    def fail(*args):
        raise OSError("activity log unavailable")

    monkeypatch.setattr(library, "_db", fail)
    key = api("save", content="可读")["item"]["id"]
    assert api("list")["items"][0]["id"] == key


def test_trash_restore_and_purge_include_history(api, palace):
    note = api("save", content="第一版")["item"]
    key = note["id"]
    api("save", id=key, content="第二版", favorite=True, tags=["笔记"])
    tombstone = api("delete", id=key)["id"]
    assert api("list")["count"] == 0 and not palace.recall("第二版")
    deleted = api("list_trash")["items"][0]
    assert deleted["id"] == tombstone and deleted["original_id"] == key
    assert deleted["tags"] == ["笔记"] and deleted["favorite"]
    with pytest.raises(DesktopError):
        api("history", id=key)
    assert api("restore", id=tombstone)["id"] == key
    assert api("history", id=key)["items"][0]["content"] == "第一版"
    assert api("list")["items"][0]["tags"] == ["笔记"]
    tombstone = api("delete", id=key)["id"]
    with pytest.raises(DesktopError):
        api("purge_trash", id="missing")
    assert api("list_trash")["count"] == 1
    api("purge_trash", id=tombstone)
    assert api("list_trash")["count"] == 0
    with pytest.raises(DesktopError):
        api("restore", id=tombstone)
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(palace.path / "library.sqlite3")) as db:
        assert db.execute("SELECT COUNT(*) FROM versions").fetchone()[0] == 0


def test_reused_sdk_id_cannot_overwrite_existing_content(api, palace):
    key = palace.remember("legacy")
    api("save", id=key, content="updated")
    entry = api("delete", id=key)["id"]
    assert palace.remember("legacy") == key
    assert api("history", id=key)["count"] == 0
    restored = api("restore", id=entry)["id"]
    assert restored != key
    assert api("history", id=restored)["count"] == 1
    assert {n["content"] for n in api("list")["items"]} == {"legacy", "updated"}
    entry = api("delete", id=restored)["id"]
    api("save", content="updated")
    with pytest.raises(DesktopError, match="已有"):
        api("restore", id=entry)
    assert api("list_trash")["count"] == 1


def test_failed_deletion_retains_the_live_record_and_revisions(api, palace, monkeypatch):
    key = api("save", content="before")["item"]["id"]
    api("save", id=key, content="after")
    monkeypatch.setattr(palace, "forget", lambda *_: False)
    with pytest.raises(DesktopError, match="移入"):
        api("delete", id=key)
    assert api("list_trash")["count"] == 0
    assert api("list")["items"][0]["content"] == "after"
    assert api("history", id=key)["count"] == 1


def test_dashboard_uses_local_creation_dates_and_persistent_events(api, palace):
    now = datetime.now(timezone.utc)
    palace.remember("outside window", metadata={"filed_at": (now - timedelta(days=9)).isoformat()})
    note = api("save", content="中文", room="计划", favorite=True)["item"]
    api("save", id=note["id"], content="中文更新", room="计划", favorite=True)
    api("list", q="中文", track=True)
    with MemPalace(palace.path, wing=palace.wing) as reopened:
        report = DesktopStore(reopened).dispatch({"op": "dashboard"})
    assert report["count"] == report["room_count"] == 2
    assert report["week_count"] == report["versions"] == report["favorites"] == 1
    assert report["storage_bytes"] > 0
    assert report["recent"][0]["content"] == "中文更新"
    assert report["trend"][0]["date"] == (date.today() - timedelta(days=6)).isoformat()
    assert len(report["trend"]) == 7
    assert report["trend"][-1]["count"] == 1
    assert report["week_events"] == report["trend"][-1]["events"] == 3
    assert report["activity"][0]["action"] == "搜索记忆"
    assert "中文" not in str(report["activity"])


def test_evolution_preview_manual_conflicts_and_undo(api, palace):
    early = api("save", content="数据库：SQLite", room="决策")["item"]["id"]
    api("save", content="数据库：PostgreSQL", room="决策")
    starred = api("save", content="保留原文", favorite=True)["item"]["id"]
    api("save", content="测试")
    preview = api("evolution")
    assert {"conflict", "favorite", "noise"} == {p["kind"] for p in preview["items"]}
    assert preview["auto"] is False and not preview["logs"]
    assert "enhanced_importance" not in _meta(palace, early)
    run = api("evolve", token=preview["token"], ids=[early])
    assert run["count"] == 1
    assert _meta(palace, early)["enhanced_importance"] == 0.15
    assert "enhanced_importance" not in _meta(palace, starred)
    assert api("evolution")["logs"][0]["can_undo"]
    api("undo_evolve", id=run["id"])
    assert "enhanced_importance" not in _meta(palace, early)
    assert api("evolution")["logs"][0]["undone"]
    with pytest.raises(DesktopError):
        api("undo_evolve", id=run["id"])


def test_do_not_overwrite_intervening_edits(api, palace):
    key = api("save", content="first", favorite=True)["item"]["id"]
    preview = api("evolution")
    api("save", id=key, content="second", favorite=True)
    with pytest.raises(DesktopError, match="失效"):
        api("evolve", token=preview["token"])
    with pytest.raises(DesktopError):
        api("evolve", ids=["wrong"])
    assert not api("evolution")["logs"]
    run = api("evolve")
    api("save", id=key, content="third", favorite=True)
    assert not api("evolution")["logs"][0]["can_undo"]
    with pytest.raises(DesktopError):
        api("undo_evolve", id=run["id"])
    assert api("list")["items"][0]["content"] == "third"


def test_undo_does_not_clobber_new_access_counters(api, palace):
    key = api("save", content="跨应用检索测试", favorite=True)["item"]["id"]
    run = api("evolve")
    palace._collection.update(ids=[key], metadatas=[{"recall_count": 4}])
    assert palace.recall("跨应用检索测试")
    assert api("evolution")["logs"][0]["can_undo"]
    api("undo_evolve", id=run["id"])
    assert _meta(palace, key)["recall_count"] == 4
    assert "enhanced_importance" not in _meta(palace, key)


def test_bulk_cleanup_and_undo_restore_expired_status(api, palace):
    to_expire = palace.remember("expired note")
    palace._collection.update(ids=[to_expire], metadatas=[{"expire_at": 1.0}])
    a = api("save", content="one")["item"]["id"]
    api("save", content=" one ", favorite=True)
    preview = api("evolution")
    assert {p["kind"] for p in preview["items"]} == {"duplicate", "expired", "favorite"}
    run = api("evolve", token=preview["token"])
    assert run["count"] == 3
    assert api("list")["count"] == 1 and api("list")["favorites"] == 1
    assert {i["original_id"] for i in api("list_trash")["items"]} == {a, to_expire}
    api("undo_evolve", id=run["id"])
    assert api("list")["count"] == 2
    assert _meta(palace, to_expire)["expire_at"] == 1.0
    assert api("list_trash")["count"] == 0
    run = api("evolve", ids=[to_expire])
    entry = api("list_trash")["items"][0]
    assert entry["expired"] is True
    api("restore", id=entry["id"])
    assert api("list")["count"] == 3 and "expire_at" not in _meta(palace, to_expire)
    with pytest.raises(DesktopError):
        api("undo_evolve", id=run["id"])


def test_automatic_only_updates_weights_and_is_throttled(api, palace):
    key = api("save", content="important", favorite=True)["item"]["id"]
    old = api("save", content="过时", room="历史")["item"]["id"]
    palace._collection.update(ids=[old], metadatas=[{"expire_at": 1.0}])
    api("save", content=" 同文")
    api("save", content="同文")
    api("list")
    assert "enhanced_importance" not in _meta(palace, key)
    api("evolve", auto=True)
    api("list")
    assert _meta(palace, key)["enhanced_importance"] == 0.9
    assert not api("list_trash")["items"]
    preview = api("evolution")
    assert preview["auto"] and preview["logs"][0]["count"] == 1
    api("undo_evolve", id=preview["logs"][0]["id"])
    api("list")
    assert "enhanced_importance" not in _meta(palace, key)
    assert not api("evolve", auto=False)["auto"]


def test_every_operation_stays_within_selected_wing(api, palace):
    key = api("save", content="private")["item"]["id"]
    api("save", id=key, content="private 2", favorite=True)
    version = api("history", id=key)["items"][0]["version"]
    run = api("evolve")
    archived = api("delete", id=key)["id"]
    with MemPalace(palace.path, wing="other") as other:
        access = DesktopStore(other).dispatch
        assert access({"op": "list_trash"})["count"] == 0
        assert access({"op": "dashboard"})["count"] == 0
        assert not access({"op": "evolution"})["logs"]
        for request in [
            {"op": "history", "id": key},
            {"op": "revert", "id": key, "version": version},
            {"op": "purge_trash", "id": archived},
            {"op": "restore", "id": archived},
            {"op": "undo_evolve", "id": run["id"]},
            {"op": "evolve", "ids": [key]},
        ]:
            with pytest.raises(DesktopError):
                access(request)
    assert api("list_trash")["count"] == 1
