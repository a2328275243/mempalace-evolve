"""Reproducible synthetic continuity, churn, backup and conflict scenarios."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import time
import tempfile

from .long_memory import WORK, child, save


def _fields(i):
    return {
        "goal": "完成潮汐观测报告",
        "progress": f"整理第{i:03d}站样本",
        "completed": f"已核验批次 S-{i:03d}",
        "next_steps": f"补测工位 N-{i + 1:03d}",
        "blockers": "桥上采样点等待许可",
        "verification": f"抽检已通过 {100 + i} 个样本",
    }


def _note(i):
    return f"归档机的清理周期为 {1 + i % 17} 天，批号 ARC-{i:04d}。"


def session(cls, path, step):
    with cls(path, wing="tide", llm_enabled=False) as p:
        if step == 0:
            p.remember(
                "潮汐项目必须离线运行。",
                room="constraints",
                metadata={"source_type": "user", "user_confirmed": True},
            )
            p.remember(
                "所有许可都已获批。",
                room="completed",
                metadata={"source_type": "assistant_inference"},
            )
            p.remember("潮位计算采用统一基准。", room="decisions", metadata={"source_type": "user"})
            with cls(path, wing="weather", llm_enabled=False) as other:
                other.remember("气象专用秘密标记 W-171。", room="constraints")
                other.save_checkpoint({"goal": "气象试验"})
        prev = p.resume_project()
        if step:
            prompt = p.context_for("继续上次的项目")
            expected = _fields(step - 1)
            assert all(prev["fields"].get(k) == v and v in prompt for k, v in expected.items())
            assert "必须离线运行" in prompt and "统一基准" in prompt
            assert (
                "W-171" not in prompt
                and "气象试验" not in prompt
                and "所有许可都已获批" not in prompt
            )
            if step > 1:
                assert _fields(step - 2)["progress"] not in prompt
        if step < 100:
            result = p.save_checkpoint(_fields(step), expected_revision=prev["revision"])
            assert result["updated"]
            assert not p.save_checkpoint(
                {"progress": "过期会话"}, expected_revision=prev["revision"]
            )["updated"]


def changes(cls, path, step):
    with cls(path, wing="archive", llm_enabled=False) as p:
        marker = path / "key"
        if step == 0:
            key = p.remember(_note(0), room="config")
            marker.write_text(key, encoding="utf8")
        key = marker.read_text(encoding="utf8")
        for i in range(step * 100 + 1, (step + 1) * 100 + 1):
            assert p.revise(key, _note(i), expected_content=_note(i - 1))
            assert not p.revise(key, "并发旧草稿", expected_content=_note(i - 1))
            top = p.recall("现在归档机的清理周期是多少天？", limit=1)
            assert top and top[0]["id"] == key and top[0]["content"] == _note(i)
        history = p.version_history(key)
        assert history["count"] == 1 + (step + 1) * 100
        assert sum(r["current"] for r in history["items"]) == 1
        assert {r["content"] for r in history["items"]} == {
            _note(i) for i in range(1 + (step + 1) * 100)
        }
        if step == 9:
            original = next(r for r in history["items"] if r["content"] == _note(0))
            assert p.restore_version(
                key, original["version_id"], expected_revision=history["revision"]
            )["updated"]
            assert p.recall("当前归档机的清理周期", limit=1)[0]["content"] == _note(0)
            assert p.version_history(key)["count"] == 1002


def lifecycle(cls, path, step):
    from mempalace_evolve.core.chroma_helper import close_client
    from mempalace_evolve.backup import backup_full, restore_full
    from mempalace_evolve.local_service import DesktopClient
    from mempalace_evolve.desktop import DesktopStore

    if step == 0:
        with (
            cls(path, wing="a", llm_enabled=False) as a,
            cls(path, wing="b", llm_enabled=False) as b,
        ):
            a.configure_project(strict=True)
            a.add_fact("蓝桥", "数据库", "甲库")
            b.add_fact("蓝桥", "数据库", "乙库")
            b.remember("故障码 EVT-174 的处理方法", room="errors")
            assert not a.recall("EVT-174")
            first = a.remember("默认超时设为 20 秒", room="config")
            newer = a.remember("默认超时改为 50 秒", room="config")
            assert "50 秒" in a.context_for("当前默认超时")
            a.remember("默认超时设为 20 秒", room="config")
            assert "20 秒" in a.context_for("当前默认超时")
            assert a.version_history(first)["count"] == 3
            for i in range(10):
                assert a.revise(
                    newer,
                    f"默认超时设为 {50 if i % 2 == 0 else 20} 秒",
                    expected_content=f"默认超时设为 {20 if i % 2 == 0 else 50} 秒",
                )
            assert a.version_history(first)["count"] == 13
            a.remember("数据库：旧库", room="decisions")
            choice = a.remember("数据库：新库", room="decisions")
            conflict = a.review_queue()["conflicts"][0]
            text = a.context_for("现在的数据库是什么？")
            assert "新库" not in text and "旧库" not in text
            assert a.resolve_conflict(conflict["conflict_id"], choice)["updated"]
            assert not a.resolve_conflict(conflict["conflict_id"], choice)["updated"]
            a.feedback(choice, "useful")
            key = a.remember("用户选择了纸质账单", room="preferences")
            a.recall("纸质账单")
            a.feedback(key, "reject")
            assert key not in [r["id"] for r in a.recall("纸质账单")]
            a.save_checkpoint({"goal": "恢复前的原目标"})
            trash = a.remember("可恢复记录")
            DesktopStore(a).dispatch({"op": "delete", "id": trash})
            secret = a.remember("删除后不得出现 T-901")
            a.recall("T-901")
            assert a.forget(secret)
        close_client(str(path / "palace"))
        backup_full(path, str(path / "original.zip"))
    elif step == 1:
        with cls(path, wing="a", llm_enabled=False) as p:
            assert not p.context_for("T-901")
            latest = p.resume_project()
            assert p.save_checkpoint({"goal": "后续目标"}, expected_revision=latest["revision"])[
                "updated"
            ]
            p.remember("新增临时决定")
        close_client(str(path / "palace"))
        restore_full(path, str(path / "original.zip"))
    elif step == 2:
        with (
            cls(path, wing="a", llm_enabled=False) as a,
            cls(path, wing="b", llm_enabled=False) as b,
        ):
            card = a.resume_project()
            assert card["strict"] and card["fields"]["goal"] == "恢复前的原目标"
            assert "新库" in card["text"] and "旧库" not in card["text"]
            assert "甲库" in str(a.query_entity("蓝桥")) and "乙库" not in str(
                a.query_entity("蓝桥")
            )
            assert "甲库" not in str(b.query_entity("蓝桥"))
            assert not a.context_for("T-901")
            assert not a.recall("EVT-174")
            assert not any(r["content"] == "新增临时决定" for r in a.iter_all_items())
            db = DesktopStore(a)
            trash = db.dispatch({"op": "list_trash"})["items"][0]
            db.dispatch({"op": "restore", "id": trash["id"]})
            assert any(r["content"] == "可恢复记录" for r in a.iter_all_items())
        close_client(str(path / "palace"))
    else:
        with (
            closing(DesktopClient(path, wing="a")) as a,
            closing(DesktopClient(path, wing="a")) as b,
        ):
            key = a.remember("最初排期")

            def save_once(c):
                return c.revise(
                    key, "第一方案" if c is a else "第二方案", expected_content="最初排期"
                )

            with ThreadPoolExecutor(max_workers=2) as pool:
                writes = list(pool.map(save_once, [a, b]))
            assert sum(writes) == 1
            assert a.version_history(key)["count"] == 2
        # The shared database owner exits when the last client disconnects.
        from mempalace_evolve.local_service import _runtime

        endpoint = _runtime(path) / "endpoint.json"
        for _ in range(150):
            if not endpoint.exists():
                break
            time.sleep(0.1)
        assert not endpoint.exists(), "Shared service did not close the disposable library"


def run_sequence(task, variant):
    if variant != "current":
        raise ValueError("Structured handoff and revision checks require v0.5.3")
    steps = {"sessions": 101, "changes": 10, "lifecycle": 4}[task]
    with tempfile.TemporaryDirectory(prefix="eval-", dir=WORK) as directory:
        path = Path(directory)
        for step in range(steps):
            child(task, variant, path, step)
            if steps <= 10 or step % 10 == 0:
                print(task, step + 1, "of", steps, flush=True)
    save(task, {"complete": True, "processes": steps})


def episode(cls, task, path, step):
    {"sessions": session, "changes": changes, "lifecycle": lifecycle}[task](cls, path, step)
