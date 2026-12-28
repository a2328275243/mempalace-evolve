"""Local Chinese/English BM25, reciprocal rank fusion and explainable reranking.

Callers supply records already filtered for access, room and TTL. This module has
no process-wide cache, disk I/O, optional tokenizer, remote call or model weights.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timezone
from heapq import nsmallest

from mempalace_evolve.core.intent import alignment, classify, facets, facet_score

Record = Mapping[str, object]
Ranking = Sequence[tuple[str, float]]

# Han spans get overlapping character n-grams. Keep the entire identifier before
# adding components: a version, error code or filename is often the only clue.
_HAN = r"\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U000323af"
_ALNUM = rf"[^\W_{_HAN}]"
_PARTS = re.compile(rf"(?P<han>[{_HAN}]+)|{_ALNUM}+(?:[-_./@]+{_ALNUM}+)*(?:\+\+|#)?")
_SPLIT = re.compile(r"[-_./@]+")
_DIGITS = re.compile(r"\d+")
_FILLER = frozenset("的了呢吗啊呀吧嘛么我你他她它们是个这那在和也有与请就把被之为")
_QUESTION = frozenset(
    "请问 现在 什么 怎样 怎么 如何 哪个 哪些 多少 哪里 为何 为什么 是否 能否 可以 需要 "
    "告诉 我的 这个 那个 之前 记得 帮我 最近 最新 当前 "
    "the a an my our is was were are to of for and what which where how do does did".split()
)
_HISTORY = re.compile(
    r"以前|之前|原先|原来|旧版|曾经|历史|最初|过去|\b(?:old|previous|formerly|original)\b"
)
_CURRENT = re.compile(r"现在|最新|当前|最近|目前|当下|\b(?:current|now|latest|recent)\b")
_CJK_QUESTION = re.compile(
    "|".join(sorted((t for t in _QUESTION if not t.isascii()), key=lambda t: (-len(t), t)))
)

_K1 = 1.2
_B = 0.65
_RRF_K = 20


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().replace("\\", "/")


def _tokenize(text: str) -> tuple[Counter[str], int]:
    terms: Counter[str] = Counter()
    length = 0
    for m in _PARTS.finditer(_normalize(text)):
        token = m.group()
        if m.lastgroup == "han":
            length += len(token)
            for size in (1, 2, 3):
                terms.update(token[i : i + size] for i in range(len(token) - size + 1))
        else:
            length += 1
            terms[token] += 1
            components = re.split("[/@]+", token)
            if len(components) > 1:
                terms.update(components)
            for component in components:
                parts = _SPLIT.split(component)
                if len(parts) > 1:
                    terms.update(parts)
                    # A compact alias finds "AB123" inside "AB-123". Keep dots
                    # so versions such as 2.10 remain distinct from 210.
                    if "." not in component:
                        terms["".join(parts)] += 1
    return terms, length


def _metadata(record: Record) -> Mapping:
    metadata = record.get("metadata")
    return metadata if isinstance(metadata, Mapping) else {}


def _fields(record: Record) -> tuple[str, str, str]:
    meta = _metadata(record)
    tags = record.get("tags") or meta.get("tags") or ""
    if isinstance(tags, (tuple, list)):
        tags = " ".join(map(str, tags))
    room = str(record.get("room") or meta.get("room") or "")
    room += {"general": " 常规", "playground": " 交互记录"}.get(room, "")
    return str(record.get("content") or ""), str(tags), room


def _identifier(term: str) -> bool:
    return bool(_DIGITS.search(term)) or term.endswith(("#", "++")) or bool(_SPLIT.search(term))


def _weight(term: str, single: bool) -> float:
    if single:
        return 1.0
    if term in _QUESTION or term in _FILLER:
        return 0.0
    if _identifier(term):
        return 2.0
    if not ("\u3400" <= term[0] <= "\u9fff" or ord(term[0]) >= 0x20000):
        return 1.3
    if len(term) == 1:
        return 0.22
    if any(char in _FILLER for char in term):
        return 0.12
    return 1.05 if len(term) == 2 else 0.8


def _query_weights(query: str) -> dict[str, float]:
    # Do not create cross-boundary n-grams containing question scaffolding.
    terms, _ = _tokenize(_CJK_QUESTION.sub(" ", query))
    if not terms:
        terms, _ = _tokenize(query)
    # Non-repeated query terms prevent repeated question words dominating BM25.
    return {t: w for t in terms if (w := _weight(t, len(terms) == 1))}


def _cut(scores: Mapping[str, float], limit: int) -> list[tuple[str, float]]:
    return nsmallest(limit, scores.items(), key=lambda pair: (-pair[1], pair[0]))


class BM25Index:
    """Read-only in-memory inverted index for one filtered snapshot of a library."""

    def __init__(self, records: Iterable[Record]):
        lengths: dict[str, float] = {}
        postings: dict[str, list[tuple[str, float]]] = defaultdict(list)
        for record in records:
            key = record["id"]
            if not isinstance(key, str) or not key or key in lengths:
                raise ValueError("Each record must have a unique, nonempty string id")
            tf: Counter[str] = Counter()
            size = 0.0
            for text, boost in zip(_fields(record), (1.0, 0.8, 0.35)):
                terms, length = _tokenize(text)
                size += length * boost
                for t, count in terms.items():
                    tf[t] += count * boost
            lengths[key] = max(1.0, size)
            for t, count in tf.items():
                postings[t].append((key, count))

        n = len(lengths)
        average = sum(lengths.values()) / n if n else 1.0
        norm = {k: _K1 * (1.0 - _B + _B * size / average) for k, size in lengths.items()}
        # Freeze term contributions once. Unseen query terms never grow this index.
        for t, posting in postings.items():
            df = len(posting)
            idf = math.log1p((n - df + 0.5) / (df + 0.5))
            postings[t] = [(k, idf * (_K1 + 1) * tf / (norm[k] + tf)) for k, tf in posting]
        self._postings = dict(postings)

    def search(self, query: str, limit: int = 100) -> list[tuple[str, float]]:
        """Return matching IDs and raw positive BM25 scores, best first."""
        if limit <= 0:
            return []
        scores: dict[str, float] = defaultdict(float)
        for term, weight in _query_weights(query).items():
            for key, value in self._postings.get(term, ()):
                scores[key] += value * weight
        return _cut(scores, limit)


def _unique(ranking: Ranking) -> dict[str, float]:
    result: dict[str, float] = {}
    for key, score in ranking:
        if math.isfinite(score):
            # Convert NumPy scalar similarities from an optional vector index.
            result.setdefault(key, float(score))
    return result


def fuse(dense: Ranking, sparse: Ranking, limit: int = 100) -> list[tuple[str, float]]:
    """Equal-weight RRF over two descending lists. Each ID votes once per list."""
    scores: dict[str, float] = defaultdict(float)
    for ranking in (dense, sparse):
        for rank, key in enumerate(_unique(ranking), 1):
            scores[key] += 1.0 / (_RRF_K + rank)
    return _cut(scores, limit)


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, value)) if math.isfinite(value) else 0.0


def _timestamp(record: Record) -> float:
    meta = _metadata(record)
    raw = (
        record.get("updated")
        or meta.get("updated_at")
        or meta.get("filed_at")
        or record.get("created")
    )
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (ValueError, OverflowError, OSError):
        return 0.0


def _prior(record: Record, historical: bool) -> tuple[float, float]:
    meta = _metadata(record)
    state = meta.get("status", record.get("status"))
    penalty = 0.0
    if state == "superseded":
        penalty = 0.04 if historical else -0.22
    elif state == "stale" or meta.get("stale") is True:
        penalty = 0.0 if historical else -0.10
    try:
        prior = _clamp(float(meta.get("enhanced_importance", meta.get("importance", 0.5))))
    except (TypeError, ValueError, OverflowError):
        prior = 0.5
    return prior, penalty


def _anchors(query: str) -> set[str]:
    # Only whole query identifiers are required; components are optional evidence.
    return {m.group() for m in _PARTS.finditer(query) if _identifier(m.group())}


def _family(term: str) -> str:
    return _DIGITS.sub("#", term.replace("-", "").replace("_", ""))


def _canonical(term: str) -> str:
    return term.replace("-", "").replace("_", "")


def identifiers(text: str) -> frozenset[str]:
    """Keep distinct numbers, versions and device codes separate during deduplication."""
    return frozenset(_anchors(_normalize(text)))


def rerank(
    query: str,
    fused: Ranking,
    dense: Ranking,
    sparse: Ranking,
    records: Iterable[Record] | Mapping[str, Record],
    limit: int = 10,
) -> list[dict]:
    """Reorder the fused candidate pool. Scores are ranking signals, not probabilities."""
    if limit <= 0:
        return []
    weights = _query_weights(query)
    if not weights:
        return []
    docs = records if isinstance(records, Mapping) else {r["id"]: r for r in records}
    candidates = {k: v for k, v in _unique(fused).items() if k in docs}
    if not candidates:
        return []
    vector, bm25 = _unique(dense), _unique(sparse)
    best_dense = max((vector.get(k, 0.0) for k in candidates), default=0.0)
    best_sparse = max((bm25.get(k, 0.0) for k in candidates), default=0.0)
    best_fused = max(candidates.values())
    query = _normalize(query).strip()
    anchors = _anchors(query)
    total = sum(weights.values())
    historical = bool(_HISTORY.search(query))
    current = not historical and bool(_CURRENT.search(query))
    intent = classify(query)
    constraints = facets(query)
    latest = max(_timestamp(docs[k]) for k in candidates) if current else 0.0
    output = []
    for key, rank_score in candidates.items():
        row = docs[key]
        text, tags, room = _fields(row)
        body = _normalize(text)
        terms = _tokenize("\n".join((text, tags, room)))[0]
        coverage = sum(w for term, w in weights.items() if term in terms) / total
        phrase = float(query in body and coverage >= 0.99)
        exact = conflict = 0.0
        if anchors:
            known = {_canonical(t) for t in terms}
            families = {_family(t) for t in terms if _identifier(t)}
            matched = {t for t in anchors if _canonical(t) in known}
            exact = len(matched) / len(anchors)
            conflict = sum(_family(t) in families for t in anchors - matched) / len(anchors)

        cosine = vector.get(key, 0.0)
        # A narrow cosine range is common for multilingual models. Reward
        # proximity to the best hit while retaining its absolute strength.
        semantic = _clamp(cosine) * math.exp(min(0.0, (cosine - best_dense) / 0.15))
        lexical = _clamp(bm25.get(key, 0.0) / best_sparse) if best_sparse > 0 else 0.0
        # A lone, weak character should not earn a full lexical signal merely
        # because this is the only sparse hit in the pool.
        lexical *= 0.25 + 0.75 * math.sqrt(coverage)
        rrf = _clamp(rank_score / best_fused) if best_fused > 0 else 0.0
        importance, status = _prior(row, historical)
        recent = 0.0
        if latest > 0 and (stamp := _timestamp(row)) > 0:
            recent = math.exp(min(0.0, (stamp - latest) / (86400 * 30)))
        # Boost answer-bearing evidence only inside a semantically plausible
        # neighborhood. A generic "decision" in a different project must not win.
        why, outcome, era = alignment(intent, body)
        support = _clamp(1 - max(0, best_dense - cosine - 0.09) / 0.14)
        if cosine < 0.3:
            support *= min(1.0, coverage * 1.6)
        if anchors:
            support *= 0.35 + 0.65 * exact
        facet = facet_score(constraints, body[:900])
        role = support * min(0.40, why + outcome + era + facet)
        score = (
            0.52 * semantic
            + 0.17 * lexical
            + 0.13 * rrf
            + 0.14 * coverage
            + 0.09 * phrase
            + 0.22 * exact
            - 0.22 * conflict
            + 0.04 * (importance - 0.5)
            + 0.06 * recent
            + status
            + role
        )
        features = {
            "cosine": cosine,
            "bm25": bm25.get(key, 0.0),
            "rrf": rank_score,
            "semantic": semantic,
            "lexical": lexical,
            "fusion": rrf,
            "coverage": coverage,
            "phrase": phrase,
            "identifier_match": exact,
            "identifier_conflict": conflict,
            "importance": importance,
            "recency": recent,
            "status_adjustment": status,
            "intent": role,
            "constraint": facet,
            "cause": why,
            "decision": outcome,
            "temporal": era,
        }
        output.append({"id": key, "score": score, "features": features})
    output.sort(key=lambda r: (-r["score"], r["id"]))
    return output[:limit]
