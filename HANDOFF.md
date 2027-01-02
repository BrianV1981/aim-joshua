# J.O.S.H.U.A. — Engineering Handoff

> **Updated:** 2027-01-02T15:32:00-05:00
> **Updated by:** Antigravity CLI (session `b8c42275-5675-430e-8b0c-7b47c29b9cc3`)
> **Priority Mission:** `#215`–`#217` + `aim-connect#441` COMPLETE & CLOSED (`v1.11.1` PASS 20 `A+`; 4-OS CI `53352998194` GREEN; `250 passed, 1 skipped`; `./aim mode` SWITCHER, COCKPIT TUI, & OAUTH-ONLY `./aim relay` LIVE). NEXT: OPERATOR-SELECTED FLEET `#217` ROLLOUT OR EPIC `#142` P2/P3 SLICE (`#143` approval-gated + `git bundle`).
> **Operator:** Brian Vasquez (`@BrianV1981` / `brianv1981@gmail.com`)

---

## 0. COMPLETED WORK (DO NOT REVISIT)
| Session | Work | Status |
|---------|------|--------|
| b8c42275 (`#215`–`#217`, `aim-connect#441`) | **Shipped `#215` (`b21cde1b`, `67/67` WSL2+Win11 roots), `#216` (`a0f30da0`), & `#217` (`2af236c4`, 4-OS CI `53352998194` + `gitleaks` `53352997904` green, `250 passed, 1 skipped`, CLOSED):** lossless `<200ms` `./aim mode` switcher *(... archived)* | ✅ SHIPPED (`2af236c4`) |
| e9d8ad42 (`#213` + `#214`) | **Shipped `#213` (`22577d33`, CI `53253672192` green, CLOSED) & `#214` (`32fc6f5c`/`37f60206`, 4-OS CI `53256333571` + `gitleaks` `53256333575` green, `237 passed, 1 skipped`, CLOSED):** expanded `VESSEL_OS.md` & Vessel templates with SQLite *(... archived)* | ✅ SHIPPED (`37f60206`) |
| Rolling Archive (3 sessions) | Verbatim pre-compaction rows vaulted in local SHA-256 snapshot (`joshua_os/archive/handoff_snapshots/`), `CHANGELOG.md`, and `memory-wiki/log.md`. | 📚 ARCHIVED |
| `v0.7.x`–`v0.8.x` Era | #74–#114 (see `CHANGELOG.md`, `memory-wiki/`, & `#136`): Windows launchers, direct-to-`main` memory exemption (`#101`), `AGENTS.md == default_AGENTS.md` (`#103`), host-path hygiene (`#108`), FTS5 `history.db` (`#110`), `🔊` TTS (`#111`). **Tombstones:** `reincarnation` (`#74`) and `swarm` CLI (`#89`) permanently purged. | 📚 ARCHIVED (`#136`) |

*(Rolling-window budget `<= 16 KB` enforced via `./aim compact-handoff --check` and `./aim doctor --strict`, `#136`/`#214`.)*

---
## 1. PROJECT IDENTITY
J.O.S.H.U.A. is the CLI-agnostic OS brain for A.I.M. agents: nested `joshua_os/`, GitOps worktrees, LanceDB hybrid memory, blackbox vault, GitHub Projects CLI.

### Your Knowledge Base
- `~/aim-joshua/memory-wiki/index.md` (The active LLM Wiki Index)
- `~/aim-joshua/AGENTS.md` (The sovereign agent blueprint and OS rules)
- `~/aim-joshua/memory-wiki/pages/handoff-and-retrieval.md` (Retrieval mechanics)
- `~/aim-joshua/memory-wiki/pages/architecture.md` (Two-Tier MCP Protocol)
- `~/aim-joshua/memory-wiki/pages/dhh-agentic-philosophy.md` (Core Agentic Directives)
- `~/aim-joshua/memory-wiki/pages/operations.md` (GitOps, Installers, Fleet Rollout & SemVer Release SOP)

---

