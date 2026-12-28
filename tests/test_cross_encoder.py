"""Offline pair scoring contracts. No external assets or personal data needed."""

from __future__ import annotations

import hashlib
import runpy
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from mempalace_evolve.core import cross_encoder as ce


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    ce._load.cache_clear()
    monkeypatch.setenv("MEMPALACE_RERANKER_DIR", str(tmp_path))
    monkeypatch.setenv("MEMPALACE_EMBEDDING_BACKEND", "auto")
    for name in ce.DIGESTS:
        data = f"fixture {name}".encode()
        (tmp_path / name).write_bytes(data)
        monkeypatch.setitem(ce.DIGESTS, name, hashlib.sha256(data).hexdigest())
    yield tmp_path
    ce._load.cache_clear()


def test_no_model_or_hash_skips_initialization(bundle, monkeypatch):
    monkeypatch.setattr(ce, "CrossEncoder", lambda _: pytest.fail("unexpected load"))
    monkeypatch.setenv("MEMPALACE_EMBEDDING_BACKEND", " HASH ")
    assert ce.get_reranker() is None
    monkeypatch.delenv("MEMPALACE_EMBEDDING_BACKEND")
    (bundle / "tokenizer.json").unlink()
    assert ce.get_reranker() is None
    monkeypatch.delenv("MEMPALACE_RERANKER_DIR")
    assert ce.get_reranker() is None
    with pytest.raises(RuntimeError, match="configured"):
        ce.score("查询", ["候选"])


def test_tampered_file_rejected_and_refresh_after_replacement(bundle, monkeypatch):
    loads = []

    def loader(directory):
        loads.append(True)
        return ce._read(directory, "model_quint8_avx2.onnx")

    monkeypatch.setattr(ce, "CrossEncoder", loader)
    model = bundle / "model_quint8_avx2.onnx"
    good = model.read_bytes()
    model.write_bytes(b"bad")
    assert ce.get_reranker() is None
    assert ce.get_reranker() is None
    model.write_bytes(good)
    assert ce.get_reranker() == good
    assert ce.get_reranker() is ce.get_reranker()
    assert len(loads) == 2


def test_padding_mask_truncation_and_logit_order(bundle, monkeypatch):
    import onnxruntime
    import tokenizers

    calls = []

    class FakeTokenizer:
        @classmethod
        def from_str(cls, data):
            assert data == "fixture tokenizer.json"
            return cls()

        def no_padding(self):
            pass

        def enable_truncation(self, max_length, strategy):
            assert max_length == 512 and strategy == "longest_first"

        def encode(self, query, text):
            assert query == "检索词"
            tokens = [0, 8, 2, 2] + [15] * len(text) + [2]
            return SimpleNamespace(ids=tokens, attention_mask=[1] * len(tokens))

    class FakeSession:
        def __init__(self, data, sess_options, providers):
            assert data == b"fixture model_quint8_avx2.onnx"
            assert 1 <= sess_options.intra_op_num_threads <= 2
            assert providers == ["CPUExecutionProvider"]

        def run(self, names, feed):
            assert names == ["logits"]
            ids, mask = feed["input_ids"], feed["attention_mask"]
            calls.append(ids.shape)
            assert mask.dtype == ids.dtype == np.int64
            np.testing.assert_array_equal(ids == 1, mask == 0)
            return [mask.sum(axis=1, keepdims=True).astype(np.float32) - 8]

    monkeypatch.setattr(tokenizers, "Tokenizer", FakeTokenizer)
    monkeypatch.setattr(onnxruntime, "InferenceSession", FakeSession)
    texts = ["短" * n for n in [2, 3, 4, 5, 1, 0, 6, 7, 2, 1, 1, 1]]
    values = ce.score("检索词", texts)
    assert all(type(value) is float for value in values)
    assert values == [len(text) - 3 for text in texts]
    assert calls == [(8, 12), (4, 7)]
    assert ce.score("检索词", []) == []
    with pytest.raises(TypeError):
        ce.score("检索词", "无效的单个字符串")
    with pytest.raises(ValueError):
        ce.score(" ", texts)


@pytest.mark.parametrize("result", [np.array([[np.nan]]), np.ones((1, 2)), np.ones((2, 1))])
def test_bad_outputs_never_enter_ranking(result):
    encoder = object.__new__(ce.CrossEncoder)
    encoder._tokenizer = SimpleNamespace(
        encode=lambda *_: SimpleNamespace(ids=[0, 2, 2, 2], attention_mask=[1] * 4)
    )
    encoder._model = SimpleNamespace(run=lambda *_: [result])
    with pytest.raises(ValueError, match="output"):
        encoder.score("示例", ["文档"])


def test_verify_only_refuses_bad_file_offline(bundle, monkeypatch):
    fetch = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools/fetch_reranker.py"))
    monkeypatch.setattr("urllib.request.urlopen", lambda *_a, **_kw: pytest.fail("network"))
    before = {p.name: p.read_bytes() for p in bundle.iterdir()}
    with pytest.raises(ValueError, match="SHA-256"):
        fetch["prepare"](bundle, True)
    assert {p.name: p.read_bytes() for p in bundle.iterdir()} == before
