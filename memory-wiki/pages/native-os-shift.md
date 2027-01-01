# Native OS Shift & GitOps Worktree Enforcement

J.O.S.H.U.A. has shifted from a mandatory "bubblewrapped" sandbox architecture to a native, universally accessible OS framework.

## Key Changes
- **Optional Sandboxing:** `bwrap` is now strictly an optional security feature for multi-tenant isolation, rather than the default development environment.
- **GitOps Worktree Protocol:** The official method for workspace isolation and parallel agent execution is now `git worktree`.
  - `aim fix <issue_id>` spawns an isolated physical worktree.
  - `aim promote` archives `main`, merges the dev branch, and cleanly tears down the worktree.
- **Side-Effect-Free Launcher Entrypoints (`#127`, `#135`, `#183`, `#199`):** Root launchers (`./aim`, `aim.ps1`, `aim.cmd`) resolve the active `joshua_os/venv` (with worktree `../../joshua_os/venv` fallback) and dispatch directly to `joshua_os/.aim_core/aim_cli.py` without executing hidden `git` commits against `$PWD` or leaking temporary UTF-8/Node environment overrides into the caller shell.
- **Public Scaffold Readiness & Cross-Platform Convergence (`v1.1.0`, #116):** The default `AGENTS.md` OS blueprint interactively prompts the user for their Operator Name upon initial deployment to ensure universal usability across all forks. With `v1.1.0` (`bootstrap_install.py`, `install*.sh` / `install*.ps1`, and multi-harness `register_mcp.py`), J.O.S.H.U.A. unified Linux, WSL, macOS, and native Windows 10/11 under a single **Tier 1 Universal Core** (see [Architecture](architecture.md) and [Operations](operations.md)), officially deprecating and archiving the standalone Windows prototype (`BrianV1981/agy-joshua`).
