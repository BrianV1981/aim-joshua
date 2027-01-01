#!/usr/bin/env python3
"""
Session signal extraction for reincarnation / flight recorder / memory-wiki.

Supports:
  - Grok chat_history.jsonl (type: user|assistant|system|reasoning)
  - Grok updates.jsonl (method: session/update with user_message_chunk / agent_*)
  - AGY-style role/type message JSONL
  - OpenCode archive/raw session-*.json (single JSON messages[])
"""
from __future__ import annotations

import io
import json
import os
import re
import sys
from typing import Any, Dict, Iterable, List, Optional, Union


Signal = List[Dict[str, Any]]
ExtractResult = Union[Signal, str]


def _process_content(c: Any) -> str:
    if isinstance(c, list):
        text = " ".join(
            [
                str(item.get("text", ""))
                for item in c
                if isinstance(item, dict) and "text" in item
            ]
        )
    elif isinstance(c, dict):
        text = str(c.get("text", ""))
    else:
        text = str(c) if c is not None else ""
    return re.sub(r"\n{3,}", "\n\n", text)


def _is_grok_updates_line(msg: dict) -> bool:
    return msg.get("method") == "session/update" and isinstance(msg.get("params"), dict)


def _extract_grok_updates_lines(lines: Iterable[str]) -> Signal:
    """Coalesce Grok durable stream chunks into conversational turns from an in-memory line iterable."""
    signal: Signal = []
    user_parts: List[str] = []
    agent_parts: List[str] = []
    thought_parts: List[str] = []
    last_ts: Any = "Unknown"
    user_ts: Any = "Unknown"
    agent_ts: Any = "Unknown"

    def flush_user() -> None:
        nonlocal user_parts, user_ts
        text = "".join(user_parts).strip()
        if text:
            signal.append({"role": "user", "timestamp": user_ts, "text": text})
        user_parts = []

    def flush_agent() -> None:
        nonlocal agent_parts, thought_parts, agent_ts
        text = "".join(agent_parts).strip()
        thoughts = [{"text": t} for t in thought_parts if t.strip()]
        if text or thoughts:
            frag: Dict[str, Any] = {
                "role": "assistant",
                "timestamp": agent_ts,
                "text": text,
                "thoughts": thoughts,
                "actions": [],
            }
            signal.append(frag)
        agent_parts = []
        thought_parts = []

    for line in lines:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(msg, dict) or not _is_grok_updates_line(msg):
            continue

        last_ts = msg.get("timestamp", last_ts)
        update = msg.get("params", {}).get("update") or {}
        if not isinstance(update, dict):
            continue
        su = update.get("sessionUpdate") or ""

        if su == "user_message_chunk":
            if agent_parts or thought_parts:
                flush_agent()
            content = update.get("content")
            chunk = _process_content(content)
            if not user_parts:
                user_ts = last_ts
            if chunk:
                user_parts.append(chunk)

        elif su == "agent_message_chunk":
            if user_parts:
                flush_user()
            content = update.get("content")
            chunk = _process_content(content)
            if not agent_parts and not thought_parts:
                agent_ts = last_ts
            if chunk:
                agent_parts.append(chunk)

        elif su == "agent_thought_chunk":
            if user_parts:
                flush_user()
            content = update.get("content")
            chunk = _process_content(content)
            if not agent_parts and not thought_parts:
                agent_ts = last_ts
            if chunk:
                thought_parts.append(chunk[:2000])

        elif su == "turn_completed":
            if user_parts:
                flush_user()
            if agent_parts or thought_parts:
                flush_agent()

        elif su in ("tool_call", "tool_call_update"):
            if user_parts:
                flush_user()
            title = update.get("title") or update.get("kind") or ""
            if title and not agent_parts and not thought_parts:
                agent_ts = last_ts

    if user_parts:
        flush_user()
    if agent_parts or thought_parts:
        flush_agent()

    return signal


def extract_signal_from_grok_updates(json_path: str) -> Signal:
    """Coalesce Grok durable stream chunks into conversational turns."""
    with open(json_path, "r", encoding="utf-8", errors="replace") as f:
        return _extract_grok_updates_lines(f)


