# Changelog

All notable changes to MemPalace Evolve will be documented in this file.

## [0.5.3] - 2026-12-30

- Restore earlier decisions as new revisions and track when each version applied.
- Compare scoped facts, settle disagreements using a revision token and keep guesses pending until confirmation.
- Separate explicit feedback from search exposure, label uncertain leads and keep withdrawn evidence out of automatic handoffs.
- Save and resume structured project state in the desktop, SDK, MCP and REST adapters.
- Create, switch and isolate projects. Move linked versions together and control per-note sharing.
- Preserve project graphs and revision metadata in full backups.
- Add offline evaluations spanning 100 restarts, 1,000 edits, 10,000 notes and paired context checks. No new model weights.

## [0.5.2] - 2026-12-29

- Keep near-duplicate writes with materially different wording, including changed permissions, dates and environments. Restrict automatic supersession to explicit changes and tightly matched settings.
- Add guarded corrections via SDK, MCP and REST. Preserve desktop version history and reject edits based on stale drafts.
- Keep automatic context in one project, mark uncertain leads and return matching passages from long notes. Require matching evidence to reuse another project's procedural memory in search.
- Clear active revisions on permanent deletion, isolate consolidation by room and normalize imported UTC timestamps on Python 3.10.
- Reuse the existing MiniLM, BGE and mMARCO weights. Include cross-session regression checks and five paired retrieval evaluations.

## [0.5.1] - 2026-12-28

- Add Chinese question and evidence matching for reasons, decisions, constraints and policy changes.
- Select up to 12 cross-encoder candidates by score gap and reuse identical batches in memory.
- Cache Chinese document vectors across restarts, re-encode changed chunks and offer cache clearing in the desktop settings.
- Scope cleanup, compression and graph updates to the intended library and wing. Keep previews read-only.
- Offer smaller Lite packages alongside Full, with separate shortcuts and the same local data directory.
- Include a reproducible comparison against 0.5.0, reporting both improvements and failures on an independent challenge set.

## [0.5.0] - 2026-12-28

- Use local Chinese BGE embeddings for Chinese queries, retaining the original Chroma collection for compatibility.
- Add Chinese and mixed-language BM25, reciprocal rank fusion, evidence-based reranking and optional cross-encoder scoring.
- Choose hybrid, deep, semantic, BM25 or literal search in the Windows library. Inspect score evidence on individual results.
- Prevent near-duplicate matching from merging different model numbers or numeric limits. Avoid re-embedding notes just to update access time.
- Publish a reproducible evaluation against 0.4.0 with separate labelled public and simulated memory tasks.

## [0.4.0] - 2026-12-28

- Open a redesigned Windows dashboard with local activity, seven-day trends and category distribution.
- Explore and edit graph relationships, drag nodes and jump to related notes.
- Preview evolution suggestions, adjust importance, archive duplicates and undo eligible runs.
- Import TXT, Markdown, PDF, DOCX and legacy DOC text with source metadata and deduplication.
- Recover desktop edits from version history and restore notes from the recycle bin.
- Create and verify full-library ZIP backups. Restore across all wings with a pre-restore safety copy.
- Preview, test and manage per-user MCP configuration for five client targets.
- Share one on-demand database owner between desktop, MCP and REST entry points.

## [0.3.0] - 2026-12-28

- Open the Windows desktop library directly from MemPalace.exe. MemPalace-CLI.exe retains the terminal interface.
- Add, edit, favorite, copy and delete notes. Filter by category and switch between keyword and local semantic search.
- Export or import JSON notes, copy MCP configuration and check the local runtime from the desktop.
- Reuse the 0.2.0 data directory. Prevent SDK writes from overwriting an existing ID after a desktop edit.

## [0.2.0] - 2026-12-26

- Download the Windows x64 installer or portable ZIP with Python and the MiniLM model included.
- Open MemPalace.exe for an interactive memory session. Blank lines and unknown commands no longer create notes.
- Use `mempalace mcp-config` to print the client configuration with the current executable path.
- Prevent stale recall results, preserve different entries from a single source, and handle duplicate batch items and expired records.
- Restore the room field in recall results, fix REST batch deletion, and correct graph counts and UTF-8 exports.
- REST now binds to `127.0.0.1` by default. Specify `--host` explicitly for another interface and configure an API key.
- Keep the tokenizer compatible with Chroma's MiniLM backend and isolate test data and database handles.

## [0.1.0] - 2025-07-02

### Added
- Core SDK (`MemPalace`) for remember/recall/forget operations
- ChromaDB vector storage backend
- SQLite metadata store with room-based organization
- Knowledge Graph for entity-relationship tracking
- Spaced Repetition scheduling with Leitner-like intervals
- Evolution Pipeline: auto-scoring, promotion/drop, dedup, consolidation
- Adaptive Scoring with recency decay and contradiction detection
- Working Memory Cache for fast repeated queries
- REST API (`mempalace serve`) with FastAPI
- MCP Server for Claude Desktop integration
- OpenAI-compatible adapter for custom AI agent integration
- LangChain adapter
- CLI: `remember`, `recall`, `forget`, `evolve`, `export`, `review`, `top`, `similar`, `serve`, `demo`, `playground`, `setup`
- Demo mode with self-contained showcase
- Interactive playground mode
- Setup wizard for MCP configuration
- Claude Code integration
- Import/export (JSON, Markdown)
- Digest and context generation
- Statistics and health check
- Test suite with 73 tests
- Documentation: API reference, architecture, roadmap, vision
- GitHub CI/CD pipeline (lint, test, build)
