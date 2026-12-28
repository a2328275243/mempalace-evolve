"""Regression checks for the public ranking pipeline and its compatibility paths."""

from datetime import datetime, timezone
import numpy as np
import pytest

from mempalace_evolve import MemPalace, ValidationError
from mempalace_evolve.core import retrieval
from mempalace_evolve.desktop import DesktopStore


def test_chinese_model_numbers_and_inspectable_ranks(palace):
    other = palace.remember("实验台的传感器是 SHT35，负责记录湿度。")
    key = palace.remember("实验台的传感器是 SHT31，负责记录湿度。")
    assert key != other
    assert palace.recall("SHT35")[0]["drawer_id"] == other
    for mode in ("bm25", "fusion", "hybrid"):
        item = palace.recall("实验台 SHT31 湿度", mode=mode)[0]
        assert item["drawer_id"] == key
        evidence = item["explanation"]["retrieval"]
        assert item["_score"] == evidence["score"] == item["explanation"]["score"]["score"]
        assert evidence["mode"] == mode and evidence["bm25"] > 0
        assert evidence["bm25_rank"] == 1
        assert evidence["reranked"] == (mode == "hybrid")
    assert evidence["features"]["identifier_match"] > 0
    with pytest.raises(ValidationError, match="mode"):
        palace.recall("有效", mode="wrong")


def test_bm25_only_works_without_dense_backend_or_reembedding(palace, monkeypatch):
    key = palace.remember("重启服务出现 E_CONN_402")

    def fail(*args, **kwargs):
        pytest.fail("BM25 should not use the model")

    monkeypatch.setattr(retrieval, "get_encoder", fail)
    monkeypatch.setattr(palace._collection, "query", fail)
    from mempalace_evolve.core.embeddings import CachedEmbeddingFunction

    monkeypatch.setattr(CachedEmbeddingFunction, "__call__", fail)
    assert palace.recall("错误码 E_CONN_402", mode="bm25")[0]["drawer_id"] == key
    assert not palace.recall("ZXYBNM123999", mode="bm25")


def test_filters_precede_lexical_stats_and_semantic_ranking(tmp_palace):
    with MemPalace(tmp_palace, wing="read") as p, MemPalace(tmp_palace, wing="other") as other:
        target = p.remember(
            "共享项目关键字", room="design", tags=["中文", "甲"], metadata={"topic": "test"}
        )
        other.remember("共享项目关键字", room="design")
        p.remember("共享项目关键字", room="other")
        expired = p.remember("共享项目关键字 归档", room="design")
        p._collection.update(ids=[expired], metadatas=[{"expire_at": 1.0}])
        p.remember("共享项目关键字 其他类别", room="design", tags=["乙"])
        for mode in ("semantic", "bm25", "fusion", "hybrid"):
            hits = p.search(
                "共享项目关键字",
                room="design",
                mode=mode,
                tags=["甲"],
                metadata_filter={"topic": "test"},
            )
            assert [r["id"] for r in hits] == [target]
            assert not p.search(
                "共享项目关键字",
                mode=mode,
                tags=["甲"],
                time_from=datetime.now(timezone.utc).timestamp() + 60,
            )
            assert expired not in {r["id"] for r in p.search("共享项目关键字", mode=mode)}
        assert p.forget(target)
        assert all(
            h["drawer_id"] != target for h in p.recall("共享项目关键字", room="design", mode="bm25")
        )


