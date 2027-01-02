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

### 3. Two-Lane Session Continuity Boundary (`#216`, `#217`)
- **Lane 1 — API-Native Harnesses (`opencode`) & `--mode vessel` API Seats (Zero `tmux` Scripting):** Direct API runtimes, `opencode`, and `--mode vessel` Autopilot seats use native API session/prompt control and `BatonRelayStore` (`prepare_baton_handoff` + SQLite WAL `conversations.db`) — **never** `./aim relay` (`./aim relay` fails closed with `rc=2` `API_PIPELINE_PROTECTED` on `opencode` and `--mode vessel` seats).
- **Lane 2 — Locked OAuth TUI CLIs Only (`agy`, `claude`, `codex`, `grok`):** On POSIX `tmux` (or Antigravity `ConversationService` on Windows 10/11), instead of spawning random new `tmux` session names (which orphan `aim-connect` and `amail` bindings) or blindly sleeping, run **`./aim relay`** (`./aim relay --dry-run --json` to preview) as the final action of the turn and immediately stop calling tools:
  1. **Pre-Flight Gate:** Enforces the OAuth-TUI-only boundary (`rc=2` on `opencode` / API seats), validates `HANDOFF.md` (auto-compacting if over budget), seals Blackbox, titles the outgoing session with completed ticket numbers (`[#217] ...`), and aborts fail-closed (`rc=2`) if the foreground pane dropped to a raw shell (`bash`/`zsh`/`pwsh`).
  2. **Verified Reset & Turn-1 Pin:** Detached supervisor waits for 2 consecutive idle checks (`ConversationService` `RUN_STATE_IDLE` + `tmux capture-pane`), sends `/new` (or `/clear` on Claude/Grok) with post-reset verification & retries, pastes `HANDOFF.md` directly into Turn 1 with swallowed-`Enter` retries, titles the incoming session, and logs `joshua_os/archive/relay/last_relay.json` (`./aim relay status --json`).
  3. **Turn-1 Digest Response:** When booting on a Turn-1 pinned `HANDOFF.md`, reply with a compact `<=10`-line **Pinned Mission Digest** (never echo the full `16 KB` document twice).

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