## 2. YOUR MISSION: EXECUTE NEXT OPERATOR-SELECTED DELIVERABLE (FLEET `#217` ROLLOUT OR EPIC `#142` P2/P3)
Repo is clean on `main` (`2af236c4`; `aim-joshua==1.11.1` on PyPI, Pass 20 `A+`, 4-OS CI `53352998194` + `gitleaks` `53352997904` green, `250 passed, 1 skipped`, `57.43%` coverage; Epic `#208` & `#213`–`#217` Done on Project `#7`; WSL2 & Win11 `~/.aim/engine` + `aim-skill-library@a6ef3d2` synced). Optional follow-up alongside Epic `#142`: roll `#216`/`#217` across the `66` downstream WSL2+Win11 workspaces via `./aim update --source ~/aim-joshua --skip-deps`. Never start `#143` without explicit Operator approval + `git bundle` backup.

### Execution Queue (Remaining Epic `#142` P2/P3 Backlog — Claim via `./aim projects in-progress <id>` + `./aim fix <id>`)
#### 1️⃣ CLI & Engine UX Polish (`#174`, `#175`, `#176`)
- **`#174`:** Consistent `--json` output across diagnostic/backup commands (`./aim seat-backup run` already outputs JSON and can accept `--json` as a no-op alias).
- **`#175` & `#176`:** Local-only issue/worktree ergonomics + `./aim engine doctor`; verify `ensure_consumer_gitignore` avoids appending bare `workspace/` when a consumer tracks a root `workspace/` package directory.

#### 2️⃣ Positioning, Integration Recipes & Versioned Docs (`#171`, `#172`, `#179`, `#165`)
- **`#171` & `#179`:** `WHY.md` positioning doc + 1-page integration recipes for Developer Mode and `--mode vessel` Autopilot seats.
- **`#172` & `#165`:** Versioned documentation publishing and installer E2E smoke expansion.

#### 3️⃣ Packaging, Containerization & Registry Distribution (`#160`, `#161`, `#162`, `#178`, `#158`)
- **`#160`, `#161`, `#178`, `#158`:** Official OCI/Docker image (`--mode vessel` & MCP), MCP Registry listing, optional Docker sandbox driver alongside `bwrap`, and `semantic_pruning_threshold` config cleanup.
- **`#143` (Approval-Gated Only):** Git-history scrub — strictly forbidden without explicit Operator approval + verified `git bundle` backup.
---

## 3. DETAILED ANALYSIS / BREAKDOWN
- **Two-Tier Shared MCP Engine (`#141`, `#150`, `#185`–`#188`):** `search_lancedb` & `recall_memory` run from `~/.aim/engine` (`%USERPROFILE%\.aim\engine` on Win11; optional `127.0.0.1` HTTP daemon via `./aim engine serve`), resolving `<workspace>/joshua_os/memory_lance` + read-only `joshua_os/archive/history.db` FTS5 sessions strictly per project (dynamic `CONFIG.json` embeddings `#195`, `<100ms` cached search `#196`, `<50ms` lexical `./aim recall-hook`, `./aim stats` `#177`) and failing closed with `[NO PROJECT MEMORY DB]` (`AIM_MEMORY_DB` / `AIM_UMBRELLA_SCAN=1` overrides). Fall back to `./aim search` / `.\aim.ps1 search` without MCP (never bare `python3` on Windows).
- **Developer Mode, Auto Memory Switcher & Two-Lane Continuity (`#208`–`#217`):** `./aim mode` (`mode_switcher.py`, `#215`) switches downstream workspaces offline in `<200ms` between Developer Mode and Auto Memory (`--mode vessel`) Mode (`joshua_os/archive/mode_snapshots/`), paired with `./aim config` TUI and `aim-connect#441`. Continuity uses two strict lanes (`#216`, `#217`): **Lane 1 (Pure API / `opencode` / `--mode vessel` seats)** runs Option-1A SQLite WAL `conversations.db` (`300k/500k` `BatonRelayStore` `prepare_baton_handoff`), lazy `memory_lance`, `context_budget.py` (`12 KB`/`4 KB`/`50`-entry caps `#214`), `launch_bwrap.sh --clearenv --new-session`, and `rclone crypt` `./aim seat-backup` with **zero `tmux` scripting**; **Lane 2 (Locked OAuth TUIs `agy`, `claude`, `codex`, `grok` only)** runs `./aim relay` (`aim_relay.py`: dual idle proof, verified `/new` or `/clear`, Turn-1 `HANDOFF.md` pin, and `ConversationService` ticket rename; fails closed `rc=2` `API_PIPELINE_PROTECTED` on `opencode` & `--mode vessel` seats).
- **Incremental 768-Dim Ingestion & 4-OS CI Gate (`#154`, `#164`, `#195`, `#200`):** `bootstrap_brain.py` aborts pre-mutation on offline/partial outages (`--allow-lexical-only` opt-in `#156`), keys cached vectors on `(session_id, sha256, provider:model)` (`--reembed`), and runs incremental delete+add upserts (`optimize()` in `aim clean` + `>=200` reader-safe auto-compaction). `251` tests run across Ubuntu (`3.10`/`3.12`), macOS (`3.12`), and Windows (`3.12`) under `-W error::DeprecationWarning`, `ruff`, `--cov-fail-under=52` (`57.43%`), `pip-audit` (`requirements.txt` & `requirements.lock`), and full-history `gitleaks`.

