# The Codebase Map (`joshua_os/` — v1.11.1)

This document maps every active Python module and hook in `joshua_os/`. Use it to locate exact implementation boundaries before modifying engine behavior.

---

## 1. Core Storage, Retrieval & Configuration (`joshua_os/.aim_core/`)
* **`config_utils.py`**: Portable `CONFIG.json` loader (`joshua_os/.aim_core/CONFIG.json`), atomic relocation-only config persistence, Antigravity 2.0 + legacy path resolution, and cross-platform venv Python discovery.
* **`lance_backend.py`**: PyArrow/LanceDB table wrapper (`memory_lance`), cross-platform `.lance.lock` write lock (`fcntl`/`msvcrt`), SQL literal quoting, `EntityIntersectionReranker` (Reciprocal Rank Fusion), incremental delete+add `upsert_fragments()` with stable `fragment_id` reuse (projected-column reads; no hot-path `optimize()`), and reader-safe version compaction in `compact()` (#154).
* **`retriever.py`**: Two-Tier Hybrid RAG search engine combining LanceDB (`memory_lance` + optional umbrella fallback) with zero-copy mounted `.parquet` cartridges and N-1/N+1 sandwich context expansion.
* **`mcp_lancedb.py`**: FastMCP server exposing `search_lancedb` and `recall_memory` over stdio with dynamic workspace root resolution, freshness/staleness provenance (`DB:` + `Chunks:` + `Indexed:`), and zero global path mutation (`AIM_MEMORY_DB` / `AIM_UMBRELLA_SCAN` escape hatches) (#141, #187).
* **`mcp_telemetry.py`**: Privacy-safe, fail-silent retrieval telemetry logger (`~/.aim/mcp_calls.jsonl`, SHA-256 query hashing, 5 MB `.prev` rotation, `AIM_NO_TELEMETRY=1`) and `aim stats` aggregation helpers (#177).
* **`recall_hook.py`**: Fast lexical-first prompt-submit auto-recall hook (`aim recall-hook`, `AIM_NO_AUTO_RECALL=1`) and non-destructive multi-harness hook installer (`aim hooks install-recall|status` across `agy`, `claude`, `codex`, `opencode`) (#185).
* **`aim_logging.py`**: Best-effort rotating structured logger (`~/.aim/logs/aim.log`, override `AIM_LOG_PATH`, `AIM_DEBUG=1` tracebacks) replacing silent `except: pass` sites (#148).
* **`process_utils.py`**: Shared `run_cmd()` subprocess timeout wrapper (`git` 120s, `gh` 60s, `pip` 900s) that kills and reports hung child processes (#149).
* **`aim_engine.py`**: Shared MCP engine manager (`~/.aim/engine`, override `AIM_ENGINE_ROOT`) — staged temp-dir → `os.replace` sync, `engine.prev` snapshots, `aim engine status|sync|rollback`, downgrade guard, and post-sync `lancedb`/`tantivy`/`fastmcp` import verification (#141, #150).
* **`bootstrap_brain.py`**: Incremental foundation/wiki indexer (`AGENTS.md`, `joshua_os_docs/`, `memory-wiki/`) with SHA-256 chunk vector caching; offline runs preserve existing 768-dim vectors and refuse to write zero-vector fragments (`--allow-lexical-only` opt-in, #156).
* **`reasoning_utils.py`**: Multi-provider LLM client (Antigravity headless, Anthropic, OpenAI/OpenRouter, Ollama, Codex) configured via `CONFIG.json` and OS keyring.

---

## 2. CLI Routers, Installers & Onboarding (`joshua_os/.aim_core/`)
* **`aim_cli.py`**: Primary CLI entry point (`COMMAND_HANDLERS`), GitOps worktree commands (`bug`, `bug-operator`, `fix`, `promote`, `push`, `prune-remote`, `merge-batch`), and release-pinned Zip-Slip-guarded `cmd_update`.
* **`cli_memory.py`**: Memory, cartridge, and lifecycle handlers (`sessions`, `search-sessions`, `stats`, `bake`, `exchange`, `jack-in`, `unplug`, `clean`, `audit`, `recall`, `OS_DIR`-scoped `purge`, and host-safe `uninstall`).
* **`cli_vault.py`**: CLI handlers for `vault`, `handoff-vnext`, `agy-blackbox`, `grok-blackbox`, `codex-blackbox`, and `WHERE session_id = ?`-scoped `opencode-blackbox`.
* **`bootstrap_install.py`**: Pure-Python cross-platform installer (`--mode clean|agent|core|vessel`) invoked by `install*.sh` and `install*.ps1`.
* **`aim_init.py`**: Workspace initializer (`--mode developer|vessel`), `AGENTS.md` template/persona/Vessel provisioner, non-destructive Antigravity hook registrar, and POSIX `tmux` onboarding launcher.
* **`register_mcp.py` & `agy_workspace_trust.py`**: Non-destructive `search_lancedb` MCP auto-registration (preserving JSONC/malformed user files) and Antigravity trusted-workspace registration.
* **`aim_projects.py`**: GitHub Projects v2 GraphQL/`gh project` Kanban integration (`board`, `in-progress`, `done`, `blocked`, `doctor`).
* **`aim_vessel.py` & `vessel/`**: Autopilot ("Easy Mode") Vessel seat runtime (`VesselConfig`, Option-1A 5-table `conversations.db` SQLite WAL `BatonRelayStore` with `300k/500k` rollover & FTS5 search, `VesselMemory` with `redact_secrets()` & service-group-safe `o-rwx` ACLs, `ToolRegistry` Two-Tier Autonomy & `inbound_email` firewall, `scaffold_seat()`, `prune_developer_docs_for_vessel_seat()`, and `aim-vessel` CLI compatibility shim) (#208, #209, #210).
* **`vessel_backup.py`**: SQLite online-backup (`sqlite3.Connection.backup()`) seat snapshotter, tar-slip/link-guarded restore verifier, and fail-closed client-side encrypted `rclone crypt` cloud uploader (`aim seat-backup` / `aim vessel backup`) (#210).
* **`aim_relay.py`**: Verified 5-stage in-place OAuth-TUI session relay, Turn-1 `HANDOFF.md` context pinner, and loopback-guarded `ConversationService` / SQLite ticket-tagged session renamer strictly scoped to locked OAuth terminal harnesses (`agy`, `claude`, `codex`, `grok`; fails closed `rc=2` `API_PIPELINE_PROTECTED` on API-native `opencode` and `--mode vessel` API seats so pure API / `BatonRelayStore` pipelines remain untouched) (`aim relay {run|status|rename}`, raw-shell foreground abort guard, dual API+TUI idle proof, bounded reset/submit retry loops, and `joshua_os/archive/relay/last_relay.json` audit receipts) (#216, #217).
* **`mode_switcher.py`**: Lossless on-the-fly workspace mode switcher (`aim mode [status|toggle|auto|developer] [--json]`, `switch_workspace_mode()`, `stash_developer_docs_vault()`) archiving Developer and Auto Memory (`--mode vessel`) blueprints, pre-push hooks, and OS manuals across round-trips while preserving `memory-wiki/`, `conversations.db`, and `profile.md` (#215).
* **`context_budget.py`**: Deterministic zero-LLM prompt and handoff context-budget governor (`inspect_context_budgets()`, verbatim SHA-256 snapshot archiver `vault_verbatim_snapshot()`, automatic Vessel `HANDOFF.md` `12 KB` / `profile.md` `4 KB` / `memory-wiki/log.md` `50`-entry rotation into `log_archive.md`, and Developer `0-9` `§0` rolling-window compactor `aim compact-handoff` / `aim vessel compact`) (#214).
* **`aim_config.py`, `aim_demo.py`, `aim_doctor.py`, `aim_batch_merge.py`, `aim_delegate.py`, `aim_router.py`**: Interactive configuration menu, self-contained 60-second worktree/vault/memory showcase (`aim demo`, #170), dependency validator, batch branch merger, parallel file analyzer, and hook path router.

---

## 3. Session Continuity, Vault & Maintenance (`joshua_os/.aim_core/` & `joshua_os/handoff/`)
* **`blackbox_vault.py`**: Fernet (`AES-128-CBC + HMAC-SHA256`) at-rest session sealer (`archive/.raw_jsonl_blackbox/`), shrink-overwrite guard (`--force`), SHA-256 manifest verifier, and SQLite WAL `history.db` indexer.
* **`aim_vault.py`**: OS keyring secret helper and `aim vault doctor` diagnostics.
* **`extract_signal.py` & `session_naming.py`**: Pure-Python transcript noise stripper and human-readable Flight Record renderer.
* **`handoff_pulse_generator.py`, `heartbeat.py`, `maintenance.py`, `audit_tools.py`, `recall_tools.py`**: Continuity pulse generator, `aim health` check, rolling archive janitor + locked LanceDB compaction, and session synthesis helpers.
* **`joshua_os/handoff/` (`cli.py`, `handoff_core.py`, `blackbox_cron.py`, `flight_record.py`, `packet.py`, `paths.py`, `adapters/`)**: Structured workspace-scoped Handoff vNext pipeline (`handoff`, `blackbox-cron`, `e2e-staged`).

---

## 4. DataJack Plugins & Hooks
* **`joshua_os/.aim_core/plugins/datajack/` (`aim_bake.py`, `aim_exchange.py`, `forensic_utils.py`)**: Length-Constrained Accumulator text chunker, `.parquet` ROM compiler, and local cartridge mount/unplug manager.
* **`joshua_os/hooks/cognitive_mantra.py`**: Active `AfterTool` anti-drift reminder hook invoked through `aim_router.py`.
