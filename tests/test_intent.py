"""Question role, negative evidence, and query cache boundaries."""

import pytest
from mempalace_evolve.core.intent import alignment, classify
from mempalace_evolve.core.lexical import BM25Index, fuse, rerank
from mempalace_evolve.core.retrieval import _cross_rank, _pool_size
from collections import OrderedDict


def test_decision_prefers_approved_over_draft():
    intent = classify("最后采用的是哪种配送方式？")
    assert sum(alignment(intent, "经讨论，正式决定采用铁路运输。")) > 0
    assert sum(alignment(intent, "物流方案还在讨论，计划采用航空。")) < 0
    assert sum(alignment(classify("如何编写代码"), "决定取消假期。")) == 0


def test_reason_promotes_causal_evidence_only_in_plausible_neighborhood():
    q = "为什么网络连接频繁中断？"
    docs = [
        {"id": str(i), "content": s}
        for i, s in enumerate(
            [
                "网络连接频繁中断的问题仍在评估。",
                "核查发现线路被挖断，导致网络连接频繁中断。",
                "因为装修，所以决定取消展览。",
            ]
        )
    ]
    vec = [("0", 0.81), ("1", 0.80), ("2", 0.22)]
    lex = BM25Index(docs).search(q)
    top = rerank(q, fuse(vec, lex), vec, lex, docs)
    assert top[0]["id"] == "1"
    assert top[0]["features"]["cause"] > 0
    assert top[-1]["features"]["intent"] == 0


def test_previous_policy_can_still_be_found():
    old = "旧版排班规定从周三开始"
    new = "新版排班调整为周五开始"
    for query, a, b in [("原先几号开始排班", old, new), ("现在排班哪天开始", new, old)]:
        intent = classify(query)
        assert alignment(intent, a)[2] > alignment(intent, b)[2]


def test_reranker_budget_expands_on_close_contests():
    assert _pool_size([{"score": 1.0}] * 14) == 12
    assert _pool_size([{"score": 1.0}] + [{"score": 0.4}] * 13) == 4
    assert _pool_size([{"score": 1.0}] * 5 + [{"score": 0.2}] * 10) == 8


def test_pair_cache_never_reuses_changed_documents_or_batch(monkeypatch):
    from mempalace_evolve.core import cross_encoder

    class Model:
        name = "test-v1"
        calls = 0

        def score(self, q, docs):
            self.calls += 1
            return [float(i) for i in range(len(docs))]

    model = Model()
    monkeypatch.setattr(cross_encoder, "get_reranker", lambda: model)
    cache = OrderedDict()
    data = {"a": {"content": "confidential content"}, "b": {"content": "second note"}}

    def run(query="example", ids="ab"):
        rows = [{"score": 0.5, "id": k} for k in ids]
        _cross_rank(query, rows, data, cache)
        return rows

    first = run()
    assert first[0]["id"] == "b" and not first[0]["pair_cache_hit"]
    assert run()[0]["pair_cache_hit"] and model.calls == 1
    data["b"]["content"] = "different"
    assert not run()[0]["pair_cache_hit"]
    run(ids="ba")
    run("another query")
    model.name = "test-v2"
    run()
    assert model.calls == 5
    assert "confidential" not in str(cache) and "another query" not in str(cache)


def test_clear_cache_is_explicit_and_preserves_notes(palace, monkeypatch):
    from mempalace_evolve.desktop import DesktopStore, DesktopError

    store = DesktopStore(palace)
    key = palace.remember("本地读书笔记")
    assert store.dispatch({"op": "clear_vector_cache"})["message"]
    assert store.dispatch({"op": "list"})["items"][0]["id"] == key

    def fail(*args, **kwargs):
        raise ValueError("缓存清理失败")

    monkeypatch.setattr(palace.advanced_query.index._cache, "clear", fail)
    with pytest.raises(DesktopError, match="清理失败"):
        store.dispatch({"op": "clear_vector_cache"})
