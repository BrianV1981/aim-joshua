#!/usr/bin/env python3
"""
Pure-Python cross-platform bootstrap installer for J.O.S.H.U.A.
Supports Windows 10/11, macOS, Linux, and WSL across `clean`, `agent`, `core`, and `vessel` modes.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
try:
    from process_utils import run_cmd
except ImportError:  # pragma: no cover - standalone bootstrap fallback
    def run_cmd(cmd, *, timeout=300, **kwargs):
        return subprocess.run(cmd, timeout=timeout, **kwargs)


REPO_CLONE_URL = "https://github.com/BrianV1981/aim-joshua.git"
RELEASES_LATEST_API_URL = "https://api.github.com/repos/BrianV1981/aim-joshua/releases/latest"
_RELEASE_TAG_RE = re.compile(r"^v?\d+\.\d+\.\d+(?:[-+][A-Za-z0-9._-]+)?$")


def resolve_install_clone_ref(explicit_ref: str | None = None, *, allow_main: bool = False) -> str | None:
    """Resolve a pinned Git release tag for remote clones (failing closed unless allow_main=True) (#192)."""
    import json
    import urllib.request

    chosen = (explicit_ref or os.environ.get("AIM_INSTALL_REF", "")).strip()
    allow_unpinned = bool(allow_main or os.environ.get("AIM_ALLOW_MAIN", "").strip() in ("1", "true", "yes"))
    if chosen:
        if not _RELEASE_TAG_RE.match(chosen) and not allow_unpinned:
            raise RuntimeError(
                f"AIM_INSTALL_REF {chosen!r} is not a pinned release tag. "
                "Set AIM_ALLOW_MAIN=1 (or pass --allow-main) to clone an unpinned branch."
            )
        return chosen

    failure_reason = "GitHub releases/latest response did not include a tag_name"
    try:
        req = urllib.request.Request(
            RELEASES_LATEST_API_URL,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "aim-joshua-installer"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            tag = (payload.get("tag_name") or "").strip()
            if tag:
                return tag
    except Exception as exc:
        failure_reason = str(exc) or exc.__class__.__name__

    if allow_unpinned:
        print(
            f"    [WARN] Release tag lookup failed ({failure_reason}); "
            "cloning unpinned default branch because AIM_ALLOW_MAIN=1 / --allow-main was set.",
            file=sys.stderr,
        )
        return None
    raise RuntimeError(
        f"Failed to resolve latest J.O.S.H.U.A. release tag ({failure_reason}). "
        "Refusing to clone unpinned main; set AIM_INSTALL_REF=<tag> or AIM_ALLOW_MAIN=1 to override."
    )
CONSUMER_GITIGNORE_ENTRIES = (
    "joshua_os/",
    "aim",
    "aim.ps1",
    "aim.cmd",
    "workspace/",
    "archive/",
)

RESERVED_SHELL_ALIAS_NAMES = frozenset(
    {
        "aim",
        "test",
        "cd",
        "pwd",
        "ls",
        "rm",
        "cp",
        "mv",
        "cat",
        "echo",
        "exit",
        "exec",
        "eval",
        "source",
        "export",
        "alias",
        "unalias",
        "set",
        "unset",
        "true",
        "false",
        "python",
        "python3",
        "pip",
        "git",
        "gh",
        "bash",
        "sh",
        "zsh",
        "pwsh",
        "powershell",
        "cmd",
        "sudo",
        "if",
        "then",
        "else",
        "fi",
        "for",
        "while",
        "do",
        "done",
        "case",
        "esac",
    }
)


def sanitize_cli_alias_name(raw_name: str) -> str | None:
    """Return a shell-safe `[A-Za-z_][A-Za-z0-9_-]{0,63}` alias identifier, or None if unsafe/reserved (#199)."""
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", (raw_name or "").strip()).strip("-")
    if slug and slug[0].isdigit():
        slug = f"aim-{slug}"
    slug = slug[:64]
    if not slug or not re.match(r"^[A-Za-z_][A-Za-z0-9_-]{0,63}$", slug):
        return None
    if slug.lower() in RESERVED_SHELL_ALIAS_NAMES:
        return None
    return slug


def is_unsafe_target_dir(target_dir: str, home_dir: str | None = None) -> bool:
    """Refuse installation directly inside $HOME, POSIX `/`, or Windows drive roots (`C:\\`)."""
    raw = (target_dir or "").strip()
    if not raw:
        return True
    if raw in ("/", "\\") or re.match(r"^[A-Za-z]:[/\\]?$", raw):
        return True

    resolved = os.path.abspath(os.path.expanduser(raw)).rstrip("/\\")
    if not resolved or re.match(r"^[A-Za-z]:$", resolved):
        return True

    home_resolved = os.path.abspath(os.path.expanduser(home_dir or "~")).rstrip("/\\")
    if resolved == home_resolved:
        return True
    if os.path.dirname(os.path.abspath(raw)) == os.path.abspath(raw):
        return True
    return False


def resolve_venv_python_path(os_dir: str) -> str:
    candidates = (
        [
            os.path.join(os_dir, "venv", "Scripts", "python.exe"),
            os.path.join(os_dir, "venv", "bin", "python3"),
            os.path.join(os_dir, "venv", "bin", "python"),
        ]
        if os.name == "nt"
        else [
            os.path.join(os_dir, "venv", "bin", "python3"),
            os.path.join(os_dir, "venv", "bin", "python"),
            os.path.join(os_dir, "venv", "Scripts", "python.exe"),
        ]
    )
    return next((c for c in candidates if os.path.isfile(c)), sys.executable)


def repair_venv_shebangs(os_dir: str) -> int:
    """
    Repair stale POSIX console-script `#!.../python*` shebangs inside `<os_dir>/venv/bin`
    when a workspace or virtual environment directory has been moved or cloned.
    Returns the number of script files rewritten.
    """
    if os.name == "nt":
        return 0
    os_dir_abs = os.path.abspath(os_dir)
    bin_dir = Path(os_dir_abs) / "venv" / "bin"
    venv_py = resolve_venv_python_path(os_dir_abs)
    if not bin_dir.is_dir() or not os.path.isfile(venv_py):
        return 0

    target_py = os.path.abspath(venv_py)
    new_shebang = f"#!{target_py}\n".encode("utf-8")
    repaired = 0

    for entry in sorted(bin_dir.iterdir()):
        if entry.is_symlink() or not entry.is_file():
            continue
        try:
            raw = entry.read_bytes()
        except OSError:
            continue
        if not raw.startswith(b"#!") or b"\x00" in raw:
            continue

        nl_idx = raw.find(b"\n")
        first_line = raw[:nl_idx] if nl_idx != -1 else raw
        rest = raw[nl_idx + 1 :] if nl_idx != -1 else b""
        shebang_body = first_line[2:].decode("utf-8", errors="ignore").strip()
        if not shebang_body or shebang_body.startswith("/usr/bin/env"):
            continue

        # Handle both simple `#!/path/to/python3` and `#!"/path with spaces/python3"`
        if shebang_body.startswith('"') and '"' in shebang_body[1:]:
            interp = shebang_body[1 : shebang_body.index('"', 1)]
        else:
            interp = shebang_body.split()[0]

        base = os.path.basename(interp).lower()
        if not base.startswith("python"):
            continue
        if os.path.isfile(interp) and os.path.abspath(interp) == target_py:
            continue

        mode = entry.stat().st_mode & 0o777
        tmp_entry = entry.with_name(entry.name + ".tmp")
        tmp_entry.write_bytes(new_shebang + rest)
        os.chmod(tmp_entry, mode or 0o755)
        os.replace(tmp_entry, entry)
        repaired += 1

    return repaired


def build_engine_venv(os_dir: str, python_exe: str | None = None) -> str:
    """Create `joshua_os/venv` and install `requirements.lock` (falling back to `requirements.txt`) natively across Windows/macOS/Linux."""
    py = python_exe or sys.executable
    os_dir_abs = os.path.abspath(os_dir)
    venv_dir = os.path.join(os_dir_abs, "venv")
    lock_file = os.path.join(os_dir_abs, "requirements.lock")
    req_file = os.path.join(os_dir_abs, "requirements.txt")

    if sys.platform.startswith("linux") and shutil.which("dpkg"):
        chk = run_cmd(["dpkg", "-s", "dbus-x11", "libdbus-1-dev"], capture_output=True)
        if chk.returncode != 0 and shutil.which("sudo"):
            sudo_chk = run_cmd(["sudo", "-n", "true"], timeout=10, capture_output=True)
            if sudo_chk.returncode == 0 and shutil.which("apt-get"):
                run_cmd(["sudo", "apt-get", "update", "-qq"], timeout=300, check=False)
                run_cmd(
                    ["sudo", "apt-get", "install", "-y", "-qq", "dbus-x11", "libdbus-1-dev"],
                    timeout=300,
                    check=False,
                )

    if not os.path.isdir(venv_dir):
        print("    [*] Creating Python Virtual Environment...")
        run_cmd([py, "-m", "venv", venv_dir], check=True)
    else:
        repair_venv_shebangs(os_dir_abs)

    venv_py = resolve_venv_python_path(os_dir_abs)
    print("    [*] Installing Python dependencies...")
    run_cmd([venv_py, "-m", "pip", "install", "-q", "--upgrade", "pip"], check=True)
    dev_req_file = os.path.join(os_dir_abs, "requirements-dev.txt")
    has_tests_dir = os.path.isdir(os.path.join(os.path.dirname(os_dir_abs), "tests"))
    if has_tests_dir and os.path.isfile(dev_req_file):
        if os.path.isfile(lock_file):
            run_cmd([venv_py, "-m", "pip", "install", "-q", "-r", lock_file], check=True)
        run_cmd([venv_py, "-m", "pip", "install", "-q", "-r", dev_req_file], check=True)
    elif os.path.isfile(lock_file):
        run_cmd([venv_py, "-m", "pip", "install", "-q", "-r", lock_file], check=True)
    elif os.path.isfile(req_file):
        run_cmd([venv_py, "-m", "pip", "install", "-q", "-r", req_file], check=True)
    repair_venv_shebangs(os_dir_abs)
    return venv_py


def _copy_if_missing(src: Path, dst: Path, executable_on_posix: bool = False) -> None:
    if not src.is_file() or dst.exists():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    if executable_on_posix and os.name != "nt":
        os.chmod(dst, 0o755)


def _git_init_main(target: Path) -> None:
    """Initialize a Git repository explicitly on branch 'main' across Git 2.28+ and legacy Git."""
    res = run_cmd(
        ["git", "init", "-b", "main"],
        cwd=str(target),
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        run_cmd(["git", "init"], cwd=str(target), check=True, capture_output=True)
        run_cmd(
            ["git", "symbolic-ref", "HEAD", "refs/heads/main"],
            cwd=str(target),
            check=True,
            capture_output=True,
        )


def _create_initial_scaffold_commit(target: Path, *, vessel_mode: bool = False) -> None:
    """Create an initial baseline scaffold commit on newborn 'main' so Day-0 git operations work immediately."""
    candidates = (
        (".gitignore", "README.md", "AGENTS.md", "VESSEL.md", "HANDOFF.md", "profile.md", "config", "docs", "memory-wiki")
        if vessel_mode
        else (".gitignore", "README.md", "AGENTS.md", "TOOLS.md", "memory-wiki")
    )
    to_stage = [rel for rel in candidates if (target / rel).exists()]
    if not to_stage:
        return
    run_cmd(["git", "add", "--"] + to_stage, cwd=str(target), check=True, capture_output=True)
    name_chk = run_cmd(
        ["git", "config", "user.name"], cwd=str(target), capture_output=True, text=True
    )
    email_chk = run_cmd(
        ["git", "config", "user.email"], cwd=str(target), capture_output=True, text=True
    )
    git_cmd = ["git", "-c", "commit.gpgsign=false"]
    if name_chk.returncode != 0 or not name_chk.stdout.strip():
        git_cmd += ["-c", "user.name=J.O.S.H.U.A. Bootstrap"]
    if email_chk.returncode != 0 or not email_chk.stdout.strip():
        git_cmd += ["-c", "user.email=joshua@localhost"]
    commit_msg = (
        "chore: initialize J.O.S.H.U.A. Vessel seat"
        if vessel_mode
        else "chore: initialize J.O.S.H.U.A. workspace"
    )
    git_cmd += ["commit", "-m", commit_msg]
    run_cmd(git_cmd, cwd=str(target), check=True, capture_output=True, text=True)


def _provision_persona_tools_md(persona_name: str, target: Path, home: Path, src_root: Path) -> bool:
    """Copy persona-specific TOOLS.md from local aim-coagents or GitHub if available."""
    safe_name = os.path.basename(persona_name.strip())
    if not safe_name or (target / "TOOLS.md").exists():
        return False
    local_candidates = [
        home / "aim-coagents" / "blueprints" / safe_name / "TOOLS.md",
        src_root.parent / "aim-coagents" / "blueprints" / safe_name / "TOOLS.md",
    ]
    for cand in local_candidates:
        if cand.is_file():
            shutil.copy2(cand, target / "TOOLS.md")
            return True
    import urllib.request
    url = f"https://raw.githubusercontent.com/BrianV1981/aim-coagents/main/blueprints/{safe_name}/TOOLS.md"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            if resp.status == 200:
                content = resp.read().decode("utf-8")
                if content.strip():
                    (target / "TOOLS.md").write_text(content, encoding="utf-8")
                    return True
    except Exception:
        pass
    return False


def _ensure_gitignore(target: Path) -> None:
    gi_path = target / ".gitignore"
    existing_lines = gi_path.read_text(encoding="utf-8", errors="ignore").splitlines() if gi_path.is_file() else []
    normalized = {ln.strip().rstrip("/") for ln in existing_lines if ln.strip() and not ln.strip().startswith("#")}
    to_append = [e for e in CONSUMER_GITIGNORE_ENTRIES if e.rstrip("/") not in normalized]
    if not to_append:
        return
    with gi_path.open("a", encoding="utf-8") as fh:
        if existing_lines and existing_lines[-1].strip() != "":
            fh.write("\n")
        for item in to_append:
            fh.write(f"{item}\n")


def _seed_memory_wiki_and_lance(target: Path, cli_name: str) -> None:
    pages_dir = target / "memory-wiki" / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    idx = target / "memory-wiki" / "index.md"
    if not idx.is_file():
        idx.write_text(f"# {cli_name} — Memory Wiki Index\n\n## Core Pages\n", encoding="utf-8")
    log = target / "memory-wiki" / "log.md"
    if not log.is_file():
        log.write_text(f"# {cli_name} — Memory Wiki Log\n", encoding="utf-8")
    readme = target / "README.md"
    if not readme.is_file():
        readme.write_text(f"# {cli_name}\n", encoding="utf-8")

    default_lance = target / "joshua_os" / "assets" / "default_lance"
    active_lance = target / "joshua_os" / "memory_lance"
    active_lance.mkdir(parents=True, exist_ok=True)
    for rel_dir in (
        Path("archive") / "raw",
        Path("archive") / "history",
        Path("archive") / "cartridges",
        Path("continuity"),
        Path("workstreams"),
    ):
        (target / "joshua_os" / rel_dir).mkdir(parents=True, exist_ok=True)
    if default_lance.is_dir():
        for item in default_lance.iterdir():
            dest_item = active_lance / item.name
            if item.is_dir():
                if dest_item.exists():
                    shutil.rmtree(dest_item)
                shutil.copytree(item, dest_item)
            else:
                shutil.copy2(item, dest_item)


def _resolve_windows_documents_dir(home: Path) -> Path:
    """Resolve the user's Documents folder on Windows, accounting for OneDrive Known Folder Redirection."""
    if os.name == "nt":
        try:
            default_home = Path.home().resolve()
            if home.resolve() == default_home:
                import ctypes

                buf = ctypes.create_unicode_buffer(260)
                # CSIDL_PERSONAL = 5 (Documents)
                if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
                    return Path(buf.value)
        except Exception:
            pass

    onedrive_docs = home / "OneDrive" / "Documents"
    if onedrive_docs.is_dir():
        return onedrive_docs
    env_onedrive = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
    if env_onedrive and os.name == "nt":
        cand = Path(env_onedrive) / "Documents"
        if cand.is_dir():
            return cand
    return home / "Documents"


def _register_windows_powershell_alias(target: Path, cli_name: str, home: Path) -> None:
    """Register a sanitized, single-quote-escaped PowerShell function in $PROFILE (#199)."""
    safe_name = sanitize_cli_alias_name(cli_name)
    if not safe_name:
        print(
            f"    [WARN] Skipping PowerShell profile function for unsafe/reserved name {cli_name!r}; use .\\aim.ps1 instead.",
            file=sys.stderr,
        )
        return

    ps_launcher = target / "aim.ps1"
    ps_escaped = str(ps_launcher).replace("\r", "").replace("\n", "").replace("'", "''")
    docs_root = _resolve_windows_documents_dir(home)

    target_dirs = [docs_root / "WindowsPowerShell"]
    ps7_dir = docs_root / "PowerShell"
    if ps7_dir.is_dir() or shutil.which("pwsh"):
        target_dirs.append(ps7_dir)

    fn_line = f"function {safe_name} {{ & '{ps_escaped}' @args }}"
    pattern = re.compile(rf"^function {re.escape(safe_name)} \{{.*\}}[ \t]*$", re.MULTILINE)
    for ps_dir in target_dirs:
        ps_dir.mkdir(parents=True, exist_ok=True)
        profile_file = ps_dir / "Microsoft.PowerShell_profile.ps1"
        existing = profile_file.read_text(encoding="utf-8", errors="ignore") if profile_file.is_file() else ""
        if pattern.search(existing):
            updated = pattern.sub(lambda _: fn_line, existing)
            profile_file.write_text(updated, encoding="utf-8")
        else:
            sep = "" if (not existing or existing.endswith("\n")) else "\n"
            profile_file.write_text(f"{existing}{sep}# A.I.M. CLI - {safe_name}\n{fn_line}\n", encoding="utf-8")


def _apply_post_install_preferences(
    target: Path,
    dst_os: Path,
    *,
    mode: str,
    operator_name: str = "",
    embedding_provider: str | None = None,
    embedding_model: str | None = None,
    embedding_endpoint: str | None = None,
    enable_recall_hook: bool = False,
    home: Path | None = None,
) -> None:
    """Apply optional Day-0 operator personalization, embedding config, and recall-hook registration (#215)."""
    import json

    clean_op = (operator_name or "").strip()
    if mode in ("clean", "agent") and clean_op and not clean_op.startswith("[ASK OPERATOR"):
        agents_file = target / "AGENTS.md"
        placeholder = "[ASK OPERATOR FOR THEIR NAME AND FILL IT IN HERE USING FILE EDIT TOOLS]"
        if agents_file.is_file() and not agents_file.is_symlink():
            try:
                txt = agents_file.read_text(encoding="utf-8")
                if placeholder in txt:
                    agents_file.write_text(txt.replace(placeholder, clean_op, 1), encoding="utf-8")
            except OSError:
                pass

    if embedding_provider:
        cfg_path = dst_os / ".aim_core" / "CONFIG.json"
        cfg_data: dict = {}
        if cfg_path.is_file():
            try:
                loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cfg_data = loaded
            except Exception:
                cfg_data = {}
        models_blk = cfg_data.setdefault("models", {})
        if not isinstance(models_blk, dict):
            models_blk = {}
            cfg_data["models"] = models_blk
        prov = embedding_provider.strip().lower()
        default_mod = "gemini-embedding-001" if prov == "google" else "nomic-embed-text"
        default_ep = (
            "https://generativelanguage.googleapis.com"
            if prov == "google"
            else "http://127.0.0.1:11434/api/embeddings"
        )
        models_blk["embedding_provider"] = prov
        models_blk["embedding"] = (embedding_model or "").strip() or default_mod
        models_blk["embedding_endpoint"] = (embedding_endpoint or "").strip() or default_ep
        cfg_data.setdefault("paths", {"project_root": str(target), "os_root": str(dst_os), "aim_root": str(dst_os)})
        cfg_data.setdefault(
            "settings",
            {"obsidian_vault_path": str(target / "memory-wiki"), "allowed_root": str(target)},
        )
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps(cfg_data, indent=2) + "\n", encoding="utf-8")
        try:
            from blackbox_vault import harden_sensitive_path

            harden_sensitive_path(cfg_path, is_dir=False)
        except Exception:
            pass

    if enable_recall_hook:
        try:
            from recall_hook import _detect_hook_harnesses, manage_recall_hooks

            eff_home = home or Path.home()
            detected = _detect_hook_harnesses(eff_home) or ["agy"]
            manage_recall_hooks(harnesses=detected, home_dir=str(eff_home))
        except Exception as exc:
            print(f"    [WARN] Optional prompt auto-recall hook setup skipped: {exc}", file=sys.stderr)


def run_guided_installer_wizard(
    target_dir: str,
    *,
    input_fn=None,
    output_fn=print,
    use_controlling_tty: bool = False,
) -> dict:
    """Zero-dependency stdlib interactive setup wizard for J.O.S.H.U.A. (#215)."""
    tty_handle = None
    if input_fn is not None:
        prompt_reader = input_fn
    elif use_controlling_tty and (sys.stdin is None or not sys.stdin.isatty()):
        tty_dev = "CONIN$" if os.name == "nt" else "/dev/tty"
        try:
            tty_handle = open(tty_dev, "r", encoding="utf-8", errors="replace")

            def _read_from_tty(prompt_text: str = "") -> str:
                output_fn(prompt_text, end="", flush=True)
                line = tty_handle.readline()
                if line == "":
                    raise EOFError
                return line.rstrip("\r\n")

            prompt_reader = _read_from_tty
        except OSError:
            return {"mode": "clean"}
    else:
        prompt_reader = input

    def _ask(prompt_label: str, default: str = "") -> str:
        suffix = f" [{default}]" if default else ""
        try:
            raw = prompt_reader(f"{prompt_label}{suffix}: ")
        except (EOFError, KeyboardInterrupt):
            return default
        if raw is None:
            return default
        val = str(raw).strip()
        return val if val else default

    try:
        output_fn("")
        output_fn("============================================================")
        output_fn("  J.O.S.H.U.A. GUIDED WORKSPACE INSTALLER")
        output_fn(f"  Target Workspace: {Path(target_dir).resolve()}")
        output_fn("============================================================")
        output_fn("Select Operating Mode (you can switch anytime via './aim mode toggle' or './aim config'):")
        output_fn("  [1] Developer GitOps Mode (Default) — Worktree isolation, Kanban & /aim-handoff")
        output_fn("  [2] Auto Memory Mode (Vessel)       — Self-managing SQLite Baton-Relay + Memory Wiki")
        output_fn("  [3] Specialist Co-Agent Blueprint   — Domain persona from aim-coagents")
        mode_choice = _ask("Choose mode (1/2/3)", "1").lower()

        result: dict = {
            "mode": "clean",
            "persona_name": None,
            "vessel_template": "personal",
            "vessel_name": "J.O.S.H.U.A. Vessel",
            "operator_name": "",
            "operator_email": "",
            "embedding_provider": None,
            "embedding_model": None,
            "embedding_endpoint": None,
            "enable_recall_hook": False,
        }

        if mode_choice in ("2", "auto", "vessel", "easy"):
            result["mode"] = "vessel"
            output_fn("\nSelect Auto Memory Seat Template:")
            output_fn("  [1] personal  — Personal assistant, notes & everyday research")
            output_fn("  [2] concierge — Client/customer operations & scheduling")
            output_fn("  [3] analyst   — Deep domain research & executive synthesis")
            tpl_choice = _ask("Choose template (1/2/3)", "1").lower()
            tpl_map = {"1": "personal", "2": "concierge", "3": "analyst"}
            result["vessel_template"] = tpl_map.get(tpl_choice, tpl_choice if tpl_choice in ("personal", "concierge", "analyst") else "personal")
            result["vessel_name"] = _ask("Assistant Display Name", "J.O.S.H.U.A. Vessel")
            result["operator_name"] = _ask("Your Name (optional, Enter to skip)", "")
            result["operator_email"] = _ask("Your Email (optional, Enter to skip)", "")
        elif mode_choice in ("3", "agent", "coagent"):
            result["mode"] = "agent"
            result["persona_name"] = _ask("Co-Agent Persona Blueprint Name (e.g. aim-auditor)", "") or None
            result["operator_name"] = _ask("Your Name (optional, Enter to skip)", "")
        else:
            result["mode"] = "clean"
            result["operator_name"] = _ask("Your Name for AGENTS.md (optional, Enter to skip)", "")

        output_fn("\nSelect 768-dim Hybrid Vector Embedding Engine:")
        output_fn("  [1] Local Ollama (nomic-embed-text — offline-capable default)")
        output_fn("  [2] Google Gemini API (gemini-embedding-001)")
        output_fn("  [3] OpenAI-Compatible Endpoint")
        emb_choice = _ask("Choose embedding engine (1/2/3)", "1").lower()
        if emb_choice in ("2", "google", "gemini"):
            result["embedding_provider"] = "google"
            result["embedding_model"] = "gemini-embedding-001"
            result["embedding_endpoint"] = "https://generativelanguage.googleapis.com"
        elif emb_choice in ("3", "openai", "openai-compat"):
            result["embedding_provider"] = "openai-compat"
            result["embedding_model"] = _ask("Embedding Model ID", "text-embedding-3-small")
            result["embedding_endpoint"] = _ask("Embedding Endpoint URL", "https://api.openai.com/v1/embeddings")
        else:
            result["embedding_provider"] = "local"
            result["embedding_model"] = "nomic-embed-text"
            result["embedding_endpoint"] = "http://127.0.0.1:11434/api/embeddings"

        hook_ans = _ask("\nEnable <50ms prompt-submit auto-recall hook across detected harnesses? (y/N)", "n").lower()
        result["enable_recall_hook"] = hook_ans in ("y", "yes", "1", "true")
        output_fn("")
        return result
    finally:
        if tty_handle is not None:
            try:
                tty_handle.close()
            except OSError:
                pass


def install_project(
    target_dir: str,
    *,
    mode: str = "clean",
    source_dir: str | None = None,
    persona_name: str | None = None,
    vessel_template: str = "personal",
    vessel_name: str = "J.O.S.H.U.A. Vessel",
    operator_name: str = "",
    operator_email: str = "",
    skip_deps: bool = False,
    home_dir: str | None = None,
    skip_shell_rc: bool = False,
    install_ref: str | None = None,
    allow_main: bool = False,
    embedding_provider: str | None = None,
    embedding_model: str | None = None,
    embedding_endpoint: str | None = None,
    enable_recall_hook: bool = False,
) -> Path:
    """Install J.O.S.H.U.A. (`clean`, `agent`, `core`, or `vessel`) into `target_dir`."""
    if mode not in ("clean", "agent", "core", "vessel"):
        raise ValueError(f"Unsupported install mode: {mode!r}")

    if is_unsafe_target_dir(target_dir, home_dir=home_dir):
        raise RuntimeError(
            f"[ERROR] Refusing to install directly in {target_dir}. "
            "Create and cd into a dedicated project folder first."
        )

    target = Path(target_dir).resolve()
    target.mkdir(parents=True, exist_ok=True)
    cli_name = target.name
    home = Path(home_dir).expanduser().resolve() if home_dir else Path.home()

    temp_clone: Path | None = None
    try:
        if source_dir:
            src_root = Path(source_dir).resolve()
        else:
            clone_ref = resolve_install_clone_ref(install_ref, allow_main=allow_main)
            temp_clone = target / ".aim_temp_clone"
            if temp_clone.exists():
                shutil.rmtree(temp_clone)
            ref_display = clone_ref or "main"
            print(f"[*] Step 1: Cloning J.O.S.H.U.A. Operating System ({ref_display})...")
            clone_cmd = ["git", "clone", "--depth", "1"]
            if clone_ref:
                clone_cmd += ["--branch", clone_ref]
            clone_cmd += [REPO_CLONE_URL, str(temp_clone)]
            run_cmd(clone_cmd, check=True, timeout=300)
            src_root = temp_clone

        src_os = src_root / "joshua_os"
        if not (src_os / ".aim_core").is_dir():
            raise RuntimeError(f"Invalid J.O.S.H.U.A. source directory: {src_root}")

        dst_os = target / "joshua_os"
        print(f"[*] Step 2: Scaffolding Sovereign Environment ({mode} mode)...")

        if mode == "core":
            if src_root != target:
                for entry in src_root.iterdir():
                    if entry.name == ".aim_temp_clone":
                        continue
                    dest_entry = target / entry.name
                    if entry.is_dir():
                        if dest_entry.exists():
                            shutil.rmtree(dest_entry)
                        shutil.copytree(entry, dest_entry)
                    else:
                        shutil.copy2(entry, dest_entry)
            _seed_memory_wiki_and_lance(target, cli_name)
        else:
            excluded = {
                "tests",
                "benchmarks",
                "memory-wiki",
                "__pycache__",
                "venv",
                "memory_lance",
                "archive",
                "continuity",
                "workstreams",
                "CONFIG.json",
                "DAEMON_PULSE.md",
                "planning-artifacts",
                "default_engrams",
                "requirements-dev.txt",
            }
            if mode in ("agent", "vessel"):
                excluded.update({"docs", "skills", "workspace"})

            if dst_os.exists():
                shutil.rmtree(dst_os)
            shutil.copytree(
                src_os,
                dst_os,
                ignore=shutil.ignore_patterns(*excluded),
            )
            if (src_root / "VERSION").is_file():
                shutil.copy2(src_root / "VERSION", dst_os / "VERSION")

            for wrapper_name in ("aim", "aim.ps1", "aim.cmd"):
                _copy_if_missing(
                    src_root / wrapper_name,
                    target / wrapper_name,
                    executable_on_posix=(wrapper_name == "aim"),
                )

            core_mod_dir = str(dst_os / ".aim_core")
            if core_mod_dir not in sys.path:
                sys.path.insert(0, core_mod_dir)

            if mode == "vessel":
                import json

                import aim_vessel
                from blackbox_vault import harden_sensitive_path

                had_git = (target / ".git").exists()
                aim_vessel.prune_developer_docs_for_vessel_seat(dst_os)
                seat_info = aim_vessel.scaffold_seat(
                    target,
                    vessel_name=vessel_name,
                    template=vessel_template,
                    operator_name=operator_name,
                    operator_email=operator_email,
                    local_git_ledger=not had_git,
                )
                engine_ver = "1.11.1"
                if (dst_os / "VERSION").is_file():
                    engine_ver = (dst_os / "VERSION").read_text(encoding="utf-8").strip().lstrip("v") or engine_ver
                cfg_payload = {
                    "mode": "vessel",
                    "agent_identity": {
                        "name": vessel_name,
                        "role": f"J.O.S.H.U.A. Vessel Seat ({vessel_template})",
                        "version": engine_ver,
                    },
                    "paths": {
                        "project_root": str(target),
                        "os_root": str(dst_os),
                        "aim_root": str(dst_os),
                        "core_dir": str(dst_os / "core"),
                        "docs_dir": str(target / "docs"),
                        "hooks_dir": str(dst_os / "hooks"),
                        "archive_dir": str(dst_os / "archive"),
                        "archive_raw_dir": str(dst_os / "archive" / "raw"),
                        "memory_dir": str(dst_os / "memory_lance"),
                        "continuity_dir": str(dst_os / "continuity"),
                        "src_dir": str(dst_os / ".aim_core"),
                        "wiki_dir": str(target / "memory-wiki"),
                    },
                    "settings": {
                        "mode": "vessel",
                        "vessel_template": vessel_template,
                        "obsidian_vault_path": str(target / "memory-wiki"),
                        "allowed_root": str(target),
                    },
                }
                cfg_path = dst_os / ".aim_core" / "CONFIG.json"
                cfg_path.write_text(json.dumps(cfg_payload, indent=2) + "\n", encoding="utf-8")
                harden_sensitive_path(cfg_path, is_dir=False)
                _ensure_gitignore(target)
                _seed_memory_wiki_and_lance(target, cli_name)
                aim_vessel.sync_vessel_seat_lance_index(target, dst_os, replace_seed=True)
                if not had_git and seat_info.get("git_local_only"):
                    _create_initial_scaffold_commit(target, vessel_mode=True)
            else:
                import aim_init

                if mode == "agent" and persona_name:
                    status = aim_init.provision_agents_md(str(target), persona_name=persona_name)
                    _provision_persona_tools_md(persona_name, target, home, src_root)
                    if status == "persona_blueprint":
                        print(f"    [*] Installed Co-Agent persona blueprint: {persona_name}")
                    else:
                        print(
                            f"    [!] Persona '{persona_name}' not found in aim-coagents; "
                            f"installed J.O.S.H.U.A. AGENTS.md ({status})."
                        )
                else:
                    _copy_if_missing(src_root / "AGENTS.md", target / "AGENTS.md")
                    aim_init.provision_agents_md(str(target), persona_name=None)

                _copy_if_missing(src_root / "TOOLS.md", target / "TOOLS.md")

                had_git = (target / ".git").exists()
                if not had_git:
                    _git_init_main(target)

                _ensure_gitignore(target)
                _seed_memory_wiki_and_lance(target, cli_name)
                if not had_git:
                    _create_initial_scaffold_commit(target)

        if not skip_deps:
            build_engine_venv(str(dst_os))

        core_mod_dir = str(dst_os / ".aim_core")
        if core_mod_dir not in sys.path:
            sys.path.insert(0, core_mod_dir)
        import register_mcp

        engine_root = None
        try:
            import aim_engine

            # Keep the shared engine under the effective HOME (hermetic installs/tests included).
            engine_info = aim_engine.install_engine(
                str(dst_os),
                root=aim_engine.engine_root(home_dir=str(home)),
                build=not skip_deps,
            )
            if aim_engine.is_installed(engine_info["root"]):
                engine_root = engine_info["root"]
                print(f"    [*] Shared MCP engine ready: {engine_info['version']} ({engine_root})")
            else:
                print(
                    "    [WARN] Shared engine code synced without a venv (--skip-deps); "
                    "run './aim engine sync' to finish.",
                    file=sys.stderr,
                )
        except Exception as exc:
            print(f"    [WARN] Shared MCP engine install failed: {exc}", file=sys.stderr)
            print("    [WARN] Falling back to this project's engine for MCP registration.", file=sys.stderr)
            print("    [WARN] Run './aim engine sync' after installation to migrate.", file=sys.stderr)

        register_mcp.register_all_harnesses(
            project_root=str(target),
            home_dir=str(home) if home_dir else None,
            force=bool(engine_root),
            detect_path_binaries=(home_dir is None),
            engine_root=engine_root,
        )

        # Register AGY trusted workspace (and POSIX trust helper persistence) when running against real HOME
        if home_dir is None:
            try:
                if os.name != "nt":
                    trust_src = dst_os / ".aim_core" / "agy_workspace_trust.py"
                    if trust_src.is_file():
                        share_dir = Path.home() / ".local" / "share" / "aim-joshua"
                        share_dir.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(trust_src, share_dir / "agy_workspace_trust.py")
                    wrapper_sh = dst_os / "scripts" / "install_agy_trust_wrapper.sh"
                    if wrapper_sh.is_file() and shutil.which("bash"):
                        run_cmd(["bash", str(wrapper_sh)], timeout=60, check=False)

                import agy_workspace_trust

                agy_workspace_trust.ensure_workspace_trusted(str(target), quiet=True)
            except Exception:
                pass

        if not skip_shell_rc:
            safe_alias = sanitize_cli_alias_name(cli_name)
            if not safe_alias:
                print(
                    f"    [WARN] Skipping shell alias registration for unsafe/reserved folder name {cli_name!r}; "
                    "use ./aim (or .\\aim.ps1) instead.",
                    file=sys.stderr,
                )
            elif os.name == "nt":
                _register_windows_powershell_alias(target, safe_alias, home)
            else:
                alias_sh = dst_os / "link_cli_alias.sh"
                if alias_sh.is_file() and shutil.which("bash"):
                    run_cmd(["bash", str(alias_sh), str(target), safe_alias], timeout=60, check=False)

        _apply_post_install_preferences(
            target,
            dst_os,
            mode=mode,
            operator_name=operator_name,
            embedding_provider=embedding_provider,
            embedding_model=embedding_model,
            embedding_endpoint=embedding_endpoint,
            enable_recall_hook=enable_recall_hook,
            home=home,
        )

        return target
    finally:
        if temp_clone and temp_clone.exists():
            shutil.rmtree(temp_clone, ignore_errors=True)


def _is_headless_environment() -> bool:
    if os.environ.get("AIM_HEADLESS", "").strip().lower() in ("1", "true", "yes"):
        return True
    if os.environ.get("CI", "").strip().lower() in ("1", "true", "yes"):
        return True
    if os.environ.get("DEBIAN_FRONTEND", "").strip().lower() == "noninteractive":
        return True
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="J.O.S.H.U.A. Cross-Platform Bootstrap Installer")
    parser.add_argument("--mode", choices=["clean", "agent", "core", "vessel"], default=None)
    parser.add_argument(
        "--wizard",
        "--guided",
        dest="wizard",
        action="store_true",
        help="Launch interactive guided setup wizard (Developer Mode vs Auto Memory Mode, embeddings, recall hook)",
    )
    parser.add_argument(
        "--headless",
        "--non-interactive",
        dest="headless",
        action="store_true",
        help="Run non-interactively without guided prompts",
    )
    parser.add_argument("--target", default=os.getcwd(), help="Target project directory (default: cwd)")
    parser.add_argument("--source", default=None, help="Optional local aim-joshua source checkout")
    parser.add_argument("--persona", default=None, help="Optional Co-Agent persona name for --mode agent")
    parser.add_argument(
        "--template",
        choices=["personal", "concierge", "analyst"],
        default="personal",
        help="Vessel seat template when --mode vessel is used (default: personal)",
    )
    parser.add_argument("--vessel-name", default="J.O.S.H.U.A. Vessel", help="Friendly Vessel persona name")
    parser.add_argument("--operator-name", default="", help="Operator display name for AGENTS.md / profile.md")
    parser.add_argument("--operator-email", default="", help="Operator email for Vessel profile.md")
    parser.add_argument(
        "--embedding-provider",
        choices=["local", "google", "openai-compat"],
        default=None,
        help="Optional initial 768-dim embedding provider in CONFIG.json",
    )
    parser.add_argument("--embedding-model", default=None, help="Optional initial embedding model name")
    parser.add_argument("--embedding-endpoint", default=None, help="Optional initial embedding endpoint URL")
    parser.add_argument(
        "--enable-recall-hook",
        action="store_true",
        help="Enable opt-in <50ms prompt-submit auto-recall hook across detected harnesses",
    )
    parser.add_argument("--skip-deps", action="store_true", help="Skip Python venv creation and pip install")
    parser.add_argument("--home", default=None, help="Override HOME directory (testing)")
    parser.add_argument("--skip-shell-rc", action="store_true", help="Skip shell RC / PowerShell profile alias registration")
    parser.add_argument("--ref", default=None, help="Pinned Git release tag to clone (defaults to latest GitHub release)")
    parser.add_argument("--allow-main", action="store_true", help="Allow unpinned main clone when release lookup fails")
    args = parser.parse_args(argv)

    skip_deps = bool(args.skip_deps or os.environ.get("AIM_SKIP_DEPS") == "1")
    home_override = args.home or os.environ.get("AIM_HOME_OVERRIDE") or None
    skip_shell_rc = bool(args.skip_shell_rc or os.environ.get("AIM_SKIP_SHELL_RC") == "1")
    source_override = args.source or os.environ.get("AIM_INSTALL_SOURCE") or None

    env_mode = os.environ.get("AIM_INSTALL_MODE", "").strip().lower() or None
    chosen_mode = args.mode or (env_mode if env_mode in ("clean", "agent", "core", "vessel") else None)
    persona_name = args.persona
    vessel_template = args.template
    vessel_name = args.vessel_name
    operator_name = args.operator_name
    operator_email = args.operator_email
    embedding_provider = args.embedding_provider
    embedding_model = args.embedding_model
    embedding_endpoint = args.embedding_endpoint
    enable_recall_hook = bool(args.enable_recall_hook)

    explicit_headless = bool(
        args.headless or os.environ.get("AIM_HEADLESS", "").strip().lower() in ("1", "true", "yes")
    )
    should_run_wizard = False
    if not explicit_headless:
        if args.wizard:
            should_run_wizard = True
        elif chosen_mode is None and not _is_headless_environment() and sys.stdout is not None and sys.stdout.isatty():
            should_run_wizard = True

    if should_run_wizard:
        wiz = run_guided_installer_wizard(args.target)
        chosen_mode = wiz.get("mode") or chosen_mode or "clean"
        persona_name = wiz.get("persona_name") or persona_name
        vessel_template = wiz.get("vessel_template") or vessel_template
        vessel_name = wiz.get("vessel_name") or vessel_name
        operator_name = wiz.get("operator_name") or operator_name
        operator_email = wiz.get("operator_email") or operator_email
        embedding_provider = embedding_provider or wiz.get("embedding_provider")
        embedding_model = embedding_model or wiz.get("embedding_model")
        embedding_endpoint = embedding_endpoint or wiz.get("embedding_endpoint")
        enable_recall_hook = enable_recall_hook or bool(wiz.get("enable_recall_hook"))

    final_mode = chosen_mode or "clean"

    try:
        installed = install_project(
            target_dir=args.target,
            mode=final_mode,
            source_dir=source_override,
            persona_name=persona_name,
            vessel_template=vessel_template,
            vessel_name=vessel_name,
            operator_name=operator_name,
            operator_email=operator_email,
            skip_deps=skip_deps,
            home_dir=home_override,
            skip_shell_rc=skip_shell_rc,
            install_ref=args.ref,
            allow_main=args.allow_main,
            embedding_provider=embedding_provider,
            embedding_model=embedding_model,
            embedding_endpoint=embedding_endpoint,
            enable_recall_hook=enable_recall_hook,
        )
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print("")
    print("--- INSTALLATION COMPLETE ---")
    print(f"Installed J.O.S.H.U.A. ({final_mode}) into {installed}")
    if os.name == "nt":
        print("Next steps (PowerShell / CMD):")
        print("  1. .\\aim.ps1 doctor   (or: aim.cmd doctor)")
        print("  2. .\\aim.ps1 config   (open Sovereign Cockpit TUI or toggle Auto Memory Mode via .\\aim.ps1 mode toggle)")
        print("  3. Customize AGENTS.md and run: .\\aim.ps1 index")
    else:
        safe_hint = sanitize_cli_alias_name(installed.name)
        alias_hint = f"       (or: {safe_hint} doctor)" if safe_hint else ""
        print("Next steps:")
        print("  1. source ~/.bashrc   (or ~/.zshrc)")
        print(f"  2. ./aim doctor{alias_hint}")
        print("  3. ./aim config       (open Sovereign Cockpit TUI or toggle Auto Memory Mode via ./aim mode toggle)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
