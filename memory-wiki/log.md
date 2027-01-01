## [2027-01-01] ingest | LanceDB Retrieval Upgrade Phases 2 & 3 Shipped (`#186`, `#185`, `#188` CLOSED): Unified `history.db` Recall, Reader-Safe Threshold Compaction, `<50ms` Prompt-Submit `recall-hook`, & Optional Localhost Shared MCP Daemon

- **Phase 2 Part 1 (`#186` Shipped @ `c5a8761a`, 4-leg Ubuntu/macOS/Windows matrix CI + `gitleaks` green, `#186` CLOSED):**
  - Unified `<project>/joshua_os/archive/history.db` FTS5 sealed session Flight Records into `retriever.perform_search_internal()`, `mcp_lancedb.search_lancedb()` / `recall_memory()`, and `./aim search` (`--no-sessions` / `include_sessions=False` opt-out), resolving `history.db` strictly from `get_active_aim_root(db_path=db_path)` (zero global state mutation, full `AIM_UMBRELLA_SCAN=1` subproject session isolation, standalone `AIM_MEMORY_DB` boundary guard).
  - Hardened `blackbox_vault.connect_history_db(..., readonly=True)` with cross-platform RFC 8089 `Path.resolve().as_uri() + "?mode=ro"` URIs and extracted shared `sanitize_fts5_query()`, calibrated LanceDB RRF/vector/BM25 and SQLite BM25 scores onto a unified `[0.0, 1.0]` relevance scale, tagged session hits `[Session: YYYY-MM-DD <short_id> — <title>]` (`source_type="session_history"`), enforced read-time `redact_secrets()` defense-in-depth, added `Sessions: N` to MCP provenance, and degraded gracefully to `stderr` warnings on corrupt `history.db` while keeping `rc=1` on dedicated `search-sessions`/`audit`/`recall` (`tests/test_unified_memory_search.py`).
- **Phase 2 Part 2 (`#188` Part 1 Shipped @ `6488a4dc`, 4-leg matrix CI + `gitleaks` green):**
  - Added `lance_backend.inspect_lance_bloat()` (`>=150` files or `>=50 MB` default warning thresholds, ignoring `.lance.lock`/`.tmp`) surfaced across `./aim health` (`WARN`), `./aim doctor` (`[WARNING]`, `rc=1` under `--strict`), and `mcp_lancedb.py` (`[NOTE]`), always recommending reader-safe `./aim clean` (never `--immediate`).
  - Added non-blocking `_lance_try_write_lock()` + `VectorBackend.try_compact(immediate=False)` and post-index `_maybe_auto_compact_after_index()` in `bootstrap_brain.py` (`settings.lance_auto_compact_threshold`, default `200` files, `0` disables), preserving 5-minute manifest retention for live stdio MCP readers and hot-path `#154` speed below threshold; also registered `atexit` PyO3 LanceDB/Tantivy handle cleanup before Python C-extension teardown (`tests/test_issue_188_compaction_guardrails.py`).
- **Phase 3 (`#185` Shipped @ `8f4c60db` & `#188` Part 2 Shipped @ `a430c6f0`, `#185` & `#188` CLOSED):**
  - `#185` (`recall_hook.py`): Built in-process `<50ms` lexical-first `./aim recall-hook` (accepting `--prompt` or `UserPromptSubmit` JSON on `stdin`, zero HTTP/embedding calls by default, `--hybrid` opt-in, strict `--min-score`/`--top-k`/`--max-chars`/`--timeout-ms` enforcement, `via="hook"` telemetry, and `0`-byte/`rc=0` silence on short/trivial prompts, confirmations, slash commands, missing project DB, timeouts, or `AIM_NO_AUTO_RECALL=1`) plus non-destructive `./aim hooks install-recall|status` (`--harness agy|claude|codex|opencode|all|auto`, `--dry-run`, `--uninstall`) (`tests/test_issue_185_recall_hook.py`).
  - `#188` Part 2 (`mcp_lancedb.py`, `aim_engine.py`, `register_mcp.py`, `aim_cli.py`): Added `./aim engine serve [--host 127.0.0.1] [--port 8765]` and `mcp_lancedb.py --transport streamable-http`, enforcing strict loopback-only host validation (`validate_loopback_host` rejecting `0.0.0.0`/LAN binds), per-request workspace identification (`X-AIM-Workspace`, MCP `workspaceFolders`, `?workspace=`, or `workspace_path` tool arg) that **never** falls back to daemon startup `cwd`, and opt-in `register_mcp.py --daemon` with clean round-trip back to default zero-daemon `stdio` (`tests/test_issue_188_shared_mcp_daemon.py`).

## [2027-01-01] ingest | Epic `#201` Phase 4 + `#202` & `v1.9.1` PyPI Release Shipped (`#199`, `#200`, `#202`, `#146`, `#152`, `#153`, `#163`, `#167` CLOSED — Epic `#201` COMPLETE)

- **`#202` & `aim-joshua==1.9.1` Shipped (`29f944ca` / `02f9e7c2`, 4-leg CI `53138156936` + `gitleaks` `53138156919` + `Release` `53138930391` green, `#202` CLOSED):**
  - Replaced the 84-char auto-generated stub body on live GitHub Release `v1.9.0` with structured PyPI/`uvx` installation, `sha256sum -c SHA256SUMS.txt` / PowerShell `Get-FileHash` verification, tag-pinned exoskeleton quickstart, and `v1.9.0` highlights (`3,441` bytes).
  - Upgraded `.github/workflows/release.yml` to automatically generate structured `RELEASE_NOTES.md` (extracting `CHANGELOG.md` highlights + PyPI/`uvx`, `SHA256SUMS.txt` verification, tag-pinned quickstart, and `fetch-depth: 0` previous-tag compare URL) and symlink `/tmp/release-verify-venv` to `joshua_os/venv` during pre-publish `pytest` (`tests/test_packaging.py::test_release_workflow_generates_install_and_sha256_release_notes`), bumped all 5 version locations + re-baked `default_lance` to **`v1.9.1`**, published **`aim-joshua==1.9.1`** live to PyPI & GitHub Release `v1.9.1` (attaching `.whl`, `.tar.gz`, deterministic `aim-joshua-v1.9.1.zip`, `SHA256SUMS.txt`, and `6,070`-byte release notes; verified clean-venv `pip install aim-joshua==1.9.1`), synced `~/.aim/engine` to `v1.9.1`, and replied 1-hop to `aim-ecosystem` (`20270101T123619985492Z_15eef581`).

- **`#199`, `#152` & `#153` Shipped (`6287a60f` / `c89fda3f`, `#199`, `#152`, `#153` CLOSED):**
  - Routed `aim init --uninstall` safely to `cmd_uninstall` (never scaffolding or spawning `tmux`/`agy`), supported `--clean` (`default_lance` + wiki seed) and `--reinstall` (`CONFIG.json.bak` backup), removed dead `T_EXPLICIT_GUARDRAILS` / `load_existing_identity_defaults` functions, added `encoding="utf-8"`, enforced `ensure_consumer_gitignore(BASE_DIR)` (protecting upstream `aim-joshua/.gitignore`), and guarded `tmux` onboarding when `agy` is absent or stdin is non-TTY.
  - Refactored `aim_config.py` to use `config_utils.load_config`, `copy.deepcopy` in `test_provider()`, `console.clear()` (zero `os.system` calls across `joshua_os/`, `Closes #152`), `None`-safe `Ctrl+C` returns across all `questionary` menus, headless `NoKeyringError`-safe `aim_vault.get_key`/`set_key`, and pruned retired phantom tiers (`vision_engine`, `coreference_engine`, `subconscious_daemon`).
  - Hardened `link_cli_alias.sh` and `bootstrap_install.py` (`sanitize_cli_alias_name`) to block reserved shell builtins (`test`, `cd`, `aim`, `git`, `bash`, `python3`, `sudo`), double-single-quote-escape POSIX alias paths, single-quote-escape PowerShell `$PROFILE` functions (`''`), and prioritize `$SHELL` (`bash` -> `~/.bashrc`, `zsh` -> `~/.zshrc`) before checking `~/.zshrc`.
  - Fixed `cmd_push` (`_parse_current_semver` preserving `v1.202.0`, `_classify_semantic_bump` supporting `feat(scope):`/`fix(scope):`/`feat!:`/`BREAKING CHANGE:` `Closes #153`, and `_sync_pyproject_and_docs_version` syncing `pyproject.toml` + `joshua_os_docs/`), `cmd_prune_remote` (`git fetch --prune origin` + `gh pr list --limit 1000`), `cmd_promote` (exact ref `default_branch`, checkout-free `archive-*` ref push, `git rev-parse --show-toplevel` worktree subdir support), `cmd_fix` (`_validate_fix_id` traversal guard), `aim_batch_merge.py` (exit `1` on merge conflicts), `aim_doctor.py` (`apply_fixes` before `--strict` warning count + `keyring` `openai-compat` lookup), `agy_workspace_trust.py` (`argparse` `--help`), `cmd_core_memory` (`shlex.split($EDITOR)`), `aim_projects.py` (custom `status_field` + `STATUS_ALIASES` board filter), and `aim.ps1`/`aim.cmd` caller env-var restoration (`tests/test_issue_199_cli_tui_gitops_hardening.py`).
- **`#200`, `#146`, `#163` & `#167` Shipped (`c89fda3f` / `e75367dd`, `#200`, `#146`, `#163`, `#167` CLOSED, Epic `#201` COMPLETE):**
  - Expanded `.github/workflows/smoke-test.yml` (`permissions: contents: read`, `timeout-minutes: 15`, `PYTHON_KEYRING_BACKEND=keyring.backends.fail.Keyring` preventing headless macOS `SecurityAgent` Keychain GUI hangs on `HOME`-overridden vault tests, `'fix/**'`, `'feature/**'`) to a 4-leg matrix (`ubuntu-latest` Python `3.10` & `3.12`, `macos-latest` `3.12`, `windows-latest` `3.12`) with pip wheel caching (`Closes #163`), `ruff check --select F821,E722 joshua_os tests` (`[tool.ruff] target-version = "py310"` — catching and fixing a PEP 701 Python 3.10 f-string backslash `SyntaxError` in `cli_memory.py:126`), and `pip-audit -r joshua_os/requirements.txt` with JSON artifact upload; expanded `.github/workflows/gitleaks.yml` with `permissions: contents: read`, `'fix/**'`, `'feature/**'`, `workflow_dispatch`, and weekly full-history `schedule` (`Closes #146`); isolated `PYTHON_KEYRING_BACKEND=keyring.backends.fail.Keyring` in `tests/conftest.py`.
  - Verified `0` bare `except:` blocks across the entire repository via AST assertions, extended `process_utils.resolve_timeout()` to classify `py -3 -m pip` (`900s`) and `python -m venv` (`300s`), routed remaining `bootstrap_install.py` / `aim_init.py` / `cli_memory.py` / `agy_workspace_trust.py` / `reasoning_utils.py` subprocess calls through timed execution, hardened `aim_logging._SafeRotatingFileHandler.doRollover()` against Windows `WinError 32` `PermissionError`, updated `mcp_telemetry.load_records()` to read rotated `mcp_calls.jsonl.prev` + active logs, and added unit tests for `extract_signal.py`, `handoff_pulse_generator.py`, `aim_delegate.py`, `audit_tools.py`, and `recall_tools.py` (`tests/test_issue_200_ci_quality_and_docs.py`).
  - Reconciled `RELEASE.md` (all 5 CI-enforced version locations + `default_lance`), `TOOLS.md` + bidirectional `./aim <cmd>` `build_parser()` verification in `tests/test_docs_sync.py` (`Closes #167`), `CONTRIBUTING.md`, `SOURCE.md`, `BOOTSTRAP.md` == `templates/BOOTSTRAP.md` (`## 8c` A-Mail), `HOOKS_INDEX.md`, `GAMEPLAN_SOP.md` (`#136` rolling-window SOP), `joshua_os_docs/*.md` + `70`-fragment `default_lance` re-bake, and `memory-wiki/pages/*.md`.

## [2027-01-01] ingest | Epic `#201` Phase 3 Shipped (`#197`, `#198` CLOSED — Unblocks `#186`): Vault Secret Redaction, `0600`/NTFS ACLs, Multi-Harness Sealers, Workspace-Scoped `handoff-vnext` & `>64KB` Hook Router

