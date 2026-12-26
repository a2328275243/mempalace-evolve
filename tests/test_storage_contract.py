"""Regression tests for persistence, isolation and previously silent write failures."""

from unittest.mock import Mock

import pytest

from mempalace_evolve import MemPalace, StorageError


def test_repeated_query_observes_room_threshold_and_deletion(palace):
    query = "database service"
    first = palace.remember("database service configuration", room="config")
    second = palace.remember("database service decision", room="decisions")
    palace.remember(query, room="errors")
    assert [r["drawer_id"] for r in palace.recall(query, room="config")] == [first]
    results = palace.recall(query, room="decisions")
    assert [r["drawer_id"] for r in results] == [second]
    assert results[0]["explanation"]["created_at"] == results[0]["metadata"]["filed_at"]
    assert not palace.recall(query, room="decisions", threshold=0)
    assert palace.recall(query, room="decisions")
    assert palace.forget(second)
    assert not palace.recall(query, room="decisions")
    assert not palace.forget(second)


def test_repeated_query_observes_expiry_and_other_clients(tmp_palace):
    with MemPalace(tmp_palace) as reader, MemPalace(tmp_palace) as writer:
        memory_id = writer.remember("short lived fact", ttl=60)
        assert reader.recall("short lived fact")
        writer._get_collection().update(ids=[memory_id], metadatas=[{"expire_at": 1.0}])
        assert not reader.recall("short lived fact")
        assert not reader.search("short lived fact", mode="semantic")
        assert not reader.hybrid_search("short lived fact", room="general")
        writer.remember("short lived fact replacement")
        assert [r["content"] for r in reader.recall("short lived fact")] == [
            "short lived fact replacement"
        ]


def test_renewing_expired_memory_reactivates_the_existing_id(palace):
    memory_id = palace.remember("a fact with an expired deadline", ttl=30)
    palace._collection.update(ids=[memory_id], metadatas=[{"expire_at": 1.0}])
    assert not palace.recall("expired deadline")
    assert palace.remember("a fact with an expired deadline") == memory_id
    assert palace.recall("expired deadline")[0]["drawer_id"] == memory_id


def test_wing_ownership_on_import_listing_review_and_deletion(tmp_palace):
    with MemPalace(tmp_palace, wing="a") as a, MemPalace(tmp_palace, wing="b") as b:
        private = a.remember("private note", room="notes")
        own = b.remember("own note", room="notes")
        assert [item["id"] for item in b.iter_all_items()] == [own]
        assert [item["id"] for item in b.search_by_metadata({"room": "notes"})] == [own]
        assert not b.mark_reviewed(private)
        assert not b.snooze_memory(private)
        assert not b.forget(private)
        deleted = b.batch_forget([private, own, "missing", own])
        assert (deleted.requested, deleted.deleted, deleted.not_found) == (3, 1, 2)
        assert a.stats()["total"] == 1 and b.stats()["total"] == 0
        assert b.import_memories(a.export())["imported"] == 1
        assert b.stats()["total"] == 1 and a.stats()["total"] == 1
        assert b.export()["memories"][0]["wing"] == "b"


def test_shared_experience_respects_room(tmp_palace):
    with MemPalace(tmp_palace, wing="a") as a, MemPalace(tmp_palace, wing="b") as b:
        shared = a.remember("restart after timeout", room="errors")
        assert b.recall("restart after timeout", room="errors")[0]["drawer_id"] == shared
        assert not b.recall("restart after timeout", room="notes")


def test_same_source_retains_distinct_memories_and_counts_duplicates(palace):
    first = palace.remember("one", source="inbox")
    second = palace.remember("two", source="inbox")
    assert first != second
    batch = palace.batch_remember(
        [{"content": value, "source": "inbox"} for value in ("one", "three", "three", "four")]
    )
    assert (batch.total, batch.stored, batch.duplicates) == (4, 2, 2)
    assert batch.ids[0] == first and batch.ids[1] == batch.ids[2]
    memories = palace.export()["memories"]
    assert {item["content"] for item in memories} == {"one", "two", "three", "four"}
    assert all(item["source_file"] == "inbox" for item in memories)


def test_backend_errors_do_not_return_successful_ids(palace, monkeypatch):
    monkeypatch.setattr(palace._collection, "add", Mock(side_effect=OSError("write failed")))
    with pytest.raises(StorageError):
        palace.remember("unwritten")
    with pytest.raises(StorageError):
        palace.batch_remember([{"content": "unwritten"}])
    assert palace.stats()["total"] == 0


def test_room_scoped_similarity_and_semantic_search(palace):
    text = "PostgreSQL stores the production database"
    target = palace.remember(text, room="facts")
    palace.remember(text, room="notes")
    assert [m["id"] for m in palace.find_similar(text, room="facts")] == [target]
    results = palace.search(text, mode="semantic", room="facts")
    assert [r["metadata"]["room"] for r in results] == ["facts"]


def test_default_palace_honors_root_and_counts_its_own_triples(tmp_palace, monkeypatch):
    monkeypatch.setenv("MEMPALACE_ROOT", tmp_palace)
    with MemPalace() as palace, MemPalace(palace.path / "other") as other:
        assert str(palace.path) == tmp_palace
        palace.add_fact("project", "uses", "SQLite")
        assert palace.count_triples() == 1
        assert other.count_triples() == 0
