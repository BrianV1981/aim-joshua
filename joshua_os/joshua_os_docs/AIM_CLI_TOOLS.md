# J.O.S.H.U.A. Native CLI Tools & Commands

This document maps the core CLI commands available via `./aim` (Linux/macOS/WSL) and `.\aim.ps1` / `aim.cmd` (Windows 10/11).

## 1. GitOps & Worktree Lifecycle
* **`aim bug "<Title>" --context "..." --failure "..." --intent "..."`**
  * *Usage:* Creates a structured GitHub issue via `gh issue create` (use `aim bug-operator "<Title>"` for interactive prompts).
* **`aim fix <Issue_ID>`**
  * *Usage:* Spawns an isolated Git worktree at `workspace/issue-<Issue_ID>` on branch `fix/issue-<Issue_ID>` and copies local `CONFIG.json` into the worktree.
* **`aim push "<Message>" [--include-untracked]`**
  * *Usage:* Applies optional semantic version bumps across `VERSION`, `joshua_os/VERSION`, `pyproject.toml`, `joshua_os_docs/` stamps, and `CHANGELOG.md` (`fix(scope):`, `feat(scope):`, `feat!:`, `BREAKING CHANGE:`, `#153`/`#199`), commits tracked changes, and pushes the current branch to `origin`.
* **`aim promote [--yes]`**
  * *Usage:* Run from inside `workspace/issue-<Issue_ID>` (`../../aim promote` on POSIX; `..\..\aim.ps1 promote` on Windows). Verifies `git status --porcelain` is clean, pushes backup `archive-*` ref without switching `main`, merges the worktree branch (pushing to `origin` if configured, or merging locally in local-only repos), and removes the clean worktree root (`git rev-parse --show-toplevel`, `#199`).
* **`aim projects <subcommand>`**
  * *Usage:* GitHub Projects Kanban workflow (`board`, `in-progress <id>`, `done <id>`, `blocked <id>`, `doctor`).

