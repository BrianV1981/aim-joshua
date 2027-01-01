# Hybrid Retrieval & Post-Retrieval Context Expansion

This document details the mechanics of the RAG 5.21 retrieval engine (`aim search`), outlining how A.I.M. processes natural language queries to retrieve highly accurate context from the LanceDB memory pool.

## 1. Query Engineering (Tantivy Engine)
Before a query ever hits the database, the `generate_tantivy_query()` function mathematically optimizes the natural language:
*   **Stopword Incineration:** Common English words are stripped to prevent FTS (Full-Text Search) pollution.
*   **Proper Noun & Identifier Boost:** Capitalized proper nouns and mixed-case/alphanumeric technical identifiers (e.g., `LanceDB`, `FTS5`) are extracted for a 1.5x `EntityIntersectionReranker` score boost without mandatory `+` exclusion tags (#138).
*   **Fuzzy Wildcard Stemming & Pure-Vector Fallback:** Alphanumeric words receive a trailing `*` wildcard, while stopword/symbol-only queries (e.g., `"what is this?"`, `"C#"`, `"#1"`) gracefully fall back to pure vector search when embeddings are active (#196).

## 2. Hybrid Search & Reciprocal Rank Fusion (RRF)
A.I.M. executes a true Hybrid Search via LanceDB, firing both a semantic vector query (using embedded tensors) and a lexical FTS query (Tantivy) simultaneously.
*   **The Reranker:** To merge these disparate scoring scales, the `EntityIntersectionReranker` calculates a unified score using the Reciprocal Rank Fusion formula (`1.0 / (k + rank)`).
*   **The Multiplier:** Fragments that appear high on *both* lists, and specifically contain the exact Proper Nouns requested, receive a massive 1.5x score multiplier. This cures vector "Entity Blindness."

## 3. "Sandwich" Context Expansion (N-1 / N+1)
A.I.M. chunks data precisely by block boundaries (500-1500 chars). When LanceDB returns ranked top candidates, `retriever.py` batches neighbor expansion into a single projected PyArrow lookup per source (`memory_lance` and cached in-memory `.parquet` cartridges, #155/#196) ordered by contiguous `metadata.chunk` indices (falling back to `fragment_id` for session turns) so incremental `#154` upserts never stitch out-of-order neighbors.

## 4. Graceful Lexical Degradation
If the local embedding server (e.g., Ollama) fails, rate-limits, or crashes with an OOM error during retrieval, the system does not crash.
*   The `get_embedding()` function catches the exception and passes `query_vec = None` to the backend.
*   LanceDB dynamically detects the missing vector, aborts the cosine-similarity calculations, and completely falls back to a pure Tantivy FTS keyword search, ensuring the system remains indestructible under heavy load.
## 5. Model Context Protocol (MCP) Integration
LanceDB search is integrated natively into the agent's toolset via the `mcp_lancedb.py` MCP server.
*   **One Shared Engine (Issue #141):** The server code lives in one versioned engine at `~/.aim/engine` (override `AIM_ENGINE_ROOT`), registered across harnesses once. `./aim engine status` reports the path/version/venv health, `./aim engine sync` installs or refreshes it, and `./aim update` keeps it in step with the project engine. There is no per-project copy of the server to drift.
*   **Strict Per-Project Memory & Dynamic `CONFIG.json` Embeddings (#141, #195):** The database is never shared. Each call resolves `<workspace>/joshua_os/memory_lance` from the client's `workspaceFolders[0].uri`, `AIM_WORKSPACE_ROOT`, or cwd, and `config_utils.load_models_config_for_db(db_path)` loads `<workspace>/joshua_os/.aim_core/CONFIG.json` read-only (mtime-cached, supporting `AIM_MEMORY_DB` parent walks) so custom Google Gemini, OpenAI-compat, and Ollama embedding configs never suffer vector-space split-brain. If the project has no index, the server **fails closed** with a `[NO PROJECT MEMORY DB]` message and remediation steps — it never falls back to the engine's own database or another project's memory.
*   **Explicit Escape Hatches:** `AIM_MEMORY_DB=/abs/path` targets one explicit database; `AIM_UMBRELLA_SCAN=1` opts into read-only umbrella discovery of immediate `*/joshua_os/memory_lance` subfolders (ranked and tagged `[folder]`).
*   **Observable Provenance, Unified Session Recall & Freshness (#186, #187, #196):** `mcp_lancedb.py` exposes both `search_lancedb` and the intuitive `recall_memory` alias, federating ranked hits across both `joshua_os/memory_lance` (`source_type="wiki_docs"` / `"cartridge"`) and sealed session Flight Records in `joshua_os/archive/history.db` (`source_type="session_history"`, tagged `[Session: YYYY-MM-DD <short_id> — <title>]` with secret redaction; opt out via `include_sessions=False` or `--no-sessions`). Every result block prints `DB: <absolute path>` alongside indexed chunk count (`Chunks: N`), archived session count (`Sessions: M` when present), and relative index age (`Indexed: <age>`, ignoring `.lance.lock`), and adds a non-blocking `[NOTE]` when indexed project docs (`AGENTS.md`, `memory-wiki/`, `artifacts/AUDIT_*.md`, `joshua_os/joshua_os_docs/`, or `joshua_os/foundry/`) were modified more than 5 minutes after the last index. `register_mcp.py` writes `~/.aim/engine/registration.json` with the engine version and registered harnesses.
*   **Privacy-Safe Query Telemetry (#177, #200):** Both MCP (`via=mcp`) and CLI (`via=cli`) queries append one fail-silent JSONL line to `~/.aim/mcp_calls.jsonl` (override `AIM_TELEMETRY_PATH`, 5 MB `.prev` rotation) with SHA-256 hashed queries (never raw query text unless `AIM_TELEMETRY_LOG_QUERY=1`). Disable with `AIM_NO_TELEMETRY=1` and inspect usage across both active and `.prev` rotated logs via `./aim stats [--days N] [--project <name>] [--json]`.
*   **Workspace Handshake:** The server dynamically intercepts the initialization payload (`params.workspaceFolders[0].uri`) sent by the client to properly resolve the path to `memory_lance/` based on the active workspace, avoiding hardcoded root paths.
