"""Summarize evaluated rankings without releasing source documents or machine metadata."""

from __future__ import annotations

import hashlib
import json
import random
import statistics
from pathlib import Path

from .metrics import evaluate, score_query
from .run import BASE, WORK

METHODS = ("v0.4.0", "semantic", "bm25", "fusion", "hybrid", "deep")


def paired(queries, rankings, left, right):
    """95% paired bootstrap interval on top-1 difference (proportion, not percent)."""
    deltas = []
    for q in queries:
        i = q["id"]
        gold = q["relevant"]
        deltas.append(
            score_query(gold, rankings[left][i])["recall@1"]
            - score_query(gold, rankings[right][i])["recall@1"]
        )
    rand = random.Random(20261228)
    sample = sorted(sum(rand.choices(deltas, k=len(deltas))) / len(deltas) for _ in range(4000))
    return {
        "mean": statistics.mean(deltas),
        "interval": [sample[99], sample[3899]],
        "wins": sum(v > 0 for v in deltas),
        "losses": sum(v < 0 for v in deltas),
        "ties": sum(v == 0 for v in deltas),
    }


def dataset(name):
    raw = (WORK / f"{name}.json").read_bytes()
    data = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    ids = {r["id"] for r in data["corpus"]}
    queries = data["queries"]
    rankings = {}
    result = {
        "candidate_count": len(ids),
        "query_count": len(queries),
        "data_sha256": digest,
        "methods": {},
    }
    for method in METHODS:
        report = json.loads((WORK / f"{name}-{method}.json").read_bytes())
        if (
            report["dataset_sha256"] != digest
            or report["corpus"] != len(ids)
            or report["queries"] != len(queries)
            or report["mode"] != method
        ):
            raise ValueError("Evaluation sets or methods differ")
        ranks = report["rankings"]
        if any(len(r) > 10 or not set(r) <= ids for r in ranks.values()) or set(ranks) != {
            q["id"] for q in queries
        }:
            raise ValueError("Invalid result IDs or depth")
        rankings[method] = ranks
        score = evaluate(queries, ranks)
        if score != report["metrics"]:
            raise ValueError("Reported metrics do not match rankings")
        categories = {}
        for cat in sorted({q["category"] for q in queries}):
            group = [q for q in queries if q["category"] == cat]
            categories[cat] = {"n": len(group), **evaluate(group, ranks)}
        result["methods"][method] = {
            "metrics": score,
            "empty": sum(not r for r in ranks.values()),
            "models": report["models"] if method != "v0.4.0" else ["all-MiniLM-L6-v2"],
            "hits@1": sum(rankings[method][q["id"]][:1] == q["relevant"] for q in queries),
            "hits@5": sum(bool(set(q["relevant"]) & set(ranks[q["id"]][:5])) for q in queries),
            "groups": categories,
        }
        print(name, method, [round(v, 5) for v in score.values()])
    result["paired_top1"] = {
        f"{a} minus {b}": paired(queries, rankings, a, b)
        for a, b in [
            ("hybrid", "v0.4.0"),
            ("deep", "v0.4.0"),
            ("hybrid", "fusion"),
            ("deep", "hybrid"),
        ]
    }
    return result


if __name__ == "__main__":
    results = {
        "baseline": BASE,
        "task": "single annotated evidence retrieval",
        "depth": 10,
        "threshold": 0.8,
        "datasets": {n: dataset(n) for n in ("memory", "public")},
    }
    Path(__file__).with_name("results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
