"""Disposable, cross-session Chinese vector cache contracts (no network or model weights)."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import numpy as np
import pytest

from mempalace_evolve.core.vector_cache import VectorCache


def key(note="record-123", text="天气预报", model="example-encoder-v1"):
    return model, note, hashlib.sha256(text.encode()).digest()


@pytest.fixture(autouse=True)
def enable(monkeypatch):
    monkeypatch.delenv("MEMPALACE_VECTOR_CACHE", raising=False)


def test_cold_read_creates_nothing_and_roundtrip_is_bit_exact(tmp_path):
    root = tmp_path / "未创建"
    cache = VectorCache(root)
    assert cache.lookup([key()], 3) == {}
    assert not root.exists()
    vector = np.array([0.123, -0.306, 0.602], dtype=np.float32)
    cache.put({key(): vector})
    fresh = VectorCache(root)
    hits = fresh.lookup([key(), key()], 3)
    assert set(hits) == {key()}
    assert hits[key()].dtype == np.float32
    np.testing.assert_array_equal(hits[key()], vector)
    hits[key()][0] = 0
    np.testing.assert_array_equal(cache.lookup([key()], 3)[key()], vector)
    assert not fresh.lookup([key()], 2)
    assert not fresh.lookup([key(text="周末下雪"), key(model="new"), key(note="different")], 3)
    assert not VectorCache(tmp_path / "other").lookup([key()], 3)


def test_large_batch_cross_process(tmp_path):
    root = tmp_path / "重启 测试"
    keys = [key(note=str(i)) for i in range(1300)]
    data = {k: np.array([0.5, float(i)], dtype=np.float32) for i, k in enumerate(keys)}
    VectorCache(root).put(data)
    code = """
