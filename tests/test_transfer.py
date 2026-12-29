"""Shape, blind-source isolation and deterministic serialization of the transfer set."""

import hashlib
import json
from collections import Counter

import pytest

from benchmarks import transfer

SHA256 = "74d512dc81da81dc223120d8492dbe8ecebf68dd7b508c50543265af487b85ba"


def test_transfer_is_frozen_and_reproducible():
    data = transfer.build_transfer()
    blob = transfer.serialize(data)
    assert hashlib.sha256(blob).hexdigest() == SHA256
    assert json.loads(blob) == data
    assert transfer.serialize(transfer.build_transfer()) == blob


def test_transfer_has_balanced_unmarked_pairs():
    data = transfer.build_transfer()
    docs = data["corpus"]
    queries = data["queries"]
    assert len(docs) == len({d["text"] for d in docs}) == 128
    assert len(queries) == len({q["text"] for q in queries}) == 64
    assert Counter(q["category"] for q in queries) == {"decision": 32, "paraphrase": 32}
    assert not ({q["text"] for q in queries} & {d["text"] for d in docs})
    assert all(set(d) == {"id", "text"} for d in docs)
    assert all(len(q["relevant"]) == 1 for q in queries)
    targets = {q["relevant"][0] for q in queries}
    assert targets <= {d["id"] for d in docs}
    assert len(targets) == 64
    for name in ("corpus", "queries"):
        keys = [row["id"] for row in data[name]]
        assert keys == sorted(set(keys))


def test_source_layout_does_not_change_rank_inputs(tmp_path, monkeypatch):
    source = transfer.SOURCE.read_text(encoding="utf-8")
    result = transfer.build_transfer()
    alternate = []
    for line in source.splitlines():
        if line and not line.startswith("#"):
            category, label, question, a, b = line.split("|")
            label = "B" if label == "A" else "A"
            line = "|".join((category, label, question, b, a))
        alternate.append(line)
    path = tmp_path / "fixture.txt"
    path.write_bytes(("\r\n".join(alternate) + "\r\n").encode("utf-8-sig"))
    monkeypatch.setattr(transfer, "SOURCE", path)
    assert transfer.build_transfer() == result


@pytest.mark.parametrize("invalid", ["# ", "|", "invalid|B|a|b|c", "decision|A|a|b|c"])
def test_transfer_rejects_invalid_annotations(tmp_path, monkeypatch, invalid):
    path = tmp_path / "fixture.txt"
    path.write_text("# scenario\n" + invalid, encoding="utf-8")
    monkeypatch.setattr(transfer, "SOURCE", path)
    with pytest.raises(ValueError):
        transfer.build_transfer()


def test_materialization_reports_only_aggregate_counts_and_digest(tmp_path, monkeypatch, capsys):
    output = tmp_path / "generated" / "transfer.json"
    monkeypatch.setattr(transfer, "OUTPUT", output)
    transfer.main()
    assert hashlib.sha256(output.read_bytes()).hexdigest() == SHA256
    assert capsys.readouterr().out == f"transfer.json: 128 docs, 64 queries, sha256={SHA256}\n"
