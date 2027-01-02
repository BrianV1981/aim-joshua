# J.O.S.H.U.A. Handoff & Retrieval Protocols

This document formalizes the session closeout ("Agent Handoff") and LanceDB retrieval protocols across Linux, macOS, WSL, and Windows 10/11.

---

## The 3-Step Handoff Pipeline

When an agent's context window approaches capacity or a task shifts to a fresh session, execute an **Agent Handoff**:

### 1. Seal the Session into the Blackbox Vault
Before exiting the session, archive the raw session transcript into `<project_root>/archive/.raw_jsonl_blackbox/` using the harness-specific sealer:
- **Linux / macOS / WSL:** `./aim agy-blackbox --session-id <uuid>` (or `grok-blackbox`, `opencode-blackbox`, `codex-blackbox`)
- **Windows 10/11:** `.\aim.ps1 agy-blackbox --session-id <uuid>`

*(Note: Antigravity transcripts are resolved automatically across both Antigravity 2.0 `~/.gemini/antigravity/brain/` and legacy `~/.gemini/antigravity-cli/brain/`).*

### 2. Invoke `aim-handoff` (Auto-Wiki Delta + `HANDOFF.md`)
Invoke the `aim-handoff` skill to close out memory state in a single turn:
- **Step 1 — Idempotent Auto-Wiki Delta Check:** Inspect `memory-wiki/log.md` first. If session work or architectural decisions occurred since the last `/aim-memory-wiki` checkpoint, synthesize those updates into `memory-wiki/` (`index.md`, `log.md`, `pages/*.md`) and run `./aim index` (POSIX) or `.\aim.ps1 index` (Windows).
- **Step 2 — Surgical `HANDOFF.md` Update:** Append completed work to `§0` and update active mission/next steps (`0–9` template).
- **Step 3 — Direct-to-`main` Atomic Push:** Stage only explicit memory state and push directly to `origin/main` (when `origin` is configured) with zero prompts:
  ```bash
  git add memory-wiki/ HANDOFF.md
  git diff --cached --quiet || git commit -m "docs(handoff): update memory-wiki and HANDOFF.md for session closeout"
  git pull --rebase --autostash origin main
  git push origin main
  ```

### 3. Baton Pass
- **POSIX (`tmux`):** Optionally spawn or target a `tmux` session, paste the handoff prompt via `tmux load-buffer` + `tmux paste-buffer -p`, and submit `Enter` in a separate command (never send `Escape` before `Enter` in Antigravity 1.4.4+ / 2.0).
- **Windows 10/11 / IDE:** Leave `HANDOFF.md` ready at the repository root for the next session.

---

## Cross-Platform LanceDB Retrieval
1. **Primary (Native MCP):** Call the `search_lancedb` (or `recall_memory`) MCP tool (`joshua_os/.aim_core/mcp_lancedb.py`).
2. **Fallback (CLI):** Use the project wrapper (`./aim search "<query>"` on POSIX; `.\aim.ps1 search "<query>"` or `aim.cmd search "<query>"` on Windows) or the engine venv Python (`./joshua_os/venv/bin/python3 joshua_os/.aim_core/aim_cli.py search "<query>"` on POSIX; `.\joshua_os\venv\Scripts\python.exe joshua_os\.aim_core\aim_cli.py search "<query>"` on Windows — never bare `python3` on Windows).

---

## Autopilot Vessel Mode (`--mode vessel`) — Automatic `300k / 500k` Baton-Relay

> **Mode Boundary:** This `HANDOFF_PROTOCOL.md` manual applies to **Developer & Co-Agent Mode** and is automatically pruned from `--mode vessel` seats in favor of **`VESSEL_OS.md`**.

Inside an Autopilot Vessel seat (`--mode vessel`), agents **never** run `/aim-handoff`, `git push origin main`, or `tmux` baton commands. Instead, `BatonRelayStore` (`conversations.db`, Option-1A SQLite WAL + FTS5) tracks cumulative generation tokens automatically (`GEN #1 -> GEN #2 -> ...`):
- At **`300,000` tokens** (`WARN`, `handoff_armed=1`), the Vessel agent finishes answering the Operator and calls its built-in **`prepare_baton_handoff`** tool (`CoreMemoryToolpack`), sealing `GEN #N`, atomically writing secret-redacted `HANDOFF.md` + `.pending_baton_handoff.json` (with verbatim last-reply carryover), and opening `GEN #(N+1)` before the **`500,000`-token** hard cliff.
- All sealed and active generations remain searchable via **`search_conversation_history`**, while curated knowledge lives in `memory-wiki/` + lazy-loaded `joshua_os/memory_lance/`. See `VESSEL_OS.md` for the complete Vessel seat handbook.
