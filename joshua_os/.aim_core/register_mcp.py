#!/usr/bin/env python3
"""
Cross-platform, multi-harness MCP registration for J.O.S.H.U.A. (`search_lancedb`).

Registers the project's `joshua_os/venv` Python + `mcp_lancedb.py` across detected
LLM harnesses (Antigravity IDE/CLI, Grok CLI, OpenAI Codex CLI, OpenCode, and
existing Cursor / Claude Code configs) without polluting unconfigured tools.
Automatically self-heals relative or broken paths from deleted sandboxes while
preserving healthy existing absolute registrations unless `--force` is passed.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

try:
    import tomllib  # Python 3.11+
except ImportError:  # pragma: no cover
    try:
        import tomli as tomllib  # type: ignore
    except ImportError:
        tomllib = None  # type: ignore


SERVER_NAME = "search_lancedb"
ALLOWED_DAEMON_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def build_daemon_url(host: str = "127.0.0.1", port: int = 8765) -> str:
    """Build and validate a strictly loopback Streamable-HTTP MCP URL (#188)."""
    cleaned = (host or "").strip().lower()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if cleaned not in ALLOWED_DAEMON_HOSTS:
        raise ValueError(
            f"Refusing non-loopback daemon host '{host}': only 127.0.0.1, localhost, or ::1 are allowed."
        )
    if not (1 <= int(port) <= 65535):
        raise ValueError(f"Invalid daemon port {port}: expected 1..65535")
    url_host = f"[{cleaned}]" if ":" in cleaned else cleaned
    return f"http://{url_host}:{int(port)}/mcp"


def _validate_daemon_url(url: str) -> str:
    import urllib.parse

    parsed = urllib.parse.urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or (parsed.hostname or "").lower() not in ALLOWED_DAEMON_HOSTS:
        raise ValueError(f"Refusing non-loopback MCP daemon URL: {url!r}")
    return url.strip()


def resolve_mcp_target(project_root: str | None = None, engine_root: str | None = None) -> tuple[str, str]:
    """Return `(venv_python_path, mcp_lancedb_script_path)`.

    With `engine_root`, resolve the shared versioned engine (Issue #141).
    Without it, fall back to the legacy per-project `joshua_os/` copy.
    """
    if engine_root:
        import aim_engine

        venv_py = aim_engine.venv_python_path(engine_root)
        mcp_script = aim_engine.mcp_script_path(engine_root)
        if not venv_py or not os.path.isfile(mcp_script):
            raise RuntimeError(
                f"Shared MCP engine at '{engine_root}' is not installed. Run `./aim engine sync` first."
            )
        return os.path.abspath(venv_py), os.path.abspath(mcp_script)

    if project_root:
        proj = os.path.abspath(project_root)
    else:
        proj = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    os_root = os.path.join(proj, "joshua_os")
    candidates = (
        [
            os.path.join(os_root, "venv", "Scripts", "python.exe"),
            os.path.join(os_root, "venv", "bin", "python3"),
            os.path.join(os_root, "venv", "bin", "python"),
        ]
        if os.name == "nt"
        else [
            os.path.join(os_root, "venv", "bin", "python3"),
            os.path.join(os_root, "venv", "bin", "python"),
            os.path.join(os_root, "venv", "Scripts", "python.exe"),
        ]
    )
    venv_py = next((c for c in candidates if os.path.isfile(c)), sys.executable)
    mcp_script = os.path.join(os_root, ".aim_core", "mcp_lancedb.py")
    return os.path.abspath(venv_py), os.path.abspath(mcp_script)


def _is_healthy_existing_entry(cmd: str | None, script: str | None) -> bool:
    if not cmd or not script:
        return False
    if not (os.path.isabs(cmd) and os.path.isabs(script)):
        return False
    return os.path.isfile(cmd) and os.path.isfile(script)


class CorruptJsonConfigError(ValueError):
    """Raised when an existing JSON/JSONC config file cannot be parsed as strict JSON."""


def _load_json_dict(path: Path) -> dict:
    if not path.is_file():
        return {}
    raw = path.read_text(encoding="utf-8")
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CorruptJsonConfigError(f"{path}: {exc}") from exc
    if not isinstance(data, dict):
        raise CorruptJsonConfigError(f"{path}: top-level JSON value is not an object")
    return data


def _write_text_atomic(path: Path, content: str, *, default_mode: int = 0o600) -> None:
    """Atomically write UTF-8 text while preserving dotfile symlinks and file permissions."""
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
            fh.write(content)
        try:
            os.chmod(tmp_str, mode)
        except OSError as exc:
            from aim_logging import log_swallowed

            log_swallowed("register_mcp._write_text_atomic.chmod", exc)
        os.replace(tmp_str, target)
    except Exception:
        if os.path.exists(tmp_str):
            try:
                os.unlink(tmp_str)
            except OSError as exc:
                from aim_logging import log_swallowed

                log_swallowed("register_mcp._write_text_atomic.cleanup", exc)
        raise


def _write_json_atomic(path: Path, data: dict) -> None:
    _write_text_atomic(path, json.dumps(data, indent=2) + "\n", default_mode=0o600)


def _upsert_standard_mcp_json(
    path: Path,
    venv_py: str,
    mcp_script: str,
    force: bool = False,
    *,
    daemon_url: str | None = None,
) -> bool:
    """Update `{"mcpServers": {"search_lancedb": ...}}` while preserving extra user keys (#151, #188)."""
    try:
        data = _load_json_dict(path)
    except CorruptJsonConfigError as exc:
        print(f"[WARN] Skipping MCP registration (non-standard JSON/JSONC preserved): {exc}", file=sys.stderr)
        return False
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
        data["mcpServers"] = servers

    existing = servers.get(SERVER_NAME)
    if not force and isinstance(existing, dict) and not daemon_url:
        ex_cmd = existing.get("command")
        ex_args = existing.get("args") or []
        ex_script = ex_args[0] if isinstance(ex_args, list) and ex_args else None
        if _is_healthy_existing_entry(ex_cmd, ex_script):
            return True

    merged = dict(existing) if isinstance(existing, dict) else {}
    if daemon_url:
        valid_url = _validate_daemon_url(daemon_url)
        merged.pop("command", None)
        merged.pop("args", None)
        merged["url"] = valid_url
    else:
        merged.pop("url", None)
        merged["command"] = venv_py
        merged["args"] = [mcp_script]
    servers[SERVER_NAME] = merged
    _write_json_atomic(path, data)
    return True


def _upsert_opencode_json(
    path: Path,
    venv_py: str,
    mcp_script: str,
    force: bool = False,
    *,
    daemon_url: str | None = None,
) -> bool:
    """Update OpenCode `{"mcp": {"search_lancedb": ...}}` while preserving extra user keys (#151, #188)."""
    try:
        data = _load_json_dict(path)
    except CorruptJsonConfigError as exc:
        print(f"[WARN] Skipping OpenCode MCP registration (non-standard JSON/JSONC preserved): {exc}", file=sys.stderr)
        return False
    if "$schema" not in data:
        data["$schema"] = "https://opencode.ai/config.json"
    mcp_map = data.get("mcp")
    if not isinstance(mcp_map, dict):
        mcp_map = {}
        data["mcp"] = mcp_map

    existing = mcp_map.get(SERVER_NAME)
    if not force and isinstance(existing, dict) and not daemon_url:
        ex_cmd_list = existing.get("command") or []
        if isinstance(ex_cmd_list, list) and len(ex_cmd_list) >= 2:
            if _is_healthy_existing_entry(str(ex_cmd_list[0]), str(ex_cmd_list[1])):
                return True

    merged = dict(existing) if isinstance(existing, dict) else {}
    if daemon_url:
        valid_url = _validate_daemon_url(daemon_url)
        merged.pop("command", None)
        merged["type"] = "remote"
        merged["url"] = valid_url
    else:
        merged.pop("url", None)
        merged["type"] = "local"
        merged["command"] = [venv_py, mcp_script]
    if "enabled" not in merged:
        merged["enabled"] = True
    mcp_map[SERVER_NAME] = merged
    _write_json_atomic(path, data)
    return True


_TOML_SECTION_RE = re.compile(
    r"(?ms)^\[mcp_servers\.search_lancedb\]\s*\n.*?(?=^\[|\Z)"
)


def _parse_toml_string_token(token: str) -> str | None:
    raw = token.strip()
    if raw.startswith("'") and raw.endswith("'") and len(raw) >= 2:
        return raw[1:-1]
    if raw.startswith('"') and raw.endswith('"'):
        try:
            return json.loads(raw)
        except Exception:
            return None
    return None


def _extract_existing_toml_entry(text: str) -> tuple[str | None, str | None]:
    if tomllib is not None:
        try:
            parsed = tomllib.loads(text)
            entry = (parsed.get("mcp_servers") or {}).get(SERVER_NAME)
            if isinstance(entry, dict):
                cmd = entry.get("command")
                args = entry.get("args") or []
                script = args[0] if isinstance(args, list) and args else None
                return (str(cmd) if cmd else None, str(script) if script else None)
            return None, None
        except Exception as exc:
            from aim_logging import log_swallowed

            log_swallowed("register_mcp.read_registered_mcp_command", exc)

    m = _TOML_SECTION_RE.search(text)
    if not m:
        return None, None
    block = m.group(0)
    cmd_m = re.search(r"""^\s*command\s*=\s*(".*?"|'.*?')""", block, re.M)
    args_m = re.search(r"(?s)^\s*args\s*=\s*\[(.*?)\]", block, re.M)
    cmd = _parse_toml_string_token(cmd_m.group(1)) if cmd_m else None
    script = None
    if args_m:
        first_arg = args_m.group(1).split(",", 1)[0].strip()
        script = _parse_toml_string_token(first_arg)
    return cmd, script


def _upsert_toml_mcp_section(
    path: Path,
    venv_py: str,
    mcp_script: str,
    *,
    include_enabled: bool = False,
    force: bool = False,
    daemon_url: str | None = None,
) -> bool:
    """Update `[mcp_servers.search_lancedb]` in Grok or Codex `config.toml` safely across Windows & POSIX (#194, #151, #188)."""
    existing_text = path.read_text(encoding="utf-8") if path.is_file() else ""
    if existing_text.strip() and tomllib is not None:
        try:
            tomllib.loads(existing_text)
        except Exception as exc:
            print(f"[WARN] Skipping TOML MCP registration (corrupt TOML preserved): {path}: {exc}", file=sys.stderr)
            return False

    if not force and existing_text and not daemon_url:
        ex_cmd, ex_script = _extract_existing_toml_entry(existing_text)
        if _is_healthy_existing_entry(ex_cmd, ex_script):
            return True

    preserved_lines: list[str] = []
    has_enabled_key = False
    section_match = _TOML_SECTION_RE.search(existing_text)
    if section_match:
        body_lines = section_match.group(0).splitlines()[1:]
        skip_multiline_args = False
        for raw_line in body_lines:
            stripped = raw_line.strip()
            if skip_multiline_args:
                if "]" in stripped:
                    skip_multiline_args = False
                continue
            if re.match(r"^command\s*=", stripped):
                continue
            if re.match(r"^url\s*=", stripped):
                continue
            if re.match(r"^args\s*=", stripped):
                if "[" in stripped and "]" not in stripped:
                    skip_multiline_args = True
                continue
            if re.match(r"^enabled\s*=", stripped):
                has_enabled_key = True
            preserved_lines.append(raw_line)
        while preserved_lines and not preserved_lines[-1].strip():
            preserved_lines.pop()

    if daemon_url:
        valid_url = _validate_daemon_url(daemon_url)
        lines = [
            f"[mcp_servers.{SERVER_NAME}]",
            f"url = {json.dumps(valid_url)}",
        ]
    else:
        lines = [
            f"[mcp_servers.{SERVER_NAME}]",
            f"command = {json.dumps(venv_py)}",
            f"args = [{json.dumps(mcp_script)}]",
        ]
    if include_enabled and not has_enabled_key:
        lines.append("enabled = true")
    lines.extend(preserved_lines)
    new_block = "\n".join(lines) + "\n"

    if section_match:
        if existing_text[section_match.end() :]:
            new_block += "\n"
        # Use callable replacement so re.sub never collapses Windows '\\' escapes (#194).
        updated_text = _TOML_SECTION_RE.sub(lambda _: new_block, existing_text, count=1)
    else:
        sep = "" if (not existing_text or existing_text.endswith("\n\n")) else ("\n" if existing_text.endswith("\n") else "\n\n")
        updated_text = existing_text + sep + new_block

    _write_text_atomic(path, updated_text, default_mode=0o600)
    return True


def detect_harnesses(home: Path, detect_path_binaries: bool = True) -> list[str]:
    """Detect installed CLI/IDE harnesses without creating configs for absent tools."""
    found: list[str] = ["agy"]  # Canonical default config (~/.gemini/config/mcp_config.json)

    def _has_bin(name: str) -> bool:
        return bool(detect_path_binaries and shutil.which(name))

    if (home / ".grok").is_dir() or _has_bin("grok"):
        found.append("grok")
    if (home / ".codex").is_dir() or _has_bin("codex"):
        found.append("codex")
    if (home / ".config" / "opencode").is_dir() or (home / ".opencode").is_dir() or _has_bin("opencode"):
        found.append("opencode")
    if (home / ".cursor").is_dir():
        found.append("cursor")
    if (home / ".claude.json").is_file() or (home / ".claude").is_dir():
        found.append("claude")
    return found


def _write_registration_marker(
    engine_root: str, venv_py: str, mcp_script: str, harnesses: list[str]
) -> None:
    """Record which engine version/paths were registered for observability."""
    import aim_engine

    payload = {
        "version": aim_engine.installed_version(engine_root) or "unknown",
        "engine_root": engine_root,
        "venv_python": venv_py,
        "mcp_script": mcp_script,
        "harnesses": harnesses,
        "registered_at": datetime.now(timezone.utc).isoformat(),
    }
    marker = os.path.join(engine_root, "registration.json")
    os.makedirs(engine_root, exist_ok=True)
    tmp = marker + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, marker)


