# J.O.S.H.U.A. Native CLI Tools & Commands

This document maps the core CLI commands available via `./aim` (Linux/macOS/WSL) and `.\aim.ps1` / `aim.cmd` (Windows 10/11).

## 1. GitOps & Worktree Lifecycle
* **`aim bug "<Title>" --context "..." --failure "..." --intent "..."`**
  * *Usage:* Creates a structured GitHub issue via `gh issue create` (use `aim bug-operator "<Title>"` for interactive prompts).
* **`aim fix <Issue_ID>`**
  * *Usage:* Spawns an isolated Git worktree at `workspace/issue-<Issue_ID>` on branch `fix/issue-<Issue_ID>` and copies local `CONFIG.json` into the worktree.
* **`aim push "<Message>" [--include-untracked]`**
  * *Usage:* Applies optional semantic version bumps (`Fix:`, `Feature:`, `BREAKING CHANGE:`), commits tracked changes, and pushes the current branch to `origin`.
* **`aim promote [--yes]`**
  * *Usage:* Run from inside `workspace/issue-<Issue_ID>` (`../../aim promote` on POSIX; `..\..\aim.ps1 promote` on Windows). Verifies `git status --porcelain` is clean, backs up `main`, merges the worktree branch (pushing to `origin` if configured, or merging locally in local-only repos), and removes the worktree.
* **`aim projects <subcommand>`**
  * *Usage:* GitHub Projects Kanban workflow (`board`, `in-progress <id>`, `done <id>`, `blocked <id>`, `doctor`).

## 2. Hybrid RAG Memory & Knowledge Retrieval
* **`aim search "<Query>" [--top-k N] [--full] [--session ID] [--json]`**
  * *Usage:* Executes Two-Tier Hybrid Search (LanceDB vectors + Tantivy BM25 FTS + RRF reranking) across `joshua_os/memory_lance` and mounted `.parquet` cartridges.
* **`aim map`**
  * *Usage:* Prints the Knowledge Map of indexed sources and mounted cartridges.
