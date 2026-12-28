"""Synthetic unit contracts for lexical scoring; no model or database needed."""

import json
import math

import pytest

from mempalace_evolve.core.lexical import BM25Index, fuse, rerank


def _rows(*texts):
    return [{"id": str(i), "content": text} for i, text in enumerate(texts)]


def _rank(rows, query, dense):
    sparse = BM25Index(rows).search(query)
    return rerank(query, fuse(dense, sparse), dense, sparse, rows)


def test_positive_idf_and_length_norm_follow_bm25():
    rows = _rows("hello hello", "hello neighbour", "novelty")
    result = BM25Index(rows).search("hello")
    assert [key for key, _ in result] == ["0", "1"]
    idf = math.log1p((3 - 2 + 0.5) / (2 + 0.5))
    norm = 1.2 * (1.0 - 0.65 + 0.65 * 2 / (5 / 3))
    assert result[0][1] == pytest.approx(idf * 2.2 * 2 / (2 + norm))
    assert result[1][1] == pytest.approx(idf * 2.2 / (1 + norm))
    assert BM25Index(rows).search("hello hello") == result


def test_single_character_ngrams_and_phrase_order():
    index = BM25Index(_rows("海上航行", "上海航线", "港口地图"))
    assert index.search("上海")[0][0] == "1"
    assert [i for i, _ in index.search("图")] == ["2"]
    assert index.search("阿拉伯语") == []


@pytest.mark.parametrize(
    "query,correct,wrong",
    [
        ("RS485", "RS-485 串口电气特性", "RS-422 串口电气特性"),
        ("０ｘＦＥ", "错误码 0xFE", "错误码 0xFF"),
        ("编译 C++", "C++ 编译器", "C# 编译器"),
        ("config.yaml", r"etc\project\config.yaml", "etc/project/config.yml"),
        ("host/api", "host/api", "host-api"),
        ("ERR_IO_07", "发生 ERR_IO_07", "发生 ERR_IO_08"),
        ("访问 :8080", "访问 localhost:8080", "访问 localhost:8081"),
        ("版本 2.10", "版本 2.10", "版本 2.1"),
        ("参数范围", "参数范围是闭区间", "范围不同，参数有误"),
    ],
)
def test_mixed_script_and_technical_tokens(query, correct, wrong):
    result = BM25Index(_rows(wrong, correct)).search(query)
    assert result[0][0] == "1"
    assert result[0][1] > 0


def test_normalization_and_opaque_ids():
    rows = [{"id": "r31", "content": "确认 ＳＳＬ 证书"}]
    index = BM25Index(iter(rows))
    assert index.search("ssl") == index.search("ＳＳＬ")
    assert index.search("证书")[0][0] == "r31"
    assert index.search("ss") == []


def test_filter_metadata_and_tag_aliases():
    rows = _rows("桌游介绍", "预订讨论", "出行准备")
    rows[0]["tags"] = ["手册", "新手"]
    rows[1]["room"] = "general"
    rows[2]["metadata"] = {"room": "playground", "tags": "行李,材料"}
    index = BM25Index(rows)
    for query, key in [("手册", "0"), ("常规", "1"), ("交互记录", "2"), ("行李", "2")]:
        assert index.search(query, 1)[0][0] == key


def test_stable_ties_limit_empty_and_duplicate_ids():
    rows = _rows("x", "x", "x")
    index = BM25Index(reversed(rows))
    assert index.search("x", 2) == index.search("x")[:2]
    assert [k for k, _ in index.search("x")] == ["0", "1", "2"]
    assert not index.search("x", 0)
    assert not index.search("？！.（）")
    assert not index.search("")
    assert not BM25Index([]).search("abc")
    with pytest.raises(ValueError):
        BM25Index(rows * 2)


def test_rrf_ignores_score_units_deduplicates_and_works_with_one_source():
    dense = [("a", 0.8), ("a", 0.7), ("x", 0.6), ("y", float("nan"))]
    sparse = [("b", 452), ("x", 213)]
    result = fuse(dense, sparse)
    assert [k for k, _ in result] == ["x", "a", "b"]
    assert result[0][1] == pytest.approx(2 / 22)
    assert fuse(dense, [(k, s / 10000) for k, s in sparse]) == result
    assert fuse([], sparse, 1)[0] == ("b", 1 / 21)
    assert fuse([], []) == []
    assert fuse(dense, sparse, 0) == []


def test_semantic_gap_beats_incomplete_surface_match():
    query = "夜里难入睡可以怎么办"
    rows = _rows("睡前放松和深呼吸有助于改善失眠。", "深夜里有一群鸟飞过。", "聚会安排")
    scored = _rank(rows, query, [("0", 0.91), ("1", 0.56), ("2", 0.35)])
    assert scored[0]["id"] == "0"
    assert scored[0]["features"]["semantic"] > scored[1]["features"]["semantic"]
    assert query not in json.dumps(scored, ensure_ascii=False, allow_nan=False)


def test_rerank_resolves_close_models_and_reports_conflicts():
    rows = _rows("镜头编号 XR-204", "镜头编号 XR-240")
    result = _rank(rows, "镜头编号 XR-240", [("0", 0.92), ("1", 0.83)])
    assert result[0]["id"] == "1"
    assert result[0]["features"]["identifier_match"] == 1.0
    assert result[1]["features"]["identifier_conflict"] == 1.0
    assert result[0]["features"]["bm25"] > result[1]["features"]["bm25"]
    assert result[0]["features"]["phrase"] == 1.0


def test_current_fact_and_historical_intent():
    rows = _rows("专线联系人为小周", "专线联系人为小李")
    rows[0]["metadata"] = {"status": "superseded", "filed_at": "2023-01-01"}
    rows[1]["metadata"] = {"filed_at": "2025-01-01T00:00:00Z"}
    dense = [("0", 0.8), ("1", 0.8)]
    current = _rank(rows, "当前专线联系人", dense)
    assert current[0]["id"] == "1"
    assert current[0]["features"]["recency"] == 1.0
    assert current[1]["features"]["status_adjustment"] < 0
    previous = _rank(rows, "以前专线联系人", dense)
    assert previous[0]["id"] == "0"


def test_priority_and_missing_inputs():
    rows = _rows("会议地点", "会议地点")
    rows[0]["metadata"] = {"importance": float("nan"), "filed_at": "unknown"}
    rows[1]["metadata"] = {"enhanced_importance": 1, "importance": 0}
    sparse = [("unknown", 4), ("0", 1), ("1", 1)]
    fused = [("unknown", 9), ("0", 8), ("1", 8)]
    result = rerank("最新会议地点", fused, [], sparse, {r["id"]: r for r in rows}, 2)
    assert [r["id"] for r in result] == ["1", "0"]
    assert result[0]["features"]["importance"] == 1.0
    json.dumps(result, allow_nan=False)
    assert not rerank("电脑", fused, [], [], [], 2)
    assert not rerank("电脑", fused, [], [], rows, 0)
    assert not rerank("", fused, [], [], rows)