---

## 4. IMPLEMENTATION STRATEGY
Follow strict GitOps workflow for any future tasks:
1. `./aim bug "Title" --context "..." --failure "..." --intent "..."` to create a structured issue.
2. `./aim projects in-progress <id>` (Board is `#7` via local `CONFIG.json`)
3. `./aim fix <id>`
4. Work in the `workspace/issue-<id>` worktree.
5. `./aim push "Fix: ..."` (Ensure `git add` is used for untracked files).
6. `../../aim promote` (from inside clean `workspace/issue-<id>`) followed by `./aim prune-remote --confirm --include-local` after CI is green.
7. `./aim projects done <id>`

---

## 5. THE CRITICAL TRAPS & WARNINGS
> **⚠️ EPISTEMIC / OPERATIONAL WARNINGS**
- **Worktree Mandate & Memory-State Exemption:** NEVER code on `main` — always use `aim fix <id>`. Living Agent Memory (`memory-wiki/**` and `HANDOFF.md`) is exempt: stage only `git add memory-wiki/` and/or `git add HANDOFF.md` (never `git add .` or `git commit -a`), commit, `git pull --rebase --autostash origin main`, and push directly to `origin/main` with zero prompts. Keep `HANDOFF.md <= 16 KB` (`./aim compact-handoff --check`, `#214`).
- **Mid-Session `/aim-memory-wiki` & Closeout `/aim-handoff`:** `/aim-memory-wiki` saves mid-session checkpoints directly to `main`; `/aim-handoff` runs the Step 1 Auto-Wiki Delta Check on `memory-wiki/log.md`, updates `HANDOFF.md`, and pushes both atomically.
- **Blackbox & Audit Mandates:** Seal every session before exit (`./aim agy-blackbox --session-id <uuid>`). Never close issues or claim success if GitHub Actions 4-OS CI or `gitleaks` is red.
- **Untracked File Safeguard:** `cmd_push` runs `git add -u` by default and warns on untracked files; use `git add <explicit_files>` or `aim push --include-untracked`.
- **Consumer `.gitignore` & Atomic Launchers:** Downstream projects never track `joshua_os/` or root launchers (`aim`, `aim.ps1`, `aim.cmd`). Always replace launchers via `os.replace(tmp, dst)` (never in-place `shutil.copy2`) to avoid Bash inode byte-offset shifts during `./aim update`.
- **Onboarding `AGENTS.md` & Zero-GitOps Vessel Purity (`#103`, `#213`):** Keep `templates/default_AGENTS.md` byte-identical to root `AGENTS.md` (`test_aim_init_never_truncates_agents_md_to_stub`) and `joshua_os/BOOTSTRAP.md == templates/BOOTSTRAP.md`. Inside `--mode vessel` seats, `DEVELOPER_ONLY_MANUALS` (`11` manuals) must stay pruned from both `joshua_os_docs/` and `memory_lance` (`test_issue_213_vessel_handbook_and_doc_hygiene.py`).
- **Legacy `aim-agy_os/` Migration:** Copy updated `joshua_os/.aim_core/config_utils.py` *before* running `./aim update` on pre-`joshua_os` repos.
- **Strict OS Kernel Scope & Dedicated `aim-ecosystem` Agent:** Keep `aim-joshua/memory-wiki/` and `HANDOFF.md` strictly scoped to the OS kernel. Never edit `~/aim-ecosystem/README.md` directly — route catalog updates via `amail send --from aim-joshua --to aim-ecosystem`.
- **Reader-Safe Indexing, Unmocked CLI Gate & Shared Engine (`#141`, `#150`):** Never run `./aim clean --immediate` while sibling agents hold open `mcp_lancedb.py` stdio readers (use `./aim index` or reader-safe `./aim clean`). Every new CLI route requires unmocked subprocess `pytest` coverage. Never register project-local `mcp_lancedb.py` paths — always use `~/.aim/engine` (`./aim engine sync --force --skip-deps` after `.aim_core/` edits; `./aim engine rollback` restores `engine.prev`).
- **OpenCode Skills ≠ Slash Commands & Pure API Continuity Boundary (`#217`):** Use `opencode debug skill` and `@<id>` in plain text (`handoff_pulse_generator.py` is `./aim handoff`, not `aim-handoff`). Never wire `opencode` or `--mode vessel` API seats into `./aim relay` or `tmux` paste scripts (`rc=2` `API_PIPELINE_PROTECTED`); keep `BatonRelayStore` / native API rollover pure and restrict `./aim relay` strictly to locked OAuth TUI CLIs (`agy`, `claude`, `codex`, `grok`).
- **Public Repo Redaction Gate (`JOSH-042`):** `tests/test_v1_1_2_remediation.py` enforces zero-leak checks across tracked files for raw host user paths and private client/brand tokens. Never write private project names or raw `/home/<user>` paths into `HANDOFF.md`, `memory-wiki/`, or public GitHub issues.
- **Windows `aim.cmd` Self-Delete & LF Parity (`#135`, `#183`, `#214`):** Keep `(goto) 2>nul &` in `aim.cmd` and keep UTF-8 env assignments *after* `(goto) 2>nul &`. Use `newline="\n"` in atomic file writers so byte budgets match identically on Windows and POSIX.
- **Telemetry & Log Test Isolation (`#148`, `#177`):** `tests/conftest.py` isolates `AIM_ENGINE_ROOT`, `AIM_TELEMETRY_PATH`, and `AIM_LOG_PATH` (note: `test_issue_127` imports `.aim_core` from a temp consumer dir if run before `test_i*`, so evict non-`_CORE_DIR` `sys.modules` entries in `conftest.py` when touching test fixtures); never write test logs to `~/.aim/`.
- **PyPI Trusted Publishing & Partial-Upgrade Guards (`#159`, `#192`, `#202`):** Release via `release.yml` (bump all 5 version locations, re-bake `default_lance`, tag `vX.Y.Z`, push tag — never manual `twine upload`). Guard optional `.aim_core` imports in `aim_cli.py`/`aim_doctor.py` (`aim_logging`, `process_utils`, `aim_vessel`, `vessel_backup`, `context_budget`) with `try/except ImportError` for partial consumer upgrades.
- **Fail-Closed Offline Index (`#156`, `#195`):** `./aim index` aborts before mutating LanceDB when embeddings are offline (`rc=1`); pass `--allow-lexical-only` only when FTS-only recall is intentional.
- **Retired Standalone Forks & External Projects (`#208`–`#211`):** `aim-vessel`, `aim-claude`, `aim-grok`, `aim-antigravity`, `aim-opencode`, and the private vessel DNA fork are cold-bundled (`~/aim_legacy_archive/cold_vault_20270101_epic208/`) and archived on GitHub. Side projects (`~/aim-agents/flow-creator`, `aim-trajectory`, `aim-grammar`, `aim-qa`) remain external to `aim-joshua`.

