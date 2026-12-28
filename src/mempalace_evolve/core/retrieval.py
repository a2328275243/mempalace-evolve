"""Query-time retrieval shared by the SDK, adapters and Windows library.

Chroma remains the system of record. The independent Chinese index never writes
its 512-dimensional vectors into the existing 384-dimensional collection.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import threading
from collections import OrderedDict
from datetime import datetime, timezone

from mempalace_evolve.core.lexical import BM25Index, fuse, rerank
from mempalace_evolve.core.lifecycle import is_expired
from mempalace_evolve.core.zh_encoder import get_encoder
from mempalace_evolve.exceptions import ValidationError

logger = logging.getLogger("mempalace.retrieval")
_CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f]")
MODES = ("semantic", "bm25", "fusion", "hybrid", "deep")
DEEP_POOL = 12


def _cross_rank(query, rows, records):
    """Rerank a fixed prefix only; changing the requested page size keeps the same order."""
    from mempalace_evolve.core.cross_encoder import get_reranker

    model = get_reranker()
    for row in rows:
        row["cross_encoder"] = None
    if model is None or not rows:
        return
    window = rows[:DEEP_POOL]
    try:
        logits = model.score(query, [records[row["id"]]["content"] for row in window])
        if len(logits) != len(window) or not all(math.isfinite(v) for v in logits):
            raise ValueError("Invalid pair scores")
    except Exception as exc:
        logger.warning(
            "Deep reranking unavailable (%s); retaining hybrid order", type(exc).__name__
        )
        return
    for row, logit in zip(window, logits):
        row["cross_encoder"] = model.name
        row["logit"] = logit
        row["hybrid_score"] = row["score"]
        # Compress the uncalibrated logit to a bounded ranking signal. It is
        # not a probability and never replaces the exact-match evidence.
        pair = 0.5 + 0.5 * math.tanh(logit / 6.0)
        row["score"] = 0.4 * row["hybrid_score"] + 0.6 * pair
    rows[:DEEP_POOL] = sorted(window, key=lambda r: (-r["score"], r["id"]))


def eligible(
    collection,
    wing,
    *,
    shared=False,
    room=None,
    memory_types=None,
    tags=None,
    time_from=None,
    time_to=None,
    metadata_filter=None,
):
    """Apply scope, expiry and user constraints before computing IDF or ranking."""
    scope = {"wing": wing}
    if shared:
        scope = {"$or": [scope, {"memory_type": "procedural"}]}
    clauses = [scope]
    if room:
        clauses.append({"room": room})
    if memory_types:
        clauses.append({"memory_type": {"$in": list(memory_types)}})
    for field, value in (metadata_filter or {}).items():
        clauses.append({field: value})
    where = clauses[0] if len(clauses) == 1 else {"$and": clauses}
    batch = collection.get(where=where, include=["metadatas", "documents"])
    records = []
    for key, text, meta in zip(batch["ids"], batch["documents"], batch["metadatas"]):
        if not meta or is_expired(meta) or not text:
            continue
        if meta.get("wing") != wing and not (shared and meta.get("memory_type") == "procedural"):
            continue
        labels = [
            t.strip() for t in str(meta.get("tags", "")).replace("，", ",").split(",") if t.strip()
        ]
        if tags and not set(tags).intersection(labels):
            continue
        if time_from is not None or time_to is not None:
            try:
                stamp = datetime.fromisoformat(str(meta.get("filed_at", "")).replace("Z", "+00:00"))
                instant = (
                    stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
                ).timestamp()
            except (OverflowError, OSError, ValueError):
                continue
            if time_from is not None and instant < time_from:
                continue
            if time_to is not None and instant > time_to:
                continue
        records.append(
            {
                "id": key,
                "content": text,
                "room": meta.get("room", "general"),
                "tags": labels,
                "metadata": meta,
            }
        )
    return records


def _chunks(text):
    """Cover the end of long imported notes too, with 64 overlapping characters."""
    for start in range(0, len(text), 376):
        yield text[start : start + 440]
        if start + 440 >= len(text):
            break


class RetrievalIndex:
    """Bounded, in-memory accelerators private to a single MemPalace instance."""

    def __init__(self):
        self._lock = threading.RLock()
        self._vectors = OrderedDict()
        self._snapshot = None
        self._lexical = None

    def invalidate(self, keys=None):
        """Retire edited or deleted index entries without storing a second copy of the text."""
        with self._lock:
            self._lexical = None
            self._snapshot = None
            if keys is None:
                self._vectors.clear()
            else:
                changed = set(keys)
                for k in list(self._vectors):
                    if k[1] in changed:
                        del self._vectors[k]

    def _bm25(self, records):
        # A changing score / last_accessed does not require new postings.
        snapshot = tuple(
            (r["id"], hashlib.sha256(r["content"].encode()).digest(), r["room"], tuple(r["tags"]))
            for r in records
        )
        if self._snapshot != snapshot:
            self._lexical = BM25Index(records)
            self._snapshot = snapshot
        return self._lexical

    def _chinese(self, encoder, query, records):
        import numpy as np

        vector = encoder.encode([query], query=True)[0]
        chunks = []
        starts = []
        keys = []
        for row in records:
            starts.append(len(chunks))
            for chunk in _chunks(row["content"]):
                chunks.append(chunk)
                keys.append((encoder.name, row["id"], hashlib.sha256(chunk.encode()).digest()))
        vectors = []
        missing = []
        for i, k in enumerate(keys):
            value = self._vectors.get(k)
            if value is None:
                missing.append(i)
            else:
                self._vectors.move_to_end(k)
            vectors.append(value)
        for start in range(0, len(missing), 64):
            ids = missing[start : start + 64]
            batch = encoder.encode([chunks[i] for i in ids])
            for i, embedding in zip(ids, batch):
                k = keys[i]
                vectors[i] = self._vectors[k] = embedding.copy()
                if len(self._vectors) > 24000:
                    self._vectors.popitem(last=False)
        scores = np.maximum.reduceat(np.einsum("ij,j->i", np.asarray(vectors), vector), starts)
        return {r["id"]: float(s) for r, s in zip(records, scores)}

    def _dense(self, collection, query, records):
        encoder = get_encoder() if _CJK.search(query) else None
        if encoder is not None:
            try:
                return self._chinese(encoder, query, records), encoder.name
            except Exception as exc:
                logger.warning(
                    "BGE inference failed (%s); using the original index", type(exc).__name__
                )
        keys = [r["id"] for r in records]
        from mempalace_evolve.core.embeddings import get_ef_status

        model = "hash" if get_ef_status()["fallback"] else "all-MiniLM-L6-v2"
        try:
            # Use Chroma's persisted embeddings, even for pre-upgrade memories.
            result = collection.query(
                query_texts=[query], ids=keys, n_results=len(keys), include=["distances"]
            )
        except TypeError:
            # Older Chroma releases lack the ids argument.
            result = collection.query(
                query_texts=[query], n_results=collection.count(), include=["distances"]
            )
        allowed = set(keys)
        return {
            k: 1.0 - float(d)
            for k, d in zip(result["ids"][0], result["distances"][0])
            if k in allowed
        }, model

    def rank(self, collection, records, query, *, limit=10, threshold=0.8, mode="hybrid"):
        """Return ordered IDs with component scores, never memoized query results."""
        if mode not in MODES:
            raise ValidationError("mode must be semantic, bm25, fusion, hybrid or deep")
        if not records:
            self.invalidate()
            return []
        if not query.strip() or limit <= 0:
            return []
        with self._lock:
            return self._rank(collection, records, query, limit, threshold, mode)

    def _rank(self, collection, records, query, limit, threshold, mode):
        cap = 80 if mode in ("hybrid", "deep", "fusion") else max(80, limit)
        by_id = {r["id"]: r for r in records}
        cosine = {}
        backend = "none"
        if mode != "bm25":
            try:
                cosine, backend = self._dense(collection, query, records)
            except Exception as exc:
                if mode == "semantic":
                    raise
                logger.warning("Vector search unavailable (%s); using BM25", type(exc).__name__)
                backend = "unavailable"
        dense = sorted(
            ((k, v) for k, v in cosine.items() if 1 - v <= threshold + 1e-6),
            key=lambda x: (-x[1], x[0]),
        )[:cap]
        sparse = []
        if mode != "semantic":
            sparse = self._bm25(records).search(query, limit=cap)
            # Explicitly strict distance settings remain a hard filter. At the
            # default hybrid settings BM25 can rescue an exact but distant ID.
            if threshold < 0.7 and mode != "bm25":
                sparse = [(k, v) for k, v in sparse if 1 - cosine.get(k, -1) <= threshold + 1e-6]
        fused = fuse(dense, sparse, limit=cap * 2)
        if mode in ("hybrid", "deep"):
            depth = max(limit, DEEP_POOL) if mode == "deep" else limit
            ranked = rerank(query, fused, dense, sparse, by_id, limit=depth)
            if not ranked and dense:
                ranked = [{"id": key, "score": value} for key, value in dense[:depth]]
            if mode == "deep":
                _cross_rank(query, ranked, by_id)
                ranked = ranked[:limit]
        else:
            order = {"semantic": dense, "bm25": sparse, "fusion": fused}[mode]
            ranked = [{"id": key, "score": value} for key, value in order[:limit]]
        bm25 = dict(sparse)
        rrf = dict(fused)
        dense_rank = {key: i for i, (key, _) in enumerate(dense, 1)}
        sparse_rank = {key: i for i, (key, _) in enumerate(sparse, 1)}
        for hit in ranked:
            key = hit["id"]
            hit["score"] = round(float(hit["score"]), 7)
            hit.update(
                mode=mode,
                model=backend,
                cosine=cosine.get(key),
                bm25=bm25.get(key),
                dense_rank=dense_rank.get(key),
                bm25_rank=sparse_rank.get(key),
                rrf=rrf.get(key),
                reranked=mode in ("hybrid", "deep") and "features" in hit,
            )
        return ranked
