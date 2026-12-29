"""Exercise release aggregation with synthetic runs only."""

import hashlib
import json

import pytest

from benchmarks import compare_report as report
from benchmarks.metrics import evaluate


def _write(path, value):
    path.write_bytes(json.dumps(value).encode())


def _prepare(work, monkeypatch, name="memory"):
    ids = [f"private-doc-{i}" for i in range(12)]
    queries = [
        {"id": "q1", "category": "decision", "relevant": [ids[0]], "text": "private question"},
        {"id": "q2", "category": "reason", "relevant": [ids[1]]},
        {"id": "q3", "category": "reason", "relevant": [ids[2]]},
    ]
    source = work / f"{name}.json"
    _write(source, {"corpus": [{"id": i} for i in ids], "queries": queries})
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    monkeypatch.setitem(report.SHA256, name, digest)
    for version in ("old", "new"):
        ranks = (
            {"q1": ids[:10], "q2": ids[:2], "q3": []}
            if version == "old"
            else {"q1": ids[1:11], "q2": ids[1:3], "q3": [ids[0], ids[2]]}
        )
        run = {
            "rankings": ranks,
            "metrics": evaluate(queries, ranks),
            "groups": {
                "decision": evaluate(queries[:1], ranks),
                "reason": evaluate(queries[1:], ranks),
            },
            "first_ms": 45.2,
            "p50_ms": 2.3,
            "p95_ms": 4.4,
            "hostname": "private",
        }
        result = {
            "digest": digest,
            "hybrid": {**run, "pairs": 0},
            "deep": {**run, "pairs": 12 if version == "old" else 2.67},
        }
        _write(work / f"{name}-{version}-quality.json", result)
        _write(
            work / f"{name}-{version}-restart.json",
            {"digest": digest, "hybrid": {"first_ms": 3.2}},
        )


def test_paired_counts_bounds_and_aggregate_privacy(tmp_path, monkeypatch):
    _prepare(tmp_path, monkeypatch)
    result = report.dataset("memory", tmp_path)
    assert "private" not in json.dumps(result)
    assert result["candidate_count"] == 12 and result["query_count"] == 3
    deep = result["methods"]["deep"]
    assert deep["old"]["empty"] == 1
    assert deep["old"]["pairs_min"] == 6 and deep["old"]["pairs_max"] == 7
    assert deep["new"]["pairs"] == 2.67
    assert deep["new"]["metrics"]["mrr@10"] == 0.5
    assert deep["new"]["groups"]["reason"] == {"n": 2, "hits@1": 1, "hits@5": 2}
    changes = deep["changes"]
    assert changes["hits@1"] == {"gained": 1, "lost": 1, "net": 0}
    assert changes["groups"]["reason"]["hits@5"]["net"] == 1
    assert changes["groups"]["decision"]["hits@1"]["net"] == -1
    assert deep["new"]["p95_ms"] == 4.4 and "restart_ms" not in deep["new"]
    assert result["methods"]["hybrid"]["old"]["restart_ms"] == 3.2


def test_no_unpaired_timings(tmp_path, monkeypatch):
    _prepare(tmp_path, monkeypatch, "public")
    assert "_ms" not in json.dumps(report.dataset("public", tmp_path))


@pytest.mark.parametrize(
    ("file", "field", "value"),
    [
        ("memory", ("queries",), []),
        ("memory-new-restart", ("digest",), "other"),
        ("memory-old-quality", ("digest",), "other"),
        ("memory-old-quality", ("deep", "rankings", "q1"), ["unknown-document"]),
        ("memory-old-quality", ("deep", "metrics", "mrr@10"), 0),
        ("memory-new-quality", ("hybrid", "groups", "decision", "recall@1"), 1),
        ("memory-new-quality", ("deep", "pairs"), 13),
        ("memory-old-quality", ("hybrid", "first_ms"), "private"),
    ],
)
def test_inconsistent_or_invalid_runs_fail(tmp_path, monkeypatch, file, field, value):
    _prepare(tmp_path, monkeypatch)
    path = tmp_path / f"{file}.json"
    data = target = json.loads(path.read_bytes())
    for key in field[:-1]:
        target = target[key]
    target[field[-1]] = value
    _write(path, data)
    with pytest.raises(ValueError):
        report.dataset("memory", tmp_path)