- **`#197` Shipped (`41cfacd5`, GHA Ubuntu+Windows smoke `53100988112` + `gitleaks` `53100988173` green, `#197` CLOSED):**
  - Added dedicated `find_grok_transcript()` (`~/.grok/sessions`) and `find_codex_transcript()` (`~/.codex/sessions`) resolvers in `config_utils.py` / `cli_vault.py`, fixed the missing `else:` cross-seal bug in `blackbox_vault._resolve_reincarnate_transcripts()`, removed dead `vessel_paths` import, and sealed OpenCode SQLite rows directly from memory (`raw_bytes=`) with unmocked subprocess coverage for `grok-blackbox` and `codex-blackbox`.
  - Added strict `validate_session_id()` (`[A-Za-z0-9._-]+`, resolved parent checks, `glob.escape`), pure in-memory `extract_signal_from_bytes()` parsing (zero `/tmp/aim_bb_*` files), `redact_secrets()` (`AIza*`, `sk-*`, `xai-*`, `ghp_*`, `Bearer`, `--value`, `x-goog-api-key`, PEM private keys) prior to writing `archive/history/*.md` and `history.db*`, and cross-platform `harden_sensitive_path()` (`0700`/`0600` POSIX + Windows `icacls /inheritance:r` user-only NTFS ACLs) across `blackbox.key`, `.raw_jsonl_blackbox/`, `history.db*`, and `archive/history/`.
  - Moved Gemini REST API keys in `reasoning_utils.execute_google()` to the `x-goog-api-key` header (zero `?key=` URL query strings) with credential-scrubbed exceptions, added `./aim vault export-key` + Windows `icacls`-aware `vault_doctor()`, auto-synced re-sealed blobs before `recall`/`audit`, and switched `history_fts` deletes to `rowid` + FTS5 `MATCH` (`tests/test_issue_197_vault_security_and_resolvers.py`).
- **`#198` Shipped (`67f2b697`, GHA Ubuntu+Windows smoke `53101435145` + `gitleaks` `53101435124` green, `174 passed, 1 skipped`, `#198` CLOSED):**
  - Scoped `joshua_os/handoff/adapters/agy.py` (`AgyAdapter`) and `blackbox_cron.py` strictly to the active workspace `cwd` via `<agy_root>/conversation_summaries.db` (`workspace_uris`) and transcript workspace markers (including `<cwd>/workspace/issue-*` worktrees), deleted dead `joshua_os/handoff/embed_store.py` + `handoff.paths.wiki_root`/`memory_db_dir`, updated `SCRIPT_MAP.md`, and re-baked `default_lance`.
  - Replaced `O_NONBLOCK` stdin truncation in `aim_router.py` with bounded full-pipe draining (`>64KB` payloads) + child `timeout=5` (`AIM_HOOK_TIMEOUT`), upgraded `cognitive_mantra.py` to parse `.jsonl` transcripts with a 128-session LRU state map (`joshua_os/hooks/.state/` added to `.gitignore`), and updated `aim_cli.ensure_hooks_mapped()` to heal dead `VENV_PYTHON` paths (`tests/test_issue_198_handoff_scope_and_hooks.py`).

## [2027-01-01] ingest | Epic `#201` Phase 2 Shipped (`#195`, `#196`, `#155`, `#157` CLOSED): Pre-Mutation Offline Index Guard, Per-Project MCP `CONFIG.json`, `<100ms` Search Latency & `default_lance` Refresh

- **`#195` & `#157` Shipped (`dec56a78`, GHA Ubuntu+Windows smoke + `gitleaks` green, `#195` & `#157` CLOSED):**
  - `bootstrap_brain.py`: Added `_abort_before_mutation_on_missing_vectors()` prior to `backend.upsert_fragments()` across both full foundation and `--dir` paths (plus `file_zero_skipped` guard in `index_file()`) so offline or transient mid-run embedding outages exit `1` without deleting pre-existing edited chunks or printing `[SUCCESS]`.
  - Recorded `"embed_model"` (`provider:model`) and `"embed_dim": 768` in fragment `metadata` JSON, keyed `_load_existing_vector_map()` strictly on `(session_id, sha256, embed_model)`, blocked cross-model vector mixing unless `./aim index --reembed` (`--rebuild`) is passed (`Closes #157`), and exposed `--reembed` in `aim_cli.py` and `AIM_CLI_TOOLS.md`.
  - Added read-only, mtime-cached `config_utils.load_models_config_for_db(db_path)` (supporting `AIM_MEMORY_DB` parent walks without triggering `[PORTABILITY]` config rewrites) and threaded explicit `models_config` from `retriever.perform_search_internal()` into `forensic_utils.get_embedding()` (`tests/test_issue_195_index_abort_and_project_config.py`).
- **`#196` & `#155` Shipped (`7e2ef96b`, `#196` & `#155` CLOSED):**
  - **Sub-100ms Warm MCP Search & Cold-Start Cure:** Lazy-imported `google.genai` in `forensic_utils.py` via PEP 562 `__getattr__` (`-2.2s` CLI cold start), cached `VectorBackend` + `_versions/`-validated `LanceTable` handles and mounted `.parquet` `memory://` tables by `(path, st_mtime_ns, st_size)` in `lance_backend.py` (`Closes #155`), reduced over-fetching, and refactored `retriever.expand_sandwich_context()` to pre-slice top candidates into a single batched projected query per source.
  - **RAG, Provenance & DataJack Correctness:** Added pure-vector fallback (`query_type="vector"`) when `fts_query` is empty (`"what is this?"`, `"C#"`, `"#1"`), mapped Tantivy BM25 `_score` and vector `_distance` similarity, ordered sandwich expansion by contiguous `metadata.chunk` indices (preserving `res["content"]` on misses), routed all `lance_backend.py` output to `sys.stderr`, replaced Windows `msvcrt.LK_LOCK` with a 60s `LK_NBLCK` backoff loop, fixed `mcp_lancedb._count_lance_rows()` (`Chunks: N`) and `_get_db_freshness()` (watching indexed docs while ignoring `.lance.lock` and unindexed `HANDOFF.md`), added 768-dim Parquet schema validation on `jack-in`, exact-match guard on `unplug` (`--prefix` opt-in), and fail-closed `aim_bake.py` embedding-drop aborts, moved `artifacts/AUDIT_ROADMAP_2026-11-26.md` to `artifacts/ROADMAP_2026-11-26.md`, re-baked compact `65`-fragment `joshua_os/assets/default_lance` with sync test in `tests/test_docs_sync.py`, and synced `~/.aim/engine` (`tests/test_issue_196_rag_latency_and_correctness.py`).

## [2026-12-31] ingest | Deep `v1.9.0` Project Audit, 4-Phase Epic `#201` (`#192`–`#200`), & Phase 1 Remediation Shipped (`#192`, `#193`, `#194`, `#151`)