def test_bge_side_index_is_separate_and_refreshes_after_edit(palace, monkeypatch):
    class Stub:
        name = "bge-test-only"
        documents = 0

        def encode(self, texts, query=False):
            if not query:
                self.documents += len(texts)
            return np.array(
                [[1, 0] if "下雨" in s or "雨伞" in s else [0, 1] for s in texts], dtype=np.float32
            )

    encoder = Stub()
    monkeypatch.setattr(retrieval, "get_encoder", lambda: encoder)
    store = DesktopStore(palace)
    short = store.dispatch(dict(op="save", content="不要忘记带雨伞", favorite=True))["item"]
    long = store.dispatch(dict(op="save", content="无关文字" * 230 + "雨伞"))["item"]

    def find():
        return palace.recall("下雨怎么办", mode="semantic")

    assert {h["drawer_id"] for h in find()} == {short["id"], long["id"]}
    calls = encoder.documents
    assert calls > 2 and find() and encoder.documents == calls
    page = store.dispatch(dict(op="list", q="下雨怎么办", mode="hybrid", favorite=True))
    assert page["total"] == 1 and page["items"][0]["id"] == short["id"]
    assert page["evidence"][short["id"]]["model"] == encoder.name
    store.dispatch(dict(op="save", id=short["id"], content="已经出门"))
    assert [h["drawer_id"] for h in find()] == [long["id"]]
    assert encoder.documents == calls + 1
    assert palace.forget(long["id"])
    assert find() == []
    assert (
        len(palace._collection.get(ids=[short["id"]], include=["embeddings"])["embeddings"][0])
        == 384
    )


def test_rest_and_sdk_return_same_explanation(tmp_palace):
    from fastapi.testclient import TestClient
    from mempalace_evolve.adapters.rest_api import create_app

    with TestClient(create_app(tmp_palace, wing="alpha")) as c:
        assert c.post("/remember", json={"content": "设备使用 NTC-100K 传感器"}).status_code == 200
        for mode in ("semantic", "bm25", "hybrid", "fusion"):
            response = c.post("/recall", json={"query": "NTC-100K 传感器", "mode": mode})
            assert response.status_code == 200
            data = response.json()["results"][0]
            assert data["explanation"]["retrieval"]["mode"] == mode
        assert c.post("/recall", json={"query": "设备", "mode": "bad"}).status_code == 422


def test_deep_is_bounded_stable_and_transparent(palace, monkeypatch):
    from mempalace_evolve.core import cross_encoder

    class Scorer:
        name = "stub"

        def score(self, query, texts):
            assert query == "network config"
            assert len(texts) == 12
            return [20.0 if j == 1 else -20.0 for j in range(len(texts))]

    palace.batch_remember([{"content": f"network config {i}"} for i in range(18)])
    initial = palace.recall("network config", mode="hybrid", limit=18)
    monkeypatch.setattr(cross_encoder, "get_reranker", lambda: Scorer())
    deep = palace.recall("network config", mode="deep", limit=18)
    assert len(deep) == len(initial) == 18
    assert deep[0]["id"] == initial[1]["id"]
    assert deep[0]["id"] == palace.recall("network config", mode="deep", limit=1)[0]["id"]
    assert deep[0]["explanation"]["retrieval"]["cross_encoder"] == "stub"
    assert [h["id"] for h in deep[12:]] == [h["id"] for h in initial[12:]]
    monkeypatch.setattr(cross_encoder, "get_reranker", lambda: None)
    fallback = palace.recall("network config", mode="deep", limit=18)
    assert [h["id"] for h in fallback] == [h["id"] for h in initial]
    assert fallback[0]["explanation"]["retrieval"]["cross_encoder"] is None


def test_bm25_pagination_is_not_a_fixed_top_200(palace):
    palace.batch_remember([{"content": f"throughput 编号 {i}"} for i in range(203)])
    store = DesktopStore(palace)
    tail = store.dispatch({"op": "list", "q": "throughput", "mode": "bm25", "offset": 200})
    assert tail["total"] == 203 and len(tail["items"]) == 3
    assert len(tail["evidence"]) == 3


def test_same_content_different_numbers_do_not_merge(palace):
    a = palace.remember("每晚自动执行数据库的完整备份，日志保留 30 天。")
    b = palace.remember("每晚自动执行数据库的完整备份，日志保留 90 天。")
    assert a != b
    assert palace.recall("备份日志保留90天")[0]["id"] == b
    assert palace.recall("备份日志保留30天")[0]["id"] == a
