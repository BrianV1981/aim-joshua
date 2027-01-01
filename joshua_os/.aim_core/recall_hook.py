#!/usr/bin/env python3
"""Fast, fail-closed, opt-in prompt-submit auto-recall hook & harness installer (Issue #185).

Design guarantees:
- Lexical-first by default (zero network/HTTP embedding calls on the hot prompt path).
- Strict noise suppression: short/trivial prompts, confirmations, slash commands, low-confidence
  hits (`< --min-score`), missing project DB (`#141` fail-closed), timeouts, or
  `AIM_NO_AUTO_RECALL=1` all emit 0 bytes on stdout and exit 0.
- Non-destructive multi-harness hook installer (`agy`, `claude`, `codex`, `opencode`) supporting
  `--dry-run` and `--uninstall` without clobbering third-party hooks or user settings.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
from typing import Any

_CORE_DIR = os.path.dirname(os.path.abspath(__file__))
if _CORE_DIR not in sys.path:
    sys.path.insert(0, _CORE_DIR)

HOOK_ENTRY_NAME = "aim-recall-hook"
SUPPORTED_HARNESSES = ("agy", "claude", "codex", "opencode")

_TRIVIAL_CONFIRMATIONS = frozenset(
    {
        "approved",
        "confirm",
        "confirmed",
        "continue",
        "do it",
        "go",
        "go ahead",
        "good",
        "hi",
        "hello",
        "k",
        "lgtm",
        "looks good",
        "n",
        "no",
        "nope",
        "ok",
        "okay",
        "proceed",
        "run it",
        "ship",
        "ship it",
        "sounds good",
        "sure",
        "thank you",
        "thanks",
        "thx",
        "y",
        "yep",
        "yes",
    }
)


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _is_home_or_fs_root(path_str: str) -> bool:
    if not path_str:
        return True
    norm = os.path.abspath(os.path.expanduser(path_str)).rstrip("/\\")
    if not norm or re.match(r"^[A-Za-z]:$", norm):
        return True
    home_norm = os.path.abspath(os.path.expanduser("~")).rstrip("/\\")
    if (norm.lower() == home_norm.lower()) if os.name == "nt" else (norm == home_norm):
        return True
    abs_raw = os.path.abspath(path_str)
    return os.path.dirname(abs_raw) == abs_raw


def _read_stdin_fast(*, first_byte_timeout: float = 0.05, max_bytes: int = 512 * 1024) -> str:
    """Drain piped hook stdin quickly without hanging on idle or TTY stdin."""
    if sys.stdin is None or sys.stdin.closed:
        return ""
    try:
        if sys.stdin.isatty():
            return ""
    except Exception:
        pass

    if os.name != "nt":
        try:
            import select

            fd = sys.stdin.fileno()
            if not select.select([fd], [], [], first_byte_timeout)[0]:
                return ""
            chunks: list[bytes] = []
            total = 0
            while total < max_bytes:
                chunk = os.read(fd, min(65536, max_bytes - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if not select.select([fd], [], [], 0.02)[0]:
                    break
            return b"".join(chunks).decode("utf-8", errors="replace")
        except Exception:
            pass

    holder: list[str] = []

    def _reader() -> None:
        try:
            raw_buf = getattr(sys.stdin, "buffer", None)
            if raw_buf is not None:
                holder.append((raw_buf.read(max_bytes) or b"").decode("utf-8", errors="replace"))
            else:
                holder.append(sys.stdin.read(max_bytes) or "")
        except Exception:
            pass

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    t.join(timeout=0.25)
    return holder[0] if holder else ""


def _extract_prompt_from_payload(data: Any) -> str:
    if isinstance(data, str):
        return data
    if not isinstance(data, dict):
        return ""
    for key in ("prompt", "user_prompt", "userPrompt", "query", "text", "message", "content"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val
    inp = data.get("input")
    if isinstance(inp, str) and inp.strip():
        return inp
    if isinstance(inp, dict):
        for key in ("prompt", "user_prompt", "text", "content"):
            val = inp.get(key)
            if isinstance(val, str) and val.strip():
                return val
    evt = data.get("event")
    if isinstance(evt, dict):
        for key in ("prompt", "text", "content"):
            val = evt.get(key)
            if isinstance(val, str) and val.strip():
                return val
    msgs = data.get("messages")
    if isinstance(msgs, list):
        for item in reversed(msgs):
            if isinstance(item, dict) and str(item.get("role") or "").lower() in ("user", "human", ""):
                cval = item.get("content") or item.get("text")
                if isinstance(cval, str) and cval.strip():
                    return cval
    return ""


def _extract_cwd_from_payload(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    for key in ("cwd", "workspace", "workspace_root", "workspaceRoot", "project_dir", "projectDir"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _should_suppress_prompt(raw_prompt: str) -> bool:
    """Return True when a prompt is trivial, short, a slash command, or conversational filler (#185)."""
    cleaned = " ".join((raw_prompt or "").strip().split())
    if len(cleaned) < 12:
        return True
    if cleaned.startswith("/"):
        return True
    normalized = cleaned.lower().strip(".!?,:;\"'()[]{}")
    if normalized in _TRIVIAL_CONFIRMATIONS:
        return True
    if not re.search(r"[A-Za-z0-9]{3,}", cleaned):
        return True
    return False


def _resolve_strict_project_db(workspace_path: str | None) -> tuple[str | None, str]:
    """Resolve `<workspace>/joshua_os/memory_lance` fail-closed without importing FastMCP (#141, #185)."""
    explicit = os.environ.get("AIM_MEMORY_DB", "").strip()
    if explicit:
        norm = os.path.normpath(os.path.abspath(os.path.expanduser(explicit)))
        if os.path.isdir(norm):
            return norm, _format_db_display(norm)
        return None, ""

    ws = (workspace_path or os.environ.get("AIM_WORKSPACE_ROOT", "").strip() or os.getcwd()).strip()
    if not ws or _is_home_or_fs_root(ws):
        return None, ""

    abs_ws = os.path.abspath(os.path.expanduser(ws))
    local_db = os.path.normpath(os.path.join(abs_ws, "joshua_os", "memory_lance"))
    if os.path.isdir(local_db):
        return local_db, _format_db_display(local_db)
    return None, ""


def _format_db_display(db_path: str) -> str:
    p = Path(db_path)
    if p.name == "memory_lance" and p.parent.name == "joshua_os" and p.parent.parent.name:
        return f"{p.parent.parent.name}/joshua_os/memory_lance"
    return p.name or "memory_lance"


def _format_recall_block(
    hits: list[dict],
    *,
    db_display: str,
    mode: str,
    max_chars: int,
) -> str:
    """Render compact `<aim-auto-recall ...>` snippet strictly bounded to `max_chars` (#185)."""
    from blackbox_vault import redact_secrets

    if not hits:
        return ""

    footer = "</aim-auto-recall>"
    effective_cap = max(160, int(max_chars))

    rendered_entries: list[str] = []
    for idx in range(len(hits)):
        candidate_count = idx + 1
        header = f'<aim-auto-recall db="{db_display}" hits="{candidate_count}" mode="{mode}">'
        shell_len = len(header) + len(footer) + 2  # newlines around body
        remaining_budget = effective_cap - shell_len - sum(len(e) + 1 for e in rendered_entries)
        if remaining_budget < 48:
            break

        hit = hits[idx]
        src = str(hit.get("filename") or hit.get("source_db") or hit.get("session_id") or "[Wiki/Docs]")
        score = float(hit.get("score", 0.0) or 0.0)
        line1 = f"[{candidate_count}] Source: {src} (score: {score:.2f})"
        raw_text = redact_secrets(str(hit.get("content") or ""))
        clean_text = " ".join(raw_text.replace("---", " ").split())

        snippet_budget = remaining_budget - len(line1) - 1
        if snippet_budget < 16:
            break
        if len(clean_text) > snippet_budget:
            snippet = clean_text[: max(1, snippet_budget - 1)].rstrip() + "…"
        else:
            snippet = clean_text
        rendered_entries.append(f"{line1}\n{snippet}")

    if not rendered_entries:
        return ""

    final_header = f'<aim-auto-recall db="{db_display}" hits="{len(rendered_entries)}" mode="{mode}">'
    body = "\n".join(rendered_entries)
    block = f"{final_header}\n{body}\n{footer}"
    if len(block) > effective_cap:
        # Final hard safety clamp preserving closing tag
        keep = max(0, effective_cap - len(final_header) - len(footer) - 3)
        block = f"{final_header}\n{body[:keep].rstrip()}…\n{footer}"
    return block


def build_recall_hook_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aim recall-hook",
        description="Fast lexical-first prompt-submit auto-recall hook (#185)",
    )
    parser.add_argument("--prompt", type=str, default=None, help="User prompt text (reads hook JSON from stdin when omitted)")
    parser.add_argument("--top-k", type=int, default=3, help="Maximum high-confidence snippets to inject (default: 3)")
    parser.add_argument("--min-score", type=float, default=0.55, help="Minimum normalized relevance score (default: 0.55)")
    parser.add_argument("--max-chars", type=int, default=1800, help="Hard character cap on injected block (default: 1800)")
    parser.add_argument("--timeout-ms", type=int, default=150, help="Hard query execution timeout in milliseconds (default: 150)")
    parser.add_argument("--hybrid", action="store_true", help="Opt into hybrid vector + BM25 scoring instead of lexical-first")
    parser.add_argument("--json", action="store_true", help="Emit JSON output when hits qualify (empty stdout when suppressed)")
    parser.add_argument(
        "--format",
        choices=("text", "json", "agy"),
        default="text",
        help="Output envelope ('agy' emits {} on silence for Antigravity router compatibility)",
    )
    return parser


