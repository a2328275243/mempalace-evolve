"""Project state, conflict safety and stable corrections over real Chroma stores."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from mempalace_evolve import MemPalace
from mempalace_evolve.desktop import DesktopStore
from mempalace_evolve.exceptions import ValidationError

A = "默认超时设为 20 秒"
B = "默认超时改为 50 秒"


def test_reactivating_old_text_restores_latest_fact_and_survives_restart(tmp_palace):
    with MemPalace(tmp_palace, wing="alpha") as p:
        x = p.remember(A, room="config")
        y = p.remember(B, room="config")
        assert x != y
        assert p.remember(A, room="config") == y
        assert p.remember(A, room="config") == y
        assert "20 秒" in p.context_for("现在默认超时是多少？")
        assert "50 秒" not in p.context_for("现在默认超时是多少？")
    with MemPalace(tmp_palace, wing="alpha") as p:
        versions = p.version_history(x)
        assert versions["count"] == 3
        assert [r["content"] for r in versions["items"]] == [A, B, A]
        assert [r["current"] for r in versions["items"]] == [True, False, False]
        assert all(h["to"] for h in versions["items"][1:])
        mid = versions["items"][1]
        assert p.restore_version(x, mid["version_id"], expected_revision=versions["revision"])[
            "updated"
        ]
        assert not p.restore_version(x, mid["version_id"], expected_revision=versions["revision"])[
            "updated"
        ]
        assert p.version_history(y)["count"] == 4
        assert "50 秒" in p.context_for("现在默认超时是多少？")


def test_explicit_revision_can_equal_historical_body(palace):
    old = palace.remember(A, room="config")
    current = palace.remember(B, room="config")
    assert palace.revise(current, A, expected_content=B)
    assert not palace.revise(current, "过期草稿", expected_content=B)
    assert palace.memory_info(current)["correction_count"] == 1
    assert palace.version_history(old)["count"] == 3
    palace.consolidate()
    assert palace.version_history(current)["count"] == 3


def test_legacy_links_are_understood_without_changing_original_notes(palace):
    one, two = palace.batch_remember([{"content": x, "room": "config"} for x in (A, B)]).ids
    palace._get_collection().update(
        ids=[one], metadatas=[{"status": "superseded", "superseded_by_id": two}]
    )
    assert len(palace.version_history(two)["items"]) == 2
    assert palace.revise(two, A, expected_content=B)
    assert palace.recall("当前超时", limit=1)[0]["id"] == two


def test_inference_never_supersedes_or_reactivates_a_fact(palace):
    first = palace.remember(
        A, room="config", metadata={"source_type": "user", "verification": "confirmed"}
    )
    guess = palace.remember(B, room="config", metadata={"source_type": "assistant_inference"})
    assert palace.memory_info(first)["status"] == "confirmed"
    assert palace.memory_info(guess)["status"] == "pending"
    assert "50 秒" not in palace.context_for("现在默认超时是多少？")
    assert "20 秒" in palace.context_for("现在默认超时是多少？")
    assert palace.review_queue()["review"][0]["id"] == guess


def test_explicit_conflict_resolution_is_guarded(palace):
    one = palace.remember("数据库：SQLite", room="decisions")
    two = palace.remember("数据库：PostgreSQL", room="decisions")
    c = palace.review_queue()["conflicts"][0]
    assert not c["resolved_by_trust"]
    ctx = palace.context_for("现在的数据库")
    assert "待确认" in ctx and "SQLite" not in ctx and "PostgreSQL" not in ctx
    assert palace.revise(one, "数据库：MySQL", expected_content="数据库：SQLite")
    assert not palace.resolve_conflict(c["conflict_id"], two)["updated"]
    assert "MySQL" in palace.context_for("数据库") and "PostgreSQL" not in palace.context_for(
        "数据库"
    )
    newer = palace.review_queue()["conflicts"][0]
    assert newer["resolved_by_trust"]
    assert palace.resolve_conflict(newer["conflict_id"], two)["updated"]
    assert not palace.review_queue()["conflicts"]
    assert "PostgreSQL" in palace.context_for("当前数据库")
    assert "MySQL" not in palace.context_for("当前数据库")
    assert palace.memory_info(one)["status"] == "superseded"


def test_exact_fact_scope_and_room_determine_the_conflict_group(palace):
    for env in ("testing", "production"):
        palace.remember(
            "使用标准配置", room="config", metadata={"fact_key": "runtime", "fact_scope": env}
        )
    palace.remember(
        "项目交付版本", room="decisions", metadata={"fact_key": "runtime", "fact_scope": "testing"}
    )
    assert not palace.review_queue()["conflicts"]
    palace.remember(
        "改用备用方案", room="config", metadata={"fact_key": "runtime", "fact_scope": "production"}
    )
    problem = palace.review_queue()["conflicts"][0]
    assert problem["scope"] == "production" and len(problem["items"]) == 2
    assert palace.count_memories() == 4


@pytest.mark.parametrize(
    "origin",
    ["code", "config", "test_run", "user", "assistant_inference", "assistant_summary", "document"],
)
def test_provenance_and_confirmation(palace, origin):
    key = palace.remember("端口规则使用 TCP-492", metadata={"source_type": origin})
    row = palace.recall("TCP-492")[0]
    assert row["explanation"]["authority"]["source_type"] == origin
    if origin.startswith("assistant"):
        assert not palace.context_for("TCP-492")
    before = palace.memory_info(key)
    assert palace.feedback(key, "confirm", expected_revision=before["revision"])["updated"]
    assert not palace.feedback(key, "reject", expected_revision=before["revision"])["updated"]
    assert palace.memory_info(key)["last_verified_at"]
    assert palace.context_for("TCP-492")


def test_user_feedback_is_separate_from_exposure(palace):
    key = palace.remember("应用入口地址使用 APP-8288")

    def meta():
        return palace._get_collection().get(ids=[key])["metadatas"][0]

    orig = meta()["last_accessed"]
    q = "APP-8288"
    for _ in range(3):
        palace.recall(q)
    assert "APP-8288" in palace.preview_context(q)["text"]
    assert palace.memory_info(key)["injection_count"] == 0
    assert palace.context_for(q)
    s = palace.memory_info(key)
    assert (s["retrieval_count"], s["injection_count"], s["useful_count"]) == (3, 1, 0)
    assert meta()["last_accessed"] == orig
    score = palace.recall(q)[0]["_score"]
    assert palace.feedback(key, "useful")["useful_count"] == 1
    assert palace.recall(q)[0]["_score"] > score
    assert meta()["last_accessed"] != orig
    palace.feedback(key, "reject")
    assert not palace.recall(q, threshold=1)
    assert not palace.context_for(q)
    assert palace.feedback(key, "confirm")["rejection_count"] == 1
    assert palace.context_for(q)
    assert palace.forget(key)
    next_key = palace.remember("应用入口地址使用 APP-8288")
    assert palace.memory_info(next_key)["retrieval_count"] == 0


def test_preview_conflicts_do_not_reinforce_either_claim(palace):
    ids = [palace.remember(f"默认语言：{s}", room="preferences") for s in ("中文", "English")]
    plan = palace.preview_context("默认语言")
    assert plan["conflicts"] == 1 and not plan["items"]
    assert all(palace.memory_info(k)["injection_count"] == 0 for k in ids)


def test_checkpoint_merge_is_explicit_and_excludes_guessed_completion(tmp_palace):
    with MemPalace(tmp_palace, wing="reports") as p:
        p.remember("使用中文", room="preferences")
        p.remember(
            "已经全部完成", room="completed", metadata={"source_type": "assistant_inference"}
        )
        before = p.resume_project()
        assert "completed" not in before["fields"]
        res = p.save_checkpoint(
            {"goal": "周报", "progress": "数据核对", "next_steps": "制作图表", "blockers": "缺报价"}
        )
        assert res["updated"]
        assert not p.save_checkpoint({"goal": "旧稿"})["updated"]
    with MemPalace(tmp_palace, wing="reports") as p:
        card = p.resume_project()
        assert card["revision"] == res["revision"]
        assert card["fields"]["constraints"] == "使用中文"
        assert "缺报价" in p.context_for("继续上次的项目")
        assert "已经全部完成" not in p.context_for("继续")
        assert "制作图表" in p.context_for("resume project")
        assert len(p.context_for("继续", max_tokens=30)) <= 30
        with pytest.raises(ValidationError):
            p.save_checkpoint({"unsupported": "anything"})
        assert p.save_checkpoint({}, expected_revision=card["revision"])["updated"]
        assert "周报" not in p.context_for("继续")
    with MemPalace(tmp_palace, wing="others") as p:
        assert not p.resume_project()["fields"]


def test_checkpoints_reject_simultaneous_lost_update(tmp_palace):
    with MemPalace(tmp_palace, wing="a") as a, MemPalace(tmp_palace, wing="a") as b:
        token = a.save_checkpoint({"goal": "init"})["revision"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(
                pool.map(
                    lambda c: c.save_checkpoint({"goal": str(c is a)}, expected_revision=token),
                    [a, b],
                )
            )
        assert sum(r["updated"] for r in results) == 1
        assert a.resume_project()["fields"]["goal"] in ("True", "False")


def test_strict_graph_and_shared_notes_separate_live_clients(tmp_palace):
    with MemPalace(tmp_palace, wing="A") as a, MemPalace(tmp_palace, wing="B") as b:
        a.add_fact("灯塔", "颜色", "红色")
        assert "红色" in str(b.query_entity("灯塔"))
        key = b.remember("告警码 EVT-721 的处理流程", room="errors")
        assert a.recall("EVT-721")
        b.configure_project(strict=True)
        assert not a.recall("EVT-721")
        assert "红色" not in str(b.query_entity("灯塔"))
        b.add_fact("灯塔", "颜色", "蓝色")
        assert "蓝色" not in str(a.query_entity("灯塔"))
        with pytest.raises(ValidationError):
            b.set_sharing(key, "shared")
        b.configure_project(strict=False)
        assert a.recall("EVT-721")
        assert "蓝色" not in str(b.query_entity("灯塔"))
        b.configure_project(strict=True)
        assert "蓝色" in str(b.query_entity("灯塔"))


def test_move_chain_then_allow_only_explicit_sharing(tmp_palace):
    with MemPalace(tmp_palace, wing="A") as a, MemPalace(tmp_palace, wing="B") as b:
        b.configure_project(strict=False)
        first = a.remember(A, room="config")
        k = a.remember(B, room="config")
        assert a.revise(k, "默认超时设为 30 秒", expected_content=B)
        store = DesktopStore(a)
        assert store.dispatch({"op": "project_move", "target": "B", "id": k})["moved"] == 2
        assert not a.recall("默认超时")
        with pytest.raises(ValidationError):
            a.version_history(first)
        assert b.version_history(k)["count"] == 3
        assert b.set_sharing(k, "shared")["updated"]
        assert a.recall("默认超时")
        assert not a.context_for("默认超时")
        b.set_sharing(k, "private")
        assert not a.recall("默认超时")


def test_rest_and_mcp_handoff_and_feedback(tmp_palace):
    from fastapi.testclient import TestClient
    from mempalace_evolve.adapters.rest_api import create_app

    with TestClient(create_app(tmp_palace, wing="a")) as http:
        key = http.post("/remember", json={"content": "样品编号 REF-41"}).json()["drawer_id"]
        info = http.get("/memory_info/" + key).json()
        assert (
            http.post(
                "/feedback",
                json={"memory_id": key, "action": "useful", "expected_revision": info["revision"]},
            ).json()["useful_count"]
            == 1
        )
        assert http.get("/version_history/" + key).json()["count"] == 1
        assert http.post("/save_checkpoint", json={"fields": {"goal": "评审"}}).json()["updated"]
        assert http.get("/resume_project").json()["fields"]["goal"] == "评审"
        assert http.post("/preview_context", json={"query": "继续"}).json()["mode"] == "resume"
        assert http.get("/memory_info/not-found").status_code == 422


async def test_mcp_handoff_and_conflict(tmp_palace):
    from fastmcp import Client
    from mempalace_evolve.adapters.mcp_server import create_mcp_server

    async with Client(create_mcp_server(tmp_palace, wing="mcp")) as client:

        async def call(tool, **args):
            r = await client.call_tool(tool, args)
            return json.loads(getattr(r, "content", r)[0].text)

        for value in ("甲组", "乙组"):
            await call("remember", content="负责小组：" + value, room="decisions")
        group = (await call("review_queue"))["conflicts"][0]
        key = group["items"][0]["id"]
        assert (await call("resolve_conflict", conflict_id=group["conflict_id"], selected_id=key))[
            "updated"
        ]
        assert (await call("version_history", memory_id=key))["count"] == 2
        assert (await call("save_checkpoint", fields={"goal": "生成周报"}))["updated"]
        assert (await call("resume_project"))["fields"]["goal"] == "生成周报"


def test_switch_one_shared_desktop_does_not_retarget_other_clients(tmp_path, monkeypatch):
    from mempalace_evolve.local_service import DesktopClient

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "run"))
    with (
        closing(DesktopClient(tmp_path / "db", "red")) as a,
        closing(DesktopClient(tmp_path / "db", "red")) as b,
    ):
        a.dispatch({"op": "project_create", "target": "blue", "strict": True})
        assert a.wing == "blue" and b.wing == "red"
        a.remember("只在蓝组展示")
        assert not b.recall("蓝组")
        assert a.dispatch({"op": "projects"})["strict"]
        a.dispatch({"op": "project_switch", "target": "global"})
        assert a.wing == "global"


def test_in_place_corrections_recall_original_and_previous(palace):
    key = palace.remember("归档格式为 ZIP", room="config")
    assert palace.revise(key, "归档格式为 TAR", expected_content="归档格式为 ZIP")
    assert palace.revise(key, "归档格式为 ZST", expected_content="归档格式为 TAR")
    assert "ZIP" in palace.context_for("最初的归档格式")
    assert "TAR" in palace.context_for("上一个版本的归档格式")
    assert "ZST" in palace.context_for("现在的归档格式")
    assert "TAR" not in palace.context_for("现在的归档格式")


def test_outdated_manual_fields_do_not_leak_to_resume_payload(palace):
    palace.save_checkpoint({"decisions": "数据库：Alpha", "progress": "检查发布条件"})
    palace.remember("数据库：Beta", room="decisions")
    palace.remember("数据库：Gamma", room="decisions")
    result = palace.resume_project()
    assert result["outdated_fields"] == ["decisions"]
    assert all(s not in str(result) for s in ("Alpha", "Beta", "Gamma"))
    assert DesktopStore(palace).dispatch({"op": "resume"})["manual"]["decisions"] == "数据库：Alpha"
    assert "检查发布条件" in result["text"]


def test_negative_feedback_also_masks_duplicate_handoff_claim(palace):
    key = palace.remember("会议定在车站", room="decisions")
    palace.save_checkpoint({"decisions": "会议定在车站"})
    palace.feedback(key, "reject")
    assert "会议定在车站" not in str(palace.resume_project())


def test_automatic_relations_respect_review_and_withdrawals(palace):
    palace.add_fact("手工记录", "使用", "纸张")
    palace.remember("待验证产品 使用 实验数据库", metadata={"source_type": "assistant_inference"})
    palace.remember("已撤销产品 使用 老存储", metadata={"verification": "rejected"})
    key = palace.remember("示例产品 使用 新存储")
    palace.consolidate()
    assert "新存储" in str(palace.query_entity("示例产品"))
    assert not palace.query_entity("待验证产品")
    assert not palace.query_entity("已撤销产品")
    palace.feedback(key, "reject")
    assert not palace.query_entity("示例产品")
    assert "纸张" in str(palace.query_entity("手工记录"))


def test_machine_inference_and_explicit_source_survive_batch(palace):
    notes = [
        {
            "room": "config",
            "content": "启用标准缓存",
            "metadata": {"fact_key": "缓存", "fact_scope": scope},
        }
        for scope in ("本地", "线上", "本地")
    ]
    result = palace.batch_remember(notes)
    assert result.stored == 2 and result.duplicates == 1
    assert result.ids[0] == result.ids[2] and result.ids[0] != result.ids[1]


def test_pending_guesses_cannot_restore_or_cross_project(tmp_palace):
    with MemPalace(tmp_palace, wing="a") as a, MemPalace(tmp_palace, wing="b") as b:
        note = a.remember(
            "推测应该用 MSG-307", room="errors", metadata={"source_type": "assistant_inference"}
        )
        assert not b.recall("MSG-307")
        assert not a.context_for("MSG-307")
        assert a.feedback(note, "confirm")["updated"]
        assert b.recall("MSG-307")[0]["id"] == note
        assert a.feedback(note, "reject")["updated"]
        assert not b.recall("MSG-307")


def test_scoped_fact_answers_respect_explicit_environment(palace):
    ids = []
    for env, val in [("测试环境", "SQLite"), ("生产环境", "PostgreSQL")]:
        ids.append(palace.remember("数据库：" + val, room="config", metadata={"fact_scope": env}))
    assert not palace.review_queue()["conflicts"]
    for mode in ("hybrid", "deep", "bm25"):
        rows = palace.recall("生产环境数据库", mode=mode)
        assert [r["id"] for r in rows] == [ids[1]]
    s = palace.context_for("测试环境数据库")
    assert "测试环境" in s and "SQLite" in s and "PostgreSQL" not in s
    both = palace.context_for("数据库")
    assert "生产环境" in both and "测试环境" in both
    assert "生产环境" in palace.resume_project()["text"]


def test_incorrect_revision_and_duplicate_destination_preserve_both_projects(tmp_palace):
    from mempalace_evolve.desktop import DesktopError

    with MemPalace(tmp_palace, wing="east") as e, MemPalace(tmp_palace, wing="west") as w:
        k = e.remember("版本类型为正式版")
        z = w.remember("版本类型为正式版")
        req = {"op": "project_move", "target": "west", "id": k}
        store = DesktopStore(e)
        with pytest.raises(DesktopError):
            store.dispatch(req)
        assert w.forget(z)
        w.configure_project(strict=True)
        with pytest.raises(DesktopError):
            store.dispatch({**req, "expected_revision": "outdated"})
        assert e.count_memories() == 1 and w.count_memories() == 0


def test_desktop_cannot_fork_a_retired_version(palace):
    from mempalace_evolve.desktop import DesktopError

    target = palace.remember(A, room="config")
    active = palace.remember(B, room="config")
    db = DesktopStore(palace)
    with pytest.raises(DesktopError, match="替代"):
        db.dispatch(dict(op="save", id=target, content="不应成为新事实", room="config"))
    history = palace.version_history(target)
    assert [r["id"] for r in history["items"] if r["current"]] == [active]
    previous = next(r for r in history["items"] if r["id"] == target)
    result = db.dispatch(
        dict(
            op="restore_version",
            id=target,
            version_id=previous["version_id"],
            expected_revision=history["revision"],
        )
    )
    assert result["updated"]
    assert db._get(active)[1] == A


def test_explicit_confirmed_and_unconfirmed_sources_survive_resolution(palace):
    accepted = palace.remember(
        "服务端口：8010",
        room="config",
        metadata={"source_type": "test_run", "verification": "confirmed"},
    )
    guess = palace.remember(
        "服务端口：8020", room="config", metadata={"source_type": "assistant_inference"}
    )
    assert "8010" in palace.context_for("当前服务端口")
    assert "8020" not in palace.context_for("当前服务端口")
    pending = palace.review_queue()["conflicts"][0]
    assert pending["resolved_by_trust"]
    assert palace.resolve_conflict(pending["conflict_id"], accepted)["updated"]
    assert palace.memory_info(guess)["status"] == "superseded"
    assert not palace.review_queue()["conflicts"]
