"""End-to-end memory changes, version history, scope and context."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from mempalace_evolve import MemPalace, StorageError
from mempalace_evolve.async_sdk import AsyncMemPalace
from mempalace_evolve.core import chroma_helper, dedup
from mempalace_evolve.core.evidence import historical
from mempalace_evolve.core.revisions import replaces
from mempalace_evolve.desktop import DesktopStore
from mempalace_evolve.exceptions import ValidationError


@pytest.mark.parametrize(
    "first,second",
    [
        ("每周三上午", "每周五上午"),
        ("允许", "不允许"),
        ("蓝色封面", "红色封面"),
        ("staging", "production"),
        ("上行", "下行"),
    ],
)
def test_near_identity_never_acknowledges_the_wrong_fact(palace, monkeypatch, first, second):
    def note(value):
        return (
            f"设备校准任务正在试运行，所有临时数据必须按维护手册中的要求处理。实验条件为{value}。"
        )

    old = palace.remember(note(first))
    monkeypatch.setattr(
        dedup,
        "find_similar_memories",
        lambda **kw: [
            {
                "id": old,
                "content": note(first),
                "similarity": 0.999,
            }
        ],
    )
    new = palace.remember(note(second))
    assert old != new
    assert palace.remember(note(second)) == new
    assert palace._get_collection().get(ids=[new])["documents"] == [note(second)]


@pytest.mark.parametrize(
    "old,new,expected",
    [
        ("认证用 Session 方案", "认证用 JWT 不用 Session", True),
        ("线上数据库使用 MySQL。", "线上数据库改用 PostgreSQL，不再使用 MySQL。", True),
        ("任务超时为 60 秒。", "任务超时为 90 秒。", True),
        ("设备允许自动启动", "设备不允许自动启动", True),
        ("客户端超时为 60 秒", "服务端超时为 90 秒", False),
        ("额度为 5 次", "额度为 5 天", False),
        ("登录用短信", "登录改用口令的建议尚未通过", False),
        ("甲组用东楼", "乙组改用西楼", False),
        ("用户偏好简洁回复", "用户偏好简洁回复并附图", False),
        ("允许在室内拍照", "允许在室外拍照", False),
    ],
)
def test_replacement_requires_evidence(old, new, expected):
    assert replaces(old, new) is expected


def test_failed_replacement_does_not_retire_the_working_setting(palace, monkeypatch):
    key = palace.remember("归档格式为 ZIP", room="config")
    monkeypatch.setattr(chroma_helper, "add_drawer", lambda *a, **kw: False)
    with pytest.raises(StorageError):
        palace.remember("归档格式改为 TAR", room="config")
    meta = palace._get_collection().get(ids=[key])["metadatas"][0]
    assert meta.get("status", "active") == "active"
    assert not meta.get("superseded_by_id")


def test_current_context_omits_old_value_but_history_is_searchable(palace):
    old = palace.remember("归档格式为 ZIP", room="config")
    new = palace.remember("归档格式改为 TAR", room="config")
    prev = palace._get_collection().get(ids=[old])["metadatas"][0]
    assert prev["superseded_by_id"] == new and "superseded_by" not in prev
    assert "TAR" in palace.context_for("当前归档格式")
    assert "ZIP" not in palace.context_for("当前归档格式")
    assert "ZIP" in palace.context_for("原先的归档格式")
    assert historical("以前的归档格式")
    assert not historical("以前的规则改了，现在的归档格式")
    assert palace.forget(new)
    assert palace.context_for("当前归档格式") == ""
    assert "TAR" not in json.dumps(palace.recall("归档格式"), ensure_ascii=False)


def test_context_is_stricter_than_browsing_and_does_not_touch_excluded_records(tmp_palace):
    with MemPalace(tmp_palace, wing="red") as red, MemPalace(tmp_palace, wing="blue") as blue:
        red.remember("部署报错 APP-45 后改用备用服务器", room="errors")
        assert blue.recall("部署报错 APP-45")
        assert not blue.context_for("部署报错 APP-45")
        blue.remember("订单导出失败 ERR-515，重新连接后可重试。")
        assert not blue.context_for("ERR-551 订单导出失败怎么办？")
        assert not blue.context_for("电影票在哪买？")
        assert blue.context_for("ERR-515")
        assert not blue.context_for("ERR-515", max_tokens=2)


def test_forget_also_removes_automatic_replacement_previews_from_prior_versions(palace):
    old = palace.remember("旧联系地点", room="notes")
    parallel = palace.remember("其他用途的笔记", room="general")
    replacement = "内部新的会面地点"
    key = palace.remember(replacement, room="notes")
    annotation = {
        "status": "superseded",
        "superseded_at": "2024-07-05T09:00:00Z",
        "superseded_by": replacement,
    }
    col = palace._get_collection()
    col.update(ids=[old, parallel], metadatas=[annotation, annotation.copy()])
    assert palace.forget(key)
    assert not col.get(ids=[old])["metadatas"][0].get("superseded_by")
    assert col.get(ids=[parallel])["metadatas"][0]["superseded_by"] == replacement


def test_revision_keeps_identity_history_and_expiry(tmp_palace):
    old = "活动地点在城南礼堂"
    new = "活动地点改到北门剧院"
    with MemPalace(tmp_palace, wing="book") as p:
        key = p.remember(old, room="meetings", tags=["值日"], ttl=3600)
        before = p._get_collection().get(ids=[key])["metadatas"][0]
        assert p.revise(key, new, expected_content=old)
        assert not p.revise(key, "不应覆盖", expected_content=old)
        assert p.revise(key, new, expected_content=new)
        assert p.remember(new, room="meetings") == key
    with MemPalace(tmp_palace, wing="other") as p:
        assert not p.revise(key, old, expected_content=new)
    with MemPalace(tmp_palace, wing="book") as p:
        store = DesktopStore(p)
        _, body, meta = store._get(key)
        assert body == new and meta["tags"] == "值日"
        assert all(
            before[k] == meta[k] for k in ("expire_at", "wing", "room", "filed_at", "source_file")
        )
        assert store.dispatch({"op": "history", "id": key})["count"] == 1
        assert p.forget(key)
        same = p.remember(old, room="meetings")
        assert store.dispatch({"op": "history", "id": same})["count"] == 0


def test_revision_compare_and_swap_across_clients(tmp_palace):
    with MemPalace(tmp_palace, wing="a") as first, MemPalace(tmp_palace, wing="a") as second:
        key = first.remember("颜色偏好是深蓝色")

        def save(pair):
            client, text = pair
            return client.revise(key, text, expected_content="颜色偏好是深蓝色")

        with ThreadPoolExecutor(2) as pool:
            ok = list(pool.map(save, [(first, "选择白色"), (second, "选择绿色")]))
        assert sorted(ok) == [False, True]
        assert DesktopStore(first)._get(key)[1] == ("选择白色" if ok[0] else "选择绿色")
        assert DesktopStore(second).dispatch({"op": "history", "id": key})["count"] == 1


def test_revision_rejects_empty_duplicate_missing_and_expired(palace):
    key = palace.remember("A")
    palace.remember("B")
    with pytest.raises(ValidationError):
        palace.revise(key, "", expected_content="A")
    assert not palace.revise("missing", "C", expected_content="A")
    assert not palace.revise(key, "B", expected_content="A")
    palace._get_collection().update(ids=[key], metadatas=[{"expire_at": 1.0}])
    assert not palace.revise(key, "C", expected_content="A")


async def test_async_edit_and_forget(tmp_palace):
    async with AsyncMemPalace(tmp_palace) as p:
        key = await p.remember("原文")
        assert await p.revise(key, "新内容", expected_content="原文")
        assert "新内容" in await p.context_for("新内容", limit=1, max_tokens=100)
        assert not await p.context_for("新内容", limit=1, max_tokens=1)
        assert await p.forget(key)


def test_rest_revision_and_context(tmp_palace):
    from fastapi.testclient import TestClient
    from mempalace_evolve.adapters.rest_api import create_app

    with TestClient(create_app(tmp_palace, wing="t")) as http:
        key = http.post("/remember", json={"content": "偏好黑色边框"}).json()["drawer_id"]
        req = {"memory_id": key, "content": "偏好蓝色边框", "expected_content": "偏好黑色边框"}
        assert http.post("/revise", json=req).json()["updated"]
        assert not http.post("/revise", json=req).json()["updated"]
        assert "蓝色" in http.post("/context_for", json={"query": "边框"}).json()["context"]
        assert http.post("/revise", json={"memory_id": key}).status_code == 422


async def test_mcp_revision_and_context(tmp_palace):
    from fastmcp import Client
    from mempalace_evolve.adapters.mcp_server import create_mcp_server

    async with Client(create_mcp_server(palace_path=tmp_palace, wing="t")) as client:

        async def call(tool, params):
            result = await client.call_tool(tool, params)
            return getattr(result, "content", result)[0].text

        key = json.loads(await call("remember", {"content": "排版要求为左对齐"}))["id"]
        assert json.loads(
            await call(
                "revise",
                {
                    "memory_id": key,
                    "expected_content": "排版要求为左对齐",
                    "content": "排版要求为右对齐",
                },
            )
        )["updated"]
        assert "右对齐" in await call("context_for", {"query": "排版要求"})


def test_shared_service_edits_visible_and_refresh_desktop(tmp_path, monkeypatch):
    from mempalace_evolve.local_service import DesktopClient

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "runtime"))
    with closing(DesktopClient(tmp_path / "data", wing="a")) as client:
        key = client.remember("订单索引按时间排序")
        start = client.dispatch({"op": "service_status"})["revision"]
        assert client.revise(key, "订单索引按金额排序", expected_content="订单索引按时间排序")
        assert client.dispatch({"op": "service_status"})["revision"] > start
        assert "金额" in client.context_for("订单索引")
