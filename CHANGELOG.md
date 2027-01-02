# Changelog

## [v1.11.1] - 2027-01-01
- **Multi-Tenant Symlink Escape Prevention & Host-Owned Backup Vault (`#212` / `JOSH-045`):** Hardened `vessel_backup.py` (`create_seat_snapshot`, `_discover_seat_sqlite_dbs`, `_discover_secret_files`), `VesselMemory` (`read_profile`, `save_profile`, `update_memory_wiki`, `_rebuild_index`, `search_memory_wiki`, `list_pages`), and `BatonRelayStore` to reject in-seat symlinks (`is_symlink()` across every path component, SQLite `-wal`/`-shm` companions, and `lstat` regular-file verification) and enforce `resolved.relative_to(seat)` before reading or archiving; moved default `seat-backup` local archive output outside `seat_dir` (`~/.aim/vessel-backups/<seat>`, override `AIM_SEAT_BACKUP_DIR`) and masked `/work/data/backups` inside `launch_bwrap.sh`.
- **Bubblewrap (`launch_bwrap.sh`) Environment & Controlling-TTY Hardening (`#212` / `JOSH-046`):** Added `--clearenv`, `--new-session` (`TIOCSTI` PTY escape mitigation), a minimal safe environment allowlist (`HOME`, `PATH`, `TERM`, `LANG`, `LC_ALL`, plus explicit `AIM_BWRAP_PASS_ENV` variable names), and `--ro-bind` on `.git/hooks` to `joshua_os/scripts/launch_bwrap.sh`.
- **Vessel `memory_lance` Developer-Manual Purge & Public Hygiene (`#212` / `JOSH-047`):** Added `sync_vessel_seat_lance_index()` across `--mode vessel` `install`, `init`, and `update` to delete pruned developer GitOps manual `session_id`s from `memory_lance` and immediately index `VESSEL_OS.md`, `VESSEL.md`, and the Vessel seat's Autopilot `AGENTS.md` (plus `VESSEL.md` in `bootstrap_brain.py`); scrubbed external side-project tokens from public memory docs and hardened `test_v1_1_2_remediation.py`.

## [v1.11.0] - 2027-01-01
- **Native Autopilot Vessel Mode ("Easy Mode") Kernel Unification (`#208`, `#209`):** Unified `aim-vessel` natively into `aim-joshua` (`aim_vessel.py` + drop-in `vessel` package & `aim-vessel` PyPI console script) so Developer workspaces and Autopilot seats (`personal`, `concierge`, `analyst`) share one hardened engine, one wheel, and one multi-OS CI gate. Standardized `BatonRelayStore` on the production Option-1A 5-table SQLite WAL `conversations.db` schema (`threads`, UUID `messages`, standalone `messages_fts` without external-content triggers, `300k` warn / `500k` cliff rollover, `.pending_baton_handoff.json`, and seamless compatibility with existing `aim-connect`, `aim-calendar`, and legacy `generations` databases).
- **Vessel Security, Service-Group `o-rwx` ACLs & Slim `bwrap` Footprint (`#209`):** Applied `redact_secrets()` across `conversations.db`, `HANDOFF.md`, `profile.md`, and `memory-wiki/`; upgraded `harden_sensitive_path()` with setgid/service-group-safe `o-rwx` (`0770`/`0660`) permission preservation alongside `0700`/`0600` & Windows `icacls` defaults; shipped Two-Tier `ToolRegistry` (`tier1_autonomous` vs `tier2_approval`) + `channel="inbound_email"` sender/hop/tool firewall; kept `aim_vessel` zero-heavy-import at startup (`lancedb`/`pyarrow`/`fastmcp` load lazily on demand); and mounted nested `joshua_os/` `--ro-bind` in `launch_bwrap.sh`.
- **Cross-Platform `--mode vessel` Installers, GitOps Command Gating & Encrypted Seat Backups (`#210`):** Added `--mode vessel` across `bootstrap_install.py`, `install-vessel.sh`, `install-vessel.ps1`, and `./aim init --mode vessel`; gated developer-only GitOps CLI routes (`fix`, `promote`, `push`, `projects`, `prune-remote`, `merge-batch`, `bug`, `bug-operator`) and pruned developer GitOps manuals inside Vessel seats across `init` and `update`; and shipped `./aim vessel` + `./aim seat-backup` (`vessel_backup.py`: SQLite `Connection.backup()` online snapshots, tar-slip/symlink-guarded restore, and fail-closed `rclone crypt` encrypted cloud uploads).

