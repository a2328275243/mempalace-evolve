"""Binary relevance metrics for complete ranked runs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from math import fsum, log2

_WEIGHTS = tuple(1 / log2(rank + 1) for rank in range(1, 11))
_NAMES = ("recall@1", "recall@5", "mrr@10", "ndcg@10")


def score_query(relevant: Sequence[str], ranking: Sequence[str]) -> dict[str, float]:
    """Evaluate a single query. Empty results score zero; duplicates are invalid."""
    if not relevant or isinstance(relevant, (str, bytes)):
        raise ValueError("Provide one or more relevant document IDs.")
    if isinstance(ranking, (str, bytes)):
        raise ValueError("Ranking must be a sequence of document IDs.")
    gold = set(relevant)
    if len(set(ranking)) != len(ranking):
        raise ValueError("Duplicate document IDs in a ranking.")
    hits = [doc in gold for doc in ranking[:10]]
    reciprocal = next((1 / r for r, hit in enumerate(hits, 1) if hit), 0.0)
    dcg = fsum(w for w, hit in zip(_WEIGHTS, hits) if hit)
    idcg = fsum(_WEIGHTS[: len(gold)])
    return {
        "recall@1": sum(hits[:1]) / len(gold),
        "recall@5": sum(hits[:5]) / len(gold),
        "mrr@10": reciprocal,
        "ndcg@10": dcg / idcg,
    }


def evaluate(
    queries: Sequence[dict],
    rankings: Mapping[str, Sequence[str]],
) -> dict[str, float]:
    """Macro-average over all labelled queries. Missing query IDs fail the run."""
    if not queries or len({q["id"] for q in queries}) != len(queries):
        raise ValueError("Each query must have a unique ID in a nonempty evaluation set.")
    if any(q["id"] not in rankings for q in queries):
        raise ValueError("A query is missing. Supply an empty list for a zero-result search.")
    rows = [score_query(q["relevant"], rankings[q["id"]]) for q in queries]
    return {k: fsum(row[k] for row in rows) / len(rows) for k in _NAMES}
