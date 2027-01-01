#!/usr/bin/env python3
"""Vault and Blackbox CLI command handlers for J.O.S.H.U.A."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile

_CORE_DIR = os.path.dirname(os.path.abspath(__file__))
if _CORE_DIR not in sys.path:
    sys.path.insert(0, _CORE_DIR)


def cmd_handoff_vnext(args):
    """Handoff vNext pipelines (handoff / blackbox-cron / e2e-staged)."""
    import importlib.util
    from config_utils import OS_ROOT, PROJECT_ROOT

    os_root = OS_ROOT if os.path.isdir(os.path.join(OS_ROOT, "handoff")) else os.path.dirname(_CORE_DIR)
    has_handoff = os.path.isfile(os.path.join(os_root, "handoff", "cli.py")) or (
        importlib.util.find_spec("handoff") is not None
    )
    if not has_handoff:
        print(
            "[ERROR] 'handoff-vnext' requires a full J.O.S.H.U.A. OS workspace (joshua_os/handoff/). "
            "Run the Quickstart OS installer or execute inside an initialized workspace.",
            file=sys.stderr,
        )
        sys.exit(1)
    default_vessel = PROJECT_ROOT if os.path.isdir(PROJECT_ROOT) else os.path.dirname(os_root)
    vessel = os.path.abspath(getattr(args, "vessel_root", None) or default_vessel)
    proj = os.path.abspath(getattr(args, "project_root", None) or vessel)
    env = os.environ.copy()
    env["PYTHONPATH"] = os_root + os.pathsep + _CORE_DIR + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    env.setdefault("AIM_BLACKBOX_ALLOW_CRON", "1")
    cmd = [
        sys.executable,
        "-m",
        "handoff.cli",
        args.vnext_command,
        "--adapter",
        getattr(args, "adapter", None) or "agy",
        "--vessel-root",
        vessel,
        "--project-root",
        proj,
        "--limit",
        str(getattr(args, "limit", 50) or 50),
    ]
    if getattr(args, "session_id", None):
        cmd += ["--session-id", args.session_id]
    if getattr(args, "fixture_root", None):
        cmd += ["--fixture-root", args.fixture_root]
    if getattr(args, "marker", None):
        cmd += ["--marker", args.marker]
    if getattr(args, "json", False):
        cmd.append("--json")
    raise SystemExit(subprocess.call(cmd, env=env, cwd=vessel))


def _resolve_vessel_root(args) -> str:
    raw = getattr(args, "vessel_root", None) or getattr(args, "vessel", None)
    return os.path.abspath(os.path.expanduser(raw)) if raw else os.getcwd()


def _validate_cli_session_id(raw_sid: str) -> str:
    from blackbox_vault import validate_session_id

    try:
        return validate_session_id(raw_sid)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


def cmd_vault(args):
    """Operator forensic black box (audit/verify/seal/doctor/export-key). Non-agent critical path."""
    from blackbox_vault import (
        audit_vault,
        export_blackbox_key,
        seal_for_reincarnate,
        vault_session,
        verify_manifest,
    )

    vessel = _resolve_vessel_root(args)
    sub = getattr(args, "vault_command", None)
    force = bool(getattr(args, "force", False))
    if sub == "audit":
        sid = _validate_cli_session_id(args.session_id)
        plain = audit_vault(sid, vessel_root=vessel)
        sys.exit(0 if plain is not None else 1)
    elif sub == "verify":
        sid = _validate_cli_session_id(args.session_id)
        ok = verify_manifest(
            sid, vessel_root=vessel, live_path=getattr(args, "live", None)
        )
        sys.exit(0 if ok else 1)
    elif sub == "seal":
        explicit_sid = getattr(args, "session_id", None)
        if explicit_sid is not None:
            explicit_sid = _validate_cli_session_id(explicit_sid)
        if getattr(args, "path", None):
            ok = vault_session(
                args.path,
                session_id=explicit_sid,
                vessel_root=vessel,
                reason="reincarnate",
                force=force,
            )
        else:
            ok = seal_for_reincarnate(
                vessel, session_id=explicit_sid, force=force
            )
        sys.exit(0 if ok else 1)
    elif sub == "export-key":
        out_path = getattr(args, "out", None)
        try:
            target, src = export_blackbox_key(out_path, vessel_root=vessel)
            print(f"[SUCCESS] Exported Blackbox key ({src.split(':')[0]}) to {target}")
            sys.exit(0)
        except Exception as exc:
            print(f"ERROR: Failed to export Blackbox key: {exc}", file=sys.stderr)
            sys.exit(1)
    elif sub == "doctor":
        from aim_vault import vault_doctor
        vault_doctor()
        sys.exit(0)
    else:
        print("Usage: aim vault {audit|verify|seal|export-key|doctor} ...", file=sys.stderr)
        sys.exit(2)


def cmd_agy_blackbox(args):
    from blackbox_vault import vault_session
    from config_utils import find_agy_transcript

    sid = _validate_cli_session_id(args.session_id)
    force = bool(getattr(args, "force", False))
    vessel_root = _resolve_vessel_root(args)
    agy_log, probed_paths = find_agy_transcript(sid)
    if not agy_log:
        print(
            f"ERROR: AGY transcript not found for {sid} (searched: {', '.join(probed_paths)})",
            file=sys.stderr,
        )
        sys.exit(1)

    if vault_session(
        agy_log, session_id=sid, vessel_root=vessel_root, reason="reincarnate", force=force
    ):
        print(f"Sealed AGY session {sid} into blackbox.")
    else:
        print(f"ERROR: Failed to seal AGY session {sid}.", file=sys.stderr)
        sys.exit(1)


def cmd_grok_blackbox(args):
    from blackbox_vault import vault_session
    from config_utils import find_grok_transcript

    sid = _validate_cli_session_id(args.session_id)
    force = bool(getattr(args, "force", False))
    vessel_root = _resolve_vessel_root(args)
    grok_log, probed_paths = find_grok_transcript(sid)
    if not grok_log:
        print(
            f"ERROR: Grok transcript not found for {sid} (searched: {', '.join(probed_paths)})",
            file=sys.stderr,
        )
        sys.exit(1)

    if vault_session(
        grok_log, session_id=sid, vessel_root=vessel_root, reason="reincarnate", force=force
    ):
        print(f"Sealed Grok session {sid} into blackbox.")
    else:
        print(f"ERROR: Failed to seal Grok session {sid}.", file=sys.stderr)
        sys.exit(1)


def cmd_codex_blackbox(args):
    from blackbox_vault import vault_session
    from config_utils import find_codex_transcript

    sid = _validate_cli_session_id(args.session_id)
    force = bool(getattr(args, "force", False))
    vessel_root = _resolve_vessel_root(args)
    codex_log, probed_paths = find_codex_transcript(sid)
    if not codex_log:
        print(
            f"ERROR: Codex transcript not found for {sid} (searched: {', '.join(probed_paths)})",
            file=sys.stderr,
        )
        sys.exit(1)

    if vault_session(
        codex_log, session_id=sid, vessel_root=vessel_root, reason="reincarnate", force=force
    ):
        print(f"Sealed Codex session {sid} into blackbox.")
    else:
        print(f"ERROR: Failed to seal Codex session {sid}.", file=sys.stderr)
        sys.exit(1)


def _resolve_opencode_db(vessel_root: str | None = None) -> tuple[str | None, list[str]]:
    base_root = os.path.abspath(os.path.expanduser(vessel_root)) if vessel_root else os.getcwd()
    probed: list[str] = []
    env_db = os.environ.get("AIM_OPENCODE_DB", "").strip()
    candidates = []
    if env_db:
        candidates.append(os.path.expanduser(env_db))
    candidates.append(os.path.join(base_root, "opencode_data", "opencode.db"))
    candidates.append(os.path.expanduser("~/.local/share/opencode/opencode.db"))
    for c in candidates:
        probed.append(c)
        if os.path.isfile(c):
            return c, probed
    return None, probed


def cmd_opencode_blackbox(args):
    from blackbox_vault import vault_session

    sid = _validate_cli_session_id(args.session_id)
    force = bool(getattr(args, "force", False))
    vessel_root = _resolve_vessel_root(args)
    db_path, probed = _resolve_opencode_db(vessel_root=vessel_root)
    if not db_path:
        print(
            f"ERROR: opencode.db not found (searched: {', '.join(probed)})",
            file=sys.stderr,
        )
        sys.exit(1)

    conn = None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        tables = {
            r[0]
            for r in cursor.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        msg_cols = {
            r[1] for r in cursor.execute("PRAGMA table_info(message)").fetchall()
        }

        if "part" in tables and "data" in msg_cols:
            if "session_id" in msg_cols:
                query = """
                SELECT m.data as m_data, p.data as p_data, m.time_created
                FROM message m
                LEFT JOIN part p ON m.id = p.message_id
                WHERE m.session_id = ?
                ORDER BY m.time_created ASC, p.time_created ASC
                """
            else:
                query = """
                SELECT m.data as m_data, p.data as p_data, m.time_created
                FROM message m
                LEFT JOIN part p ON m.id = p.message_id
                WHERE json_extract(m.data, '$.sessionID') = ?
                ORDER BY m.time_created ASC, p.time_created ASC
                """
            rows = cursor.execute(query, (sid,)).fetchall()
            records = [
                {
                    "session_id": sid,
                    "message": json.loads(r["m_data"]) if r["m_data"] else {},
                    "part": json.loads(r["p_data"]) if r["p_data"] else {},
                    "time_created": r["time_created"],
                }
                for r in rows
            ]
        elif "session_id" in msg_cols:
            select_cols = [c for c in ("role", "content", "data", "time_created") if c in msg_cols]
            query = (
                f"SELECT {', '.join(select_cols)} FROM message "
                f"WHERE session_id = ? ORDER BY time_created ASC"
            )
            rows = cursor.execute(query, (sid,)).fetchall()
            records = [{col: r[col] for col in select_cols} | {"session_id": sid} for r in rows]
        else:
            print(
                f"ERROR: Unsupported OpenCode message schema in {db_path}",
                file=sys.stderr,
            )
            sys.exit(1)

        if not records:
            print(
                f"ERROR: No messages found for OpenCode session '{sid}' in {db_path}",
                file=sys.stderr,
            )
            sys.exit(1)

        payload_bytes = "".join(json.dumps(obj, ensure_ascii=False) + "\n" for obj in records).encode("utf-8")
        if vault_session(
            f"opencode://{db_path}#{sid}",
            session_id=sid,
            vessel_root=vessel_root,
            reason="reincarnate",
            force=force,
            raw_bytes=payload_bytes,
        ):
            print(f"Sealed OpenCode session {sid} into blackbox.")
        else:
            print(f"ERROR: Failed to seal OpenCode session {sid}.", file=sys.stderr)
            sys.exit(1)
    except SystemExit:
        raise
    except Exception as e:
        print(f"ERROR extracting opencode session: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
