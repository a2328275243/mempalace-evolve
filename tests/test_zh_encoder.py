"""Offline encoder contracts. The real bundle is exercised by release checks."""

import hashlib
import runpy
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from mempalace_evolve.core import zh_encoder as zh


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    zh._load.cache_clear()
    monkeypatch.setenv("MEMPALACE_ZH_MODEL_DIR", str(tmp_path))
    monkeypatch.setenv("MEMPALACE_EMBEDDING_BACKEND", "auto")
    for name in zh.MODEL_FILES:
        body = f"fixture {name}".encode()
        (tmp_path / name).write_bytes(body)
        monkeypatch.setitem(zh.MODEL_FILES, name, hashlib.sha256(body).hexdigest())
    yield tmp_path
    zh._load.cache_clear()


def test_hash_or_missing_configuration_never_loads(bundle, monkeypatch):
    called = []
    monkeypatch.setattr(zh, "ChineseEncoder", lambda path: called.append(path))
    monkeypatch.setenv("MEMPALACE_EMBEDDING_BACKEND", " HASH ")
    assert zh.get_encoder() is None
    monkeypatch.delenv("MEMPALACE_ZH_MODEL_DIR")
    monkeypatch.delenv("MEMPALACE_EMBEDDING_BACKEND")
    assert zh.get_encoder() is None
    assert not called


def test_replacement_refreshes_singleton(bundle, monkeypatch):
    calls = []

    def load(path):
        calls.append(path)
        return zh._verified(path, "model_quantized.onnx")

    monkeypatch.setattr(zh, "ChineseEncoder", load)
    model = bundle / "model_quantized.onnx"
    valid = model.read_bytes()
    model.write_bytes(b"bad")
    assert zh.get_encoder() is None
    assert zh.get_encoder() is None
    model.write_bytes(valid)
    assert zh.get_encoder() == valid
    assert zh.get_encoder() is zh.get_encoder()
    assert len(calls) == 2
    model.unlink()
    assert zh.get_encoder() is None


def test_query_prefix_mask_cls_normalization_and_input_order(bundle, monkeypatch):
    import onnxruntime
    import tokenizers

    observed = []

    class Tokenizer:
        @classmethod
        def from_str(cls, serialized):
            assert serialized == "fixture tokenizer.json"
            return cls()

        def enable_truncation(self, max_length):
            assert max_length == 512

        def no_padding(self):
            pass

        def encode(self, text):
            observed.append(text)
            return SimpleNamespace(
                ids=[101, len(observed), 102],
                attention_mask=[1, 1, 1],
                type_ids=[0, 0, 0],
            )

    class Session:
        def __init__(self, model, sess_options, providers):
            assert providers == ["CPUExecutionProvider"]
            assert model == b"fixture model_quantized.onnx"
            assert 1 <= sess_options.intra_op_num_threads <= 2

        def run(self, names, feeds):
            assert names == ["last_hidden_state"]
            assert feeds["attention_mask"].tolist() == [[1, 1, 1]]
            assert feeds["token_type_ids"].tolist() == [[0, 0, 0]]
            assert all(value.dtype == np.int64 for value in feeds.values())
            result = np.zeros((1, 3, 512), dtype=np.float32)
            result[0, 0, feeds["input_ids"][0, 1]] = 2
            result[0, 1, 0] = 1000
            return [result]

    monkeypatch.setattr(tokenizers, "Tokenizer", Tokenizer)
    monkeypatch.setattr(onnxruntime, "InferenceSession", Session)
    encoder = zh.get_encoder()
    docs = encoder.encode(["提示词", "数据库"])
    query = encoder.encode(["存储"], query=True)
    assert observed == ["提示词", "数据库", zh.QUERY_PREFIX + "存储"]
    assert docs.shape == (2, 512) and docs.dtype == np.float32
    assert docs.argmax(axis=1).tolist() == [1, 2]
    assert query[0, 3] == 1 and query[0, 0] == 0
    np.testing.assert_allclose(np.linalg.norm(docs, axis=1), [1.0, 1.0])
    assert encoder.encode([]).shape == (0, 512)
    with pytest.raises(TypeError):
        encoder.encode("single string")


def test_verify_only_never_downloads_or_mutates(bundle, monkeypatch):
    fetch = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools" / "fetch_zh.py"))
    monkeypatch.setattr(
        "urllib.request.urlopen", lambda *a, **kw: pytest.fail("unexpected network")
    )
    before = sorted(bundle.iterdir())
    with pytest.raises(ValueError, match="SHA-256"):
        fetch["prepare"](bundle, True)
    assert sorted(bundle.iterdir()) == before
