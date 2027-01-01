#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import tempfile
import time

# --- VENV BOOTSTRAP ---
hook_dir = os.path.dirname(os.path.abspath(__file__))
aim_root = os.path.dirname(hook_dir)
venv_python = (
    os.path.join(aim_root, "venv", "Scripts", "python.exe")
    if os.name == "nt"
    else os.path.join(aim_root, "venv", "bin", "python3")
)

_AGY_TOOL_EVENT_TYPES = frozenset(
    {
        "RUN_COMMAND",
        "VIEW_FILE",
        "CODE_ACTION",
        "GREP_SEARCH",
        "LIST_DIRECTORY",
        "SEARCH_WEB",
        "INVOKE_SUBAGENT",
        "ASK_QUESTION",
        "BROWSER_ACTION",
        "EDIT_FILE",
        "WRITE_TO_FILE",
    }
)
MAX_TRACKED_MANTRA_SESSIONS = 128

if __name__ == "__main__":
    input_data = "" if (sys.stdin is None or sys.stdin.closed or sys.stdin.isatty()) else sys.stdin.read()
    if os.path.exists(venv_python) and os.path.abspath(sys.executable) != os.path.abspath(venv_python):
        try:
            process = subprocess.run(
                [venv_python] + sys.argv,
                input=input_data,
                text=True,
                capture_output=True,
                timeout=5,
            )
            if process.stdout.strip():
                print(process.stdout)
            else:
                print(json.dumps({}))
            sys.exit(0)
        except Exception:
            print(json.dumps({}))
            sys.exit(0)
else:
    input_data = ""

core_dir = os.path.join(aim_root, ".aim_core")
if core_dir not in sys.path:
    sys.path.insert(0, core_dir)

try:
    from config_utils import CONFIG
except ImportError:
    CONFIG = {"settings": {}}


def load_transcript_entries(transcript_path: str) -> list[dict]:
    """Parse either a single-JSON `{messages: [...]}` file or a line-delimited `.jsonl` transcript (#198)."""
    if not transcript_path or not os.path.isfile(transcript_path):
        return []
    with open(transcript_path, "r", encoding="utf-8", errors="replace") as fh:
        raw = fh.read()
    stripped = raw.strip()
    if not stripped:
        return []

    # Fast path for single-JSON object or array
    if "\n" not in stripped or not transcript_path.lower().endswith(".jsonl"):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                msgs = parsed.get("messages") or parsed.get("turns") or []
                if isinstance(msgs, list):
                    return [m for m in msgs if isinstance(m, dict)]
            elif isinstance(parsed, list):
                return [m for m in parsed if isinstance(m, dict)]
        except json.JSONDecodeError:
            pass

    entries: list[dict] = []
    for line in stripped.splitlines():
        ln = line.strip()
        if not ln:
            continue
        try:
            item = json.loads(ln)
            if isinstance(item, dict):
                entries.append(item)
        except json.JSONDecodeError:
            continue
    return entries


def count_tool_calls(history: list[dict]) -> int:
    """Count tool invocations across classic chat messages, AGY JSONL, Grok updates, and Codex rollouts (#198)."""
    count = 0
    saw_planner_tool_calls = any(
        isinstance(m, dict) and m.get("type") == "PLANNER_RESPONSE" and bool(m.get("tool_calls") or m.get("toolCalls"))
        for m in history
    )
    for msg in history:
        if not isinstance(msg, dict):
            continue
        calls = msg.get("toolCalls") or msg.get("tool_calls")
        if isinstance(calls, list) and calls:
            count += len(calls)
            continue
        mtype = msg.get("type") or ""
        if not saw_planner_tool_calls and mtype in _AGY_TOOL_EVENT_TYPES:
            count += 1
            continue
        params = msg.get("params")
        if isinstance(params, dict):
            upd = params.get("update")
            if isinstance(upd, dict) and upd.get("sessionUpdate") == "tool_call":
                count += 1
                continue
        payload = msg.get("payload")
        if isinstance(payload, dict) and payload.get("type") in ("function_call", "custom_tool_call"):
            count += 1
    return count


def _resolve_session_id(data: dict) -> str:
    for key in ("sessionId", "session_id", "conversation_id", "conversationId"):
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    tpath = str(data.get("transcript_path") or "").strip()
    if tpath:
        norm = os.path.normpath(tpath)
        parts = Path_parts = norm.replace("\\", "/").split("/")
        if len(Path_parts) >= 4 and Path_parts[-2] == "logs" and Path_parts[-3] == ".system_generated":
            return Path_parts[-4]
        parent_base = os.path.basename(os.path.dirname(norm))
        if parent_base and parent_base not in (".", "/", "logs"):
            return parent_base
    return "default"


