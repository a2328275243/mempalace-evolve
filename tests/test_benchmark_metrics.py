"""Offline metric and fixture checks. Public corpus downloads are never part of pytest."""

import hashlib
import json
from math import log2

import pytest

from benchmarks.memory import CATEGORIES, build_memory
from benchmarks.metrics import evaluate, score_query
from benchmarks.prepare import MAX_CHARS, build_public, load_source, save, spans


def test_binary_ranking_and_cutoffs():
    assert score_query(["x"], []) == {
        "recall@1": 0.0,
        "recall@5": 0.0,
        "mrr@10": 0.0,
        "ndcg@10": 0.0,
    }
    assert all(value == 1.0 for value in score_query(["x"], ["x"]).values())
    ranked = [str(i) for i in range(1, 12)]
    assert score_query(["5"], ranked)["recall@5"] == 1
    assert score_query(["6"], ranked)["recall@5"] == 0
    assert score_query(["10"], ranked)["mrr@10"] == pytest.approx(0.1)
    assert score_query(["10"], ranked)["ndcg@10"] == pytest.approx(1 / log2(11))
    assert all(value == 0 for value in score_query(["11"], ranked).values())


def test_macro_average_handles_multiple_gold_and_zero_return():
    queries = [{"id": "q1", "relevant": ["a", "b"]}, {"id": "q2", "relevant": ["c"]}]
    scores = evaluate(queries, {"q1": ["a", "x", "b"], "q2": []})
    assert scores["recall@1"] == 0.25
    assert scores["recall@5"] == 0.5
    assert scores["mrr@10"] == 0.5
    assert scores["ndcg@10"] == pytest.approx(0.5 * (1 + 1 / log2(4)) / (1 + 1 / log2(3)))


def test_invalid_runs_do_not_produce_optimistic_scores():
    query = {"id": "q", "relevant": ["a"]}
    with pytest.raises(ValueError):
        evaluate([query], {})
    with pytest.raises(ValueError):
        evaluate([query, query], {"q": ["a"]})
    with pytest.raises(ValueError):
        score_query([], [])
    with pytest.raises(ValueError):
        score_query(["a"], ["a", "a"])


def test_windows_independent_public_sample_and_boundary_labels(monkeypatch):
    from benchmarks import prepare

    monkeypatch.setattr(prepare, "PUBLIC_QUERIES", 1)
    body = "甲" * (MAX_CHARS - 1) + "。乙丙"
    assert "".join(body[a:b] for a, b in spans(body)) == body

    def query(key, answer, pos):
        return {
            "id": key,
            "question": f"题目{key}",
            "answers": [{"answer_start": pos, "text": answer}],
        }

    qas = [
        query("crossing", "。乙", MAX_CHARS - 1),
        query("incorrect", "丙", 0),
        query("match", "乙丙", MAX_CHARS),
    ]
    data = build_public([{"id": "sample", "paragraphs": [{"context": body, "qas": qas}]}])
    by_id = {d["id"]: d["text"] for d in data["corpus"]}
    assert len(by_id) == 2
    winner = data["queries"][0]
    assert winner["id"] == "match"
    assert by_id[winner["relevant"][0]] == "乙丙"


def test_public_source_rejects_modified_cache(tmp_path):
    file = tmp_path / "test.json"
    file.write_bytes(b"{}")
    with pytest.raises(ValueError, match="SHA-256"):
        load_source(file)


def test_memory_fixture_shape_and_reproducibility(tmp_path):
    first = build_memory()
    assert len(first["corpus"]) == 1056
    assert len(first["queries"]) == 132
    assert all(sum(q["category"] == c for q in first["queries"]) == 22 for c in CATEGORIES)
    assert len({q["text"] for q in first["queries"]}) == 132
    assert not {q["text"] for q in first["queries"]} & {d["text"] for d in first["corpus"]}
    path = tmp_path / "memory.json"
    save(first, path)
    assert json.loads(path.read_bytes()) == first
    assert (
        hashlib.sha256(path.read_bytes()).hexdigest()
        == "ba14024d99ef166df34e29b38c6a367c07e85d654ec047d0afd1844e3b2db103"
    )
