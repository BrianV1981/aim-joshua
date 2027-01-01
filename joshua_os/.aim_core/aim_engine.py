#!/usr/bin/env python3
"""Shared, versioned MCP engine (Issue #141).

One engine copy is installed under ``~/.aim/engine`` (override with
``AIM_ENGINE_ROOT``) and every harness registers *that* path. Project data
(``<project>/joshua_os/memory_lance``) stays strictly per-project: the MCP
server resolves the database from the active workspace and fails closed when
the project has no index. The engine never stores or borrows another
project's memory.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ENGINE_DIRNAME = "engine"
ENGINE_META = "engine.json"
REQUIREMENTS_STAMP = "requirements.sha256"
PREV_SUFFIX = ".prev"
STAGING_PREFIX = ".staging-"

_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "temp", "CONFIG.json", ".DS_Store")
_PAYLOAD_FILES = ("requirements.txt", "requirements.lock", "setup.sh", "VERSION")
_VERIFY_MODULES = ("lancedb", "tantivy", "fastmcp")


def engine_root(home_dir: str | None = None, explicit: str | None = None) -> str:
    """Resolve the shared engine root: explicit arg -> AIM_ENGINE_ROOT -> ~/.aim/engine."""
    chosen = explicit or os.environ.get("AIM_ENGINE_ROOT", "").strip()
    if chosen:
        return os.path.abspath(os.path.expanduser(chosen))
    home = os.path.abspath(os.path.expanduser(home_dir or "~"))
    return os.path.join(home, ".aim", ENGINE_DIRNAME)


def engine_os_dir(root: str | None = None) -> str:
    return os.path.join(root or engine_root(), "joshua_os")


def mcp_script_path(root: str | None = None) -> str:
    return os.path.join(engine_os_dir(root), ".aim_core", "mcp_lancedb.py")


def venv_python_path(root: str | None = None) -> str:
    """Return the engine venv interpreter or '' when the venv is missing."""
    os_dir = engine_os_dir(root)
    candidates = (
        ("venv", "Scripts", "python.exe"),
        ("venv", "bin", "python3"),
        ("venv", "bin", "python"),
    )
    if os.name != "nt":
        candidates = (
            ("venv", "bin", "python3"),
            ("venv", "bin", "python"),
            ("venv", "Scripts", "python.exe"),
        )
    for parts in candidates:
        candidate = os.path.join(os_dir, *parts)
        if os.path.isfile(candidate):
            return candidate
    return ""


def engine_paths(root: str | None = None) -> tuple[str, str]:
    """Return ``(venv_python, mcp_script)`` for the shared engine."""
    return venv_python_path(root), mcp_script_path(root)


def _read_text(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _read_version(source_os_dir: str) -> str:
    for candidate in (
        os.path.join(source_os_dir, "VERSION"),
        os.path.join(os.path.dirname(os.path.abspath(source_os_dir)), "VERSION"),
    ):
        version = _read_text(candidate)
        if version:
            return version
    try:
        import importlib.metadata

        dist_ver = importlib.metadata.version("aim-joshua").strip()
        if dist_ver:
            return dist_ver if dist_ver.startswith("v") else f"v{dist_ver}"
    except Exception as exc:
        from aim_logging import log_swallowed

        log_swallowed("aim_engine._read_version.metadata", exc)
    return "0.0.0"


def _version_tuple(version: str) -> tuple[int, ...]:
    numbers = re.findall(r"\d+", version or "")
    return tuple(int(n) for n in numbers[:4]) if numbers else (0,)


def installed_version(root: str | None = None) -> str:
    engine_os = engine_os_dir(root)
    return (
        _read_text(os.path.join(engine_os, "VERSION"))
        or _read_text(os.path.join(root or engine_root(), "VERSION"))
        or ""
    )


def is_installed(root: str | None = None) -> bool:
    return bool(venv_python_path(root)) and os.path.isfile(mcp_script_path(root))


def _requirements_hash(*paths: str) -> str:
    hasher = hashlib.sha256()
    found = False
    for p in paths:
        if not p:
            continue
        try:
            raw = Path(p).read_bytes()
        except OSError:
            continue
        hasher.update(raw)
        hasher.update(b"\n")
        found = True
    return hasher.hexdigest() if found else ""


def prev_root(root: str | None = None) -> str:
    """Path to the previous engine snapshot (``<root>.prev``, a sibling of the engine root)."""
    return (root or engine_root()) + PREV_SUFFIX


def verify_imports(root: str | None = None) -> tuple[bool, str]:
    """Import the core runtime modules with the engine venv. Returns ``(ok, detail)``."""
    venv_py = venv_python_path(root)
    if not venv_py:
        return False, "engine venv missing"
    code = "import " + ", ".join(_VERIFY_MODULES)
    try:
        proc = subprocess.run(
            [venv_py, "-c", code],
            capture_output=True,
            text=True,
            timeout=120,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout or "").strip()
    return True, ""


def _stage_engine(source_core: str, source: str, version: str, staging_os: str) -> str:
    """Copy engine code + payload into ``staging_os`` (never a venv or host CONFIG.json)."""
    staging_core = os.path.join(staging_os, ".aim_core")
    shutil.copytree(source_core, staging_core, ignore=_IGNORE)
    for filename in _PAYLOAD_FILES:
        source_file = os.path.join(source, filename)
        if os.path.isfile(source_file):
            shutil.copy2(source_file, os.path.join(staging_os, filename))
    Path(os.path.join(staging_os, "VERSION")).write_text(version, encoding="utf-8")
    return staging_core


def _swap_engine(staging_os: str, dest_os: str, previous_root: str, *, preserve_venv: bool) -> None:
    """Atomically swap a staged engine into ``dest_os``, archiving the old one under ``previous_root``.

    Only the code directory (``.aim_core``) and small payload files are renamed into place;
    the engine venv is left untouched unless ``preserve_venv`` is set (dependency rebuild),
    in which case the old venv is archived alongside the old code for rollback.
    """
    dest_core = os.path.join(dest_os, ".aim_core")
    staging_core = os.path.join(staging_os, ".aim_core")
    prev_os = os.path.join(previous_root, "joshua_os")

    if os.path.isdir(previous_root):
        shutil.rmtree(previous_root, ignore_errors=True)
    os.makedirs(dest_os, exist_ok=True)
    os.makedirs(prev_os, exist_ok=True)

    moved_prev = False
    if os.path.isdir(dest_core):
        os.replace(dest_core, os.path.join(prev_os, ".aim_core"))
        moved_prev = True
    for filename in _PAYLOAD_FILES:
        dest_file = os.path.join(dest_os, filename)
        if os.path.isfile(dest_file):
            os.replace(dest_file, os.path.join(prev_os, filename))
    if preserve_venv:
        dest_venv = os.path.join(dest_os, "venv")
        if os.path.isdir(dest_venv):
            os.replace(dest_venv, os.path.join(prev_os, "venv"))

    try:
        os.replace(staging_core, dest_core)
    except Exception:
        # The swap failed mid-flight; put the old engine back exactly where it was.
        prev_core = os.path.join(prev_os, ".aim_core")
        if moved_prev and os.path.isdir(prev_core) and not os.path.isdir(dest_core):
            os.replace(prev_core, dest_core)
        for filename in _PAYLOAD_FILES:
            prev_file = os.path.join(prev_os, filename)
            dest_file = os.path.join(dest_os, filename)
            if os.path.isfile(prev_file) and not os.path.isfile(dest_file):
                os.replace(prev_file, dest_file)
        prev_venv = os.path.join(prev_os, "venv")
        if preserve_venv and os.path.isdir(prev_venv) and not os.path.isdir(os.path.join(dest_os, "venv")):
            os.replace(prev_venv, os.path.join(dest_os, "venv"))
        raise

    for filename in _PAYLOAD_FILES:
        src = os.path.join(staging_os, filename)
        if os.path.isfile(src):
            os.replace(src, os.path.join(dest_os, filename))


def status(root: str | None = None) -> dict:
    resolved = root or engine_root()
    return {
        "root": resolved,
        "os_dir": engine_os_dir(resolved),
        "version": installed_version(resolved) or "missing",
        "venv": venv_python_path(resolved),
        "script": mcp_script_path(resolved),
        "installed": is_installed(resolved),
    }


def install_engine(
    source_os_dir: str,
    root: str | None = None,
    *,
    force: bool = False,
    build: bool = True,
    python_exe: str | None = None,
) -> dict:
    """Install/refresh the shared engine from ``source_os_dir``.

    Copies the engine code (never a project's ``CONFIG.json`` or database),
    rebuilds the venv only when dependencies changed, refuses silent
    downgrades, and records the installed version in ``engine.json``.
    """
    source = os.path.abspath(source_os_dir)
    source_core = os.path.join(source, ".aim_core")
    if not os.path.isfile(os.path.join(source_core, "mcp_lancedb.py")):
        raise ValueError(f"Invalid engine source '{source}': missing .aim_core/mcp_lancedb.py")

    dest_root = engine_root(explicit=root)
    dest_os = engine_os_dir(dest_root)
    source_version = _read_version(source)
    current_version = installed_version(dest_root)

    if current_version and _version_tuple(source_version) < _version_tuple(current_version) and not force:
        raise RuntimeError(
            f"Refusing to downgrade shared engine {current_version} -> {source_version} "
            f"(re-run with --force to override)"
        )

    os.makedirs(dest_root, exist_ok=True)
    staging_root = os.path.join(dest_root, f"{STAGING_PREFIX}{os.getpid()}-{os.urandom(4).hex()}")
    staging_os = os.path.join(staging_root, "joshua_os")

    stamp_path = os.path.join(dest_root, REQUIREMENTS_STAMP)
    requirements = os.path.join(source, "requirements.txt")
    requirements_lock = os.path.join(source, "requirements.lock")
    wanted_hash = _requirements_hash(requirements, requirements_lock)
    have_venv = bool(venv_python_path(dest_root))
    rebuild = build and (force or not have_venv or _read_text(stamp_path) != wanted_hash)

    built = False
    try:
        os.makedirs(staging_os, exist_ok=True)
        _stage_engine(source_core, source, source_version, staging_os)
        _swap_engine(staging_os, dest_os, prev_root(dest_root), preserve_venv=rebuild)

        if rebuild:
            from bootstrap_install import build_engine_venv

            try:
                build_engine_venv(dest_os, python_exe=python_exe)
            except Exception:
                _restore_or_keep_previous(dest_root)
                raise
            Path(stamp_path).write_text(wanted_hash, encoding="utf-8")
            built = True
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)

    if built or venv_python_path(dest_root):
        ok, detail = verify_imports(dest_root)
        if not ok:
            restored = _restore_or_keep_previous(dest_root)
            raise RuntimeError(
                f"Engine {source_version} failed import verification ({detail}). "
                + (
                    "Previous engine restored."
                    if restored
                    else f"Run './aim engine rollback' (snapshot at {prev_root(dest_root)})."
                )
            )

    metadata = {
        "version": source_version,
        "source": source,
        "engine_root": dest_root,
        "installed_at": datetime.now(timezone.utc).isoformat(),
        "built": built,
        "verified": True,
    }
    Path(os.path.join(dest_root, ENGINE_META)).write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
    )

    if not os.path.isdir(os.path.join(prev_root(dest_root), "joshua_os", ".aim_core")):
        shutil.rmtree(prev_root(dest_root), ignore_errors=True)

    return {
        "root": dest_root,
        "os_dir": dest_os,
        "version": source_version,
        "venv": venv_python_path(dest_root),
        "script": mcp_script_path(dest_root),
        "built": built,
    }


def _restore_or_keep_previous(root: str | None = None) -> bool:
    """Best-effort rollback so MCP stays available when a sync fails mid-build."""
    try:
        rollback(root)
        return True
    except Exception:
        return False


def rollback(root: str | None = None) -> dict:
    """Restore the engine archived at ``engine.prev`` and archive the current one in its place."""
    resolved = engine_root(explicit=root)
    dest_os = engine_os_dir(resolved)
    previous = prev_root(resolved)
    prev_os = os.path.join(previous, "joshua_os")
    prev_core = os.path.join(prev_os, ".aim_core")
    if not os.path.isdir(prev_core):
        raise RuntimeError(
            f"No previous engine snapshot at {previous} to roll back to "
            "(run a sync first, then rollback)."
        )

    dest_core = os.path.join(dest_os, ".aim_core")
    tmp_core = os.path.join(dest_os, ".aim_core.rollback-tmp")
    if os.path.isdir(tmp_core):
        shutil.rmtree(tmp_core, ignore_errors=True)
    if os.path.isdir(dest_core):
        os.replace(dest_core, tmp_core)
    os.replace(prev_core, dest_core)
    if os.path.isdir(tmp_core):
        os.replace(tmp_core, prev_core)

    for filename in _PAYLOAD_FILES:
        dest_file = os.path.join(dest_os, filename)
        prev_file = os.path.join(prev_os, filename)
        tmp_file = dest_file + ".rollback-tmp"
        if os.path.isfile(tmp_file):
            os.remove(tmp_file)
        if os.path.isfile(dest_file):
            os.replace(dest_file, tmp_file)
        if os.path.isfile(prev_file):
            os.replace(prev_file, dest_file)
        if os.path.isfile(tmp_file):
            os.replace(tmp_file, prev_file)

    dest_venv = os.path.join(dest_os, "venv")
    prev_venv = os.path.join(prev_os, "venv")
    if os.path.isdir(prev_venv):
        tmp_venv = os.path.join(dest_os, ".venv.rollback-tmp")
        if os.path.isdir(tmp_venv):
            shutil.rmtree(tmp_venv, ignore_errors=True)
        if os.path.isdir(dest_venv):
            os.replace(dest_venv, tmp_venv)
        os.replace(prev_venv, dest_venv)
        if os.path.isdir(tmp_venv):
            os.replace(tmp_venv, prev_venv)

    try:
        from bootstrap_install import repair_venv_shebangs

        repair_venv_shebangs(dest_os)
    except Exception as exc:
        from aim_logging import log_swallowed

        log_swallowed("aim_engine.sync_engine.repair_venv_shebangs", exc)

    version = installed_version(resolved)
    metadata = {
        "version": version,
        "source": "rollback",
        "engine_root": resolved,
        "rolled_back_at": datetime.now(timezone.utc).isoformat(),
    }
    Path(os.path.join(resolved, ENGINE_META)).write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
    )
    return status(resolved)


def serve_engine(
    *,
    root: str | None = None,
    fallback_os_dir: str | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    transport: str = "streamable-http",
) -> int:
    """Run the optional shared localhost Streamable-HTTP/SSE MCP server (#188)."""
    import sys
    from mcp_lancedb import validate_loopback_host

    bind_host = validate_loopback_host(host)
    if not (1 <= int(port) <= 65535):
        raise ValueError(f"Invalid port {port}: expected 1..65535")
    if transport not in ("streamable-http", "sse"):
        raise ValueError(f"Invalid HTTP transport '{transport}' (expected 'streamable-http' or 'sse')")

    resolved = engine_root(explicit=root)
    if is_installed(resolved):
        py_exe, script = engine_paths(resolved)
    elif fallback_os_dir:
        cand_script = os.path.join(fallback_os_dir, ".aim_core", "mcp_lancedb.py")
        from config_utils import resolve_venv_python

        py_exe = resolve_venv_python(fallback_os_dir)
        script = cand_script
    else:
        here_core = os.path.dirname(os.path.abspath(__file__))
        py_exe = sys.executable
        script = os.path.join(here_core, "mcp_lancedb.py")

    if not os.path.isfile(script):
        raise RuntimeError(f"MCP server script not found at {script}. Run './aim engine sync' first.")

    endpoint_suffix = "/mcp" if transport == "streamable-http" else "/sse"
    url_host = f"[{bind_host}]" if ":" in bind_host else bind_host
    print(
        f"[MCP DAEMON] Serving shared LanceDB MCP on http://{url_host}:{int(port)}{endpoint_suffix} "
        f"(transport={transport}, strict per-project isolation)",
        file=sys.stderr,
        flush=True,
    )
    try:
        return subprocess.call(
            [
                py_exe,
                script,
                "--transport",
                transport,
                "--host",
                bind_host,
                "--port",
                str(int(port)),
            ]
        )
    except KeyboardInterrupt:
        return 0


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Manage the shared J.O.S.H.U.A. MCP engine.")
    parser.add_argument(
        "action",
        nargs="?",
        default="status",
        choices=("status", "sync", "install", "update", "rollback", "serve"),
    )
    parser.add_argument("--source", default=None, help="Engine source joshua_os/ directory (defaults to this install)")
    parser.add_argument("--engine-root", default=None, help="Override the shared engine root")
    parser.add_argument("--force", action="store_true", help="Allow downgrades / rebuild the venv")
    parser.add_argument("--skip-deps", action="store_true", help="Copy code without touching the venv")
    parser.add_argument("--host", default="127.0.0.1", help="Loopback bind host for 'serve' (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="TCP port for 'serve' (default: 8765)")
    parser.add_argument(
        "--transport",
        choices=("streamable-http", "sse"),
        default="streamable-http",
        help="HTTP transport for 'serve' (default: streamable-http)",
    )
    args = parser.parse_args(argv)

    if args.action == "serve":
        try:
            return serve_engine(
                root=args.engine_root,
                fallback_os_dir=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                host=args.host,
                port=args.port,
                transport=args.transport,
            )
        except (ValueError, RuntimeError) as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 2

    if args.action == "status":
        info = status(args.engine_root)
        print("--- SHARED MCP ENGINE ---")
        print(f"Root:    {info['root']}")
        print(f"Version: {info['version']}")
        print(f"Venv:    {info['venv'] or '[missing]'}")
        print(f"Script:  {info['script']}")
        print(f"Status:  {'OK' if info['installed'] else 'NOT INSTALLED'}")
        if not info["installed"]:
            print("Fix: ./aim engine sync")
        return 0

    if args.action == "rollback":
        info = rollback(args.engine_root)
        print(f"[SUCCESS] Rolled back shared MCP engine to {info['version']} at {info['root']}")
        return 0

    source = args.source or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    info = install_engine(
        source,
        root=args.engine_root,
        force=args.force,
        build=not args.skip_deps,
    )
    print(f"[SUCCESS] Shared MCP engine {info['version']} at {info['root']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
