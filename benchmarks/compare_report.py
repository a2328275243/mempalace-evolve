"""Validate paired benchmark runs, publishing aggregates only, never query text or IDs."""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from pathlib import Path

from .compare import OLD, WORK
from .metrics import evaluate

# Frozen before running the comparison. See DATASETS.md and TRANSFER.md.
SHA256 = {
    "memory": "ba14024d99ef166df34e29b38c6a367c07e85d654ec047d0afd1844e3b2db103",
    "transfer": "74d512dc81da81dc223120d8492dbe8ecebf68dd7b508c50543265af487b85ba",
    "public": "dfedc10d75361ae8ccf0da06bbe62b788deec8f1e1d93ac28f1a12452c406f78",
}


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Expected a finite non-negative measurement")
    return value


def _hits(questions, ranks, k):
    return {q["id"] for q in questions if q["relevant"][0] in ranks[q["id"]][:k]}


def _counts(questions, ranks):
    return {f"hits@{k}": len(_hits(questions, ranks, k)) for k in (1, 5)}


def _changes(questions, old, new):
    changes = {}
    for k in (1, 5):
        before, after = _hits(questions, old, k), _hits(questions, new, k)
        changes[f"hits@{k}"] = {
            "gained": len(after - before),
            "lost": len(before - after),
            "net": len(after) - len(before),
        }
    return changes


def _pair_means(run, version):
    # compare.measure records a mean only over queries returning results.
    sizes = [len(ids) for ids in run["rankings"].values() if ids]
    reported = _number(run["pairs"])
    if version == "new":
        if not (1 <= reported <= 12 if sizes else reported == 0):
            raise ValueError("Invalid adaptive reranker window")
        return {"pairs": reported}

    # v0.5.0 scores up to twelve BEFORE taking the first ten results. Its
    # explanation omits the pair count, so the runner logs a placeholder of
    # twelve. A full page could represent a pool of ten, eleven or twelve.
    if reported != (12 if sizes else 0):
        raise ValueError("Unexpected baseline pair placeholder")
    return {
        "pairs_min": round(statistics.mean(sizes), 2) if sizes else 0,
        "pairs_max": round(statistics.mean(12 if n == 10 else n for n in sizes), 2) if sizes else 0,
    }


def _validate_run(run, questions, groups, corpus):
    ranks = run["rankings"]
    if set(ranks) != {q["id"] for q in questions} or any(
        not isinstance(ids, list) or len(ids) > 10 or not set(ids) <= corpus
        for ids in ranks.values()
    ):
        raise ValueError("Invalid result IDs or ranking depth")
    scores = evaluate(questions, ranks)
    if scores != run["metrics"] or run["groups"] != {
        cat: evaluate(group, ranks) for cat, group in groups.items()
    }:
        raise ValueError("Reported metrics do not match rankings")
    return {
        **_counts(questions, ranks),
        "metrics": scores,
        "empty": sum(not ids for ids in ranks.values()),
        "groups": {
            cat: {"n": len(group), **_counts(group, ranks)} for cat, group in groups.items()
        },
    }


def dataset(name: str, work: Path = WORK) -> dict:
    raw = (work / f"{name}.json").read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != SHA256[name]:
        raise ValueError("Dataset does not match the frozen benchmark")
    data = json.loads(raw)
    corpus = {item["id"] for item in data["corpus"]}
    questions = data["queries"]
    if len(corpus) != len(data["corpus"]) or any(
        len(q["relevant"]) != 1 or q["relevant"][0] not in corpus for q in questions
    ):
        raise ValueError("Expected unique documents and one labelled answer per question")
    groups = {
        cat: [q for q in questions if q["category"] == cat]
        for cat in sorted({q["category"] for q in questions})
    }

    def read(version, stage):
        results = json.loads((work / f"{name}-{version}-{stage}.json").read_bytes())
        if results["digest"] != digest:
            raise ValueError("Run used a different dataset")
        return results

    methods = {"hybrid": {}, "deep": {}}
    rankings = {}
    for version in ("old", "new"):
        quality = read(version, "quality")
        restart = read(version, "restart")
        for mode, method in methods.items():
            run = quality[mode]
            summary = _validate_run(run, questions, groups, corpus)
            rankings[version, mode] = run["rankings"]
            if mode == "deep":
                summary.update(_pair_means(run, version))
            # Public runs were not timed in equivalent conditions.
            if name != "public":
                for field in ("first_ms", "p50_ms", "p95_ms"):
                    summary[field] = _number(run[field])
                if mode == "hybrid":
                    summary["restart_ms"] = _number(restart["hybrid"]["first_ms"])
            method[version] = summary

    for mode, method in methods.items():
        old, new = rankings["old", mode], rankings["new", mode]
        method["changes"] = {
            **_changes(questions, old, new),
            "groups": {cat: _changes(group, old, new) for cat, group in groups.items()},
        }
    return {
        "candidate_count": len(corpus),
        "query_count": len(questions),
        "data_sha256": digest,
        "methods": methods,
    }


if __name__ == "__main__":
    report = {
        "baseline": OLD,
        "versions": {"old": "0.5.0", "new": "0.5.1"},
        "depth": 10,
        "threshold": 0.8,
        "pair_unit": "mean reranking window per nonempty deep result, bounded for old",
        "datasets": {name: dataset(name) for name in SHA256},
    }
    Path(__file__).with_name("comparison.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
