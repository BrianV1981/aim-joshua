# J.O.S.H.U.A. Cognitive Architecture (The Brain Map — `v1.11.1`)

This document defines the anatomical structure of the J.O.S.H.U.A. memory and continuity layers across both **Developer Mode** (software engineering repositories and Co-Agent nodes) and **Autopilot Vessel Mode (`--mode vessel`)** (personal assistants, business concierges, and multi-tenant analyst seats).

---

## Mode A: Developer & Co-Agent Workspaces

### 1. The Engineering Handoff (`/aim-handoff` & `HANDOFF.md`)
* **Trigger:** Invoked by the active agent at session closeout via the `aim-handoff` skill.
* **Storage:** `HANDOFF.md` at the project root (`0–9` numbered gold-standard template).
* **Mechanism:** Performs an **Idempotent Auto-Wiki Delta Check** first (inspecting `memory-wiki/log.md` and updating `memory-wiki/` if unlogged session work occurred), surgically updates `HANDOFF.md`, seals the session into the Blackbox Vault (`./aim <vessel>-blackbox --session-id <id>`), and atomically pushes both `memory-wiki/` and `HANDOFF.md` directly to `origin/main` (`git add memory-wiki/ HANDOFF.md` + `git pull --rebase --autostash origin main` + `git push origin main`) with zero prompts.

### 2. The Persistent LLM Wiki (`/aim-memory-wiki` & `memory-wiki/`)
* **Trigger:** Invoked mid-session via the `aim-memory-wiki` skill as a fast (~15s) "Save Game" checkpoint, or automatically during Step 1 of `aim-handoff`.
* **Storage:** `memory-wiki/` at the project root (`index.md`, `log.md`, and `pages/*.md` in plain Markdown).
* **Mechanism:** The active agent synthesizes architectural decisions and milestones directly into `memory-wiki/`, runs `./aim index` (or `.\aim.ps1 index` on Windows) so `joshua_os/memory_lance` stays synchronized, and pushes directly to `origin/main` with zero GitHub Issues and zero worktrees.

### 3. Two-Tier Hybrid RAG Engine (LanceDB RAM + Parquet ROM)
* **Trigger:** Native ingestion via `./aim index` (`joshua_os/.aim_core/bootstrap_brain.py`) and local cartridge mounting via `./aim jack-in` (`plugins/datajack/aim_exchange.py`).
* **Storage:**
  * **RAM (`joshua_os/memory_lance`):** Live, mutable LanceDB table indexing `AGENTS.md`, `joshua_os_docs/`, and `memory-wiki/` with SHA-256 cached 768-dim vectors and Tantivy BM25 FTS.
  * **ROM (`joshua_os/archive/cartridges/*.parquet`):** Portable Apache Arrow Parquet cartridges queried via zero-copy reads alongside `memory_lance`.
* **Function:** Hybrid RAG (Vectors + Tantivy FTS + `EntityIntersectionReranker` Reciprocal Rank Fusion), exposed via the `search_lancedb` / `recall_memory` MCP server (`mcp_lancedb.py`) and `./aim search` CLI fallback.

### 4. Encrypted Blackbox Vault & FTS5 Session Notebook
* **Trigger:** `./aim <vessel>-blackbox --session-id <id>` (or `./aim handoff` / `handoff_pulse_generator.py`).
* **Storage:**
  * **At-Rest Encrypted Archive:** `<project_root>/archive/.raw_jsonl_blackbox/<session_id>.enc` + `manifest.jsonl` (Fernet `AES-128-CBC + HMAC-SHA256`).
  * **Searchable Local Notebook:** `joshua_os/archive/history/<date>_<session_id>.md` and SQLite WAL/FTS5 `joshua_os/archive/history.db`, federated directly into `search_lancedb` / `./aim search` and queried via `./aim sessions`, `./aim search-sessions`, and `./aim recall`.

---

## Mode B: Autopilot Vessel Seats (`--mode vessel` / `VESSEL_OS.md`)

Non-developer and multi-tenant assistant seats (`install-vessel.sh`, `install-vessel.ps1`, `aim-vessel init`, `./aim init --mode vessel`) replace manual GitOps slash workflows with a **Dual-Engine SQLite WAL + Lazy LanceDB Architecture** governed by the seat's dedicated handbook (`docs/VESSEL_OS.md` / `joshua_os/joshua_os_docs/VESSEL_OS.md`):

1. **SQLite WAL Live Stream & `300k / 500k` Baton-Relay (`conversations.db`):**
   * `BatonRelayStore` (`aim_vessel.py`) stores every turn in the Option-1A 5-table SQLite WAL + FTS5 database (`threads`, UUID `messages`, standalone `messages_fts`, coexisting with `turns`, `seat_monthly_usage`, and `approvals`) with automatic `redact_secrets()`.
   * Using SQLite WAL for raw turn-by-turn messages provides `<1ms` ACID writes, avoids creating hundreds of tiny LanceDB fragments on rapid chat back-and-forth, and avoids burning embedding calls on short conversational replies.
   * Token counters track each generation (`GEN #1 -> GEN #2 -> ...`), arming `WARN` (`handoff_armed=1`) at **`300,000` tokens** and `CLIFF` at **`500,000` tokens**. Calling `prepare_baton_handoff` seals `GEN #N`, atomically writes redacted `HANDOFF.md` + `.pending_baton_handoff.json` (with verbatim last-reply carryover), and opens `GEN #(N+1)` while keeping all generations searchable via `search_conversation_history`.
2. **Compounding Markdown + Lazy-Loaded LanceDB Semantic Brain (`profile.md` + `memory-wiki/` + `joshua_os/memory_lance/`):**
   * `CoreMemoryToolpack` gives every Vessel agent 6 built-in Tier-1 autonomous tools (`read_profile`, `save_profile`, `search_memory_wiki`, `update_memory_wiki`, `search_conversation_history`, `prepare_baton_handoff`) that atomically update `profile.md` and `memory-wiki/` (`pages/*.md`, `index.md`, `log.md`) with `0600` / service-group-safe `0660` ACLs and zero Git commands.
   * `joshua_os/memory_lance/` layers 768-dim hybrid vector + Tantivy BM25 search (plus `.parquet` DataJack cartridges) over those distilled `memory-wiki/` pages and `VESSEL_OS.md`. `aim_vessel` lazy-loads `lancedb` and `pyarrow` strictly on demand (zero heavy imports at startup, saving ~200–300 MB RAM per web/OCI worker and operating safely inside read-only `--ro-bind` `bwrap` mounts).
3. **Zero-GitOps Handbook Isolation & Encrypted Seat Snapshots (`#210`, `#212`, `#213`):**
   * Provisioning or updating a `--mode vessel` seat automatically prunes all 11 developer-only GitOps manuals from both `joshua_os/joshua_os_docs/` and `joshua_os/memory_lance/`, installs `VESSEL_OS.md` and a Vessel-only `BOOTSTRAP.md` / `joshua_os_docs/README.md`, blocks developer GitOps CLI subcommands (`rc=2`), and snapshots live WAL databases into `~/.aim/vessel-backups/<seat>` (with fail-closed `rclone crypt` remote uploads) via `./aim seat-backup`.
