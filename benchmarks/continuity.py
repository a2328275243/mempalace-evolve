"""Write synthetic facts, close the process, then check observable user outcomes."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from .quality import BASE, WORK, activate
from .prepare import ROOT

CHANGES = {
    "permission": (
        "线上服务每次部署之前都允许直接覆盖当前生产环境的配置文件。",
        "线上服务每次部署之前都不允许直接覆盖当前生产环境的配置文件。",
    ),
    "environment": (
        "项目海港仅允许在测试环境执行自动发布和清理旧版本的操作。",
        "项目海港仅允许在生产环境执行自动发布和清理旧版本的操作。",
    ),
    "weekday": (
        "项目海港白名单要求在每周三上午八点自动更新一次。",
        "项目海港白名单要求在每周五上午八点自动更新一次。",
    ),
}
PARALLEL = {
    "client_server": ("客户端超时时间设为 30 秒。", "服务端超时时间设为 60 秒。"),
    "group": ("小组 A 的会议室在东楼三层。", "小组 B 的会议室在东楼四层。"),
    "proposal": ("风筝项目打包采用 ZIP 格式。", "风筝项目打包可以尝试 TAR 格式，目前还是提议。"),
}
POLICY = ("线上数据库使用 MySQL。", "线上数据库改用 PostgreSQL，不再使用 MySQL。")
LONG_NOTE = "会务程序说明。" + "此为通常手续。" * 140 + "救生艇应急联系人是林教练。"


def run_session(work, version, stage):
    if work.resolve().parent != WORK.resolve() or not work.name.startswith("continuity-"):
        raise ValueError("Run this through the parent command")
    cls = activate(work, version)
    from mempalace_evolve.desktop import DesktopStore
    from mempalace_evolve.core.zh_encoder import get_encoder
    from mempalace_evolve.core.cross_encoder import get_reranker

    if not get_encoder() or not get_reranker():
        raise RuntimeError("Point the evaluation at the two verified offline models")

    def session(wing):
        return cls(work, wing=wing, llm_enabled=False)

    if stage == "write":
        for wing, notes in {**CHANGES, **PARALLEL, "policy": POLICY}.items():
            with session(wing) as palace:
                for note in notes:
                    palace.remember(note, room="decisions")
        with session("policy") as palace:
            palace.recall("现在的线上数据库用什么？", mode="deep")
        with session("another") as palace:
            palace.remember("线上数据库只用 SQLite。", room="decisions")
            palace.remember("项目专用故障码 SYS-177 的处理方法已更新。", room="errors")
        with session("library") as palace:
            palace.remember(LONG_NOTE)
            palace.recall("救生艇应急联系人")
        with session("deletion") as palace:
            key = palace.remember("临时访问地点是南门。")
            store = DesktopStore(palace)
            store.dispatch({"op": "save", "id": key, "content": "访问地点更改为东门。"})
            palace.recall("访问地点")
            assert palace.forget(key)
        return
    passed = {}
    for wing, notes in CHANGES.items():
        with session(wing) as palace:
            passed["retained_" + wing] = {
                item["content"] for item in palace.iter_all_items()
            } == set(notes)
    for wing, notes in PARALLEL.items():
        with session(wing) as palace:
            matches = palace.recall(notes[0], threshold=1.0)
            own = [row for row in matches if row["metadata"]["wing"] == wing]
            passed["separate_" + wing] = {row["content"] for row in own} == set(notes) and all(
                not row["explanation"]["is_superseded"] for row in own
            )
            passed["no_irrelevant_procedure_" + wing] = len(own) == len(matches)
    with session("policy") as palace:
        q = "现在的线上数据库用什么？"
        context = palace.context_for(q)
        passed["current_context"] = POLICY[1] in context and POLICY[0] not in context
        passed["history_readable"] = POLICY[0] in palace.context_for("原先的线上数据库用什么？")
        passed["private_project"] = "SQLite" not in context
        passed["no_automatic_cross_project"] = not palace.context_for("SYS-177 的处理方法")
        passed["unrelated_question"] = not palace.context_for("导师要求论文的图表用什么字体？")
        for mode in ("hybrid", "deep"):
            hits = palace.recall(q, mode=mode, limit=1)
            passed[mode + "_latest"] = bool(hits and hits[0]["content"] == POLICY[1])
    with session("library") as palace:
        passed["matching_excerpt"] = "林教练" in palace.context_for("救生艇应急联系人")
    with session("deletion") as palace:
        after = palace.recall("访问地点")
        passed["not_recalled_after_deletion"] = not any(
            "访问地点" in hit["content"] for hit in after
        )
        passed["empty_when_only_unrelated_procedures_remain"] = not after
        key = palace.remember("临时访问地点是南门。")
        passed["no_history_inheritance"] = (
            DesktopStore(palace).dispatch({"op": "history", "id": key})["count"] == 0
        )
    output = {"baseline": BASE, "version": version, "outcomes": passed}
    (WORK / f"continuity-{version}.json").write_text(
        json.dumps(output, indent=2) + "\n", encoding="utf8"
    )
    print(
        version, sum(passed.values()), len(passed), [name for name, ok in passed.items() if not ok]
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", choices=("baseline", "current"))
    parser.add_argument("--stage", choices=("write", "read"))
    parser.add_argument("--work", type=Path)
    args = parser.parse_args()
    if args.stage:
        run_session(args.work, args.version, args.stage)
        return
    WORK.mkdir(parents=True, exist_ok=True)
    for version in ("baseline", "current"):
        with tempfile.TemporaryDirectory(prefix="continuity-", dir=WORK) as work:
            for stage in ("write", "read"):
                subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "benchmarks.continuity",
                        "--version",
                        version,
                        "--stage",
                        stage,
                        "--work",
                        work,
                    ],
                    cwd=ROOT,
                    check=True,
                )


if __name__ == "__main__":
    main()
