# J.O.S.H.U.A. Protocol: LanceDB Ingestion, Locking & Compaction

## Overview
This protocol defines how `joshua_os/.aim_core/bootstrap_brain.py` and `joshua_os/.aim_core/lance_backend.py` chunk, embed, update, lock, and compact project documentation inside `joshua_os/memory_lance`.

## 1. Length-Constrained Accumulator Chunking
`joshua_os/.aim_core/plugins/datajack/forensic_utils.py` (`chunk_text`) splits Markdown and source documents along paragraph boundaries (`\n\n`) rather than arbitrary fixed-token windows:
- Paragraph blocks are accumulated until reaching **500–1,500 characters** before flushing a chunk.
- Oversized single blocks (>1,500 characters) are split cleanly so every chunk stays focused for both semantic embedding and Tantivy BM25 ranking.

## 2. Incremental SHA-256 Vector Caching & Offline Resilience
When `./aim index` (`bootstrap_brain.py`) runs:
1. Each discovered file (`AGENTS.md`, `joshua_os/joshua_os_docs/**/*.md`, `memory-wiki/**/*.md`) is keyed by its deterministic repo-relative `session_id` (`foundation-<relpath>` for `foundation_knowledge`, `expert-<relpath>` for `expert_knowledge`).
2. Before recomputing embeddings, `bootstrap_brain.py` loads existing `(session_id, content_sha256) -> vector` mappings from `memory_lance`.
3. **Online Ollama (`http://127.0.0.1:11434`):** Unchanged chunks reuse their cached 768-dim float32 vectors immediately; only new or edited chunks call Ollama (`nomic-embed-text`).
4. **Offline / CI Fail-Closed (`#156`):** When Ollama is unreachable, previously embedded non-zero 768-dim vectors are **preserved** for unchanged chunks, but `./aim index` **refuses to write new zero-vector fragments** and exits `1`. Pass `--allow-lexical-only` (or use `--seed-default-lance`) to intentionally index FTS-only `[0.0] * 768` chunks.

## 3. Concurrency Safety, Incremental Upsert & Version Compaction
Because the `search_lancedb` MCP server (`mcp_lancedb.py`) may read `memory_lance` concurrently while `./aim index` or `./aim clean` writes to it:
- **Incremental Delete+Add Upsert (`#154`):** `upsert_fragments()` reads only projected columns (never the 768-dim vectors), deletes the incoming `session_id`s with chunked SQL plus predicate-matched extra `fragment_id`s, reuses stable `fragment_id`s for unchanged chunks, appends only new fragments, and rebuilds FTS once. It does **not** call `optimize()`.
- **Cross-Platform Write Lock:** All `VectorBackend` mutating operations (`upsert_fragments`, `add_fragments`, `rebuild_fts_index`, `compact`) acquire an exclusive file lock at `memory_lance/.lance.lock` via `fcntl.flock` on POSIX or `msvcrt.locking` on Windows.
- **SQL Literal Escaping:** All LanceDB DataFusion `.where(...)` and `.delete(...)` predicates escape string literals via `sql_quote()` (doubling `'`) and cast integer IDs explicitly.
- **Reader-Safe Compaction & Bloat Threshold Guardrails (`#188`):** Compaction (`table.optimize(cleanup_older_than=timedelta(minutes=5))`) runs from `./aim clean` (`maintenance.py` / `VectorBackend.compact()`), not on normal sub-threshold indexes, so concurrent readers never hit `FileNotFoundError` on recently superseded `.lance` files. `./aim health`, `./aim doctor`, and `mcp_lancedb.py` warn when `memory_lance` exceeds `150` files or `50 MB` (recommending reader-safe `./aim clean`), and `bootstrap_foundation()` automatically runs non-blocking reader-safe compaction (`immediate=False`, 5-minute retention) when fragment file count crosses `settings.lance_auto_compact_threshold` (default `200`, `0` to disable). Zero-retention (`timedelta(seconds=0)`) is reserved strictly for offline seed baking (`bootstrap_brain.py --seed-default-lance`) and explicit `maintenance.py --immediate`.
