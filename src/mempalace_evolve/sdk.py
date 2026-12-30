"""High-level SDK for mempalace-evolve.

Usage:
    from mempalace_evolve import MemPalace

    palace = MemPalace("~/my-project")
    palace.remember("JWT is used for auth", room="decisions")
    results = palace.recall("how does auth work?")
"""

from __future__ import annotations

import os
import logging
import math
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

try:
    from typing import Self
except ImportError:  # Python 3.10 compatibility
    from typing_extensions import Self

from mempalace_evolve.advanced_query import AdvancedQuery
from mempalace_evolve.core.lifecycle import is_expired
from mempalace_evolve.core import authority as auth
from mempalace_evolve.models import (
    BatchRememberResult,
    BatchRecallResult,
    BatchForgetResult,
)


logger = logging.getLogger("mempalace_evolve")
_REVISION_LOCK = threading.RLock()

# Memory type constants
SEMANTIC = "semantic"  # Facts, configs, decisions (project-scoped)
EPISODIC = "episodic"  # Specific events, conversations (project-scoped)
PROCEDURAL = "procedural"  # Experiences, patterns, lessons (globally shared)

# Room → memory type mapping (auto-classification)
_ROOM_TYPE_MAP = {
    "decisions": SEMANTIC,
    "config": SEMANTIC,
    "architecture": SEMANTIC,
    "project": SEMANTIC,
    "preferences": SEMANTIC,
    "errors": PROCEDURAL,  # Error patterns are transferable
    "error_patterns": PROCEDURAL,
    "daily_summaries": EPISODIC,
    "progress": EPISODIC,
    "general": EPISODIC,
}


def _available_sources(
    collection, wing: str, candidates: dict[tuple[str, str], str]
) -> dict[tuple[str, str], str]:
    """Choose fresh source keys only for IDs occupied by edited or expired records."""
    from mempalace_evolve.core.chroma_helper import _make_drawer_id
    from mempalace_evolve.exceptions import StorageError

    if not candidates:
        return {}
    ids = {_make_drawer_id(wing, room, key, 0): (room, key) for room, key in candidates}
    try:
        occupied = collection.get(ids=list(ids), include=["documents", "metadatas"])
    except Exception as exc:
        raise StorageError("Could not check for edited memories") from exc
    sources = {(room, key): key for room, key in candidates}
    for doc_id, text, meta in zip(occupied["ids"], occupied["documents"], occupied["metadatas"]):
        pair = ids[doc_id]
        # Another client may already have stored this exact content.
        if (
            meta.get("wing") == wing
            and meta.get("room") == pair[0]
            and text == candidates[pair]
            and not is_expired(meta)
        ):
            continue
        sources[pair] = f"{pair[1]}_{uuid4().hex}"
    return sources