def register_all_harnesses(
    project_root: str | None = None,
    home_dir: str | None = None,
    *,
    force: bool = False,
    harnesses: Iterable[str] | None = None,
    detect_path_binaries: bool = True,
    engine_root: str | None = None,
    daemon_url: str | None = None,
) -> list[str]:
    """Register `search_lancedb` across `harnesses` (default stdio, or opt-in localhost `daemon_url`)."""
    home = Path(home_dir).expanduser() if home_dir else Path.home()
    venv_py, mcp_script = resolve_mcp_target(project_root, engine_root=engine_root)
    if daemon_url:
        daemon_url = _validate_daemon_url(daemon_url)

    target_list = list(harnesses) if harnesses is not None else detect_harnesses(home, detect_path_binaries=detect_path_binaries)
    registered: list[str] = []

    for h in target_list:
        key = h.strip().lower()
        ok = False
        if key == "agy":
            cfg_path = home / ".gemini" / "config" / "mcp_config.json"
            ok = _upsert_standard_mcp_json(cfg_path, venv_py, mcp_script, force=force, daemon_url=daemon_url)
        elif key == "grok":
            cfg_path = home / ".grok" / "config.toml"
            ok = _upsert_toml_mcp_section(
                cfg_path,
                venv_py,
                mcp_script,
                include_enabled=True,
                force=force,
                daemon_url=daemon_url,
            )
        elif key == "codex":
            cfg_path = home / ".codex" / "config.toml"
            ok = _upsert_toml_mcp_section(
                cfg_path,
                venv_py,
                mcp_script,
                include_enabled=False,
                force=force,
                daemon_url=daemon_url,
            )
        elif key == "opencode":
            cfg_path = home / ".config" / "opencode" / "opencode.json"
            ok = _upsert_opencode_json(cfg_path, venv_py, mcp_script, force=force, daemon_url=daemon_url)
        elif key == "cursor":
            cfg_path = home / ".cursor" / "mcp.json"
            ok = _upsert_standard_mcp_json(cfg_path, venv_py, mcp_script, force=force, daemon_url=daemon_url)
        elif key == "claude":
            cfg_path = home / ".claude.json"
            ok = _upsert_standard_mcp_json(cfg_path, venv_py, mcp_script, force=force, daemon_url=daemon_url)
        if ok:
            registered.append(key)

    if engine_root and registered:
        _write_registration_marker(engine_root, venv_py, mcp_script, registered)

    return registered


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Register J.O.S.H.U.A. search_lancedb MCP server across harnesses.")
    parser.add_argument("--project-root", default=None, help="Target project root containing joshua_os/ (legacy mode)")
    parser.add_argument(
        "--engine-root",
        default=None,
        help="Register a shared versioned engine (defaults to ~/.aim/engine when installed)",
    )
    parser.add_argument(
        "--no-engine",
        action="store_true",
        help="Force legacy per-project registration even when a shared engine is installed",
    )
    parser.add_argument("--home", default=None, help="Override HOME directory (for testing)")
    parser.add_argument("--force", action="store_true", help="Overwrite existing healthy MCP registrations")
    parser.add_argument(
        "--harnesses",
        default="auto",
        help="Comma-separated list (agy,grok,codex,opencode,cursor,claude) or 'auto' / 'all'",
    )
    parser.add_argument(
        "--daemon",
        action="store_true",
        help="Opt-in: register against shared localhost Streamable-HTTP daemon ('aim engine serve'); stdio remains default (#188)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Loopback daemon host when --daemon is set (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Loopback daemon port when --daemon is set (default: 8765)")
    args = parser.parse_args(argv)

    daemon_url: str | None = None
    if args.daemon:
        try:
            daemon_url = build_daemon_url(args.host, args.port)
        except ValueError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 2

    engine_root = args.engine_root
    if engine_root is None and not args.no_engine:
        try:
            import aim_engine

            candidate = aim_engine.engine_root(home_dir=args.home)
            if aim_engine.is_installed(candidate):
                engine_root = candidate
        except Exception as exc:
            from aim_logging import log_swallowed

            log_swallowed("register_mcp.main.detect_engine", exc)
            engine_root = None

    if args.harnesses == "auto":
        selected = None
    elif args.harnesses == "all":
        selected = ["agy", "grok", "codex", "opencode", "cursor", "claude"]
    else:
        selected = [x.strip() for x in args.harnesses.split(",") if x.strip()]

    touched = register_all_harnesses(
        project_root=args.project_root,
        home_dir=args.home,
        force=args.force or bool(daemon_url),
        harnesses=selected,
        engine_root=engine_root,
        daemon_url=daemon_url,
    )
    if daemon_url:
        target = f"shared HTTP daemon ({daemon_url})"
    else:
        target = f"shared engine ({engine_root})" if engine_root else "project engine"
    print(f"    [*] Registered search_lancedb MCP server for {target}: {', '.join(touched)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