def _emit_silent(fmt: str) -> int:
    if fmt == "agy":
        print("{}")
    return 0


def run_recall_hook(argv: list[str] | None = None, *, cwd: str | None = None) -> int:
    """Execute fail-closed prompt-submit auto-recall; never exits non-zero into a user prompt (#185)."""
    t0 = time.perf_counter()
    try:
        parser = build_recall_hook_parser()
        args = parser.parse_args(argv)
    except SystemExit:
        return 0

    out_fmt = "json" if args.json else args.format
    if _env_flag("AIM_NO_AUTO_RECALL"):
        return _emit_silent(out_fmt)

    payload_cwd: str | None = None
    if args.prompt is not None:
        prompt_text = args.prompt
    else:
        raw_stdin = _read_stdin_fast()
        if not raw_stdin or not raw_stdin.strip():
            return _emit_silent(out_fmt)
        stripped = raw_stdin.strip()
        if stripped.startswith("{"):
            try:
                parsed = json.loads(stripped)
                prompt_text = _extract_prompt_from_payload(parsed)
                payload_cwd = _extract_cwd_from_payload(parsed)
            except json.JSONDecodeError:
                prompt_text = stripped
        else:
            prompt_text = stripped

    if _should_suppress_prompt(prompt_text):
        return _emit_silent(out_fmt)

    effective_ws = cwd or payload_cwd or os.environ.get("AIM_WORKSPACE_ROOT", "").strip() or os.getcwd()
    db_path, db_display = _resolve_strict_project_db(effective_ws)
    if not db_path:
        return _emit_silent(out_fmt)

    top_k = max(1, min(10, int(args.top_k or 3)))
    min_score = max(0.0, float(args.min_score))
    max_chars = max(160, int(args.max_chars or 1800))
    timeout_sec = max(0.01, float(args.timeout_ms or 150) / 1000.0)
    lexical_only = not bool(args.hybrid)
    mode = "hybrid" if args.hybrid else "lexical"

    try:
        import lance_backend  # noqa: F401 - load PyArrow/LanceDB C extensions before query execution timer
        import retriever
    except Exception:
        return _emit_silent(out_fmt)

    result_box: list[list[dict]] = []
    error_box: list[BaseException] = []

    def _worker() -> None:
        try:
            hits = retriever.perform_search_internal(
                prompt_text,
                top_k=max(top_k * 2, 6),
                db_path=db_path,
                include_sessions=True,
                lexical_only=lexical_only,
            )
            result_box.append(hits or [])
        except BaseException as exc:  # pragma: no cover - defensive fail-closed hook boundary
            error_box.append(exc)

    worker = threading.Thread(target=_worker, daemon=True)
    worker.start()
    worker.join(timeout=timeout_sec)
    if worker.is_alive() or error_box or not result_box:
        return _emit_silent(out_fmt)

    all_hits = result_box[0]
    qualifying = [
        h for h in all_hits if float(h.get("score", 0.0) or 0.0) >= min_score
    ][:top_k]

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    top_score = max((float(r.get("score", 0.0) or 0.0) for r in all_hits), default=0.0)
    try:
        from mcp_telemetry import record_query

        record_query(
            via="hook",
            query=prompt_text,
            hits=len(qualifying),
            latency_ms=elapsed_ms,
            db_path=db_path,
            project=effective_ws,
            top_k=top_k,
            top_score=top_score,
            mode=mode,
            fail_closed=False,
        )
    except Exception:
        pass

    if not qualifying:
        return _emit_silent(out_fmt)

    block = _format_recall_block(
        qualifying,
        db_display=db_display,
        mode=mode,
        max_chars=max_chars,
    )
    if not block:
        return _emit_silent(out_fmt)

    if out_fmt == "agy":
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {"additionalContext": block},
                },
                ensure_ascii=False,
            )
        )
    elif out_fmt == "json":
        payload = {
            "db": db_display,
            "mode": mode,
            "hits": [
                {
                    "source": str(h.get("filename") or h.get("source_db") or ""),
                    "source_type": str(h.get("source_type") or "wiki_docs"),
                    "score": round(float(h.get("score", 0.0) or 0.0), 4),
                    "content": str(h.get("content") or ""),
                }
                for h in qualifying
            ],
            "context": block,
            "hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit",
                "additionalContext": block,
            },
        }
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print(block)
    return 0