* **`aim index [--dir <path>] [--allow-lexical-only] [--reembed]`**
  * *Usage:* Incrementally indexes `AGENTS.md`, `joshua_os/joshua_os_docs/`, and `memory-wiki/` (or `--dir <path>`) into `joshua_os/memory_lance`, preserving cached 768-dim vectors keyed by `(session_id, sha256, provider:model)` for unchanged chunks. Offline or partial-failure runs **abort before mutating LanceDB and exit `1`**; pass `--allow-lexical-only` for intentional FTS-only indexing (#156, #195) or `--reembed` (`--rebuild`) to regenerate all vectors when switching embedding models (#157, #195).
* **`aim stats [--days N] [--project <name>] [--json]`**
  * *Usage:* Aggregates privacy-safe MCP and CLI retrieval telemetry from `~/.aim/mcp_calls.jsonl` (override `AIM_TELEMETRY_PATH`; disable with `AIM_NO_TELEMETRY=1`): total calls by channel, hit rate, latency median/p95, and per-project usage (#177).

## 3. Checkpoints, Handoffs & Session Notebook
* **`aim-memory-wiki` (Skill — Mid-Session "Save Game")**
  * *Usage:* Synthesizes architectural takeaways into `memory-wiki/` (`index.md`, `log.md`, `pages/*.md`), runs `./aim index`, and pushes `memory-wiki/` directly to `origin/main` (`git add memory-wiki/` + `git pull --rebase --autostash origin main` + `git push origin main`).
* **`aim <vessel>-blackbox --session-id <id>`** (`agy-blackbox`, `grok-blackbox`, `opencode-blackbox`, `codex-blackbox`)
  * *Usage:* Seals the raw session transcript into `archive/.raw_jsonl_blackbox/` (Fernet `AES-128-CBC + HMAC-SHA256`) and indexes a noise-reduced Flight Record into `joshua_os/archive/history.db`.
* **`aim-handoff` (Skill — End-of-Session Closeout)**
  * *Usage:* Runs an **Idempotent Auto-Wiki Delta Check** on `memory-wiki/log.md`, surgically updates `HANDOFF.md` (`0–9` template), pushes `memory-wiki/` and `HANDOFF.md` directly to `origin/main`, and optionally passes the baton via `tmux` on POSIX hosts.
* **`aim sessions` / `aim search-sessions "<query>"`**
  * *Usage:* Lists and FTS5-searches all vaulted project sessions in `joshua_os/archive/history.db`.

## 4. DataJack Parquet Cartridges & Maintenance
* **`aim bake <directory_path> <output.parquet>`**: Compiles supported docs/code files into a `.parquet` ROM cartridge (requires local Ollama).
* **`aim jack-in <file.parquet>` / `aim unplug <keyword>` / `aim exchange list`**: Mounts, unmounts, or lists zero-copy `.parquet` cartridges in `joshua_os/archive/cartridges/`.
* **`aim update [--ref <tag|branch>] [--source <dir>] [--skip-deps]`**: Updates `joshua_os/` from the latest pinned GitHub release (with Zip-Slip path validation) while preserving `AGENTS.md`, `TOOLS.md`, `memory-wiki/`, and `CONFIG.json`.
* **`aim doctor [--fix] [--strict] [--timeout SEC]`**: Environment diagnostics (including an embedding-provider connectivity probe); `--fix` repairs venv shebangs/mailbox, and `--strict` uses CI-grade exit codes (#173).
* **`aim health` / `aim clean [--immediate]` / `aim purge [--yes]` / `aim uninstall [--yes] [--purge-memory]`**: Rolling archive + LanceDB compaction (`optimize()` lives here, not in the index hot path), `joshua_os/` memory reset, and host-safe uninstallation.

## 5. Shared Engine, Workspace & Automation
* **`aim engine status | sync | install | update | rollback [--engine-root <dir>] [--force] [--skip-deps]`**
  * *Usage:* Manages the single shared MCP engine at `~/.aim/engine` (override `AIM_ENGINE_ROOT`). `sync` stages code into a temp dir and swaps it with `os.replace`, archives the prior engine at `~/.aim/engine.prev`, and verifies `lancedb`/`tantivy`/`fastmcp` imports; `rollback` restores the `engine.prev` snapshot (#141, #150). Register the engine path, never a project-local `mcp_lancedb.py`.
* **`aim init`**
  * *Usage:* Initializes/configures a workspace (AGENTS.md template, Antigravity hooks, multi-harness MCP registration).
* **`aim status` / `aim core-memory` / `aim config` (`tui`)**
  * *Usage:* Print the current operational pulse (`CURRENT_PULSE.md`), open `joshua_os/continuity/CORE_MEMORY.md` in `$EDITOR`, or launch the interactive TUI cockpit.
* **`aim audit [--n N]` / `aim recall "<query>"`**
  * *Usage:* LLM synthesis of recent sessions (`audit` morning report) or historical recall (`recall`); both exit `1` when the reasoning provider is unconfigured (#137).
* **`aim delegate "<instruction>" --files <f1> <f2> ...`**
  * *Usage:* Spawns parallel sub-agent file analysis via `aim_delegate.py`.
* **`aim handoff` / `aim pulse` / `aim handoff-vnext [handoff|blackbox-cron|e2e-staged]`**
  * *Usage:* Generates the continuity pulse, or runs the structured Handoff vNext pipelines.
* **`aim merge-batch` / `aim prune-remote --confirm [--include-local]`**
  * *Usage:* Batch-merge fix branches, or garbage-collect stale `fix/*` / `archive-*` branches (add `--include-local` to prune local refs too).
* **`aim project <subcommand>`**
  * *Usage:* Alias of `aim projects` (GitHub Projects Kanban).
* **`aim-joshua-mcp` (PyPI console script, #159)**
  * *Usage:* Starts the `search_lancedb` MCP server over stdio. Install with `pip install aim-joshua` or run on demand with `uvx --from aim-joshua aim-joshua-mcp`; the `aim` console script is also installed by the same package.