def _extract_chat_style_lines(lines: Iterable[str]) -> Signal:
    """chat_history.jsonl / OpenCode SQLite JSONL / AGY-style message rows from lines."""
    signal: Signal = []
    for line in lines:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue

        if not isinstance(msg, dict):
            continue
        if _is_grok_updates_line(msg):
            continue
        if "$set" in msg or msg.get("kind") == "session":
            continue

        # Support OpenCode SQLite joined message+part JSONL rows (#197)
        if isinstance(msg.get("message"), dict) and "role" not in msg and "type" not in msg:
            m_obj = msg.get("message") or {}
            p_obj = msg.get("part") or {}
            oc_role = str(m_obj.get("role") or "").lower()
            if oc_role in ("user", "assistant", "system"):
                part_text = _process_content(p_obj.get("text") or p_obj.get("content") or m_obj.get("content") or "")
                if part_text.strip():
                    frag_oc: Dict[str, Any] = {
                        "role": oc_role,
                        "timestamp": msg.get("time_created", "Unknown"),
                        "text": part_text,
                    }
                    if oc_role == "assistant":
                        frag_oc["thoughts"] = []
                        frag_oc["actions"] = []
                    signal.append(frag_oc)
            continue

        m_role = msg.get("type") or msg.get("role")
        if not m_role:
            continue
        ts = msg.get("timestamp", "Unknown")
        fragment: Dict[str, Any] = {"role": m_role, "timestamp": ts}
        content = msg.get("content")
        tokens = msg.get("tokens", {})
        if tokens:
            fragment["tokens"] = tokens

        if m_role in ("user", "system"):
            fragment["text"] = _process_content(content)
        elif m_role in ("agy", "model", "assistant"):
            text = _process_content(content)
            thoughts_arr = msg.get("thoughts", [])
            if (
                not thoughts_arr
                and "\n\n" in text
                and len(text) > 500
                and any(k in text.lower() for k in ("investigating", "thinking", "objective"))
            ):
                parts = text.rsplit("\n\n", 1)
                thoughts_arr = [
                    {"text": line_p.strip()} for line_p in parts[0].split("\n") if line_p.strip()
                ]
                text = parts[1].strip()
            fragment["text"] = text
            fragment["thoughts"] = thoughts_arr or []
            fragment["actions"] = []
            tool_calls = msg.get("toolCalls", []) or msg.get("tool_calls", [])
            for call in tool_calls:
                if not isinstance(call, dict):
                    continue
                name = call.get("name") or call.get("function", {}).get("name")
                args = call.get("args") or call.get("function", {}).get("arguments")
                fragment["actions"].append({"tool": name, "intent": str(args)[:200]})
        elif m_role == "reasoning":
            fragment["role"] = "assistant"
            fragment["text"] = ""
            fragment["thoughts"] = [{"text": _process_content(content)[:2000]}]
            fragment["actions"] = []
        else:
            continue

        signal.append(fragment)
    return signal


def extract_signal_from_chat_style(json_path: str) -> Signal:
    """chat_history.jsonl / AGY-style message rows."""
    with open(json_path, "r", encoding="utf-8", errors="replace") as f:
        return _extract_chat_style_lines(f)


def _extract_opencode_session_text(raw: str) -> Signal:
    signal: Signal = []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return signal

    messages: List[Any] = []
    if isinstance(data, dict):
        messages = data.get("messages") or data.get("turns") or []
    elif isinstance(data, list):
        messages = data
    if not isinstance(messages, list):
        return signal

    for msg in messages:
        if not isinstance(msg, dict):
            continue
        m_role = (msg.get("type") or msg.get("role") or "").lower()
        if m_role in ("human",):
            m_role = "user"
        if m_role in ("ai", "model", "bot"):
            m_role = "assistant"
        if m_role not in ("user", "assistant", "system", "agy", "model"):
            continue
        text = _process_content(msg.get("content"))
        if not text.strip() and isinstance(msg.get("text"), str):
            text = msg["text"]
        if not text.strip():
            continue
        if m_role == "model":
            m_role = "assistant"
        fragment: Dict[str, Any] = {
            "role": m_role,
            "timestamp": msg.get("timestamp", "Unknown"),
            "text": text,
        }
        if m_role in ("assistant", "agy"):
            fragment["thoughts"] = []
            fragment["actions"] = []
        signal.append(fragment)
    return signal