# ---------------------------------------------------------------------------
# Non-Destructive Multi-Harness Hook Installer (`./aim hooks install-recall`)
# ---------------------------------------------------------------------------


def _quote_cmd_part(part: str) -> str:
    return f'"{part}"' if (" " in part and not part.startswith('"')) else part


def _resolve_hook_invocation_command(home_dir: str | None = None) -> tuple[str, str]:
    """Return `(base_cmd, agy_cmd)` preferring the shared engine (`~/.aim/engine`) when installed."""
    py_exe = ""
    cli_script = ""
    try:
        import aim_engine

        eng_root = aim_engine.engine_root(home_dir=home_dir)
        if aim_engine.is_installed(eng_root):
            py_exe = aim_engine.venv_python_path(eng_root)
            cand_cli = os.path.join(aim_engine.engine_os_dir(eng_root), ".aim_core", "aim_cli.py")
            if os.path.isfile(cand_cli):
                cli_script = cand_cli
    except Exception:
        pass

    if not py_exe or not cli_script:
        from config_utils import OS_ROOT, resolve_venv_python

        py_exe = resolve_venv_python(OS_ROOT)
        cand_cli = os.path.join(OS_ROOT, ".aim_core", "aim_cli.py")
        cli_script = cand_cli if os.path.isfile(cand_cli) else os.path.join(_CORE_DIR, "aim_cli.py")

    prefix = f"{_quote_cmd_part(os.path.abspath(py_exe))} {_quote_cmd_part(os.path.abspath(cli_script))} recall-hook"
    return prefix, f"{prefix} --format agy"


