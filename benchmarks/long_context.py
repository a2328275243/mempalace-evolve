"""Measure returned evidence, and isolate supervised correction retention from blind recall."""

from __future__ import annotations

from collections import Counter
import argparse
from pathlib import Path
import tempfile
import subprocess
import sys

from .long_memory import WORK, ROOT, activate, prepare, save
from .transfer import build_transfer
from .memory import build_memory
from .contrast import build_contrast
from .run import populate


def pairs(name):
    mapping = {}
    for line in (
        (ROOT / "benchmarks" / (name + "_cases.txt")).read_text(encoding="utf-8-sig").splitlines()
    ):
        if not line.strip() or line.startswith("#"):
            continue
        cells = line.split("|")
        if name == "transfer":
            _, label, q, a, b = cells
            mapping[q] = (a, b) if label == "A" else (b, a)
        elif name == "contrast":
            if len(cells) == 2:
                continue
            _, label, q1, q2, a, b = cells
            mapping[q1] = (a, b) if label == "A" else (b, a)
            mapping[q2] = mapping[q1][::-1]
        else:
            q, a, b = cells
            mapping[q] = (a, b)
    return mapping


def measure(p, data, name):
    labels = pairs(name)
    docs = {r["id"]: r["text"] for r in data["corpus"]}
    result = Counter()
    for q in data["queries"]:
        text = q["text"]
        good, bad = labels[text]
        assert docs[q["relevant"][0]] == good and bad in docs.values()
        context = p.context_for(text, limit=5, max_tokens=2000)
        lines = context.splitlines()
        result["total"] += 1
        result["target_present"] += int(good in context)
        result["target_first"] += int(bool(lines) and good in lines[0])
        result["paired_only"] += int(good not in context and bad in context)
        result["both"] += int(good in context and bad in context)
        result["unmarked_distractor"] += int(any(bad in s and "相关线索" not in s for s in lines))
        result["unmarked_target"] += int(any(good in s and "相关线索" not in s for s in lines))
        result["empty"] += int(not context)
    if "absent" in data:
        result["no_answer_questions"] = len(data["absent"])
        result["withheld"] = sum(
            not p.context_for(q["text"], limit=5, max_tokens=2000) for q in data["absent"]
        )
    print(name, dict(result), flush=True)
    return dict(result)


def run(path, version, stage):
    cls = activate(path, version)
    from mempalace_evolve.core.zh_encoder import get_encoder

    assert get_encoder()
    summary = {}
    for name, source in (
        ("transfer", build_transfer),
        ("contrast", build_contrast),
        ("memory", build_memory),
    ):
        if stage == "retention" and name != "transfer":
            continue
        target = path / name
        data = source()
        with cls(target, wing="evaluation", llm_enabled=False) as p:
            if stage == "plain":
                populate(p, data["corpus"])
            summary[name] = measure(p, data, name)
            if name == "transfer" and version == "current" and stage == "plain":
                # A separate intervention after scoring. Each document belongs
                # to one query here. Do not apply to reversible contrast pairs.
                ids = {d["text"]: d["id"] for d in data["corpus"]}
                for a, b in pairs(name).values():
                    assert p.feedback(ids[a], "confirm")["updated"]
                    assert p.feedback(ids[b], "reject")["updated"]
    save("context-" + version + "-" + stage, summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path)
    parser.add_argument("--version", choices=["current", "baseline", "both"], default="both")
    parser.add_argument("--stage", choices=["plain", "retention"])
    args = parser.parse_args()
    if args.work:
        if args.work.parent.resolve() != WORK.resolve() or not args.work.name.startswith(
            "context-"
        ):
            raise ValueError("Use a benchmark-owned path")
        run(args.work, args.version, args.stage)
        return
    prepare()
    for version in ["baseline", "current"] if args.version == "both" else [args.version]:
        with tempfile.TemporaryDirectory(prefix="context-", dir=WORK) as tmp:
            for stage in ["plain", "retention"] if version == "current" else ["plain"]:
                subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "-m",
                        "benchmarks.long_context",
                        "--version",
                        version,
                        "--stage",
                        stage,
                        "--work",
                        tmp,
                    ],
                    cwd=ROOT,
                    check=True,
                )


if __name__ == "__main__":
    main()
