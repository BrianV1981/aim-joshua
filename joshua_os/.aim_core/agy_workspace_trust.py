#!/usr/bin/env python3
"""
Antigravity CLI workspace trust helper.

HARD TRUTH (verified 2026-07-15):
  - `agy --dangerously-skip-permissions` skips *tool* permission prompts, NOT the
    "Do you trust the contents of this project" folder gate.
  - Trust is stored in ~/.gemini/{antigravity,antigravity-cli}/settings.json → trustedWorkspaces[]
  - Matching is EXACT path (parent entry does NOT trust children).
  - UI is a list with "> Yes, I trust this folder" — send Enter only, not "y".

Every spawn of agy in a new cwd MUST call ensure_workspace_trusted(cwd) first.
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Iterable, List, Optional


def _candidate_settings_paths(home: Optional[Path] = None) -> List[Path]:
    h = home or Path(os.path.expanduser("~"))
    return [
        h / ".gemini" / "antigravity" / "settings.json",
        h / ".gemini" / "antigravity-cli" / "settings.json",
    ]


def _default_settings_path() -> Path:
    candidates = _candidate_settings_paths()
    for p in candidates:
        if p.is_file() or p.parent.is_dir():
            return p
    return candidates[0]


SETTINGS_PATH = _default_settings_path()
LEGACY_TRUSTED = Path(os.path.expanduser("~")) / ".gemini" / "trustedFolders.json"

TRUST_PROMPT_MARKERS = (
    "trust the contents",
    "trust this folder",
    "yes, i trust this folder",
    "do you trust",
)


def _normalize(path: str) -> str:
    return str(Path(path).expanduser().resolve())


def _load_settings(settings_file: Optional[Path] = None, *, for_write: bool = False) -> Optional[dict]:
    sf = settings_file or SETTINGS_PATH
    if not sf.is_file():
        return {"trustedWorkspaces": []}
    raw = sf.read_text(encoding="utf-8")
    if not raw.strip():
        return {"trustedWorkspaces": []}
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            if for_write:
                return None
            return {"trustedWorkspaces": []}
        return data
    except Exception:
        if for_write:
            return None
        return {"trustedWorkspaces": []}


def _atomic_write_json_preserving(path: Path, data: dict, *, default_mode: int = 0o600) -> None:
    target = Path(os.path.realpath(path)) if path.is_symlink() else path
    mode = default_mode
    if target.exists():
        try:
            mode = stat.S_IMODE(target.stat().st_mode) or default_mode
        except OSError:
            mode = default_mode
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_str = tempfile.mkstemp(dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
        try:
            os.chmod(tmp_str, mode)
        except OSError:
            pass
        os.replace(tmp_str, target)
    except Exception:
        if os.path.exists(tmp_str):
            try:
                os.unlink(tmp_str)
            except OSError:
                pass
        raise


def _save_settings(data: dict, settings_file: Optional[Path] = None) -> None:
    sf = settings_file or SETTINGS_PATH
    _atomic_write_json_preserving(sf, data, default_mode=0o600)


def list_trusted_workspaces() -> List[str]:
    seen: list[str] = []
    seen_set: set[str] = set()
    targets = [SETTINGS_PATH] + [p for p in _candidate_settings_paths() if p != SETTINGS_PATH]
    for sf in targets:
        data = _load_settings(sf)
        for x in (data.get("trustedWorkspaces") or []):
            s = str(x)
            if s and s not in seen_set:
                seen.append(s)
                seen_set.add(s)
    return seen


def is_workspace_trusted(path: str) -> bool:
    target = _normalize(path)
    trusted = {_normalize(p) for p in list_trusted_workspaces()}
    if target in trusted:
        return True
    # Also accept trailing-dot / trailing-slash variants already present
    for t in list(trusted):
        if t.rstrip("/.") == target.rstrip("/."):
            return True
    return False


def ensure_workspace_trusted(
    path: str,
    *,
    also_parents: bool = False,
    quiet: bool = False,
) -> bool:
    """
    Ensure exact path is in Antigravity (AGY 2.0 + legacy CLI) trustedWorkspaces.
    Returns True if already trusted or successfully added.
    """
    try:
        target = _normalize(path)
        if not os.path.isdir(target):
            # still register intended cwd (will be created by caller)
            os.makedirs(target, exist_ok=True)
            target = _normalize(path)

        to_add = [target]
        if also_parents:
            p = Path(target)
            home = Path(os.path.expanduser("~")).resolve()
            while p != p.parent:
                if p == home or p == Path("/"):
                    break
                to_add.append(str(p))
                p = p.parent

        candidates = _candidate_settings_paths()
        active_files = [sf for sf in candidates if sf.is_file() or sf.parent.is_dir()]
        if not active_files:
            active_files = [SETTINGS_PATH]

        any_changed = False
        for sf in active_files:
            data = _load_settings(sf, for_write=True)
            if data is None:
                if not quiet:
                    print(f"[TRUST] WARN skipping {sf}: invalid JSON or JSONC comments detected")
                continue
            tw = list(data.get("trustedWorkspaces") or [])
            tw_set = set(str(p) for p in tw)
            changed = False
            for p in to_add:
                p_res = str(Path(p).resolve())
                if p_res not in tw_set:
                    tw.append(p_res)
                    tw_set.add(p_res)
                    changed = True
            if changed:
                data["trustedWorkspaces"] = tw
                _save_settings(data, sf)
                any_changed = True
                if not quiet:
                    print(f"[TRUST] registered workspace(s) in {sf}: {to_add}")

        if not any_changed and not quiet:
            print(f"[TRUST] already trusted: {target}")

        # Keep legacy trustedFolders.json in sync (parent TRUST_FOLDER for home subtree)
        try:
            _sync_legacy_trusted_folders(target)
        except Exception:
            pass

        return True
    except Exception as e:
        if not quiet:
            print(f"[TRUST] WARN failed to update trustedWorkspaces: {e}")
        return False


def _sync_legacy_trusted_folders(path: str) -> None:
    """Best-effort: ensure ~/.gemini/trustedFolders.json notes the path without clobbering corrupt/JSONC files."""
    legacy_file = Path(os.path.expanduser("~")) / ".gemini" / "trustedFolders.json"
    if not legacy_file.parent.is_dir():
        return
    data = {}
    if legacy_file.is_file():
        raw = legacy_file.read_text(encoding="utf-8")
        if raw.strip():
            try:
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    return
                data = parsed
            except Exception:
                return
    data[str(Path(path).resolve())] = "TRUST_FOLDER"
    _atomic_write_json_preserving(legacy_file, data, default_mode=0o600)


def pane_shows_trust_prompt(text: str) -> bool:
    low = (text or "").lower()
    return any(m in low for m in TRUST_PROMPT_MARKERS)


def dismiss_trust_prompt_tmux(session_name: str, *, max_rounds: int = 20) -> bool:
    """
    If tmux pane shows trust UI, send Enter (Yes is pre-selected with '>').
    Do NOT send 'y' — this is a list, not a y/n prompt.
    Returns True if prompt was seen and dismissed (or gone).
    """
    dismissed = False
    for _ in range(max_rounds):
        try:
            result = subprocess.run(
                ["tmux", "capture-pane", "-p", "-J", "-t", session_name],
                capture_output=True,
                text=True,
                timeout=5,
            )
            out = result.stdout or ""
        except Exception:
            time.sleep(0.3)
            continue

        if pane_shows_trust_prompt(out):
            # Ensure selection on first item: Home/Up then Enter
            subprocess.run(
                ["tmux", "send-keys", "-t", session_name, "Escape"],
                capture_output=True,
                timeout=5,
            )
            time.sleep(0.1)
            # Up a few times to be on first option
            for _u in range(3):
                subprocess.run(
                    ["tmux", "send-keys", "-t", session_name, "Up"],
                    capture_output=True,
                    timeout=5,
                )
            time.sleep(0.1)
            subprocess.run(
                ["tmux", "send-keys", "-t", session_name, "Enter"],
                capture_output=True,
                timeout=5,
            )
            dismissed = True
            time.sleep(0.5)
            continue

        if dismissed:
            return True
        # never saw prompt
        if "Antigravity" in out or "❯" in out or "Enter your" in out:
            return True
        time.sleep(0.3)
    return dismissed


def prepare_agy_spawn(cwd: str, *, quiet: bool = False) -> str:
    """
    Call before every `tmux … agy` spawn. Returns normalized cwd.
    """
    cwd = _normalize(cwd)
    ensure_workspace_trusted(cwd, also_parents=False, quiet=quiet)
    return cwd


def main(argv: Optional[List[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="agy_workspace_trust.py",
        description="Register or check Antigravity CLI trustedWorkspaces entries.",
    )
    parser.add_argument(
        "--check",
        metavar="PATH",
        default=None,
        help="Check whether PATH is already trusted (exit 0 if trusted, 1 otherwise).",
    )
    parser.add_argument(
        "--also-parents",
        action="store_true",
        help="Also trust parent directories up to $HOME.",
    )
    parser.add_argument(
        "--quiet",
        "-q",
        action="store_true",
        help="Suppress informational stdout messages.",
    )
    parser.add_argument(
        "paths",
        nargs="*",
        help="Workspace directory path(s) to register as trusted.",
    )
    args = parser.parse_args(argv)

    if args.check is not None:
        trusted = is_workspace_trusted(args.check)
        if not args.quiet:
            print("trusted" if trusted else "NOT trusted", args.check)
        return 0 if trusted else 1

    if not args.paths:
        parser.print_usage()
        return 2

    for p in args.paths:
        ensure_workspace_trusted(p, also_parents=args.also_parents, quiet=args.quiet)
        if not args.quiet:
            print("ok", _normalize(p), "trusted=", is_workspace_trusted(p))
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
