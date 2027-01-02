#!/usr/bin/env python3
import argparse
from datetime import datetime
import hashlib
import hmac
import io
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
import urllib.parse
import urllib.request
import zipfile

# --- VENV BOOTSTRAP ---
os.environ.setdefault("NODE_OPTIONS", "--max-old-space-size=8192")
current_dir = os.path.dirname(os.path.abspath(__file__))
aim_root = os.path.dirname(current_dir)
venv_python = (
    os.path.join(aim_root, "venv", "Scripts", "python.exe")
    if os.name == "nt"
    else os.path.join(aim_root, "venv", "bin", "python3")
)

if (
    __name__ == "__main__"
    and os.path.exists(venv_python)
    and os.path.abspath(sys.executable) != os.path.abspath(venv_python)
):
    if os.name == "nt":
        sys.exit(subprocess.call([venv_python] + sys.argv))
    else:
        os.execv(venv_python, [venv_python] + sys.argv)

# --- CONFIG BOOTSTRAP ---
if current_dir not in sys.path:
    sys.path.insert(0, current_dir)
src_dir = os.path.join(aim_root, ".aim_core")
if os.path.isdir(src_dir) and src_dir not in sys.path:
    sys.path.insert(0, src_dir)

from config_utils import CONFIG, OS_ROOT, PROJECT_ROOT, resolve_venv_python
try:
    from aim_logging import log_swallowed
except ImportError:
    def log_swallowed(context, exc, **_kwargs):
        return None
try:
    from process_utils import run_cmd
except ImportError:
    def run_cmd(cmd, *, timeout=120, **kwargs):
        return subprocess.run(cmd, timeout=timeout, **kwargs)

BASE_DIR = PROJECT_ROOT
OS_DIR = OS_ROOT
CLI_NAME = os.path.basename(BASE_DIR)
VENV_PYTHON = resolve_venv_python(OS_DIR)
_PROJECT_CORE_DIR = os.path.join(OS_DIR, ".aim_core")
AIM_CORE_DIR = _PROJECT_CORE_DIR if os.path.isdir(_PROJECT_CORE_DIR) else current_dir


def _resolve_core_script(script_path: str) -> str:
    """Resolve core script path across vendored `joshua_os/.aim_core` and site-packages wheel installs (#193)."""
    if os.path.isfile(script_path):
        return script_path
    rel_from_core = os.path.basename(script_path)
    cand = os.path.join(current_dir, rel_from_core)
    if os.path.isfile(cand):
        return cand
    return script_path


def run_script(script_path, args):
    """Executes an A.I.M. Python script with the engine virtual environment."""
    resolved_script = _resolve_core_script(script_path)
    cmd = [VENV_PYTHON, resolved_script] + args
    script_timeout = None if os.path.basename(resolved_script) == "aim_config.py" else 900
    try:
        run_cmd(cmd, timeout=script_timeout, check=True)
    except subprocess.CalledProcessError as e:
        print(f"Error: Command '{' '.join(cmd)}' failed with exit code {e.returncode}", file=sys.stderr)
        sys.exit(e.returncode)


def cmd_core_memory(args):
    """Opens the CORE_MEMORY.md file in the user's default editor."""
    core_mem_file = os.path.join(OS_DIR, "continuity", "CORE_MEMORY.md")
    if not os.path.exists(core_mem_file):
        os.makedirs(os.path.join(OS_DIR, "continuity"), exist_ok=True)
        with open(core_mem_file, "w", encoding="utf-8") as f:
            f.write(
                "# A.I.M. Core Memory (RAM)\n\n"
                "*This file acts as the Agent's writable scratchpad across context windows.*\n\n"
                "- [Empty]\n"
            )

    import shlex

    raw_editor = (os.environ.get("EDITOR") or os.environ.get("VISUAL") or "").strip()
    default_editor = "notepad" if os.name == "nt" else "nano"
    try:
        editor_cmd = shlex.split(raw_editor, posix=(os.name != "nt")) if raw_editor else [default_editor]
    except ValueError:
        editor_cmd = [raw_editor] if raw_editor else [default_editor]
    if not editor_cmd:
        editor_cmd = [default_editor]
    if os.name == "nt":
        editor_cmd = [
            tok[1:-1] if len(tok) >= 2 and tok[0] == '"' and tok[-1] == '"' else tok
            for tok in editor_cmd
        ]
    rc = subprocess.call(editor_cmd + [core_mem_file])
    if rc != 0:
        sys.exit(rc)


def cmd_status(args):
    """Displays the current A.I.M. operational pulse."""
    candidates = [
        os.path.join(OS_DIR, ".aim_core", "temp", "CURRENT_PULSE.md"),
        os.path.join(OS_DIR, "continuity", "CURRENT_PULSE.md"),
        os.path.join(PROJECT_ROOT, "continuity", "CURRENT_PULSE.md"),
    ]
    status_file = next((p for p in candidates if os.path.isfile(p)), None)
    if status_file:
        with open(status_file, "r", encoding="utf-8") as f:
            print(f.read())
    else:
        print(
            "Error: CURRENT_PULSE.md not found. Run 'aim handoff' / 'aim pulse' to generate "
            f"(looked under {candidates[0]}).",
            file=sys.stderr,
        )
        sys.exit(1)


def cmd_search(args):
    """Dispatches to retriever.py."""
    query = " ".join(args.query)
    retriever_args = [query]
    if args.top_k:
        retriever_args += ["--top-k", str(args.top_k)]
    if args.full:
        retriever_args += ["--full"]
    if args.session:
        retriever_args += ["--session", args.session]
    if getattr(args, "json", False):
        retriever_args += ["--json"]
    if getattr(args, "no_sessions", False):
        retriever_args += ["--no-sessions"]
    run_script(os.path.join(AIM_CORE_DIR, "retriever.py"), retriever_args)


def cmd_map(args):
    """Prints the surgical Index of Keys."""
    run_script(os.path.join(AIM_CORE_DIR, "retriever.py"), ["--map"])


def cmd_index(args):
    """Dispatches to bootstrap_brain.py."""
    cmd_args = []
    if getattr(args, "dir", None):
        cmd_args.extend(["--dir", args.dir])
    if getattr(args, "allow_lexical_only", False):
        cmd_args.append("--allow-lexical-only")
    if getattr(args, "reembed", False):
        cmd_args.append("--reembed")
    run_script(os.path.join(AIM_CORE_DIR, "bootstrap_brain.py"), cmd_args)


def cmd_doctor(args):
    """Dispatches to aim_doctor.py to validate environment dependencies."""
    doctor_args = []
    if getattr(args, "fix", False):
        doctor_args.append("--fix")
    if getattr(args, "strict", False):
        doctor_args.append("--strict")
    if getattr(args, "timeout", None) is not None:
        doctor_args.extend(["--timeout", str(args.timeout)])
    run_script(os.path.join(AIM_CORE_DIR, "aim_doctor.py"), doctor_args)
    try:
        import aim_engine

        engine = aim_engine.status()
        tag = "[OK]" if engine["installed"] else "[WARN]"
        print(f"{tag} Shared MCP Engine: {engine['version']} ({engine['root']})")
        if not engine["installed"]:
            print("       Run './aim engine sync' to install one shared MCP engine for all projects.")
    except Exception as exc:
        log_swallowed("aim_cli.cmd_doctor.engine_status", exc)


def cmd_engine(args):
    """Manage the single shared versioned MCP engine (~/.aim/engine)."""
    import aim_engine

    action = getattr(args, "engine_command", None) or "status"
    engine_root = getattr(args, "engine_root", None)

    if action == "status":
        info = aim_engine.status(engine_root)
        print("--- SHARED MCP ENGINE ---")
        print(f"Root:    {info['root']}")
        print(f"Version: {info['version']}")
        print(f"Venv:    {info['venv'] or '[missing]'}")
        print(f"Script:  {info['script']}")
        print(f"Status:  {'OK' if info['installed'] else 'NOT INSTALLED'}")
        if not info["installed"]:
            print("Fix: ./aim engine sync")
        return

    if action == "serve":
        try:
            rc = aim_engine.serve_engine(
                root=engine_root,
                fallback_os_dir=OS_DIR,
                host=getattr(args, "host", "127.0.0.1"),
                port=int(getattr(args, "port", 8765)),
                transport=getattr(args, "transport", "streamable-http"),
            )
        except (ValueError, RuntimeError) as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            sys.exit(2)
        if rc:
            sys.exit(rc)
        return

    if action == "rollback":
        try:
            info = aim_engine.rollback(engine_root)
        except RuntimeError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            sys.exit(1)
        print(f"[SUCCESS] Rolled back shared MCP engine to {info['version']} at {info['root']}")
        try:
            import register_mcp

            touched = register_mcp.register_all_harnesses(engine_root=info["root"], force=True)
            print(f"[*] Re-registered search_lancedb for: {', '.join(touched) or '(no harnesses detected)'}")
        except Exception as exc:
            print(f"[WARN] Engine rolled back but harness re-registration failed: {exc}", file=sys.stderr)
        return

    info = aim_engine.install_engine(
        OS_DIR,
        root=engine_root,
        force=getattr(args, "force", False),
        build=not getattr(args, "skip_deps", False),
    )
    if not aim_engine.is_installed(info["root"]):
        print(
            f"[WARN] Engine code synced to {info['root']} but the venv is missing. "
            "Re-run without --skip-deps.",
            file=sys.stderr,
        )
        sys.exit(1)
    import register_mcp

    touched = register_mcp.register_all_harnesses(engine_root=info["root"], force=True)
    print(f"[SUCCESS] Shared MCP engine {info['version']} at {info['root']}")
    print(f"[*] Re-registered search_lancedb for: {', '.join(touched) or '(no harnesses detected)'}")


def cmd_health(args):
    """Dispatches to heartbeat.py."""
    run_script(os.path.join(AIM_CORE_DIR, "heartbeat.py"), [])


def cmd_demo(args):
    """Runs the self-contained 60-second J.O.S.H.U.A. turnkey proof (#170)."""
    demo_args = []
    if getattr(args, "offline", False):
        demo_args.append("--offline")
    if getattr(args, "keep", False):
        demo_args.append("--keep")
    if getattr(args, "dir", None):
        demo_args.extend(["--dir", args.dir])
    if getattr(args, "query", None):
        demo_args.extend(["--query", args.query])
    if getattr(args, "json", False):
        demo_args.append("--json")
    run_script(os.path.join(AIM_CORE_DIR, "aim_demo.py"), demo_args)


VESSEL_BLOCKED_GITOPS_COMMANDS = frozenset(
    {
        "fix",
        "promote",
        "push",
        "projects",
        "project",
        "prune-remote",
        "merge-batch",
        "bug",
        "bug-operator",
    }
)


def _is_active_vessel_workspace(workspace_dir: str) -> bool:
    """Return True when `workspace_dir` is an Autopilot (`--mode vessel`) seat (#210)."""
    try:
        from aim_vessel import is_vessel_workspace

        return bool(is_vessel_workspace(workspace_dir))
    except ImportError:
        return os.path.isfile(os.path.join(workspace_dir, "config", "vessel.json"))


def cmd_vessel(args):
    """Manage Autopilot ('Easy Mode') Vessel seats: init | status | doctor | search | backup (#208, #210)."""
    func = getattr(args, "func", None)
    if callable(func):
        try:
            rc = int(func(args))
        except Exception as exc:
            print(f"[ERROR] Vessel command failed: {exc}", file=sys.stderr)
            sys.exit(1)
        if rc != 0:
            sys.exit(rc)
        return
    print("[ERROR] Specify a vessel subcommand: init | status | doctor | search | backup", file=sys.stderr)
    sys.exit(2)


def cmd_relay(args):
    """Execute verified 5-stage in-place session relay, Turn-1 HANDOFF pinning, or ticket-tagged session rename (#216)."""
    try:
        from aim_relay import execute_relay_args
    except ImportError as exc:
        if getattr(args, "as_json", False):
            print(json.dumps({"ok": False, "error": f"aim_relay module unavailable: {exc}"}, indent=2))
        else:
            print(f"[ERROR] aim_relay module unavailable: {exc}", file=sys.stderr)
        sys.exit(1)
    rc = int(execute_relay_args(args, default_workspace=BASE_DIR))
    if rc != 0:
        sys.exit(rc)


def cmd_mode(args):
    """Inspect or losslessly switch workspace operating mode: developer <-> auto (vessel) (#215)."""
    try:
        from mode_switcher import execute_mode_args
    except ImportError as exc:
        if getattr(args, "as_json", False):
            print(json.dumps({"ok": False, "error": f"mode_switcher module unavailable: {exc}"}, indent=2))
        else:
            print(f"[ERROR] mode_switcher module unavailable: {exc}", file=sys.stderr)
        sys.exit(1)
    rc = int(execute_mode_args(args, default_workspace=BASE_DIR))
    if rc != 0:
        sys.exit(rc)


