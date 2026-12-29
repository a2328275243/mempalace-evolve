"""Recalculate retrieval metrics from local rankings and emit only aggregate results."""

from __future__ import annotations

import json
from pathlib import Path

from .metrics import evaluate
from .quality import BASE, DIGESTS, WORK, read

VERSIONS = ("baseline", "current")


def compare_ranks(questions, corpus, before, after):
    """Use the identical question set and track both wins and losses."""
    summary = {}
    known = {r["id"] for r in corpus}
    qids = {q["id"] for q in questions}
    if (
        not qids
        or len(qids) != len(questions)
        or any(len(q["relevant"]) != 1 or q["relevant"][0] not in known for q in questions)
    ):
        raise ValueError("Expected one evidence target per question")
    sets = []
    for version, run in zip(VERSIONS, (before, after)):
        ranks = run["rankings"]
        if set(ranks) != qids or any(
            len(row) > 10 or len(row) != len(set(row)) or not set(row) <= known
            for row in ranks.values()
        ):
            raise ValueError("Invalid candidate list or missing query")
        metrics = evaluate(questions, ranks)
        if metrics != run["metrics"]:
            raise ValueError("Metric disagreement")
        hits = {
            k: {q["id"] for q in questions if q["relevant"][0] in ranks[q["id"]][:k]}
            for k in (1, 5, 10)
        }
        sets.append(hits)
        summary[version] = {
            "hits": {str(k): len(v) for k, v in hits.items()},
            "mrr@10": round(metrics["mrr@10"], 6),
            "ndcg@10": round(metrics["ndcg@10"], 6),
            "first_by_category": {
                c: sum(q["id"] in hits[1] and q["category"] == c for q in questions)
                for c in sorted({q["category"] for q in questions})
            },
        }
    summary["changes"] = {
        str(k): {"gained": len(sets[1][k] - sets[0][k]), "lost": len(sets[0][k] - sets[1][k])}
        for k in (1, 5, 10)
    }
    return summary


def inputs(name):
    ds = read(name)
    runs = [
        json.loads((WORK / f"{name}-{v}-quality.json").read_text(encoding="utf8")) for v in VERSIONS
    ]
    if any(r["digest"] != DIGESTS[name] or not 0 < r["deep"]["pairs"] <= 12 for r in runs):
        raise ValueError("Unexpected corpus or reranker")
    result = {
        "corpus": len(ds["corpus"]),
        "questions": len(ds["queries"]),
        "sha256": DIGESTS[name],
        "by_category": {
            c: sum(q["category"] == c for q in ds["queries"])
            for c in sorted({q["category"] for q in ds["queries"]})
        },
    }
    for m in ("hybrid", "deep"):
        result[m] = compare_ranks(ds["queries"], ds["corpus"], runs[0][m], runs[1][m])
    if "absent" in ds:
        result["context"] = {}
        for v, run in zip(VERSIONS, runs):
            info = run["context"]
            if not (
                info["absent"] == len(ds["absent"])
                and 0 <= info["empty_when_absent"] <= info["absent"]
                and 0 <= info["target_as_hint"] <= info["target_in_context"] <= len(ds["queries"])
            ):
                raise ValueError("Invalid context counts")
            result["context"][v] = {
                k: info[k]
                for k in ("absent", "empty_when_absent", "target_as_hint", "target_in_context")
            }
    return result


def main():
    results = {"baseline": BASE, "datasets": {n: inputs(n) for n in DIGESTS}, "continuity": {}}
    for v in VERSIONS:
        data = json.loads((WORK / f"continuity-{v}.json").read_text(encoding="utf8"))
        outcomes = data["outcomes"]
        if (
            data["baseline"] != BASE
            or data["version"] != v
            or len(outcomes) != 20
            or not all(type(s) is bool and k.isidentifier() for k, s in outcomes.items())
        ):
            raise ValueError("Invalid cross-session report")
        results["continuity"][v] = {
            "passed": sum(outcomes.values()),
            "total": len(outcomes),
            "checks": outcomes,
        }
    if (
        results["continuity"]["current"]["checks"].keys()
        != results["continuity"]["baseline"]["checks"].keys()
    ):
        raise ValueError("Different checks")
    path = Path(__file__).with_name("quality-results.json")
    path.write_bytes(
        (json.dumps(results, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf8")
    )
    for name, ds in results["datasets"].items():
        print(
            name,
            ds["questions"],
            [[ds[m][v]["hits"] for v in VERSIONS] for m in ("hybrid", "deep")],
        )


if __name__ == "__main__":
    main()