---

## 6. KEY PATHS
- `~/aim-joshua/aim`, `aim.ps1`, `aim.cmd` & `joshua_os/install*.{sh,ps1}` (Launchers & Cross-Platform Installers)
- `~/aim-joshua/joshua_os/.aim_core/aim_cli.py`, `aim_init.py`, `bootstrap_install.py`, `aim_projects.py`, `aim_engine.py`, `register_mcp.py`
- `~/aim-joshua/joshua_os/.aim_core/aim_vessel.py`, `vessel/`, `vessel_backup.py`, `context_budget.py`, `mode_switcher.py`, `aim_relay.py`, `aim_config.py`, & `templates/{VESSEL_OS,vessel_*}.md` (`#208`–`#217`)
- `~/aim-joshua/joshua_os/.aim_core/mcp_lancedb.py`, `retriever.py`, `lance_backend.py`, `bootstrap_brain.py`, `mcp_telemetry.py`, `recall_hook.py`
- `~/aim-joshua/joshua_os/.aim_core/blackbox_vault.py`, `aim_logging.py`, `process_utils.py`, `aim_demo.py` & `joshua_os/scripts/launch_bwrap.sh`
- `~/aim-joshua/pyproject.toml`, `SECURITY.md`, `joshua_os/requirements.txt`, `joshua_os/requirements.lock`, `Makefile`, `benchmarks/`, & `tests/` (`251` tests)
- `~/aim-joshua/memory-wiki/` & `~/.aim/engine/` (Shared MCP Engine) + `$AIM_MAILBOX_DIR` (A-Mail Maildir)

