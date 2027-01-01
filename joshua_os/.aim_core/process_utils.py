"""Shared subprocess execution helper with per-command default timeouts (#149).

Prevents hung ``git``, ``gh``, ``pip``, or helper processes from freezing an
agent session indefinitely. Python's ``subprocess.run(..., timeout=...)`` kills
the child process on expiry before raising ``subprocess.TimeoutExpired``;
``run_cmd`` logs and reports the timeout clearly to ``stderr`` before re-raising.
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any, Sequence

DEFAULT_TIMEOUTS: dict[str, int] = {
    "git": 120,
    "gh": 60,
    "pip": 900,
    "pip3": 900,
    "uv": 900,
    "venv": 300,
    "tmux": 15,
    "dpkg": 30,
    "icacls": 30,
    "codex": 120,
}
FALLBACK_TIMEOUT: int = 120

_UNSET = object()


def _command_tool_name(cmd: Sequence[str] | str) -> str:
    """Return a normalized lowercase tool name for timeout lookup (#149, #200)."""
    if isinstance(cmd, str):
        parts = cmd.strip().split()
    else:
        parts = [str(p) for p in cmd]
    if not parts:
        return ""

    base = os.path.basename(parts[0]).lower()
    for ext in (".exe", ".cmd", ".bat", ".sh"):
        if base.endswith(ext):
            base = base[: -len(ext)]
            break

    # Detect `python -m pip ...` and Windows `py -3 -m pip ...` invocations as pip/venv (#200).
    if base.startswith("python") or base == "py":
        for idx in range(1, len(parts) - 1):
            if parts[idx] == "-m":
                mod = parts[idx + 1].lower()
                if mod in DEFAULT_TIMEOUTS:
                    return mod
                break
    return base


def resolve_timeout(cmd: Sequence[str] | str, timeout: float | None | object = _UNSET) -> float | None:
    """Resolve timeout seconds for ``cmd`` (pass ``timeout=None`` to explicitly disable)."""
    if timeout is not _UNSET:
        return timeout  # type: ignore[return-value]
    tool = _command_tool_name(cmd)
    return DEFAULT_TIMEOUTS.get(tool, FALLBACK_TIMEOUT)


def run_cmd(
    cmd: Sequence[str] | str,
    *,
    timeout: float | None | object = _UNSET,
    **kwargs: Any,
) -> subprocess.CompletedProcess:
    """Run ``cmd`` via ``subprocess.run`` with per-command default timeouts.

    On timeout, the timed-out process is killed by ``subprocess.run``, an error
    is logged and written to ``stderr``, and ``subprocess.TimeoutExpired`` is
    re-raised so callers never hang silently.
    """
    resolved = resolve_timeout(cmd, timeout=timeout)
    try:
        return subprocess.run(cmd, timeout=resolved, **kwargs)
    except subprocess.TimeoutExpired as exc:
        cmd_display = cmd if isinstance(cmd, str) else " ".join(str(p) for p in cmd)
        try:
            from aim_logging import log_swallowed

            log_swallowed(f"process_utils.run_cmd.timeout({resolved}s): {cmd_display}", exc)
        except Exception:
            pass
        print(
            f"[ERROR] Command timed out after {resolved}s (process killed): {cmd_display}",
            file=sys.stderr,
        )
        raise
