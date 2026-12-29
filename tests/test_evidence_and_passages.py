"""A match must be backed by the right passage, scope and version."""

import hashlib
import json

import numpy as np
import pytest

from benchmarks.contrast import build_contrast
from benchmarks.quality import DIGESTS
from mempalace_evolve.core import cross_encoder, retrieval
from mempalace_evolve.core.consolidation import identify_duplicates
from mempalace_evolve.core.evidence import assess, question
from mempalace_evolve.core.lexical import BM25Index, fuse, rerank
from mempalace_evolve.desktop import DesktopError, DesktopStore


def test_contrast_has_symmetric_answers_and_separate_unanswerable_cases():
    ds = build_contrast()
    raw = (json.dumps(ds, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    assert hashlib.sha256(raw).hexdigest() == DIGESTS["contrast"]
    assert sorted(q["relevant"][0] for q in ds["queries"]) == sorted(r["id"] for r in ds["corpus"])
    assert len(ds["absent"]) == 8
    assert all("relevant" not in q for q in ds["absent"])


def test_identical_notes_in_distinct_rooms_or_wings_are_independent():
    docs = [
        {"id": str(i), "document": "same text", "metadata": {"room": r, "wing": w}}
        for i, (r, w) in enumerate([("a", "a"), ("a", "b"), ("b", "a"), ("b", "b")])
    ]
    assert identify_duplicates(docs) == []


def test_read_does_not_invalidate_edit_but_old_drafts_are_rejected(palace):
    db = DesktopStore(palace)
    key = palace.remember("发布脚本需要独立确认")
    doc = db.dispatch({"op": "list"})["items"][0]
    palace.recall("发布脚本")
    update = dict(
        op="save", id=key, expected_version=doc["edit_version"], content="发布脚本增加签字步骤"
    )
    db.dispatch(update)
    with pytest.raises(DesktopError, match="更新"):
        db.dispatch({**update, "content": "不应覆盖"})
    assert db._get(key)[1] == update["content"]


def test_current_query_omits_superseded_notes_even_when_their_wording_matches(palace):
    old = palace.remember("默认超时设为 20 秒", room="config")
    new = palace.remember("默认超时改为 50 秒", room="config")
    for mode in ["hybrid", "deep"]:
        query = "现在的默认超时"
        assert [r["id"] for r in palace.recall(query, mode=mode)] == [new]
        page = DesktopStore(palace).dispatch(dict(op="list", mode=mode, q=query))
        assert [r["id"] for r in page["items"]] == [new]
        assert old in [r["id"] for r in palace.recall("之前的默认超时", mode=mode)]
    assert DesktopStore(palace).dispatch({"op": "list"})["total"] == 2


@pytest.mark.parametrize(
    "query",
    ["Hello", "XR-240", "一号泵现在用哪个型号？", "MY-Server", "2.10.9", "测量热量", "23.5°C"],
)
def test_posting_evidence_matches_retokenizing_the_scoped_snapshot(query):
    records = [
        {
            "id": "a",
            "content": "hello MY-SERVER 一号泵 XR-240，温度为 23.5°C。",
            "tags": ["温度", "2.10.9"],
            "room": "测试",
        },
        {
            "id": "b",
            "content": "MYServer XR-204 how to measure 测量热量。",
            "tags": [],
            "room": "general",
        },
    ]
    idx = BM25Index(records)
    vec = [("a", 0.64), ("b", 0.59)]
    terms = idx.search(query)
    args = (query, fuse(vec, terms), vec, terms, records)
    assert rerank(*args, index=idx) == rerank(*args)


def test_long_note_uses_matched_chunk_in_the_cross_encoder_and_context(palace, monkeypatch):
    class Encoder:
        name = "bge-test-passages"

        def encode(self, texts, query=False):
            return np.array(
                [[1, 0] if ("索引" in t or "目录" in t) else [0, 1] for t in texts],
                dtype=np.float32,
            )

    pairs = []

    class Reranker:
        name = "test"

        def score(self, q, texts):
            pairs.extend(texts)
            return [1] * len(texts)

    monkeypatch.setattr(retrieval, "get_encoder", lambda: Encoder())
    monkeypatch.setattr(cross_encoder, "get_reranker", lambda: Reranker())
    content = "第一节是介绍。" + "一般事项。" * 260 + "末尾索引的顺序按出版日期倒排。"
    key = palace.remember(content)
    result = palace.recall("目录排序", mode="deep")[0]
    assert result["id"] == key and result["content"] == content
    start, end = result["explanation"]["retrieval"]["passage"]
    assert start > 500 and end <= len(content)
    assert pairs == [content[start:end]] and "倒排" in pairs[0]
    ctx = palace.context_for("目录排序")
    assert "倒排" in ctx and "第一节" not in ctx
    assert "第一节" in palace.context_for("第一节")


def test_literal_long_match_works_without_bge(palace, monkeypatch):
    monkeypatch.setattr(retrieval, "get_encoder", lambda: None)
    palace.remember("开头。" + "正文。" * 220 + "自检日志编号 AB-771。")
    assert "AB-771" in palace.context_for("AB-771")


def test_long_english_note_preserves_complete_identifier(palace, monkeypatch):
    monkeypatch.setattr(retrieval, "get_encoder", lambda: None)
    palace.remember("AB-7711 receives no updates. " + "Overview. " * 140 + "Reboot AB-771.")
    context = palace.context_for("Does ab-771 need restarting?")
    assert "Reboot AB-771" in context and "AB-7711" not in context


def test_utc_suffix_and_offset_age_the_same_way():
    from mempalace_evolve.core.lifecycle import decay_score, parse_saved_time

    stamp = "2023-06-05T12:02:03"
    assert parse_saved_time(stamp + "Z") == parse_saved_time(stamp + "+00:00")
    assert parse_saved_time(stamp).utcoffset().total_seconds() == 0
    assert decay_score(1, stamp + "Z", "") < 0.1
    assert decay_score(1, stamp + "Z", "") == pytest.approx(decay_score(1, stamp + "+00:00", ""))


def test_unrelated_procedures_do_not_fill_an_empty_project(tmp_palace):
    from mempalace_evolve import MemPalace

    with MemPalace(tmp_palace, wing="build") as a, MemPalace(tmp_palace, wing="travel") as b:
        key = a.remember("故障码 SYNC-310，等待 20 秒后重试。", room="errors")
        assert b.recall("SYNC-310")[0]["id"] == key
        for mode in ("hybrid", "bm25", "semantic", "deep"):
            assert not b.recall("订了几点的车票？", threshold=1.0, mode=mode)
            assert not b.recall("会议室可容纳 20 人吗？", threshold=1.0, mode=mode)
            assert not b.recall("故障码 SYNC-311", threshold=1.0, mode=mode)


def test_scope_guard_on_exceptions_and_negative_answers():
    q = question("雨天骑行队怎么过河？")
    body = "雨天骑行队由南桥通过，北桥只针对行人开放。"
    assert assess(q, body)[0] == 0
    assert assess(question("骑行队能否通行？"), "北桥仅限行人，不适用车辆。")[0] == 0
    assert assess(question("新的报到时间是什么？"), "正式时间另行通知。")[0] < 0
    assert assess(question("之前的报到时间是什么？"), "原定下午四点。")[0] > 0


def test_unavailable_form_is_a_reason_to_withhold_context(palace):
    palace.remember("海鸥打印店彩印需要提前预约，白天营业。")
    assert palace.recall("海鸥打印店彩印多少钱？")
    assert palace.context_for("海鸥打印店彩印多少钱？") == ""
    palace.remember("海鸥打印店彩印每页两元。")
    assert "两元" in palace.context_for("海鸥打印店彩印多少钱？")
