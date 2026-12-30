"""Advanced query module for MemPalace: hybrid search, filter enhancement, and result post-processing.

Provides:
- Hybrid search (semantic + keyword + metadata filter)
- Filter enhancement (time range, room, memory type, tags)
- Result scoring and ranking
"""

from __future__ import annotations

import logging
from typing import Any

from mempalace_evolve.core.retrieval import RetrievalIndex, eligible


logger = logging.getLogger("mempalace.advanced_query")


class AdvancedQuery:
    """Advanced query builder for MemPalace with hybrid search and filter enhancement."""

    def __init__(self, palace):
        self._palace = palace
        self._collection = None
        self.index = RetrievalIndex(palace.path)

    def _get_collection(self):
        if self._collection is None:
            self._collection = self._palace._get_collection()
        return self._collection

    def search(
        self,
        query: str | None = None,
        *,
        limit: int = 10,
        mode: str = "hybrid",
        room: str | None = None,
        threshold: float = 0.7,
        memory_types: list[str] | None = None,
        tags: list[str] | None = None,
        time_from: float | None = None,
        time_to: float | None = None,
        metadata_filter: dict[str, Any] | None = None,
        expand_kg: bool = False,
    ) -> list[dict[str, Any]]:
        """Unified search router. Delegates to hybrid_search or filter_by_metadata.

        Args:
            query: Natural language query. None triggers metadata-only mode.
            mode: hybrid, deep, semantic, bm25, fusion or metadata.
            limit, room, threshold, memory_types, tags, time_from, time_to,
            metadata_filter, expand_kg: Same as hybrid_search.

        Returns:
            List of matching memories.
        """
        filters = dict(
            room=room,
            memory_types=memory_types,
            tags=tags,
            time_from=time_from,
            time_to=time_to,
            metadata_filter=metadata_filter,
        )
        if not query or mode == "metadata":
            return self.filter_by_metadata(limit=limit, **filters)
        if mode == "hybrid":
            return self.hybrid_search(
                query, limit=limit, threshold=threshold, expand_kg=expand_kg, **filters
            )
        return self.rank(
            query, mode=mode, limit=limit, threshold=threshold, expand_kg=expand_kg, **filters
        )

    def rank(self, query, *, mode, limit, threshold, shared=False, expand_kg=False, **filters):
        """Filter once so every retriever sees exactly the same authorized records."""
        from mempalace_evolve.exceptions import ValidationError

        if not isinstance(query, str) or not query.strip():
            return []
        if not 0 <= threshold <= 1 or not isinstance(limit, int) or limit <= 0:
            raise ValidationError("Invalid search threshold or limit")
        collection = self._get_collection()
        if collection is None:
            return []
        palace = self._palace
        if mode in {"hybrid", "deep"} and not filters.get("metadata_filter"):
            from mempalace_evolve.core.evidence import question

            if question(query).current:
                filters.setdefault("active_only", True)
        from mempalace_evolve.core import authority
        from mempalace_evolve.workspace import strict_wings

        private = strict_wings(palace.path) if shared else ()
        records = eligible(
            collection, palace.wing, shared=shared, private_wings=private, query=query, **filters
        )
        records = authority.scoped_candidates(records, query)
        authority.annotate(records)
        records = [
            row
            for row in records
            if row["metadata"].get("wing") == palace.wing or row["review"] not in authority.BLOCKED
        ]
        matches = self.index.rank(
            collection, records, query, limit=limit, threshold=threshold, mode=mode
        )
        lookup = {r["id"]: r for r in records}
        output = []
        for match in matches:
            key = match["id"]
            record = lookup[key]
            meta = record["metadata"]
            similarity = match["cosine"]
            distance = max(0.0, 1.0 - similarity) if similarity is not None else 1.0
            hit = palace._make_recall_result(
                record["content"],
                meta,
                distance,
                key,
                source="wing" if meta.get("wing") == palace.wing else "procedural_global",
            )
            hit["id"] = key
            hit["_score"] = match["score"]
            explanation = hit["explanation"]
            explanation["authority"] = authority.evidence(record)
            explanation["legacy_score"] = explanation["score"]["score"]
            explanation["score"]["score"] = hit["_score"]
            explanation["retrieval"] = match
            if not match["dense_rank"]:
                explanation["match_reason"] = "bm25_term_match"
            output.append(hit)
        if expand_kg and output and len(output) < limit:
            seen = {x["drawer_id"] for x in output}
            extra = palace._kg_expand(output, seen, limit, room=filters.get("room"))
            output.extend(e for e in extra if e.get("drawer_id") in lookup)
        return output[:limit]

    def hybrid_search(
        self,
        query: str,
        *,
        limit: int = 10,
        room: str | None = None,
        threshold: float = 0.7,
        memory_types: list[str] | None = None,
        tags: list[str] | None = None,
        time_from: float | None = None,
        time_to: float | None = None,
        metadata_filter: dict[str, Any] | None = None,
        expand_kg: bool = False,
    ) -> list[dict[str, Any]]:
        """Multi-faceted search combining semantic vector search, metadata filtering, and optional KG expansion.

        Args:
            query: Natural language query.
            limit: Max results to return.
            room: Filter by room.
            threshold: Max distance (0-1, lower = more similar).
            memory_types: Filter by memory type(s): "semantic", "episodic", "procedural".
            tags: Filter by tags (memories must have at least one matching tag).
            time_from: Minimum filed_at timestamp (epoch seconds).
            time_to: Maximum filed_at timestamp (epoch seconds).
            metadata_filter: Additional metadata key-value filters.
            expand_kg: If True, expand results via knowledge graph relationships.

        Returns:
            List of matching memories with scores.
        """
        filters = dict(
            room=room,
            memory_types=memory_types,
            tags=tags,
            time_from=time_from,
            time_to=time_to,
            metadata_filter=metadata_filter,
        )
        output = self.rank(
            query, mode="hybrid", limit=limit, threshold=threshold, expand_kg=expand_kg, **filters
        )
        # Preserve the explicit-filter fallback used by existing applications.
        if not output and threshold >= 0.7 and (room or memory_types or tags or metadata_filter):
            rows = self.filter_by_metadata(limit=limit, **filters)
            for row in rows:
                row["explanation"] = {"match_reason": "metadata_only_fallback"}
            return rows
        return output

    def filter_by_metadata(
        self,
        *,
        limit: int = 50,
        room: str | None = None,
        memory_types: list[str] | None = None,
        tags: list[str] | None = None,
        time_from: float | None = None,
        time_to: float | None = None,
        metadata_filter: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Pure metadata filter search (no semantic similarity).

        Useful for programmatic queries where you know the exact fields.

        Args:
            limit: Max results.
            room: Filter by room.
            memory_types: Filter by memory type(s).
            tags: Filter by tags.
            time_from: Minimum filed_at timestamp.
            time_to: Maximum filed_at timestamp.
            metadata_filter: Additional metadata key-value filters.

        Returns:
            List of matching memories.
        """
        collection = self._get_collection()
        if collection is None:
            return []

        records = eligible(
            collection,
            self._palace.wing,
            room=room,
            memory_types=memory_types,
            tags=tags,
            time_from=time_from,
            time_to=time_to,
            metadata_filter=metadata_filter,
        )
        return [{key: r[key] for key in ("id", "content", "metadata")} for r in records[:limit]]


__all__ = ["AdvancedQuery"]