- **Full-Tree `v1.9.0` Engineering Audit & 4-Phase Backlog (`Epic #201`, `#192`–`#200` on Project `#7`):**
  - Conducted a source-verified review across all 53 Python modules (`13,419` LOC), CI workflows, packaging metadata, live retrieval telemetry (`~/.aim/mcp_calls.jsonl` showing `1,962 ms` median MCP query latency), LanceDB tables, and manuals. Identified 28 defects (`6 Critical`, `12 High`, `10 Medium/Low`) and structured them into **4 sequential phases under Epic `#201`**, with every phase mandated to close via `/aim-handoff`:
    - **Phase 1 (SHIPPED):** `#192` (supply-chain deterministic release `.zip` in `SHA256SUMS.txt` + fail-closed archive verification + atomic `cmd_update` hot-swap + pinned installer tags), `#193` (standalone-safe PyPI wheel + bundled `templates/` + pure-`pyarrow` replacement of `pandas`), `#194` & `#151` (Windows TOML `re.sub` backslash fix + `aim_engine` `source/requirements.txt` hash + non-clobbering MCP key merge + `0600` dotfile/symlink preservation).
    - **Phase 2 (NEXT):** `#195` (abort offline `aim index` *before* `upsert_fragments()` deletes edited chunks + load active project's `<workspace>/joshua_os/.aim_core/CONFIG.json` in shared MCP engine + `embed_model` cache key closing `#157`) and `#196` (cut `~2.0s` MCP latency under `<100ms` via batched sandwich expansion, cached `VectorBackend`/Parquet `memory://` tables closing `#155`, and lazy `google.genai` import; fix empty-FTS hybrid `ValueError`, `_score` mapping, `#187` `Chunks: N` provenance, `stderr` logging, DataJack validation, and refresh `default_lance`).
    - **Phase 3 (Unblocks `#186`):** `#197` (secret redaction + `0600`/NTFS `icacls` on `history.db`, `archive/history/*.md`, and `blackbox.key`; dedicated `~/.grok/sessions` & `~/.codex/sessions` blackbox resolvers + missing `else:` fix; `session_id` path/glob sanitization; Gemini REST `x-goog-api-key` header) and `#198` (workspace-scoped `AgyAdapter` in `handoff-vnext`, dead `embed_store.py` removal, `aim_router.py` `>64KB` stdin & `.jsonl` `cognitive_mantra.py` fixes).
    - **Phase 4:** `#199` (`aim init --uninstall` routing, `aim_config.py` `KeyError`/`deepcopy`/`Ctrl+C` fixes closing `#152`, shell alias quoting, `cmd_push` `pyproject.toml`/docs sync, `cmd_prune_remote --limit 1000`, `cmd_promote` branch/archive safety, `aim_doctor --fix --strict` ordering) and `#200` (`ruff` + `pip-audit` + Python `3.10`/`3.12` CI matrix + `gitleaks` `fix/*` trigger + remaining timeout/logging sweep + `RELEASE.md` / `TOOLS.md` / `HANDOFF.md` / manual reconciliation).
- **Phase 1 Shipped (`30679ed6`, `56904d62`, `627b70e9`, `9760eb1a`; `152 passed, 1 skipped`, `0` warnings; `#192`, `#193`, `#194`, `#151` CLOSED):**
  - `#194` & `#151` (`30679ed6`): Fixed `register_mcp._upsert_toml_mcp_section()` using `_TOML_SECTION_RE.sub(lambda _: new_block, ...)` so Windows `\\` paths survive repeated `--force` syncs; merged MCP keys preserving user `env`, `timeout`, `enabled`, and TOML subtables while preserving corrupt TOML untouched; fixed `aim_engine.install_engine()` to hash `source/requirements.txt` instead of `dest_os/requirements.txt`; preserved `0600` file modes, dotfile symlinks, non-destructive Antigravity `context.fileName`, and `--home` isolation (`tests/test_issue_194_engine_mcp_hardening.py`).
  - `#193` (`56904d62`): Replaced `pandas` with `pyarrow` in `EntityIntersectionReranker` and projected-column `get_aggregated_knowledge_map()` (`-65.5 MiB` runtime footprint, zero `pandas` imports, Python `3.10` compatibility restored), declared `pyarrow>=14.0.0`, moved `pytest`/`build`/`wheel`/`tomli` into `joshua_os/requirements-dev.txt`, bundled `templates/default_AGENTS.md` and `templates/BOOTSTRAP.md` into the PyPI wheel, made `config_utils`/`aim_cli`/`aim_init`/`aim_doctor`/`lance_backend`/`retriever` `site-packages`-aware with `importlib.metadata` version fallback, removed import-time `os.makedirs` in `handoff_pulse_generator.py`, and added a real PEP 517 `build_wheel` + `site-packages` subprocess execution test (`tests/test_issue_193_packaging_and_pyarrow.py`).
  - `#192` (`627b70e9`, `9760eb1a`): Updated `.github/workflows/release.yml` to build deterministic `release-assets/aim-joshua-<tag>.zip` via `git archive` (kept separate from PyPI `dist/`), include `.zip` in `SHA256SUMS.txt`, run clean-venv wheel smoke + full `pytest` prior to PyPI publish, and upload GitHub Release assets idempotently; hardened `cmd_update` to prefer published release `.zip` assets, fail closed when `SHA256SUMS.txt` is missing or omits the archive digest (unless `--allow-unverified` / `--allow-main`), reject non-tag `--ref` without `--allow-main`, and execute an atomic staged `.prev` hot-swap with automatic rollback and POSIX `0755` restoration; pinned `bootstrap_install.py` and `install*.sh`/`install*.ps1` clones to latest release tags (`AIM_INSTALL_REF`, `AIM_ALLOW_MAIN=1`) (`tests/test_issue_192_supply_chain_and_atomic_update.py`); synced `~/.aim/engine` and pruned all temporary `archive-fix/*` branches.

## [2026-12-31] ingest | `v1.9.0` PyPI Release, Security/Reliability Hardening (`#144`, `#148`, `#149`) & Apache-2.0 Migration (`#189`–`#191`)

- **Security & Reliability Hardening (`#144`, `#148`, `#149` CLOSED):**
  - `#144` (`f1a83b13`): `cmd_update` / `_resolve_remote_update_target()` now fails closed (`rc=1`) when GitHub `releases/latest` lookup fails or omits `tag_name` instead of silently falling back to `refs/heads/main.zip`; added explicit `--allow-main` opt-in and `_verify_release_archive_sha256()` checking published `SHA256SUMS.txt` manifests when available (`tests/test_issue_144_fail_closed_update.py`).
  - `#148` (`611d1b9c`): Added `joshua_os/.aim_core/aim_logging.py` (`~/.aim/logs/aim.log`, rotating handler, `AIM_LOG_PATH` test isolation in `tests/conftest.py`, `AIM_DEBUG=1` tracebacks), replaced silent `except: pass` sites across all 7 critical-path modules (`mcp_lancedb.py`, `bootstrap_brain.py`, `aim_cli.py`, `aim_engine.py`, `register_mcp.py`, `retriever.py`, `lance_backend.py`) with graceful fallback import in `aim_cli.py` for partial-upgrade resilience (`tests/test_issue_148_structured_logging.py`).
  - `#149` (`1d8f5c7b`): Added `joshua_os/.aim_core/process_utils.py` (`run_cmd()` with per-command default timeouts: `git` 120s, `gh` 60s, `pip`/`uv` 900s, interactive `aim_config.py` exempt) and migrated all `subprocess.run` sites in `aim_cli.py`, `aim_projects.py`, and `aim_batch_merge.py` (`tests/test_issue_149_subprocess_timeouts.py`).
- **Apache-2.0 Brand Protection & `v1.9.0` PyPI Release (`#189`, `#190`, `#191` CLOSED):**
  - `#189` (`34d4b38c`): Relicensed forward from MIT to **Apache-2.0** with canonical `NOTICE` (Section 6 trademark boundaries); coordinated fleet-wide Apache-2.0 + `NOTICE` migration (`20/20` eligible active public repos; `aim-google` intentionally kept on `MIT`).
  - `#190` (`41166873`): Added canonical `Built by One Person — Not a SaaS` (`Own your stack. Don’t rent a seat.`) + Buy Me a Coffee / `AIM-Connect` README banner (`<!-- AIM_COFFEE_START --> ... <!-- AIM_COFFEE_END -->`) and rolled out across `19/19` active repos.
  - `#191` (`532961b6`): Switched `pyproject.toml` to PEP 639 `license = "Apache-2.0"` + `license-files = ["LICENSE", "NOTICE"]`, added `SHA256SUMS.txt` generation in `.github/workflows/release.yml`, bumped `VERSION`/`joshua_os/VERSION`/`pyproject.toml`/`CHANGELOG.md`/`joshua_os_docs/` to `v1.9.0`, added `test_apache2_license_and_notice_metadata()` (`140 passed, 1 skipped`, `0` warnings; dual-OS smoke `53071293175` + `gitleaks` `53071293148` green).
  - **Published `aim-joshua==1.9.0` live to PyPI** (`Release` `53071326062` Trusted Publishing) & GitHub Release `v1.9.0` (wheel + sdist + `SHA256SUMS.txt`); verified clean-venv `pip install --no-cache-dir aim-joshua==1.9.0` (`License-Expression: Apache-2.0`, `LICENSE` + `NOTICE` in `.dist-info/licenses/`); synced `~/.aim/engine` to `v1.9.0`.
- **Cross-Repo Operational Notes:** `aim-ecosystem` now runs its own dedicated A-Mail agent (`aim-ecosystem` tmux `[ONLINE]`); route all future `aim-ecosystem` README/catalog updates via `amail send --to aim-ecosystem` instead of editing `~/aim-ecosystem` directly. Updated `memory-wiki/index.md` and `memory-wiki/pages/operations.md`.

## [2026-12-28] ingest | Fleet LanceDB Audit, 3-Phase Retrieval Roadmap & Phase 1 Shipped (`#177`, `#187`)

- **Empirical Fleet Utilization Audit:** Audited 2,750+ local harness sessions (`1,795` AGY CLI, `203` OpenCode, `547` Codex, `179` Claude Code, `33` Grok) plus `33` `memory_lance` DBs and `18` live `mcp_lancedb.py` processes. Found a sharp write-to-read imbalance (`531+` `./aim index` runs vs. `3.5%` AGY MCP / `2%` OpenCode / `0%` Codex & Claude MCP calls; heavy DBs reached `15–176 MB` across `200–2,600+` uncompacted fragment files).
- **3-Phase Retrieval & Observability Roadmap Codified (Epic `#142`, Project `#7`):**
  - **Phase 1 (SHIPPED):** `#177` (privacy-safe query telemetry + `aim stats`) + `#187` (`recall_memory` alias + freshness/staleness provenance).
  - **Phase 2 (Next):** `#186` (unify `history.db` sealed session summaries & artifacts into `search_lancedb`) + `#188` Part 1 (fragment-bloat warnings + reader-safe threshold compaction).
  - **Phase 3 (After Phase 2):** `#185` (`<50ms` lexical-first opt-in prompt-submit `./aim recall-hook` across harnesses) + `#188` Part 2 (optional localhost Streamable-HTTP shared MCP daemon `./aim engine serve`).
- **Phase 1 Shipped (`eba889d9`, GHA `52272668432` Ubuntu+Windows + `gitleaks` `52272668373` green, `125 passed, 1 skipped`, `#177` & `#187` CLOSED):** Added `mcp_telemetry.py` (`~/.aim/mcp_calls.jsonl`, SHA-256 query hashing, 5 MB `.prev` rotation, `AIM_NO_TELEMETRY=1`, fail-silent), wired MCP (`via=mcp`) + CLI (`via=cli`) logging and `./aim stats [--days N] [--project <name>] [--json]`, added `recall_memory` alias + `DB: ... | Chunks: N | Indexed: <age>` + stale-doc `[NOTE]` in `mcp_lancedb.py`, updated `pyproject.toml` + `joshua_os_docs/` (`SCRIPT_MAP.md`, `AIM_CLI_TOOLS.md`, `HYBRID_SEARCH.md`), isolated `AIM_TELEMETRY_PATH` in `tests/conftest.py`, synced `~/.aim/engine`, and updated `memory-wiki/pages/architecture.md` & `index.md`.

## [2026-12-22] ingest | Pass 17 `A+` Restored, Epic `#181` & `#183` Closed, `aim-wiki` Consolidated

- **Pass 16 → Pass 17 `A+` Certification (`0` open findings, `aim-auditor` `thr_a406fe8502e9`):**
  - `JOSH-042` (`a9e50b78`, `d11befc5`): Redacted Windows host paths and private vessel tokens from `HANDOFF.md` & `memory-wiki/log.md`, re-indexed `224` chunks, and hardened `tests/test_v1_1_2_remediation.py` case-insensitively across all tracked files.
  - `JOSH-043` / `#183` CLOSED (`d11befc5`, `18302bb9`, GHA `51196914868` Ubuntu+Windows + `gitleaks` `51196914928` green): `aim.cmd` adds `chcp 65001 >nul` and sets `NODE_OPTIONS`/`PYTHONUTF8=1`/`PYTHONIOENCODING=utf-8` *after* `(goto) 2>nul &` (preserving `#135` `uninstall --yes` self-delete safety); `aim.ps1` sets UTF-8 env; `aim_cli.py` + `retriever.py` enforce `_ensure_utf8_stdio()`; `test_issue_183_windows_launcher.py` verified live on `windows-latest`; `test_aplus.py` `_aim()` updated to UTF-8 decode.
  - `JOSH-044` CLOSED: Migrated remaining downstream cron alert script to `amail send`, aligned 3 vertical `AGENTS.md` files to `§8c`, and scrubbed hardcoded host path / raw tmux from `aim-coagents` `lead-analyst` blueprint. Epic `#181` officially CLOSED & Done on Project `#7`.
- **Ecosystem Housekeeping:** Verified zero unique commits/blobs in `aim-wiki.git` and `aim-wiki.wiki.git`, repointed 17 links in `aim-knowledge` (`89bff25`), consolidated `aim-knowledge` to single default `main` branch, updated `aim-ecosystem` (`6955945`), and deleted `BrianV1981/aim-wiki`.

## [2026-11-28] ingest | Windows 11 Deepseek Host Verified on Shared MCP Engine

- Verified the Windows 11 deepseek-harness host: Antigravity (`~/.gemini/config/mcp_config.json`), Codex (`~/.codex/config.toml`), Claude (`~/.claude.json`), and OpenCode (`~/.config/opencode/opencode.json`) all register `search_lancedb` against the shared engine `%USERPROFILE%\.aim\engine` (`v1.2.1`).
- The legacy Windows engine entry survives only in `.gemini/config/mcp_config.json.pre-aim.bak`; legacy workspace entries remain only in Antigravity `trustedWorkspaces` (workspace trust, not MCP registration).
- No config changes required; restart the harnesses and confirm per-project `DB:` provenance. Per-project CLI parity still needs `.\aim.cmd update`.
- A-Mail fleet-update approach discussed; no messages dispatched (operator approval required).

## [2026-11-28] ingest | Side Project `flow-creator` Spun Up, Moved Out & Handed Off

- Built a local side project `flow-creator` (Google Flow image automation for Episode #07 Part 1C) during this session; mapped the Flow hierarchy/controls/downloads and validated x4 + 4K generation.
- Moved it out of the kernel workspace to `~/aim-agents/flow-creator`, with its own `HANDOFF.md` and `memory-wiki/`; `aim-joshua/workspace/` left empty and `main` clean.
- Side-project blocker (not kernel): Flow returned `Failed — unusual activity`; generation paused for cooldown. Do not recreate this project under `aim-joshua/workspace/`.

## [2026-11-28] ingest | Epic `#142` P0s: Zero-Vector Guard (`#156`) + Doctor Embedding Probe (`#173`)

- `#156` (`2aac1673`, dual-OS smoke + gitleaks green, `99/99` pytest): `bootstrap_brain.index_file()` now skips any chunk whose embedding is missing/all-zero instead of persisting `[0.0]*768`; `bootstrap_foundation()` counts skips, prints a loud `[ERROR]`, and exits `1` unless the operator passes the new `./aim index --allow-lexical-only` opt-in (FTS-only). `seed_default_lance` remains the only intentional lexical-only build. Storage-layer `_normalize_fragments` still requires a 768-dim vector; session-history `add_fragments` is untouched.
- `#173` (`2aac1673`): `aim_doctor.py` gained `probe_embedding_provider()` (resolves `CONFIG.json` models without mutating it, probes local Ollama / OpenAI-compatible endpoints for latency + dimension + non-zero vector, Google reported as configured), `--fix` (repairs stale venv shebangs via `repair_venv_shebangs()` + creates the A-Mail mailbox dir), and `--strict` (`_compute_exit_code()` promotes warnings to `rc=1`). `aim_cli.py` forwards `--fix/--strict/--timeout` and `--allow-lexical-only`.
- New regression suite `tests/test_issue_156_173.py` (9 tests). Lesson: offline `aim index` is now fail-closed by design; use `--allow-lexical-only` only when lexical retrieval is acceptable.

## [2026-11-28] ingest | Epic `#181` Scoped Migrations Closed & E2E Handoff

- All three scoped A-Mail migrations landed and CLOSED: `aim-connect#319` (`d84638e`: WS `submit` now routes through `amail --driver tmux` with exact `=session:` anchoring, Enter-only/zero Escape, and `/api/swarm/activity` reads the A-Mail Maildir preserving the dispatches JSON schema; `160/160` pytest), `aim-office#33` (`3b2e7d1`: courier/dispatch UI relabeled A-Mail and swarm feed normalized; `22/22` Vitest + `3/3` pytest), `aim-google#21` (PR `#22` / `dcb48fd`: README ecosystem footer now points at `aim-mailbox`/A-Mail with zero legacy comms refs; `test`/`windows`/`darwin-cgo-build`/`worker` CI green; WIP `docs/ecosystem-aim-codex` Go changes preserved untouched).
- Shared MCP engine synced `v1.1.4 -> v1.2.1` via `./aim engine sync` (re-registered `search_lancedb` for agy/grok/codex/opencode/claude).
- New-thread 1-hop E2E completion report sent to `aim-auditor` (`thr_8833d4ec85eb`, msg `20261128T053019185008Z_91618f1a`); original dispatch envelope `20261126T191106962226Z_6df65e40` ACKed (`state=done`). `#181` remains open only for auditor sign-off; private/live-vertical follow-ups still to be filed as tickets.

## [2026-11-28] ingest | A-Mail Fleet Sweep, Auditor E2E Handoff & OpenCode Skill UX
- `#181` kernel `v1.2.1` (`e0dc4bff`; `90/90`; Ubuntu+Windows CI green); `aim-mailbox#19` `8f78f91` (`v0.3.0`), `aim-skill-library#35` `043d462` (PR `#36`), `aim-coagents#20` `ed5a892` (§6/§7 DNA preserved). Public docs: `aim-ecosystem` `13d7a89`, `aim-browser` `fa305b3`, `aim-flight-recorder` `8821507`, `aim-calc-skill` `03a83b8`, `aim-cron-dashboard` `db91854`, `aim-memory` `08890e9`, `aim-calendar` `95afe80`, `aim-office` `8e6b8ee`; `aim-connect` local `AGENTS.md` §8c (gitignored).
- 6 specialist desks registered in both mailboxes (24 agents each). Scoped migrations open: `aim-connect#319` (raw tmux dispatch + chalkboard feed), `aim-office#33` (UI labels), `aim-google#21` (README). Private/live verticals deferred; DND-protected live vertical untouched.
- A-Mail status reply delivered to `aim-auditor` (msg `20261126T235452091509Z_193ce16b`, thread `thr_ddeac96cc76d`, hop `1/1`); E2E may start on the landed surface, open items not certified. No separate manifest envelope arrived; the dispatch file is the manifest.
- OpenCode skill UX: skills are not slash commands; `opencode debug skill` lists IDs; invoke via `@<id>`/natural language or a custom command wrapper. `handoff_pulse_generator.py` is the `./aim handoff` pulse CLI, not the `aim-handoff` skill.
- Shared engine remains `v1.1.4` while the project is `v1.2.1`; run `./aim engine sync`. `./aim index` deferred (embeddings offline, `#156`).

## [2026-11-26] ingest | A-Mail Standardized; `aim-communicate` Deprecated (Epic `#181`)
- Kernel shipped at `ca771035` (`v1.2.0`, `90/90`): `AGENTS.md` + `default_AGENTS.md` §8c, `FLEET_ORCHESTRATION.md` §4, README matrix/bullet, non-blocking `aim doctor` A-Mail CLI/mailbox checks, and `tests/test_issue_181_amail.py`.
- Deprecated `aim-communicate`, `tmux_send.sh`, raw `tmux send-keys`, and `aim-chalkboard`; A-Mail (`amail` / `aim-mail`, `aim-mailbox` v0.2.2) is the sole transport with `FROM`/`REPLY_TO`, `--operator-approved`, `max_hops=1`, and DND/WIP guards.
- Delegated `aim-mailbox#19` and `aim-skill-library#35`; fleet-wide public consumer docs (redacted) and private/live-vertical follow-ups remain; the DND-protected live vertical stays untouched. `./aim index` deferred until embeddings are online (`#156`) to avoid zero-vector writes.

## [2026-11-26] roadmap | v1.2 Hardening Roadmap Opened (Epic `#142`, 37 Tickets)
- Published the repository-review recommendations as 37 tracked issues under Epic `#142` on Project `#7`: 5 security, 6 reliability, 5 memory, 4 packaging, 5 CI/tests, 5 proof/positioning, 5 UX/observability, 2 sandbox/integration.
- 9 `P0`s: `#143` git-history purge (approval-gated), `#144` fail-closed updater, `#150` atomic engine swap + rollback, `#154` incremental upsert, `#156` zero-vector guard, `#159` pip/uvx packaging, `#168` LoCoMo publication, `#170` `aim demo`, `#173` doctor/embedding probe.
- No code changed in this step. All issues were added to Project `#7`; GraphQL rate limits were exhausted after item creation, so remaining status promotions stay in Backlog (`#143`/`#144` are Todo).

## [2026-11-26] ingest | Fleet Inventory Correction: `42` Project Roots (Not `21`)
- Re-measured every `joshua_os/.aim_core` install under `$HOME` (excluding `venv/`, `node_modules/`, `.git/`, `workspace/`, and `~/.aim/engine`): **`42` project roots** — `22` v1.1.3, `14` v0.8.2, `3` v1.1.4 (this repo plus two sibling workspaces), `2` v1.0.7, `1` v1.0.8; plus inactive `aim-cron-dashboard.bak`.
- The `21/21` figure was a Pass 14 rollout snapshot and is stale mainly because `aim-connect/agent_workspaces/*` session nodes multiplied. Corrected current-state claims in `HANDOFF.md` and `pages/operations.md`; historical rows remain untouched.
- Verified the `#141` shared engine (`~/.aim/engine` v1.1.4) resolves each project's own `joshua_os/memory_lance` on v0.8.2, v1.1.3, and v1.1.4 samples with zero cross-project bleed; per-project `./aim update` is still required for CLI/GitOps version parity.

## [2026-11-25] ingest | Shared Versioned MCP Engine & Fail-Closed Project Isolation (`#141`)
- Replaced last-writer-wins per-project MCP registration with one shared engine at `~/.aim/engine` (`aim_engine.py`, `VERSION`, `engine.json`, dedicated venv; downgrade guard, `CONFIG.json` exclusion, requirements-hash venv reuse).
- `mcp_lancedb.py` now resolves the DB strictly from the active workspace and fails closed with `[NO PROJECT MEMORY DB]` instead of borrowing the engine's own/another project's `memory_lance`; removed the #118 Rule 3 fallback and made umbrella scans explicit (`AIM_UMBRELLA_SCAN=1`). Added `AIM_MEMORY_DB` override and `DB: <path>` provenance in results.
- `register_mcp.py` registers the shared engine across all six harnesses and writes `~/.aim/engine/registration.json`; installers, `./aim update`, `./aim doctor`, the TUI MCP menu, and new `./aim engine status|sync` are wired to it.
- TDD: `tests/test_shared_engine.py` + updated `tests/test_mcp_lancedb.py` + `tests/conftest.py` engine isolation; 85/85 pytest green locally (`-W error::DeprecationWarning`).

## [2026-08-11] ingest | Initial Bootstrap & Legacy Purge
- Bootstrapped the memory wiki structure.
- Ingested architectural changes regarding the removal of legacy CLI vessels and the transition to the JIT `aim-memory-wiki` workflow.
- Documented GitOps worktree execution models and new clean installation pathways.

## [2026-08-11] ingest | GitHub Projects CLI Integration
- Ingested Issue #21 context regarding the new `aim projects` Kanban CLI wrapper.
- Created `pages/projects.md` detailing the agent board protocol and required OAuth scopes.

## [2026-08-11] ingest | Handoffs, GitOps, and Retrieval Protocols
- Documented the transition from "Reincarnation" to "Handoff", including the mandatory vessel-specific Blackbox vault session sealing (`aim agy-blackbox`).
- Enforced the GitOps worktree workflow inside the `aim-memory-wiki` skill.
- Documented the Base + Override architecture of the `aim-skill-library`.
- Documented the explicit `python3 joshua_os/.aim_core/aim_cli.py search` command requirement for RAG retrieval to avoid bash alias confusion.
- Created `pages/handoff-and-retrieval.md` and updated `pages/architecture.md` and `pages/active-memory-protocol.md`.

## [2026-08-12] ingest | Docs Synchronization & Operator Guide
- Synced `joshua_os_docs/` to perfectly reflect the `memory-wiki/` ground truth (Issue #26). Abolished the legacy `REINCARNATE_PROTOCOL.md` and replaced it with `HANDOFF_PROTOCOL.md`.
- Formally injected `aim projects` and `aim agy-blackbox` into the `AIM_CLI_TOOLS.md` cartidge documentation.
- Extracted the human-facing "Operator Guide" away from the OS protocols into the external GitHub Wiki.
- Appended a strict `aim-memory-wiki` prerequisite to the `aim-handoff` skill in the `aim-skill-library`.

## [2026-08-12] ingest | Blackbox Vault Forensic Protocol
- Created `BLACKBOX_VAULT.md` in `joshua_os_docs/` to formally document the Vault as an Operator-locked, anti-tampering forensic archive (Issue #28).
- Synced the documentation into `memory-wiki/pages/blackbox-vault.md` to establish the intent that agents cannot edit their own history to cover up mistakes.

## [2026-08-12] ingest | Audit #3 Polish Sprint Resolution
- Resolved issues #49-54 for the Audit #3 Polish Sprint.
- `aim search` upgraded to provide human-readable text by default, with `--json` for machine dumps.
- CI pipeline deepened to test `aim doctor`, `aim map`, and `aim search`.
- `aim vault doctor` implemented for diagnosing Blackbox file-key backups.
- CLI Parser strictness increased: removed silent search fallbacks and purged legacy `--context` parameters.
- `CONTRIBUTING.md` formalized to mandate the 3-step GitOps workflow (`aim bug` -> `aim fix` -> `aim promote`).
- Discovered and logged bug (#57) for `aim_batch_merge.py` hardcoding `main` instead of using dynamic branch resolution.

## [2026-08-12] ingest | Final Audit #3 Polish & Testing CI/CD
- Fixed the hardcoded branch parsing in `aim_batch_merge.py` via dynamic `git branch --list` checks (Issue #57).
- Wired the `aim vault doctor` explicitly under the `aim vault` parser (Issue #59).
- Abstracted the `SOURCE.md` Runtime to strictly `CLI-agnostic` (Issue #60).
- Purged stale `wiki_tools` imports causing ModuleNotFound errors in core files (Issue #61).
- Discovered and documented architectural bug: `aim_push.sh` strictly relies on `git add -u`, explicitly ignoring newly created untracked files unless manually staged prior.
- Built a localized robust `pytest` harness containing E2E simulated git repository mocking to validate `aim promote` dynamically without disrupting the Operator's host system (Issues #63-64).
- Hardened CI environment using the `gitleaks` GitHub action for rigid secrets scanning (Issue #65).
- Created a new wiki page `pages/ci-testing.md` to catalog the test scaffolding.

## [2026-08-12] ingest | Audit 6 to 8: A+ Sprint, Offline CI, and Orchestrator Freeze
- Ingested Audit Pass 6, Pass 7, and Pass 8 (A+ Sprint) findings.
- Documented architectural CI blindspots: Infrastructure variations (like the Semantic Engine being offline in GHA) can break parsers if text warnings (`[NOTICE]`) precede JSON array outputs on standard output.
- Documented the strict A+ Acceptance Bar: no process theater ("A+ / incredibly robust" claims), 100% path coverage via testing (hermetic vault decrypts, exact CLI behavior), and zero closures on red CI.
- Documented the `FREEZE` Orchestrator Override protocol: If the orchestrator (`grok-audit`) takes over the tree to fix CI, the active agent must immediately stay idle and NOT push, promote, or edit.
- Added `pages/audit-protocol.md` to detail the A+ and override mechanics.
- Updated `pages/ci-testing.md` with offline/hermetic test warnings.

## [2026-08-26] ingest | TUI Cockpit Overhaul & Reincarnation Purge
- Formally deleted the `reincarnation/` sub-package and `aim_reincarnate.py` script. The "Reincarnation" mechanic is entirely obsolete, fully replaced by the `aim-handoff` skill.
- Overhauled the Interactive TUI Cockpit (`aim_config.py`), stripping all abandoned legacy hooks (e.g. Subconscious Daemon, Cognitive Mantras).
- Removed brittle markdown regex parsers from the TUI. The TUI is now strictly scoped to managing API Keys, LLM Cognitive Tiers, the Secret Vault, and the MCP Server.
- Synced `joshua_os_docs/` to reflect these changes. Updated `pages/architecture.md`.

## [2026-08-26] ingest | LanceDB MCP Server Migration
- Migrated LanceDB semantic search from a shell execution (`aim_cli.py search`) to a native Python MCP Server (`mcp_lancedb.py`).
- Updated the system to register `search_lancedb` as an internal agent tool.
- Implemented a dynamic workspace handshake: the MCP server reads `params.workspaceFolders[0].uri` from the client's initialize payload to dynamically locate `memory_lance/`.
- Updated `install.sh` and `install-agent.sh` to automatically write the server definition to the Operator's global `~/.gemini/config/mcp_config.json`.
- Updated `HYBRID_SEARCH.md` and `handoff-and-retrieval.md` to reflect the new tool-calling architecture over legacy shell commands.
- **Addendum**: Established the "Two-Tier Protocol" for retrieval in AGENTS.md, defining MCP as the primary pathway and `aim_cli.py search` as the strict fallback to maintain J.O.S.H.U.A.'s CLI-agnostic mandate.

## [2026-08-27] ingest | Architecture Sync for Two-Tier Protocol
- Ingested the Two-Tier Protocol (MCP + Fallback) architectural strategy into `pages/architecture.md`.
- Verified that the "CLI-Agnostic" foundational mandate is firmly defended in the wiki's core logic.

## [2026-08-28] ingest | Configuration Drift, Testing, and Ingestion Blindspot Fixes
- Implemented automated `pytest` coverage for the new MCP Server (`mcp_lancedb.py`) and the ingestion engine (`bootstrap_brain.py`) to fulfill TDD mandates.
- Fixed a major ingestion blindspot in `bootstrap_brain.py`: updated `glob.glob` to use `recursive=True` ensuring subdirectories within `memory-wiki/` and `joshua_os_docs/` are correctly indexed.
- Parameterized `bootstrap_brain.py` with an `argparse` `--dir` flag.
- Discovered and resolved a CLI router bug in `aim_cli.py` where the `aim index` command dropped its arguments. The CLI now correctly forwards the `--dir` flag to the ingestion engine.
- Documented the `aim index [--dir <path>]` command in `joshua_os_docs/AIM_CLI_TOOLS.md`.

## [2026-08-28] ingest | DHH Agentic Philosophy & OS Alignment
- Ingested the findings from the Lex Fridman Podcast #501 (David Heinemeier Hansson on Agentic Engineering).
- Documented the architectural shift towards "Outcome-Oriented Directives" (the agent defines the "how", the Operator provides the "what").
- Logged the "Elevated Operator Role" (agents handle syntax/mechanics; humans handle taste/design).
- Documented the "Plain-Text & CLI Ascendancy" mandate (Unix Philosophy) emphasizing flat files and CLI over GUIs.
- Logged the "Agentic Gatekeeper" pre-flight review protocol.
- Created `pages/dhh-agentic-philosophy.md` to formally catalog these new core OS directives and updated `index.md` to link to it.

## [2026-09-22] ingest | Integration of Direct Execution Protocol (i-have-adhd)
- Evaluated the `i-have-adhd` skill repository and identified its core conversational efficiency rules (No Preambles, Numbered Steps, Lead with Action).
- Wove these rules directly into the core `AGENTS.md` and active ecosystem blueprints (`aim-connect`, `aim-tmux-dashboard`, `aim-coagents`) rather than keeping them as an opt-in skill.
- Clarified the architectural distinction between *opt-in skills* and *innate DNA* (`AGENTS.md`).
- Updated `pages/dhh-agentic-philosophy.md` to document this new conversational mandate.

## [2026-10-19] ingest | CLI Modularization, Co-Agent Engine Update Hardening, and A+ Test Expansion (#87–#93)
- Reconciled local Git/worktree drift (#87) and purged 95 stale remote and 72 local `archive-fix/*` / `fix/issue-*` branches (#88).
- Removed deprecated `swarm` CLI routes (`cmd_swarm` and `swarm` subparser) from `aim_cli.py` (#89) and standardized `README.md` to the `<!-- AIM_ECOSYSTEM_START -->` protocol (#90).
- Hardened `cmd_update` (#92) to support `--source <path>` and `--skip-deps`, guard optional engine subdirectories (`scripts/`), and strictly preserve `.aim_core/CONFIG.json` alongside Co-Agent blueprint/wiki/artifact files.
- Modularized `aim_cli.py` (#93) by extracting vault/blackbox handlers into `cli_vault.py` and memory/cartridge/maintenance handlers into `cli_memory.py`, fixed broken `.aim_core` relative imports in `audit_tools.py`, `recall_tools.py`, and `cmd_sync`, implemented `cmd_clean`, added worktree venv fallback to `./aim`, and expanded `pytest` coverage to 25 tests.
- Verified Pass 9 Delta Audit by `aim-auditor` (#91) upgrading `AUDIT_AIM_JOSHUA.md` to **Overall Grade: A+**.
- Implemented Pure Automatic Mode (Local-First + Subfolder Fallback) in `mcp_lancedb.py` (#94) and guarded `aim_cli.py` top-level `os.execv` behind `if __name__ == "__main__":`, expanding `pytest` coverage to 27 passing tests.
- Hardened `joshua_os/install.sh` and `joshua_os/install-agent.sh` (#95) with `$HOME`/`/` safety guards, aligned `install.sh` to copy only `joshua_os/`, `AGENTS.md` (`cp -n`), and `TOOLS.md` (`cp -n`) with `git init` and AGY workspace trust registration, fixed `aim_projects.py` `item-add` JSON parsing for >200-item boards, and overhauled `README.md` with explicit `mkdir/cd`, `doctor`, and project customization onboarding instructions (`28/28` pytest passing).

## [2026-10-20] ingest | Consumer `.gitignore` Safeguard, Atomic `./aim` Replacement, and 16-Repo Fleet Rollout (`v0.7.3`)
- Added automatic `.gitignore` exoskeleton population (`joshua_os/`, `aim`, `workspace/`, `archive/`) to `joshua_os/install.sh`, `joshua_os/install-agent.sh`, and `cmd_update` (`ensure_consumer_gitignore` in `aim_cli.py`, skipping upstream `aim-joshua` via `is_upstream_engine_repo`) (#96, `29/29` pytest passing).
- Discovered and fixed an in-place bash script overwrite bug in `cmd_update`: replacing `./aim` via `shutil.copy2` mutated the open inode of the running `/bin/bash ./aim update` process, causing a syntax error when bash resumed reading at the old byte offset. Switched to atomic `os.replace(tmp_aim, dst_aim)`.
- Discovered and documented the legacy `aim-agy_os/` → `joshua_os/` migration pitfall: legacy `config_utils.py` (`find_project_root()`) walks up to `$HOME` if `~/aim-agy_os` exists unless the updated `config_utils.py` is copied into `joshua_os/.aim_core/` prior to invoking `./aim update`.
- Upgraded all 16 active ecosystem and Co-Agent repositories across `~/aim-*` and `~/aim-agents/*` to `v0.7.3` with `./aim doctor` passing across the entire fleet.
- Updated `pages/operations.md` and `pages/handoff-and-retrieval.md`.

## [2026-10-20] ingest | Windows 10/11 Launchers, Pure-Python Push, MCP Cartridge Root & Ecosystem Lore Sync (`v0.8.0`, #98–#100)
- Added native Windows 10/11 root launchers (`aim.ps1` and `aim.cmd`) alongside `./aim`, cross-platform venv Python resolution (`resolve_venv_python()` in `config_utils.py` checking `Scripts/python.exe` and `bin/python3`), and Windows drive-root loop termination (`parent == current`) in `find_project_root()` (#98).
- Replaced the external `bash aim_push.sh` subprocess in `cmd_push` (`aim_cli.py`) with pure-Python `git_push_changes()`, adding an automatic `[NOTICE]` warning on `stderr` when untracked files are skipped by `git add -u` and an opt-in `--include-untracked` (`-a`) flag (#98).
- Normalized backslash paths in `cmd_promote` (`os.path.abspath(os.getcwd()).replace("\\", "/")`) and updated `cmd_update` and `ensure_consumer_gitignore` to atomically propagate and ignore `aim.ps1` and `aim.cmd` in consumer repos (#98).
- Added `get_active_aim_root()` in `retriever.py` so `archive/cartridges` and `archive/flashrank_cache` dynamically track `lance_backend.LANCE_DB_PATH` during MCP Local-First and Umbrella Subfolder queries (#99).
- Set default `github_projects` (`owner: BrianV1981`, `number: 7`, `status_field: Status`) in `config_utils.py`, bumped `VERSION` to `0.8.0`, and expanded the `pytest` suite to `32/32` passing tests.
- Authored two architectural essays in `~/aim-knowledge/Philosophy_and_Concepts/` (*The Great Convergence: From Vessel Fragmentation to J.O.S.H.U.A.* and *J.O.S.H.U.A. vs. The Open-Source Harness Era*) and updated `AIM_ECOSYSTEM_HISTORY.md` (commit `c6b4d63`) documenting the Operator's origin story and the Forensic Blackbox Vault.
- Updated `pages/architecture.md`, `pages/operations.md`, `pages/projects.md`, and `pages/handoff-and-retrieval.md` (#100).

## [2026-10-21] ingest | Decouple Agent Memory (`memory-wiki/**` & `HANDOFF.md`) from Worktree GitOps (`v0.8.1`–`v0.8.2`, #101–#102)
- Decoupled Agent Memory state (`memory-wiki/**` and `HANDOFF.md`) from application code worktree GitOps in `AGENTS.md` (§6, §8, §9), `joshua_os/joshua_os_docs/PERSISTENT_WIKI.md`, and `joshua_os/joshua_os_docs/HANDOFF_PROTOCOL.md` (#101).
- Configured `/aim-memory-wiki` across `aim-skill-library` (`skills/` and `vessels/agy/skills/`, commit `08511ae`) as a fast (~15s), autonomous mid-session "Save Game" checkpoint that commits and pushes `memory-wiki/` directly to `origin/main` (`git add memory-wiki/` + `git pull --rebase --autostash origin main` + `git push origin main`) with zero issues, zero worktrees, and zero confirmation prompts.
- Added Step 1 **Idempotent Auto-Wiki Delta Check** and single atomic direct-to-`main` push (`git add memory-wiki/ HANDOFF.md`) to `/aim-handoff` across all vessels (`skills/`, `agy`, `grok`, `codex`, `opencode`).
- Fixed `bootstrap_brain.py` (`foundation_targets`) to index `os.path.join(PROJECT_ROOT, "memory-wiki", "**", "*.md")` with file deduplication, and expanded `pytest` coverage to `33/33` passing tests.
- Aligned all remaining repository and wiki documentation (`COGNITIVE_ARCHITECTURE.md`, `GAMEPLAN_SOP.md`, `GITOPS_DEPLOYMENT.md`, `AIM_CLI_TOOLS.md`, `AGENTS_AMENDMENT_PROTOCOL.md`, `README.md`, `CONTRIBUTING.md`, `pages/active-memory-protocol.md`, `pages/operations.md`, and `pages/architecture.md`) with the direct-to-`main` memory state exemption and `/aim-handoff` Auto-Wiki Delta architecture (`v0.8.2`, #102, commit `cc9d13c0`).
- Executed a 4-wave surgical modernization of 22 `AGENTS.md` files across the active ecosystem (`aim-joshua`, `aim-coagents` blueprints, and active `~/aim-*` / `~/aim-agents/*` specialists), removing the stray `~/AGENTS.md` stub, standardizing Operator Name (`Brian Vasquez (@BrianV1981)`), purging legacy `/reincarnate`/`_ingest/`/`aim-agy_os` directives, and preserving 100% of custom domain sections using `git commit --only` for zero working-tree interference.
- Resolved #103 (`v0.8.3`, commit `4f950fbd`): eliminated the 7-line `AGENTS.md` stub overwrite in `aim_init.py` (`provision_agents_md` + `joshua_os/.aim_core/templates/default_AGENTS.md`), aligned `BOOTSTRAP.md` with the `v0.8.3` `AGENTS.md` schema, added optional persona argument (`$1`) resolution from `aim-coagents` to `install-agent.sh`, standardized all 4 `install*.sh` scripts (`install.sh`, `install-agent.sh`, `install-clean.sh`, `install-core.sh`), and expanded `pytest` coverage to `34/34` passing tests.
- Resolved #104 (`v0.8.4`, commit `9a5b5cef` & `aim-coagents` commit `d5f52a6`): added the 3-option installation comparison table and Turn-1 / `./aim init` personalization guide to `README.md`, rebuilt `joshua_os/assets/default_lance/` from scratch in a single compact transaction (`364 KB`, `58` fragments containing `v0.8.4` `AGENTS.md` and `joshua_os_docs/`), fixed `VectorBackend.__init__` in `lance_backend.py` to dynamically evaluate `LANCE_DB_PATH` when `path=None`, deduplicated `install-clean.sh` to delegate to `install.sh`, and updated `aim-coagents` (`README.md`, `SKILL.md`, `personas/README.md`) to point to `aim-joshua/main/joshua_os/install-agent.sh`.

## [2026-10-22] ingest | Ollama Fast-Fail Timeout & Audit Artifact Indexing (#105)
- Resolved #105 (`4c39858c`, `35/35` `pytest` passing in `14.87s`): changed local Ollama (`127.0.0.1:11434`) `timeout=15` to `timeout=(0.5, 15)` in `forensic_utils.py` and added `os.path.join(PROJECT_ROOT, "artifacts", "AUDIT_*.md")` to `foundation_targets` in `bootstrap_brain.py`.

## [2026-10-24] ingest | Onboarding `.gitignore` Fix (#107) & Host Path / Branch Hygiene (#108, `v0.8.6`)
- Resolved #107 (`v0.8.5`, commit `2c5d4bc4`): fixed `f.read().splitlines()` on pre-existing `.gitignore` files in `aim_init.py` with regression coverage in `tests/test_cli.py`.
- Resolved #108 (`v0.8.6`, commit `71a0b086`): removed hardcoded host-path comments from `agy_workspace_trust.py` and `spawn_sandbox.py`, added `test_no_hardcoded_host_paths_in_engine_code` (`37/37` `pytest` passing), sanitized host paths and private client references in `HANDOFF.md` and `memory-wiki/` while preserving all architectural wiki pages and `joshua_os/assets/default_lance/`, and pruned stale remote branches on `origin`.

## [2026-10-28] ingest | Fleet Blackbox Restoration, `/aim-sessions` Project Notebook & Ephemeral Pipeline Cleanup (`#110`, `v0.8.7`)
- Resolved `aim-joshua` `#110` (`v0.8.7`, `2da8423a`, `39/39` Pytest passing):
  - Fixed `blackbox_vault.py` (`get_candidate_keys()` + `audit_vault()`) to try both OS `keyring` and `~/.aim/blackbox.key` (prioritizing `manifest.jsonl` `key_source`), restoring `100%` decryption across all encrypted `.enc` blobs (`0` failures).
  - Added `index_session_to_history()` and `sync_vault_to_history()` in `blackbox_vault.py` and upgraded `cmd_sessions` / `cmd_search_sessions` in `cli_memory.py` so every sealed session is automatically rendered to `joshua_os/archive/history/<date>_<sid>.md` and indexed into `joshua_os/archive/history.db` (`history` + `history_fts` FTS5 tables) with unlimited retention (`4,000+` sessions).
  - Fixed `tests/test_aplus.py::test_vault_hermetic_decrypt` to use `tmp_path` instead of `os.getcwd()`, and added `cleanup_ephemeral_agy_sessions()` (`--project ephemeral-internal`) in `reasoning_utils.py`.
- Upgraded active consumer repositories to `v0.8.7` and backfilled `joshua_os/archive/history.db` across the fleet.

## [2026-10-28] ingest | Spoken Summary (`🔊`) Mandate & Fleet Neural TTS Rollout (`#111`–`#112`, `v0.8.8`–`v0.8.9`)
- Resolved `aim-joshua` `#111` (`v0.8.8`, `65d2d4ad`) and `#112` (`v0.8.9`, `23e4f752`, `39/39` Pytest passing):
  - Codified and expanded the **Spoken Summary (`🔊`)** mandate under `## 1. IDENTITY & PRIMARY DIRECTIVE` in `AGENTS.md` and `joshua_os/.aim_core/templates/default_AGENTS.md` so every agent turn concludes with a `🔊 <spoken summary>` block in plain conversational English (1–2 sentences for routine status updates; 3–6+ sentences or multi-paragraph blocks when elaborating or explaining architecture) for start-to-prompt Neural TTS readback.
  - Rebuilt `joshua_os/assets/default_lance` (`60` fragments) with the `v0.8.9` `AGENTS.md` and added regression assertions in `tests/test_cli.py`.
- Upgraded active consumer repositories to `v0.8.9` and surgically updated the `Spoken Summary (🔊)` mandate in each repository's `AGENTS.md` (`git commit --only AGENTS.md`), preserving 100% of custom domain rules.
- Updated `pages/dhh-agentic-philosophy.md` to document the Spoken Summary (`🔊`) Mandate and Neural TTS integration.

## [2026-10-29] ingest | Fleet-Wide Rollout Checklist in `operations.md` (Anti-Feature-Creep Decision)
- Evaluated and rejected building a dedicated `./aim fleet` CLI / `~/.aim/fleet.json` parser as unnecessary feature creep, reaffirming the DHH Agentic Doctrine that heterogeneous Markdown surgery across projects and Co-Agents belongs to the LLM agent combined with single-repo `./aim update`.
- Codified the 4-step **Fleet-Wide Rollout Checklist** in `pages/operations.md` (dynamic `joshua_os/.aim_core` + `~/aim-coagents/blueprints/*/AGENTS.md` discovery, `./aim update --source ~/aim-joshua --skip-deps`, surgical `AGENTS.md` patching, and dirty-worktree-safe `git commit --only AGENTS.md` + dynamic `main`/`master`/`local-only` push).

## [2026-10-30] ingest | Pre-`v1.0.0` Hygiene: LanceDB `list_lance_tables()` Fix (`#114`), Branch Sweep & `26.03 GiB` Host Archive Dehydration (`#113`, `v0.8.10`)
- Resolved `aim-joshua` `#114` (`v0.8.10`, `b3bddb0b`, `40/40` Pytest passing with `0` warnings):
  - Added forward/backward-compatible `list_lance_tables(db)` in `lance_backend.py` (unwrapping modern LanceDB `ListTablesResponse.tables` while preserving iterable and legacy `table_names()` fallbacks) and wired it across `lance_backend.py`, `retriever.py`, and `joshua_os/handoff/embed_store.py`.
  - Pruned all `8` stale remote `archive-fix/*` / `fix/issue-*` branches on `origin` and `12` local `archive-fix/*` branches so only `main` (`origin/main`) remains.
- Resolved `aim-joshua` `#113` (Host Pre-J.O.S.H.U.A. Legacy Archive Dehydration):
  - Created and verified (`git bundle verify`) cold-vault `.git.bundle` archives and dirty-worktree tarballs across `18` retired pre-J.O.S.H.U.A. vessels and sandboxes inside `~/aim_legacy_archive/cold_vault_20261030/` (`MANIFEST.json`), including archiving and removing the redundant `~/aim-joshua.bak-rsync-seed` directory.
  - Verified identical SHA256 (`656110d31168f6cc…`) across all `3` copies of `longmemeval_s.engram` (`941.4 MB` each) and replaced the two duplicate copies with symlinks to `~/aim_legacy_archive/engrams/longmemeval_s.engram`.
  - Dehydrated `203` inactive `venv`/`node_modules`/cache directories across `24` retired vessel and OS sandbox folders, reclaiming **`26.03 GiB`** total (`df -h` free space increased from `385G` to `410G`) with zero source or `.git` loss.

## [2026-10-30] ingest | J.O.S.H.U.A. `v1.0.0` General Availability Release (`#115`)
- Shipped `aim-joshua` `#115` (`v1.0.0`, commit `480511b0`, `41/41` Pytest passing with `0` warnings):
  - Graduated `README.md` from `"Alpha, trenches-first."` to `"v1.0 — Production-tested, trenches-first."` and documented the Forensic Blackbox Vault & `/aim-sessions` FTS5 Project Notebook under Core Capabilities.
  - Bumped `VERSION` to `v1.0.0`, prepended the `## [v1.0.0] - 2026-10-30` General Availability milestone entry to `CHANGELOG.md`, and added `test_semver_ga_posture()` in `tests/test_cli.py` enforcing SemVer `major >= 1` and non-Alpha `README.md` posture.
  - Published the inaugural official GitHub Release (`v1.0.0 — J.O.S.H.U.A. General Availability`) on `BrianV1981/aim-joshua` organized around the 5 core capability pillars, 10-second Quickstart, standardized single `aim-ecosystem` pointer, and full `CHANGELOG.md` history.

## [2026-10-30] ingest | Entity Page Consolidation for `v1.0.0` GA, Release SOP & Testing Architecture
- Synchronized `index.md`, `pages/architecture.md`, `pages/operations.md`, `pages/ci-testing.md`, and `pages/handoff-and-retrieval.md` with `v1.0.0` General Availability state:
  - Updated `pages/architecture.md` to reflect the `60`-fragment `v1.0.0` `default_lance` snapshot, forward-compatible `list_lance_tables(db)` (`#114`), and `cmd_sessions` / `cmd_search_sessions` in `cli_memory.py` (`#110`).
  - Purged stale `aim_push.sh` references in `pages/ci-testing.md` in favor of pure-Python `git_push_changes()` (`#98`) and documented the `41/41` (`0` warnings) `v1.0.0` Pytest regression gates.
  - Added the **Semantic Versioning & Official GitHub Release SOP** (`cmd_push` prefix vs. curated `Release:` mechanics, green-CI tagging gate, 5-part release notes standard) and **Cold-Vault Host Archive Dehydration** protocol (`#113`) to `pages/operations.md`, and interlinked `/aim-sessions` FTS5 recall + `cleanup_ephemeral_agy_sessions()` in `pages/handoff-and-retrieval.md`.

## [2026-10-31] ingest | Strict OS Kernel Wiki Scope & Single `aim-ecosystem` Pointer
- Removed non-kernel sibling-repository pages (`pages/aim-office-cockpit.md` and `pages/google-oct1-people-first-content.md`) and client/sibling domain entries from `memory-wiki/` and `HANDOFF.md` so `aim-joshua/memory-wiki/` stays 100% scoped to the J.O.S.H.U.A. OS kernel (while each sibling repository maintains its own `memory-wiki/`).
- Standardized the `v1.0.0` GitHub Release Notes ecosystem section to the single `aim-ecosystem` directory link and registered `aim-office` in `aim-ecosystem/README.md`.

## [2026-11-01] ingest | `#113` Audit Delta Closeout (`27.15 GiB` Total Reclaimed) & Local `install-agent.sh` Provisioning Notes
- Closed `aim-auditor`'s `#113` dotfile/root-tarball audit delta: verified bundle parity and removed a `1.2 GB` hidden `.aim_temp_clone` directory, verified `tar -ztf` integrity and relocated a `121.6 MB` root backup tarball into `~/aim_legacy_archive/cold_vault_20261030/`, and updated `MANIFEST.json` (`27.15 GiB` total reclaimed).
- Documented local `install-agent.sh <blueprint>` Co-Agent scaffolding sequence (`./aim` wrapper copy, `git branch -m main`, dual-vessel `aim-skill-library` symlink install, and clean `joshua_os/memory_lance/*` re-index after customizing `AGENTS.md`) and dotfile/tarball sweep guidance in `pages/operations.md`.

## [2026-11-01] ingest | Universal Cross-Platform Installer, Multi-Harness MCP Registration & Windows 10/11 Parity (`#116`, `v1.1.0`)
- Shipped `aim-joshua` `#116` (`v1.1.0`, commit `2207caf4`, `46/46` Pytest passing with `0` warnings) and companion `aim-skill-library` `#21` (`c018f85`, `14/14` unittest passing):
  - Created pure-Python `joshua_os/.aim_core/bootstrap_install.py` (`clean`, `agent`, and `core` onboarding modes with `$HOME`/`/`/Windows drive-root guard, cross-platform `venv` builder, and PowerShell `$PROFILE` alias helper) plus thin native Windows 10/11 PowerShell shims (`install.ps1`, `install-agent.ps1`, `install-core.ps1`).
  - Rewrote `joshua_os/.aim_core/register_mcp.py` to bind `joshua_os/venv` Python + absolute `mcp_lancedb.py` across `agy` (`~/.gemini/config/mcp_config.json`), `grok` (`~/.grok/config.toml`), `codex` (`~/.codex/config.toml`), `opencode` (`~/.config/opencode/opencode.json`), and existing `cursor`/`claude` configs, with automatic self-healing when stale sandbox binaries are deleted.
  - Added `_uri_to_local_path()` (decoding Windows `file:///C:/...` & `%20` workspace URIs) and venv `sys.path` self-bootstrap to `mcp_lancedb.py`, gated `SecretStorage>=3.5.0; sys_platform == 'linux'` in `requirements.txt`, guarded `dpkg` / `sudo -n` in `setup.sh`, fixed Windows drive-root loop termination + missing-`tmux` fallback in `aim_init.py`, and wired `cmd_update` (`aim_cli.py`) to sync `install*.ps1` and rebuild venv dependencies cross-platform.
  - Added `scripts/install.py` (`--mode auto|symlink|copy` with `WinError 1314` copy fallback) and `scripts/install.ps1` to `aim-skill-library`, promoted the universal skill pack across `agy`, `grok`, `codex`, and `opencode`, documented the **Tier 1 Universal Core vs. Tier 2 POSIX Swarm** capability matrix in `README.md`, and deprecated/archived standalone `BrianV1981/agy-joshua` with a redirect to `aim-joshua`.
- Updated `index.md`, `pages/architecture.md`, `pages/operations.md`, and `pages/ci-testing.md`.

## [2026-11-01] ingest | Steward Cross-Link Audit for `v1.1.0` Tier 1/Tier 2 Parity
- Audited `c1ae7ad8` across all `memory-wiki/` pages following `aim-connect`'s `v1.1.0` cross-platform sync dispatch:
  - Updated `pages/handoff-and-retrieval.md` with Tier 2 POSIX scoping for `tmux` baton passes, multi-harness `register_mcp.py` registration, `_uri_to_local_path()` Windows `file:///C:/...` URI normalization, and cross-platform CLI search fallbacks (`./aim`, `.\aim.ps1`).
  - Cross-linked `pages/bwrap-forge-skill.md` and `pages/native-os-shift.md` with the `v1.1.0` Tier 1 Universal Core vs. Tier 2 POSIX Swarm boundary and `BrianV1981/agy-joshua` archival.
  - Aligned `pages/operations.md` `ensure_consumer_gitignore` and atomic `os.replace` bullets with `aim.ps1`/`aim.cmd` launchers and recorded `v1.1.0` `main` vs. `v1.0.0` GitHub Release tag status.

## [2026-11-02] ingest | Pass 10 Audit Remediation & J.O.S.H.U.A. `v1.1.1` Release (`#117`–`#126`)
- Remediated all 10 Pass 10 audit tickets (`#117`–`#126`, merged on `main` @ `84949726`, `51/51` Pytest passing with `0` warnings under `-W error::DeprecationWarning`) and cut official GitHub Release `v1.1.1`:
  - **Idempotent Batch RAG Indexing (`#122`):** Added `VectorBackend.upsert_fragments()` and `rebuild_fts_index()` (`FTS(with_position=True)` + legacy fallback) in `lance_backend.py` and collision-free repo-relative `compute_doc_session_id()` + `table.optimize(cleanup_older_than=timedelta(seconds=0))` in `bootstrap_brain.py`. Rebuilt `joshua_os/assets/default_lance` (`185` files -> `10` files, `372 KB`, `60` fragments) and compacted live `memory_lance` (`402` duplicate rows -> `138` unique rows, stable across consecutive `./aim index` runs).
  - **Windows PowerShell & Antigravity 2.0 Hardening (`#117`–`#120`, `#123`):** Replaced PS 5.1 `@("-3")` array splatting with literal `& py -3` + `$null |` stdin probe across `install*.ps1` (`#117`); added Rule 3 `_os_root/memory_lance` fallback and `AIM_WORKSPACE_ROOT` in `mcp_lancedb.py` for Antigravity 2.0 Desktop (`#118`); centralized `~/.gemini/antigravity` + `~/.gemini/antigravity-cli` resolvers in `config_utils.py` across vault, handoff, session recall, workspace trust, and hooks while enforcing `sys.exit(1)` on blackbox failures (`#119`); updated `README.md` Antigravity 2.0 global skills path to `~/.gemini/config/skills` (`#120`); and replaced bare `python3` fallback (`rc=9009` Windows Store stub), scoped `tmux` to POSIX in `AGENTS.md` + `default_AGENTS.md`, and hardened Windows OneDrive `Documents` + ASCII `$PROFILE` handling (`#123`).
  - **Session FTS5 Sanitization, Unified `VERSION` & POSIX Shim Parity (`#121`, `#124`–`#126`):** Added `_sanitize_fts5_query()` + `sys.exit(1)` error handling to `./aim search-sessions` (`#124`); enforced `git init -b main` across `bootstrap_install.py`, `setup_environments.sh`, and `spawn_sandbox.py` (`#121`); refactored `joshua_os/install.sh`, `install-agent.sh`, and `install-core.sh` into thin POSIX shims delegating to `bootstrap_install.py` (`#126`); and unified root `VERSION` + `joshua_os/VERSION` (`v1.1.1`) alongside `BOOTSTRAP.md` sync in `cmd_update` (`#125`).
- Updated `index.md`, `pages/architecture.md`, `pages/operations.md`, `pages/handoff-and-retrieval.md`, `pages/blackbox-vault.md`, and `pages/ci-testing.md`.

## [2026-11-02] ingest | Pass 12 Google EGM Cold-Reader Audit Remediation & J.O.S.H.U.A. `v1.1.2` Release (`#127`–`#135`)
- Remediated all 9 Pass 12 Google Elephant-Goldfish Model (`egm@0.1.0`) audit tickets (`#127`–`#135`, merged on `main` @ `f26e4e3c`, `62/62` Pytest passing on both `ubuntu-latest` and `windows-latest` with `0` warnings under `-W error::DeprecationWarning`) and cut official GitHub Release `v1.1.2`:
  - **Host-Safe Uninstall/Purge & Clean Launcher Exit (`#127`):** Rewrote `cmd_uninstall` (`--yes`, `--purge-memory`) and `cmd_purge` (`--yes`) in `cli_memory.py` to remove strictly J.O.S.H.U.A.-owned files without ever touching host `.git/`, `src/`, `venv/`, `requirements.txt`, or `LICENSE`, and deleted the caller-`$PWD` git teardown block from `aim`, `aim.ps1`, `aim.cmd`, and `link_cli_alias.sh` (preserving `--json` stdout purity).
  - **Cross-Platform Root Guards, Non-Destructive Configs & Dual-OS CI (`#128`, `#129`):** Replaced all POSIX-only `!= '/'` root loops with `Path.parents`, guarded `fcntl`/`select` on `os.name != 'nt'`, added `cryptography>=42.0.0` to `requirements.txt`, removed `"Escape"` before `"Enter"` in `aim_init.py`, preserved third-party hooks and JSONC files in `aim_init.py` / `register_mcp.py` / `agy_workspace_trust.py`, unified `AIM_ROOT = OS_ROOT` + relocation-only atomic `CONFIG.json` writes in `config_utils.py` (`0` `[PORTABILITY]` spam), auto-detected `github_projects.owner` from `remote.origin.url`, and added a `windows-latest` matrix leg to `.github/workflows/smoke-test.yml`.
  - **LanceDB Concurrency, SQL Quoting & Cached Offline Vectors (`#130`):** Added thread-reentrant cross-platform `.lance.lock` write serialization (`fcntl`/`msvcrt`), `sql_quote()` across all DataFusion `.where(...)`/`.delete(...)` predicates, `timedelta(minutes=5)` live compaction retention, explicit `db_path=` plumbing in `mcp_lancedb.py` + `retriever.py` (zero global `LANCE_DB_PATH` mutation), SHA-256 cached 768-dim vector preservation when Ollama is offline, and removed dead `flashrank` code.
  - **Blackbox Security, Zombie Purge, Clean-Worktree Promote & Zip-Slip Defense (`#131`–`#135`):** Scoped `cmd_opencode_blackbox` strictly by `session_id` (`rc=1` on empty match), added `0600` `tempfile.mkstemp` cleanup, `PRAGMA journal_mode=WAL; busy_timeout=5000` on `history.db`, and shrink-overwrite protection + `snapshots/` rotation (`#132`); removed 28 zombie/legacy scripts and stale docs, repaired `handoff/cli.py` `e2e-staged` + `plugins/datajack/aim_exchange.py`, enforced `build_parser() == COMMAND_HANDLERS` parity (`#133`, `#134`); added clean-worktree/local-only `cmd_promote` guards and release-pinned `safe_extract_zip()` Zip-Slip/symlink validation in `cmd_update` (`#135`); and reconciled all docs + re-baked `default_lance` (`56` fragments, `#131`).
- Updated `index.md`, `pages/architecture.md`, `pages/operations.md`, `pages/blackbox-vault.md`, and `pages/ci-testing.md`.

## [2026-11-02] ingest | Pass 13 Audit Delta Remediation & J.O.S.H.U.A. `v1.1.3` Release (`#132`, `#134`, `#135`)
- Remediated all 3 reopened Pass 13 audit delta tickets (`#132`, `#134`, `#135`, promoted to `main` @ `55982475`, `66/66` Pytest passing on both `ubuntu-latest` and `windows-latest` with `0` warnings under `-W error::DeprecationWarning`) and cut official GitHub Release `v1.1.3`:
  - **Unmocked `./aim health` & `./aim clean` + Fail-Closed DB Diagnostics (`#134`):** Fixed `VectorBackend(path=lance_dir)` in `heartbeat.py`, returned `True` from `VectorBackend.compact()` in `lance_backend.py`, wired `--immediate` and optional `[days]` retention flags through `./aim clean`, propagated `rc=1` from `./aim audit` and `./aim recall` (`audit_tools.py` / `recall_tools.py` / `cli_memory.py`) when `history.db` is missing or corrupt, replaced `os.system('clear')` in `aim_config.py` with cross-platform `_clear_screen()`, and added live unmocked `health` + `clean` steps to both Linux and Windows legs of `.github/workflows/smoke-test.yml`.
  - **Out-of-the-Box Day-0 & Existing-Repo Local-Only `fix -> promote` (`#135`):** Updated `bootstrap_install.py` (`_create_initial_scaffold_commit`) to commit the initial baseline scaffold on `main` when initializing a brand-new `.git` directory (`not had_git`, with committer identity fallback and `commit.gpgsign=false`) while leaving pre-existing repositories untouched; added an unborn-`HEAD` guard (`git rev-parse --verify HEAD`) to `cmd_fix` so manual 0-commit repos exit `rc=1` with actionable guidance instead of creating `--orphan` worktrees; changed `cmd_promote` Safety Gate 2 to `git status --porcelain -uno` on `repo_root` so untracked scaffold/user files never block promotion while modified/staged tracked root files still abort (`rc=1`); handled Windows parent-shell working-directory locks during `cmd_promote` worktree removal and batch self-unwinding (`(goto) 2>nul & ...`) in `aim.cmd` during `uninstall`; removed `0`-byte `CHANGELOG.md`, `CONTRIBUTING.md`, and `VERSION` stubs from `aim_init.py`; and pruned empty `workspace/` directories in `cmd_uninstall`.
  - **Cross-Directory `--vessel-root` Blackbox Isolation (`#132`):** Wired `_resolve_vessel_root(args)` (`--vessel-root` / `--vessel`) across `cmd_vault`, `cmd_agy_blackbox`, `cmd_grok_blackbox`, `cmd_codex_blackbox`, `_resolve_opencode_db()`, and `cmd_opencode_blackbox` in `cli_vault.py`, verified by real unmocked cross-directory subprocess E2E tests in `tests/test_v1_1_3_remediation.py`.
- Updated `index.md`, `pages/architecture.md`, `pages/operations.md`, `pages/blackbox-vault.md`, and `pages/ci-testing.md`.

## [2026-11-02] ingest | Two-Pass `v1.1.3` Consumer Fleet Rollout Across `21/21` Active Workspaces (Pass 14 `A+` Certified)
- Following `aim-auditor` Pass 14 `A+` certification (`9/9` EGM findings `#127`–`#135` closed), upgraded all `21` active downstream consumer workspaces (`10` Co-Agent desks + `11` product/tooling workspaces) from `v0.8.2` to `v1.1.3`:
  - **Two-Pass Bootstrap Lesson (`v0.8.2 -> v1.1.3`):** Executed `./aim update --source ~/aim-joshua --skip-deps` twice per workspace (Pass 1 swapped `.aim_core/` to `v1.1.3`; Pass 2 executed `v1.1.3`'s `cmd_update` to sync `assets/default_lance`, `foundry/`, `BOOTSTRAP.md`, `install*.sh`, `install*.ps1`, `aim.ps1`, `aim.cmd`, `ensure_consumer_gitignore()`, and prune retired `DAEMON_PULSE.md` / `default_engrams`).
  - **Reader-Safe LanceDB Deduplication & Verification (`21/21` Green):** Ran `./aim index` (avoiding `clean --immediate` while live `mcp_lancedb.py` readers were attached), eliminating legacy `v0.8.2` duplicate/basename-colliding rows across the fleet while verifying `joshua_os/VERSION == v1.1.3`, 2x `./aim doctor` (`rc=0`, `0` `[PORTABILITY]`, `CONFIG.json` `st_mtime_ns` invariant), `./aim health` (`rc=0`), byte-for-byte `AGENTS.md`/`HANDOFF.md` SHA-256 invariance, and zero git mutations across all `21` consumer workspaces.

## [2026-11-02] ingest | Entity Page Consolidation for `v1.1.3` Fleet Rollout, Audit Gates & Stale-Claim Sweep
- Integrated compounding operational lessons and swept pre-`v1.1.2` stale claims across `index.md`, `pages/operations.md`, `pages/audit-protocol.md`, `pages/handoff-and-retrieval.md`, `pages/architecture.md`, and `pages/projects.md`:
  - Codified the two-pass `v0.8.x -> v1.1.3+` `cmd_update` bootstrap rule, git-tracked engine clone / `NO_VENV` exclusions, live-MCP-reader-safe `./aim index` rule (forbidding `clean --immediate` while `mcp_lancedb.py` servers run), and 2x `doctor` `st_mtime_ns` + `health` post-flight checks in `pages/operations.md`.
  - Documented `aim-auditor` + Google EGM (`egm@0.1.0`) cold-reader audits, the unmocked subprocess CLI test bar (`Pass 13 -> Pass 14`), consumer rollout hold gates, and 1-hop `aim-communicate` loop closure in `pages/audit-protocol.md`.
  - Purged stale `flashrank_cache` / global `lance_backend.LANCE_DB_PATH` claims in `pages/handoff-and-retrieval.md` and `pages/architecture.md` (reflecting explicit `db_path=` + `EntityIntersectionReranker`), added `--vessel-root` and `rc=1` `audit`/`recall` notes, and updated `pages/projects.md` to reflect `owner: ""` + `remote.origin.url` auto-detection (`#129`).

## [2026-11-20] ingest | Verbatim `HANDOFF.md` Archival & Surgical Rolling-Window Compaction (`#136`)
- Vaulted the complete pre-compaction `HANDOFF.md` (`21,692` bytes, `143` lines, `SHA-256: 8d5e209cc2bf7cc711597e557b113b963d559921c1f27c1751994aa995de7085`) verbatim in `BrianV1981/aim-joshua#136` and compacted `§0` from `35` historical rows (`11,295` chars) down to `8` rolling-window + era-index rows (`< 12 KB` total document size), preserving `100%` of all `10` `§5` Critical Traps & Warnings and explicit retired-module tombstones (`#74` reincarnation, `#89` swarm routes).
- Codified the `< 12 KB` rolling-window `HANDOFF.md` hygiene rule in `pages/handoff-and-retrieval.md`.


## [2026-11-21] ingest | Self-Audit Remediation Sprint & J.O.S.H.U.A. `v1.1.4` Release (`#137`, `#138`, `#139`)
- Remediated all 3 self-audit findings (`#137`–`#139`, promoted to `main` @ `441a840e`, `71/71` Pytest passing on both `ubuntu-latest` `137069344423` and `windows-latest` `137069344619` with `0` warnings under `-W error::DeprecationWarning`, Gitleaks `44977104321` green, and official GitHub Release `v1.1.4` published):
  - **Configured Multi-Provider Reasoning & Fail-Closed Synthesis (`#137`):** Removed the hardcoded `model = "agy-3.1-flash-lite-preview"` override in `reasoning_utils.py`, added `resolve_gemini_rest_model()` mapping `agy-*` CLI aliases to valid `gemini-*` REST model IDs, guarded OAuth CLI `cwd` fallback against absent `joshua_os/memory-wiki/`, aligned `"openai-api-key"` + `/v1/chat/completions` normalization in `execute_openai()`, and enforced `rc=1` (without writing bogus `WEEKLY_SITREP.md`) in `audit_tools.py` and `recall_tools.py` when `generate_reasoning()` returns an error.
  - **768-Dim Provider Embeddings, Timezone-Safe `aim_bake`, & Alphanumeric Tantivy BM25 (`#138`):** Updated `forensic_utils.get_embedding()` to request `output_dimensionality=768` (with L2 normalization) on Google Gemini embeddings and `dimensions=768` on OpenAI `text-embedding-3-*` models while rejecting mismatched vector dimensions cleanly on `stderr`; updated `aim_bake.py` to use `datetime.now(timezone.utc)`, repo-relative `factory-<rel_path>` keys, and provider-conditional Ollama probing; and updated `lance_backend.generate_tantivy_query()` to preserve alphanumeric tokens (`FTS5`, `#135`, `v1.1.4`) without forcing mandatory `+` prefixes on sentence-initial capitalized verbs (`"Explain worktree"`).
  - **Relocated Venv Shebang Self-Healing & Local/Prefix Archive Pruning (`#139`):** Added `repair_venv_shebangs()` to `bootstrap_install.py` (invoked automatically in `build_engine_venv()` and used to repair `32` stale console scripts in host `joshua_os/venv/bin`) plus read-only shebang diagnostics in `aim_doctor.py`, made `aim_init.py` read `VERSION` dynamically, and broadened `cmd_prune_remote` to cover all `archive-*` prefixes and `--include-local` cleanup.
- Updated `index.md`, `pages/architecture.md`, `pages/operations.md`, and `pages/ci-testing.md`.


---

## [2026-11-23] ingest | Multi-Repo Kanban Collision Guards & Windows `cp1252` UTF-8 Hardening (`#140`)
- Resolved Issue `#140` (`b05512dc` / `e2633067`, GHA `45117722225` `ubuntu-latest` + `windows-latest` `success`, `74/74` Pytest passing with `0` warnings):
  - **Multi-Repo Board Isolation (`joshua_os/.aim_core/aim_projects.py`):** Replaced `pass` on mismatched `repository` in `find_item_by_issue()` with strict `_repos_match()` segment equality (`continue` on mismatch, blocking cross-repo `#<N>` mutations and prefix collisions like `aim-site` vs. `aim-site-content`), avoided double-normalizing already-normalized items, extracted `owner/repo` fallback from `content.url` in `normalize_item()` and `remote.origin.url` in `_detect_repo()`, and raised board lookup scan limit to `500`.
  - **Windows `PATHEXT` & `cp1252` UTF-8 Safety:** Updated `_run_gh()` / `view` to resolve `gh` via `shutil.which("gh")` (supporting `.cmd` shims on Windows `PATH`) and added `_ensure_utf8_stdio()` + `encoding="utf-8", errors="replace"` subprocess decoding so `→` status arrows and emoji issue titles never raise `UnicodeEncodeError` on piped Windows `cp1252` streams.
  - **Unmocked Subprocess CLI E2E Suite (`tests/test_issue_140_projects_multirepo.py`):** Added unit + real `./aim` / `aim.cmd` subprocess E2E regression tests (`PYTHONIOENCODING=cp1252`) expanding dual-OS coverage from `71` to `74` tests.
- Updated `index.md`, `pages/projects.md`, and `pages/ci-testing.md`.

---

## [2026-11-29] ingest | Epic #142 P0s: Atomic Engine Rollback (#150), Incremental Upsert (#154), Packaging (#159)
- Shipped `#150` (`41dc5830`, dual-OS smoke + gitleaks green): `aim_engine.py` now stages the engine into a temp dir and swaps code with `os.replace`, archives the prior engine at `~/.aim/engine.prev`, verifies `lancedb`/`tantivy`/`fastmcp` imports before success (auto-restoring on build/verify failure), and adds `./aim engine rollback`. Tests in `tests/test_shared_engine.py` include an interrupted-sync survival case.
- Shipped `#154` (`9dff6dd4`, dual-OS smoke + gitleaks green): `VectorBackend.upsert_fragments()` replaced full-table `to_arrow`+`overwrite` with projected-column reads, chunked SQL session deletes, predicate extras, stable `fragment_id` reuse by `(session_id, content/sha256)`, append-only add, and one FTS rebuild; `optimize()` moved out of the hot path (remains in `aim clean`). Bench (`artifacts/bench_issue_154.py`): 1k `0.161s→0.020s`, 10k `1.666s→0.065s`, 50k incremental `0.274s`. Tests in `tests/test_issue_154_incremental_upsert.py`.
- Shipped `#159` implementation (`634939b6`, dual-OS smoke + gitleaks green): `pyproject.toml` flat-module wheel from `joshua_os/.aim_core` (~132 KB, venv/assets excluded) with `aim = aim_cli:main` and `aim-joshua-mcp = mcp_lancedb:main`; added `mcp_lancedb.main()` and `plugins` (`datajack`) `__init__.py`. Verified clean-venv `pip install` (`aim --help` rc=0, MCP stdio EOF rc=0) and `uvx --from <wheel> aim-joshua-mcp`. PyPI publish deferred (Operator name/credentials) → issue left open, board "In review".
- Updated `index.md`, `pages/architecture.md`, `pages/operations.md`, and `pages/ci-testing.md`.

---

## [2026-11-29] ingest | Tag-Driven PyPI Release Pipeline & Versioning Runbook (#159)
- Added `.github/workflows/release.yml` (triggers on `v*` tags): verifies `git tag == VERSION == pyproject.toml`, builds sdist + wheel with `python -m build`, runs `twine check`, publishes via `pypa/gh-action-pypi-publish` using OIDC Trusted Publishing (`id-token: write`, environment `pypi`), then creates a GitHub Release (`gh release create`).
- Added `RELEASE.md` (SemVer runbook: two-file single source `VERSION` + `pyproject.toml`, tag `vX.Y.Z`, one-time PyPI trusted-publisher config with owner `BrianV1981`, repo `aim-joshua`, workflow `release.yml`, environment `pypi`). Updated README with a PyPI/`uvx` install section and refreshed the stale `v1.1.4` badge to `v1.2.1`.
- Verified `python -m build` produces `aim_joshua-1.2.1-py3-none-any.whl` (~133 KB) + `.tar.gz` (~160 KB); extended `tests/test_packaging.py` to assert the release workflow + runbook. Confirmed PyPI name `aim-joshua` is unclaimed (HTTP 404) and documented that legacy tags `v1.4.0`–`v1.7.0` belong to a pre-reset era (current lineage `v1.0.0`→`v1.1.x`→`v1.2.1`). Shipped `7b17303f` on `main`, dual-OS smoke + gitleaks green.
- Updated `pages/operations.md`.

---

## [2026-11-29] ingest | Version Bump to v1.8.0 (Deliberate Leap Above Legacy Tags) (#159)
- Bumped the repo to **`v1.8.0`**: root `VERSION`, `joshua_os/VERSION`, and `pyproject.toml` all set to `1.8.0` (root↔engine parity enforced by `test_semver_ga_posture`; tag↔package parity enforced by `tests/test_packaging.py` + `release.yml`). `CHANGELOG.md` documents the rationale: the jump from `v1.2.1` to `v1.8.0` is a deliberate ordering decision to sit above the legacy `v1.4.0`–`v1.7.0` pre-reset (March 2026) tags; it is a MINOR, non-breaking release, not a major upgrade. `RELEASE.md` updated with the three-file source of truth and the "Why v1.8.0" note. README badge refreshed.
- Verified `python -m build` → `aim_joshua-1.8.0-py3-none-any.whl` (~133 KB) + `.tar.gz` (~160 KB); full suite `113` passed locally (3 host-only `keyring` failures pass in CI). Shipped `16f9fa07` on `main`, dual-OS smoke + gitleaks green; shared engine synced to `v1.8.0`.
- Updated `index.md`, `pages/operations.md`, and `pages/ci-testing.md`.

---

## [2026-11-29] ingest | Published v1.8.0 to PyPI (Trusted Publishing) & Closed #159
- Operator configured the PyPI **pending Trusted Publisher** (`aim-joshua`, owner `BrianV1981`, repo `aim-joshua`, workflow `release.yml`, environment `pypi`); created the GitHub `pypi` environment. Pushed annotated tag `v1.8.0`; workflow run `46328834251` went build → `twine check` → PyPI Trusted Publishing → GitHub Release, all green.
- Verified live: PyPI JSON reports `1.8.0` with `aim_joshua-1.8.0-py3-none-any.whl` + `aim_joshua-1.8.0.tar.gz`; clean-venv `pip install aim-joshua==1.8.0` creates `aim`/`aim-joshua-mcp` (`aim --help` rc=0); `uvx --from aim-joshua aim-joshua-mcp` fetched from PyPI and started on stdio (rc=0); GitHub Release https://github.com/BrianV1981/aim-joshua/releases/tag/v1.8.0.
- Closed issue `#159` (board Done). Updated `HANDOFF.md` and `pages/operations.md`.

---

## [2026-11-30] ingest | Sync joshua_os_docs Manuals to v1.8.0 + Docs-Sync Guard (#184)
- Audited source-of-truth code ↔ docs before propagating to the private vessel DNA: version parity was clean, AGENTS==default_AGENTS, and no documented command was missing, but `joshua_os/joshua_os_docs/` still claimed **v1.1.3** and omitted #150/#154/#156/#173/#159; `SCRIPT_MAP` lacked `aim_engine.py`; `LANCEDB_INGESTION_PROTOCOL` wrongly described zero-vector offline fallback, hot-path `optimize()`, `.aim_write.lock`, and a nonexistent `delete_by_session_ids`.
- Synced manuals to `v1.8.0`: engine `status|sync|rollback` + `engine.prev`, incremental delete+add upsert (optimize only in `aim clean`), offline fail-closed `--allow-lexical-only`, `doctor --fix/--strict`, PyPI/`aim-joshua-mcp`, full CLI command reference; added `aim_engine.py` to `SCRIPT_MAP`. Added `tests/test_docs_sync.py` (version stamps, no stale pre-1.8 refs, SCRIPT_MAP module coverage, CLI command coverage). Dual-OS smoke + gitleaks green; issue `#184` closed, board Done.

---

## [2026-11-30] ingest | Fleet Engine Parity v1.8.0 & Private Vessel Docs Overlay
- **Private commercial vessel business node:** engine `v1.1.3 → v1.8.0` (one-pass `./aim update --source ~/aim-joshua --skip-deps`); re-indexed `1111` fragments; `./aim doctor`/`health` green; pre-existing business edits untouched (`0` engine changes tracked); the updater's overly broad `workspace/` `.gitignore` addition was reverted.
- **Private vessel DNA:** engine `v0.8.2 → v1.8.0` (two-pass). Model clarified: `joshua_os/` is an **updater-managed "soul" and intentionally untracked** (`.gitignore` already excluded it); vendored engine untracked (`e30dc3d`). Per-seat tools (`aim_web_search.py`, `aim_email.py`) are **injected by the downstream scaffolder**, not stored in the DNA. Added durable docs overlay (vessel overlay doc, overlay applier script, update wrapper) and rewrote README/SOURCE (`1c8d143`); re-indexed; engineering manuals (GitOps/Projects/Fleet) bannered not-applicable to seats.
- Kernel unaffected; PyPI `aim-joshua` `1.8.0` live. Embeddings were offline at closeout, so `./aim index` was skipped (fail-closed `#156`). Pre-update vessel backups remain in `/tmp`.

---

## [2026-12-01] ingest | Complete #181 Remaining Local/Public A-Mail Follow-ups (#182, aim-youtube#23, aim-gbp#1)
- Finished the last open `#181` comms migrations. All remaining items replaced deprecated `aim-communicate` / `tmux_send.sh` / `aim-chalkboard` / raw `tmux send-keys` (incl. Escape-before-Enter) guidance with the A-Mail §8c protocol: `amail send --from <me> --to <target> --reply-to <me> --operator-approved`, bounded `max_hops=1`, and the `check/inbox/read/ack` turn-boundary loop.
- **#182 (5 local-only specialist desks, committed on their local `main`, no remote):** commits `bf04cd4`, `4b533bc`, `8f3e6c6`, `f68808c`, `5faafc1` — AGENTS/TOOLS + cron/drip scripts (`run_content_drip_pipeline.sh`, `drip_next_article.sh`) now send via `amail`, with `TMUX_SEND` removed; detached-Execution tmux mandate kept where unrelated. A sixth desk had no active refs (vendored only).
- **aim-youtube#23:** PR `#24` merged (`5fee5bb`). README footer → `aim-mailbox`/A-Mail (mirrors aim-google#22); AGENTS.md tmux guidance → §8c; local ignored `aim-communicate.md` retired with a deprecation banner.
- **aim-gbp#1:** PR `#2` merged (`f354b56`). AGENTS.md `Gemini Added Memories` comms block → §8c.
- DND-protected live vertical and `aim-auditor` untouched. `bash -n` clean on all edited scripts; active (non-archive/memory-wiki/HANDOFF/vendored) legacy grep returns zero hits. Auditor inbox empty; `#181` still awaits its E2E certification.

## [2026-12-12] ingest | Session Resumed After External `baseball-mmo` Tangent; Kernel Unchanged
- No `aim-joshua` commits since `94e9904f` (2026-11-30, `v1.8.0`); working tree clean; `120` tests collected; shared engine `v1.8.0`. The `baseball-mmo` work lives at `~/baseball-mmo` and is external; no kernel changes.
- `#181` remains open only for `aim-auditor` E2E certification (thread `thr_8833d4ec85eb`); inbox empty; the auditor pane reports standing by / running its own handoff. Do not close the epic on the self-report alone.
- Next: `#183` (Windows `aim.cmd` env + Unicode search), `#144` fail-closed updater, `#170` `aim demo`, `#168` LoCoMo publication; `#143` remains approval-gated.
- Doctor warns Ollama embeddings are unreachable; semantic search is lexical-only and `./aim index` is fail-closed (`#156`). Restart embeddings before re-indexing.
