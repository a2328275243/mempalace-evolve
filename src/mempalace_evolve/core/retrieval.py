"""Scoped retrieval with an independent, rebuildable Chinese vector cache."""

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
from mempalace_evolve.core.vector_cache import VectorCache
from mempalace_evolve.core.intent import semantic_view
from mempalace_evolve.core.zh_encoder import get_encoder
from mempalace_evolve.exceptions import ValidationError

logger = logging.getLogger("mempalace.retrieval")
_CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f]")
MODES = ("semantic", "bm25", "fusion", "hybrid", "deep")
DEEP_POOL = 12


def _pool_size(rows):
    """Spend more on near ties. Never use the requested page size as a signal."""
    if len(rows) <= 4:
        return len(rows)
    best = rows[0]["score"]
    tight = sum(row["score"] >= best - 0.055 for row in rows[:DEEP_POOL])
    if tight >= 9:
        return min(DEEP_POOL, len(rows))
    if tight >= 4:
        return min(8, len(rows))
    if best - rows[1]["score"] > 0.15:
        return 4
    return min(6, len(rows))


def _cross_rank(query, rows, records, cache):
    """Recheck an adaptive prefix. Cache whole batches to keep quantization identical."""
    from mempalace_evolve.core.cross_encoder import get_reranker

    model = get_reranker()
    for row in rows:
        row["cross_encoder"] = None
    if model is None or not rows:
        return
    window = rows[: _pool_size(rows)]
    texts = [records[row["id"]]["content"] for row in window]
    batch_key = (
        model.name,
        hashlib.sha256(query.encode()).digest(),
        tuple(hashlib.sha256(text.encode()).digest() for text in texts),
    )
    reused = batch_key in cache
    try:
        logits = cache[batch_key] if reused else model.score(query, texts)
        if len(logits) != len(window) or not all(math.isfinite(v) for v in logits):
            raise ValueError("Invalid pair scores")
        cache[batch_key] = tuple(logits)
        cache.move_to_end(batch_key)
        if len(cache) > 128:
            cache.popitem(last=False)
    except Exception as exc:
        logger.warning(
            "Deep reranking unavailable (%s); retaining hybrid order", type(exc).__name__
        )
        return
    for row, logit in zip(window, logits):
        row["cross_encoder"] = model.name
        row["pair_count"] = len(window)
        row["pair_cache_hit"] = reused
        row["logit"] = logit
        row["hybrid_score"] = row["score"]
        # Compress the uncalibrated logit to a bounded ranking signal. It is
        # not a probability and never replaces the exact-match evidence.
        pair = 0.5 + 0.5 * math.tanh(logit / 6.0)
        role = row.get("features", {}).get("intent", 0.0)
        row["score"] = 0.4 * row["hybrid_score"] + 0.6 * pair + 0.6 * role
    rows[: len(window)] = sorted(window, key=lambda r: (-r["score"], r["id"]))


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
    """Per-instance hot index backed by disposable, per-library document vectors."""

    def __init__(self, root=None):
        self._lock = threading.RLock()
        self._vectors = OrderedDict()
        self._pairs = OrderedDict()
        self._cache = VectorCache(root)
        self._pruned = False
        self.last_index = {}
        self._snapshot = None
        self._lexical = None

    def invalidate(self, keys=None):
        """Retire edited or deleted index entries without storing a second copy of the text."""
        with self._lock:
            self._lexical = None
            self._snapshot = None
            self._pairs.clear()
            if keys is None:
                self._vectors.clear()
            else:
                changed = set(keys)
                self._cache.invalidate(changed)
                for k in list(self._vectors):
                    if k[1] in changed:
                        del self._vectors[k]

    def clear_cache(self, *, strict=False):
        with self._lock:
            self.invalidate()
            self._pruned = False
            self.last_index = {}
            return self._cache.clear(strict=strict)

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

        view = semantic_view(query)
        if view:
            first, second = encoder.encode([query, view], query=True)
            vector = 0.65 * first + 0.35 * second
            norm = np.linalg.norm(vector)
            if norm > 0:
                vector = vector / norm
        else:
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
        in_memory = len(keys) - len(missing)
        if missing:
            cached = self._cache.lookup((keys[i] for i in missing), vector.shape[-1])
            gaps = []
            for i in missing:
                key = keys[i]
                if key not in cached:
                    gaps.append(i)
                else:
                    vectors[i] = self._vectors[key] = cached[key]
            missing = gaps
            while len(self._vectors) > 24000:
                self._vectors.popitem(last=False)
        for start in range(0, len(missing), 64):
            ids = missing[start : start + 64]
            batch = encoder.encode([chunks[i] for i in ids])
            for i, embedding in zip(ids, batch):
                k = keys[i]
                vectors[i] = self._vectors[k] = embedding.copy()
                if len(self._vectors) > 24000:
                    self._vectors.popitem(last=False)
            self._cache.put({keys[i]: vectors[i] for i in ids})
        self.last_index = {
            "chunks": len(keys),
            "encoded": len(missing),
            "memory": in_memory,
            "disk": len(keys) - in_memory - len(missing),
        }
        scores = np.maximum.reduceat(np.einsum("ij,j->i", np.asarray(vectors), vector), starts)
        return {r["id"]: float(s) for r, s in zip(records, scores)}

    def _dense(self, collection, query, records):
        encoder = get_encoder() if _CJK.search(query) else None
        if encoder is not None:
            try:
                if not self._pruned and self._cache.enabled and self._cache.path.is_file():
                    # Scope filters cannot be used here: other wings share this cache.
                    try:
                        self._cache.prune(collection.get(include=[])["ids"])
                        self._pruned = True
                    except Exception:
                        logger.debug("Skipping optional vector cache maintenance")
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
                _cross_rank(query, ranked, by_id, self._pairs)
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