def extract_signal_from_opencode_session(json_path: str) -> Signal:
    """OpenCode vessel session export (single JSON, not JSONL)."""
    try:
        with open(json_path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except OSError:
        return []
    return _extract_opencode_session_text(raw)


def _extract_agy_transcript_lines(lines: Iterable[str]) -> Signal:
    signal: Signal = []
    for line in lines:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(msg, dict):
            continue
        mtype = msg.get("type") or ""
        ts = msg.get("created_at") or msg.get("timestamp") or "Unknown"
        if mtype == "USER_INPUT":
            text = _process_content(msg.get("content"))
            signal.append({"role": "user", "timestamp": ts, "text": text})
        elif mtype == "PLANNER_RESPONSE":
            text = _process_content(msg.get("content"))
            thoughts = []
            thinking = msg.get("thinking")
            if thinking:
                thoughts = [{"text": str(thinking)[:2000]}]
            signal.append(
                {
                    "role": "assistant",
                    "timestamp": ts,
                    "text": text,
                    "thoughts": thoughts,
                    "actions": [],
                }
            )
    return signal


def extract_signal_from_agy_transcript(json_path: str) -> Signal:
    """Antigravity brain transcript.jsonl."""
    with open(json_path, "r", encoding="utf-8", errors="replace") as f:
        return _extract_agy_transcript_lines(f)


# Antigravity brain event types that are NOT chat_style roles.
# Real logs often lead with GENERIC/tool rows before USER_INPUT — must not
# short-circuit detect_jsonl_kind to chat_style on those.
_AGY_DIALOGUE_TYPES = frozenset(
    {
        "USER_INPUT",
        "PLANNER_RESPONSE",
        "EPHEMERAL_MESSAGE",
        "CONVERSATION_HISTORY",
    }
)
_AGY_TOOLISH_TYPES = frozenset(
    {
        "GENERIC",
        "RUN_COMMAND",
        "VIEW_FILE",
        "CODE_ACTION",
        "GREP_SEARCH",
        "LIST_DIRECTORY",
        "SEARCH_WEB",
        "INVOKE_SUBAGENT",
        "ASK_QUESTION",
        "CHECKPOINT",
        "ERROR_MESSAGE",
        "SYSTEM_MESSAGE",
        "NOTIFY_USER",
        "BROWSER_ACTION",
        "EDIT_FILE",
        "WRITE_TO_FILE",
        "TASK_BOUNDARY",
    }
)
_AGY_SOURCES = frozenset({"MODEL", "USER_EXPLICIT", "SYSTEM", "USER"})


def _codex_payload_text(content: Any) -> str:
    """Flatten Codex content arrays or plain strings."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or ""))
            else:
                parts.append(str(item))
        return "\n".join(p for p in parts if p).strip()
    if isinstance(content, dict):
        return str(content.get("text") or content.get("message") or "").strip()
    return str(content).strip()


def _extract_codex_rollout_lines(lines: Iterable[str]) -> Signal:
    signal: Signal = []
    for line in lines:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(msg, dict):
            continue
        ts = msg.get("timestamp") or "Unknown"
        outer = msg.get("type") or ""
        pl = msg.get("payload")
        if not isinstance(pl, dict):
            continue

        if outer == "response_item" and pl.get("type") == "message":
            role = (pl.get("role") or "").lower()
            if role not in ("user", "assistant"):
                continue
            text = _codex_payload_text(pl.get("content"))
            if role == "user" and text.lstrip().startswith("# AGENTS.md"):
                continue
            if not text:
                continue
            signal.append({"role": role, "timestamp": ts, "text": text})
            continue

        if outer == "event_msg":
            et = pl.get("type") or ""
            if et == "user_message":
                text = (pl.get("message") or pl.get("text") or "").strip()
                if text and not text.lstrip().startswith("# AGENTS.md"):
                    signal.append({"role": "user", "timestamp": ts, "text": text})
            elif et == "agent_message":
                text = (pl.get("message") or pl.get("text") or "").strip()
                if text:
                    signal.append(
                        {
                            "role": "assistant",
                            "timestamp": ts,
                            "text": text,
                            "thoughts": [],
                            "actions": [],
                        }
                    )
    return signal


def extract_signal_from_codex_rollout(json_path: str) -> Signal:
    """Codex CLI rollout-*.jsonl under ~/.codex/sessions/YYYY/MM/."""
    with open(json_path, "r", encoding="utf-8", errors="replace") as f:
        return _extract_codex_rollout_lines(f)


def _looks_like_opencode_session_text(raw: str, source_hint: str = "") -> bool:
    base = os.path.basename(source_hint) if source_hint else ""
    norm = (source_hint or "").replace("\\", "/")
    if base.startswith("session-") and base.endswith(".json"):
        return True
    if "/archive/raw/" in norm and base.endswith(".json") and not base.endswith(".jsonl"):
        return True
    head = raw[:4096].lstrip()
    if not head.startswith("{"):
        return False
    if '"messages"' in head or '"sessionId"' in head:
        try:
            data = json.loads(raw)
            return isinstance(data, dict) and isinstance(data.get("messages"), list)
        except (json.JSONDecodeError, ValueError):
            return False
    return False


def _looks_like_opencode_session_blob(path: str) -> bool:
    """True if path is a single-JSON OpenCode session export."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except OSError:
        return False
    return _looks_like_opencode_session_text(raw, source_hint=path)


def detect_jsonl_kind_from_text(raw_text: str, source_hint: str = "") -> str:
    """Detect transcript kind from in-memory text without touching /tmp (#197)."""
    if _looks_like_opencode_session_text(raw_text, source_hint=source_hint):
        return "opencode_session"

    saw_agy_toolish = False
    saw_chat_role = False
    saw_codex = False
    stream = io.StringIO(raw_text)
    for _ in range(200):
        line = stream.readline()
        if not line:
            break
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(msg, dict):
            continue
        if _is_grok_updates_line(msg):
            return "grok_updates"
        if isinstance(msg.get("message"), dict) and "part" in msg:
            return "chat_style"
        t = msg.get("type") or ""
        if t in (
            "session_meta",
            "response_item",
            "event_msg",
            "turn_context",
            "world_state",
        ) and isinstance(msg.get("payload"), (dict, type(None))):
            saw_codex = True
            if t == "session_meta":
                return "codex_rollout"
            continue
        src = msg.get("source") or ""
        if t in _AGY_DIALOGUE_TYPES:
            return "agy_transcript"
        if t in _AGY_TOOLISH_TYPES or src in _AGY_SOURCES:
            saw_agy_toolish = True
            continue
        role = (msg.get("role") or "").lower()
        if role in ("user", "assistant", "system", "model", "agy") or t in (
            "user",
            "assistant",
            "system",
            "model",
            "agy",
            "reasoning",
        ):
            saw_chat_role = True
            continue
    if saw_codex:
        return "codex_rollout"
    if saw_agy_toolish:
        return "agy_transcript"
    if saw_chat_role:
        return "chat_style"
    base = os.path.basename(source_hint) if source_hint else ""
    if base.startswith("rollout-") and base.endswith(".jsonl"):
        return "codex_rollout"
    if source_hint.endswith("transcript.jsonl"):
        return "agy_transcript"
    return "unknown"


def detect_jsonl_kind(json_path: str) -> str:
    try:
        with open(json_path, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except OSError:
        return "unknown"
    return detect_jsonl_kind_from_text(raw, source_hint=json_path)


def extract_signal_from_text(raw_text: str, source_hint: str = "") -> ExtractResult:
    """In-memory session signal extraction without temporary files (#197)."""
    try:
        kind = detect_jsonl_kind_from_text(raw_text, source_hint=source_hint)
        if kind == "opencode_session":
            return _extract_opencode_session_text(raw_text)
        if kind == "codex_rollout" or (
            kind == "unknown" and os.path.basename(source_hint).startswith("rollout-")
        ):
            return _extract_codex_rollout_lines(io.StringIO(raw_text))
        if kind == "grok_updates" or (kind == "unknown" and source_hint.endswith("updates.jsonl")):
            signal = _extract_grok_updates_lines(io.StringIO(raw_text))
            if not signal and source_hint and os.path.isfile(source_hint):
                chat = source_hint.replace("updates.jsonl", "chat_history.jsonl")
                if chat != source_hint and os.path.isfile(chat):
                    signal = extract_signal_from_chat_style(chat)
            return signal
        if kind == "agy_transcript":
            return _extract_agy_transcript_lines(io.StringIO(raw_text))
        signal = _extract_chat_style_lines(io.StringIO(raw_text))
        norm_hint = (source_hint or "").replace("\\", "/")
        if (not signal or conversational_turn_count(signal) < 1) and (
            source_hint.endswith("transcript.jsonl")
            or "antigravity/brain" in norm_hint
            or "antigravity-cli/brain" in norm_hint
        ):
            agy_sig = _extract_agy_transcript_lines(io.StringIO(raw_text))
            if conversational_turn_count(agy_sig) > conversational_turn_count(
                signal if isinstance(signal, list) else []
            ):
                return agy_sig
        if not signal or conversational_turn_count(signal) < 1:
            codex_sig = _extract_codex_rollout_lines(io.StringIO(raw_text))
            if conversational_turn_count(codex_sig) > 0:
                return codex_sig
        if not signal or conversational_turn_count(signal) < 1:
            oc_sig = _extract_opencode_session_text(raw_text)
            if conversational_turn_count(oc_sig) > 0:
                return oc_sig
        return signal
    except Exception as e:
        return f"Extraction Error: {e}"


def extract_signal_from_bytes(raw_bytes: bytes, source_hint: str = "") -> ExtractResult:
    """In-memory bytes wrapper for `extract_signal_from_text` (#197)."""
    return extract_signal_from_text(raw_bytes.decode("utf-8", errors="replace"), source_hint=source_hint)


def extract_signal(json_path: str) -> ExtractResult:
    """Surgically extracts conversational signal from a session JSONL file."""
    try:
        with open(json_path, "r", encoding="utf-8", errors="replace") as f:
            raw_text = f.read()
    except Exception as e:
        return f"Extraction Error: {e}"
    return extract_signal_from_text(raw_text, source_hint=json_path)


def conversational_turn_count(skeleton: Any) -> int:
    """Count turns with real dialogue text (user/assistant)."""
    if not isinstance(skeleton, list):
        return 0
    n = 0
    for turn in skeleton:
        if not isinstance(turn, dict):
            continue
        role = (turn.get("role") or "").lower()
        text = (turn.get("text") or "").strip()
        if role in ("user", "assistant", "model", "agy", "gemini") and text:
            n += 1
    return n


def skeleton_to_markdown(skeleton, session_id):
    """
    Converts a JSON signal skeleton into Markdown dialogue.
    """
    if isinstance(skeleton, str):
        return (
            f"---\nSession: {session_id}\nType: Error\n---\n\n"
            f"# Extraction failed\n\n{skeleton}\n"
        )

    md = (
        f"---\nSession: {session_id}\nType: Raw Backup\n---\n\n"
        f"# A.I.M. Signal Skeleton\n\n"
    )
    if not isinstance(skeleton, list) or not skeleton:
        md += "*No conversational turns extracted.*\n"
        return md

    for turn in skeleton:
        if not isinstance(turn, dict):
            continue
        role = turn.get("role", "unknown").upper()
        text = turn.get("text", "").strip()
        ts = turn.get("timestamp", "")

        if role == "USER" or role == "SYSTEM":
            label = "USER" if role == "USER" else "SYSTEM"
            md += f"## 👤 {label} ({ts})\n"
            if text:
                md += f"{text}\n\n"
        elif role in ("GEMINI", "MODEL", "ASSISTANT", "AGY"):
            md += f"## 🤖 A.I.M. ({ts})\n"
            thoughts = turn.get("thoughts", [])
            if thoughts:
                md += "> **Internal Monologue:**\n"
                for thought in thoughts:
                    if isinstance(thought, dict):
                        desc = thought.get("description", "") or thought.get(
                            "text", ""
                        )
                        md += f"> * {desc}\n"
                    else:
                        md += f"> * {thought}\n"
                md += "\n"
            if text:
                md += f"{text}\n\n"
            actions = turn.get("actions", [])
            if actions:
                md += "**Tools Executed:**\n"
                for action in actions:
                    tool = action.get("tool", "unknown")
                    intent = action.get("intent", "")
                    md += f"- `{tool}`: {intent}\n"
                md += "\n"
        else:
            if text:
                md += f"## {role} ({ts})\n{text}\n\n"

        md += "---\n\n"
    return md


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 extract_signal.py <path_to_jsonl>")
        sys.exit(1)

    result = extract_signal(sys.argv[1])
    if isinstance(result, list):
        print(f"turns={len(result)} conversational={conversational_turn_count(result)}")
    print(json.dumps(result if not isinstance(result, list) else result[:5], indent=2)[:4000])