## 2. Hybrid RAG Memory & Knowledge Retrieval
* **`aim search "<Query>" [--top-k N] [--full] [--session ID] [--no-sessions] [--json]`**
  * *Usage:* Executes Unified Two-Tier Hybrid Search across `joshua_os/memory_lance` (LanceDB vectors + Tantivy BM25 FTS + RRF reranking), mounted `.parquet` cartridges, and sealed session Flight Records in `joshua_os/archive/history.db` (`--no-sessions` restricts search to LanceDB/cartridges only, #186).
* **`aim map`**
  * *Usage:* Prints the Knowledge Map of indexed sources and mounted cartridges.
* **`aim index [--dir <path>] [--allow-lexical-only] [--reembed]`**
  * *Usage:* Incrementally indexes `AGENTS.md`, `joshua_os/joshua_os_docs/`, and `memory-wiki/` (or `--dir <path>`) into `joshua_os/memory_lance`, preserving cached 768-dim vectors keyed by `(session_id, sha256, provider:model)` for unchanged chunks. Offline or partial-failure runs **abort before mutating LanceDB and exit `1`**; pass `--allow-lexical-only` for intentional FTS-only indexing (#156, #195) or `--reembed` (`--rebuild`) to regenerate all vectors when switching embedding models (#157, #195).
* **`aim stats [--days N] [--project <name>] [--json]`**
  * *Usage:* Aggregates privacy-safe MCP, CLI, and hook retrieval telemetry across `~/.aim/mcp_calls.jsonl` and rotated `.prev` logs (override `AIM_TELEMETRY_PATH`; disable with `AIM_NO_TELEMETRY=1`): total calls by channel, hit rate, latency median/p95, and per-project usage (#177, #200).
* **`aim recall-hook [--prompt "<text>"] [--top-k 3] [--min-score 0.55] [--max-chars 1800] [--timeout-ms 150] [--hybrid] [--json]`**
  * *Usage:* Fast, fail-closed, lexical-first prompt-submit auto-recall hook accepting `--prompt` or `UserPromptSubmit` JSON on `stdin`. Injects `<aim-auto-recall>` snippets when high-confidence project memory matches and emits `0` bytes + `rc=0` on short/trivial prompts, slash commands, missing project DB, timeouts, or `AIM_NO_AUTO_RECALL=1` (#185).
* **`aim hooks {install-recall|status} [--harness agy|claude|codex|opencode|all|auto] [--uninstall] [--dry-run]`**
  * *Usage:* Non-destructively registers, inspects, or removes the opt-in `aim-recall-hook` prompt-submit hook across detected harnesses while preserving all third-party hooks (#185).

## 3. Checkpoints, Handoffs & Session Notebook
* **`aim-memory-wiki` (Skill — Mid-Session "Save Game")**
  * *Usage:* Synthesizes architectural takeaways into `memory-wiki/` (`index.md`, `log.md`, `pages/*.md`), runs `./aim index`, and pushes `memory-wiki/` directly to `origin/main` (`git add memory-wiki/` + `git pull --rebase --autostash origin main` + `git push origin main`).
* **`aim <vessel>-blackbox --session-id <id> [--vessel-root <dir>] [--force]`** (`agy-blackbox`, `grok-blackbox`, `opencode-blackbox`, `codex-blackbox`)
  * *Usage:* Seals the raw session transcript purely in memory into `archive/.raw_jsonl_blackbox/` (Fernet `AES-128-CBC + HMAC-SHA256`) and indexes a secret-redacted, `0600`/NTFS-protected Flight Record into `joshua_os/archive/history.db` (#197).
* **`aim vault {audit|verify|seal|export-key|doctor}`**
  * *Usage:* Decrypts sealed sessions, verifies SHA-256 manifests, manually seals transcripts, exports a `0600`/NTFS user-only backup key (`~/.aim/blackbox.key`), or runs vault permission diagnostics (#197).
* **`aim-handoff` (Skill — End-of-Session Closeout)**
  * *Usage:* Runs an **Idempotent Auto-Wiki Delta Check** on `memory-wiki/log.md`, surgically updates `HANDOFF.md` (`0–9` template), pushes `memory-wiki/` and `HANDOFF.md` directly to `origin/main`, and optionally passes the baton via `tmux` on POSIX hosts.
* **`aim sessions` / `aim search-sessions "<query>"`**
  * *Usage:* Lists and FTS5-searches all vaulted project sessions in `joshua_os/archive/history.db`.

## 4. DataJack Parquet Cartridges & Maintenance
* **`aim bake <directory_path> <output.parquet>`**: Compiles supported docs/code files into a 768-dim `.parquet` ROM cartridge (requires local Ollama; fails closed if any chunk drops embeddings, #196).
* **`aim jack-in <file.parquet>` / `aim unplug <exact_name> [--prefix]` / `aim exchange {import|unplug|list}`**: Validates 768-dim Parquet schema and mounts, unmounts (exact match by default, `--prefix` for batch), or lists cached `.parquet` cartridges in `joshua_os/archive/cartridges/` (#155, #196).
* **`aim update [--ref <tag>] [--source <dir>] [--allow-main] [--allow-unverified] [--force] [--skip-deps]`**: Atomically updates `joshua_os/` from the latest pinned GitHub Release `.zip` (verifying `SHA256SUMS.txt` fail-closed, rolling back `.prev` on mid-swap failure, and restoring POSIX `0755` bits, #144/#192) while preserving `AGENTS.md`, `TOOLS.md`, `memory-wiki/`, and `CONFIG.json`.
* **`aim doctor [--fix] [--strict] [--timeout SEC]`**: Environment diagnostics (including an embedding-provider connectivity probe honoring env vars and keyring); `--fix` repairs venv shebangs/mailbox before `--strict` exit evaluation (#173, #199).
* **`aim demo [--offline] [--keep] [--dir <path>] [--query "<text>"] [--json]`**: Self-contained 60-second turnkey showcase that scaffolds a temporary project, exercises a real GitOps worktree (`workspace/issue-42` -> promote), seals a secret-redacted session into the Fernet Blackbox Vault + `history.db`, indexes `memory-wiki/` into LanceDB (degrading cleanly to Tantivy BM25 lexical fallback with a clear `[NOTICE]` when offline), and prints unified `DB:` provenance recall results (#170).
* **`aim health` / `aim clean [--immediate]` / `aim purge [--yes]` / `aim uninstall [--yes] [--purge-memory]`**: Rolling archive + LanceDB compaction (`optimize()` lives here, not in the index hot path), `joshua_os/` memory reset, and host-safe uninstallation.

## 5. Shared Engine, Workspace & Automation
* **`aim engine status | sync | install | update | rollback | serve [--engine-root <dir>] [--force] [--skip-deps] [--port 8765]`**
  * *Usage:* Manages the single shared MCP engine at `~/.aim/engine` (override `AIM_ENGINE_ROOT`). `sync` stages code into a temp dir and swaps it with `os.replace`, archives the prior engine at `~/.aim/engine.prev`, and verifies `lancedb`/`tantivy`/`fastmcp` imports; `rollback` restores the `engine.prev` snapshot; `serve` launches an optional loopback-only (`127.0.0.1`) Streamable-HTTP shared MCP daemon (`stdio` remains default) (#141, #150, #188). Register the engine path, never a project-local `mcp_lancedb.py`.
* **`aim mode [status|toggle|auto|developer] [--path <dir>] [--template personal|concierge|analyst] [--name "<assistant>"] [--operator-name "<name>"] [--operator-email "<email>"] [--json]`**
  * *Usage:* Inspects or switches a workspace on the fly between **Developer GitOps Mode** and **Auto Memory Mode** (`--mode vessel`), snapshotting customized `AGENTS.md`, `TOOLS.md`, `HANDOFF.md`, `.git/hooks/pre-push`, and the 11 developer manuals for offline round-trip restoration while keeping `memory-wiki/`, `conversations.db`, and `profile.md` intact (#215).
* **`aim init [--mode developer|vessel] [--template personal|concierge|analyst] [--headless] [--persona <name>] [--light] [--clean] [--reinstall] [--uninstall]`**
  * *Usage:* Initializes/configures a workspace (`AGENTS.md` template, Antigravity hooks, consumer `.gitignore`; `--mode vessel` provisions an Autopilot seat with developer GitOps commands disabled and developer manuals pruned, `--clean` seeds `default_lance`, `--reinstall` backs up `CONFIG.json.bak`, and `--uninstall` delegates safely to `aim uninstall`, #199, #210).
* **`aim vessel {init|status|doctor|search|compact|backup}`** (and PyPI console script **`aim-vessel`**, #208, #209, #210, #214)
  * *Usage:* Scaffolds and inspects Autopilot ("Easy Mode") Vessel seats (`conversations.db` Option-1A Baton-Relay `300k/500k` rollover + FTS5 recall, automatic `12 KB` `HANDOFF.md` & `4 KB` `profile.md` caps + `50`-entry `memory-wiki/log.md` -> `log_archive.md` rotation, Two-Tier `ToolRegistry` + `inbound_email` firewall).
* **`aim compact-handoff [--path <HANDOFF.md>] [--keep-recent 4] [--max-kb <KiB>] [--check] [--dry-run] [--json]`**
  * *Usage:* Deterministically checks (`--check`, exits `1` on bloat) or compacts `HANDOFF.md` (and Vessel seat prompt files) with zero LLM calls, vaulting a byte-exact SHA-256 snapshot (`joshua_os/archive/handoff_snapshots/` or `<seat>/data/handoff_archives/`) before condensing older `§0` rows while keeping `§1`–`§9` (`§5` Critical Traps) untouched (#214).
* **`aim seat-backup {run|verify|restore} [--seat <dir>] [--remote <rclone-crypt:path>] [--keep-last 14] [--include-secrets] [--dry-run]`**
  * *Usage:* Creates SQLite online-backup `.tar.gz` snapshots of a Vessel seat, verifies tar-slip/link-safe archives, restores seats with hardened permissions, and uploads fail-closed to client-side encrypted `rclone crypt` cloud remotes (#210).
* **`aim status` / `aim core-memory` / `aim config` (`tui`)**
  * *Usage:* Print the current operational pulse (`CURRENT_PULSE.md`), open `joshua_os/continuity/CORE_MEMORY.md` in `$EDITOR`, or launch the interactive TUI cockpit.
* **`aim audit [--n N]` / `aim recall "<query>"`**
  * *Usage:* LLM synthesis of recent sessions (`audit` morning report) or historical recall (`recall`); both exit `1` when the reasoning provider is unconfigured (#137).
* **`aim delegate "<instruction>" --files <f1> <f2> ...`**
  * *Usage:* Spawns parallel sub-agent file analysis via `aim_delegate.py`.
* **`aim relay [run|status|rename] [--tmux-target <pane>] [--harness auto|agy|claude|codex|grok] [--allow-oauth-vessel] [--session-id <uuid>] [--title "<outgoing>"] [--next-title "<incoming>"] [--dry-run] [--json]`**
  * *Usage:* Verified 5-stage in-place OAuth-TUI session rotator and ticket-tagged session renamer (#216, #217) strictly scoped to locked OAuth terminal harnesses (`agy`, `claude`, `codex`, `grok`; fails closed `rc=2` `API_PIPELINE_PROTECTED` on API-native `opencode` and `--mode vessel` API seats unless `--allow-oauth-vessel` is explicitly passed for an OAuth CLI): validates `HANDOFF.md` & budgets, seals Blackbox, renames outgoing session via `ConversationService/UpdateConversation` (or SQLite fallback), blocks raw-shell foreground panes (`rc=2`), waits for dual API+TUI idle confirmation, resets in place (`/new` or `/clear`) with post-reset verification & retries, pins `HANDOFF.md` at Turn 1 with swallowed-`Enter` retry, titles the incoming session, and persists `joshua_os/archive/relay/last_relay.json` (`./aim relay status --json`).
* **`aim handoff` / `aim pulse` / `aim handoff-vnext [handoff|blackbox-cron|e2e-staged]`**
  * *Usage:* Generates the continuity pulse, or runs the structured Handoff vNext pipelines.
* **`aim merge-batch` / `aim prune-remote --confirm [--include-local]`**
  * *Usage:* Batch-merge fix branches, or garbage-collect stale `fix/*` / `archive-*` branches (add `--include-local` to prune local refs too).
* **`aim project <subcommand>`**
  * *Usage:* Alias of `aim projects` (GitHub Projects Kanban).
* **`aim-joshua-mcp` (PyPI console script, #159)**
  * *Usage:* Starts the `search_lancedb` MCP server over stdio. Install with `pip install aim-joshua` or run on demand with `uvx --from aim-joshua aim-joshua-mcp`; the `aim` console script is also installed by the same package.