def _is_recall_hook_entry(hook_obj: Any) -> bool:
    if not isinstance(hook_obj, dict):
        return False
    if hook_obj.get("name") == HOOK_ENTRY_NAME:
        return True
    cmd = str(hook_obj.get("command") or "")
    return "recall-hook" in cmd or "recall_hook.py" in cmd


def _resolve_harness_targets(harness: str, home: Path) -> list[tuple[str, Path, str]]:
    """Return `(harness_id, config_path, event_name)` entries for requested harness(es)."""
    if harness == "agy":
        paths: list[Path] = []
        for cand in (home / ".gemini" / "antigravity" / "settings.json", home / ".gemini" / "settings.json"):
            if cand.is_file():
                paths.append(cand)
        if not paths:
            if (home / ".gemini" / "antigravity").is_dir():
                paths.append(home / ".gemini" / "antigravity" / "settings.json")
            else:
                paths.append(home / ".gemini" / "settings.json")
        return [("agy", p, "BeforeAgent") for p in paths]
    if harness == "claude":
        return [("claude", home / ".claude" / "settings.json", "UserPromptSubmit")]
    if harness == "codex":
        return [("codex", home / ".codex" / "hooks.json", "UserPromptSubmit")]
    if harness == "opencode":
        return [("opencode", home / ".config" / "opencode" / "hooks.json", "UserPromptSubmit")]
    raise ValueError(f"Unsupported harness '{harness}' (choose from {', '.join(SUPPORTED_HARNESSES)}, all, auto)")