def cmd_seat_backup(args):
    """Create, verify, or restore SQLite-safe & rclone-crypt encrypted Vessel seat backups (#210)."""
    try:
        from vessel_backup import execute_seat_backup_args
    except ImportError as exc:
        print(f"[ERROR] vessel_backup module unavailable: {exc}", file=sys.stderr)
        sys.exit(1)
    try:
        rc = int(execute_seat_backup_args(args, default_seat=BASE_DIR))
    except Exception as exc:
        print(f"[ERROR] Seat backup failed: {exc}", file=sys.stderr)
        sys.exit(1)
    if rc != 0:
        sys.exit(rc)


def cmd_compact_handoff(args):
    """Deterministically vault a verbatim SHA-256 snapshot and compact HANDOFF.md within context budgets (#214)."""
    try:
        from context_budget import (
            compact_vessel_seat_files,
            compact_workspace_handoff,
            detect_workspace_mode,
            inspect_context_budgets,
        )
    except ImportError as exc:
        print(f"[ERROR] context_budget module unavailable: {exc}", file=sys.stderr)
        sys.exit(1)

    max_bytes = int(args.max_kb * 1024) if getattr(args, "max_kb", None) else None
    if getattr(args, "check", False):
        report = inspect_context_budgets(BASE_DIR, max_handoff_bytes=max_bytes)
        if getattr(args, "json", False):
            print(json.dumps(report, indent=2))
        elif report["within_budget"]:
            print(
                f"[OK] Context budgets healthy ({report['total_prompt_bytes'] / 1024.0:.1f} KB / "
                f"~{report['total_prompt_tokens']:,} tokens)."
            )
        else:
            print(
                f"[WARN] Context budget exceeded: {', '.join(report['over_budget_files'])}. "
                "Run './aim compact-handoff' to vault a verbatim snapshot and compact.",
                file=sys.stderr,
            )
        sys.exit(0 if report["within_budget"] else 1)

    mode = detect_workspace_mode(BASE_DIR)
    explicit_path = getattr(args, "path", None)
    if mode == "vessel" and not explicit_path:
        v_report = compact_vessel_seat_files(
            BASE_DIR,
            max_handoff_bytes=max_bytes,
            dry_run=bool(getattr(args, "dry_run", False)),
        )
        if getattr(args, "json", False):
            print(json.dumps(v_report, indent=2))
        else:
            if not v_report["actions"]:
                print("[OK] Vessel seat files are already within context budgets.")
            else:
                for act in v_report["actions"]:
                    print(
                        f"[COMPACTED] {act['file']}: {act['before_bytes']:,} -> {act['after_bytes']:,} bytes"
                        + (f" (snapshot: {act.get('snapshot_path')})" if act.get("snapshot_path") else "")
                    )
        sys.exit(0 if v_report["within_budget"] else 1)

    try:
        result = compact_workspace_handoff(
            BASE_DIR,
            handoff_path=explicit_path,
            keep_recent_rows=int(getattr(args, "keep_recent", 4)),
            max_bytes=max_bytes,
            dry_run=bool(getattr(args, "dry_run", False)),
        )
    except Exception as exc:
        print(f"[ERROR] Handoff compaction failed: {exc}", file=sys.stderr)
        sys.exit(1)

    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
    else:
        if not result["compacted"]:
            print(
                f"[OK] HANDOFF.md is already compact ({result['after_bytes'] / 1024.0:.1f} KB / "
                f"~{result['after_tokens_est']:,} tokens)."
            )
        else:
            prefix = "[DRY-RUN]" if result["dry_run"] else "[COMPACTED]"
            print(
                f"{prefix} HANDOFF.md: {result['before_bytes'] / 1024.0:.1f} KB (~{result['before_tokens_est']:,} tokens) "
                f"-> {result['after_bytes'] / 1024.0:.1f} KB (~{result['after_tokens_est']:,} tokens)"
            )
            if result.get("snapshot_path"):
                print(f"  Verbatim SHA-256 snapshot vaulted at: {result['snapshot_path']}")
            if not result["within_budget"] and result.get("remaining_over_budget_reason"):
                print(
                    "  [NOTE] §0 history is compacted; Sections §1-§9 prose was preserved intact and exceeds --max-kb."
                )


def cmd_projects(args):
    """GitHub Projects (kanban) GitOps — thin wrapper over aim_projects.py / gh project."""
    from aim_projects import main as projects_main

    fwd = []
    if getattr(args, "projects_owner", None):
        fwd += ["--owner", args.projects_owner]
    if getattr(args, "projects_number", None) is not None:
        fwd += ["--number", str(args.projects_number)]
    if getattr(args, "projects_status_field", None):
        fwd += ["--status-field", args.projects_status_field]
    if getattr(args, "projects_repo", None):
        fwd += ["--repo", args.projects_repo]

    action = getattr(args, "projects_command", None)
    if not action:
        projects_main([])
        return

    fwd.append(action)

    if action == "board":
        if getattr(args, "board_status", None):
            fwd += ["--status", args.board_status]
        if getattr(args, "board_limit", None) is not None:
            fwd += ["--limit", str(args.board_limit)]
        if getattr(args, "board_json", False):
            fwd.append("--json")
    elif action in ("in-progress", "done", "ready", "todo", "blocked", "view"):
        if getattr(args, "issue", None) is None:
            print(f"Usage: {CLI_NAME} projects {action} <issue_number>", file=sys.stderr)
            sys.exit(1)
        fwd.append(str(args.issue))
    elif action == "set":
        if getattr(args, "issue", None) is None or not getattr(args, "set_status", None):
            print(f"Usage: {CLI_NAME} projects set <issue_number> <status>", file=sys.stderr)
            sys.exit(1)
        fwd += [str(args.issue), args.set_status]

    projects_main(fwd)


def _format_issue_body(title: str, context: str, failure: str, intent: str) -> str:
    body = f"## Description\n{title}\n\n"
    if context or failure or intent:
        body += "### 🧠 Commander's Intent\n"
        if context:
            body += f"**Context:**\n{context}\n\n"
        if failure:
            body += f"**The Goal/Failure:**\n{failure}\n\n"
        if intent:
            body += f"**Action Items:**\n{intent}\n\n"
    else:
        body += "*No explicit Commander's Intent provided.*\n\n"
    return body