## [v1.10.0] - 2027-01-01
- **Unified Session + LanceDB Memory Recall (`#186`):** Federated read-only RFC 8089 `<project>/joshua_os/archive/history.db` FTS5 session Flight Records directly into `retriever.perform_search_internal()`, `search_lancedb` / `recall_memory`, and `./aim search [--no-sessions]`, featuring calibrated `[0.0, 1.0]` RRF/BM25 scoring, `[Session: YYYY-MM-DD <short_id> — <title>]` provenance + `Sessions: N` header, read-time `redact_secrets()`, strict `#141` project/umbrella isolation, and graceful degradation on unreadable SQLite files.
- **Sub-50ms Prompt-Submit Auto-Recall Hook (`#185`):** Added in-process `<50ms` lexical-first `./aim recall-hook` (accepting `--prompt` or `UserPromptSubmit` JSON on `stdin`, zero HTTP calls by default, `--hybrid` opt-in, strict `--min-score`/`--top-k`/`--max-chars`/`--timeout-ms` bounds, `AIM_NO_AUTO_RECALL=1` opt-out, `via="hook"` telemetry, and `0`-byte/`rc=0` silence on trivial prompts or missing DBs) plus non-destructive `./aim hooks install-recall|status` across `agy`, `claude`, `codex`, and `opencode`.
- **LanceDB Compaction Guardrails & Optional Localhost HTTP MCP Daemon (`#188`):** Added `inspect_lance_bloat()` (`>=150` files / `>=50 MB` reader-safe `./aim clean` guidance across `aim health`, `aim doctor`, and `mcp_lancedb.py`), post-index non-blocking 5-minute threshold auto-compaction (`settings.lance_auto_compact_threshold`, default `200`), `atexit` PyO3 handle cleanup, and optional loopback-only (`127.0.0.1`) Streamable-HTTP shared MCP daemon `./aim engine serve` (`register_mcp.py --daemon`).
- **Turnkey 60-Second Showcase (`#170`):** Added `./aim demo [--offline] [--keep] [--dir] [--query] [--json]` exercising GitOps worktrees (`workspace/issue-42` -> merge & cleanup), Fernet (`AES-128-CBC + HMAC-SHA256`) Blackbox Vault sealing + secret redaction, LanceDB indexing (with automatic zero-network Tantivy BM25 lexical fallback notice), and unified `DB:` provenance recall, wired into CI smoke and `assets/aim-demo.gif`.
- **Reproducible LoCoMo & Code-Retrieval Benchmarks (`#168`, `#169`):** Published `benchmarks/locomo/` (`96.92%` lexical / `94.85%` hybrid Recall@10 across `1,981` evidence-labeled ACL 2024 LoCoMo questions, plus Conversation-0 Track B QA audit) and `benchmarks/code_retrieval/` (50-query corpus over `joshua_os/` comparing `aim search` `100.0%` Recall@10 vs `grep` `98.0%` and Serena AST symbol graph `92.0%`), runnable via `make bench`.
- **CI Coverage Ratchet, Real `stdio` MCP E2E & Supply-Chain Security (`#164`, `#166`, `#145`, `#147`):** Added unmocked `fastmcp.Client` `stdio` integration suite (`tests/test_issue_166_mcp_stdio_e2e.py`), conservative `ruff` lint rules + `pytest-cov` `52%` CI coverage ratchet (`55.0%` baseline) + `sys.path` test isolation, `SECURITY.md` threat model, cross-platform `joshua_os/requirements.lock` (`make lock`) wired into `build_engine_venv()` / `setup.sh` / `pip-audit`, and `.github/dependabot.yml`.

