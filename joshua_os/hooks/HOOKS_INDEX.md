# J.O.S.H.U.A. Hooks Index (`joshua_os/hooks/`)

This directory contains lifecycle hook scripts dispatched via `joshua_os/.aim_core/aim_router.py` (with bounded full-pipe `>64KB` stdin reading and `AIM_HOOK_TIMEOUT` child process timeouts, default `5s`, `#198`) when registered in Antigravity (`settings.json`). `aim_cli.ensure_hooks_mapped()` automatically heals stale or relocated `VENV_PYTHON` paths across Antigravity 2.0 and legacy CLI roots.

## Active Hooks
- **[cognitive_mantra.py](./cognitive_mantra.py) (`AfterTool`):** The Anti-Drift Shield. Parses `.json` and `.jsonl` transcripts (`#198`), tracks autonomous tool-call counts per session in a 128-entry LRU state map (`joshua_os/hooks/.state/cognitive_mantra_state.json`, gitignored), and periodically injects a `<MANTRA>` reminder reinforcing root `AGENTS.md` mandates during extended execution loops.