def _load_mantra_sessions_map(state_file: str) -> dict[str, dict]:
    if not os.path.isfile(state_file):
        return {}
    try:
        with open(state_file, "r", encoding="utf-8") as sf:
            disk = json.load(sf)
        if not isinstance(disk, dict):
            return {}
        if isinstance(disk.get("sessions"), dict):
            return {
                str(k): v
                for k, v in disk["sessions"].items()
                if isinstance(v, dict) and isinstance(v.get("last_mantra"), int)
            }
        # Migrate legacy single-session schema {"session_id": ..., "last_mantra": ...}
        legacy_sid = str(disk.get("session_id") or "").strip()
        legacy_last = disk.get("last_mantra")
        if legacy_sid and isinstance(legacy_last, int):
            return {legacy_sid: {"last_mantra": legacy_last, "updated_at": 0.0}}
    except Exception as e:
        print(f"State load error: {e}", file=sys.stderr)
    return {}


def _save_mantra_sessions_map(state_file: str, sessions_map: dict[str, dict]) -> None:
    if len(sessions_map) > MAX_TRACKED_MANTRA_SESSIONS:
        ordered = sorted(
            sessions_map.items(),
            key=lambda kv: float(kv[1].get("updated_at", 0.0)),
            reverse=True,
        )[:MAX_TRACKED_MANTRA_SESSIONS]
        sessions_map = dict(ordered)

    parent = os.path.dirname(os.path.abspath(state_file))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".mantra_", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as sf:
            json.dump({"sessions": sessions_map}, sf, indent=2)
            sf.write("\n")
        os.replace(tmp_path, state_file)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def process_hook_payload(raw_input: str, *, state_dir: str | None = None, config_override: dict | None = None) -> dict:
    cfg = config_override if config_override is not None else CONFIG
    mantra_cfg = cfg.get("settings", {}).get("cognitive_mantra", {"enabled": True, "mantra_interval": 50})
    if not mantra_cfg.get("enabled", True):
        return {}
    mantra_interval = int(mantra_cfg.get("mantra_interval", 50) or 50)

    if not raw_input or not raw_input.strip():
        return {}

    data = json.loads(raw_input)
    if not isinstance(data, dict):
        return {}
    history = data.get("messages") or data.get("session_history") or []

    if not history and data.get("transcript_path"):
        try:
            history = load_transcript_entries(str(data["transcript_path"]))
        except Exception as e:
            print(f"Transcript load error: {e}", file=sys.stderr)

    if not history:
        return {}

    tool_count = count_tool_calls(history)
    private_dir = state_dir or os.path.join(aim_root, "hooks", ".state")
    os.makedirs(private_dir, exist_ok=True)
    state_file = os.path.join(private_dir, "mantra_state.json")

    session_key = _resolve_session_id(data)
    sessions_map = _load_mantra_sessions_map(state_file)
    entry = sessions_map.get(session_key, {"last_mantra": 0, "updated_at": 0.0})
    last_mantra = int(entry.get("last_mantra", 0))
    if tool_count < last_mantra:
        last_mantra = 0

    if tool_count > 0 and (tool_count - last_mantra >= mantra_interval):
        sessions_map[session_key] = {"last_mantra": tool_count, "updated_at": time.time()}
        _save_mantra_sessions_map(state_file, sessions_map)

        project_agents = os.path.join(os.path.dirname(aim_root), "AGENTS.md")
        os_agents = os.path.join(aim_root, "AGENTS.md")
        agents_path = project_agents if os.path.isfile(project_agents) else os_agents
        agents_content = ""
        if os.path.isfile(agents_path):
            try:
                with open(agents_path, "r", encoding="utf-8") as gf:
                    agents_content = gf.read()
            except Exception as e:
                print(f"AGENTS.md load error: {e}", file=sys.stderr)

        mantra = (
            f"\n\n[A.I.M. MANTRA PROTOCOL]: You have executed {tool_count} autonomous tool calls. "
            "To prevent behavioral drift, review and adhere strictly to the system instructions below "
            "before continuing.\n\n--- SYSTEM INSTRUCTIONS ---\n"
            f"{agents_content}"
        )
        return {
            "hookSpecificOutput": {"additionalContext": mantra},
            "systemMessage": f"A.I.M. Mantra Protocol triggered at {tool_count} tool calls.",
        }

    return {}


def main():
    try:
        out = process_hook_payload(input_data)
        print(json.dumps(out))
    except Exception:
        print(json.dumps({}))


if __name__ == "__main__":
    main()