## [v1.9.1] - 2027-01-01
- **Supply-Chain & Release Hardening (`#192`, `#202`):** `release.yml` now attaches a deterministic `aim-joshua-<tag>.zip` archive hashed into `SHA256SUMS.txt`, runs clean-venv wheel smoke + full `pytest` prior to PyPI publish, and renders structured PyPI/`SHA256SUMS.txt`/quickstart GitHub Release notes (`RELEASE_NOTES.md`); `cmd_update` verifies release archive checksums fail-closed (`--allow-unverified` / `--allow-main` opt-ins), swaps directories atomically with `.prev` rollback, and restores POSIX `0755` executable bits; `bootstrap_install.py` and `install*` pin clones to release tags (`AIM_INSTALL_REF`).
- **Standalone PyPI Wheel & Pure-PyArrow Runtime (`#193`):** Replaced `pandas` with `pyarrow>=14.0.0` in `EntityIntersectionReranker` and projected `get_aggregated_knowledge_map()` (`-65.5 MiB` footprint, Python `3.10+` wheel compatibility), moved dev dependencies into `joshua_os/requirements-dev.txt`, bundled `templates/default_AGENTS.md` and `templates/BOOTSTRAP.md` inside the wheel, and added `site-packages`-aware workspace discovery + `importlib.metadata` version fallback.
- **Shared Engine & Multi-Harness MCP Registration (`#194`, `#151`):** Fixed Windows TOML backslash corruption in `register_mcp.py` across repeated `--force` syncs, hashed `source/requirements.txt` in `aim_engine.py`, merged MCP config keys non-destructively (preserving user `env`/`timeout`/TOML subtables, `0600` modes, and dotfile symlinks), and isolated `--home`.
- **LanceDB Integrity, Per-Project `CONFIG.json` & `<100ms` MCP Search (`#195`, `#196`, `#155`, `#157`):** Aborted offline/partial `aim index` runs *before* mutating LanceDB so existing edited chunks are never deleted; loaded active project `<workspace>/joshua_os/.aim_core/CONFIG.json` embedding settings dynamically per MCP query; keyed vector cache by `(session_id, sha256, provider:model)` with `./aim index --reembed`; cut warm MCP search latency under `<100ms` via PEP 562 lazy `google.genai` import (`-2.2s` cold start), cached `VectorBackend`/Parquet `memory://` cartridge tables, and pre-sliced batched `metadata.chunk` sandwich expansion; fixed empty-FTS pure-vector fallback, BM25 `_score`, live `#187` `Chunks: N` + freshness checks, 60s Windows `LK_NBLCK` lock retry, and 768-dim DataJack guards; refreshed `default_lance`.
- **Blackbox Vault Security, Workspace-Scoped Handoff & `>64KB` Hook Router (`#197`, `#198`):** Added dedicated `~/.grok/sessions` and `~/.codex/sessions` resolvers, strict `validate_session_id()`, pure in-memory transcript parsing (zero `/tmp` files), pre-index `redact_secrets()` across `history.db` & `archive/history/*.md`, `0700`/`0600` POSIX + Windows `icacls` user-only NTFS ACLs (`./aim vault export-key`), and Gemini REST `x-goog-api-key` headers; scoped `AgyAdapter` & `blackbox-cron` strictly to active `cwd`, deleted dead `handoff/embed_store.py`, replaced `O_NONBLOCK` stdin truncation in `aim_router.py` with bounded `>64KB` pipe draining + `AIM_HOOK_TIMEOUT`, and upgraded `cognitive_mantra.py` for `.jsonl` transcripts + 128-session LRU state.
- **CLI/TUI/GitOps Hardening, Multi-OS Python 3.10+3.12 CI & Docs Sync (`#199`, `#200`, `#146`, `#152`, `#153`, `#163`, `#167`):** Routed `aim init --uninstall` safely, fixed `aim_config.py` `KeyError`/`deepcopy`/`Ctrl+C`/`console.clear()` (`0` `os.system` calls), sanitized & single-quote-escaped POSIX/PowerShell aliases honoring `$SHELL`, fixed `cmd_push` (`v1.202.0` preservation, Conventional Commits scopes, `pyproject.toml`+docs sync), `cmd_prune_remote --limit 1000`, `cmd_promote` (exact ref check, checkout-free `archive-*` push, nested subdir support), `cmd_fix` ID validation, `aim_batch_merge.py` conflict exit `1`, `aim_doctor --fix --strict` order, `agy_workspace_trust.py --help`, `shlex.split($EDITOR)`, `aim_projects.py` custom status fields/aliases, and Windows launcher env restoration; expanded CI across `ubuntu-latest` (`3.10` & `3.12`), `macos-latest` (`3.12`), and `windows-latest` (`3.12`) with `ruff`, `pip-audit`, and full-history `gitleaks`; guarded Windows `aim.log` rollover and rotated `.prev` telemetry stats; reconciled all manuals.