class MemPalace:
    """Main entry point for the memory palace system.

    Provides a simple interface for storing and retrieving memories,
    managing knowledge graphs, and running evolution pipelines.
    """

    def __init__(
        self,
        palace_path: str | Path = None,
        wing: str = "global",
        auto_evolve: bool = False,
        evolve_interval: int = 3600,
        llm_enabled: bool | None = None,
        scoring_config: dict[str, Any] | None = None,
    ):
        """Initialize a MemPalace instance.
        Args:
            palace_path: Path to the palace directory. Defaults to ~/.mempalace
            wing: Wing/project name for scoping memories.
            auto_evolve: If True, run evolve() automatically in background.
            evolve_interval: Seconds between auto-evolve cycles (default 3600 = 1h).
            scoring_config: Per-room scoring rules. Example:
                {
                    "rooms": {
                        "decisions": {"weight": 2.0, "never_delete": True},
                        "errors": {"weight": 1.5, "min_score": 0.4},
                    },
                    "thresholds": {
                        "promote": 0.7,
                        "discard": 0.3,
                        "stale_days": 180,
                    }
                }
        """
        from mempalace_evolve.core.config import PalaceConfig

        if palace_path is None:
            palace_path = os.environ.get("MEMPALACE_ROOT") or Path.home() / ".mempalace"
        self._path = Path(palace_path).expanduser().resolve()
        self._path.mkdir(parents=True, exist_ok=True)
        self._wing = wing
        self._config = PalaceConfig(str(self._path))
        self._chroma = None
        self._kg = None
        self._layers = None
        self._evolve_thread = None
        self._evolve_stop = None
        self._scoring_config = scoring_config or {}
        if llm_enabled is not None:
            self._llm_enabled = llm_enabled
        else:
            # Auto-detect: enable if any common API key is in env
            self._llm_enabled = bool(
                os.environ.get("OPENAI_API_KEY")
                or os.environ.get("ANTHROPIC_API_KEY")
                or os.environ.get("GEMINI_API_KEY")
            )
        self._last_evolve_at: str | None = None
        self._advanced_query: AdvancedQuery | None = None
        self._auto_evolve = auto_evolve
        self._evolve_interval = evolve_interval
        if auto_evolve:
            self._start_auto_evolve(evolve_interval)

    def __enter__(self) -> Self:
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        """Context manager exit: auto-close."""
        self.close()
        return False

    @property
    def path(self) -> Path:
        return self._path

    @property
    def wing(self) -> str:
        return self._wing

    @property
    def advanced_query(self):
        """Access the AdvancedQuery interface for hybrid search and complex filtering."""
        if self._advanced_query is None:
            self._advanced_query = AdvancedQuery(self)
        return self._advanced_query

    def __repr__(self) -> str:
        """Human-readable representation of this palace instance."""
        return f"<MemPalace wing={self._wing!r} path={self._path}>"

    # ------------------------------------------------------------------
    # Core API
    # ------------------------------------------------------------------

    def remember(
        self,
        content: str,
        room: str = "general",
        *,
        memory_type: str | None = None,
        metadata: dict[str, Any] | None = None,
        source: str = "",
        ttl: int | None = None,
        tags: list[str] | None = None,
    ) -> str:
        """Store a memory in the palace.

        Args:
            content: The text content to remember.
            room: Room/category (e.g. "decisions", "errors", "config").
            memory_type: "semantic", "episodic", or "procedural".
                If None, auto-classified by room type.
                - procedural memories are globally shared across all wings.
                - semantic/episodic memories stay in the current wing.
            metadata: Optional metadata dict.
            source: Source identifier (file path, URL, etc).

        Returns:
            The drawer ID of the stored memory.
        """
        from mempalace_evolve.core.chroma_helper import add_drawer, _make_drawer_id
        from mempalace_evolve.exceptions import StorageError, ValidationError
        import hashlib

        if not isinstance(content, str):
            raise ValidationError("Memory content must be a string")
        if not content.strip():
            raise ValidationError("Memory content cannot be empty")
        if len(content) > 100_000:
            raise ValidationError("Memory content cannot exceed 100000 characters")
        if not isinstance(room, str) or not room.strip():
            raise ValidationError("Memory room must be a non-empty string")
        if ttl is not None and (not isinstance(ttl, int) or isinstance(ttl, bool) or ttl <= 0):
            raise ValidationError("Memory ttl must be a positive integer number of seconds")
        if metadata is not None and not isinstance(metadata, dict):
            raise ValidationError("Memory metadata must be a dictionary")
        if tags is not None and (
            not isinstance(tags, list)
            or any(not isinstance(tag, str) or not tag.strip() for tag in tags)
        ):
            raise ValidationError("Memory tags must be a list of non-empty strings")

        metadata = auth.provenance(metadata)
        # Auto-classify memory type based on room
        mtype = memory_type or _ROOM_TYPE_MAP.get(room, EPISODIC)

        # Dedup: O(1) content_hash lookup instead of O(N) get-all
        collection = self._get_collection()
        content_hash = hashlib.md5(content.encode()).hexdigest()[:12]
        expired_id = None
        previous = None
        if collection is not None:
            try:
                existing = collection.get(
                    where={
                        "$and": [
                            {"wing": self._wing},
                            {"room": room},
                            {"content_hash": content_hash},
                        ]
                    },
                    include=["metadatas", "documents"],
                )
                for key, body, old_meta in zip(
                    existing["ids"], existing["documents"], existing["metadatas"]
                ):
                    if body != content or auth.normalize(
                        old_meta.get("fact_scope", "")
                    ) != auth.normalize(metadata.get("fact_scope", "")):
                        continue
                    if auth.normalize(old_meta.get("fact_key", "")) != auth.normalize(
                        metadata.get("fact_key", "")
                    ):
                        continue
                    if not is_expired(old_meta) and old_meta.get("status") == "superseded":
                        previous = key
                        continue
                    if not is_expired(old_meta):
                        if (
                            auth.state(metadata) == "confirmed"
                            and auth.state(old_meta) != "confirmed"
                        ):
                            self.feedback(key, "confirm")
                        logger.debug("Dedup hit: %s", key)
                        return key
                    expired_id = key
            except Exception as _e:
                logger.debug("Dedup check failed: %s", _e)

        if collection is None:
            raise StorageError("Failed to initialize ChromaDB collection")

        if (
            previous
            and auth.state(metadata) in ("confirmed", "recorded")
            and not metadata.get("filed_at")
        ):
            from mempalace_evolve.review import active_successor

            with _REVISION_LOCK:
                current = active_successor(self, previous)
                if current:
                    if (
                        auth.state(current["metadata"]) == "confirmed"
                        and auth.source(metadata) not in ("user", "user_edit", "note")
                        and auth.state(metadata) != "confirmed"
                    ):
                        return previous
                    if self.revise(current["id"], content, expected_content=current["content"]):
                        return current["id"]
                    raise StorageError("The active version changed during reactivation")
        # Merge memory_type into metadata
        extra_meta = dict(metadata) if metadata else {}
        extra_meta["memory_type"] = mtype
        extra_meta["recall_count"] = extra_meta.get("recall_count", 0)
        extra_meta["cross_wing_hits"] = extra_meta.get("cross_wing_hits", 0)

        # TTL: auto-expire after ttl seconds
        if ttl is not None:
            expire_at = datetime.now(timezone.utc).timestamp() + ttl
            extra_meta["expire_at"] = expire_at

        # RBAC-style tags for access control labels
        if tags:
            extra_meta["tags"] = ",".join(tags)

        if expired_id:
            # Reuse the original ID so references to this fact remain valid.
            renewal = {"expire_at": extra_meta.get("expire_at")}
            if source:
                renewal["source_file"] = source
            if tags:
                renewal["tags"] = extra_meta["tags"]
            collection.update(ids=[expired_id], metadatas=[renewal])
            return expired_id

        # --- Similarity dedup: check for similar memories BEFORE storing ---
        dedup_threshold = self._scoring_config.get("dedup_threshold", 0.85)
        if (
            dedup_threshold > 0
            and not previous
            and not metadata.get("fact_scope")
            and not metadata.get("fact_key")
        ):
            from mempalace_evolve.core.dedup import check_and_deduplicate

            dedup_result = check_and_deduplicate(
                collection=collection,
                wing=self._wing,
                content=content,
                room=room,
                threshold=dedup_threshold,
                action=self._scoring_config.get("dedup_action", "skip"),
            )
            if dedup_result["action"] == "skip":
                logger.info(
                    "Skipped duplicate memory (similarity: %.2f)",
                    dedup_result["similar"][0]["similarity"],
                )
                # Return existing ID, no need to store
                return dedup_result["matched_id"]
            elif dedup_result["action"] == "merge":
                # Merge similar content into existing memory
                from mempalace_evolve.core.dedup import merge_similar_content

                existing_content = dedup_result["matched_content"]
                merged_content = merge_similar_content(existing_content, content)
                collection.update(
                    ids=[dedup_result["matched_id"]],
                    documents=[merged_content],
                    metadatas=[
                        {"content_hash": hashlib.md5(merged_content.encode()).hexdigest()[:12]}
                    ],
                )
                self.advanced_query.index.invalidate([dedup_result["matched_id"]])
                logger.info("Merged duplicate memory into %s", dedup_result["matched_id"])
                # Update metadata recall_count, etc.
                return dedup_result["matched_id"]

        # The same source can supply many different memories. Keep provenance
        # in metadata, separate from the deterministic content-based ID.
        source_key = f"sdk_{content_hash}"
        if previous or metadata.get("fact_key") or metadata.get("fact_scope"):
            source_key += "_" + uuid4().hex
        extra_meta["source_file"] = source or source_key
        identity = (room, source_key)
        source_key = _available_sources(collection, self._wing, {identity: content})[identity]
        chunk_index = 0
        stored = add_drawer(
            collection,
            wing=self._wing,
            room=room,
            content=content,
            source_file=source_key,
            chunk_index=chunk_index,
            added_by="sdk",
            extra_meta=extra_meta,
            check_existing=False,
        )
        if not stored:
            raise StorageError("Could not store memory")
        drawer_id = _make_drawer_id(self._wing, room, source_key, chunk_index)
        if (
            mtype == SEMANTIC
            and room in ("decisions", "config", "architecture", "preferences", "project")
            and extra_meta.get("status", "active") == "active"
            and auth.state(extra_meta) in ("recorded", "confirmed")
            and not metadata.get("filed_at")
        ):
            self._handle_contradiction(collection, drawer_id, content, room, extra_meta)
        logger.debug("Stored memory %s in %s/%s", drawer_id, self._wing, room)

        return drawer_id

    def get_due_for_review(self) -> list[dict]:
        """Get memories due for spaced repetition review.

        Returns:
            List of memory dicts due for review.
        """
        from mempalace_evolve.core.spaced_repetition import get_memories_due_for_review

        collection = self._get_collection()
        if not collection:
            return []
        return get_memories_due_for_review(collection, wing=self._wing)

    def mark_reviewed(self, drawer_id: str) -> bool:
        """Mark a memory as reviewed (for spaced repetition).

        Args:
            drawer_id: ID of the memory.

        Returns:
            True if successful.
        """
        from mempalace_evolve.core.spaced_repetition import mark_reviewed

        collection = self._get_collection()
        if not collection:
            return False
        return mark_reviewed(collection, drawer_id, 0, wing=self._wing)

    def snooze_memory(self, drawer_id: str, days: int = 1) -> bool:
        """Snooze a memory for N days.

        Args:
            drawer_id: ID of the memory.
            days: Days to snooze.

        Returns:
            True if successful.
        """
        from mempalace_evolve.core.spaced_repetition import snooze

        collection = self._get_collection()
        if not collection:
            return False
        return snooze(collection, drawer_id, days, wing=self._wing)

    def score_memories(self) -> dict:
        """Score all memories by importance (auto-scoring).

        Returns:
            Dict with scoring results.
        """
        from mempalace_evolve.core.importance_scorer import score_all_memories

        return score_all_memories(self)

    def top_memories(self, n: int = 10) -> list[dict]:
        """Get top N most important memories.

        Args:
            n: Number of memories to return.

        Returns:
            List of top memory dicts.
        """
        from mempalace_evolve.core.importance_scorer import get_top_memories

        return get_top_memories(self, n)

    def find_similar(
        self, content: str, room: str | None = None, threshold: float = 0.85
    ) -> list[dict]:
        """Find similar memories to the given content.

        Args:
            content: Content to search for.
            room: Optional room filter.
            threshold: Minimum similarity (0-1).

        Returns:
            List of similar memory dicts.
        """
        from mempalace_evolve.core.dedup import find_similar_memories

        collection = self._get_collection()
        if not collection:
            return []
        return find_similar_memories(collection, self._wing, content, room, threshold)

    def recall(
        self,
        query: str,
        *,
        limit: int = 5,
        room: str | None = None,
        threshold: float = 0.8,
        hybrid: bool = True,
        mode: str | None = None,
    ) -> list[dict[str, Any]]:
        """Rank this wing and shared procedural memories, with evidence.

        mode selects semantic, bm25, fusion (RRF), hybrid (RRF + rerank),
        or deep (hybrid plus a cross-encoder on up to 12 candidates).
        By default hybrid=True selects hybrid and enables graph expansion.
        hybrid=False defaults to semantic only. threshold limits vector distance;
        strict thresholds below 0.7 also gate lexical rescues in mixed modes.
        """
        from mempalace_evolve.exceptions import ValidationError

        if not isinstance(query, str):
            raise ValidationError("Recall query must be a string")
        if not query.strip():
            return []
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
            raise ValidationError("Recall limit must be an integer between 1 and 100")
        if room is not None and (not isinstance(room, str) or not room.strip()):
            raise ValidationError("Recall room must be a non-empty string when provided")
        if not isinstance(threshold, (int, float)) or not 0 <= threshold <= 1:
            raise ValidationError("Recall threshold must be between 0 and 1")

        mode = mode if mode is not None else ("hybrid" if hybrid else "semantic")
        output = self.advanced_query.rank(
            query,
            mode=mode,
            limit=limit,
            room=room,
            threshold=threshold,
            shared=True,
            expand_kg=hybrid and mode in ("hybrid", "deep"),
        )
        if output:
            from mempalace_evolve.workspace import record_use

            record_use(
                self,
                [
                    hit["drawer_id"]
                    for hit in output
                    if hit.get("drawer_id") and hit.get("metadata", {}).get("wing") == self.wing
                ],
            )
        return output

    def _compute_recall_score(self, distance: float, meta: dict) -> float:
        """Compute composite recall score: relevance + recency - stale penalty.

        Formula inspired by Stanford Generative Agents:
            score = relevance * 0.5 + recency * 0.3 + importance * 0.2

        - relevance: 1 - distance (vector similarity)
        - recency: exponential decay based on days since last access
        - importance: from metadata (enhanced_importance or default 0.5)
        - stale penalty: -0.3 if marked stale
        """
        # Relevance: invert distance (0 = perfect match → 1.0)
        relevance = max(0.0, 1.0 - distance)

        # Recency: exponential decay, half-life = 30 days
        recency = 0.5  # default if no timestamp
        last_accessed = meta.get("last_accessed") or meta.get("added_at", "")
        if last_accessed:
            try:
                if "T" in str(last_accessed):
                    ts = datetime.fromisoformat(str(last_accessed).replace("Z", "+00:00"))
                else:
                    ts = datetime.fromisoformat(str(last_accessed))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                days_ago = (datetime.now(timezone.utc) - ts).total_seconds() / 86400
                recency = math.exp(-0.023 * days_ago)  # half-life ≈ 30 days
            except (ValueError, TypeError):
                pass

        # Importance
        importance = 0.5
        try:
            importance = float(meta.get("enhanced_importance", meta.get("importance", 0.5)))
        except (ValueError, TypeError):
            pass

        # Composite score
        score = relevance * 0.5 + recency * 0.3 + importance * 0.2

        # Stale penalty: deprioritize outdated memories
        if meta.get("stale") or meta.get("status") == "stale":
            score -= 0.3

        # Superseded penalty: memory has been replaced by newer info
        if meta.get("status") == "superseded":
            score -= 0.4

        return round(score, 4)

    def _recall_score_components(self, distance: float, meta: dict) -> dict[str, float]:
        """Expose the inputs behind the composite recall score."""
        relevance = max(0.0, 1.0 - distance)
        recency = 0.5
        last_accessed = meta.get("last_accessed") or meta.get("added_at", "")
        if last_accessed:
            try:
                timestamp = datetime.fromisoformat(str(last_accessed).replace("Z", "+00:00"))
                if timestamp.tzinfo is None:
                    timestamp = timestamp.replace(tzinfo=timezone.utc)
                days_ago = (datetime.now(timezone.utc) - timestamp).total_seconds() / 86400
                recency = math.exp(-0.023 * days_ago)
            except (ValueError, TypeError):
                pass

        importance = 0.5
        try:
            importance = float(meta.get("enhanced_importance", meta.get("importance", 0.5)))
        except (ValueError, TypeError):
            pass

        status_penalty = 0.0
        if meta.get("stale") or meta.get("status") == "stale":
            status_penalty -= 0.3
        if meta.get("status") == "superseded":
            status_penalty -= 0.4
        return {
            "score": self._compute_recall_score(distance, meta),
            "relevance": round(relevance, 4),
            "recency": round(recency, 4),
            "importance": round(importance, 4),
            "status_penalty": round(status_penalty, 4),
        }

    def _make_recall_result(
        self,
        content: str,
        metadata: dict,
        distance: float,
        drawer_id: str,
        *,
        source: str = "wing",
    ) -> dict[str, Any]:
        """Build a recall result with evidence suitable for users and adapters."""
        score = self._recall_score_components(distance, metadata)
        status = metadata.get("status", "active")
        return {
            "drawer_id": drawer_id,
            "room": metadata.get("room", "general"),
            "content": content,
            "metadata": metadata,
            "distance": distance,
            "_score": score["score"],
            "source": source,
            "explanation": {
                "match_reason": "semantic_vector_similarity",
                "source": metadata.get("source_file", ""),
                "created_at": metadata.get("filed_at") or metadata.get("added_at", ""),
                "status": status,
                "is_superseded": status == "superseded",
                "superseded_by": metadata.get("superseded_by", ""),
                "superseded_by_id": metadata.get("superseded_by_id", ""),
                "score": score,
            },
        }

    def _handle_contradiction(
        self, collection, new_id: str, new_content: str, room: str, new_meta: dict
    ):
        """Only retire an older fact after its replacement has been stored."""
        from mempalace_evolve.core.revisions import replaces

        try:
            where = {"$and": [{"wing": self._wing}, {"room": room}]}
            result = collection.query(query_texts=[new_content], n_results=6, where=where)
            if not result or not result.get("documents"):
                return
            for key, text, meta in zip(
                result["ids"][0], result["documents"][0], result["metadatas"][0]
            ):
                if (
                    key == new_id
                    or not meta
                    or meta.get("wing") != self._wing
                    or meta.get("room") != room
                    or auth.state(meta) not in ("recorded", "confirmed")
                    or auth.normalize(meta.get("fact_key", ""))
                    != auth.normalize(new_meta.get("fact_key", ""))
                    or auth.normalize(meta.get("fact_scope", ""))
                    != auth.normalize(new_meta.get("fact_scope", ""))
                    or (
                        auth.state(meta) == "confirmed"
                        and auth.state(new_meta) != "confirmed"
                        and auth.source(new_meta) not in ("user", "user_edit", "note")
                    )
                    or not replaces(text, new_content)
                ):
                    continue
                stamp = auth.now()
                from .review import remove_derived

                remove_derived(self, [key])
                collection.update(
                    ids=[key, new_id],
                    metadatas=[
                        auth.retire(new_id, stamp),
                        {"versioned": True, "valid_from": stamp},
                    ],
                )
        except Exception as exc:
            logger.debug("Skipped optional revision detection (%s)", type(exc).__name__)

    def revise(self, drawer_id: str, content: str, *, expected_content: str) -> bool:
        """Correct an existing note by ID only if its content is still as read.

        Preserves the ID, category, tags and desktop version history. A missing,
        expired, superseded, out-of-scope, duplicate or changed note returns False.
        """
        from mempalace_evolve.desktop import DesktopError, DesktopStore
        from mempalace_evolve.exceptions import ValidationError

        if not all(
            isinstance(v, str) and v.strip() for v in (drawer_id, expected_content, content)
        ):
            raise ValidationError("Provide an ID, expected content and corrected content")
        if len(content) > 100_000:
            raise ValidationError("Memory content cannot exceed 100000 characters")
        with _REVISION_LOCK:
            store = DesktopStore(self)
            try:
                _, before, meta = store._get(drawer_id)
                if before != expected_content or meta.get("status") == "superseded":
                    return False
                if before != content:
                    store.dispatch(
                        {
                            "op": "save",
                            "id": drawer_id,
                            "room": meta.get("room", "general"),
                            "content": content,
                            "expected_content": before,
                        }
                    )
                return True
            except DesktopError:
                return False

    def forget(self, drawer_id: str) -> bool:
        """Delete a memory owned by this wing, returning whether it existed."""
        return self.batch_forget([drawer_id]).deleted == 1

    def digest(self, conversation: str | list[dict]) -> dict:
        """Auto-extract and store knowledge from a conversation.

        Args:
            conversation: Either a transcript string, or a list of
                message dicts [{"role": "user", "content": "..."}].

        Returns:
            Dict with extracted count and stored items.
        """
        from mempalace_evolve.evolution.candidate import CandidateExtractor

        if isinstance(conversation, list):
            transcript = "\n".join(
                f"{m.get('role', 'user')}: {m.get('content', '')}" for m in conversation
            )
        else:
            transcript = conversation

        extractor = CandidateExtractor()
        candidates = extractor.extract(transcript)

        stored = []
        for c in candidates:
            room = c.get("type", "general")
            drawer_id = self.remember(
                c["content"],
                room=room,
                metadata={"score": c["score"], "source": "digest"},
            )
            stored.append({"id": drawer_id, "type": room, "score": c["score"]})

        # Do not publish speculative triples from summaries to the shared graph.
        return {
            "extracted": len(candidates),
            "stored": stored,
            "triples": 0,
            "pending_triples": len(self._extract_triples(candidates)),
        }

    def context_for(self, query: str, *, limit: int = 10, max_tokens: int = 2000) -> str:
        """Select prompt evidence. A continuation request returns this project's handoff."""
        from mempalace_evolve.focus import plan

        return plan(self, query, limit=limit, max_tokens=max_tokens, track=True)["text"]

    def preview_context(self, query: str, *, limit: int = 10, max_tokens: int = 2000) -> dict:
        """Inspect the same evidence without incrementing usage or injection counters."""
        from mempalace_evolve.focus import plan

        return plan(self, query, limit=limit, max_tokens=max_tokens)

    def resume_project(self, *, max_tokens: int = 3000) -> dict:
        """Reconstruct this wing's live state and explicitly saved handoff."""
        from mempalace_evolve.workspace import resume

        return resume(self, budget=max_tokens, track=True)

    def save_checkpoint(
        self, fields: dict, *, expected_revision: str = "", origin: str = "user"
    ) -> dict:
        """Save a whole handoff. To update, send the revision from resume_project()."""
        from mempalace_evolve.workspace import checkpoint

        return checkpoint(self, fields, expected_revision=expected_revision, origin=origin)

    def review_queue(self) -> dict:
        """List unresolved values, unconfirmed inferences and rejected notes."""
        from mempalace_evolve.review import pending

        return pending(self)

    def resolve_conflict(self, conflict_id: str, selected_id: str) -> dict:
        """Confirm one current version, retaining the others in version history."""
        from mempalace_evolve.review import resolve

        with _REVISION_LOCK:
            return resolve(self, conflict_id, selected_id)

    def version_history(self, drawer_id: str) -> dict:
        """Show effective intervals, including prior editions saved by revise()."""
        from mempalace_evolve.review import history

        return history(self, drawer_id)

    def restore_version(self, drawer_id: str, version_id: str, *, expected_revision: str) -> dict:
        """Restore as a new revision only if the chain is unchanged."""
        from mempalace_evolve.review import restore

        with _REVISION_LOCK:
            return restore(self, drawer_id, version_id, expected_revision)

    def memory_info(self, drawer_id: str) -> dict:
        """Inspect source, verification and feedback independently of search score."""
        from mempalace_evolve.review import info

        return info(self, drawer_id)

    def feedback(
        self, drawer_id: str, action: str, *, expected_revision: str | None = None
    ) -> dict:
        """Record explicit useful, confirm or reject feedback."""
        from mempalace_evolve.review import feedback

        with _REVISION_LOCK:
            return feedback(self, drawer_id, action, expected_revision)

    def configure_project(self, *, strict: bool) -> dict:
        """Choose a separate graph and disable sharing both ways for this wing."""
        from mempalace_evolve.workspace import configure

        with _REVISION_LOCK:
            return configure(self, self.wing, strict=strict)

    def set_sharing(self, drawer_id: str, policy: str) -> dict:
        """Set this local note to private, shared or inherit."""
        from mempalace_evolve.review import share

        with _REVISION_LOCK:
            return share(self, drawer_id, policy)

    def export(self, format: str = "json", output: str | None = None):
        """Export all memories to JSON or Markdown.

        Args:
            format: "json" or "markdown".
            output: Optional file path. If None, returns data directly.

        Returns:
            Dict (json) or str (markdown).
        """
        from mempalace_evolve.export import export_json, export_markdown

        collection = self._get_collection()
        if format == "markdown":
            return export_markdown(collection, wing=self._wing, output=output)
        return export_json(collection, wing=self._wing, output=output)

    def import_memories(self, source: str | Path | list[dict]) -> dict:
        """Import memories from JSON file or list of dicts.

        Args:
            source: Path to a JSON file, or a list of memory dicts.
                Each dict should have: {"content": str, "room": str}
                Optional fields: "metadata", "source", "ttl", "tags",
                "wing" (defaults to current wing).

        Returns:
            {"imported": int, "skipped": int, "errors": list}
        """
        import json

        if isinstance(source, (str, Path)):
            with open(source, "r", encoding="utf-8") as f:
                items = json.load(f)
        else:
            items = source
        # Handle export wrapper format: {"memories": [...]}
        if isinstance(items, dict) and "memories" in items:
            items = items["memories"]

        if not isinstance(items, list):
            items = [items]

        imported = 0
        skipped = 0
        errors = []

        for item in items:
            content = item.get("content", "").strip()
            if not content:
                skipped += 1
                continue
            room = item.get("room", "general")
            metadata = item.get("metadata")
            source_file = str(item.get("source") or item.get("source_file") or "")
            ttl = item.get("ttl")
            tags = item.get("tags")
            try:
                self.remember(
                    content,
                    room=room,
                    metadata=metadata,
                    source=source_file,
                    ttl=ttl,
                    tags=tags,
                )
                imported += 1
            except Exception as e:
                errors.append({"content": content[:50], "error": str(e)})

        return {"imported": imported, "skipped": skipped, "errors": errors, "added": imported}

    def stats(self) -> dict:
        """Get memory palace statistics.

        Returns:
            Dict with total count, per-room distribution, KG entity count, etc.
        """
        collection = self._get_collection()
        result = {
            "wing": self._wing,
            "total": 0,
            "rooms": {},
            "kg_entities": 0,
            "lifecycle": {"active": 0, "stale": 0, "superseded": 0, "expired": 0},
        }

        if not collection:
            return result

        try:
            all_items = collection.get(
                where={"wing": self._wing},
                include=["metadatas"],
            )
            if all_items and all_items.get("ids"):
                result["total"] = len(all_items["ids"])
                for meta in all_items["metadatas"]:
                    room = meta.get("room", "general")
                    result["rooms"][room] = result["rooms"].get(room, 0) + 1
                    if is_expired(meta):
                        result["lifecycle"]["expired"] += 1
                    else:
                        status = meta.get("status", "active")
                        if status not in {"stale", "superseded"}:
                            status = "active"
                        result["lifecycle"][status] += 1
        except Exception as _e:
            logger.debug("Silent exception", exc_info=_e)

        try:
            kg = self._get_kg()
            entities = kg.get_all_entity_names()
            result["kg_entities"] = len(entities) if entities else 0
        except Exception as _e:
            logger.debug("Silent exception", exc_info=_e)

        return result

    # ------------------------------------------------------------------
    # Knowledge Graph
    # ------------------------------------------------------------------

    def add_fact(self, subject: str, predicate: str, obj: str) -> None:
        """Add a triple to the knowledge graph."""
        kg = self._get_kg()
        kg.add_triple(subject, predicate, obj)

    def import_triples(self, triples: list[dict]) -> dict:
        """Import multiple triples in a batch operation.

        Args:
            triples: List of triples, each with subject, predicate, object, etc.

        Returns:
            {"added": int, "skipped": int, "total": int}
        """
        kg = self._get_kg()
        return kg.import_triples(triples)

    def find_entity_by_fuzzy(self, name: str, threshold: float = 0.6) -> list[dict]:
        """Fuzzy-match entity names, useful for 'did you mean?' scenarios.

        Args:
            name: Entity name to search for.
            threshold: Minimum similarity ratio (0-1).

        Returns:
            List of matching entities with name, type, and similarity.
        """
        kg = self._get_kg()
        return kg.find_entity_by_fuzzy(name, threshold=threshold)

    def graph_traverse(
        self, start_entity: str, max_depth: int = 2, direction: str = "both"
    ) -> list[dict]:
        """Traverse the knowledge graph from a starting entity using BFS.

        Args:
            start_entity: Name of the starting entity.
            max_depth: Maximum traversal depth (default 2).
            direction: "outgoing", "incoming", or "both".

        Returns:
            List of edges with depth, subject, predicate, object.
        """
        kg = self._get_kg()
        return kg.graph_traverse(start_entity, max_depth=max_depth, direction=direction)

    def kg_stats(self) -> dict:
        """Return knowledge graph statistics.

        Returns:
            {"entities": int, "triples": int, "current_facts": int, "expired_facts": int, "relationship_types": list}
        """
        kg = self._get_kg()
        return kg.stats()

    def query_entity(self, entity: str, direction: str = "both") -> list[dict]:
        """Query knowledge graph for entity relationships."""
        kg = self._get_kg()
        return kg.query_entity(entity, direction=direction)

    def query_entity_v2(self, entity: str, as_of: str = None) -> dict:
        """Query knowledge graph returning structured result with separate incoming/outgoing lists.

        Args:
            entity: Entity name to query.
            as_of: Optional date string for temporal filtering.

        Returns:
            Dict with 'entity', 'outgoing', 'incoming' keys.
        """
        kg = self._get_kg()
        return kg.query_entity_v2(entity, as_of=as_of)

    def query_path(self, start_entity: str, end_entity: str, max_depth: int = 4) -> list[dict]:
        """Find shortest path between two entities in the knowledge graph.

        Args:
            start_entity: Name of the starting entity.
            end_entity: Name of the target entity.
            max_depth: Maximum traversal depth.

        Returns:
            List of edge dicts forming the path, or empty list if no path found.
        """
        kg = self._get_kg()
        return kg.query_path(start_entity, end_entity, max_depth=max_depth)

    def recall_stream(
        self,
        query: str,
        *,
        limit: int = 5,
        room: str | None = None,
        threshold: float = 0.8,
        hybrid: bool = True,
        mode: str | None = None,
    ):
        """Stream recall results as a generator.

        Same semantics as recall(), but yields results one-by-one instead of
        returning a batch list. Useful for real-time display in chat interfaces.

        Args:
            query: Natural language query.
            limit: Max results to yield.
            room: Optional room filter.
            threshold: Max distance (0-1, lower = more similar).
            hybrid: If True, expand via KG relationships.

        Yields:
            Dict with content, metadata, distance, _score, source.
        """
        results = self.recall(
            query, limit=limit, room=room, threshold=threshold, hybrid=hybrid, mode=mode
        )
        total = len(results)
        for i, item in enumerate(results):
            if i > 0:
                item["_stream_meta"] = {
                    "index": i,
                    "total": total,
                    "is_last": i == total - 1,
                }
            yield item

    # ------------------------------------------------------------------
    # Evolution Pipeline
    # ------------------------------------------------------------------

    def evolve(self, transcript: str | None = None) -> dict:
        """Run one evolution cycle (incremental: only processes new memories).

        Includes: candidate extraction → review → promote → consolidation → compress.
        Respects scoring_config for per-room weights and thresholds.

        Args:
            transcript: Optional session transcript to extract candidates from.

        Returns:
            Evolution report dict.
        """
        from datetime import datetime, timezone
        from mempalace_evolve.evolution.pipeline import EvolutionPipeline

        # Resolve scoring thresholds from config
        thresholds = self._scoring_config.get("thresholds", {})
        min_score = thresholds.get("discard", 0.30)
        promote_score = thresholds.get("promote", 0.45)
        stale_days = thresholds.get("stale_days", 180)

        pipeline = EvolutionPipeline(self)
        report = pipeline.run(transcript=transcript)

        # Consolidation: merge similar memories (incremental — only today's)
        try:
            collection = self._get_collection()
            if collection and collection.count() > 1:
                from mempalace_evolve.core.consolidation import (
                    get_today_drawers,
                    identify_duplicates,
                    merge_similar_drawers,
                )

                today = get_today_drawers(collection, wing=self._wing)
                if today:
                    dupes = identify_duplicates(today)
                    if dupes:
                        merged = merge_similar_drawers(
                            collection,
                            dupes,
                            dry_run=False,
                            kg=self._get_kg(),
                            invalidate=self.advanced_query.index.invalidate,
                        )
                        report["merged"] = merged
        except Exception as e:
            logger.debug("Consolidation skipped: %s", e)

        # Forgetting curve: compress old unused memories
        try:
            collection = self._get_collection()
            if collection and collection.count() > 10:
                from mempalace_evolve.core.lifecycle import find_compress_candidates

                candidates = find_compress_candidates(collection, compress_after_days=60)
                compress_count = sum(len(v) for v in candidates.values())
                if compress_count > 0:
                    report["compress_candidates"] = compress_count
        except Exception as e:
            logger.debug("Compress check skipped: %s", e)

        # Opportunistic evolve with configured thresholds
        try:
            collection = self._get_collection()
            if collection:
                from mempalace_evolve.evolution.opportunistic import (
                    run_opportunistic_evolve,
                )

                # Apply per-room never_delete protection
                rooms_config = self._scoring_config.get("rooms", {})
                protected_rooms = [
                    r for r, cfg in rooms_config.items() if cfg.get("never_delete", False)
                ]

                opp = run_opportunistic_evolve(
                    collection,
                    dry_run=False,
                    min_score=min_score,
                    promote_score=promote_score,
                    stale_days=stale_days,
                    protected_rooms=protected_rooms,
                    wing=self._wing,
                    kg=self._get_kg(),
                    invalidate=self.advanced_query.index.invalidate,
                )
                if opp.get("success"):
                    report["opportunistic"] = opp["results"]
        except Exception as e:
            logger.debug("Opportunistic evolve skipped: %s", e)

        # Record evolve timestamp for incremental next run
        self._last_evolve_at = datetime.now(timezone.utc).isoformat()

        return report

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Lifecycle management (TTL, compression, consolidation)
    # ------------------------------------------------------------------

    def purge_expired(self, ttl_days: int = 90, ttl_summary_days: int = 180) -> dict:
        """Purge expired (TTL) memories from the palace."""
        from mempalace_evolve.core.lifecycle import find_ttl_expired, purge_expired as _pe

        collection = self._get_collection()
        if not collection:
            return {"purged": 0, "purged_ids": []}
        expired = find_ttl_expired(
            collection, ttl_days=ttl_days, ttl_summary_days=ttl_summary_days, wing=self._wing
        )
        ids = [item.get("id", "") for item in expired if isinstance(item, dict)]
        if not ids:
            return {"purged": 0, "purged_ids": []}
        result = _pe(collection, ids)
        if result.get("purged"):
            self.advanced_query.index.invalidate(ids)
        result["purged_ids"] = ids
        return result

    def compress_old_memories(self, compress_after_days: int = 60, max_chars: int = 800) -> dict:
        """Compress old, unused memories into shorter summaries."""
        from mempalace_evolve.core.lifecycle import find_compress_candidates, compress_candidates

        collection = self._get_collection()
        if not collection:
            return {"candidates": 0, "compressed": 0}
        candidates = find_compress_candidates(collection, compress_after_days=compress_after_days)
        # A room name may be shared across wings. Never combine their contents.
        candidates = {
            room: [item for item in entries if item[2].get("wing") == self._wing]
            for room, entries in candidates.items()
        }
        if not candidates:
            return {"candidates": 0, "compressed": 0}
        import chromadb
        from mempalace_evolve.core.embeddings import get_cached_ef

        client = chromadb.PersistentClient(path=str(self._path / "palace"))
        archive_col = client.get_or_create_collection(
            name="mempalace_archive",
            metadata={"hnsw:space": "cosine"},
            embedding_function=get_cached_ef(),
        )
        result = compress_candidates(
            collection, candidates, archive_col, max_summary_chars=max_chars
        )
        if result.get("drawers_archived"):
            self.advanced_query.index.invalidate(
                item[0] for entries in candidates.values() if len(entries) >= 2 for item in entries
            )
        return result

    def consolidate(self, dry_run: bool = False) -> dict:
        """Run daily consolidation: deduplicate and merge similar memories."""
        from mempalace_evolve.core.consolidation import consolidate_daily

        return consolidate_daily(
            wing=self._wing,
            dry_run=dry_run,
            collection=self._get_collection(),
            kg=self._get_kg(),
            invalidate=self.advanced_query.index.invalidate,
        )

    # ——— stats / introspection ———————————————————————————————————————

    def count_memories(self) -> int:
        """Count total memories in this palace wing."""
        try:
            from mempalace_evolve.core.chroma_helper import get_all_metadata

            collection = self._get_collection()
            if not collection:
                return 0
            items = get_all_metadata(collection)
            return len([i for i in items if i.get("metadata", {}).get("wing") == self._wing])
        except Exception:
            return 0

    def list_rooms(self) -> list[str]:
        """List all distinct rooms used in this palace wing."""
        try:
            from mempalace_evolve.core.chroma_helper import get_all_metadata

            collection = self._get_collection()
            if not collection:
                return []
            items = get_all_metadata(collection)
            rooms = set()
            for i in items:
                meta = i.get("metadata", {})
                if meta.get("wing") == self._wing:
                    rooms.add(meta.get("room", "general"))
            return sorted(rooms)
        except Exception:
            return []

    def count_triples(self) -> int:
        """Count total knowledge graph triples."""
        try:
            conn = self._get_kg()._conn()
            row = conn.execute("SELECT COUNT(*) FROM triples").fetchone()
            return row[0] if row else 0
        except Exception:
            return 0

    def close(self) -> None:
        """Release resources held by this palace instance."""
        self.stop_auto_evolve()
        if self._kg is not None:
            self._kg.close()
        self._chroma = None
        self._kg = None
        self._advanced_query = None

    @property
    def _collection(self):
        """Lazily-loaded ChromaDB collection. Cached after first access."""
        if self._chroma is None:
            from mempalace_evolve.core.chroma_helper import get_collection

            self._chroma = get_collection(str(self._path / "palace"), create=True)
        return self._chroma

    @_collection.setter
    def _collection(self, value):
        """Allow resetting the collection cache."""
        self._chroma = value

    def _get_collection(self):
        """Backward-compatible alias for @property _collection."""
        return self._collection

    def _ensure_initialized(self) -> None:
        """Ensure all backend services (ChromaDB, KG) are initialized.

        This unified lifecycle hook replaces scattered ad-hoc initialization
        checks throughout the codebase. Call once at the start of any
        public-facing method to guarantee consistent state.
        """
        # Lazy-init core services
        _ = self._collection
        _ = self._kg_store

    def _extract_triples(self, candidates: list[dict]) -> list[tuple[str, str, str]]:
        """Extract subject-predicate-object triples from candidates using patterns."""
        import re

        triples = []
        patterns = [
            # "X uses Y", "X 使用 Y"
            (r"(?:use|uses|using|用|使用)\s+(\w[\w\s]*\w)", "uses"),
            # "X built with Y", "X 基于 Y"
            (r"(?:built.with|based.on|基于)\s+(\w[\w\s]*\w)", "built_with"),
            # "X stores in Y", "X 存储在 Y"
            (r"(?:stores?.in|saved?.in|存储在|保存在)\s+(\w[\w\s]*\w)", "stores_in"),
            # "decided to use X", "决定用 X"
            (r"(?:decided?.to.use|决定用|选择了)\s+(\w[\w\s]*\w)", "decided"),
            # "X depends on Y"
            (r"(?:depends?.on|依赖)\s+(\w[\w\s]*\w)", "depends_on"),
            # "X replaced Y", "X 替换 Y"
            (r"(?:replaced?|替换了?|换成)\s+(\w[\w\s]*\w)", "replaced"),
        ]
        for c in candidates:
            content = c.get("content", "")[:500]
            for pattern, predicate in patterns:
                matches = re.findall(pattern, content, re.IGNORECASE)
                for match in matches[:2]:
                    obj = match.strip()[:50]
                    if len(obj) > 2:
                        subj = self._wing or "project"
                        triples.append((subj, predicate, obj))
        return triples

    def _kg_expand(
        self, results: list[dict], seen_ids: set, limit: int, *, room: str | None = None
    ) -> list[dict]:
        """Expand recall results via knowledge graph relationships.

        Extracts entities from top results, queries KG for related entities,
        then fetches memories linked to those entities.
        """
        try:
            kg = self._get_kg()
            collection = self._get_collection()
            if not kg or not collection:
                return []
        except Exception as _e:
            logger.warning("Query failed: %s", _e)
            return []

        # Extract entity names from result content (simple: use words > 3 chars)
        import re

        entities = set()
        for r in results[:3]:  # Only expand from top 3
            content = r.get("content", "")
            # Extract capitalized words and Chinese terms
            words = re.findall(r"[A-Z][a-z]+(?:[A-Z][a-z]+)*|\b\w{4,}\b", content)
            entities.update(w for w in words[:5])

        if not entities:
            return []

        # Query KG for related entities
        related_ids = set()
        for entity in list(entities)[:5]:
            try:
                rels = kg.query_entity(entity, direction="both")
                if isinstance(rels, list):
                    for rel in rels:
                        src = rel.get("source_closet", "")
                        if src and src not in seen_ids:
                            related_ids.add(src)
            except Exception as _e:
                logger.debug("Item skipped", exc_info=_e)
                continue

        if not related_ids:
            return []

        # Fetch the related memories
        extra = []
        fetch_ids = list(related_ids)[:limit]
        try:
            fetched = collection.get(ids=fetch_ids, include=["documents", "metadatas"])
            if fetched and fetched.get("documents"):
                for did, doc, meta in zip(
                    fetched["ids"], fetched["documents"], fetched["metadatas"]
                ):
                    if (
                        meta.get("wing") == self._wing
                        and (room is None or meta.get("room") == room)
                        and not is_expired(meta)
                    ):
                        extra.append(
                            {
                                "drawer_id": did,
                                "room": meta.get("room", "general"),
                                "content": doc,
                                "metadata": meta,
                                "distance": -1,  # KG-expanded, no vector distance
                                "source": "kg_expansion",
                            }
                        )
        except Exception as _e:
            logger.debug("Silent exception", exc_info=_e)

        return extra

    @property
    def _kg_store(self):
        """Lazily-loaded knowledge graph. Cached after first access."""
        from mempalace_evolve.workspace import graph_path

        path = graph_path(self)
        if self._kg is None or getattr(self, "_graph_path", path) != path:
            from mempalace_evolve.core.knowledge_graph import KnowledgeGraph

            if self._kg is not None:
                self._kg.close()
            self._kg = KnowledgeGraph(str(path))
            self._graph_path = path
        return self._kg

    def _get_kg(self):
        """Backward-compatible alias for @property _kg_store."""
        return self._kg_store

    def _start_auto_evolve(self, interval: int):
        """Start background thread that runs evolve() periodically."""
        import threading

        self._evolve_stop = threading.Event()

        def _loop():
            while not self._evolve_stop.wait(interval):
                try:
                    self.evolve()
                    logger.debug("Auto-evolve completed")
                except Exception as e:
                    logger.debug("Auto-evolve failed: %s", e)

        self._evolve_thread = threading.Thread(
            target=_loop, daemon=True, name="mempalace-auto-evolve"
        )
        self._evolve_thread.start()
        logger.info("Auto-evolve started (interval=%ds)", interval)

    def store(
        self,
        content,
        room="general",
        source=None,
        memory_type=None,
        metadata=None,
        tags=None,
        ttl=None,
    ):
        """Alias for remember() ? store a single memory."""
        return self.remember(
            content,
            room=room,
            memory_type=memory_type,
            metadata=metadata,
            source=source or "",
            tags=tags,
            ttl=ttl,
        )

    def batch_remember(
        self,
        memories: list[dict[str, Any]],
    ) -> BatchRememberResult:
        """Store multiple memories in a single batch operation.

        Args:
            memories: List of memory dicts, each with:
                - content (str, required)
                - room (str, default "general")
                - metadata (dict, optional)
                - source (str, optional)
                - ttl (int, seconds until expiry, optional)
                - tags (list[str], optional)

        Returns:
            BatchRememberResult with total/stored/duplicates/ids.
        """
        from mempalace_evolve.core.chroma_helper import batch_add_drawers, _make_drawer_id
        from mempalace_evolve.exceptions import StorageError, ValidationError
        import hashlib

        if not isinstance(memories, list):
            raise ValidationError("Batch memories must be a list")
        if len(memories) > 500:
            raise ValidationError("Batch remember accepts at most 500 memories")

        collection = self._get_collection()
        if collection is None:
            raise StorageError("Failed to initialize ChromaDB collection")

        drawers = []
        hashes = set()
        for mem in memories:
            if not isinstance(mem, dict):
                raise ValidationError("Each batch memory must be a dictionary")
            content_text = str(mem.get("content", ""))
            if not content_text.strip():
                continue
            room = str(mem.get("room", "general"))
            meta = auth.provenance(mem.get("metadata"))
            source = str(mem.get("source", ""))

            mtype = meta.get("memory_type") or _ROOM_TYPE_MAP.get(room, EPISODIC)
            meta["memory_type"] = mtype
            meta["recall_count"] = meta.get("recall_count", 0)
            meta["cross_wing_hits"] = meta.get("cross_wing_hits", 0)

            ttl_val = mem.get("ttl")
            if ttl_val is not None:
                meta["expire_at"] = datetime.now(timezone.utc).timestamp() + int(ttl_val)

            tags_val = mem.get("tags")
            if tags_val:
                meta["tags"] = ",".join(tags_val)

            content_hash = hashlib.md5(content_text.encode()).hexdigest()[:12]
            hashes.add(content_hash)
            source_key = f"sdk_{content_hash}"
            if meta.get("fact_scope") or meta.get("fact_key"):
                source_key += "_" + auth.digest(auth.identity(room, content_text, meta))[:24]
            meta["source_file"] = source or source_key

            drawers.append(
                {
                    "wing": self._wing,
                    "room": room,
                    "content": content_text,
                    "source_file": source_key,
                    "chunk_index": 0,
                    "added_by": "sdk_batch",
                    "extra_meta": meta,
                }
            )
        if not drawers:
            return BatchRememberResult(total=len(memories))

        # Desktop updates keep stable IDs. Look up the current content, not the
        # ID derived from text that might since have been edited or moved.
        try:
            found = collection.get(
                where={"$and": [{"wing": self._wing}, {"content_hash": {"$in": list(hashes)}}]},
                include=["documents", "metadatas"],
            )
        except Exception as exc:
            raise StorageError("Could not check for existing memories") from exc
        existing = {
            auth.identity(meta.get("room", "general"), text, meta): doc_id
            for doc_id, meta, text in zip(found["ids"], found["metadatas"], found["documents"])
            if not is_expired(meta)
        }

        def identity(d):
            return auth.identity(d["room"], d["content"], d["extra_meta"])

        pending = [d for d in drawers if identity(d) not in existing]
        sources = _available_sources(
            collection, self._wing, {(d["room"], d["source_file"]): d["content"] for d in pending}
        )
        for d in pending:
            d["source_file"] = sources[d["room"], d["source_file"]]
            existing[identity(d)] = _make_drawer_id(self._wing, d["room"], d["source_file"], 0)
        added, _ = batch_add_drawers(collection, pending)
        return BatchRememberResult(
            total=len(memories),
            stored=added,
            duplicates=len(drawers) - added,
            ids=[existing[identity(d)] for d in drawers],
        )

    def batch_forget(self, drawer_ids) -> BatchForgetResult:
        """Delete only IDs owned by this wing. Count repeated IDs once."""
        if not drawer_ids:
            return BatchForgetResult()
        collection = self._get_collection()
        requested = list(dict.fromkeys(drawer_ids))
        if collection is None:
            return BatchForgetResult(requested=len(requested))
        try:
            selected = collection.get(
                ids=requested, where={"wing": self._wing}, include=["documents", "metadatas"]
            )
            found = selected["ids"]
            if found:
                from mempalace_evolve.core.revisions import clear_legacy_previews
                from mempalace_evolve.desktop import DesktopStore
                from mempalace_evolve.library import forgetting

                from .review import remove_derived

                with forgetting(DesktopStore(self), found):
                    remove_derived(self, found)
                    clear_legacy_previews(collection, self._wing, selected)
                    collection.delete(ids=found)
                self.advanced_query.index.invalidate(found)
            return BatchForgetResult(
                requested=len(requested), deleted=len(found), not_found=len(requested) - len(found)
            )
        except Exception as _e:
            logger.warning("Batch deletion failed: %s", _e)
            return BatchForgetResult(requested=len(requested))

    def batch_recall(
        self,
        queries: list[str],
        *,
        limit: int = 3,
        room: str | None = None,
        threshold: float = 0.8,
    ) -> BatchRecallResult:
        """Bulk semantic recall: run multiple queries in a single batch.

        Args:
            queries: List of query strings (max 100).
            limit: Max results per query.
            room: Optional room filter applied to every query.
            threshold: Max distance (lower = more similar).

        Returns:
            List of {query: str, memories: list[dict]}.
        """
        from mempalace_evolve.exceptions import ValidationError

        if not isinstance(queries, list):
            raise ValidationError("Batch queries must be a list")
        if len(queries) > 100:
            raise ValidationError("Batch recall accepts at most 100 queries")

        results: list[dict[str, Any]] = []
        for q in queries:
            memories = self.recall(q, limit=limit, room=room, threshold=threshold)
            results.append({"query": q, "memories": memories})
        return BatchRecallResult(results=results)

    def iter_all(
        self,
        batch_size: int = 252,
        *,
        room: str | None = None,
    ):
        """Lazy iterator over all memories (paginated ChromaDB cursor).

        Yields dicts {id, content, room, ...} in batches of `batch_size`.
        Raises RuntimeError if the backend is not available.

        Usage::

            for batch in palace.iter_all(batch_size=100, room="decisions"):
                for mem in batch:
                    print(mem["content"])
        """
        collection = self._get_collection()
        if collection is None:
            raise RuntimeError("ChromaDB collection not available")
        where = {"wing": self._wing}
        if room:
            where = {"$and": [where, {"room": room}]}
        total = collection.count()
        offset = 0
        while offset < total:
            try:
                batch = collection.get(
                    where=where,
                    limit=batch_size,
                    offset=offset,
                    include=["metadatas", "documents"],
                )
            except Exception as exc:
                logger.debug("iter_all batch failed at offset %s: %s", offset, exc)
                offset += batch_size
                continue

            ids = batch.get("ids", [])
            docs = batch.get("documents", [])
            metas = batch.get("metadatas", [])
            if not ids:
                break
            result_batch: list[dict[str, Any]] = []
            for i, _id in enumerate(ids):
                entry: dict[str, Any] = {"id": _id}
                if i < len(docs) and docs[i]:
                    entry["content"] = docs[i]
                meta = {}
                if i < len(metas) and metas[i]:
                    meta = dict(metas[i])
                entry["room"] = meta.get("room", "general")
                entry["metadata"] = meta
                if room and entry.get("room") != room:
                    continue
                result_batch.append(entry)
            if result_batch:
                yield result_batch
            offset += batch_size

    def iter_all_items(
        self,
        *,
        room: str | None = None,
    ):
        """Flat iterator — yields individual memory dicts (not batches).

        Convenience wrapper around iter_all for simple loops."""
        for batch in self.iter_all(room=room):
            yield from batch

    def bulk_remember_typed(
        self,
        memories: list[dict[str, Any]],
    ):
        """Typed alias for batch_remember with Pydantic validation.

        This is the v0.3.0 convention — prefer this for new code.
        """
        return self.batch_remember(memories)

    def fuzzy_search(
        self,
        query: str,
        *,
        limit: int = 10,
        room: str | None = None,
        threshold: float = 0.6,
        metadata_filter: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Hybrid search: semantic vector search + metadata filtering.

        Unlike recall(), this returns raw results without KG expansion,
        or cross-wing tracking. Useful for programmatic
        queries where you want precise control over filtering.

        Args:
            query: Search query text.
            limit: Max results.
            room: Optional room filter.
            threshold: Similarity threshold (0-1, lower = stricter).
            metadata_filter: Additional metadata filter dict.

        Returns:
            List of matching memories.
        """
        collection = self._get_collection()
        if collection is None:
            return []

        where_clause: dict = {"wing": self._wing}
        if room:
            where_clause = {"$and": [{"wing": self._wing}, {"room": room}]}
        if metadata_filter:
            if "$and" in where_clause:
                for k, v in metadata_filter.items():
                    where_clause["$and"].append({k: v})
            else:
                combined: dict = {"$and": [where_clause]}
                for k, v in metadata_filter.items():
                    combined["$and"].append({k: v})
                where_clause = combined

        try:
            results = collection.query(
                query_texts=[query],
                n_results=limit,
                where=where_clause,
            )
        except Exception as e:
            logger.warning("fuzzy_search failed: %s", e)
            return []

        output = []
        if results and results.get("documents"):
            docs = results["documents"][0] or []
            metas = results["metadatas"][0] or [{}] * len(docs)
            dists = results["distances"][0] or [0.0] * len(docs)
            for doc, meta, dist in zip(docs, metas, dists):
                if dist <= threshold and not is_expired(meta):
                    output.append(
                        {
                            "content": doc,
                            "metadata": meta,
                            "distance": dist,
                        }
                    )
        return output

    def recent(
        self,
        *,
        limit: int = 20,
        room: str | None = None,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Retrieve the most recently stored memories.

        Uses filed_at metadata for sorting (most recent first).

        Args:
            limit: Max results.
            room: Optional room filter.
            offset: Pagination offset.

        Returns:
            List of recent memories.
        """
        collection = self._get_collection()
        if collection is None:
            return []

        where_clause: dict = {"wing": self._wing}
        if room:
            where_clause = {"$and": [{"wing": self._wing}, {"room": room}]}

        try:
            results = collection.get(
                where=where_clause,
                limit=limit + offset,
                include=["metadatas", "documents"],
            )
        except Exception as e:
            logger.warning("recent failed: %s", e)
            return []

        output = []
        if results and results.get("ids"):
            for i, doc_id in enumerate(results["ids"]):
                meta = results["metadatas"][i] if results["metadatas"] else {}
                doc = results["documents"][i] if results["documents"] else ""
                output.append(
                    {
                        "id": doc_id,
                        "content": doc,
                        "metadata": meta,
                        "filed_at": meta.get("filed_at", ""),
                    }
                )
            output.sort(key=lambda x: x.get("filed_at", ""), reverse=True)
        return output[offset : offset + limit]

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
        """Unified search that automatically routes to the best query strategy.

        Args:
            query: Natural language query. If None, performs pure metadata filter.
            mode: hybrid (default), deep, semantic, bm25, fusion or metadata.
            limit: Max results.
            room: Filter by room.
            threshold: Max distance (0-1, lower = more similar).
            memory_types: Filter by memory type(s): "semantic", "episodic", "procedural".
            tags: Filter by tags.
            time_from: Minimum filed_at timestamp (epoch seconds).
            time_to: Maximum filed_at timestamp (epoch seconds).
            metadata_filter: Additional metadata key-value filters.
            expand_kg: If True, expand results via knowledge graph.

        Returns:
            List of matching memories.
        """
        return self.advanced_query.search(
            query,
            limit=limit,
            mode=mode,
            room=room,
            threshold=threshold,
            memory_types=memory_types,
            tags=tags,
            time_from=time_from,
            time_to=time_to,
            metadata_filter=metadata_filter,
            expand_kg=expand_kg,
        )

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
        """Multi-faceted search combining vector search, metadata filtering, and KG expansion.

        Convenience wrapper around AdvancedQuery.hybrid_search().

        Args:
            query: Natural language query.
            limit: Max results.
            room: Filter by room.
            threshold: Max distance (0-1, lower = more similar).
            memory_types: Filter by memory type(s): "semantic", "episodic", "procedural".
            tags: Filter by tags.
            time_from: Minimum filed_at timestamp (epoch seconds).
            time_to: Maximum filed_at timestamp (epoch seconds).
            metadata_filter: Additional metadata key-value filters.
            expand_kg: If True, expand results via knowledge graph.

        Returns:
            List of matching memories with scores.
        """
        return self.advanced_query.hybrid_search(
            query=query,
            limit=limit,
            room=room,
            threshold=threshold,
            memory_types=memory_types,
            tags=tags,
            time_from=time_from,
            time_to=time_to,
            metadata_filter=metadata_filter,
            expand_kg=expand_kg,
        )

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

        Convenience wrapper around AdvancedQuery.filter_by_metadata().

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
        return self.advanced_query.filter_by_metadata(
            limit=limit,
            room=room,
            memory_types=memory_types,
            tags=tags,
            time_from=time_from,
            time_to=time_to,
            metadata_filter=metadata_filter,
        )

    def search_by_metadata(
        self,
        filter: dict[str, Any],
        *,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Search memories by exact metadata field matching.

        Args:
            filter: Metadata filter dict.
            limit: Max results.

        Returns:
            List of matching memories.
        """
        collection = self._get_collection()
        if collection is None:
            return []

        try:
            results = collection.get(
                where={"$and": [{"wing": self._wing}, filter]} if filter else {"wing": self._wing},
                limit=limit,
                include=["metadatas", "documents"],
            )
        except Exception as e:
            logger.warning("search_by_metadata failed: %s", e)
            return []

        output = []
        if results and results.get("ids"):
            for i, doc_id in enumerate(results["ids"]):
                meta = results["metadatas"][i] if results["metadatas"] else {}
                doc = results["documents"][i] if results["documents"] else ""
                output.append(
                    {
                        "id": doc_id,
                        "content": doc,
                        "metadata": meta,
                    }
                )
        return output

    def stop_auto_evolve(self) -> None:
        """Stop the background auto-evolve thread."""
        if self._evolve_stop:
            self._evolve_stop.set()
            self._evolve_thread = None
            logger.info("Auto-evolve stopped")