def cmd_bug(args):
    """Creates a structured GitHub Issue using the gh CLI (strict agent-driven mode)."""
    print("--- A.I.M. ISSUE TRACKER ---")
    title = args.title

    context = getattr(args, "context", "").strip()
    failure = getattr(args, "failure", "").strip()
    intent = getattr(args, "intent", "").strip()

    if not (context or failure or intent):
        print("\n[MANDATE VIOLATION] Commander's Intent Required.", file=sys.stderr)
        print(
            "You MUST pass explicit context flags (--context, --failure, --intent) when calling 'aim bug'.",
            file=sys.stderr,
        )
        sys.exit(1)

    body = _format_issue_body(title, context, failure, intent)
    try:
        print("\n[1/1] Dispatching to GitHub CLI...")
        label = "enhancement" if "feature" in title.lower() or "epic" in title.lower() else "bug"
        run_cmd(["gh", "issue", "create", "--title", title, "--body", body, "--label", label], check=True)
        print(f"[SUCCESS] {label.capitalize()} ticket created. Run '{CLI_NAME} fix <id>' to branch out.")
    except FileNotFoundError:
        print(f"[ERROR] GitHub CLI ('gh') is not installed. Install 'gh' to use '{CLI_NAME} bug'.", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"[ERROR] Failed to create issue: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_bug_operator(args):
    """Creates a structured GitHub Issue using the gh CLI with interactive prompts for operators."""
    print("--- A.I.M. ISSUE TRACKER (Operator Mode) ---")
    title = args.title

    context = getattr(args, "context", "").strip()
    failure = getattr(args, "failure", "").strip()
    intent = getattr(args, "intent", "").strip()

    if not (context or failure or intent):
        print("\n[MANDATE] Commander's Intent Required.")
        try:
            context = input("\n1. The Context (What were you trying to do? Reference files/architecture): ").strip()
            failure = input("\n2. The Failure/Goal (Exact error strings or capability required): ").strip()
            intent = input("\n3. Action Items (Step-by-step implementation plan): ").strip()
        except EOFError:
            print("[ERROR] Interactive input unavailable; pass --context, --failure, and --intent.", file=sys.stderr)
            sys.exit(1)

    if not (context or failure or intent):
        print("[ERROR] At least one of --context, --failure, or --intent is required.", file=sys.stderr)
        sys.exit(1)

    body = _format_issue_body(title, context, failure, intent)
    try:
        print("\n[1/1] Dispatching to GitHub CLI...")
        label = "enhancement" if "feature" in title.lower() or "epic" in title.lower() else "bug"
        run_cmd(["gh", "issue", "create", "--title", title, "--body", body, "--label", label], check=True)
        print(f"[SUCCESS] {label.capitalize()} ticket created. Run '{CLI_NAME} fix <id>' to branch out.")
    except FileNotFoundError:
        print(f"[ERROR] GitHub CLI ('gh') is not installed. Install 'gh' to use '{CLI_NAME} bug-operator'.", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"[ERROR] Failed to create issue: {e}", file=sys.stderr)
        sys.exit(1)


_VALID_FIX_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _validate_fix_id(raw_id: str) -> str:
    """Validate worktree issue/task ID against path traversal and git ref injection (#199)."""
    clean = str(raw_id or "").strip()
    if not clean or ".." in clean or not _VALID_FIX_ID_RE.match(clean):
        raise ValueError(
            f"Invalid issue/task ID {raw_id!r}. Use 1-64 alphanumeric, '.', '_', or '-' characters (no '..' or slashes)."
        )
    return clean


def _detect_default_branch(repo_dir: str) -> str:
    """Resolve repository default branch ('main' or 'master') via exact ref match (#199)."""
    res = run_cmd(
        ["git", "for-each-ref", "--format=%(refname:short)", "refs/heads/"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    local_refs = {ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()}
    if "master" in local_refs and "main" not in local_refs:
        return "master"
    return "main"


def cmd_fix(args):
    """Spawns a Git Worktree for a specific Issue or task ID."""
    try:
        issue_id = _validate_fix_id(args.id)
    except ValueError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
    branch_name = f"fix/issue-{issue_id}"
    workspace_base = os.path.realpath(os.path.join(PROJECT_ROOT, "workspace"))
    worktree_path = os.path.join(PROJECT_ROOT, "workspace", f"issue-{issue_id}")
    if os.path.commonpath([workspace_base, os.path.realpath(worktree_path)]) != workspace_base:
        print(f"[ERROR] Worktree path escaped workspace directory: {worktree_path!r}", file=sys.stderr)
        sys.exit(1)
    print(f"--- A.I.M. FACTORY FLOOR (Issue #{issue_id}) ---")
    head_chk = run_cmd(
        ["git", "rev-parse", "--verify", "HEAD"],
        cwd=BASE_DIR,
        capture_output=True,
        text=True,
    )
    if head_chk.returncode != 0:
        print(
            f"[ERROR] Repository at '{BASE_DIR}' has no commits yet (unborn HEAD).\n"
            f"Create an initial commit first (e.g., 'git add README.md .gitignore && git commit -m \"Initial commit\"') "
            f"before running '{CLI_NAME} fix {issue_id}'.",
            file=sys.stderr,
        )
        sys.exit(1)
    try:
        run_cmd(["git", "worktree", "add", worktree_path, "-b", branch_name], cwd=BASE_DIR, check=True)

        # Copy gitignored local CONFIG.json into the worktree (nested joshua_os/.aim_core + flat .aim_core fallback)
        nested_src = os.path.join(PROJECT_ROOT, "joshua_os", ".aim_core", "CONFIG.json")
        flat_src = os.path.join(PROJECT_ROOT, ".aim_core", "CONFIG.json")
        if os.path.isfile(nested_src):
            dest_dir = os.path.join(worktree_path, "joshua_os", ".aim_core")
            os.makedirs(dest_dir, exist_ok=True)
            shutil.copy2(nested_src, os.path.join(dest_dir, "CONFIG.json"))
        if os.path.isfile(flat_src):
            dest_dir = os.path.join(worktree_path, ".aim_core")
            os.makedirs(dest_dir, exist_ok=True)
            shutil.copy2(flat_src, os.path.join(dest_dir, "CONFIG.json"))

        print(f"[SUCCESS] Worktree created at {worktree_path} on branch {branch_name}")
        print(f"[ACTION] To start working, run: cd workspace/issue-{issue_id}")
        print(f"[ACTION] When ready to merge, commit all worktree changes and run: {CLI_NAME} promote")
    except Exception as e:
        print(f"[ERROR] Failed to create worktree: {e}", file=sys.stderr)
        sys.exit(1)


def _list_active_worktree_branches(repo_dir: str) -> set[str]:
    """Return branch names currently checked out across any git worktree of `repo_dir`."""
    active: set[str] = set()
    res = run_cmd(
        ["git", "worktree", "list", "--porcelain"],
        cwd=repo_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return active
    for line in (res.stdout or "").splitlines():
        if line.startswith("branch refs/heads/"):
            active.add(line[len("branch refs/heads/") :].strip())
    return active


def cmd_prune_remote(args):
    """Prunes remote tracking (and optional local) archive-* and fix/issue-* branches that have no open PRs."""
    print("--- A.I.M. REMOTE BRANCH PRUNE ---")
    include_local = bool(getattr(args, "include_local", False))
    try:
        has_origin = (
            run_cmd(
                ["git", "remote", "get-url", "origin"],
                cwd=BASE_DIR,
                capture_output=True,
                text=True,
                check=False,
            ).returncode
            == 0
        )
        if has_origin:
            run_cmd(
                ["git", "fetch", "--prune", "origin"],
                cwd=BASE_DIR,
                capture_output=True,
                text=True,
                check=False,
            )

        result = run_cmd(["git", "branch", "-r"], cwd=BASE_DIR, capture_output=True, text=True, check=True)
        branches = [b.strip() for b in result.stdout.split("\n") if b.strip() and "->" not in b]

        open_prs = set()
        pr_result = run_cmd(
            ["gh", "pr", "list", "--state", "open", "--limit", "1000", "--json", "headRefName"],
            cwd=BASE_DIR,
            capture_output=True,
            text=True,
        )
        if pr_result.returncode == 0:
            try:
                pr_data = json.loads(pr_result.stdout)
                open_prs = {pr["headRefName"] for pr in pr_data}
            except Exception as exc:
                log_swallowed("aim_cli.cmd_prune_remote.parse_open_prs", exc)
        else:
            if getattr(args, "confirm", False):
                print("[ERROR] Could not fetch open PRs from GitHub. Aborting unsafe remote prune.", file=sys.stderr)
                sys.exit(1)
            else:
                print("[WARNING] Could not fetch open PRs from GitHub. Proceeding with dry-run listing.")

        to_delete = []
        skipped = []
        for b in branches:
            if b.startswith("origin/archive-") or b.startswith("origin/fix/issue-"):
                branch_name = b.replace("origin/", "", 1)
                if branch_name in open_prs:
                    skipped.append(branch_name)
                else:
                    to_delete.append(branch_name)

        local_to_delete = []
        if include_local:
            active_wt_branches = _list_active_worktree_branches(BASE_DIR)
            loc_res = run_cmd(
                ["git", "for-each-ref", "--format=%(refname:short)", "refs/heads/"],
                cwd=BASE_DIR,
                capture_output=True,
                text=True,
                check=True,
            )
            for lb in (ln.strip() for ln in loc_res.stdout.splitlines() if ln.strip()):
                if lb in ("main", "master") or lb in active_wt_branches or lb in open_prs:
                    continue
                if lb.startswith("archive-") or lb.startswith("fix/issue-"):
                    local_to_delete.append(lb)

        if skipped:
            print(f"[INFO] Skipping {len(skipped)} branches that have open PRs:")
            for b in skipped:
                print(f"  - [PROTECTED] {b}")

        if not to_delete and not local_to_delete:
            print("[INFO] No stale remote branches found to delete.")
            return

        if to_delete:
            print(f"\n[INFO] Found {len(to_delete)} stale remote branches:")
            for b in to_delete:
                print(f"  - {b}")

        if local_to_delete:
            print(f"\n[INFO] Found {len(local_to_delete)} stale local branches:")
            for lb in local_to_delete:
                print(f"  - [LOCAL] {lb}")

        if not getattr(args, "confirm", False):
            print("\n[DRY RUN] Run with --confirm to delete these branches.")
            return

        failed = 0
        if to_delete:
            print("\n[ACTION] Deleting branches from origin...")
            for branch in to_delete:
                try:
                    run_cmd(
                        ["git", "push", "origin", "--delete", branch],
                        cwd=BASE_DIR,
                        capture_output=True,
                        text=True,
                        check=True,
                    )
                    print(f"  [DELETED] {branch}")
                except subprocess.CalledProcessError as e:
                    failed += 1
                    print(f"  [ERROR] Failed to delete {branch}: {e.stderr.strip()}", file=sys.stderr)

        if local_to_delete:
            print("\n[ACTION] Deleting stale local branches...")
            for lb in local_to_delete:
                try:
                    run_cmd(
                        ["git", "branch", "-D", lb],
                        cwd=BASE_DIR,
                        capture_output=True,
                        text=True,
                        check=True,
                    )
                    print(f"  [DELETED LOCAL] {lb}")
                except subprocess.CalledProcessError as e:
                    failed += 1
                    print(f"  [ERROR] Failed to delete local branch {lb}: {e.stderr.strip()}", file=sys.stderr)

        if failed:
            sys.exit(1)
        print("\n[SUCCESS] Remote cleanup complete.")
    except SystemExit:
        raise
    except Exception as e:
        print(f"\n[ERROR] Failed to prune remote branches: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_promote(args):
    """Safely archives default branch, merges current dev worktree branch, and cleans up the worktree."""
    print("--- A.I.M. PHASE PROMOTION ---")
    try:
        current_dir = os.getcwd()
        wt_top = run_cmd(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=current_dir,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        worktree_root = os.path.abspath(wt_top)

        common_dir = run_cmd(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=worktree_root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        repo_root = os.path.dirname(os.path.abspath(os.path.join(worktree_root, common_dir)))

        if not os.path.isdir(os.path.join(repo_root, ".git")):
            print(
                f"[ERROR] Computed repo_root '{repo_root}' does not contain a .git directory. Aborting promote.",
                file=sys.stderr,
            )
            sys.exit(1)

        in_worktree = os.path.normcase(os.path.realpath(worktree_root)) != os.path.normcase(
            os.path.realpath(repo_root)
        )
        default_branch = _detect_default_branch(repo_root)

        result = run_cmd(
            ["git", "branch", "--show-current"], cwd=worktree_root, capture_output=True, text=True, check=True
        )
        current_branch = result.stdout.strip()

        if not current_branch or current_branch == default_branch:
            print(
                f"[ERROR] You are on '{current_branch or 'DETACHED HEAD'}'. Run '{CLI_NAME} promote' from a feature/fix worktree branch.",
                file=sys.stderr,
            )
            sys.exit(1)

        # Safety Gate 1: Refuse to promote or --force-remove a dirty worktree (#135)
        wt_status = run_cmd(
            ["git", "status", "--porcelain"],
            cwd=worktree_root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        if wt_status:
            print(
                f"[ERROR] Worktree '{worktree_root}' has uncommitted or untracked changes:\n{wt_status}\n"
                "Commit, stash, or clean all worktree files before running promote.",
                file=sys.stderr,
            )
            sys.exit(1)

        # Safety Gate 2: Refuse if root repository has staged or modified tracked files (untracked scaffold/user files allowed)
        root_status_raw = run_cmd(
            ["git", "status", "--porcelain", "-uno"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        root_dirty = [ln for ln in root_status_raw.splitlines() if ln.strip()]
        if root_dirty:
            print(
                f"[ERROR] Root repository '{repo_root}' has uncommitted changes:\n"
                + "\n".join(root_dirty)
                + "\nClean or stash root repository changes before running promote.",
                file=sys.stderr,
            )
            sys.exit(1)

        print(f"[1/5] Preparing to promote '{current_branch}' to {default_branch}...")

        if not getattr(args, "yes", False):
            print("\n[CRITICAL INTERVENTION REQUIRED]")
            try:
                confirm = input(f"\nMerge branch '{current_branch}' to {default_branch}? (yes/no): ").strip().lower()
            except EOFError:
                print("[ERROR] Non-interactive promote requires --yes (-y) or 'yes' on stdin.", file=sys.stderr)
                sys.exit(1)
            if confirm not in ("yes", "y"):
                print("\n[ABORTED] Promotion cancelled. Branch remains isolated.")
                return

        has_origin = (
            run_cmd(
                ["git", "remote", "get-url", "origin"],
                cwd=repo_root,
                capture_output=True,
                text=True,
            ).returncode
            == 0
        )

        date_str = datetime.now().strftime("%Y%m%d-%H%M")
        archive_branch = f"archive-{current_branch}-{date_str}"

        if has_origin:
            run_cmd(["git", "fetch", "origin"], cwd=repo_root, check=True, capture_output=True, text=True)
            run_cmd(["git", "checkout", default_branch], cwd=repo_root, check=True, capture_output=True, text=True)
            remote_ref = f"origin/{default_branch}"
            if (
                run_cmd(
                    ["git", "rev-parse", "--verify", remote_ref],
                    cwd=repo_root,
                    capture_output=True,
                    text=True,
                ).returncode
                == 0
            ):
                run_cmd(
                    ["git", "merge", "--ff-only", remote_ref],
                    cwd=repo_root,
                    check=True,
                    capture_output=True,
                    text=True,
                )

            print(f"[2/5] Backing up current '{default_branch}' to '{archive_branch}'...")
            # Create and push archive ref without switching repo_root off default_branch (#199)
            run_cmd(
                ["git", "branch", "-f", archive_branch, default_branch],
                cwd=repo_root,
                check=True,
                capture_output=True,
                text=True,
            )
            run_cmd(
                ["git", "push", "origin", f"refs/heads/{archive_branch}:refs/heads/{archive_branch}"],
                cwd=repo_root,
                check=True,
                capture_output=True,
                text=True,
            )

            print(f"[3/5] Merging '{current_branch}' into {default_branch}...")
            run_cmd(
                ["git", "merge", current_branch, "--no-edit"], cwd=repo_root, check=True, capture_output=True, text=True
            )

            print("[4/5] Deploying new baseline to origin...")
            run_cmd(
                ["git", "push", "origin", default_branch], cwd=repo_root, check=True, capture_output=True, text=True
            )
        else:
            print(f"[2/5] Local-only repository (no 'origin' remote): backing up '{default_branch}' to '{archive_branch}'...")
            run_cmd(["git", "checkout", default_branch], cwd=repo_root, check=True, capture_output=True, text=True)
            run_cmd(
                ["git", "branch", "-f", archive_branch, default_branch],
                cwd=repo_root,
                check=True,
                capture_output=True,
                text=True,
            )

            print(f"[3/5] Merging '{current_branch}' into {default_branch}...")
            run_cmd(
                ["git", "merge", current_branch, "--no-edit"], cwd=repo_root, check=True, capture_output=True, text=True
            )
            print("[4/5] Skipping remote push (no 'origin' remote configured).")

        print("[5/5] Cleaning up local worktree...")
        if in_worktree:
            os.chdir(repo_root)
            # Safe because wt_status verified 0 modified/untracked files; --force only clears gitignored CONFIG.json/__pycache__
            rm_res = run_cmd(
                ["git", "worktree", "remove", worktree_root, "--force"],
                cwd=repo_root,
                capture_output=True,
                text=True,
            )
            if rm_res.returncode != 0:
                if os.name == "nt":
                    # On Windows, a parent shell (cmd/pwsh) invoked from inside worktree_root holds an open handle
                    # preventing final rmdir; clean contents and prune matching git worktree metadata cleanly.
                    shutil.rmtree(worktree_root, ignore_errors=True)
                    wt_meta_root = os.path.join(repo_root, ".git", "worktrees")
                    norm_wt = os.path.normcase(os.path.realpath(worktree_root))
                    if os.path.isdir(wt_meta_root):
                        for entry in os.listdir(wt_meta_root):
                            cand_admin = os.path.join(wt_meta_root, entry)
                            gitdir_file = os.path.join(cand_admin, "gitdir")
                            matched = entry == os.path.basename(worktree_root)
                            if not matched and os.path.isfile(gitdir_file):
                                try:
                                    with open(gitdir_file, "r", encoding="utf-8", errors="ignore") as gf:
                                        pointed = os.path.dirname(os.path.abspath(gf.read().strip()))
                                    matched = os.path.normcase(os.path.realpath(pointed)) == norm_wt
                                except OSError:
                                    matched = False
                            if matched and os.path.isdir(cand_admin):
                                shutil.rmtree(cand_admin, ignore_errors=True)
                    run_cmd(
                        ["git", "worktree", "prune"],
                        cwd=repo_root,
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                else:
                    raise subprocess.CalledProcessError(
                        rm_res.returncode, rm_res.args, output=rm_res.stdout, stderr=rm_res.stderr
                    )
        run_cmd(["git", "branch", "-D", current_branch], cwd=repo_root, check=True, capture_output=True, text=True)

        print(f"\n[SUCCESS] Promotion complete. You are now on a clean '{default_branch}' branch in the root repository.")
    except SystemExit:
        raise
    except subprocess.CalledProcessError as e:
        print("\n[ERROR] Git operation failed. Promotion aborted.", file=sys.stderr)
        print(f"Command: {e.cmd}", file=sys.stderr)
        if e.stdout:
            print(f"Output: {e.stdout}", file=sys.stderr)
        if e.stderr:
            print(f"Error: {e.stderr}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        traceback.print_exc()
        print(f"\n[ERROR] Failed to promote: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_merge_batch(args):
    """Executes aim_batch_merge.py to merge open fix/issue-* branches."""
    if not getattr(args, "yes", False):
        print("\n[CRITICAL INTERVENTION REQUIRED]")
        try:
            confirm = input("\nExecute batch merge to main? (yes/no): ").strip().lower()
        except EOFError:
            print("[ERROR] Non-interactive merge-batch requires --yes (-y).", file=sys.stderr)
            sys.exit(1)
        if confirm not in ("yes", "y"):
            print("\n[ABORTED] Batch merge cancelled. Main remains isolated.")
            return

    merge_args = []
    if args.push:
        merge_args.append("--push")
    run_script(os.path.join(AIM_CORE_DIR, "aim_batch_merge.py"), merge_args)


def is_upstream_engine_repo(project_root):
    """Returns True if project_root is the upstream aim-joshua engine repository itself."""
    if os.path.basename(os.path.abspath(project_root)) == "aim-joshua":
        return True
    try:
        res = run_cmd(
            ["git", "config", "--get", "remote.origin.url"],
            cwd=project_root,
            capture_output=True,
            text=True,
        )
        if res.returncode == 0 and "aim-joshua" in res.stdout.strip():
            return True
    except Exception as exc:
        log_swallowed("aim_cli._is_upstream_aim_joshua_repo", exc)
    return False


def git_push_changes(msg, cwd=None, include_untracked=False):
    """Cross-platform pure-Python Git commit & push helper with untracked file detection."""
    work_dir = cwd or os.getcwd()
    version_str = "v1.0.0"
    version_path = os.path.join(work_dir, "VERSION")
    if not os.path.isfile(version_path):
        version_path = os.path.join(BASE_DIR, "VERSION")
    if os.path.isfile(version_path):
        with open(version_path, "r", encoding="utf-8") as vf:
            version_str = vf.read().strip() or "v1.0.0"

    for rel_file in ("VERSION", "CHANGELOG.md", "pyproject.toml"):
        if os.path.isfile(os.path.join(work_dir, rel_file)):
            run_cmd(["git", "add", rel_file], cwd=work_dir, check=False, capture_output=True)
    if is_upstream_engine_repo(work_dir):
        if os.path.isfile(os.path.join(work_dir, "joshua_os", "VERSION")):
            run_cmd(
                ["git", "add", os.path.join("joshua_os", "VERSION")],
                cwd=work_dir,
                check=False,
                capture_output=True,
            )
        if os.path.isdir(os.path.join(work_dir, "joshua_os", "joshua_os_docs")):
            run_cmd(
                ["git", "add", os.path.join("joshua_os", "joshua_os_docs")],
                cwd=work_dir,
                check=False,
                capture_output=True,
            )

    if include_untracked:
        run_cmd(["git", "add", "-A"], cwd=work_dir, check=True)
    else:
        run_cmd(["git", "add", "-u"], cwd=work_dir, check=True)
        untracked_res = run_cmd(
            ["git", "ls-files", "--others", "--exclude-standard"],
            cwd=work_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        untracked = [line.strip() for line in (untracked_res.stdout or "").splitlines() if line.strip()]
        if untracked:
            print(
                f"[NOTICE] Untracked files not staged (use 'git add <file>' or '{CLI_NAME} push --include-untracked'): "
                + ", ".join(untracked),
                file=sys.stderr,
            )

    run_cmd(["git", "commit", "-m", msg, "-m", f"Version: {version_str}"], cwd=work_dir, check=True)
    branch_res = run_cmd(
        ["git", "branch", "--show-current"],
        cwd=work_dir,
        capture_output=True,
        text=True,
        check=True,
    )
    current_branch = branch_res.stdout.strip()
    run_cmd(["git", "push", "origin", current_branch], cwd=work_dir, check=True)
    print(f"Successfully pushed A.I.M. version: {version_str}")


_SEMVER_PARSE_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+][A-Za-z0-9._-]+)?$")
_CC_MAJOR_RE = re.compile(r"^[A-Za-z]+(?:\([^)]+\))?!:")
_CC_MINOR_RE = re.compile(r"^feat(?:\([^)]+\))?:", re.IGNORECASE)
_CC_PATCH_RE = re.compile(r"^(?:fix|perf|security)(?:\([^)]+\))?:", re.IGNORECASE)


def _classify_semantic_bump(msg: str) -> str:
    """Classify commit message into 'major', 'minor', 'patch', or 'none' (#153, #199)."""
    text = (msg or "").strip()
    if text.startswith("BREAKING CHANGE:") or "\nBREAKING CHANGE:" in text or _CC_MAJOR_RE.match(text):
        return "major"
    if text.startswith("Feature:") or _CC_MINOR_RE.match(text):
        return "minor"
    if text.startswith("Fix:") or _CC_PATCH_RE.match(text):
        return "patch"
    return "none"


def _parse_current_semver(raw_version: str) -> tuple[int, int, int]:
    """Parse `vMAJOR.MINOR.PATCH` without corrupting versions containing '202' (e.g. v1.202.0) (#199)."""
    m = _SEMVER_PARSE_RE.match((raw_version or "").strip())
    if not m:
        return (1, 0, 0)
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    # Only reset legacy pre-SemVer calendar stamps like 2026.x.y (major >= 2020)
    if major >= 2020:
        return (1, 0, 0)
    return (major, minor, patch)


def _sync_pyproject_and_docs_version(base_dir: str, os_dir: str, old_version: str, new_version: str) -> None:
    """Keep `pyproject.toml` and `joshua_os_docs/` version stamps in lockstep during `cmd_push` (#199)."""
    bare_new = new_version.lstrip("v")
    pyproject_path = os.path.join(base_dir, "pyproject.toml")
    if os.path.isfile(pyproject_path):
        with open(pyproject_path, "r", encoding="utf-8") as fh:
            pyproj = fh.read()
        updated_pyproj = re.sub(
            r'(?m)^(version\s*=\s*")[^"]+(")',
            lambda m: f"{m.group(1)}{bare_new}{m.group(2)}",
            pyproj,
            count=1,
        )
        if updated_pyproj != pyproj:
            with open(pyproject_path, "w", encoding="utf-8") as fh:
                fh.write(updated_pyproj)

    docs_dir = os.path.join(os_dir, "joshua_os_docs")
    old_norm = f"v{old_version.lstrip('v')}"
    if is_upstream_engine_repo(base_dir) and os.path.isdir(docs_dir) and old_norm != new_version:
        for root, _dirs, files in os.walk(docs_dir):
            for fname in files:
                if not fname.endswith(".md"):
                    continue
                fpath = os.path.join(root, fname)
                with open(fpath, "r", encoding="utf-8") as fh:
                    doc_text = fh.read()
                updated_doc = doc_text.replace(old_norm, new_version)
                if fname == "SCRIPT_MAP.md" and new_version not in updated_doc.splitlines()[0]:
                    lines = updated_doc.splitlines(keepends=True)
                    if lines:
                        lines[0] = re.sub(r"v\d+\.\d+\.\d+", new_version, lines[0])
                        updated_doc = "".join(lines)
                if updated_doc != doc_text:
                    with open(fpath, "w", encoding="utf-8") as fh:
                        fh.write(updated_doc)


def cmd_push(args):
    """Pure-Python Semantic Release and Git push pipeline."""
    msg = args.message

    print("--- A.I.M. SEMANTIC RELEASE ---")
    version_file = os.path.join(BASE_DIR, "VERSION")
    changelog_file = os.path.join(BASE_DIR, "CHANGELOG.md")

    try:
        current_version = "v1.0.0"
        if os.path.exists(version_file):
            with open(version_file, "r", encoding="utf-8") as f:
                current_version = f.read().strip()

        major, minor, patch = _parse_current_semver(current_version)
        normalized_current = f"v{major}.{minor}.{patch}"
        bump_type = _classify_semantic_bump(msg)

        if bump_type == "major":
            major += 1
            minor = 0
            patch = 0
        elif bump_type == "minor":
            minor += 1
            patch = 0
        elif bump_type == "patch":
            patch += 1

        new_version = f"v{major}.{minor}.{patch}"

        if bump_type != "none":
            print(f"[1/2] Bumping version: {normalized_current} -> {new_version}")
            with open(version_file, "w", encoding="utf-8") as f:
                f.write(f"{new_version}\n")
            os_version_file = os.path.join(OS_DIR, "VERSION")
            if os.path.isdir(OS_DIR):
                with open(os_version_file, "w", encoding="utf-8") as of:
                    of.write(f"{new_version}\n")
            _sync_pyproject_and_docs_version(BASE_DIR, OS_DIR, normalized_current, new_version)

            date_str = datetime.now().strftime("%Y-%m-%d")
            log_entry = f"## [{new_version}] - {date_str}\n- {msg}\n\n"

            if not os.path.exists(changelog_file):
                with open(changelog_file, "w", encoding="utf-8") as f:
                    f.write(f"# Changelog\n\n{log_entry}")
            else:
                with open(changelog_file, "r", encoding="utf-8") as f:
                    content = f.read()
                content = content.replace("# Changelog\n", f"# Changelog\n\n{log_entry}", 1)
                with open(changelog_file, "w", encoding="utf-8") as f:
                    f.write(content)
        else:
            print(f"[1/2] No semantic prefix found (Feature/Fix/BREAKING CHANGE). Version remains {new_version}.")
    except Exception as e:
        traceback.print_exc()
        print(f"[WARNING] Semantic Release version bump skipped: {e}", file=sys.stderr)

    print("[2/2] Deploying to GitHub...")
    try:
        git_push_changes(msg, cwd=BASE_DIR, include_untracked=getattr(args, "include_untracked", False))
    except subprocess.CalledProcessError as e:
        print(f"Error: Git push failed with exit code {e.returncode}", file=sys.stderr)
        sys.exit(e.returncode)


def cmd_delegate(args):
    """Dispatches to aim_delegate.py to spawn parallel sub-agents."""
    delegate_args = [args.instruction, "--files"] + args.files
    run_script(os.path.join(AIM_CORE_DIR, "aim_delegate.py"), delegate_args)


def cmd_handoff(args):
    """Dispatches to handoff_pulse_generator.py to generate a session flight record pulse."""
    pulse_args = []
    if getattr(args, "session_id", None):
        pulse_args += ["--session-id", args.session_id]
    run_script(os.path.join(AIM_CORE_DIR, "handoff_pulse_generator.py"), pulse_args)


def cmd_init(args):
    """Dispatches to aim_init.py (New User Setup) or safely delegates --uninstall (#199)."""
    if getattr(args, "uninstall", False):
        cmd_uninstall(
            argparse.Namespace(
                yes=bool(getattr(args, "headless", False)),
                purge_memory=False,
                force_upstream=False,
            )
        )
        return
    init_args = []
    if args.reinstall:
        init_args.append("--reinstall")
    if args.light:
        init_args.append("--light")
    if getattr(args, "headless", False):
        init_args.append("--headless")
    if getattr(args, "persona", None):
        init_args.extend(["--persona", args.persona])
    if getattr(args, "mode", None):
        init_args.extend(["--mode", args.mode])
    if getattr(args, "template", None):
        init_args.extend(["--template", args.template])
    if getattr(args, "name", None):
        init_args.extend(["--name", args.name])
    if getattr(args, "operator_name", None) is not None:
        init_args.extend(["--operator-name", args.operator_name])
    if getattr(args, "operator_email", None) is not None:
        init_args.extend(["--operator-email", args.operator_email])
    if getattr(args, "clean", False):
        init_args.append("--clean")
    try:
        run_cmd([VENV_PYTHON, _resolve_core_script(os.path.join(AIM_CORE_DIR, "aim_init.py"))] + init_args, check=True)
    except subprocess.CalledProcessError as e:
        print(f"[ERROR] 'aim init' failed: {e}", file=sys.stderr)
        sys.exit(e.returncode or 1)


def cmd_config(args):
    """Dispatches to aim_config.py (TUI Cockpit or headless --status/--json snapshot)."""
    cfg_args = []
    if getattr(args, "status", False):
        cfg_args.append("--status")
    if getattr(args, "as_json", False):
        cfg_args.append("--json")
    try:
        run_cmd([VENV_PYTHON, os.path.join(AIM_CORE_DIR, "aim_config.py")] + cfg_args, check=True)
    except subprocess.CalledProcessError as e:
        print(f"[ERROR] 'aim config' failed: {e}", file=sys.stderr)
        sys.exit(e.returncode or 1)
        sys.exit(e.returncode or 1)


from cli_vault import (
    cmd_agy_blackbox,
    cmd_codex_blackbox,
    cmd_grok_blackbox,
    cmd_handoff_vnext,
    cmd_opencode_blackbox,
    cmd_vault,
)
from cli_memory import (
    cmd_audit,
    cmd_bake,
    cmd_clean,
    cmd_exchange,
    cmd_hooks,
    cmd_jack_in,
    cmd_purge,
    cmd_recall,
    cmd_recall_hook,
    cmd_search_sessions,
    cmd_sessions,
    cmd_stats,
    cmd_uninstall,
    cmd_unplug,
)


def ensure_consumer_gitignore(project_root):
    """Ensures consumer projects ignore joshua_os/, aim, aim.ps1, aim.cmd, workspace/, and archive/."""
    if is_upstream_engine_repo(project_root):
        return False
    gitignore_path = os.path.join(project_root, ".gitignore")
    existing_lines = []
    if os.path.isfile(gitignore_path):
        with open(gitignore_path, "r", encoding="utf-8", errors="ignore") as f:
            existing_lines = f.read().splitlines()

    normalized = {line.strip() for line in existing_lines if line.strip() and not line.strip().startswith("#")}
    required = [
        ("joshua_os/", {"joshua_os", "joshua_os/", "joshua_os/*", "/joshua_os", "/joshua_os/"}),
        ("aim", {"aim", "/aim", "./aim"}),
        ("aim.ps1", {"aim.ps1", "/aim.ps1", "./aim.ps1"}),
        ("aim.cmd", {"aim.cmd", "/aim.cmd", "./aim.cmd"}),
        ("workspace/", {"workspace", "workspace/", "workspace/*", "/workspace", "/workspace/"}),
        ("archive/", {"archive", "archive/", "archive/*", "/archive", "/archive/"}),
    ]
    missing = [canonical for canonical, aliases in required if not (normalized & aliases)]
    if not missing:
        return False

    with open(gitignore_path, "a", encoding="utf-8") as f:
        if existing_lines and existing_lines[-1].strip() != "":
            f.write("\n")
        f.write("# --- J.O.S.H.U.A. OS Exoskeleton ---\n")
        for item in missing:
            f.write(f"{item}\n")
    return True


def safe_extract_zip(zf: zipfile.ZipFile, dest_dir: str) -> None:
    """Validate every ZipInfo entry against Zip-Slip path traversal and symlinks before extraction."""
    real_dest = os.path.realpath(dest_dir)
    for info in zf.infolist():
        member_name = info.filename
        if not member_name:
            continue
        norm_parts = member_name.replace("\\", "/").split("/")
        if (
            member_name.startswith(("/", "\\"))
            or re.match(r"^[A-Za-z]:", member_name)
            or ".." in norm_parts
        ):
            raise ValueError(f"Unsafe zip member path rejected: {member_name!r}")
        mode = (info.external_attr >> 16) & 0o170000
        if mode == 0o120000:
            raise ValueError(f"Unsafe zip symlink entry rejected: {member_name!r}")
        target_path = os.path.realpath(os.path.join(real_dest, *norm_parts))
        if os.path.commonpath([real_dest, target_path]) != real_dest:
            raise ValueError(f"Zip-Slip path traversal rejected: {member_name!r}")

    for info in zf.infolist():
        if not info.filename:
            continue
        zf.extract(info, path=real_dest)


_RELEASE_MANIFEST_NAMES = frozenset({"sha256sums", "sha256sums.txt", "checksums.txt"})
_RELEASE_TAG_RE = re.compile(r"^v?\d+\.\d+\.\d+(?:[-+][A-Za-z0-9._-]+)?$")


def _is_release_tag_ref(ref_str: str) -> bool:
    return bool(_RELEASE_TAG_RE.match((ref_str or "").strip()))


def _find_release_manifest_url(release_payload: dict | None) -> str | None:
    """Return browser_download_url for a published SHA-256 manifest asset if present."""
    if not isinstance(release_payload, dict):
        return None
    for asset in release_payload.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name = (asset.get("name") or "").strip().lower()
        url = (asset.get("browser_download_url") or "").strip()
        if name in _RELEASE_MANIFEST_NAMES and url:
            return url
    return None


def _find_release_archive_url(release_payload: dict | None, tag_name: str) -> str | None:
    """Return browser_download_url for a published deterministic release .zip asset if attached (#192)."""
    if not isinstance(release_payload, dict) or not tag_name:
        return None
    clean = tag_name.strip().lower()
    bare = clean.lstrip("v")
    wanted = {
        f"aim-joshua-{clean}.zip",
        f"aim-joshua-{bare}.zip",
        f"aim_joshua-{clean}.zip",
        f"aim_joshua-{bare}.zip",
        f"{clean}.zip",
    }
    for asset in release_payload.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name = (asset.get("name") or "").strip().lower()
        url = (asset.get("browser_download_url") or "").strip()
        if name in wanted and url:
            return url
    return None


def _parse_sha256_manifest(manifest_text: str, target_names: tuple[str, ...]) -> str | None:
    """Extract an expected hex SHA-256 digest matching any candidate filename in target_names."""
    wanted = {os.path.basename(n).lower() for n in target_names if n}
    for raw_line in manifest_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, filename = parts[0].strip().lower(), parts[1].strip().lstrip("*").strip()
        if len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
            if os.path.basename(filename).lower() in wanted:
                return digest
    return None


def _verify_release_archive_sha256(
    zip_bytes: bytes,
    ref_label: str,
    zip_url: str,
    manifest_url: str | None = None,
    *,
    require_checksum: bool = False,
) -> bool:
    """Verify downloaded zip bytes against a published SHA-256 manifest.

    When ``require_checksum=True`` (#192), fails closed (raises ValueError) if no
    manifest URL is published or if the manifest omits an entry for the downloaded archive.
    """
    if not manifest_url:
        if require_checksum:
            raise ValueError(
                f"Release {ref_label!r} does not publish a SHA256SUMS.txt manifest "
                "(pass --allow-unverified to override)."
            )
        return False

    req = urllib.request.Request(manifest_url, headers={"User-Agent": "aim-joshua-updater"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        manifest_text = resp.read().decode("utf-8", errors="replace")

    url_basename = os.path.basename(urllib.parse.urlparse(zip_url).path)
    candidates = (
        url_basename,
        f"{ref_label}.zip",
        f"aim-joshua-{ref_label}.zip",
        f"aim-joshua-{ref_label.lstrip('v')}.zip",
    )
    expected = _parse_sha256_manifest(manifest_text, candidates)
    if not expected:
        if require_checksum:
            raise ValueError(
                f"SHA256SUMS.txt for release {ref_label!r} does not contain a checksum entry for "
                f"{url_basename!r} (pass --allow-unverified to override)."
            )
        return False

    actual = hashlib.sha256(zip_bytes).hexdigest().lower()
    if not hmac.compare_digest(actual, expected):
        raise ValueError(
            f"SHA-256 checksum mismatch for release archive {ref_label!r}: "
            f"expected {expected}, got {actual}"
        )
    return True


def _resolve_remote_update_target(
    explicit_ref: str | None = None,
    *,
    allow_main: bool = False,
) -> tuple[str, str, str | None]:
    """Return (zip_url, resolved_ref_label, manifest_url).

    Fails closed (raises RuntimeError) when no release tag can be resolved or when a
    non-tag branch ref is requested without ``allow_main=True``.
    """
    if explicit_ref:
        clean_ref = explicit_ref.strip()
        if not _is_release_tag_ref(clean_ref) and not allow_main:
            raise RuntimeError(
                f"Ref {clean_ref!r} is not a pinned SemVer release tag. "
                "Refusing unpinned branch/ref download without --allow-main."
            )
        quoted = urllib.parse.quote(clean_ref, safe="")
        zip_url = (
            f"https://github.com/BrianV1981/aim-joshua/archive/refs/tags/{quoted}.zip"
            if _is_release_tag_ref(clean_ref)
            else f"https://github.com/BrianV1981/aim-joshua/archive/{quoted}.zip"
        )
        manifest_url = None
        if _is_release_tag_ref(clean_ref):
            try:
                tag_req = urllib.request.Request(
                    f"https://api.github.com/repos/BrianV1981/aim-joshua/releases/tags/{quoted}",
                    headers={
                        "Accept": "application/vnd.github+json",
                        "User-Agent": "aim-joshua-updater",
                    },
                )
                with urllib.request.urlopen(tag_req, timeout=5) as resp:
                    tag_payload = json.loads(resp.read().decode("utf-8"))
                manifest_url = _find_release_manifest_url(tag_payload)
                asset_zip = _find_release_archive_url(tag_payload, clean_ref)
                if asset_zip:
                    zip_url = asset_zip
            except Exception as exc:
                log_swallowed("aim_cli._resolve_remote_update_target.tag_lookup", exc)
                manifest_url = None
        return zip_url, clean_ref, manifest_url

    failure_reason = "GitHub releases/latest response did not include a tag_name"
    try:
        api_req = urllib.request.Request(
            "https://api.github.com/repos/BrianV1981/aim-joshua/releases/latest",
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "aim-joshua-updater",
            },
        )
        with urllib.request.urlopen(api_req, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            tag_name = (payload.get("tag_name") or "").strip()
            if tag_name:
                quoted_tag = urllib.parse.quote(tag_name, safe="")
                asset_zip = _find_release_archive_url(payload, tag_name)
                return (
                    asset_zip or f"https://github.com/BrianV1981/aim-joshua/archive/refs/tags/{quoted_tag}.zip",
                    tag_name,
                    _find_release_manifest_url(payload),
                )
    except Exception as exc:
        failure_reason = str(exc) or exc.__class__.__name__

    if allow_main:
        print(
            f"[WARN] Release tag lookup failed ({failure_reason}); "
            "falling back to unpinned refs/heads/main.zip because --allow-main was set.",
            file=sys.stderr,
        )
        return "https://github.com/BrianV1981/aim-joshua/archive/refs/heads/main.zip", "main", None

    raise RuntimeError(
        f"Failed to resolve latest J.O.S.H.U.A. release tag ({failure_reason}). "
        "Refusing to fall back to unpinned main.zip; pass --ref <tag>, --source <path>, "
        "or --allow-main to opt in."
    )


def _resolve_remote_update_zip_url(
    explicit_ref: str | None = None,
    *,
    allow_main: bool = False,
) -> tuple[str, str]:
    """Return (zip_url, resolved_ref_label) preferring the latest GitHub release tag unless --ref is given."""
    zip_url, ref_label, _ = _resolve_remote_update_target(explicit_ref, allow_main=allow_main)
    return zip_url, ref_label


def _restore_posix_executable_bits(os_dir_path: str) -> None:
    """Restore POSIX 0o755 executable permissions stripped during zip extraction (#192)."""
    if os.name == "nt" or not os.path.isdir(os_dir_path):
        return
    for root, _dirs, files in os.walk(os_dir_path):
        if "venv" in root.split(os.sep):
            continue
        for fname in files:
            fpath = os.path.join(root, fname)
            if os.path.islink(fpath):
                continue
            should_exec = fname.endswith(".sh") or (
                fname.endswith(".py") and os.path.basename(root) in ("hooks", ".aim_core")
            )
            if not should_exec:
                continue
            try:
                if fname.endswith(".py"):
                    with open(fpath, "rb") as fh:
                        if not fh.read(2).startswith(b"#!"):
                            continue
                os.chmod(fpath, 0o755)
            except OSError as exc:
                log_swallowed("aim_cli._restore_posix_executable_bits", exc)


def cmd_update(args):
    """Safely updates the local J.O.S.H.U.A. engine while preserving tenant state and CONFIG.json."""
    print("--- A.I.M. SOVEREIGN ENGINE UPDATE ---")
    source_arg = getattr(args, "source", None)
    explicit_ref = getattr(args, "ref", None)
    allow_main = bool(getattr(args, "allow_main", False))
    allow_unverified = bool(getattr(args, "allow_unverified", False))
    force_update = bool(getattr(args, "force", False))
    skip_deps = getattr(args, "skip_deps", False)
    temp_dir = None
    staging_dir = None
    backup_dir = None

    try:
        if source_arg:
            source_root = os.path.abspath(source_arg)
            candidate_os = (
                os.path.join(source_root, "joshua_os")
                if os.path.isdir(os.path.join(source_root, "joshua_os"))
                else source_root
            )
            if not os.path.isdir(os.path.join(candidate_os, ".aim_core")):
                print(
                    f"[ERROR] Invalid local update source '{source_arg}': missing .aim_core directory.",
                    file=sys.stderr,
                )
                sys.exit(1)
            source_os_dir = candidate_os
            print(f"[*] Using local engine source: {source_os_dir}")
        else:
            try:
                zip_url, ref_label, manifest_url = _resolve_remote_update_target(
                    explicit_ref, allow_main=allow_main
                )
            except Exception as e:
                print(f"[ERROR] Engine update failed: {e}", file=sys.stderr)
                sys.exit(1)
            print(f"[*] Fetching upstream J.O.S.H.U.A. release ({ref_label})...")
            temp_dir = os.path.join(OS_DIR, ".aim_temp_update")
            if os.path.exists(temp_dir):
                shutil.rmtree(temp_dir)
            os.makedirs(temp_dir, exist_ok=True)

            require_checksum = not (allow_main or allow_unverified)
            try:
                req = urllib.request.Request(zip_url, headers={"User-Agent": "aim-joshua-updater"})
                with urllib.request.urlopen(req, timeout=30) as response:
                    zip_bytes = response.read()
                verified = _verify_release_archive_sha256(
                    zip_bytes,
                    ref_label,
                    zip_url,
                    manifest_url=manifest_url,
                    require_checksum=require_checksum,
                )
                if verified:
                    print(f"    [SUCCESS] Release SHA-256 manifest verified for {ref_label}.")
                else:
                    print(
                        f"    [WARN] Proceeding without SHA-256 manifest verification for {ref_label} "
                        "(--allow-unverified / --allow-main).",
                        file=sys.stderr,
                    )
                with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
                    safe_extract_zip(z, temp_dir)
                print(f"    [SUCCESS] Remote payload ({ref_label}) extracted.")
            except Exception as e:
                print(f"[ERROR] Engine update failed: {e}", file=sys.stderr)
                sys.exit(1)

            extracted_dirs = [
                os.path.join(temp_dir, d)
                for d in os.listdir(temp_dir)
                if os.path.isdir(os.path.join(temp_dir, d))
            ]
            extracted_root = (
                extracted_dirs[0] if len(extracted_dirs) == 1 else os.path.join(temp_dir, "aim-joshua-main")
            )
            source_os_dir = os.path.join(extracted_root, "joshua_os")
            if not os.path.isdir(os.path.join(source_os_dir, ".aim_core")):
                print("[ERROR] Downloaded archive does not contain a valid joshua_os/.aim_core directory.", file=sys.stderr)
                sys.exit(1)

        if is_upstream_engine_repo(BASE_DIR) and not force_update:
            dirty_chk = run_cmd(
                ["git", "status", "--porcelain", "-uno"],
                cwd=BASE_DIR,
                capture_output=True,
                text=True,
                check=False,
            )
            if dirty_chk.returncode == 0 and (dirty_chk.stdout or "").strip():
                print(
                    "[ERROR] Refusing to run 'aim update' on a dirty upstream aim-joshua checkout "
                    "(pass --force to override).",
                    file=sys.stderr,
                )
                sys.exit(1)

        os.makedirs(OS_DIR, exist_ok=True)
        local_core = os.path.join(OS_DIR, ".aim_core")
        config_path = os.path.join(local_core, "CONFIG.json")
        preserved_config = None
        if os.path.isfile(config_path):
            with open(config_path, "rb") as cf:
                preserved_config = cf.read()

        print("[*] Hot-swapping local execution engine...")
        pid_tag = f"{os.getpid()}-{os.urandom(4).hex()}"
        staging_dir = os.path.join(OS_DIR, f".aim_staging_{pid_tag}")
        backup_dir = os.path.join(OS_DIR, f".aim_prev_{pid_tag}")
        os.makedirs(staging_dir, exist_ok=True)
        os.makedirs(backup_dir, exist_ok=True)

        managed_rel_dirs = [
            ".aim_core",
            "joshua_os_docs",
            "handoff",
            "scripts",
            "hooks",
            "foundry",
            os.path.join("assets", "default_lance"),
        ]
        staged_rels: list[str] = []
        for rel_sub in managed_rel_dirs:
            src_sub = os.path.join(source_os_dir, rel_sub)
            if os.path.isdir(src_sub):
                stage_dst = os.path.join(staging_dir, rel_sub)
                os.makedirs(os.path.dirname(stage_dst), exist_ok=True)
                shutil.copytree(src_sub, stage_dst)
                staged_rels.append(rel_sub)

        if preserved_config is not None:
            staged_cfg = os.path.join(staging_dir, ".aim_core", "CONFIG.json")
            os.makedirs(os.path.dirname(staged_cfg), exist_ok=True)
            with open(staged_cfg, "wb") as cf:
                cf.write(preserved_config)

        _restore_posix_executable_bits(staging_dir)

        moved_to_backup: list[str] = []
        swapped_in: list[str] = []
        try:
            for rel_sub in staged_rels:
                dst_sub = os.path.join(OS_DIR, rel_sub)
                bak_sub = os.path.join(backup_dir, rel_sub)
                os.makedirs(os.path.dirname(dst_sub), exist_ok=True)
                os.makedirs(os.path.dirname(bak_sub), exist_ok=True)
                if os.path.exists(dst_sub):
                    os.replace(dst_sub, bak_sub)
                    moved_to_backup.append(rel_sub)
                os.replace(os.path.join(staging_dir, rel_sub), dst_sub)
                swapped_in.append(rel_sub)

            for fname in (
                "setup.sh",
                "requirements.txt",
                "requirements.lock",
                "link_cli_alias.sh",
                "BOOTSTRAP.md",
                "VERSION",
                "install.sh",
                "install-clean.sh",
                "install-agent.sh",
                "install-core.sh",
                "install-vessel.sh",
                "install.ps1",
                "install-agent.ps1",
                "install-core.ps1",
                "install-vessel.ps1",
            ):
                src_file = os.path.join(source_os_dir, fname)
                if os.path.isfile(src_file):
                    dst_file = os.path.join(OS_DIR, fname)
                    tmp_file = dst_file + ".tmp"
                    shutil.copy2(src_file, tmp_file)
                    if fname.endswith(".sh") and os.name != "nt":
                        os.chmod(tmp_file, 0o755)
                    os.replace(tmp_file, dst_file)

            source_parent = os.path.dirname(source_os_dir)
            root_version_src = os.path.join(source_parent, "VERSION")
            if os.path.isfile(root_version_src):
                tmp_ver = os.path.join(OS_DIR, "VERSION.tmp")
                shutil.copy2(root_version_src, tmp_ver)
                os.replace(tmp_ver, os.path.join(OS_DIR, "VERSION"))
            for wrapper_name in ("aim", "aim.ps1", "aim.cmd"):
                src_wrapper = os.path.join(source_parent, wrapper_name)
                dst_wrapper = os.path.join(BASE_DIR, wrapper_name)
                if os.path.isfile(src_wrapper) and os.path.abspath(src_wrapper) != os.path.abspath(dst_wrapper):
                    tmp_wrapper = dst_wrapper + ".tmp"
                    shutil.copy2(src_wrapper, tmp_wrapper)
                    if wrapper_name == "aim" and os.name != "nt":
                        os.chmod(tmp_wrapper, 0o755)
                    os.replace(tmp_wrapper, dst_wrapper)

            _restore_posix_executable_bits(OS_DIR)
            ensure_consumer_gitignore(BASE_DIR)

            if _is_active_vessel_workspace(BASE_DIR):
                try:
                    import importlib

                    import aim_vessel as _aim_vessel_mod

                    _aim_vessel_mod = importlib.reload(_aim_vessel_mod)
                    _aim_vessel_mod.prune_developer_docs_for_vessel_seat(OS_DIR, seat_dir=BASE_DIR)
                    _aim_vessel_mod.sync_vessel_seat_lance_index(BASE_DIR, OS_DIR, replace_seed=False)
                except Exception as exc:
                    log_swallowed("aim_cli.cmd_update.prune_vessel_docs", exc)

            # Prune retired legacy artifacts on consumer upgrade
            for stale_rel in (
                os.path.join("memory-wiki", "AGENTS.md"),
                os.path.join("memory-wiki", "_ingest"),
                os.path.join("core", "DAEMON_PULSE.md"),
                "planning-artifacts",
                os.path.join("assets", "default_engrams"),
            ):
                stale_path = os.path.join(OS_DIR, stale_rel)
                if os.path.isdir(stale_path):
                    shutil.rmtree(stale_path, ignore_errors=True)
                elif os.path.isfile(stale_path):
                    try:
                        os.remove(stale_path)
                    except OSError as exc:
                        log_swallowed("aim_cli.cmd_update.prune_stale_file", exc)

            if not skip_deps:
                print("[*] Rebuilding dependencies...")
                from bootstrap_install import build_engine_venv

                build_engine_venv(OS_DIR)
        except Exception as swap_exc:
            # Roll back swapped directories from backup_dir so the workspace stays operational (#192)
            for rel_sub in reversed(swapped_in):
                dst_sub = os.path.join(OS_DIR, rel_sub)
                if os.path.exists(dst_sub):
                    shutil.rmtree(dst_sub, ignore_errors=True)
            for rel_sub in reversed(moved_to_backup):
                bak_sub = os.path.join(backup_dir, rel_sub)
                dst_sub = os.path.join(OS_DIR, rel_sub)
                if os.path.exists(bak_sub):
                    os.makedirs(os.path.dirname(dst_sub), exist_ok=True)
                    os.replace(bak_sub, dst_sub)
            print(f"[ERROR] Engine update failed and rolled back previous engine: {swap_exc}", file=sys.stderr)
            sys.exit(1)

        print("[*] Syncing shared MCP engine...")
        try:
            import aim_engine
            import register_mcp

            engine_info = aim_engine.install_engine(OS_DIR, build=not skip_deps)
            if aim_engine.is_installed(engine_info["root"]):
                register_mcp.register_all_harnesses(engine_root=engine_info["root"], force=True)
                print(f"    [SUCCESS] Shared MCP engine {engine_info['version']} -> {engine_info['root']}")
            else:
                print(
                    f"    [WARN] Shared engine code {engine_info['version']} synced without a venv "
                    "(run './aim engine sync' without --skip-deps).",
                    file=sys.stderr,
                )
        except Exception as e:
            print(f"[WARN] Shared MCP engine sync failed: {e}", file=sys.stderr)
            print("[WARN] Run './aim engine sync' to retry.", file=sys.stderr)

        print("\n[SUCCESS] Sovereign Engine Update Complete. You are running the latest A.I.M. OS.")
    finally:
        for transient in (temp_dir, staging_dir, backup_dir):
            if transient and os.path.exists(transient):
                shutil.rmtree(transient, ignore_errors=True)


def _aim_hook_command_is_healthy(cmd_str: str) -> bool:
    """Return True iff `cmd_str` uses `aim_router.py` AND both its Python executable and router file exist (#198)."""
    import shlex

    if not cmd_str or "aim_router.py" not in cmd_str:
        return False
    try:
        raw_tokens = shlex.split(cmd_str, posix=(os.name != "nt"))
    except ValueError:
        return False
    tokens = [t.strip('"').strip("'") for t in raw_tokens if t.strip()]
    if len(tokens) < 2:
        return False

    py_bin = tokens[0]
    if os.path.isabs(py_bin) or "/" in py_bin or "\\" in py_bin:
        if not os.path.isfile(py_bin):
            return False
    else:
        if shutil.which(py_bin) is None:
            return False

    router_tok = next((t for t in tokens[1:] if t.endswith("aim_router.py")), None)
    if not router_tok or not os.path.isfile(router_tok):
        return False
    return True


def ensure_hooks_mapped(settings_paths: list[str] | None = None):
    """Self-heals stale hook commands or dead venv Python paths in Antigravity settings (#198)."""
    from config_utils import get_agy_settings_paths

    managed_hook_names = {
        "cognitive-mantra",
        "session-summarizer",
        "failsafe-context-snapshot",
        "coreference-rewriter",
    }
    target_paths = settings_paths if settings_paths is not None else get_agy_settings_paths(existing_only=True)
    if not target_paths:
        return False
    try:
        needs_update = False
        for settings_path in target_paths:
            if not os.path.isfile(settings_path):
                continue
            with open(settings_path, "r", encoding="utf-8") as f:
                settings = json.load(f)
            hooks_root = settings.get("hooks", {})
            if not isinstance(hooks_root, dict):
                continue
            for event_groups in hooks_root.values():
                if not isinstance(event_groups, list):
                    continue
                for entry in event_groups:
                    if not isinstance(entry, dict):
                        continue
                    for hook in entry.get("hooks", []):
                        if not isinstance(hook, dict):
                            continue
                        cmd_val = str(hook.get("command") or "")
                        if hook.get("name") in managed_hook_names or "aim_router.py" in cmd_val:
                            if not _aim_hook_command_is_healthy(cmd_val):
                                needs_update = True
                                break
                    if needs_update:
                        break
                if needs_update:
                    break
            if needs_update:
                break

        if needs_update:
            try:
                if AIM_CORE_DIR not in sys.path:
                    sys.path.insert(0, AIM_CORE_DIR)
                import aim_init

                aim_init.register_hooks()
                return True
            except Exception as exc:
                log_swallowed("aim_cli.ensure_hooks_upgraded.register_hooks", exc)
    except Exception as exc:
        log_swallowed("aim_cli.ensure_hooks_upgraded", exc)
    return False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="J.O.S.H.U.A. / A.I.M. Operating System CLI")
    subparsers = parser.add_subparsers(dest="command")

    init_parser = subparsers.add_parser("init", help="Initialize or configure J.O.S.H.U.A. workspace")
    init_parser.add_argument("--reinstall", action="store_true", help="Perform a reinstall with backup")
    init_parser.add_argument("--uninstall", action="store_true", help="Show uninstallation instructions")
    init_parser.add_argument("--light", action="store_true", help="Install Lightweight AOS Mode (continuity only)")
    init_parser.add_argument("--headless", action="store_true", help="Run non-interactively without prompts")
    init_parser.add_argument("--persona", type=str, help="Persona blueprint name for co-agent deployment")
    init_parser.add_argument(
        "--mode",
        choices=("developer", "vessel"),
        default=None,
        help="Workspace operating mode: developer (GitOps worktrees) or vessel (Autopilot / Easy Mode seat) (#210)",
    )
    init_parser.add_argument(
        "--template",
        choices=("personal", "concierge", "analyst"),
        default=None,
        help="Vessel seat template when --mode vessel is used (default: personal)",
    )
    init_parser.add_argument("--name", type=str, default=None, help="Friendly Vessel assistant name (--mode vessel)")
    init_parser.add_argument("--operator-name", type=str, default=None, help="Operator display name (--mode vessel)")
    init_parser.add_argument("--operator-email", type=str, default=None, help="Operator email (--mode vessel)")
    init_parser.add_argument("--clean", action="store_true", help="Reset docs and seed default LanceDB brain")

    mode_parser = subparsers.add_parser(
        "mode",
        help="Inspect or switch workspace between Developer GitOps Mode and Auto Memory (Vessel) Mode (#215)",
    )
    try:
        from mode_switcher import configure_mode_parser

        configure_mode_parser(mode_parser)
    except ImportError:
        mode_parser.add_argument("action", nargs="?", default="status")
        mode_parser.add_argument("--path", default=None)
        mode_parser.add_argument("--template", choices=("personal", "concierge", "analyst"), default=None)
        mode_parser.add_argument("--name", default=None)
        mode_parser.add_argument("--operator-name", default=None)
        mode_parser.add_argument("--operator-email", default=None)
        mode_parser.add_argument("--json", action="store_true", dest="as_json")

    subparsers.add_parser("status", help="Show latest session continuity pulse")
    cfg_parser = subparsers.add_parser("config", aliases=["tui"], help="Open the interactive Sovereign Cockpit menu")
    cfg_parser.add_argument("--status", action="store_true", help="Print non-interactive Cockpit dashboard summary")
    cfg_parser.add_argument("--json", action="store_true", dest="as_json", help="Emit Cockpit snapshot as JSON")
    subparsers.add_parser("core-memory", help="Open CORE_MEMORY.md in $EDITOR")

    update_parser = subparsers.add_parser("update", help="Update the local J.O.S.H.U.A. engine")
    update_parser.add_argument("--source", type=str, default=None, help="Optional local path to aim-joshua checkout")
    update_parser.add_argument("--ref", type=str, default=None, help="Optional Git tag or branch ref (defaults to latest release)")
    update_parser.add_argument(
        "--allow-main",
        action="store_true",
        help="Allow falling back to unpinned refs/heads/main.zip if release tag lookup fails",
    )
    update_parser.add_argument(
        "--allow-unverified",
        action="store_true",
        help="Allow updating from a release lacking a SHA256SUMS.txt archive entry",
    )
    update_parser.add_argument(
        "--force",
        action="store_true",
        help="Allow running update on a dirty upstream contributor checkout",
    )
    update_parser.add_argument("--skip-deps", action="store_true", help="Skip Python venv dependency sync")

    doctor_parser = subparsers.add_parser("doctor", help="Validate Python runtime and core package dependencies")
    doctor_parser.add_argument("--fix", action="store_true", help="Repair venv shebangs and missing managed directories")
    doctor_parser.add_argument("--strict", action="store_true", help="Exit non-zero on warnings (e.g. offline embeddings)")
    doctor_parser.add_argument("--timeout", type=float, default=None, help="Embedding probe timeout in seconds")
    subparsers.add_parser("health", help="Check LanceDB, session history DB, and Memory Wiki health")

    demo_parser = subparsers.add_parser(
        "demo",
        help="Run a self-contained 60-second worktree, vault, and unified memory recall proof (#170)",
    )
    demo_parser.add_argument(
        "--offline",
        "--lexical-only",
        dest="offline",
        action="store_true",
        help="Force offline Tantivy BM25 lexical fallback without probing embedding providers",
    )
    demo_parser.add_argument(
        "--keep",
        action="store_true",
        help="Keep the temporary demo workspace directory on disk for inspection",
    )
    demo_parser.add_argument("--dir", type=str, default=None, help="Target empty directory (implies --keep)")
    demo_parser.add_argument("--query", type=str, default=None, help="Custom recall query to execute")
    demo_parser.add_argument("--json", action="store_true", help="Emit structured JSON summary")

    vessel_parser = subparsers.add_parser(
        "vessel",
        help="Manage Autopilot ('Easy Mode') Vessel seats: init | status | doctor | search | compact | backup (#208, #210, #214)",
    )
    vessel_sub = vessel_parser.add_subparsers(dest="vessel_command")
    try:
        from aim_vessel import configure_vessel_subparsers

        configure_vessel_subparsers(vessel_sub, default_seat=BASE_DIR)
    except ImportError as exc:
        log_swallowed("aim_cli.build_parser.aim_vessel", exc)

    compact_ho_parser = subparsers.add_parser(
        "compact-handoff",
        help="Vault a verbatim SHA-256 snapshot and compact HANDOFF.md within context budgets (#214)",
    )
    compact_ho_parser.add_argument("--path", default=None, help="Optional explicit HANDOFF.md path")
    compact_ho_parser.add_argument("--keep-recent", type=int, default=4, help="Recent §0 rows to keep verbatim (default 4)")
    compact_ho_parser.add_argument("--max-kb", type=int, default=None, help="Target byte budget in KiB (default 16 dev / 12 vessel)")
    compact_ho_parser.add_argument("--check", action="store_true", help="Exit 1 if prompt/handoff files exceed budget")
    compact_ho_parser.add_argument("--dry-run", action="store_true", help="Preview compaction savings without writing")
    compact_ho_parser.add_argument("--json", action="store_true", help="Emit structured JSON output")

    relay_parser = subparsers.add_parser(
        "relay",
        help="Verified 5-stage in-place session rotation, Turn-1 HANDOFF pinning, and ticket-tagged session renamer (#216)",
    )
    try:
        from aim_relay import configure_relay_parser

        configure_relay_parser(relay_parser)
    except ImportError:
        relay_parser.add_argument("relay_command", nargs="?", default="run")
        relay_parser.add_argument("--json", action="store_true", dest="as_json")

    seat_backup_parser = subparsers.add_parser(
        "seat-backup",
        help="Create, verify, or restore SQLite-safe & rclone-crypt encrypted Vessel seat backups (#210)",
    )
    seat_backup_sub = seat_backup_parser.add_subparsers(dest="backup_command")
    try:
        from vessel_backup import configure_seat_backup_subparsers

        configure_seat_backup_subparsers(seat_backup_sub)
    except ImportError as exc:
        log_swallowed("aim_cli.build_parser.vessel_backup", exc)

    engine_parser = subparsers.add_parser(
        "engine", help="Manage the one shared versioned MCP engine (~/.aim/engine)"
    )
    engine_parser.add_argument("--engine-root", default=None, help="Override the shared engine root")
    engine_sub = engine_parser.add_subparsers(dest="engine_command")
    engine_sub.add_parser("status", help="Show shared engine path, version, and health")
    engine_sub.add_parser("rollback", help="Restore the previous engine archived at engine.prev")
    engine_serve = engine_sub.add_parser(
        "serve",
        help="Start optional localhost Streamable-HTTP shared MCP daemon (#188)",
    )
    engine_serve.add_argument(
        "--host",
        default="127.0.0.1",
        help="Loopback bind host (strictly 127.0.0.1, localhost, or ::1; default: 127.0.0.1)",
    )
    engine_serve.add_argument("--port", type=int, default=8765, help="TCP port (default: 8765)")
    engine_serve.add_argument(
        "--transport",
        choices=("streamable-http", "sse"),
        default="streamable-http",
        help="HTTP MCP transport (default: streamable-http)",
    )
    for _engine_action in ("sync", "install", "update"):
        _engine_action_parser = engine_sub.add_parser(
            _engine_action, help=f"{_engine_action.capitalize()} the shared MCP engine from this install"
        )
        _engine_action_parser.add_argument("--skip-deps", action="store_true", help="Copy code without rebuilding the venv")
        _engine_action_parser.add_argument("--force", action="store_true", help="Allow downgrades and force a venv rebuild")

    prune_remote_parser = subparsers.add_parser(
        "prune-remote", help="Garbage collect stale remote/local branches (fix/issue-* and archive-*)"
    )
    prune_remote_parser.add_argument("--confirm", action="store_true", help="Delete matching branches")
    prune_remote_parser.add_argument(
        "--include-local",
        action="store_true",
        help="Also prune stale local archive-* and fix/issue-* branches not checked out in any worktree",
    )

    purge_parser = subparsers.add_parser("purge", help="Reset J.O.S.H.U.A. memory/archive state inside joshua_os/")
    purge_parser.add_argument("--yes", "-y", action="store_true", help="Confirm non-interactively")

    uninstall_parser = subparsers.add_parser("uninstall", help="Safely remove J.O.S.H.U.A. from this repository")
    uninstall_parser.add_argument("--yes", "-y", action="store_true", help="Confirm non-interactively")
    uninstall_parser.add_argument(
        "--purge-memory",
        action="store_true",
        help="Also remove J.O.S.H.U.A.-managed memory-wiki/, HANDOFF.md, AGENTS.md, TOOLS.md, and blackbox",
    )
    uninstall_parser.add_argument(
        "--force-upstream", action="store_true", help=argparse.SUPPRESS
    )

    index_parser = subparsers.add_parser("index", help="Index AGENTS.md, memory-wiki/, and docs into LanceDB")
    index_parser.add_argument("--dir", type=str, help="Additional custom directory to ingest")
    index_parser.add_argument(
        "--allow-lexical-only",
        action="store_true",
        help="Index for FTS-only search even when embeddings are offline (writes zero vectors)",
    )
    index_parser.add_argument(
        "--reembed",
        "--rebuild",
        dest="reembed",
        action="store_true",
        help="Force re-embedding all chunks and allow switching embedding models (#195, #157)",
    )

    handoff_parser = subparsers.add_parser("handoff", aliases=["pulse"], help="Generate session flight record pulse")
    handoff_parser.add_argument("--session-id", default=None, help="Explicit AGY conversation UUID")

    vault_parser = subparsers.add_parser(
        "vault",
        help="Encrypted session Blackbox Vault (audit / verify / seal / doctor)",
    )
    vault_sub = vault_parser.add_subparsers(dest="vault_command")
    vault_audit = vault_sub.add_parser("audit", help="Decrypt sealed session to stdout")
    vault_audit.add_argument("session_id")
    vault_audit.add_argument("--vessel", default=None, help="Vessel root (default: cwd)")
    vault_verify = vault_sub.add_parser("verify", help="Compare sealed sha256 against live transcript or blob")
    vault_verify.add_argument("session_id")
    vault_verify.add_argument("--vessel", default=None)
    vault_verify.add_argument("--live", default=None, help="Path to live transcript")
    vault_seal = vault_sub.add_parser("seal", help="Seal a session transcript into the Blackbox Vault")
    vault_seal.add_argument("--session-id", default=None)
    vault_seal.add_argument("--path", default=None, help="Explicit raw transcript path")
    vault_seal.add_argument("--vessel", default=None)
    vault_seal.add_argument("--force", action="store_true", help="Allow overwriting a larger previously sealed blob")
    vault_export = vault_sub.add_parser(
        "export-key",
        help="Export active Blackbox key to a protected 0600 / NTFS user-only backup file (#197)",
    )
    vault_export.add_argument("--out", default=None, help="Destination file path (default: ~/.aim/blackbox.key)")
    vault_export.add_argument("--vessel", default=None, help="Vessel root (default: cwd)")
    vault_sub.add_parser("doctor", help="Run vault keyring and fallback key diagnostics")

    for bb_cmd, bb_help in (
        ("agy-blackbox", "Seal Antigravity session transcript to Blackbox Vault"),
        ("grok-blackbox", "Seal Grok CLI session transcript to Blackbox Vault"),
        ("codex-blackbox", "Seal Codex CLI rollout transcript to Blackbox Vault"),
        ("opencode-blackbox", "Seal OpenCode SQLite session transcript to Blackbox Vault"),
    ):
        bb_p = subparsers.add_parser(bb_cmd, help=bb_help)
        bb_p.add_argument("--session-id", required=True)
        bb_p.add_argument("--vessel-root", "--vessel", dest="vessel_root", default=None, help="Target project/vessel root")
        bb_p.add_argument("--force", action="store_true", help="Allow overwriting a larger previously sealed blob")

    hv_parser = subparsers.add_parser(
        "handoff-vnext",
        help="Handoff vNext pipelines: handoff | blackbox-cron | e2e-staged",
    )
    hv_parser.add_argument(
        "vnext_command",
        choices=["handoff", "blackbox-cron", "e2e-staged"],
    )
    hv_parser.add_argument("--session-id", default=None)
    hv_parser.add_argument("--adapter", default="agy", help="agy|grok|fixture")
    hv_parser.add_argument("--fixture-root", default=None)
    hv_parser.add_argument("--vessel-root", default=None)
    hv_parser.add_argument("--project-root", default=None)
    hv_parser.add_argument("--marker", default=None)
    hv_parser.add_argument("--limit", type=int, default=50)
    hv_parser.add_argument("--json", action="store_true")

    delegate_parser = subparsers.add_parser(
        "delegate", help="Analyze multiple files in parallel via configured LLM reasoning endpoint"
    )
    delegate_parser.add_argument("instruction", help="Prompt/instruction for each file worker")
    delegate_parser.add_argument("--files", nargs="+", required=True, help="Target files to analyze")

    clean_parser = subparsers.add_parser(
        "clean", help="Run rolling archive retention cleanup and safe LanceDB compaction"
    )
    clean_parser.add_argument(
        "days",
        nargs="?",
        type=int,
        default=None,
        help="Optional rolling archive retention window in days",
    )
    clean_parser.add_argument(
        "--immediate",
        action="store_true",
        help="Compact LanceDB immediately with zero-second retention window",
    )

    exchange_parser = subparsers.add_parser("exchange", help="Mount, unmount, or list Parquet ROM cartridges")
    exchange_parser.add_argument("exchange_args", nargs=argparse.REMAINDER, help="{import <file> | unplug <kw> | list}")

    bake_parser = subparsers.add_parser("bake", help="Compile a documentation folder into a .parquet ROM cartridge")
    bake_parser.add_argument("directory", help="Source documentation directory to vectorize")
    bake_parser.add_argument("output", help="Output .parquet cartridge filename")
    bake_parser.add_argument("--author", help="Cartridge author metadata", default="Unknown")
    bake_parser.add_argument("--version", help="Cartridge version (e.g., 1.0.0)", default="1.0.0")
    bake_parser.add_argument("--description", help="Cartridge description", default="No description provided.")

    jackin_parser = subparsers.add_parser("jack-in", help="Mount a local .parquet cartridge into archive/cartridges/")
    jackin_parser.add_argument("file", help="Path to local .parquet cartridge")

    unplug_parser = subparsers.add_parser("unplug", help="Unmount a mounted .parquet cartridge by exact name")
    unplug_parser.add_argument("keyword", help="Exact cartridge name or stem to unmount")
    unplug_parser.add_argument(
        "--prefix",
        action="store_true",
        help="Confirm unmounting all cartridges matching a filename prefix (#196)",
    )

    subparsers.add_parser("map", help="Print the LanceDB Index of Keys (Knowledge Map)")

    audit_parser = subparsers.add_parser("audit", help="Synthesize a strategic report from recent archived sessions")
    audit_parser.add_argument("-n", type=int, default=5, help="Number of recent sessions to include")

    recall_parser = subparsers.add_parser("recall", help="Synthesize an answer from archived session transcripts")
    recall_parser.add_argument("query", nargs="+", help="Recall query")

    subparsers.add_parser("sessions", help="List archived sessions for this project")
    search_sessions_parser = subparsers.add_parser(
        "search-sessions", help="Full-text search across archived project sessions"
    )
    search_sessions_parser.add_argument("query", nargs="+", help="Search query")

    bug_parser = subparsers.add_parser("bug", help="Create a structured GitHub Issue via gh CLI (strict mode)")
    bug_parser.add_argument("title", help="Issue title")
    bug_parser.add_argument("--context", help="Architectural context", default="")
    bug_parser.add_argument("--failure", help="Observed failure or goal", default="")
    bug_parser.add_argument("--intent", help="Actionable implementation steps", default="")

    bug_operator_parser = subparsers.add_parser(
        "bug-operator", help="Create a structured GitHub Issue via gh CLI (interactive mode)"
    )
    bug_operator_parser.add_argument("title", help="Issue title")
    bug_operator_parser.add_argument("--context", help="Architectural context", default="")
    bug_operator_parser.add_argument("--failure", help="Observed failure or goal", default="")
    bug_operator_parser.add_argument("--intent", help="Actionable implementation steps", default="")

    fix_parser = subparsers.add_parser("fix", help="Spawn an isolated git worktree under workspace/issue-<id>")
    fix_parser.add_argument("id", help="Issue or task ID")

    projects_parser = subparsers.add_parser(
        "projects",
        aliases=["project"],
        help="GitHub Projects kanban GitOps (board / in-progress / done / …)",
    )
    projects_parser.add_argument("--owner", dest="projects_owner", default=None, help="Project owner (@me or login)")
    projects_parser.add_argument("--number", dest="projects_number", type=int, default=None, help="Project number")
    projects_parser.add_argument(
        "--status-field",
        dest="projects_status_field",
        default=None,
        help="Status single-select field name (default: Status)",
    )
    projects_parser.add_argument(
        "--repo",
        dest="projects_repo",
        default=None,
        help="owner/repo for auto-adding issues (e.g. my-org/my-repo)",
    )
    projects_sub = projects_parser.add_subparsers(dest="projects_command")

    p_board = projects_sub.add_parser("board", help="Kanban snapshot grouped by Status")
    p_board.add_argument("--status", dest="board_status", default=None, help='Filter e.g. "In Progress"')
    p_board.add_argument("-L", "--limit", dest="board_limit", type=int, default=100)
    p_board.add_argument("--json", dest="board_json", action="store_true")

    projects_sub.add_parser("list", help="List projects for owner")
    projects_sub.add_parser("fields", help="List fields / Status options")
    projects_sub.add_parser("doctor", help="Validate gh project scopes + config")

    for _name in ("in-progress", "done", "ready", "todo", "blocked"):
        _p = projects_sub.add_parser(_name, help=f"Set issue Status ({_name})")
        _p.add_argument("issue", type=int, help="GitHub issue number")

    p_set = projects_sub.add_parser("set", help="Set issue Status to a name/alias")
    p_set.add_argument("issue", type=int)
    p_set.add_argument("set_status", help='Status e.g. "In Progress" or done')

    p_view = projects_sub.add_parser("view", help="Show board row + issue detail")
    p_view.add_argument("issue", type=int)

    promote_parser = subparsers.add_parser(
        "promote", help="Archive default branch, merge current worktree branch, and remove clean worktree"
    )
    promote_parser.add_argument("--yes", "-y", action="store_true", help="Confirm merge non-interactively")

    merge_batch_parser = subparsers.add_parser(
        "merge-batch", help="Merge all open remote fix/issue-* branches into default branch"
    )
    merge_batch_parser.add_argument("--push", action="store_true", help="Push merged default branch to origin")
    merge_batch_parser.add_argument("--yes", "-y", action="store_true", help="Confirm batch merge non-interactively")

    search_parser = subparsers.add_parser("search", help="Unified hybrid vector + BM25 search over LanceDB and archived sessions")
    search_parser.add_argument("query", nargs="+")
    search_parser.add_argument("--top-k", type=int)
    search_parser.add_argument("--full", action="store_true")
    search_parser.add_argument("--session", type=str)
    search_parser.add_argument("--json", action="store_true")
    search_parser.add_argument(
        "--no-sessions",
        action="store_true",
        help="Search LanceDB docs/cartridges only, excluding archived session history.db (#186)",
    )

    stats_parser = subparsers.add_parser("stats", help="Show MCP and CLI retrieval telemetry stats (#177)")
    stats_parser.add_argument("--days", type=int, default=None, help="Filter to records from the last N days")
    stats_parser.add_argument("--project", type=str, default=None, help="Filter by project basename")
    stats_parser.add_argument("--json", action="store_true", help="Emit aggregated stats as JSON")

    rh_parser = subparsers.add_parser(
        "recall-hook",
        help="Fast lexical-first prompt-submit auto-recall hook (#185)",
    )
    rh_parser.add_argument("--prompt", type=str, default=None, help="User prompt (or hook JSON on stdin)")
    rh_parser.add_argument("--top-k", type=int, default=3, help="Max high-confidence snippets (default: 3)")
    rh_parser.add_argument("--min-score", type=float, default=0.55, help="Min normalized relevance score (default: 0.55)")
    rh_parser.add_argument("--max-chars", type=int, default=1800, help="Hard character cap (default: 1800)")
    rh_parser.add_argument("--timeout-ms", type=int, default=150, help="Query execution timeout in ms (default: 150)")
    rh_parser.add_argument("--hybrid", action="store_true", help="Opt into hybrid vector + BM25 scoring")
    rh_parser.add_argument("--json", action="store_true", help="Emit JSON output when hits qualify")
    rh_parser.add_argument("--format", choices=("text", "json", "agy"), default="text", help="Output envelope")

    hooks_parser = subparsers.add_parser(
        "hooks",
        help="Manage opt-in prompt-submit recall hooks across harnesses (#185)",
    )
    hooks_sub = hooks_parser.add_subparsers(dest="hooks_command")
    hooks_inst = hooks_sub.add_parser(
        "install-recall",
        help="Non-destructively install or uninstall aim-recall-hook across harnesses",
    )
    hooks_inst.add_argument(
        "--harness",
        default="auto",
        help="Target harness: agy|claude|codex|opencode|all|auto",
    )
    hooks_inst.add_argument("--uninstall", action="store_true", help="Remove aim-recall-hook cleanly")
    hooks_inst.add_argument("--dry-run", action="store_true", help="Preview changes without modifying files")
    hooks_inst.add_argument("--home", default=None, help="Override HOME directory")
    hooks_stat = hooks_sub.add_parser("status", help="Inspect recall hook installation status")
    hooks_stat.add_argument("--home", default=None, help="Override HOME directory")
    hooks_stat.add_argument("--json", action="store_true", help="Output JSON status")

    push_parser = subparsers.add_parser("push", help="Semantic version bump, commit tracked changes, and push")
    push_parser.add_argument("message")
    push_parser.add_argument(
        "--include-untracked",
        "-a",
        action="store_true",
        help="Stage all untracked (non-gitignored) files before committing",
    )

    return parser


COMMAND_HANDLERS = {
    "init": cmd_init,
    "mode": cmd_mode,
    "status": cmd_status,
    "core-memory": cmd_core_memory,
    "search": cmd_search,
    "map": cmd_map,
    "update": cmd_update,
    "config": cmd_config,
    "tui": cmd_config,
    "index": cmd_index,
    "handoff": cmd_handoff,
    "pulse": cmd_handoff,
    "relay": cmd_relay,
    "push": cmd_push,
    "handoff-vnext": cmd_handoff_vnext,
    "delegate": cmd_delegate,
    "vault": cmd_vault,
    "clean": cmd_clean,
    "bake": cmd_bake,
    "exchange": cmd_exchange,
    "jack-in": cmd_jack_in,
    "unplug": cmd_unplug,
    "agy-blackbox": cmd_agy_blackbox,
    "grok-blackbox": cmd_grok_blackbox,
    "codex-blackbox": cmd_codex_blackbox,
    "opencode-blackbox": cmd_opencode_blackbox,
    "audit": cmd_audit,
    "recall": cmd_recall,
    "recall-hook": cmd_recall_hook,
    "hooks": cmd_hooks,
    "sessions": cmd_sessions,
    "search-sessions": cmd_search_sessions,
    "stats": cmd_stats,
    "doctor": cmd_doctor,
    "engine": cmd_engine,
    "health": cmd_health,
    "demo": cmd_demo,
    "vessel": cmd_vessel,
    "compact-handoff": cmd_compact_handoff,
    "seat-backup": cmd_seat_backup,
    "bug": cmd_bug,
    "bug-operator": cmd_bug_operator,
    "projects": cmd_projects,
    "project": cmd_projects,
    "fix": cmd_fix,
    "promote": cmd_promote,
    "merge-batch": cmd_merge_batch,
    "purge": cmd_purge,
    "prune-remote": cmd_prune_remote,
    "uninstall": cmd_uninstall,
}


def _ensure_utf8_stdio() -> None:
    """Prevent UnicodeEncodeError on Windows cp1252 consoles and pipes."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception as exc:
                log_swallowed("aim_cli._ensure_utf8_stdio", exc)


def main():
    _ensure_utf8_stdio()
    if not (len(sys.argv) > 1 and sys.argv[1] == "recall-hook"):
        ensure_hooks_mapped()
    if len(sys.argv) >= 2 and sys.argv[1] == "relay":
        if len(sys.argv) == 2 or (
            sys.argv[2] not in ("run", "status", "rename", "_worker", "-h", "--help")
        ):
            sys.argv = [sys.argv[0], "relay", "run", *sys.argv[2:]]
    parser = build_parser()

    if len(sys.argv) == 1:
        parser.print_help()
        sys.exit(0)

    args = parser.parse_args()
    handler = COMMAND_HANDLERS.get(args.command)
    if handler is None:
        parser.print_help()
        sys.exit(2)
    if args.command in VESSEL_BLOCKED_GITOPS_COMMANDS and _is_active_vessel_workspace(BASE_DIR):
        print(
            f"[VESSEL MODE] Developer GitOps command '{args.command}' is disabled in Vessel ('Easy Mode') seats.\n"
            "Use './aim vessel status|doctor|search|backup' or './aim seat-backup'.",
            file=sys.stderr,
        )
        sys.exit(2)
    handler(args)


if __name__ == "__main__":
    main()
