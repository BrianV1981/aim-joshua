# Testing, Validation & The TDD Reflex

This document defines the mandatory verification standards for all J.O.S.H.U.A. engine, CLI, and project code changes.

## 1. Zero Blind Output ("No Vibe Coding")
Generating code that "looks plausible" without executing real tests is strictly prohibited. Every bug fix, CLI route, path resolver, or RAG behavior change must be proven empirically before promotion to `main`.

## 2. The TDD Workflow & Quality Gates (`#164`, `#166`, `#200`)
1. **Reproduce First:** Write or extend an automated `pytest` test case under `tests/` that reproduces the bug or specifies the new contract (including real `stdio` and Streamable-HTTP `fastmcp.Client` E2E tests for MCP changes, and unmocked subprocess CLI tests for `./aim` subcommands).
2. **Implement Cleanly:** Apply surgical changes inside your isolated `workspace/issue-<id>` worktree.
3. **Run the Ruff Lint & Warning-Clean Coverage Gate:**
   ```bash
   # Linux / macOS / WSL
   ./joshua_os/venv/bin/python3 -m ruff check joshua_os tests benchmarks
   ./joshua_os/venv/bin/python3 -m pytest tests/ \
     --cov=joshua_os/.aim_core --cov=joshua_os/handoff \
     --cov-report=term --cov-fail-under=52 \
     -W error::DeprecationWarning

   # Windows 10/11 (PowerShell)
   .\joshua_os\venv\Scripts\python.exe -m pytest tests\ -W error::DeprecationWarning
   ```
4. **Measured Coverage Baseline & Ratchet (`#164`):**
   - **Suite Total (In-Process):** **`55.0%`** (`6,065 / 11,060` statements across `joshua_os/.aim_core` and `joshua_os/handoff`), plus unmocked subprocess CLI/stdio/HTTP E2E coverage across `aim_cli`, `mcp_lancedb`, `aim_demo`, `recall_hook`, `aim_router`, `maintenance`, and `handoff/cli`.
   - **Core Subsystem Baselines:** `handoff/blackbox_cron.py` (`92%`), `handoff/models.py` (`91%`), `process_utils.py` (`89%`), `aim_delegate.py` (`86%`), `lance_backend.py` (`83%`), `register_mcp.py` (`83%`), `aim_logging.py` (`82%`), `bootstrap_brain.py` (`76%`), `aim_demo.py` (`75%`), `retriever.py` (`72%`), `mcp_lancedb.py` (`71%`), `aim_engine.py` (`68%`), `blackbox_vault.py` (`68%`), `forensic_utils.py` (`68%`), `aim_cli.py` (`67%`), `aim_doctor.py` (`67%`).
   - **CI Ratchet:** Primary Linux `3.12` CI enforces `--cov-fail-under=52` (configured in `pyproject.toml` `[tool.coverage.report]`) and uploads `coverage.xml`. Ratchet `fail_under` upward as new unit tests land; never lower the floor.
5. **Cross-Platform CI Parity:** GitHub Actions (`.github/workflows/smoke-test.yml`) runs a 4-leg matrix (`ubuntu-latest` Python `3.10` & `3.12`, `macos-latest` `3.12`, `windows-latest` `3.12`) plus `ruff`, `pip-audit`, and full-history `gitleaks`. Never introduce POSIX-only path assumptions (`while current != '/':`, unguarded `fcntl`, GNU-only `sed -i`, or bare `python3` subprocesses on Windows).

## 3. Context Hygiene & Sprint Handoffs
Long-horizon agent sessions lose precision as context windows saturate. Treat complex multi-phase sprints as clean relays: checkpoint durable discoveries mid-session with `/aim-memory-wiki`, and when context pressure builds, seal the session (`./aim <vessel>-blackbox --session-id <id>`) and execute `/aim-handoff` to pass a verified `HANDOFF.md` to a fresh agent session.
