"""Cache eviction across SDK maintenance paths, including a second wing."""

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from mempalace_evolve.core import consolidation, dedup
from mempalace_evolve.core.vector_cache import VectorCache
from mempalace_evolve.evolution.pipeline import EvolutionPipeline


def _cached_ids(palace, ids):
    """Seed a previous process's cache without loading the retrieval index."""
    cache = VectorCache(palace.path)
    keys = [("test", key, b"x" * 32) for key in ids]
    cache.put({key: np.ones(3) for key in keys})

    def remaining():
        return {key[1] for key in cache.lookup(keys, 3)}

    assert remaining() == set(ids)
    return remaining


def test_remember_merge_evicts_previous_revision(palace, monkeypatch):
    key = palace.remember("归档编号记录")
    other = palace.remember("星期五去游泳")
    remaining = _cached_ids(palace, [key, other])
    monkeypatch.setattr(
        dedup,
        "check_and_deduplicate",
        lambda **kwargs: {"action": "merge", "matched_id": key, "matched_content": "归档编号记录"},
    )
    assert palace.remember("归档编号记录有了补充说明") == key
    assert remaining() == {other}


@pytest.mark.parametrize("method", ["consolidate", "evolve"])
def test_merges_evict_even_beyond_the_report_preview(palace, method, monkeypatch):
    monkeypatch.setattr(EvolutionPipeline, "run", lambda *args, **kwargs: {})
    monkeypatch.setattr(consolidation, "KnowledgeGraph", lambda: pytest.fail("default graph"))
    collection = palace._get_collection()
    ids = [f"row-{i}" for i in range(12)]
    now = datetime.now(timezone.utc).isoformat()
    collection.add(
        ids=ids,
        documents=[f"Report number {i // 2} filed" + "." * (i % 2) for i in range(len(ids))],
        metadatas=[{"wing": palace.wing, "room": "notes", "filed_at": now} for _ in ids],
    )
    other = palace.remember("绘图 使用 矢量图形")
    remaining = _cached_ids(palace, [other, *ids])
    if method == "consolidate":
        report = palace.consolidate(dry_run=True)
        assert report["merged"]["count"] == 6
        assert report["kg_updates"]["count"] == 1
        assert palace.count_triples() == 0
        assert remaining() == {other, *ids}
    getattr(palace, method)()
    if method == "consolidate":
        assert palace.count_triples() == 1
    assert len(collection.get(ids=ids, include=[])["ids"]) == 6
    assert remaining() == {other}


@pytest.mark.parametrize("method", ["compress_old_memories", "evolve"])
def test_cleanup_preserves_another_wing_in_the_same_room(palace, method, monkeypatch):
    monkeypatch.setattr(EvolutionPipeline, "run", lambda *args, **kwargs: {})
    collection = palace._get_collection()
    old = (datetime.now(timezone.utc) - timedelta(days=120)).isoformat()
    ids = ["old-a", "old-b", "foreign"]
    collection.add(
        ids=ids,
        documents=["Old item A.", "Old item B.", "Separate wing."],
        metadatas=[
            {"wing": w, "room": "notes", "filed_at": old, "importance": 0.1}
            for w in [palace.wing, palace.wing, "another"]
        ],
    )
    other = palace.remember("最近更新的说明")
    remaining = _cached_ids(palace, [other, *ids])
    getattr(palace, method)()
    assert collection.get(ids=ids, include=[])["ids"] == ["foreign"]
    assert remaining() == {other, "foreign"}
