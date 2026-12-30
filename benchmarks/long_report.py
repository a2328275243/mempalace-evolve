"""Validate completed SDK runs and publish counts, metrics and timings only."""

from __future__ import annotations

import json
import math
from pathlib import Path

from .long_memory import BASE, WORK, dataset, signature

FROZEN = "c7e4f14740c7d98531531ff74160c6bb8d497765a0d97eb080265deb663c4054"
COUNTS = {"contrast": 48, "memory": 132, "transfer": 64}


def read(label):
    return json.loads((WORK / (label + ".json")).read_text(encoding="utf8"))


def number(value):
    if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
        raise ValueError("Invalid measurement")
    return value


def metrics(record, n):
    clean = {"questions": n}
    for key in ("recall@1", "recall@5", "mrr@10", "ndcg@10"):
        v = number(record[key])
        if v > 1:
            raise ValueError("Expected normalized metric")
        clean[key] = round(v, 6)
        if key.startswith("recall"):
            hits = round(v * n)
            if not math.isclose(v * n, hits, abs_tol=1e-7):
                raise ValueError("Nonintegral hit count")
            clean[key.replace("recall", "hits")] = hits
    if clean["hits@1"] > clean["hits@5"]:
        raise ValueError("Inconsistent ranks")
    return clean


def context(record, n):
    result = {
        k: record[k]
        for k in (
            "total",
            "target_present",
            "target_first",
            "paired_only",
            "both",
            "unmarked_distractor",
            "unmarked_target",
            "empty",
        )
    }
    if result["total"] != n or not all(type(v) is int and 0 <= v <= n for v in result.values()):
        raise ValueError("Invalid context counts")
    if (
        max(result[k] for k in ("target_first", "both", "unmarked_target"))
        > result["target_present"]
        or result["unmarked_distractor"] > result["both"] + result["paired_only"]
        or result["target_present"] + result["empty"] + result["paired_only"] > n
    ):
        raise ValueError("Impossible overlap of counts")
    if n == 48:
        if record["no_answer_questions"] != 8 or not 0 <= record["withheld"] <= 8:
            raise ValueError("Invalid missing-answer counts")
        result.update(no_answer_questions=8, withheld=record["withheld"])
    return result


def main():
    if signature(dataset()) != FROZEN:
        raise ValueError("Evaluation data changed")
    result = {
        "baseline": BASE,
        "corpus_sha256": FROZEN,
        "scale": {},
        "context": {},
        "processes": {},
    }
    for case, count in (("sessions", 101), ("changes", 10), ("lifecycle", 4)):
        value = read(case)
        if value != {"complete": True, "processes": count}:
            raise ValueError(f"Incomplete run for {case}")
        result["processes"][case] = count
    for key in ("baseline", "current"):
        data = read("scale-" + key)
        restart = read("restart-" + key)
        if (
            data["signature"] != FROZEN
            or data["records"] != 10000
            or data["queries"] != sum(COUNTS.values())
        ):
            raise ValueError("Mismatched ranking inputs")
        if (
            restart["chunks"] != 10000
            or restart["disk"] != 10000
            or restart["encoded"]
            or restart["memory"]
        ):
            raise ValueError("Unexpected cache state")
        scale = result["scale"][key] = {
            "records": 10000,
            "restart_ms": number(restart["first_ms"]),
            "cached_chunks": restart["disk"],
            "encoded_on_restart": restart["encoded"],
            "peak_mib": number(data["peak_mib"]),
        }
        for mode in ("hybrid", "deep"):
            perf = data["methods"][mode]
            if not 0 < perf["p50_ms"] <= perf["p95_ms"]:
                raise ValueError("Inconsistent timings")
            report = scale[mode] = {
                "first_ms": number(perf["first_ms"]),
                "p50_ms": number(perf["p50_ms"]),
                "p95_ms": number(perf["p95_ms"]),
                "all": metrics(perf["all"], sum(COUNTS.values())),
                "by_set": {k: metrics(perf["by_set"][k], n) for k, n in COUNTS.items()},
            }
            for metric in ("hits@1", "hits@5"):
                if sum(r[metric] for r in report["by_set"].values()) != report["all"][metric]:
                    raise ValueError("Grouped hit counts do not add up")
        plain = read("context-" + key + "-plain")
        result["context"][key] = {n: context(plain[n], count) for n, count in COUNTS.items()}
    result["after_explicit_feedback"] = context(read("context-current-retention")["transfer"], 64)
    dest = Path(__file__).with_name("long-results.json")
    dest.write_bytes(
        (json.dumps(result, allow_nan=False, indent=2, sort_keys=True) + "\n").encode()
    )
    print("Aggregate report validated")


if __name__ == "__main__":
    main()
