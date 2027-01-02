# J.O.S.H.U.A. Modular Tool Registry

This document serves as the external registry for the CLI tools available to the Operator and autonomous agents via `./aim` (Linux/macOS/WSL) or `.\aim.ps1` / `aim.cmd` (Windows 10/11).

## 1. GitOps & Lifecycle Tools
* **`aim mode [status|toggle|auto|developer] [--path <dir>] [--template personal|concierge|analyst] [--name "<assistant>"] [--operator-name "<name>"] [--operator-email "<email>"] [--json]`**: Inspects or switches a workspace on the fly between **Developer GitOps Mode** and **Auto Memory Mode** (`--mode vessel`) with lossless round-trip snapshots of `AGENTS.md`, `TOOLS.md`, `HANDOFF.md`, `.git/hooks/pre-push`, and OS manuals while keeping `memory-wiki/`, `conversations.db`, and `profile.md` intact (#215).
* **`aim init [--mode developer|vessel] [--template personal|concierge|analyst] [--headless] [--persona <name>] [--light] [--clean] [--reinstall] [--uninstall]`**: Provisions or repairs `AGENTS.md`, `.gemini/`, Antigravity router hooks, and consumer `.gitignore` (or switches/scaffolds `--mode vessel` <-> `--mode developer`, or delegates `--uninstall` safely to `aim uninstall`).
* **`aim bug <title> --context ... --failure ... --intent ...`**: Opens a structured GitHub issue via `gh issue create` (or use **`aim bug-operator <title>`** for interactive prompts).
* **`aim fix <id>`**: Validates `<id>` and spawns an isolated Git worktree (`workspace/issue-<id>`) on branch `fix/issue-<id>`.
* **`aim push "<message>" [--include-untracked]`**: Bumps `VERSION`, `joshua_os/VERSION`, `pyproject.toml`, `joshua_os_docs/` stamps, and `CHANGELOG.md` on semantic prefixes (`fix(scope):`, `feat(scope):`, `feat!:`, `BREAKING CHANGE:`), commits tracked changes, and pushes the current branch to `origin`.
* **`aim promote [--yes]`**: Verifies `git status --porcelain` is clean across worktree and root repository, pushes a backup `archive-*` ref without switching `main`, merges the active worktree branch, and removes the clean worktree (supporting subdirectories and local-only repos).
* **`aim merge-batch [--push] [--yes]`**: Sequentially merges open `origin/fix/issue-*` branches into the default branch (exiting `1` on merge conflicts).
* **`aim prune-remote [--confirm] [--include-local]`**: Fetches `--prune` and lists stale `origin/archive-*` and `origin/fix/issue-*` branches (protecting open PR heads up to `--limit 1000` and active worktrees); pass `--confirm` to delete them.

## 1b. GitHub Projects (Kanban Board SoT)
Shared board for multi-agent orchestration (`aim projects` / alias **`aim project`**). Requires `gh` with **project** scope (`gh auth refresh -s project,read:project`).

Config (env or `joshua_os/.aim_core/CONFIG.json` → `settings.github_projects`):
* `AIM_PROJECTS_OWNER` (auto-detected from `git remote.origin.url`, falling back to `@me`)
* `AIM_PROJECTS_NUMBER` (e.g. `7` — required per project)
* `AIM_PROJECTS_STATUS_FIELD` (default `Status`)
* `AIM_PROJECTS_REPO` (e.g. `my-org/my-repo` — auto-detected from `remote.origin.url`, used to auto-add issues onto the board)

Commands:
* **`aim projects doctor`**: Validate `gh` auth/scopes and project config.
* **`aim projects list`** / **`aim projects fields`**: List Projects or Status column options.
* **`aim projects board [--status "In Progress"] [--limit 100] [--json]`**: Print kanban snapshot grouped by Status (honoring custom `--status-field` and status aliases like `in-progress` / `done`).
* **`aim projects in-progress <n>`** / **`ready`** / **`todo`** / **`blocked`** / **`done <n>`**: Move issue Status.
* **`aim projects set <n> "<Status>"`** / **`aim projects view <n>`**: Set custom Status or inspect board + issue detail.

## 2. Memory, Hybrid RAG, Shared MCP Engine & Cartridge Exchange
* **`aim search "<query>" [--top-k N] [--full] [--session ID] [--no-sessions] [--json]`**: Executes `<100ms` Unified Two-Tier Hybrid Search (LanceDB Vectors + Tantivy BM25 + pure-PyArrow RRF + batched `metadata.chunk` sandwich expansion + sanitized FTS5 `history.db` session recall) over `memory_lance`, mounted `.parquet` cartridges, and sealed project sessions (`--no-sessions` excludes `history.db`).
* **`aim index [--dir <path>] [--allow-lexical-only] [--reembed]`**: Incrementally indexes `AGENTS.md`, `joshua_os_docs/`, `artifacts/AUDIT_*.md`, and `memory-wiki/` (or `--dir <path>`) into `joshua_os/memory_lance`, aborting before mutation on offline/partial embeddings unless `--allow-lexical-only` is set and keying cached vectors on `(session_id, sha256, provider:model)`.
* **`aim map`**: Prints the projected Knowledge Map of indexed sources and mounted Parquet cartridges.
* **`aim stats [--days N] [--project <name>] [--json]`**: Aggregates privacy-safe MCP, CLI, and hook retrieval telemetry across `~/.aim/mcp_calls.jsonl` and rotated `.prev` logs.
* **`aim recall-hook [--prompt "<text>"] [--top-k 3] [--min-score 0.55] [--max-chars 1800] [--timeout-ms 150] [--hybrid] [--json]`**: Executes `<50ms` lexical-first prompt-submit auto-recall (`AIM_NO_AUTO_RECALL=1` disables; `0` bytes + `rc=0` on trivial prompts, missing DB, or low confidence).
* **`aim hooks {install-recall|status} [--harness agy|claude|codex|opencode|all|auto] [--uninstall] [--dry-run]`**: Non-destructively installs, inspects, or uninstalls opt-in `aim-recall-hook` prompt-submit hooks across harnesses.
* **`aim engine {status|sync|install|update|rollback|serve} [--engine-root <dir>] [--force] [--skip-deps] [--port 8765]`**: Manages the single shared versioned MCP engine at `~/.aim/engine` (atomic staged swap + `engine.prev` rollback + multi-harness `register_mcp.py` registration + optional loopback `127.0.0.1` Streamable-HTTP `serve` daemon).
* **`aim bake <dir> <output.parquet>`**: Compiles supported docs/code files into a portable 768-dim `.parquet` ROM cartridge (failing closed if any chunk drops embeddings).
* **`aim jack-in <file.parquet>`** / **`aim unplug <name> [--prefix]`** / **`aim exchange {import|unplug|list}`**: Validates 768-dim schema and mounts, unmounts (exact match by default; `--prefix` for prefix batch), or lists `.parquet` cartridges in `joshua_os/archive/cartridges/`.

## 3. Session Continuity, Vault, Cockpit & Diagnostics
* **`aim config [--status] [--json]`** (alias **`aim tui`**) / **`aim core-memory`** / **`aim status`**: Launch the interactive Rich/Questionary Sovereign Cockpit (operating mode toggle, context-budget & LanceDB/Baton-Relay telemetry, `~/.aim/engine` sync/rollback, prompt-submit recall-hook toggle, seat backups, model matrix, and keyring vault — or print headless `--status` / `--json` telemetry), open `joshua_os/continuity/CORE_MEMORY.md` in `$EDITOR`, or display `CURRENT_PULSE.md`.
* **`aim doctor [--fix] [--strict] [--timeout SEC]`** / **`aim health`** / **`aim demo [--offline] [--keep] [--dir <path>] [--query "<text>"] [--json]`**: Validate Python/package/shebang/A-Mail/embedding health (`--fix` repairs before `--strict` evaluation), verify LanceDB/`history.db`/`memory-wiki/` integrity, or execute a self-contained 60-second GitOps worktree + Blackbox Vault + unified LanceDB/session recall proof (#170).
* **`aim update [--ref <tag>] [--source <dir>] [--allow-main] [--allow-unverified] [--force] [--skip-deps]`**: Atomically updates `joshua_os/` from the latest pinned GitHub Release `.zip` (verifying `SHA256SUMS.txt` fail-closed and rolling back `.prev` on failure) while preserving `AGENTS.md`, `TOOLS.md`, `memory-wiki/`, and `CONFIG.json`.
* **`aim handoff [--session-id <uuid>]`** (alias **`aim pulse`**) / **`aim handoff-vnext {handoff|blackbox-cron|e2e-staged}`**: Generate a session flight record pulse or run workspace-scoped Handoff vNext pipelines.
* **`aim agy-blackbox`** / **`aim grok-blackbox`** / **`aim opencode-blackbox`** / **`aim codex-blackbox --session-id <id> [--vessel-root <dir>] [--force]`**: Seal a session transcript in memory into the Fernet-encrypted Blackbox Vault (`archive/.raw_jsonl_blackbox/`) and index secret-redacted flight logs (`0600` POSIX / Windows `icacls` user-only ACLs) into `joshua_os/archive/history.db`.
* **`aim vault {audit|verify|seal|export-key|doctor}`**: Decrypt, verify SHA-256 manifest integrity, manually seal a transcript, export a `0600`/NTFS-protected backup key (`~/.aim/blackbox.key`), or inspect vault key permissions.
* **`aim sessions`** / **`aim search-sessions "<query>"`**: Browse or FTS5-search archived project sessions in `joshua_os/archive/history.db`.
* **`aim audit [-n 5]`** / **`aim recall "<query>"`** / **`aim delegate "<instruction>" --files ...`**: Auto-sync sealed vault sessions and run LLM-assisted synthesis or parallel multi-file analysis via `reasoning_utils.py`.
* **`aim clean [days] [--immediate]`** / **`aim purge [--yes]`** / **`aim uninstall [--yes] [--purge-memory]`**: Rolling archive maintenance & LanceDB compaction, `joshua_os/` memory reset, or host-safe J.O.S.H.U.A. uninstallation.

## 4. Autopilot Vessel Mode ("Easy Mode"), Context Budgets & Encrypted Seat Backups
* **`aim vessel {init|status|doctor|search|compact|backup}`** (and PyPI console script **`aim-vessel`**): Scaffolds and operates Autopilot (`--mode vessel`) seats backed by Option-1A 5-table `conversations.db` SQLite WAL Baton-Relay (`300k` warn / `500k` cliff + FTS5 generation search), `profile.md`, `memory-wiki/` (auto-rotating `log.md` entries past `50` into `log_archive.md`), automatic `12 KB` `HANDOFF.md` & `4 KB` `profile.md` context-budget ceilings, Two-Tier `ToolRegistry` + `inbound_email` firewall, and service-group-safe `o-rwx` ACLs (#208, #209, #210, #214). Inside a `--mode vessel` workspace, developer GitOps commands (`fix`, `promote`, `push`, `projects`, `prune-remote`, `merge-batch`, `bug`, `bug-operator`) fail closed with `[VESSEL MODE]`.
* **`aim compact-handoff [--path <HANDOFF.md>] [--keep-recent 4] [--max-kb <KiB>] [--check] [--dry-run] [--json]`**: Deterministically inspects or compacts `HANDOFF.md` (and Vessel seat prompt files) without LLM calls — vaulting an immutable SHA-256 verbatim snapshot (`joshua_os/archive/handoff_snapshots/` or `<seat>/data/handoff_archives/`) before condensing retired `§0` completed-work rows while preserving `§1`–`§9` (`§5` Critical Traps) intact (#214).
* **`aim seat-backup {run|verify|restore} [--seat <dir>] [--remote <rclone-crypt:path>] [--keep-last 14] [--include-secrets] [--dry-run]`**: Creates SQLite online-backup (`sqlite3.Connection.backup()`) `.tar.gz` seat snapshots, verifies tar-slip/symlink-free archive integrity, restores hardened seats, and enforces client-side `rclone crypt` encryption on remote cloud uploads (`AIM_SEAT_BACKUP_REMOTES`) (#210).