def _detect_hook_harnesses(home: Path) -> list[str]:
    detected: list[str] = []
    if (home / ".gemini").is_dir() or shutil.which("agy"):
        detected.append("agy")
    if (home / ".claude").is_dir() or (home / ".claude.json").is_file() or shutil.which("claude"):
        detected.append("claude")
    if (home / ".codex").is_dir() or shutil.which("codex"):
        detected.append("codex")
    if (home / ".config" / "opencode").is_dir() or shutil.which("opencode"):
        detected.append("opencode")
    return detected or ["agy"]


def _write_json_preserving_mode_and_symlink(path: Path, data: dict) -> None:
    target = Path(os.path.realpath(path)) if path.is_symlink() else path
    mode = 0o600
    if target.exists():
        try:
            mode = stat.S_IMODE(target.stat().st_mode) or 0o600
        except OSError:
            mode = 0o600
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
        try:
            os.chmod(tmp_name, mode)
        except OSError:
            pass
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise


def manage_recall_hooks(
    *,
    harnesses: list[str],
    home_dir: str | None = None,
    uninstall: bool = False,
    dry_run: bool = False,
) -> list[dict]:
    """Install or uninstall `aim-recall-hook` non-destructively across harnesses (#185)."""
    home = Path(os.path.expanduser(home_dir)) if home_dir else Path.home()
    std_cmd, agy_cmd = _resolve_hook_invocation_command(home_dir=str(home))
    actions: list[dict] = []

    targets: list[tuple[str, Path, str]] = []
    for h in harnesses:
        targets.extend(_resolve_harness_targets(h, home))

    for h_name, cfg_path, event_name in targets:
        if uninstall and not cfg_path.is_file():
            actions.append({"harness": h_name, "path": str(cfg_path), "status": "noop"})
            continue

        if cfg_path.is_file():
            raw = cfg_path.read_text(encoding="utf-8")
            if not raw.strip():
                data: dict[str, Any] = {}
            else:
                try:
                    parsed = json.loads(raw)
                except json.JSONDecodeError as exc:
                    print(
                        f"[WARN] Skipping {cfg_path}: non-standard JSON/JSONC preserved ({exc})",
                        file=sys.stderr,
                    )
                    actions.append({"harness": h_name, "path": str(cfg_path), "status": "skipped_corrupt"})
                    continue
                if not isinstance(parsed, dict):
                    print(
                        f"[WARN] Skipping {cfg_path}: top-level JSON is not an object",
                        file=sys.stderr,
                    )
                    actions.append({"harness": h_name, "path": str(cfg_path), "status": "skipped_corrupt"})
                    continue
                data = parsed
        else:
            data = {}

        hooks_map = data.get("hooks")
        if not isinstance(hooks_map, dict):
            hooks_map = {}
            data["hooks"] = hooks_map

        existing_groups = hooks_map.get(event_name)
        if not isinstance(existing_groups, list):
            existing_groups = []

        kept_groups: list[Any] = []
        removed_any = False
        for grp in existing_groups:
            if isinstance(grp, dict) and isinstance(grp.get("hooks"), list):
                rem = [entry for entry in grp["hooks"] if not _is_recall_hook_entry(entry)]
                if len(rem) != len(grp["hooks"]):
                    removed_any = True
                if rem:
                    grp_copy = dict(grp)
                    grp_copy["hooks"] = rem
                    kept_groups.append(grp_copy)
            elif _is_recall_hook_entry(grp):
                removed_any = True
            else:
                kept_groups.append(grp)

        cmd_to_use = agy_cmd if h_name == "agy" else std_cmd
        if uninstall:
            if kept_groups:
                hooks_map[event_name] = kept_groups
            else:
                hooks_map.pop(event_name, None)
            status = "uninstalled" if removed_any else "noop"
        else:
            kept_groups.append(
                {
                    "hooks": [
                        {
                            "name": HOOK_ENTRY_NAME,
                            "type": "command",
                            "command": cmd_to_use,
                        }
                    ]
                }
            )
            hooks_map[event_name] = kept_groups
            status = "updated" if removed_any else "installed"

        if dry_run:
            verb = "Would uninstall" if uninstall else "Would install"
            print(f"[DRY-RUN] {verb} {HOOK_ENTRY_NAME} ({event_name}) in {cfg_path}")
            actions.append({"harness": h_name, "path": str(cfg_path), "status": f"dry_run_{status}"})
            continue

        if status != "noop":
            _write_json_preserving_mode_and_symlink(cfg_path, data)
        label = "Uninstalled" if uninstall else "Installed"
        print(f"[OK] {label} {HOOK_ENTRY_NAME} ({event_name}) -> {cfg_path}")
        actions.append({"harness": h_name, "path": str(cfg_path), "status": status})

    return actions