---

## 7. THE FULL PICTURE / WHAT COMES AFTER
`aim-joshua` `v1.11.1` (Pass 20 `A+`) + `#213`–`#217` (Vessel handbook/11-manual pruning, `context_budget.py`, lossless `./aim mode` + Cockpit TUI, and OAuth-TUI-only `./aim relay` protecting pure API/`opencode`/`BatonRelayStore` seats) are green on `main` (`2af236c4`). Remaining **Epic `#142` P2/P3** queue: `#174`–`#176` (CLI `--json` / `engine doctor`), `#171`/`#172`/`#179` (`WHY.md` & integration recipes), `#160`–`#162`/`#178` (OCI/Docker & MCP Registry), `#165` (installer E2E), and `#158` (`semantic_pruning_threshold` cleanup). Keep `#143` strictly approval-gated (`git bundle` first).

---

## 8. OPERATOR PREFERENCES
- **Worktree Discipline:** Explicit adherence to `git worktree` isolation is non-negotiable (`aim fix`).
- **Kanban Discipline:** All tasks must be claimed natively via `aim projects in-progress`.
- **Phase-Boundary Handoffs:** Execute `/aim-handoff` at the completion of every phase of Epic `#208`.
- **CLI-Agnosticism:** Ensure all features gracefully degrade so headless, non-MCP agents can still operate the OS.
- **Elevated Operator Role:** When interacting with the Operator, NEVER ask for syntax or mechanical help. Only ping the Operator for high-level "taste", design, or business logic decisions.
- **Outcome-Oriented Directives:** Do not demand prescriptive step-by-step paths from the Operator. Solve the fuzzy problem autonomously.

---

## 9. IMMEDIATE NEXT STEPS
1. Run `amail check aim-joshua --inject --quiet` and `./aim projects board --status "In Progress"` to confirm clean inbox and `0` `aim-joshua` in-progress items on Project `#7` (note: if booting on a Turn-1 pinned `HANDOFF.md`, reply with a compact `<=10`-line Pinned Mission Digest first).
2. Ask the Operator whether to roll `#216`/`#217` (`aim_relay.py`) across the `66` downstream WSL2+Win11 workspaces next or pick up a remaining **Epic `#142` P2/P3** slice (`#174`–`#176` CLI `--json` / `engine doctor`, `#171`/`#179` `WHY.md` & Developer vs `--mode vessel` recipes, or `#160`/`#161`/`#178` Docker/MCP Registry), then claim via `./aim projects in-progress <id>` and spawn `./aim fix <id>`.
3. Keep `#143` strictly gated on explicit Operator approval + a verified pre-rewrite `git bundle` backup.
