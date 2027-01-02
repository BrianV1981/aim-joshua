# A.I.M. Engineering Handoff SOP (`HANDOFF.md`)

This document defines the strict, high-fidelity structure required for the project root `HANDOFF.md` file maintained via the `/aim-handoff` skill (superseding the legacy `REINCARNATION_GAMEPLAN.md` and `/reincarnate` pipeline).

## 1. The Rule of Epistemic Certainty & Auto-Wiki Delta
The outgoing agent must act as a precise tactician. The incoming agent will wake up with a blank context window, and `HANDOFF.md` + `memory-wiki/` are its link to the mission state:
*   **Step 1 — Idempotent Auto-Wiki Delta Check:** Before editing `HANDOFF.md`, inspect `memory-wiki/log.md`. If work or architectural decisions occurred since the last `/aim-memory-wiki` checkpoint, update `memory-wiki/` (`index.md`, `log.md`, `pages/*.md`) first.
*   **Step 2 — Surgical Update & Automated Rolling-Window Compaction (`#136`, `#214`):** Update `HANDOFF.md` in place using surgical line-level edits (`0–9` numbered sections; never overwrite from scratch with `write_file`). Routine handoffs prepend the completed session's row to `§0. COMPLETED WORK` without deleting active-release history. Both `./aim health` and `./aim doctor [--strict]` monitor `HANDOFF.md` against the `16 KB` (`~4,096` token) budget (`12 KB` auto-enforced on `--mode vessel` seats). Whenever `HANDOFF.md` exceeds budget, run **`./aim compact-handoff [--keep-recent 4] [--max-kb 16]`** (`context_budget.py`) to vault a byte-exact SHA-256 snapshot in `joshua_os/archive/handoff_snapshots/` (and optionally archive to GitHub Issue `#136`) while deterministically condensing older `§0` rows into a rolling-archive pointer and preserving `§1`–`§9` (`§5` critical traps) intact.
*   **Step 3 — Direct-to-`main` Atomic Push (Zero Prompts):** Stage only `git add memory-wiki/ HANDOFF.md`, commit, run `git pull --rebase --autostash origin main`, and push directly to `origin/main` without opening a GitHub Issue or spawning a worktree.

## 2. Mandatory `0–9` Handoff Structure
Every `HANDOFF.md` MUST contain the following 10 numbered sections (`0–9`):
*   **`0. COMPLETED WORK (DO NOT REVISIT)`**: Append-only table of completed session work (`Session | Work | Status`).
*   **`1. PROJECT IDENTITY`**: 1–3 sentences on the system and absolute paths to `memory-wiki/index.md` and core docs.
*   **`2. YOUR MISSION`**: Overarching goal and ordered Execution Queue for the incoming session.
*   **`3. DETAILED ANALYSIS / BREAKDOWN`**: Module-by-module technical depth and architectural invariants.
*   **`4. IMPLEMENTATION STRATEGY`**: Ordered GitOps/TDD workflow steps.
*   **`5. THE CRITICAL TRAPS & WARNINGS`**: Epistemic and operational landmines.
*   **`6. KEY PATHS`**: Canonical absolute paths for the repository.
*   **`7. THE FULL PICTURE / WHAT COMES AFTER`**: Post-mission roadmap.
*   **`8. OPERATOR PREFERENCES`**: Boundaries, proof standards, and multi-agent coordination rules.
*   **`9. IMMEDIATE NEXT STEPS`**: Imperative, ordered first commands for the incoming agent.
