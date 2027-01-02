#!/usr/bin/env python3
"""Verified 5-stage in-place OAuth-TUI session relay, Turn-1 HANDOFF pinning, and ticket-tagged session renamer (#216, #217).

Replaces fragile multi-session tmux resurrection and binary SQLite protobuf hacks with a fail-closed,
auditable state machine (`./aim relay {run|status|rename}`) strictly scoped to locked OAuth CLI/IDE
harnesses (`agy`, `claude`, `codex`, `grok`). API-native harnesses (`opencode`) and Autopilot API seats
(`--mode vessel` / `BatonRelayStore` `prepare_baton_handoff`) keep their pure native API pipeline untouched
and fail closed (`rc=2` `API_PIPELINE_PROTECTED`) if `aim relay` is invoked against them:

- Stage 1 (Synchronous Pre-Flight Gate): Enforces the Two-Lane API protection boundary (`rc=2` on `opencode`
  and `--mode vessel` seats unless `--allow-oauth-vessel` is explicitly passed for an OAuth CLI), validates
  `HANDOFF.md` & context budgets, seals outgoing transcript via `*-blackbox`, renames the outgoing session
  with ticket numbers via loopback-verified `ConversationService/UpdateConversation` (or SQLite fallback),
  blocks raw-shell foreground panes (`bash`/`zsh`/`pwsh`) fail-closed (`rc=2`), acquires `relay.lock`,
  writes `PENDING` receipt (`joshua_os/archive/relay/last_relay.json`), and spawns the detached stage-2
  supervisor (passing CSRF tokens strictly via child process memory, never persisted to disk).
- Stage 2 (Dual API + TUI Idle Proof): Polls `ConversationService` `runState == "RUN_STATE_IDLE"` (on `agy`)
  and `tmux capture-pane` busy indicators until 2 consecutive idle checks pass (aborting safely with
  `FAILED_IDLE_TIMEOUT` if exceeded).
- Stage 3 (Verified Session Reset): Sends harness-matched reset (`/new` or `/clear`) via named tmux buffer +
  `Enter`, verifying a new `conversationId` or cleared viewport with bounded retries and aborting with
  `FAILED_RESET_UNVERIFIED` before ever pasting into a stale session.
- Stage 4 (Verified Turn-1 Pin & Submission Retry): Pastes `HANDOFF.md` (+ compact 10-line Pinned Mission
  Digest directive) via named bracketed paste + `Enter`, verifying transition into active execution with
  bounded `Enter` retries if `[Pasted text]` remains unsubmitted in the composer.
- Stage 5 (Incoming Ticket Rename & Audit Receipt): Titles the newly spawned session with the incoming ticket
  mission and records a `COMPLETED` receipt inspectable via `./aim relay status [--json]`.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
import urllib.error
import urllib.parse
import urllib.request


def _ensure_utf8_stdio() -> None:
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


_ensure_utf8_stdio()

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from aim_vessel import is_vessel_workspace
from blackbox_vault import harden_sensitive_path, redact_secrets
from config_utils import get_agy_roots

ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

RAW_SHELL_COMMANDS = frozenset(
    {
        "bash",
        "zsh",
        "sh",
        "dash",
        "fish",
        "ksh",
        "csh",
        "tcsh",
        "pwsh",
        "powershell",
        "powershell.exe",
        "cmd",
        "cmd.exe",
    }
)

OAUTH_TUI_HARNESSES = frozenset({"agy", "claude", "codex", "grok"})
API_NATIVE_HARNESSES = frozenset({"opencode"})

HARNESS_RESET_COMMANDS: Dict[str, str] = {
    "agy": "/new",
    "codex": "/new",
    "claude": "/clear",
    "grok": "/clear",
}

_SPINNER_BUSY_RE = re.compile(
    r"^\s*(?:[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏⢿⣻⣽⣾⣷⣯⣟⡿◐◓◑◒✳✻✽✢·•*]\s+)?"
    r"(?:working|loading|thinking|generating|running|executing)\b.*",
    re.IGNORECASE,
)
_BOARD_REF_RE = re.compile(r"\b(?:project|board)\s+#\d+\b", re.IGNORECASE)
_ISSUE_REF_RE = re.compile(r"(?:[A-Za-z0-9_.-]+)?#(\d{1,6})\b")
_UNSUBMITTED_COMPOSER_RE = re.compile(
    r"^\s*(?:[>❯➜]|\[?input\]?:?)\s*(?:\[Pasted text|\S+.*\[J\.O\.S\.H\.U\.A\.\s+SESSION\s+RELAY)",
    re.IGNORECASE,
)
_UNSUBMITTED_RESET_RE = re.compile(r"^\s*(?:[>❯➜])\s*/(?:new|clear)\s*$", re.IGNORECASE)


class RelayError(RuntimeError):
    """Structured error carrying a deterministic machine-readable `code` and exit status."""

    def __init__(self, code: str, message: str, *, exit_code: int = 1, details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.exit_code = int(exit_code)
        self.details = dict(details or {})


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"HTTP redirect ({code}) blocked on loopback ConversationService client",
            headers,
            fp,
        )


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_compact_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"_{os.getpid()}"


def _atomic_write_utf8(path: Path | str, content: str, *, harden: bool = True) -> Path:
    dest = Path(path)
    if dest.is_symlink():
        raise PermissionError(f"Refusing to write through symlink: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_raw = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        os.replace(tmp_raw, dest)
        if harden:
            harden_sensitive_path(dest, is_dir=False)
    finally:
        if os.path.exists(tmp_raw):
            try:
                os.unlink(tmp_raw)
            except OSError:
                pass
    return dest


def _atomic_write_json(path: Path | str, payload: Dict[str, Any], *, harden: bool = True) -> Path:
    return _atomic_write_utf8(path, json.dumps(payload, indent=2) + "\n", harden=harden)


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            res = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                text=True,
                timeout=5,
            )
            return str(pid) in (res.stdout or "")
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# 1. Ticket-Tagged Title Extraction & Turn-1 Payload Builder
# ---------------------------------------------------------------------------


def _extract_ticket_numbers(text: str, *, limit: int = 4) -> List[str]:
    scrubbed = _BOARD_REF_RE.sub("", text or "")
    seen: List[str] = []
    for match in _ISSUE_REF_RE.finditer(scrubbed):
        raw_full = match.group(0)
        num = match.group(1)
        # Keep qualified cross-repo tags like `aim-connect#441` or plain `#215`
        token = raw_full if "#" in raw_full and not raw_full.startswith("#") else f"#{num}"
        if token not in seen:
            seen.append(token)
        if len(seen) >= limit:
            break
    return seen


def _clean_summary_snippet(raw_line: str, *, max_chars: int = 48) -> str:
    cleaned = re.sub(r"[`*_>|]+", " ", raw_line or "")
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -—:;,.")
    if len(cleaned) <= max_chars:
        return cleaned
    clipped = cleaned[: max_chars - 1].rsplit(" ", 1)[0].strip(" -—:;,.")
    return (clipped or cleaned[: max_chars - 1]) + "…"


def derive_session_titles_from_handoff(
    handoff_text: str,
    *,
    workspace_name: str = "J.O.S.H.U.A.",
) -> Dict[str, str]:
    """Derive deterministic ticket-tagged `[#NNN] <Summary>` titles for outgoing and incoming sessions."""
    text = handoff_text or ""

    # 1. Extract header Priority Mission
    priority_mission = ""
    m_prio = re.search(r"^\s*>\s*\*\*Priority Mission:\*\*\s*(.+)$", text, re.MULTILINE)
    if m_prio:
        priority_mission = m_prio.group(1).strip()

    # 2. Outgoing completed work: inspect first data row under `## 0. COMPLETED WORK`
    sec0_row = ""
    m_sec0 = re.search(r"^##\s+0\..*?\n(.*?)(?=^##\s+[1-9]\.|\Z)", text, re.MULTILINE | re.DOTALL)
    if m_sec0:
        for ln in m_sec0.group(1).splitlines():
            s = ln.strip()
            if s.startswith("|") and not re.match(r"^\|\s*(?:Session|---)", s, re.IGNORECASE):
                cells = [c.strip() for c in s.strip("|").split("|")]
                if len(cells) >= 2:
                    sec0_row = f"{cells[0]} {cells[1]}"
                    break
            elif s.startswith("- "):
                sec0_row = s[2:]
                break

    out_source = sec0_row or priority_mission or workspace_name
    out_tickets = _extract_ticket_numbers(out_source, limit=3) or _extract_ticket_numbers(priority_mission, limit=3)
    out_summary_raw = sec0_row.split(":", 1)[0] if ":" in sec0_row else (priority_mission.split(".", 1)[0] or workspace_name)
    # Strip leading session UUID cell if present
    out_summary_raw = re.sub(r"^[0-9a-f]{6,12}\s*(?:\([^)]*\))?\s*", "", out_summary_raw).strip()
    out_summary = _clean_summary_snippet(out_summary_raw or workspace_name, max_chars=46)
    outgoing_title = f"[{', '.join(out_tickets)}] {out_summary}" if out_tickets else f"[{workspace_name}] {out_summary}"

    # 3. Incoming mission: inspect `NEXT:` in Priority Mission, `## 2. YOUR MISSION`, and `## 9. IMMEDIATE NEXT STEPS`
    next_clause = ""
    if "NEXT:" in priority_mission.upper():
        idx = priority_mission.upper().find("NEXT:")
        next_clause = priority_mission[idx + 5 :].strip()

    sec2_heading = ""
    m_sec2 = re.search(r"^##\s+2\.\s*(?:YOUR MISSION:?\s*)?(.+)$", text, re.MULTILINE)
    if m_sec2:
        sec2_heading = m_sec2.group(1).strip()

    sec9_body = ""
    m_sec9 = re.search(r"^##\s+9\..*?\n(.*?)(?=^##\s+|\Z)", text, re.MULTILINE | re.DOTALL)
    if m_sec9:
        sec9_body = m_sec9.group(1).strip()

    in_ticket_pool = " ".join(filter(None, [next_clause, sec2_heading, sec9_body]))
    in_tickets = _extract_ticket_numbers(in_ticket_pool, limit=3)
    in_summary_src = next_clause or sec2_heading or priority_mission or f"{workspace_name} Active Mission"
    in_summary = _clean_summary_snippet(in_summary_src, max_chars=46)
    incoming_title = f"[{', '.join(in_tickets)}] {in_summary}" if in_tickets else f"[{workspace_name}] {in_summary}"

    return {
        "outgoing_title": outgoing_title[:76],
        "incoming_title": incoming_title[:76],
    }


def build_pinned_turn1_payload(
    handoff_text: str,
    *,
    profile_text: str = "",
    auto_memory_mode: bool = False,
    incoming_title: str = "",
) -> str:
    """Construct the Turn-1 pinned context prompt for the newly rotated session."""
    mode_tag = "AUTO MEMORY MODE (Vessel)" if auto_memory_mode else "DEVELOPER GITOPS MODE"
    title_line = f"Session Title: {incoming_title}\n" if incoming_title else ""
    header = (
        f"[J.O.S.H.U.A. IN-PLACE SESSION RELAY — TURN-1 PINNED CONTEXT ({mode_tag})]\n"
        f"{title_line}"
        "The complete HANDOFF.md below is pinned verbatim at Turn 1 of your fresh context window so zero detail is lost to compaction.\n"
        "TURN-1 DIRECTIVE:\n"
        "1. Reply with a compact <=10-line Pinned Mission Digest (Active Tickets, Priority Goal, Critical Traps Acknowledged, Next Action) — do NOT echo the full HANDOFF.md back.\n"
        "2. Execute any read-only pre-flight checks listed in Immediate Next Steps (e.g. inbox/board status), then await or execute the Priority Mission per your AGENTS.md rules.\n"
        "---\n"
    )
    parts = [header]
    if auto_memory_mode and profile_text.strip():
        parts.append(profile_text.strip() + "\n\n---\n")
    parts.append(handoff_text.strip() + "\n")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# 2. Loopback-Verified Antigravity `ConversationService` Client & SQLite Fallback
# ---------------------------------------------------------------------------


def validate_loopback_address(raw_address: str) -> Tuple[str, str]:
    """Validate `host:port` or `http://host:port` strictly resolves to loopback (`127.0.0.1`, `localhost`, `::1`)."""
    cleaned = (raw_address or "").strip()
    if not cleaned:
        raise ValueError("Empty ANTIGRAVITY_LS_ADDRESS")
    url_base = cleaned if "://" in cleaned else f"http://{cleaned}"
    parsed = urllib.parse.urlparse(url_base)
    if parsed.scheme != "http":
        raise ValueError(f"Refusing non-http ConversationService scheme '{parsed.scheme}'")
    host = (parsed.hostname or "").strip().lower()
    if host not in ALLOWED_LOOPBACK_HOSTS or not parsed.port:
        raise ValueError(
            f"Refusing non-loopback ConversationService address '{raw_address}' (allowed: localhost, 127.0.0.1, ::1)"
        )
    host_fmt = f"[{host}]" if ":" in host else host
    return f"http://{host_fmt}:{parsed.port}", host


class ConversationServiceClient:
    """Loopback-guarded HTTP+JSON Connect client for Antigravity `product.v1.ConversationService`."""

    def __init__(
        self,
        address: str,
        csrf_token: str,
        *,
        http_post_fn: Optional[Callable[[str, Dict[str, str], Dict[str, Any], float], Dict[str, Any]]] = None,
        timeout: float = 5.0,
    ) -> None:
        self.base_url, _ = validate_loopback_address(address)
        self.csrf_token = (csrf_token or "").strip()
        if not self.csrf_token:
            raise ValueError("Missing ANTIGRAVITY_CSRF_TOKEN")
        self._http_post_fn = http_post_fn
        self.timeout = float(timeout)

    @classmethod
    def from_env(
        cls,
        env: Optional[Dict[str, str]] = None,
        *,
        http_post_fn: Optional[Callable[[str, Dict[str, str], Dict[str, Any], float], Dict[str, Any]]] = None,
    ) -> Optional["ConversationServiceClient"]:
        src = env if env is not None else os.environ
        addr = (src.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
        tok = (src.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
        if not addr or not tok:
            return None
        try:
            return cls(addr, tok, http_post_fn=http_post_fn)
        except ValueError:
            return None

    def _call(self, method: str, body: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{self.base_url}/product.v1.ConversationService/{method}"
        headers = {
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": self.csrf_token,
        }
        if self._http_post_fn is not None:
            return self._http_post_fn(url, headers, body, self.timeout)

        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        with _NO_REDIRECT_OPENER.open(req, timeout=self.timeout) as resp:
            raw = resp.read(262_144).decode("utf-8", errors="replace")
        parsed = json.loads(raw) if raw.strip() else {}
        return parsed if isinstance(parsed, dict) else {}

    def get_conversation(self, conversation_id: str) -> Dict[str, Any]:
        return self._call("GetConversation", {"conversationId": conversation_id})

    def list_conversations(self, *, page_size: int = 10, project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        payload: Dict[str, Any] = {"pageSize": max(1, min(int(page_size), 50)), "includeArchived": False}
        if project_id:
            payload["projectId"] = project_id
        res = self._call("ListConversations", payload)
        convs = res.get("conversations")
        return [c for c in convs if isinstance(c, dict)] if isinstance(convs, list) else []

    def update_title(self, conversation_id: str, title: str) -> Dict[str, Any]:
        clean_title = (title or "").strip()[:120]
        res = self._call(
            "UpdateConversation",
            {"conversationId": conversation_id, "annotations": {"title": clean_title}},
        )
        conv = res.get("conversation") if isinstance(res.get("conversation"), dict) else res
        got_title = ((conv.get("annotations") or {}).get("title") or "").strip() if isinstance(conv, dict) else ""
        return {
            "ok": bool(got_title == clean_title or conv.get("id") == conversation_id),
            "conversation_id": conversation_id,
            "title": got_title or clean_title,
            "method": "conversation_service",
        }

    def create_conversation(
        self,
        *,
        title: str,
        prompt_text: str,
        project_id: Optional[str] = None,
        tags: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "title": (title or "").strip()[:120],
            "prompt": [{"text": prompt_text}],
        }
        if project_id:
            body["projectId"] = project_id
        if tags:
            body["tags"] = list(tags)
        res = self._call("CreateConversation", body)
        conv = res.get("conversation") if isinstance(res.get("conversation"), dict) else res
        return conv if isinstance(conv, dict) else {}


def _rename_agy_sqlite_fallback(conversation_id: str, title: str, *, home_dir: Optional[str] = None) -> Dict[str, Any]:
    """Safe parameterized SQLite + JSON metadata fallback when `ConversationService` is offline (zero binary `.db` mutation)."""
    clean_id = (conversation_id or "").strip()
    clean_title = (title or "").strip()[:120]
    if not clean_id or not clean_title:
        return {"ok": False, "method": "sqlite_fallback", "error": "missing conversation_id or title"}

    updated_any = False
    for agy_root in get_agy_roots(home_dir=home_dir):
        db_path = Path(agy_root) / "conversation_summaries.db"
        if db_path.is_file() and not db_path.is_symlink():
            try:
                with sqlite3.connect(str(db_path), timeout=5.0) as conn:
                    cur = conn.execute(
                        "UPDATE conversation_summaries SET title = ?, preview = ? WHERE conversation_id = ?",
                        (clean_title, clean_title, clean_id),
                    )
                    conn.commit()
                    if cur.rowcount > 0:
                        updated_any = True
            except sqlite3.Error:
                pass

        cache_file = Path(agy_root) / "cache" / "conversation_metadata.json"
        if cache_file.is_file() and not cache_file.is_symlink():
            try:
                data = json.loads(cache_file.read_text(encoding="utf-8"))
                convs = data.get("conversations") if isinstance(data, dict) else None
                if isinstance(convs, dict) and clean_id in convs and isinstance(convs[clean_id], dict):
                    summary = convs[clean_id].setdefault("summary", {})
                    if isinstance(summary, dict):
                        summary["Title"] = clean_title
                        summary["Preview"] = clean_title
                        _atomic_write_json(cache_file, data, harden=False)
                        updated_any = True
            except Exception:
                pass

    return {
        "ok": updated_any,
        "conversation_id": clean_id,
        "title": clean_title,
        "method": "sqlite_fallback",
    }


def rename_session(
    title: str,
    *,
    session_id: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    cs_client: Optional[ConversationServiceClient] = None,
    home_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Rename `session_id` via official `ConversationService/UpdateConversation` first, SQLite cache second."""
    eff_env = env if env is not None else os.environ
    resolved_id = (session_id or eff_env.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    clean_title = (title or "").strip()[:120]
    if not clean_title:
        raise RelayError("EMPTY_TITLE", "Session title cannot be empty.", exit_code=2)
    if not resolved_id:
        return {
            "ok": False,
            "skipped": True,
            "reason": "no_session_id",
            "title": clean_title,
            "method": "none",
        }

    client = cs_client if cs_client is not None else ConversationServiceClient.from_env(eff_env)
    if client is not None:
        try:
            res = client.update_title(resolved_id, clean_title)
            if res.get("ok"):
                return res
        except Exception as exc:
            fb = _rename_agy_sqlite_fallback(resolved_id, clean_title, home_dir=home_dir)
            if fb.get("ok"):
                fb["warning"] = f"ConversationService failed ({exc}); updated SQLite cache"
                return fb
            return {
                "ok": False,
                "conversation_id": resolved_id,
                "title": clean_title,
                "method": "conversation_service",
                "error": str(exc),
            }

    return _rename_agy_sqlite_fallback(resolved_id, clean_title, home_dir=home_dir)


# ---------------------------------------------------------------------------
# 3. Tmux Pane Inspection, Idle/Busy Detector & Harness Detection
# ---------------------------------------------------------------------------


def is_tmux_pane_busy(captured_text: str) -> Tuple[bool, str]:
    """Return `(is_busy, reason)` from `tmux capture-pane` output across `agy`, `claude`, `codex`, `grok`, `opencode`."""
    lines = [ln.strip() for ln in (captured_text or "").splitlines() if ln.strip()]
    if not lines:
        return False, ""
    tail_footer = lines[-3:]
    for ln in tail_footer:
        low = ln.lower()
        if "esc to cancel" in low or "esc to interrupt" in low:
            return True, "footer indicates active turn ('esc to cancel/interrupt')"
        if "press up to edit queued messages" in low:
            return True, "footer indicates active turn with queued messages"
    for ln in tail_footer:
        if "? for shortcuts" in ln.lower():
            return False, ""
    for ln in lines[-12:]:
        if _SPINNER_BUSY_RE.match(ln):
            return True, f"active turn spinner ({ln[:60]})"
    return False, ""


def detect_harness_from_command(pane_cmd: str, *, env: Optional[Dict[str, str]] = None) -> str:
    """Resolve canonical harness ID (`agy`, `claude`, `codex`, `grok`, `opencode`) from foreground command or env."""
    cmd_low = os.path.basename((pane_cmd or "").strip()).lower()
    for prefix, canonical in (
        ("agy", "agy"),
        ("antigravity", "agy"),
        ("claude", "claude"),
        ("codex", "codex"),
        ("grok", "grok"),
        ("opencode", "opencode"),
    ):
        if cmd_low.startswith(prefix):
            return canonical
    eff_env = env if env is not None else os.environ
    if eff_env.get("ANTIGRAVITY_AGENT") == "1" or eff_env.get("ANTIGRAVITY_LS_ADDRESS"):
        return "agy"
    return "agy"


def _default_run_tmux(argv: List[str], timeout: float = 10.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        text=True,
        timeout=timeout,
    )


def _tmux_argv(tmux_bin: str, *sub_args: str) -> List[str]:
    sock = os.environ.get("AIM_TMUX_SOCKET", "").strip()
    if sock:
        return [tmux_bin, "-L", sock, *sub_args]
    return [tmux_bin, *sub_args]


def inspect_tmux_pane(
    pane_target: str,
    *,
    tmux_bin: str = "tmux",
    run_fn: Callable[[List[str], float], subprocess.CompletedProcess[str]] = _default_run_tmux,
) -> Dict[str, str]:
    """Verify `pane_target` exists and return `{session_name, pane_id, pane_cmd}` or raise `RelayError`."""
    res = run_fn(
        _tmux_argv(
            tmux_bin,
            "display-message",
            "-p",
            "-t",
            pane_target,
            "#{session_name}\t#{pane_id}\t#{pane_current_command}",
        ),
        5.0,
    )
    if res.returncode != 0:
        raise RelayError(
            "TMUX_TARGET_NOT_FOUND",
            f"Target tmux pane '{pane_target}' not found ({(res.stderr or '').strip() or 'tmux exited non-zero'}).",
            exit_code=2,
        )
    parts = (res.stdout or "").strip().split("\t")
    session_name = parts[0].strip() if len(parts) > 0 else ""
    pane_id = parts[1].strip() if len(parts) > 1 else pane_target
    pane_cmd = parts[2].strip() if len(parts) > 2 else ""
    if pane_cmd.lower() in RAW_SHELL_COMMANDS:
        raise RelayError(
            "RAW_SHELL_FOREGROUND",
            f"Refusing to relay into tmux pane '{pane_target}': foreground process is raw shell '{pane_cmd}'. "
            "Start your agent CLI harness first so HANDOFF.md is never pasted into a shell.",
            exit_code=2,
            details={"session_name": session_name, "pane_id": pane_id, "pane_cmd": pane_cmd},
        )
    return {
        "session_name": session_name,
        "pane_id": pane_id or pane_target,
        "pane_cmd": pane_cmd,
    }


def _capture_tmux_pane(
    pane_target: str,
    *,
    lines: int = 35,
    tmux_bin: str = "tmux",
    run_fn: Callable[[List[str], float], subprocess.CompletedProcess[str]] = _default_run_tmux,
) -> str:
    res = run_fn(
        _tmux_argv(tmux_bin, "capture-pane", "-t", pane_target, "-p", "-J", "-S", f"-{max(10, int(lines))}"),
        5.0,
    )
    return res.stdout or "" if res.returncode == 0 else ""


def _paste_and_submit_tmux(
    pane_target: str,
    text: str,
    *,
    buffer_name: str,
    tmux_bin: str = "tmux",
    run_fn: Callable[[List[str], float], subprocess.CompletedProcess[str]] = _default_run_tmux,
    sleep_fn: Callable[[float], None] = time.sleep,
    pre_enter_delay: float = 0.2,
) -> None:
    r_set = run_fn(_tmux_argv(tmux_bin, "set-buffer", "-b", buffer_name, "--", text), 10.0)
    if r_set.returncode != 0:
        raise RelayError(
            "TMUX_BUFFER_FAILED",
            f"tmux set-buffer failed: {(r_set.stderr or '').strip()}",
            exit_code=1,
        )
    r_paste = run_fn(_tmux_argv(tmux_bin, "paste-buffer", "-b", buffer_name, "-d", "-p", "-t", pane_target), 10.0)
    if r_paste.returncode != 0:
        run_fn(_tmux_argv(tmux_bin, "delete-buffer", "-b", buffer_name), 5.0)
        raise RelayError(
            "TMUX_PASTE_FAILED",
            f"tmux paste-buffer failed: {(r_paste.stderr or '').strip()}",
            exit_code=1,
        )
    sleep_fn(pre_enter_delay)
    # CRITICAL: Send Enter ONLY (never Escape before Enter, which wipes AGY [Pasted text] chips)
    r_ent = run_fn(_tmux_argv(tmux_bin, "send-keys", "-t", pane_target, "Enter"), 5.0)
    if r_ent.returncode != 0:
        raise RelayError(
            "TMUX_ENTER_FAILED",
            f"tmux send-keys Enter failed: {(r_ent.stderr or '').strip()}",
            exit_code=1,
        )


# ---------------------------------------------------------------------------
# 4. Lock & Receipt Management (`joshua_os/archive/relay/`)
# ---------------------------------------------------------------------------


def _relay_state_dir(workspace_dir: Path) -> Path:
    return workspace_dir / "joshua_os" / "archive" / "relay"


def read_relay_status(workspace_dir: Path | str) -> Dict[str, Any]:
    root = Path(workspace_dir).resolve()
    receipt_path = _relay_state_dir(root) / "last_relay.json"
    if not receipt_path.is_file() or receipt_path.is_symlink():
        return {
            "ok": True,
            "has_receipt": False,
            "status": "NONE",
            "workspace_dir": str(root),
        }
    data = json.loads(receipt_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return {"ok": False, "has_receipt": False, "status": "CORRUPT", "workspace_dir": str(root)}

    # Detect orphaned PENDING/RUNNING worker PID
    if data.get("status") in ("PENDING", "WAIT_IDLE", "RESETTING", "INJECTING") and data.get("worker_pid"):
        wpid = int(data["worker_pid"])
        if not _is_pid_alive(wpid):
            data["status"] = "FAILED_WORKER_EXITED"
            data["error"] = f"Detached relay worker PID {wpid} exited before writing completion receipt."
    data["ok"] = data.get("status") in ("COMPLETED", "PENDING", "WAIT_IDLE", "RESETTING", "INJECTING", "DRY_RUN")
    data["has_receipt"] = True
    return data


def _acquire_relay_lock(state_dir: Path, *, pane_id: str, max_age_sec: float = 120.0) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = state_dir / "relay.lock"
    if lock_path.is_file() and not lock_path.is_symlink():
        try:
            existing = json.loads(lock_path.read_text(encoding="utf-8"))
            pid = int(existing.get("pid") or 0)
            started_epoch = float(existing.get("started_epoch") or 0.0)
            age = time.time() - started_epoch
            if pid and pid != os.getpid() and age < max_age_sec and _is_pid_alive(pid):
                raise RelayError(
                    "RELAY_ALREADY_IN_PROGRESS",
                    f"Another relay supervisor (PID {pid}) is already active on pane '{existing.get('pane_id')}'.",
                    exit_code=2,
                )
        except RelayError:
            raise
        except Exception:
            pass
    _atomic_write_json(
        lock_path,
        {"pid": os.getpid(), "pane_id": pane_id, "started_epoch": time.time(), "started_at": _utc_now_iso()},
        harden=True,
    )
    return lock_path


def _release_relay_lock(lock_path: Path) -> None:
    if lock_path.is_file() and not lock_path.is_symlink():
        try:
            existing = json.loads(lock_path.read_text(encoding="utf-8"))
            if int(existing.get("pid") or 0) in (0, os.getpid()):
                lock_path.unlink()
        except Exception:
            try:
                lock_path.unlink()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# 5. Stages 2–5 Verified Worker Supervisor
# ---------------------------------------------------------------------------


def execute_relay_worker(
    spec: Dict[str, Any],
    *,
    env: Optional[Dict[str, str]] = None,
    run_tmux_fn: Callable[[List[str], float], subprocess.CompletedProcess[str]] = _default_run_tmux,
    cs_client: Optional[ConversationServiceClient] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
) -> Dict[str, Any]:
    """Execute Stages 2–5 (Dual Idle Proof -> Verified Reset -> Verified Pin Submit -> Incoming Rename)."""
    eff_env = env if env is not None else os.environ
    ws_root = Path(spec["workspace_dir"]).resolve()
    state_dir = _relay_state_dir(ws_root)
    receipt_path = state_dir / "last_relay.json"
    lock_path = _acquire_relay_lock(state_dir, pane_id=str(spec.get("pane_target") or "api"))

    pane_target = str(spec["pane_target"])
    tmux_bin = str(spec.get("tmux_bin") or "tmux")
    harness = str(spec.get("harness") or "agy")
    reset_cmd = HARNESS_RESET_COMMANDS.get(harness, "/new")
    relay_id = str(spec.get("relay_id") or _utc_compact_id())
    outgoing_sid = str(spec.get("outgoing_session_id") or "").strip()
    project_id = str(spec.get("project_id") or eff_env.get("ANTIGRAVITY_PROJECT_ID") or "").strip() or None
    incoming_title = str(spec.get("incoming_title") or "").strip()
    pinned_payload = str(spec["pinned_payload"])

    idle_timeout = max(1.0, float(spec.get("idle_timeout", 45.0)))
    step_timeout = max(1.5, float(spec.get("step_timeout", 12.0)))
    poll_interval = max(0.05, float(spec.get("poll_interval", 0.35)))
    max_retries = max(1, min(int(spec.get("max_retries", 3)), 5))

    client = cs_client if cs_client is not None else ConversationServiceClient.from_env(eff_env)

    receipt: Dict[str, Any] = {
        "relay_id": relay_id,
        "workspace_dir": str(ws_root),
        "pane_target": pane_target,
        "harness": harness,
        "reset_command": reset_cmd,
        "outgoing_session_id": outgoing_sid or None,
        "incoming_session_id": None,
        "outgoing_title": spec.get("outgoing_title"),
        "incoming_title": incoming_title,
        "worker_pid": os.getpid(),
        "started_at": spec.get("started_at") or _utc_now_iso(),
        "stages": {},
        "retries": {"reset": 0, "submit": 0},
        "status": "WAIT_IDLE",
    }

    def _save_receipt() -> None:
        receipt["updated_at"] = _utc_now_iso()
        _atomic_write_json(receipt_path, receipt, harden=True)

    _save_receipt()

    try:
        # ------------------------------------------------------------------
        # Stage 2: Dual API + TUI Idle Proof (2 consecutive idle polls)
        # ------------------------------------------------------------------
        deadline_idle = clock_fn() + idle_timeout
        consecutive_idle = 0
        last_busy_reason = "awaiting first poll"
        last_capture = ""

        while clock_fn() <= deadline_idle:
            pane_meta = inspect_tmux_pane(pane_target, tmux_bin=tmux_bin, run_fn=run_tmux_fn)
            last_capture = _capture_tmux_pane(pane_target, lines=30, tmux_bin=tmux_bin, run_fn=run_tmux_fn)
            tui_busy, tui_reason = is_tmux_pane_busy(last_capture)

            api_busy = False
            api_reason = ""
            if client is not None and outgoing_sid:
                try:
                    cinfo = client.get_conversation(outgoing_sid)
                    cobj = cinfo.get("conversation") if isinstance(cinfo.get("conversation"), dict) else cinfo
                    rstate = str(((cobj.get("state") or {}).get("runState") or "")).strip()
                    if rstate and rstate != "RUN_STATE_IDLE":
                        api_busy = True
                        api_reason = f"ConversationService runState={rstate}"
                except Exception:
                    api_busy = False

            if not tui_busy and not api_busy:
                consecutive_idle += 1
                if consecutive_idle >= 2:
                    receipt["stages"]["wait_idle"] = {
                        "ok": True,
                        "pane_cmd": pane_meta["pane_cmd"],
                        "completed_at": _utc_now_iso(),
                    }
                    break
            else:
                consecutive_idle = 0
                last_busy_reason = api_reason or tui_reason or "busy"

            sleep_fn(poll_interval)
        else:
            receipt["status"] = "FAILED_IDLE_TIMEOUT"
            receipt["error"] = f"Target pane '{pane_target}' did not become idle within {idle_timeout:.1f}s ({last_busy_reason})."
            receipt["diagnostic_tail"] = redact_secrets(last_capture[-1200:])
            _save_receipt()
            return receipt

        # ------------------------------------------------------------------
        # Stage 3: Verified Session Reset (`/new` or `/clear`) with Retries
        # ------------------------------------------------------------------
        receipt["status"] = "RESETTING"
        _save_receipt()

        pre_reset_capture = last_capture
        pre_nonempty_lines = [ln.strip() for ln in pre_reset_capture.splitlines() if ln.strip()]
        pre_conv_ids: set[str] = set()
        if client is not None:
            try:
                for c in client.list_conversations(page_size=10, project_id=project_id):
                    cid = str(c.get("id") or "").strip()
                    if cid:
                        pre_conv_ids.add(cid)
            except Exception:
                pass
        if outgoing_sid:
            pre_conv_ids.add(outgoing_sid)

        reset_verified = False
        discovered_new_sid: Optional[str] = None
        per_try_window = max(1.0, step_timeout / max_retries)

        for attempt in range(1, max_retries + 1):
            if attempt > 1:
                receipt["retries"]["reset"] = attempt - 1
            cur_cap = _capture_tmux_pane(pane_target, lines=30, tmux_bin=tmux_bin, run_fn=run_tmux_fn)
            cur_lines = [ln.strip() for ln in cur_cap.splitlines() if ln.strip()]
            tail_line = cur_lines[-1] if cur_lines else ""
            tail_prev = cur_lines[-2] if len(cur_lines) >= 2 else ""

            if _UNSUBMITTED_RESET_RE.match(tail_line) or _UNSUBMITTED_RESET_RE.match(tail_prev):
                # Reset command is already sitting in composer or slash menu — send Enter only (never duplicate `/new/new`)
                run_tmux_fn(_tmux_argv(tmux_bin, "send-keys", "-t", pane_target, "Enter"), 5.0)
            else:
                _paste_and_submit_tmux(
                    pane_target,
                    reset_cmd,
                    buffer_name=f"aim_rst_{relay_id[-10:]}_{attempt}",
                    tmux_bin=tmux_bin,
                    run_fn=run_tmux_fn,
                    sleep_fn=sleep_fn,
                    pre_enter_delay=min(0.2, poll_interval),
                )

            try_deadline = clock_fn() + per_try_window
            while clock_fn() <= try_deadline:
                sleep_fn(poll_interval)
                inspect_tmux_pane(pane_target, tmux_bin=tmux_bin, run_fn=run_tmux_fn)
                post_cap = _capture_tmux_pane(pane_target, lines=30, tmux_bin=tmux_bin, run_fn=run_tmux_fn)
                post_lines = [ln.strip() for ln in post_cap.splitlines() if ln.strip()]
                busy_now, _ = is_tmux_pane_busy(post_cap)

                if client is not None:
                    try:
                        convs = client.list_conversations(page_size=6, project_id=project_id)
                        for c in convs:
                            cid = str(c.get("id") or "").strip()
                            if cid and cid not in pre_conv_ids:
                                discovered_new_sid = cid
                                reset_verified = True
                                break
                    except Exception:
                        pass
                if reset_verified:
                    break

                # Screen-transition proof for non-ConversationService harnesses (or before first prompt creates conv record)
                has_unsubmitted_rst = any(_UNSUBMITTED_RESET_RE.match(x) for x in post_lines[-3:])
                low_post = post_cap.lower()
                explicit_banner = (
                    "new conversation" in low_post
                    or "conversation cleared" in low_post
                    or "context cleared" in low_post
                    or "started a new" in low_post
                )
                prior_cleared = (
                    bool(pre_nonempty_lines)
                    and post_lines != pre_nonempty_lines
                    and (
                        len(post_lines) < max(4, len(pre_nonempty_lines) - 2)
                        or (len(pre_nonempty_lines) >= 4 and pre_nonempty_lines[-3] not in post_lines)
                    )
                )
                if not busy_now and not has_unsubmitted_rst and (explicit_banner or prior_cleared):
                    reset_verified = True
                    break

            if reset_verified:
                break

        if not reset_verified:
            fail_cap = _capture_tmux_pane(pane_target, lines=30, tmux_bin=tmux_bin, run_fn=run_tmux_fn)
            receipt["status"] = "FAILED_RESET_UNVERIFIED"
            receipt["error"] = (
                f"Could not verify '{reset_cmd}' reset on pane '{pane_target}' after {max_retries} attempts; "
                "aborted before pasting HANDOFF.md into stale session."
            )
            receipt["diagnostic_tail"] = redact_secrets(fail_cap[-1200:])
            _save_receipt()
            return receipt

        receipt["stages"]["reset"] = {
            "ok": True,
            "command": reset_cmd,
            "attempts": receipt["retries"]["reset"] + 1,
            "completed_at": _utc_now_iso(),
        }
        _save_receipt()

        # ------------------------------------------------------------------
        # Stage 4: Verified Turn-1 Pin Injection & Swallowed-Enter Retry
        # ------------------------------------------------------------------
        receipt["status"] = "INJECTING"
        _save_receipt()

        _paste_and_submit_tmux(
            pane_target,
            pinned_payload,
            buffer_name=f"aim_pin_{relay_id[-10:]}",
            tmux_bin=tmux_bin,
            run_fn=run_tmux_fn,
            sleep_fn=sleep_fn,
            pre_enter_delay=min(0.25, poll_interval),
        )

        submit_verified = False
        for sub_attempt in range(1, max_retries + 1):
            if sub_attempt > 1:
                receipt["retries"]["submit"] = sub_attempt - 1
                run_tmux_fn(_tmux_argv(tmux_bin, "send-keys", "-t", pane_target, "Enter"), 5.0)

            sub_deadline = clock_fn() + per_try_window
            while clock_fn() <= sub_deadline:
                sleep_fn(poll_interval)
                sub_cap = _capture_tmux_pane(pane_target, lines=40, tmux_bin=tmux_bin, run_fn=run_tmux_fn)
                sub_lines = [ln.strip() for ln in sub_cap.splitlines() if ln.strip()]
                busy_after, _ = is_tmux_pane_busy(sub_cap)

                if client is not None:
                    try:
                        convs = client.list_conversations(page_size=6, project_id=project_id)
                        for c in convs:
                            cid = str(c.get("id") or "").strip()
                            if cid and cid not in pre_conv_ids:
                                discovered_new_sid = cid
                                rstate = str(((c.get("state") or {}).get("runState") or "")).strip()
                                if rstate == "RUN_STATE_RUNNING" or (c.get("state") or {}).get("summary"):
                                    submit_verified = True
                                break
                    except Exception:
                        pass

                unsubmitted_chip = any(
                    ("[pasted text" in ln.lower()) or bool(_UNSUBMITTED_COMPOSER_RE.match(ln))
                    for ln in sub_lines[-4:]
                )
                relay_marker_in_history = (
                    "IN-PLACE SESSION RELAY" in sub_cap
                    or "TURN-1 PINNED CONTEXT" in sub_cap
                    or "Pinned Mission Digest" in sub_cap
                )

                if not unsubmitted_chip and (busy_after or discovered_new_sid or relay_marker_in_history):
                    submit_verified = True
                    break

            if submit_verified:
                break

        if not submit_verified:
            fail_sub_cap = _capture_tmux_pane(pane_target, lines=35, tmux_bin=tmux_bin, run_fn=run_tmux_fn)
            receipt["status"] = "FAILED_SUBMIT_UNVERIFIED"
            receipt["error"] = (
                f"Turn-1 HANDOFF paste remained unsubmitted in composer after {max_retries} Enter attempts."
            )
            receipt["diagnostic_tail"] = redact_secrets(fail_sub_cap[-1200:])
            _save_receipt()
            return receipt

        receipt["stages"]["inject_turn1"] = {
            "ok": True,
            "payload_bytes": len(pinned_payload.encode("utf-8")),
            "attempts": receipt["retries"]["submit"] + 1,
            "completed_at": _utc_now_iso(),
        }

        # ------------------------------------------------------------------
        # Stage 5: Incoming Session Ticket Rename & `COMPLETED` Receipt
        # ------------------------------------------------------------------
        if client is not None and not discovered_new_sid:
            try:
                for c in client.list_conversations(page_size=6, project_id=project_id):
                    cid = str(c.get("id") or "").strip()
                    if cid and cid not in pre_conv_ids:
                        discovered_new_sid = cid
                        break
            except Exception:
                pass

        receipt["incoming_session_id"] = discovered_new_sid
        if discovered_new_sid and incoming_title and client is not None:
            try:
                in_ren = client.update_title(discovered_new_sid, incoming_title)
                receipt["stages"]["rename_incoming"] = in_ren
            except Exception as exc:
                receipt["stages"]["rename_incoming"] = {"ok": False, "error": str(exc)}

        receipt["status"] = "COMPLETED"
        receipt["completed_at"] = _utc_now_iso()
        _save_receipt()
        return receipt
    except RelayError as exc:
        receipt["status"] = f"FAILED_{exc.code}"
        receipt["error"] = str(exc)
        _save_receipt()
        return receipt
    except Exception as exc:
        receipt["status"] = "FAILED_EXCEPTION"
        receipt["error"] = str(exc)
        _save_receipt()
        return receipt
    finally:
        _release_relay_lock(lock_path)


# ---------------------------------------------------------------------------
# 6. Stage 1 Synchronous Pre-Flight Orchestrator & CLI Entrypoints
# ---------------------------------------------------------------------------


def _run_blackbox_seal(
    workspace_dir: Path,
    *,
    harness: str,
    session_id: str,
    venv_python: str,
) -> Dict[str, Any]:
    subcmd_map = {
        "agy": "agy-blackbox",
        "grok": "grok-blackbox",
        "codex": "codex-blackbox",
    }
    subcmd = subcmd_map.get(harness)
    if not subcmd:
        return {"ok": True, "skipped": True, "reason": f"no_blackbox_sealer_for_{harness}"}

    cli_py = workspace_dir / "joshua_os" / ".aim_core" / "aim_cli.py"
    res = subprocess.run(
        [venv_python, str(cli_py), subcmd, "--session-id", session_id],
        cwd=str(workspace_dir),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        text=True,
        timeout=60,
    )
    if res.returncode != 0:
        raise RelayError(
            "BLACKBOX_SEAL_FAILED",
            f"Pre-relay Blackbox seal ({subcmd} --session-id {session_id}) failed (rc={res.returncode}): "
            f"{(res.stderr or res.stdout or '').strip()[:300]}",
            exit_code=1,
        )
    return {"ok": True, "subcommand": subcmd, "session_id": session_id}


def _enforce_oauth_tui_lane_guard(
    *,
    resolved_harness: str,
    auto_mem: bool,
    allow_oauth_vessel: bool,
    workspace_dir: Path,
) -> None:
    """Protect pure API / OpenCode / BatonRelayStore pipelines from tmux TUI scripting (#217)."""
    norm = (resolved_harness or "").strip().lower()
    if norm in API_NATIVE_HARNESSES:
        raise RelayError(
            "API_PIPELINE_PROTECTED",
            f"Refusing tmux TUI relay on API-native harness '{norm}'. OpenCode and direct API runtimes use "
            "native API session/prompt control (and BatonRelayStore 'prepare_baton_handoff' in Vessel seats) "
            "without tmux screen-scraping.",
            exit_code=2,
            details={"harness": norm, "lane": "api_native", "workspace_dir": str(workspace_dir)},
        )
    if norm and norm != "auto" and norm not in OAUTH_TUI_HARNESSES:
        raise RelayError(
            "UNSUPPORTED_RELAY_HARNESS",
            f"Unsupported relay harness '{norm}'. './aim relay' is strictly scoped to locked OAuth TUI "
            f"harnesses ({', '.join(sorted(OAUTH_TUI_HARNESSES))}).",
            exit_code=2,
            details={"harness": norm, "allowed_harnesses": sorted(OAUTH_TUI_HARNESSES)},
        )
    if auto_mem and not allow_oauth_vessel:
        raise RelayError(
            "API_PIPELINE_PROTECTED",
            "Refusing tmux TUI relay inside an Auto Memory / Vessel Mode (--mode vessel) seat: Vessel seats "
            "use the native SQLite WAL BatonRelayStore ('prepare_baton_handoff') API rollover pipeline. "
            "Pass --allow-oauth-vessel only when explicitly rotating a locked OAuth TUI CLI inside a Vessel workspace.",
            exit_code=2,
            details={"auto_memory": True, "lane": "vessel_api", "workspace_dir": str(workspace_dir)},
        )


def prepare_and_launch_relay(
    workspace_dir: Path | str,
    *,
    tmux_target: Optional[str] = None,
    harness: str = "auto",
    allow_oauth_vessel: bool = False,
    session_id: Optional[str] = None,
    outgoing_title: Optional[str] = None,
    incoming_title: Optional[str] = None,
    handoff_path: Optional[Path | str] = None,
    compact_if_needed: bool = True,
    skip_seal: bool = False,
    synchronous: bool = False,
    dry_run: bool = False,
    idle_timeout: float = 45.0,
    step_timeout: float = 12.0,
    max_retries: int = 3,
    tmux_bin: str = "tmux",
    env: Optional[Dict[str, str]] = None,
    run_tmux_fn: Callable[[List[str], float], subprocess.CompletedProcess[str]] = _default_run_tmux,
    cs_client: Optional[ConversationServiceClient] = None,
) -> Dict[str, Any]:
    """Execute Stage 1 synchronous pre-flight checks and launch (or run) Stages 2–5."""
    eff_env = dict(env if env is not None else os.environ)
    root = Path(workspace_dir).resolve()
    if root.is_symlink():
        raise RelayError("SYMLINK_REJECTED", f"Refusing symlinked workspace root: {root}", exit_code=2)

    os_dir = root / "joshua_os"
    if not (os_dir / ".aim_core").is_dir():
        raise RelayError("NOT_JOSHUA_WORKSPACE", f"Missing joshua_os/.aim_core in {root}", exit_code=2)

    auto_mem = is_vessel_workspace(root)
    req_harness = (harness or "auto").strip().lower()
    if req_harness != "auto":
        _enforce_oauth_tui_lane_guard(
            resolved_harness=req_harness,
            auto_mem=auto_mem,
            allow_oauth_vessel=allow_oauth_vessel,
            workspace_dir=root,
        )
    elif auto_mem and not allow_oauth_vessel:
        _enforce_oauth_tui_lane_guard(
            resolved_harness="auto",
            auto_mem=auto_mem,
            allow_oauth_vessel=allow_oauth_vessel,
            workspace_dir=root,
        )

    h_path = Path(handoff_path).resolve() if handoff_path else (root / "HANDOFF.md")
    if h_path.is_symlink():
        raise RelayError("SYMLINK_REJECTED", f"Refusing symlinked HANDOFF.md: {h_path}", exit_code=2)
    if not h_path.is_file():
        raise RelayError(
            "MISSING_HANDOFF",
            f"HANDOFF.md not found at {h_path}. Update HANDOFF.md before running './aim relay'.",
            exit_code=1,
        )

    raw_handoff_check = h_path.read_text(encoding="utf-8", errors="replace")
    if len(raw_handoff_check.strip()) < 40:
        raise RelayError(
            "EMPTY_HANDOFF",
            f"HANDOFF.md at {h_path} is empty or truncated (<40 chars); refusing to wipe active session.",
            exit_code=1,
        )

    # Determine transport: in-place `tmux` pane (OAuth TUI harnesses) vs `ConversationService` CreateConversation fallback
    raw_tmux_target = (tmux_target or eff_env.get("TMUX_PANE") or "").strip()
    client = cs_client if cs_client is not None else ConversationServiceClient.from_env(eff_env)

    transport = "tmux"
    pane_meta: Dict[str, str] = {}
    if raw_tmux_target:
        if run_tmux_fn is _default_run_tmux and shutil.which(tmux_bin) is None:
            raise RelayError("TMUX_NOT_INSTALLED", f"'{tmux_bin}' binary not found on PATH.", exit_code=2)
        pane_meta = inspect_tmux_pane(raw_tmux_target, tmux_bin=tmux_bin, run_fn=run_tmux_fn)
    elif client is not None:
        transport = "conversation_service_create"
    else:
        raise RelayError(
            "NO_RELAY_TRANSPORT",
            "Neither TMUX_PANE / --tmux-target nor ANTIGRAVITY_LS_ADDRESS ConversationService is active. "
            "Pass --tmux-target =<session>: or run inside an active tmux / Antigravity session.",
            exit_code=2,
        )

    resolved_harness = (
        detect_harness_from_command(pane_meta.get("pane_cmd", ""), env=eff_env)
        if req_harness == "auto"
        else req_harness
    )
    _enforce_oauth_tui_lane_guard(
        resolved_harness=resolved_harness,
        auto_mem=auto_mem,
        allow_oauth_vessel=allow_oauth_vessel,
        workspace_dir=root,
    )

    # Context-budget check & optional deterministic auto-compaction (never mutates during --dry-run)
    compacted_info: Optional[Dict[str, Any]] = None
    if compact_if_needed and not dry_run and h_path == (root / "HANDOFF.md"):
        try:
            from context_budget import (
                compact_vessel_seat_files,
                compact_workspace_handoff,
                inspect_context_budgets,
            )

            b_rep = inspect_context_budgets(root)
            if not b_rep.get("within_budget", True):
                compacted_info = (
                    compact_vessel_seat_files(root)
                    if auto_mem
                    else compact_workspace_handoff(root)
                )
        except Exception:
            compacted_info = None

    handoff_text = h_path.read_text(encoding="utf-8", errors="replace")
    if len(handoff_text.strip()) < 40:
        raise RelayError(
            "EMPTY_HANDOFF",
            f"HANDOFF.md at {h_path} is empty or truncated (<40 chars); refusing to wipe active session.",
            exit_code=1,
        )

    profile_text = ""
    prof_path = root / "profile.md"
    if auto_mem and prof_path.is_file() and not prof_path.is_symlink():
        profile_text = prof_path.read_text(encoding="utf-8", errors="replace")

    derived = derive_session_titles_from_handoff(handoff_text, workspace_name=root.name)
    final_out_title = (outgoing_title or derived["outgoing_title"]).strip()[:120]
    final_in_title = (incoming_title or derived["incoming_title"]).strip()[:120]
    resolved_sid = (session_id or eff_env.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    pinned_payload = build_pinned_turn1_payload(
        handoff_text,
        profile_text=profile_text,
        auto_memory_mode=auto_mem,
        incoming_title=final_in_title,
    )
    relay_id = _utc_compact_id()

    if dry_run:
        return {
            "ok": True,
            "status": "DRY_RUN",
            "relay_id": relay_id,
            "transport": transport,
            "workspace_dir": str(root),
            "auto_memory": auto_mem,
            "pane_target": raw_tmux_target or None,
            "pane_meta": pane_meta or None,
            "harness": resolved_harness,
            "reset_command": HARNESS_RESET_COMMANDS.get(resolved_harness, "/new"),
            "outgoing_session_id": resolved_sid or None,
            "outgoing_title": final_out_title,
            "incoming_title": final_in_title,
            "handoff_bytes": len(handoff_text.encode("utf-8")),
            "pinned_payload_bytes": len(pinned_payload.encode("utf-8")),
            "conversation_service_available": client is not None,
        }

    # Check active lock before mutating anything
    state_dir = _relay_state_dir(root)
    lock_check_path = state_dir / "relay.lock"
    if lock_check_path.is_file() and not lock_check_path.is_symlink():
        try:
            existing_l = json.loads(lock_check_path.read_text(encoding="utf-8"))
            lpid = int(existing_l.get("pid") or 0)
            lage = time.time() - float(existing_l.get("started_epoch") or 0.0)
            if lpid and lpid != os.getpid() and lage < 120.0 and _is_pid_alive(lpid):
                raise RelayError(
                    "RELAY_ALREADY_IN_PROGRESS",
                    f"Another relay supervisor (PID {lpid}) is already active on this workspace.",
                    exit_code=2,
                )
        except RelayError:
            raise
        except Exception:
            pass

    venv_py = (
        str(os_dir / "venv" / "Scripts" / "python.exe")
        if os.name == "nt" and (os_dir / "venv" / "Scripts" / "python.exe").is_file()
        else (
            str(os_dir / "venv" / "bin" / "python3")
            if (os_dir / "venv" / "bin" / "python3").is_file()
            else sys.executable
        )
    )

    seal_result: Dict[str, Any] = {"skipped": True}
    if resolved_sid and not skip_seal:
        seal_result = _run_blackbox_seal(root, harness=resolved_harness, session_id=resolved_sid, venv_python=venv_py)

    outgoing_rename = rename_session(
        final_out_title,
        session_id=resolved_sid or None,
        env=eff_env,
        cs_client=client,
    )

    # Non-tmux Desktop/Windows fallback via official ConversationService/CreateConversation
    if transport == "conversation_service_create" and client is not None:
        created = client.create_conversation(
            title=final_in_title,
            prompt_text=pinned_payload,
            project_id=eff_env.get("ANTIGRAVITY_PROJECT_ID") or None,
            tags=["aim-relay"],
        )
        new_cid = str(created.get("id") or "").strip()
        if not new_cid:
            raise RelayError(
                "CREATE_CONVERSATION_FAILED",
                "ConversationService/CreateConversation did not return a new conversation ID.",
                exit_code=1,
            )
        receipt = {
            "ok": True,
            "status": "COMPLETED",
            "relay_id": relay_id,
            "transport": transport,
            "workspace_dir": str(root),
            "harness": resolved_harness,
            "outgoing_session_id": resolved_sid or None,
            "incoming_session_id": new_cid,
            "outgoing_title": final_out_title,
            "incoming_title": final_in_title,
            "outgoing_rename": outgoing_rename,
            "blackbox_seal": seal_result,
            "compacted": bool(compacted_info),
            "started_at": _utc_now_iso(),
            "completed_at": _utc_now_iso(),
        }
        _atomic_write_json(state_dir / "last_relay.json", receipt, harden=True)
        return receipt

    # Build zero-secret worker spec file (CSRF token NEVER written to disk)
    worker_spec: Dict[str, Any] = {
        "relay_id": relay_id,
        "workspace_dir": str(root),
        "pane_target": pane_meta["pane_id"] or raw_tmux_target,
        "tmux_bin": tmux_bin,
        "harness": resolved_harness,
        "outgoing_session_id": resolved_sid,
        "project_id": eff_env.get("ANTIGRAVITY_PROJECT_ID") or "",
        "outgoing_title": final_out_title,
        "incoming_title": final_in_title,
        "pinned_payload": pinned_payload,
        "idle_timeout": float(idle_timeout),
        "step_timeout": float(step_timeout),
        "max_retries": int(max_retries),
        "started_at": _utc_now_iso(),
    }

    if synchronous:
        res = execute_relay_worker(
            worker_spec,
            env=eff_env,
            run_tmux_fn=run_tmux_fn,
            cs_client=client,
        )
        res["ok"] = res.get("status") == "COMPLETED"
        res["outgoing_rename"] = outgoing_rename
        res["blackbox_seal"] = seal_result
        return res

    state_dir.mkdir(parents=True, exist_ok=True)
    spec_path = _atomic_write_json(state_dir / f"spec_{relay_id}.json", worker_spec, harden=True)
    log_path = state_dir / "relay_worker.log"
    _atomic_write_utf8(log_path, "", harden=True)

    pending_receipt = {
        "ok": True,
        "status": "PENDING",
        "relay_id": relay_id,
        "transport": "tmux",
        "workspace_dir": str(root),
        "pane_target": worker_spec["pane_target"],
        "harness": resolved_harness,
        "outgoing_session_id": resolved_sid or None,
        "incoming_session_id": None,
        "outgoing_title": final_out_title,
        "incoming_title": final_in_title,
        "outgoing_rename": outgoing_rename,
        "blackbox_seal": seal_result,
        "compacted": bool(compacted_info),
        "started_at": worker_spec["started_at"],
    }

    with open(log_path, "a", encoding="utf-8") as log_fh:
        popen_kwargs: Dict[str, Any] = {
            "cwd": str(root),
            "env": eff_env,
            "stdin": subprocess.DEVNULL,
            "stdout": log_fh,
            "stderr": log_fh,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
                subprocess, "DETACHED_PROCESS", 0
            )
        else:
            popen_kwargs["start_new_session"] = True

        proc = subprocess.Popen(
            [venv_py, os.path.abspath(__file__), "_worker", "--spec-file", str(spec_path)],
            **popen_kwargs,
        )

    pending_receipt["worker_pid"] = proc.pid
    _atomic_write_json(state_dir / "last_relay.json", pending_receipt, harden=True)
    return pending_receipt


# ---------------------------------------------------------------------------
# 7. CLI Parser & Dispatcher (`./aim relay`)
# ---------------------------------------------------------------------------


def configure_relay_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="relay_command")

    p_run = sub.add_parser(
        "run",
        help="Validate HANDOFF.md, seal & rename outgoing session, and trigger verified in-place session rotation",
    )
    _add_run_arguments(p_run)

    p_stat = sub.add_parser("status", help="Inspect the latest session relay state-machine receipt")
    p_stat.add_argument("--path", default=None, help="Optional target workspace path")
    p_stat.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON receipt")

    p_ren = sub.add_parser("rename", help="Rename active or specified session with ticket numbers & mission summary")
    p_ren.add_argument("title", nargs="?", default=None, help="Explicit title (omit with --from-handoff)")
    p_ren.add_argument("--session-id", default=None, help="Conversation UUID (defaults to $ANTIGRAVITY_CONVERSATION_ID)")
    p_ren.add_argument("--from-handoff", action="store_true", help="Derive ticket-tagged title from HANDOFF.md")
    p_ren.add_argument("--incoming", action="store_true", help="Use incoming mission title instead of outgoing completed title")
    p_ren.add_argument("--path", default=None, help="Optional target workspace path")
    p_ren.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")

    p_wrk = sub.add_parser("_worker", help=argparse.SUPPRESS)
    p_wrk.add_argument("--spec-file", required=True)


def _add_run_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--tmux-target", default=None, help="Explicit tmux pane/session target (defaults to $TMUX_PANE)")
    p.add_argument(
        "--harness",
        choices=("auto", "agy", "claude", "codex", "grok"),
        default="auto",
        help="Locked OAuth CLI harness (default: auto-detected; API-native 'opencode' is blocked fail-closed)",
    )
    p.add_argument(
        "--allow-oauth-vessel",
        action="store_true",
        help="Explicit opt-in when rotating a locked OAuth TUI CLI inside an Auto Memory (--mode vessel) workspace",
    )
    p.add_argument("--session-id", default=None, help="Outgoing conversation UUID")
    p.add_argument("--title", default=None, help="Explicit ticket-tagged title for outgoing session")
    p.add_argument("--next-title", default=None, help="Explicit ticket-tagged title for incoming session")
    p.add_argument("--handoff", default=None, help="Path to HANDOFF.md (defaults to <workspace>/HANDOFF.md)")
    p.add_argument("--no-compact", action="store_true", help="Skip automatic context-budget compaction check")
    p.add_argument("--skip-seal", action="store_true", help="Skip pre-relay Blackbox transcript seal")
    p.add_argument("--synchronous", action="store_true", help="Run Stages 2-5 in foreground (external callers)")
    p.add_argument("--dry-run", action="store_true", help="Run Stage 1 pre-flight validation without rotating")
    p.add_argument("--idle-timeout", type=float, default=45.0, help="Max seconds to wait for outgoing turn idle")
    p.add_argument("--step-timeout", type=float, default=12.0, help="Max seconds per reset/submit verification window")
    p.add_argument("--max-retries", type=int, default=3, help="Max verification retries for reset and Enter submit")
    p.add_argument("--path", default=None, help="Optional target workspace root")
    p.add_argument("--json", action="store_true", dest="as_json", help="Emit deterministic JSON output")


def execute_relay_args(args: argparse.Namespace, *, default_workspace: str) -> int:
    subcmd = getattr(args, "relay_command", None) or "run"
    ws_dir = getattr(args, "path", None) or default_workspace
    as_json = bool(getattr(args, "as_json", False))

    if subcmd == "_worker":
        spec_file = Path(args.spec_file).resolve()
        try:
            spec = json.loads(spec_file.read_text(encoding="utf-8"))
        finally:
            if spec_file.is_file():
                try:
                    spec_file.unlink()
                except OSError:
                    pass
        res = execute_relay_worker(spec)
        return 0 if res.get("status") == "COMPLETED" else 1

    try:
        if subcmd == "status":
            rep = read_relay_status(ws_dir)
            if as_json:
                print(json.dumps(rep, indent=2))
            else:
                print(f"Relay Status: {rep.get('status')} ({rep.get('workspace_dir')})")
                if rep.get("has_receipt"):
                    print(f"  Outgoing: {rep.get('outgoing_session_id') or '(none)'} -> {rep.get('outgoing_title')}")
                    print(f"  Incoming: {rep.get('incoming_session_id') or '(pending)'} -> {rep.get('incoming_title')}")
                    if rep.get("error"):
                        print(f"  Error:    {rep['error']}")
            return 0 if rep.get("ok", True) else 1

        if subcmd == "rename":
            explicit_title = getattr(args, "title", None)
            if getattr(args, "from_handoff", False) or not explicit_title:
                h_file = Path(ws_dir) / "HANDOFF.md"
                if not h_file.is_file():
                    raise RelayError("MISSING_HANDOFF", f"HANDOFF.md not found at {h_file}", exit_code=1)
                titles = derive_session_titles_from_handoff(
                    h_file.read_text(encoding="utf-8", errors="replace"),
                    workspace_name=Path(ws_dir).resolve().name,
                )
                chosen_title = titles["incoming_title"] if getattr(args, "incoming", False) else titles["outgoing_title"]
            else:
                chosen_title = explicit_title

            ren = rename_session(chosen_title, session_id=getattr(args, "session_id", None))
            if as_json:
                print(json.dumps(ren, indent=2))
            else:
                if ren.get("ok"):
                    print(f"[SUCCESS] Renamed session {ren.get('conversation_id')} -> {ren.get('title')!r} ({ren.get('method')})")
                else:
                    print(f"[WARN] Session rename skipped/unavailable: {ren}", file=sys.stderr)
            return 0 if (ren.get("ok") or ren.get("skipped")) else 1

        # Default: `run`
        result = prepare_and_launch_relay(
            ws_dir,
            tmux_target=getattr(args, "tmux_target", None),
            harness=getattr(args, "harness", "auto"),
            allow_oauth_vessel=bool(getattr(args, "allow_oauth_vessel", False)),
            session_id=getattr(args, "session_id", None),
            outgoing_title=getattr(args, "title", None),
            incoming_title=getattr(args, "next_title", None),
            handoff_path=getattr(args, "handoff", None),
            compact_if_needed=not bool(getattr(args, "no_compact", False)),
            skip_seal=bool(getattr(args, "skip_seal", False)),
            synchronous=bool(getattr(args, "synchronous", False)),
            dry_run=bool(getattr(args, "dry_run", False)),
            idle_timeout=float(getattr(args, "idle_timeout", 45.0)),
            step_timeout=float(getattr(args, "step_timeout", 12.0)),
            max_retries=int(getattr(args, "max_retries", 3)),
        )
        if as_json:
            print(json.dumps(result, indent=2))
        else:
            st = result.get("status")
            print(f"[RELAY {st}] {result.get('harness')} ({result.get('transport')})")
            print(f"  Outgoing Title: {result.get('outgoing_title')}")
            print(f"  Incoming Title: {result.get('incoming_title')}")
            if result.get("worker_pid"):
                print(
                    f"  Supervisor PID: {result['worker_pid']} (waiting for active turn to idle before rotating in place — "
                    "END YOUR TURN NOW)"
                )
        return 0 if result.get("ok", True) else 1

    except RelayError as exc:
        if as_json:
            print(json.dumps({"ok": False, "code": exc.code, "error": str(exc), "details": exc.details}, indent=2))
        else:
            print(f"[RELAY ERROR:{exc.code}] {exc}", file=sys.stderr)
        return exc.exit_code
    except Exception as exc:
        if as_json:
            print(json.dumps({"ok": False, "code": "UNEXPECTED_ERROR", "error": str(exc)}, indent=2))
        else:
            print(f"[RELAY ERROR] {exc}", file=sys.stderr)
        return 1


def build_standalone_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aim-relay", description="J.O.S.H.U.A. Verified In-Place Session Relay")
    configure_relay_parser(parser)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    known_subcommands = {"run", "status", "rename", "_worker", "-h", "--help"}
    if not raw_argv or raw_argv[0] not in known_subcommands:
        if "-h" not in raw_argv and "--help" not in raw_argv:
            raw_argv = ["run", *raw_argv]
    parser = build_standalone_parser()
    args = parser.parse_args(raw_argv)
    return execute_relay_args(args, default_workspace=os.getcwd())


if __name__ == "__main__":
    raise SystemExit(main())