## [v1.9.0] - 2026-12-31
- **License & Brand Notice:** Relicensed forward from MIT to **Apache License, Version 2.0** with a canonical `NOTICE` file (Section 6 trademark/brand boundaries) bundled into the PyPI wheel & sdist via PEP 639 `license-files` (#189, #191).
- Feature: Privacy-safe MCP/CLI retrieval telemetry (`mcp_telemetry.py` → `~/.aim/mcp_calls.jsonl`, SHA-256 query hashing, 5 MB rotation, `AIM_NO_TELEMETRY=1`) and `./aim stats [--days/--project/--json]` (#177).
- Feature: `recall_memory` MCP tool alias alongside `search_lancedb`, `DB:`/`Chunks:`/`Indexed:` freshness provenance, and stale-doc `[NOTE]` warnings (#187).
- Security: Fail-closed remote updater in `cmd_update` (refuses silent fallback to unpinned `refs/heads/main.zip`), explicit `--allow-main` escape hatch, published `SHA256SUMS.txt` verification in `cmd_update`, and `SHA256SUMS.txt` generation in `release.yml` (#144, #191).
- Reliability: Rotating structured logger (`aim_logging.py` → `~/.aim/logs/aim.log`, `AIM_DEBUG=1`) replacing silent `except: pass` sites across all critical paths (#148), and shared `process_utils.run_cmd()` subprocess timeout wrapper (`git` 120s, `gh` 60s, `pip` 900s) across CLI/GitOps/Projects call sites (#149).
- Fix: Preserve Windows UTF-8 env (`PYTHONUTF8=1`, `PYTHONIOENCODING=utf-8`, `chcp 65001`) post-`(goto)` in `aim.cmd` and `aim.ps1` plus `_ensure_utf8_stdio()` guards (#183).
- Docs: Synced `joshua_os_docs/` manuals + `test_docs_sync.py` guard (#184) and updated `README.md` with the canonical A.I.M. Ecosystem banner (#190).

## [v1.8.0] - 2026-11-29
- **Version note:** Deliberately jumps from `v1.2.1` to `v1.8.0` to stay numerically above the legacy `v1.4.0`–`v1.7.0` tags from the pre-reset March-2026 era. This is **not** a breaking release; it remains the backward-compatible `v1.0.0` → `v1.1.x` → `v1.2.x` lineage plus the features below. The current lineage is documented in `RELEASE.md`.
- Feature: PyPI packaging — `pyproject.toml`, `aim` + `aim-joshua-mcp` console scripts, ~133 KB wheel / ~160 KB sdist (venv/assets excluded) — and a tag-driven Trusted Publishing release workflow (`release.yml`, `RELEASE.md`) (#159)
- Feature: One shared, versioned MCP engine at `~/.aim/engine` with strict per-project DB resolution and fail-closed behavior; adds `./aim engine status|sync`, installer/`./aim update` wiring, and `AIM_MEMORY_DB` / `AIM_UMBRELLA_SCAN` escape hatches (#141)
- Feature: Incremental delete+add LanceDB upsert with stable `fragment_id` reuse; `optimize()` moved to `aim clean` (1k: `0.161s→0.020s`, 10k: `1.666s→0.065s`) (#154)
- Fix: Atomic shared-engine sync (staged temp dir → `os.replace`), `~/.aim/engine.prev` snapshots, import verification, auto-restore, and `./aim engine rollback` (#150)
- Fix: Refuse to write zero-vector fragments when embeddings are offline; `--allow-lexical-only` opt-in (#156)
- Feature: `aim doctor --fix` (shebang/mailbox repair) plus embedding-provider connectivity probe and `--strict` exit codes (#173)

## [v1.2.1] - 2026-11-26
- Fix: make A-Mail doctor test Windows extension-agnostic (#181)


## [v1.2.0] - 2026-11-26
- Feature: standardize A-Mail inter-agent protocol and deprecate aim-communicate (#181)


## [v1.1.4] - 2026-11-21
- Fix: Honor configured reasoning models, enforce 768-dim provider embeddings & Tantivy alphanumeric BM25, and self-heal moved venv shebangs (#137, #138, #139)


## [v1.1.3] - 2026-11-02
- Fix: Pass `VectorBackend(path=lance_dir)` in `heartbeat.py` (`./aim health` `rc=0`), return `True` from `VectorBackend.compact()` and wire `--immediate` / `[days]` on `./aim clean` (`rc=0`), propagate `rc=1` on missing/corrupt `history.db` in `./aim audit` and `./aim recall`, and replace remaining `os.system('clear')` calls in `aim_config.py` with `_clear_screen()` (#134)
- Fix: Create an initial baseline scaffold commit on newborn `main` in `bootstrap_install.py` (`clean`/`agent` modes), guard `cmd_fix` against 0-commit unborn `HEAD` repos (`rc=1`), pass `-uno` in `cmd_promote` Safety Gate 2 so untracked root scaffold files do not block `promote`, remove 0-byte `CHANGELOG.md`/`CONTRIBUTING.md`/`VERSION` stubs from `aim_init.py`, and prune empty `workspace/` directories during `./aim uninstall` (#135)
- Fix: Wire `--vessel-root` / `--vessel` across `cmd_agy_blackbox`, `cmd_grok_blackbox`, `cmd_codex_blackbox`, `_resolve_opencode_db()`, and `cmd_opencode_blackbox` in `cli_vault.py`, backed by unmocked cross-directory CLI subprocess tests in `tests/test_v1_1_3_remediation.py` (#132)


## [v1.1.2] - 2026-11-02
- Fix: Restrict `./aim uninstall` and `./aim purge` strictly to J.O.S.H.U.A.-owned artifacts (never deleting host repository `.git/`, `venv/`, `requirements.txt`, `LICENSE`, or source files), and remove launcher `$PWD` teardown `git commit` side-effects (#127)
- Fix: Eliminate Windows `C:\` infinite root-discovery loops (`!= '/'`), guard POSIX `fcntl`/`select`, add `cryptography>=42.0.0` to `requirements.txt`, remove unused `datasets`, preserve user JSONC/third-party `hooks` configs, remove `Escape` before `Enter` in `aim_init.py` tmux paste, make `link_cli_alias.sh` macOS/BSD-portable, and add `windows-latest` CI matrix leg to `smoke-test.yml` (#128, #134)
- Fix: Resolve perpetual `[PORTABILITY]` `CONFIG.json` rewrite loop in `config_utils.py`, unify config path lookups, write `CONFIG.json` atomically only on actual workspace relocation, and remove hardcoded `BrianV1981` Project `#7` defaults (#129)
- Fix: Add cross-platform LanceDB write locking (`fcntl`/`msvcrt`), SQL literal quoting, 5-minute live compaction window, explicit `db_path` plumbing without global `LANCE_DB_PATH` mutation, and SHA-256 cached vector preservation during offline `./aim index` runs (#130)
- Fix: Align Blackbox Vault docs with Fernet (`AES-128-CBC + HMAC-SHA256`) at-rest threat model, scope `opencode-blackbox` by `WHERE session_id = ?`, clean `0600` `/tmp` staging files in `finally:`, enable SQLite WAL on `history.db`, and guard against shrink-overwriting larger `.enc` archives without `--force` (#132)
- Fix: Guard `cmd_promote` with pre-merge `git status --porcelain` clean-worktree check + local-only repo support, harden `cmd_update` with release-tag resolution (`--ref`) + Zip-Slip path traversal validation, wire `delegate`/`unplug`/`handoff-vnext e2e-staged`, prune ~4,000 LOC of dead zombie scripts, reconcile root & `joshua_os_docs/` manuals, and re-bake `default_lance` (#131, #133, #134, #135)


## [v1.1.1] - 2026-11-02
- Fix: Deduplicate `./aim index` via single-batch `upsert_fragments`, repo-relative `session_id` keys, single-pass LanceDB FTS rebuild, and `table.optimize` compaction (#122)
- Fix: Prevent Windows PowerShell 5.1 `py.exe -3` array-splat hang in `joshua_os/install*.ps1` (#117)
- Fix: Fall back to registered `_os_root/memory_lance` in `mcp_lancedb.py` for Antigravity 2.0 Desktop when `workspaceFolders` is omitted (#118)
- Fix: Support Antigravity 2.0 (`~/.gemini/antigravity`) + legacy CLI (`~/.gemini/antigravity-cli`) roots across vault, handoff, sessions, hooks, and workspace trust, and exit `1` on blackbox failure (#119)
- Fix: Sanitize FTS5 queries in `./aim search-sessions` for hyphenated/dotted/`#` tokens and exit `1` on DB error (#124)
- Fix: Unify root `VERSION` and `joshua_os/VERSION`, sync `BOOTSTRAP.md` during `./aim update`, and enforce `git init -b main` + `bootstrap_install.py` delegation across POSIX `install*.sh` shims (#121, #125, #126)
- Fix: Update `README.md` Antigravity 2.0 global skill path (`~/.gemini/config/skills`), replace bare `python3` fallback and scope `tmux` to POSIX in `AGENTS.md` / `default_AGENTS.md`, and handle OneDrive `Documents` + ASCII comments in Windows `$PROFILE` (#120, #123)


## [v1.1.0] - 2026-11-01
- Feature: Add universal cross-platform installer and multi-harness MCP registration (Closes #116)


## [v1.0.0] - 2026-10-30
- Release: J.O.S.H.U.A. v1.0.0 General Availability — Two-Tier LanceDB MCP + CLI Hybrid Memory, GitOps Worktrees with Direct-to-main Memory Wiki & Handoffs, Multi-Key AES-GCM Blackbox Vault & `/aim-sessions` FTS5 Notebook, Cross-Platform Linux/WSL/Windows Launchers, Sovereign Co-Agent Onboarding, Neural TTS Spoken Summary (`🔊`) Mandate, and Pytest A+ Gate (Closes #115)


## [v0.8.10] - 2026-10-30
- Fix: replace deprecated table_names() with list_lance_tables() for LanceDB forward-compatibility (Closes #114)


## [v0.8.9] - 2026-10-28
- Fix: expand Spoken Summary (🔊) mandate for multi-paragraph TTS capture (Closes #112)


## [v0.8.8] - 2026-10-28
- Fix: codify Spoken Summary (🔊) mandate in AGENTS.md and default_AGENTS.md (Closes #111)


## [v0.8.7] - 2026-10-28
- Fix: multi-key blackbox decrypt, auto-index handoffs to history.db, and ./aim sessions notebook (Closes #110)


## [v0.8.6] - 2026-10-24
- Fix: remove hardcoded /home/kingb comments and add host-path regression test (Closes #108)


## [v0.8.5] - 2026-10-23
- Fix: aim_init.py f.read().splitlines() on existing .gitignore (Closes #107)


## [v0.8.2] - 2026-10-21
- Fix: align joshua_os_docs, README.md, CONTRIBUTING.md, and memory-wiki pages with direct-to-main memory state (Closes #102)


## [v0.8.1] - 2026-10-21
- Fix: decouple memory-wiki and HANDOFF.md from worktree GitOps (Closes #101)


## [v0.8.0] - 2026-10-20
- Feature: Add Windows 10/11 launchers, pure-Python git_push_changes, and dynamic MCP cartridge root (Closes #98, Closes #99)


## [v0.7.4] - 2026-10-20
- Fix: Ingest consumer .gitignore safeguards, atomic ./aim updates, and 16-repo fleet upgrade into memory-wiki (Closes #97)


## [v0.7.3] - 2026-10-20
- Fix: Use atomic os.replace when updating ./aim wrapper in cmd_update (Refs #96)


## [v0.7.2] - 2026-10-20
- Fix: Auto-populate consumer .gitignore with joshua_os/, aim, workspace/, and archive/ (Closes #96)


## [v0.7.1] - 2026-10-20
- Fix: Harden install.sh and clarify README.md project onboarding & customization flow (Closes #95)


## [v0.7.0] - 2026-10-20
- Feature: Add automatic local-first + umbrella subfolder fallback to mcp_lancedb.py (Closes #94)


## [v0.6.0] - 2026-10-19
- Feature: Modularize aim_cli.py, fix legacy relative imports, and expand pytest suite for A+ bar (Closes #93)


## [v0.5.0] - 2026-10-19
- Feature: Harden aim update for Co-Agent fleet engine rollouts (Closes #92)


## [v0.4.3] - 2026-10-19
- Fix: Standardize README.md ecosystem section to AIM_ECOSYSTEM block (Closes #90)


## [v0.4.2] - 2026-10-19
- Fix: Remove deprecated swarm CLI routes and parser from aim_cli.py (Closes #89)


## [v0.4.1] - 2026-10-19
- Fix: Reconcile local Git and worktree drift (Closes #87)


## [v0.4.0] - 2026-08-28
- Feature: Implement Agentic Era Protocols from DHH Insights (Closes #84)


## [v0.3.4] - 2026-08-28
- Fix: CLI router swallows aim index arguments & Update Docs (Closes #82)


## [v0.3.3] - 2026-08-27
- Fix: Implement tests for MCP server and fix ingestion engine blindspot (Closes #81)


## [v0.3.2] - 2026-08-27
- Fix: Wiki: Update architecture.md for MCP Two-Tier Protocol (Closes #80)


## [v0.3.1] - 2026-08-27
- Fix: Docs: Update AGENTS.md for Two-Tier Retrieval Protocol (MCP + Fallback) (Closes #79)


## [v0.3.0] - 2026-08-26
- Feature: Architectural Upgrade: Migrate LanceDB Search to MCP Server (Closes #78)


## [v0.2.9] - 2026-08-12
- Fix: `--json` search keeps NOTICE on stderr so GHA can parse JSON (Closes #72)
- Fix: Hermetic `./aim vault seal --path` + `audit` test (no `~/.gemini` layout)
- Docs: Honest HANDOFF (no A+ self-award); collapse duplicate v0.2.8 headings

## [v0.2.8] - 2026-08-12
- Feature: Extended pytest via `./aim` for search, JSON, vault doctor, promote math (Closes #69, #71)
- Fix: Map footer `./aim search` (Closes #70)

## [v0.2.7] - 2026-08-12
- Fix: JOSH-022 and JOSH-023 HANDOFF and CHANGELOG (Closes #68)


## [v0.2.6] - 2026-08-12
- Fix: JOSH-021 Case-fold doctor assert and source venv in GHA (Closes #67)


## [v0.2.5] - 2026-08-12
- Feature: Added Pytest framework (#63), built E2E aim promote integration test (#64), and added Gitleaks secrets scanner CI (#65)
- Fix: Add CHANGELOG 0.2.1 and remove stale --context claim (Closes #62)


## [0.2.4] - 2026-08-12
- Fix: Remove deleted wiki_tools import from session_summarizer.py (Closes #61)

## [0.2.3] - 2026-08-12
- Fix: Change SOURCE.md Runtime from AGY to CLI-agnostic (Closes #60)

## [0.2.2] - 2026-08-12
- Fix: Wire doctor under aim vault (Closes #59)

## [0.2.1] - 2026-08-12
- Fix: Dynamic default branch in aim_batch_merge.py (Closes #57)

## 0.2.0 — 2026-08-12

### Fixed & Changed
- **Engine Version Bump**: `joshua_os/VERSION` advanced to `v1.0.8`.
- **Lexical Fallback (Issue 38)**: Upgraded LanceDB integration to fail-fast on vector embedding errors and cleanly degrade to pure Tantivy exact-keyword search.
- **Argparse Alignment (Issue 39)**: Fixed `retriever.py` to correctly consume `--top-k` flags during deep CLI invocations.
- **GitOps Promote (Issue 37)**: Fixed a catastrophic path resolution bug in `cmd_promote` by leveraging `git rev-parse --git-common-dir` instead of hardcoded directory traversal. Added runtime `.git` safety assertion.
- **Architectural Cleanup (Issue 40)**: Deprecated and deleted the obsolete `wiki_tools.py` SQLite engine. All wiki knowledge retrieval is now correctly routed through the unified `aim search` LanceDB engine.
- **Repo Hygiene & Licensing (Issue 41)**: Added standard MIT License. Revamped `.gitignore`. Fully untracked raw `memory_lance` objects and bloated `__pycache__` artifacts from git history.
- **CI/CD Pipeline (Issue 42)**: Implemented automated GitHub Action smoke tests (`.github/workflows/smoke-test.yml`) to ensure environment integrity and verify `./aim --help` compiles natively on pushed code.
- **Knowledge Re-index (Issue 44)**: Completely re-baked and synchronized the LanceDB `memory_lance` database to ingest the current documentation state.

## 0.1.0 — 2026-07-24

### Added

- Specialized vessel seeded from `aim-opencode` (no venv, engrams, secrets, or git history).
- LeadDeed product `README.md` and J.O.S.H.U.A. `AGENTS.md`.
- `SOURCE.md` pin (vessel base + soul lineage) and `VESSEL.md` spawn card.
- Fresh `memory-wiki/` bootstrap for product lore.
- GitHub repo `BrianV1981/aim-joshua` (private product vessel) with optional `upstream` → aim-opencode.