import sys,hashlib
from mempalace_evolve.core.vector_cache import VectorCache
keys=[("example-encoder-v1",str(i),hashlib.sha256("天气预报".encode()).digest()) for i in range(1300)]
cache=VectorCache(sys.argv[1])
hits=cache.lookup(keys, 2)
assert len(hits)==1300
assert all(float(hits[k][1])==i for i,k in enumerate(keys))
assert cache.invalidate(str(i) for i in range(1150))==1150
"""
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    run = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code, str(root)],
        env=env,
        capture_output=True,
        timeout=60,
    )
    assert run.returncode == 0
    assert set(VectorCache(root).lookup(keys, 2)) == set(keys[1150:])


def test_content_identifiers_and_model_names_are_not_persisted_as_text(tmp_path):
    cache = VectorCache(tmp_path)
    marker = "private-document-name-672"
    content = "一段绝对不应该写进缓存的测试文字。"
    model = "mock-chinese-encoder-v19"
    cache.put({key(marker, content, model): np.zeros(512, dtype=np.float32)})
    for f in tmp_path.iterdir():
        raw = f.read_bytes()
        for value in (marker, content, model, str(tmp_path)):
            assert value.encode() not in raw
            assert value.encode("utf-16le") not in raw


def test_prune_all_models_and_revisions_by_record_id(tmp_path):
    cache = VectorCache(tmp_path)
    keys = [key("a"), key("a", model="v2"), key("a", text="changed"), key("b"), key("c")]
    cache.put({k: np.ones(4) for k in keys})
    assert cache.prune(["a", "b", "b"]) == 1
    assert cache.invalidate(["a", "not-present"]) == 3
    assert set(cache.lookup(keys, 4)) == {key("b")}
    assert cache.clear() == 1
    assert cache.lookup(keys, 4) == {}
    cache.put({key("b"): np.ones(4)})
    assert cache.prune([]) == 1


def test_capacity_and_replacing_same_key(tmp_path):
    cache = VectorCache(tmp_path, max_entries=2)
    cache.put({key("a"): np.ones(3), key("b"): np.ones(3)})
    cache.put({key("a"): np.ones(3) * 2})
    cache.put({key("c"): np.ones(3)})
    result = cache.lookup([key("a"), key("b"), key("c")], 3)
    assert set(result) == {key("a"), key("c")}
    np.testing.assert_array_equal(result[key("a")], [2, 2, 2])


def test_invalid_blobs_and_nonfinite_vectors_are_misses(tmp_path):
    cache = VectorCache(tmp_path)
    values = {
        key("a"): np.array([1.0, 2.0]),
        key("b"): np.array([3.0, 4.0]),
        key("c"): np.array([np.nan, 0]),
        key("d"): np.array([0.0, np.inf]),
        key("e"): np.zeros((2, 2)),
    }
    cache.put(values)
    assert set(cache.lookup(values, 2)) == {key("a"), key("b")}
    with closing(sqlite3.connect(cache.path)) as db, db:
        blob = db.execute("SELECT payload FROM vectors ORDER BY rowid LIMIT 1").fetchone()[0]
        db.execute("UPDATE vectors SET payload=?", (blob,))
    # Copying the bytes of a different vector must not silently change the rank.
    assert set(cache.lookup(values, 2)) == {key("a")}
    cache.put({key("b"): values[key("b")]})
    assert set(cache.lookup(values, 2)) == {key("a"), key("b")}


@pytest.mark.parametrize("kind", ["corrupt", "unknown", "newer"])
def test_cache_errors_do_not_destroy_existing_data(tmp_path, kind):
    cache = VectorCache(tmp_path)
    if kind == "corrupt":
        cache.path.write_bytes(b"not a sqlite database")
    elif kind == "unknown":
        with closing(sqlite3.connect(cache.path)) as db, db:
            db.execute("CREATE TABLE unrelated(content TEXT)")
    else:
        cache.put({key(): np.ones(4)})
        with closing(sqlite3.connect(cache.path)) as db, db:
            db.execute("PRAGMA user_version=42")
    before = cache.path.read_bytes()
    assert cache.lookup([key()], 4) == {}
    cache.put({key(): np.zeros(4)})
    assert cache.invalidate(["record-123"]) == 0
    assert cache.clear() == 0
    with pytest.raises(ValueError, match="清理失败") as error:
        cache.clear(strict=True)
    assert str(cache.path) not in str(error.value)
    assert cache.path.read_bytes() == before


def test_disabled_cache_and_unwritable_root(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMPALACE_VECTOR_CACHE", " OFF ")
    cache = VectorCache(tmp_path)
    assert not cache.enabled
    cache.put({key(): np.ones(3)})
    assert cache.lookup([key()], 3) == {}
    assert not list(tmp_path.iterdir())
    blocked = tmp_path / "unavailable"
    blocked.write_bytes(b"x")
    unusable = VectorCache(blocked, enabled=True)
    unusable.put({key(): np.ones(3)})
    assert unusable.lookup([key()], 3) == {}
    assert blocked.read_bytes() == b"x"


def test_concurrent_readers_and_writers_do_not_mix_entries(tmp_path):
    def write(i):
        cache = VectorCache(tmp_path)
        entries = {key(str(j)): np.array([i, j]) for j in range(i * 8, (i + 1) * 8)}
        cache.put(entries)
        for k, v in cache.lookup(entries, 2).items():
            np.testing.assert_array_equal(v, entries[k])

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(write, range(10)))
    hit = VectorCache(tmp_path).lookup([key(str(j)) for j in range(80)], 2)
    assert len(hit) == 80
    for j in range(80):
        np.testing.assert_array_equal(hit[key(str(j))], [j // 8, j])


def test_backup_scope_excludes_cache_and_its_sidecars(tmp_path):
    from mempalace_evolve.backup import _managed

    cache = VectorCache(tmp_path)
    for suffix in ("", "-wal", "-shm", "-journal"):
        assert not _managed(cache.path.name + suffix)


def test_explicit_clear_still_works_after_disabling(tmp_path, monkeypatch):
    cache = VectorCache(tmp_path)
    cache.put({key(): np.ones(8)})
    monkeypatch.setenv("MEMPALACE_VECTOR_CACHE", "0")
    disabled = VectorCache(tmp_path)
    assert disabled.lookup([key()], 8) == {}
    disabled.put({key("other"): np.ones(8)})
    assert disabled.clear(strict=True) == 1
    assert disabled.clear(strict=True) == 0
    assert cache.lookup([key(), key("other")], 8) == {}


def test_transient_lock_falls_back_then_recovers(tmp_path):
    cache = VectorCache(tmp_path)
    cache.put({key("first"): np.ones(3)})
    with closing(sqlite3.connect(cache.path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            cache.put({key("blocked"): np.zeros(3)})
            assert key("blocked") not in cache.lookup([key("blocked")], 3)
            with pytest.raises(ValueError, match="清理失败"):
                cache.clear(strict=True)
        finally:
            db.rollback()
    cache.put({key("blocked"): np.ones(3)})
    assert len(cache.lookup([key("first"), key("blocked")], 3)) == 2


@pytest.fixture
def encoder(monkeypatch):
    from mempalace_evolve.core import retrieval

    class CountingEncoder:
        name = "mock-encoder-a"
        encoded = 0

        def encode(self, texts, query=False):
            if not query:
                self.encoded += len(texts)
            return np.array(
                [[1.0, 0.0] if "青" in t else [0.0, 1.0] for t in texts], dtype=np.float32
            )

    model = CountingEncoder()
    monkeypatch.setattr(retrieval, "get_encoder", lambda: model)
    return model


def test_reopening_library_reuses_vectors_and_respects_model_revision(tmp_palace, encoder):
    from mempalace_evolve import MemPalace
    from mempalace_evolve.desktop import DesktopStore

    with MemPalace(tmp_palace, wing="one") as writer:
        store = DesktopStore(writer)
        first = store.dispatch(dict(op="save", content="青色画纸", room="A"))["item"]
        store.dispatch(dict(op="save", content="红色画纸", room="B"))
        assert writer.recall("青", mode="semantic")[0]["drawer_id"] == first["id"]
        assert encoder.encoded == 2
    with MemPalace(tmp_palace, wing="one") as reader:
        assert reader.recall("青", mode="semantic")[0]["drawer_id"] == first["id"]
        assert reader.advanced_query.index.last_index["disk"] == 2
        assert encoder.encoded == 2
        store = DesktopStore(reader)
        store.dispatch(dict(op="save", id=first["id"], content="蓝色画纸", room="A"))
        assert reader.recall("青", mode="semantic") == []
        assert encoder.encoded == 3
        assert reader.forget(first["id"])
    with MemPalace(tmp_palace, wing="one") as reopened:
        assert len(reopened.recall("红", mode="semantic")) == 1
        assert encoder.encoded == 3
        encoder.name = "mock-encoder-b"
        assert len(reopened.recall("红", mode="semantic")) == 1
        assert encoder.encoded == 4


def test_full_library_pruning_does_not_drop_other_wings(tmp_palace, encoder):
    from mempalace_evolve import MemPalace

    for wing in ("one", "two"):
        with MemPalace(tmp_palace, wing=wing) as writer:
            writer.remember("青色记录 " + wing, room="A")
            writer.remember("红色记录 " + wing, room="B")
            writer.recall("青", mode="semantic")
    assert encoder.encoded == 4
    for wing in ("one", "two"):
        with MemPalace(tmp_palace, wing=wing) as reader:
            rows = reader.recall("青", room="A", mode="semantic")
            assert [r["content"] for r in rows] == ["青色记录 " + wing]
            assert reader.advanced_query.index.last_index["disk"] == 1
            assert len(reader.recall("红", mode="semantic")) == 1
    assert encoder.encoded == 4