def inspect_recall_hooks_status(home_dir: str | None = None) -> list[dict]:
    home = Path(os.path.expanduser(home_dir)) if home_dir else Path.home()
    report: list[dict] = []
    for h_name in SUPPORTED_HARNESSES:
        for _, cfg_path, event_name in _resolve_harness_targets(h_name, home):
            installed = False
            if cfg_path.is_file():
                try:
                    data = json.loads(cfg_path.read_text(encoding="utf-8") or "{}")
                    groups = ((data.get("hooks") or {}).get(event_name) or []) if isinstance(data, dict) else []
                    for grp in groups if isinstance(groups, list) else []:
                        entries = grp.get("hooks", []) if isinstance(grp, dict) else []
                        if any(_is_recall_hook_entry(e) for e in entries):
                            installed = True
                            break
                except Exception:
                    installed = False
            report.append(
                {
                    "harness": h_name,
                    "event": event_name,
                    "path": str(cfg_path),
                    "installed": installed,
                }
            )
    return report


def run_hooks_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aim hooks", description="Manage opt-in J.O.S.H.U.A. harness hooks (#185)")
    sub = parser.add_subparsers(dest="hooks_command")

    inst = sub.add_parser("install-recall", help="Install or uninstall opt-in prompt-submit auto-recall hook")
    inst.add_argument(
        "--harness",
        default="auto",
        help="Target harness: agy|claude|codex|opencode|all|auto (or comma-separated list)",
    )
    inst.add_argument("--uninstall", action="store_true", help="Remove aim-recall-hook while preserving other hooks")
    inst.add_argument("--dry-run", action="store_true", help="Preview hook config changes without writing files")
    inst.add_argument("--home", default=None, help="Override HOME directory (for testing)")

    stat_p = sub.add_parser("status", help="Show prompt-submit recall hook installation status across harnesses")
    stat_p.add_argument("--home", default=None, help="Override HOME directory")
    stat_p.add_argument("--json", action="store_true", help="Output JSON array")

    args = parser.parse_args(argv)
    cmd = args.hooks_command or "status"

    if cmd == "status":
        rows = inspect_recall_hooks_status(home_dir=getattr(args, "home", None))
        if getattr(args, "json", False):
            print(json.dumps(rows, indent=2))
        else:
            print("--- A.I.M. RECALL HOOK STATUS ---")
            for r in rows:
                badge = "INSTALLED" if r["installed"] else "NOT INSTALLED"
                print(f"  [{badge:<13}] {r['harness']:<10} ({r['event']}) -> {r['path']}")
        return 0

    raw_h = (args.harness or "auto").strip().lower()
    home_path = Path(os.path.expanduser(args.home)) if args.home else Path.home()
    if raw_h == "auto":
        selected = _detect_hook_harnesses(home_path)
    elif raw_h == "all":
        selected = list(SUPPORTED_HARNESSES)
    else:
        selected = [part.strip() for part in raw_h.split(",") if part.strip()]
        invalid = [s for s in selected if s not in SUPPORTED_HARNESSES]
        if invalid:
            print(
                f"[ERROR] Unsupported harness(es): {', '.join(invalid)} "
                f"(valid: {', '.join(SUPPORTED_HARNESSES)}, all, auto)",
                file=sys.stderr,
            )
            return 2

    manage_recall_hooks(
        harnesses=selected,
        home_dir=args.home,
        uninstall=bool(args.uninstall),
        dry_run=bool(args.dry_run),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(run_recall_hook())
