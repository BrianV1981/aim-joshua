#!/usr/bin/env python3
"""
J.O.S.H.U.A. Vessel Mode ("Autopilot / Easy Mode") Core Runtime (#208, #209).

Unifies `aim-vessel` natively into `aim-joshua` so Developer workspaces and Autopilot
seats share one hardened engine, one PyPI package, and one audit baseline:
  1. Option-1A 5-table `conversations.db` SQLite WAL Baton-Relay (`300k` warn / `500k` cliff +
     standalone `messages_fts` without destructive `generations` triggers; preserves `turns`,
     `seat_monthly_usage`, and `pending_approvals`/`approvals` untouched; falls back cleanly
     when opening legacy `v0.1.0` `generations` DBs).
  2. Pass 18 `redact_secrets()` and service-group-safe `o-rwx` / Windows `icacls`
     `harden_sensitive_path()` across `conversations.db`, `profile.md`, `HANDOFF.md`,
     `.pending_baton_handoff.json`, `config/vessel.json`, and `memory-wiki/`.
  3. Pluggable Two-Tier Autonomy (`ToolRegistry`: `tier1_autonomous` vs `tier2_approval`) +
     `channel="inbound_email"` firewall (`inbound_email_allowed=True`, sender allowlist, `max_hops`).
  4. Slim `bwrap`/OCI footprint: zero heavy runtime imports (`lancedb`/`pyarrow`/`fastmcp` are
     never imported at module load; optional LanceDB RAG bridge loads lazily on demand) and zero
     writes inside read-only `joshua_os/` mounts.
"""
from __future__ import annotations

import argparse
import contextlib
from dataclasses import asdict, dataclass, field
import datetime as dt
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from blackbox_vault import harden_sensitive_path, redact_secrets, sanitize_fts5_query
from context_budget import (
    DEFAULT_VESSEL_MAX_HANDOFF_BYTES,
    DEFAULT_VESSEL_MAX_PROFILE_BYTES,
    DEFAULT_VESSEL_MAX_WIKI_LOG_BYTES,
    DEFAULT_VESSEL_MAX_WIKI_LOG_ENTRIES,
    compact_vessel_seat_files,
    default_snapshot_dir,
    inspect_context_budgets,
    render_bounded_vessel_handoff,
    rotate_wiki_log_markdown,
    truncate_on_boundary,
    utf8_len,
    vault_verbatim_snapshot,
)

DEFAULT_MODEL_CONTEXT_WINDOW = 1_000_000
DEFAULT_HANDOFF_WARN_TOKENS = 300_000
DEFAULT_HANDOFF_CLIFF_TOKENS = 500_000

TIER1_AUTONOMOUS = "tier1_autonomous"
TIER2_APPROVAL = "tier2_approval"

VALID_TEMPLATES = ("personal", "concierge", "analyst")

LOCAL_ONLY_PRE_PUSH_HOOK = """#!/usr/bin/env bash
echo "[BLOCKED] This J.O.S.H.U.A. Vessel seat is configured as LOCAL-ONLY. git push is disabled." >&2
exit 1
"""


def get_vessel_version() -> str:
    """Resolve current J.O.S.H.U.A. version without heavy imports."""
    for cand in (
        Path(_HERE).parent / "VERSION",
        Path(_HERE).parents[1] / "VERSION",
    ):
        if cand.is_file():
            raw = cand.read_text(encoding="utf-8").strip()
            if raw:
                return raw.lstrip("v")
    try:
        return importlib.metadata.version("aim-joshua")
    except Exception:
        return "1.11.1"


__version__ = get_vessel_version()


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _utc_stamp() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _env_int(name: str, default: int, minimum: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(minimum, int(raw.strip()))
    except ValueError:
        return default


def estimate_tokens(text: str) -> int:
    """Fast deterministic token estimator (~4 chars/token) when provider usage is absent."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def _atomic_write_text(
    dest: Path,
    content: str,
    *,
    preserve_group_acl: Optional[bool] = None,
    harden: bool = True,
) -> Path:
    """Atomically write UTF-8 text via temp file + os.replace and harden permissions."""
    if dest.is_symlink():
        raise PermissionError(f"Refusing to write through symlink: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_raw = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        if harden:
            harden_sensitive_path(tmp_raw, is_dir=False, preserve_group_acl=preserve_group_acl)
        os.replace(tmp_raw, str(dest))
        if harden:
            harden_sensitive_path(dest, is_dir=False, preserve_group_acl=preserve_group_acl)
    finally:
        if os.path.exists(tmp_raw):
            try:
                os.unlink(tmp_raw)
            except OSError:
                pass
    return dest


# ---------------------------------------------------------------------------
# 1. Vessel Seat Configuration (`config/vessel.json`)
# ---------------------------------------------------------------------------


@dataclass
class VesselConfig:
    """Seat-level configuration persisted in `config/vessel.json`."""

    mode: str = "vessel"
    vessel_name: str = "J.O.S.H.U.A. Vessel"
    template: str = "personal"
    operator_name: str = ""
    operator_email: str = ""
    model_context_window: int = field(
        default_factory=lambda: _env_int(
            "AIM_VESSEL_CONTEXT_WINDOW_TOKENS", DEFAULT_MODEL_CONTEXT_WINDOW, 4_000
        )
    )
    handoff_warn_tokens: int = field(
        default_factory=lambda: _env_int(
            "AIM_VESSEL_HANDOFF_WARN_TOKENS", DEFAULT_HANDOFF_WARN_TOKENS, 500
        )
    )
    handoff_cliff_tokens: int = field(
        default_factory=lambda: _env_int(
            "AIM_VESSEL_HANDOFF_CLIFF_TOKENS", DEFAULT_HANDOFF_CLIFF_TOKENS, 1_000
        )
    )
    max_handoff_bytes: int = field(
        default_factory=lambda: _env_int(
            "AIM_VESSEL_MAX_HANDOFF_BYTES", DEFAULT_VESSEL_MAX_HANDOFF_BYTES, 2_048
        )
    )
    max_profile_bytes: int = field(
        default_factory=lambda: _env_int(
            "AIM_VESSEL_MAX_PROFILE_BYTES", DEFAULT_VESSEL_MAX_PROFILE_BYTES, 1_024
        )
    )
    max_wiki_log_entries: int = field(
        default_factory=lambda: _env_int(
            "AIM_VESSEL_MAX_WIKI_LOG_ENTRIES", DEFAULT_VESSEL_MAX_WIKI_LOG_ENTRIES, 5
        )
    )
    two_tier_autonomy: bool = True
    inbound_email_enabled: bool = False
    inbound_email_max_hops: int = 1
    preserve_group_acl: Optional[bool] = None
    allowed_command_senders: List[str] = field(default_factory=list)
    allowed_sources: List[str] = field(default_factory=list)
    forbidden_sources: List[str] = field(default_factory=list)
    toolpacks: List[str] = field(default_factory=lambda: ["core_memory"])

    def save(self, path: Path | str) -> Path:
        dest = Path(path)
        payload = json.dumps(asdict(self), indent=2) + "\n"
        return _atomic_write_text(dest, payload, preserve_group_acl=self.preserve_group_acl)

    @classmethod
    def load(cls, path: Path | str) -> "VesselConfig":
        src = Path(path)
        if not src.is_file():
            return cls()
        data: Dict[str, Any] = json.loads(src.read_text(encoding="utf-8"))
        valid_fields = set(cls.__dataclass_fields__.keys())
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered)


def is_vessel_workspace(workspace_dir: Path | str) -> bool:
    """Return True when `workspace_dir` is configured as a `--mode vessel` seat."""
    root = Path(workspace_dir)
    if (root / "config" / "vessel.json").is_file():
        return True
    cfg_json = root / "joshua_os" / ".aim_core" / "CONFIG.json"
    if cfg_json.is_file():
        try:
            data = json.loads(cfg_json.read_text(encoding="utf-8"))
            mode = str(data.get("mode") or data.get("settings", {}).get("mode") or "").strip().lower()
            return mode == "vessel"
        except Exception:
            return False
    return False


# ---------------------------------------------------------------------------
# 2. Option-1A Single-Stream Baton-Relay Store (`conversations.db`)
# ---------------------------------------------------------------------------


@dataclass
class HandoffState:
    generation_number: int
    total_tokens: int
    warn_tokens: int
    cliff_tokens: int
    context_window: int
    status: str  # "ACTIVE" | "WARN" | "CLIFF"
    percent_of_window: float
    thread_id: str = ""


class BatonRelayStore:
    """
    Manages `conversations.db` generations, turns, FTS5 search, and baton rollovers.

    Standardized on the production Option-1A SQLite WAL schema (`threads`, UUID `messages`,
    standalone `messages_fts` — zero external-content triggers), coexisting non-destructively
    with `turns`, `seat_monthly_usage`, and `pending_approvals`/`approvals` across `aim-connect`
    and `aim-calendar`, while gracefully supporting legacy `v0.1.0` `generations` DBs.
    """

    def __init__(
        self,
        db_path: Path | str,
        *,
        handoff_path: Optional[Path | str] = None,
        context_window: int = DEFAULT_MODEL_CONTEXT_WINDOW,
        warn_tokens: int = DEFAULT_HANDOFF_WARN_TOKENS,
        cliff_tokens: int = DEFAULT_HANDOFF_CLIFF_TOKENS,
        max_handoff_bytes: int = DEFAULT_VESSEL_MAX_HANDOFF_BYTES,
        operator_id: str = "local",
        seat_email: str = "",
        preserve_group_acl: Optional[bool] = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.handoff_path = Path(handoff_path) if handoff_path else self.db_path.parent / "HANDOFF.md"
        self.pending_baton_path = self.handoff_path.parent / ".pending_baton_handoff.json"
        self.context_window = context_window
        self.warn_tokens = warn_tokens
        self.cliff_tokens = cliff_tokens
        self.max_handoff_bytes = max(2_048, int(max_handoff_bytes))
        self.operator_id = operator_id or "local"
        self.seat_email = seat_email or ""
        self.preserve_group_acl = preserve_group_acl
        self._lock = threading.RLock()
        self._schema_mode = "option_1a"
        self._thread_cols: set[str] = set()
        self._msg_cols: set[str] = set()
        self._fts_cols: List[str] = []
        self._lowercase_status = False

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        for cand in (
            self.db_path,
            Path(f"{self.db_path}-wal"),
            Path(f"{self.db_path}-shm"),
            Path(f"{self.db_path}-journal"),
            self.handoff_path,
            self.pending_baton_path,
        ):
            if cand.is_symlink():
                raise PermissionError(f"Symlink rejected on BatonRelayStore path: {cand}")
        self._init_schema()
        harden_sensitive_path(self.db_path, is_dir=False, preserve_group_acl=self.preserve_group_acl)

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        for cand in (
            self.db_path,
            Path(f"{self.db_path}-wal"),
            Path(f"{self.db_path}-shm"),
            Path(f"{self.db_path}-journal"),
        ):
            if cand.is_symlink():
                raise PermissionError(f"Symlink rejected on BatonRelayStore database path: {cand}")
        conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            tables = {
                str(r[0])
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
                ).fetchall()
            }
            if "generations" in tables and "threads" not in tables:
                self._schema_mode = "legacy_generations"
                row = conn.execute(
                    "SELECT generation_number FROM generations WHERE UPPER(status) = 'ACTIVE' "
                    "ORDER BY generation_number DESC LIMIT 1"
                ).fetchone()
                if row is None:
                    conn.execute(
                        "INSERT INTO generations (generation_number, status, total_tokens, created_at) "
                        "VALUES (1, 'ACTIVE', 0, ?)",
                        (_utc_now_iso(),),
                    )
                return

            self._schema_mode = "option_1a"
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS threads (
                    thread_id TEXT PRIMARY KEY,
                    operator_id TEXT NOT NULL DEFAULT 'local',
                    seat_email TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT 'Main Stream',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    message_count INTEGER NOT NULL DEFAULT 0,
                    last_preview TEXT NOT NULL DEFAULT '',
                    gen_number INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'ACTIVE',
                    sealed_at REAL NOT NULL DEFAULT 0,
                    tokens_est INTEGER NOT NULL DEFAULT 0,
                    char_count INTEGER NOT NULL DEFAULT 0,
                    handoff_summary TEXT NOT NULL DEFAULT '',
                    last_prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    handoff_armed INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS messages (
                    message_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL,
                    gen_number INTEGER NOT NULL DEFAULT 1,
                    role TEXT NOT NULL,
                    channel TEXT NOT NULL DEFAULT 'chat',
                    content TEXT NOT NULL,
                    token_count INTEGER NOT NULL DEFAULT 0,
                    tool_events_json TEXT NOT NULL DEFAULT '[]',
                    pending_approvals_json TEXT NOT NULL DEFAULT '[]',
                    spoken_summary TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_thread_created
                    ON messages(thread_id, created_at ASC);

                CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                    message_id UNINDEXED,
                    thread_id UNINDEXED,
                    operator_id UNINDEXED,
                    seat_email UNINDEXED,
                    gen_number UNINDEXED,
                    role,
                    content
                );
                """
            )
            self._thread_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(threads)").fetchall()}
            self._msg_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(messages)").fetchall()}
            self._fts_cols = [str(r[1]) for r in conn.execute("PRAGMA table_info(messages_fts)").fetchall()]

            ddl_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'threads'"
            ).fetchone()
            ddl_sql = str(ddl_row[0] or "") if ddl_row else ""
            if "DEFAULT 'active'" in ddl_sql:
                self._lowercase_status = True

            cur = conn.execute(
                "SELECT thread_id, status FROM threads WHERE UPPER(status) = 'ACTIVE' "
                "ORDER BY gen_number DESC, updated_at DESC LIMIT 1"
            ).fetchone()
            if cur is not None:
                if str(cur["status"]) == "active":
                    self._lowercase_status = True
            else:
                max_row = conn.execute("SELECT COALESCE(MAX(gen_number), 0) AS m FROM threads").fetchone()
                next_gen = int(max_row["m"] or 0) + 1
                self._insert_thread_row(
                    conn,
                    thread_id=f"thr_gen_{next_gen}_{uuid.uuid4().hex[:10]}",
                    gen_number=next_gen,
                    tokens_est=0,
                    handoff_summary="",
                )

    def _active_label(self) -> str:
        return "active" if self._lowercase_status else "ACTIVE"

    def _sealed_label(self) -> str:
        return "sealed" if self._lowercase_status else "SEALED"

    def _insert_thread_row(
        self,
        conn: sqlite3.Connection,
        *,
        thread_id: str,
        gen_number: int,
        tokens_est: int,
        handoff_summary: str,
    ) -> None:
        now = time.time()
        values_map: Dict[str, Any] = {
            "thread_id": thread_id,
            "operator_id": self.operator_id,
            "seat_email": self.seat_email,
            "title": f"GEN #{gen_number}",
            "pinned": 0,
            "created_at": now,
            "updated_at": now,
            "message_count": 0,
            "last_preview": "",
            "gen_number": gen_number,
            "status": self._active_label(),
            "sealed_at": None if self._lowercase_status else 0.0,
            "tokens_est": tokens_est,
            "char_count": len(handoff_summary or ""),
            "handoff_summary": handoff_summary,
            "last_prompt_tokens": 0,
            "handoff_armed": 1 if tokens_est >= self.warn_tokens else 0,
        }
        cols = [c for c in values_map if c in self._thread_cols]
        placeholders = ", ".join("?" for _ in cols)
        conn.execute(
            f"INSERT INTO threads ({', '.join(cols)}) VALUES ({placeholders})",
            tuple(values_map[c] for c in cols),
        )

    @property
    def schema_mode(self) -> str:
        return self._schema_mode

    def get_active_generation(self) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            if self._schema_mode == "legacy_generations":
                row = conn.execute(
                    "SELECT * FROM generations WHERE UPPER(status) = 'ACTIVE' "
                    "ORDER BY generation_number DESC LIMIT 1"
                ).fetchone()
                if row is None:
                    raise RuntimeError("No ACTIVE generation found in conversations.db")
                return dict(row)

            row = conn.execute(
                "SELECT * FROM threads WHERE UPPER(status) = 'ACTIVE' "
                "ORDER BY gen_number DESC, updated_at DESC LIMIT 1"
            ).fetchone()
            if row is None:
                raise RuntimeError("No ACTIVE thread/generation found in conversations.db")
            data = dict(row)
            gen_num = max(1, int(data.get("gen_number") or 1))
            data["generation_number"] = gen_num
            data["total_tokens"] = int(data.get("tokens_est") or 0)
            return data

    def get_handoff_state(self) -> HandoffState:
        gen = self.get_active_generation()
        tokens = int(gen["total_tokens"])
        if tokens >= self.cliff_tokens:
            status = "CLIFF"
        elif tokens >= self.warn_tokens:
            status = "WARN"
        else:
            status = "ACTIVE"
        pct = round((tokens / max(1, self.context_window)) * 100.0, 2)
        return HandoffState(
            generation_number=int(gen["generation_number"]),
            total_tokens=tokens,
            warn_tokens=self.warn_tokens,
            cliff_tokens=self.cliff_tokens,
            context_window=self.context_window,
            status=status,
            percent_of_window=pct,
            thread_id=str(gen.get("thread_id") or ""),
        )

    def record_message(
        self,
        role: str,
        content: str,
        *,
        channel: str = "chat",
        token_count: Optional[int] = None,
        spoken_summary: str = "",
        model: str = "",
        tool_events_json: str = "[]",
    ) -> HandoffState:
        clean_content = redact_secrets(content or "")
        clean_summary = redact_secrets(spoken_summary or "")
        tokens = estimate_tokens(clean_content) if token_count is None else max(0, int(token_count))

        with self._lock, self._connect() as conn:
            if self._schema_mode == "legacy_generations":
                row = conn.execute(
                    "SELECT generation_number FROM generations WHERE UPPER(status) = 'ACTIVE' "
                    "ORDER BY generation_number DESC LIMIT 1"
                ).fetchone()
                gen_num = int(row["generation_number"])
                conn.execute(
                    "INSERT INTO messages (generation_number, role, channel, content, token_count, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (gen_num, role, channel, clean_content, tokens, _utc_now_iso()),
                )
                conn.execute(
                    "UPDATE generations SET total_tokens = total_tokens + ? WHERE generation_number = ?",
                    (tokens, gen_num),
                )
            else:
                active = conn.execute(
                    "SELECT * FROM threads WHERE UPPER(status) = 'ACTIVE' "
                    "ORDER BY gen_number DESC, updated_at DESC LIMIT 1"
                ).fetchone()
                if active is None:
                    raise RuntimeError("No ACTIVE thread found in conversations.db")
                active_dict = dict(active)
                thread_id = str(active_dict["thread_id"])
                gen_num = max(1, int(active_dict.get("gen_number") or 1))
                op_id = str(active_dict.get("operator_id") or self.operator_id)
                s_email = str(active_dict.get("seat_email") or self.seat_email)
                msg_id = f"msg_{uuid.uuid4().hex}"
                now = time.time()

                msg_map: Dict[str, Any] = {
                    "message_id": msg_id,
                    "thread_id": thread_id,
                    "gen_number": gen_num,
                    "role": role,
                    "channel": channel,
                    "content": clean_content,
                    "token_count": tokens,
                    "tool_events_json": tool_events_json,
                    "pending_approvals_json": "[]",
                    "spoken_summary": clean_summary,
                    "model": model,
                    "created_at": now,
                }
                mcols = [c for c in msg_map if c in self._msg_cols]
                conn.execute(
                    f"INSERT INTO messages ({', '.join(mcols)}) VALUES ({', '.join('?' for _ in mcols)})",
                    tuple(msg_map[c] for c in mcols),
                )

                fts_map: Dict[str, Any] = {
                    "message_id": msg_id,
                    "thread_id": thread_id,
                    "operator_id": op_id,
                    "seat_email": s_email,
                    "gen_number": gen_num,
                    "role": role,
                    "content": clean_content,
                }
                fcols = [c for c in self._fts_cols if c in fts_map]
                if fcols:
                    conn.execute(
                        f"INSERT INTO messages_fts ({', '.join(fcols)}) VALUES ({', '.join('?' for _ in fcols)})",
                        tuple(fts_map[c] for c in fcols),
                    )

                new_tokens = int(active_dict.get("tokens_est") or 0) + tokens
                updates: List[str] = ["tokens_est = ?", "updated_at = ?"]
                params: List[Any] = [new_tokens, now]
                if "char_count" in self._thread_cols:
                    updates.append("char_count = char_count + ?")
                    params.append(len(clean_content))
                if "message_count" in self._thread_cols:
                    updates.append("message_count = message_count + 1")
                if "last_preview" in self._thread_cols:
                    updates.append("last_preview = ?")
                    params.append(clean_content[:160])
                if "handoff_armed" in self._thread_cols and new_tokens >= self.warn_tokens:
                    updates.append("handoff_armed = 1")
                params.append(thread_id)
                conn.execute(f"UPDATE threads SET {', '.join(updates)} WHERE thread_id = ?", tuple(params))

        return self.get_handoff_state()

    def prepare_baton_handoff(
        self,
        *,
        active_objectives: str,
        key_facts: str = "",
        insights_and_traps: str = "",
        next_steps: str = "",
        verbatim_last_reply: str = "",
    ) -> Dict[str, Any]:
        """Seals the current generation, writes redacted HANDOFF.md + .pending_baton_handoff.json, and opens GEN #(N+1)."""
        clean_obj = redact_secrets(active_objectives or "")
        clean_facts = redact_secrets(key_facts or "")
        clean_traps = redact_secrets(insights_and_traps or "")
        clean_next = redact_secrets(next_steps or "")
        clean_reply = redact_secrets(verbatim_last_reply or "")
        now_iso = _utc_now_iso()
        now_ts = time.time()

        with self._lock, self._connect() as conn:
            if self._schema_mode == "legacy_generations":
                current = conn.execute(
                    "SELECT * FROM generations WHERE UPPER(status) = 'ACTIVE' "
                    "ORDER BY generation_number DESC LIMIT 1"
                ).fetchone()
                cur_num = int(current["generation_number"])
                sealed_tokens = int(current["total_tokens"])
                next_num = cur_num + 1
                if not clean_reply:
                    last_msg = conn.execute(
                        "SELECT content FROM messages WHERE generation_number = ? AND role = 'assistant' "
                        "ORDER BY id DESC LIMIT 1",
                        (cur_num,),
                    ).fetchone()
                    if last_msg:
                        clean_reply = redact_secrets(str(last_msg["content"]))

                handoff_md = self._render_handoff_markdown(
                    cur_num=cur_num,
                    next_num=next_num,
                    now_iso=now_iso,
                    sealed_tokens=sealed_tokens,
                    active_objectives=clean_obj,
                    key_facts=clean_facts,
                    insights_and_traps=clean_traps,
                    next_steps=clean_next,
                    verbatim_last_reply=clean_reply,
                )
                seed_tokens = estimate_tokens(handoff_md)
                conn.execute(
                    "UPDATE generations SET status = 'SEALED', handoff_summary = ?, carryover_reply = ?, sealed_at = ? "
                    "WHERE generation_number = ?",
                    (handoff_md, clean_reply, now_iso, cur_num),
                )
                conn.execute(
                    "INSERT INTO generations (generation_number, status, total_tokens, handoff_summary, carryover_reply, created_at) "
                    "VALUES (?, 'ACTIVE', ?, ?, ?, ?)",
                    (next_num, seed_tokens, handoff_md, clean_reply, now_iso),
                )
                new_thread_id = ""
            else:
                current = conn.execute(
                    "SELECT * FROM threads WHERE UPPER(status) = 'ACTIVE' "
                    "ORDER BY gen_number DESC, updated_at DESC LIMIT 1"
                ).fetchone()
                if current is None:
                    raise RuntimeError("No ACTIVE thread found in conversations.db")
                cur_dict = dict(current)
                cur_thread_id = str(cur_dict["thread_id"])
                cur_num = max(1, int(cur_dict.get("gen_number") or 1))
                sealed_tokens = int(cur_dict.get("tokens_est") or 0)
                next_num = cur_num + 1

                if not clean_reply:
                    last_msg = conn.execute(
                        "SELECT content FROM messages WHERE thread_id = ? AND role = 'assistant' "
                        "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                        (cur_thread_id,),
                    ).fetchone()
                    if last_msg:
                        clean_reply = redact_secrets(str(last_msg["content"]))

                handoff_md = self._render_handoff_markdown(
                    cur_num=cur_num,
                    next_num=next_num,
                    now_iso=now_iso,
                    sealed_tokens=sealed_tokens,
                    active_objectives=clean_obj,
                    key_facts=clean_facts,
                    insights_and_traps=clean_traps,
                    next_steps=clean_next,
                    verbatim_last_reply=clean_reply,
                )
                seed_tokens = estimate_tokens(handoff_md)

                seal_updates = ["status = ?", "handoff_summary = ?", "updated_at = ?"]
                seal_params: List[Any] = [self._sealed_label(), handoff_md, now_ts]
                if "sealed_at" in self._thread_cols:
                    seal_updates.append("sealed_at = ?")
                    seal_params.append(now_ts)
                if "handoff_armed" in self._thread_cols:
                    seal_updates.append("handoff_armed = 0")
                seal_params.append(cur_thread_id)
                conn.execute(
                    f"UPDATE threads SET {', '.join(seal_updates)} WHERE thread_id = ?",
                    tuple(seal_params),
                )

                new_thread_id = f"thr_gen_{next_num}_{uuid.uuid4().hex[:10]}"
                self._insert_thread_row(
                    conn,
                    thread_id=new_thread_id,
                    gen_number=next_num,
                    tokens_est=seed_tokens,
                    handoff_summary=handoff_md,
                )

        if self.handoff_path.is_file() and not self.handoff_path.is_symlink() and self.handoff_path.stat().st_size > 0:
            try:
                snap_dir = default_snapshot_dir(self.handoff_path.parent, mode="vessel")
                vault_verbatim_snapshot(
                    self.handoff_path,
                    snapshot_dir=snap_dir,
                    label=f"HANDOFF_gen{cur_num}",
                    preserve_group_acl=self.preserve_group_acl,
                )
            except Exception:
                pass

        _atomic_write_text(self.handoff_path, handoff_md, preserve_group_acl=self.preserve_group_acl)
        pending_payload = {
            "sealed_generation": cur_num,
            "active_generation": next_num,
            "thread_id": new_thread_id,
            "sealed_at": now_iso,
            "seed_tokens": seed_tokens,
            "handoff_path": str(self.handoff_path),
            "carryover_reply": clean_reply,
        }
        _atomic_write_text(
            self.pending_baton_path,
            json.dumps(pending_payload, indent=2) + "\n",
            preserve_group_acl=self.preserve_group_acl,
        )

        return {
            "sealed_generation": cur_num,
            "active_generation": next_num,
            "thread_id": new_thread_id,
            "handoff_path": str(self.handoff_path),
            "pending_baton_path": str(self.pending_baton_path),
            "seed_tokens": seed_tokens,
        }

    def _render_handoff_markdown(
        self,
        *,
        cur_num: int,
        next_num: int,
        now_iso: str,
        sealed_tokens: int,
        active_objectives: str,
        key_facts: str,
        insights_and_traps: str,
        next_steps: str,
        verbatim_last_reply: str,
    ) -> str:
        header_md = (
            f"# Baton Handoff — GEN #{cur_num} -> GEN #{next_num}\n\n"
            f"> **Sealed:** `{now_iso}` · **Sealed Tokens:** `{sealed_tokens:,}`\n"
            f"> **Policy:** Warn at `{self.warn_tokens:,}` · Hard Cliff at `{self.cliff_tokens:,}` · "
            f"Budget `<= {self.max_handoff_bytes // 1024} KB`\n"
        )
        return render_bounded_vessel_handoff(
            header_md=header_md,
            active_objectives=active_objectives,
            key_facts=key_facts,
            insights_and_traps=insights_and_traps,
            next_steps=next_steps,
            verbatim_last_reply=verbatim_last_reply,
            max_bytes=self.max_handoff_bytes,
        )

    def search_conversation_history(self, query: str, *, limit: int = 8) -> List[Dict[str, Any]]:
        """Full-text search across ALL sealed and active generations via sanitized FTS5."""
        fts_expr = sanitize_fts5_query(query or "")
        if not fts_expr:
            return []
        # Default multi-word Vessel history searches to OR recall across terms when no explicit boolean operator was typed
        raw_upper_tokens = (query or "").strip().split()
        if " " in fts_expr and not any(op in ("AND", "OR", "NOT") for op in raw_upper_tokens):
            parts = re.findall(r'"(?:[^"]|"")+"', fts_expr)
            if len(parts) > 1:
                fts_expr = " OR ".join(parts)

        lim = max(1, min(int(limit), 50))
        with self._lock, self._connect() as conn:
            if self._schema_mode == "legacy_generations":
                rows = conn.execute(
                    """
                    SELECT m.id AS message_id, m.generation_number, m.role, m.channel, m.content, m.created_at,
                           bm25(messages_fts) AS rank
                    FROM messages_fts
                    JOIN messages m ON m.id = messages_fts.rowid
                    WHERE messages_fts MATCH ?
                    ORDER BY rank ASC, m.id DESC
                    LIMIT ?
                    """,
                    (fts_expr, lim),
                ).fetchall()
                return [
                    {**dict(r), "content": redact_secrets(str(r["content"] or ""))}
                    for r in rows
                ]

            gen_expr = "COALESCE(m.gen_number, t.gen_number, 1)" if "gen_number" in self._msg_cols else "COALESCE(t.gen_number, 1)"
            chan_expr = "m.channel" if "channel" in self._msg_cols else "'chat'"
            rows = conn.execute(
                f"""
                SELECT m.message_id,
                       m.thread_id,
                       {gen_expr} AS generation_number,
                       m.role,
                       {chan_expr} AS channel,
                       m.content,
                       m.created_at,
                       bm25(messages_fts) AS rank
                FROM messages_fts
                JOIN messages m ON m.message_id = messages_fts.message_id
                LEFT JOIN threads t ON t.thread_id = m.thread_id
                WHERE messages_fts MATCH ?
                ORDER BY rank ASC, m.created_at DESC
                LIMIT ?
                """,
                (fts_expr, lim),
            ).fetchall()
            return [
                {**dict(r), "content": redact_secrets(str(r["content"] or ""))}
                for r in rows
            ]

    def telemetry(self) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            if self._schema_mode == "legacy_generations":
                gens = conn.execute(
                    "SELECT generation_number, status, total_tokens, created_at, sealed_at "
                    "FROM generations ORDER BY generation_number ASC"
                ).fetchall()
                msg_count = conn.execute("SELECT COUNT(*) AS n FROM messages").fetchone()["n"]
                gen_list = [dict(g) for g in gens]
            else:
                sealed_sel = "sealed_at" if "sealed_at" in self._thread_cols else "NULL AS sealed_at"
                gens = conn.execute(
                    f"SELECT thread_id, gen_number AS generation_number, status, tokens_est AS total_tokens, "
                    f"created_at, {sealed_sel} FROM threads ORDER BY gen_number ASC, created_at ASC"
                ).fetchall()
                msg_count = conn.execute("SELECT COUNT(*) AS n FROM messages").fetchone()["n"]
                gen_list = [dict(g) for g in gens]
        return {
            "schema_mode": self._schema_mode,
            "active": self.get_handoff_state().__dict__,
            "generation_count": len(gen_list),
            "message_count": int(msg_count),
            "generations": gen_list,
        }


# ---------------------------------------------------------------------------
# 3. Autopilot Seat Memory (`profile.md`, `memory-wiki/`, Lazy LanceDB Bridge)
# ---------------------------------------------------------------------------


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (name or "").strip().lower()).strip("_")
    return slug or "note"


class VesselMemory:
    """Manages a Vessel seat's persistent `profile.md`, `memory-wiki/`, and optional lazy LanceDB recall."""

    def __init__(
        self,
        seat_dir: Path | str,
        *,
        preserve_group_acl: Optional[bool] = None,
        max_profile_bytes: int = DEFAULT_VESSEL_MAX_PROFILE_BYTES,
        max_wiki_log_entries: int = DEFAULT_VESSEL_MAX_WIKI_LOG_ENTRIES,
        max_wiki_log_bytes: int = DEFAULT_VESSEL_MAX_WIKI_LOG_BYTES,
    ) -> None:
        raw_seat = Path(seat_dir)
        if raw_seat.is_symlink():
            raise PermissionError(f"Symlinked Vessel seat root rejected: {raw_seat}")
        self.seat_dir = raw_seat.resolve()
        self.preserve_group_acl = preserve_group_acl
        self.max_profile_bytes = max(1_024, int(max_profile_bytes))
        self.max_wiki_log_entries = max(1, int(max_wiki_log_entries))
        self.max_wiki_log_bytes = max(1_024, int(max_wiki_log_bytes))
        self.profile_path = self.seat_dir / "profile.md"
        self.wiki_dir = self.seat_dir / "memory-wiki"
        self.pages_dir = self.wiki_dir / "pages"
        self.index_path = self.wiki_dir / "index.md"
        self.log_path = self.wiki_dir / "log.md"
        self.log_archive_path = self.wiki_dir / "log_archive.md"

    def _ensure_within_seat(self, target: Path) -> Path:
        """Reject parent escapes, in-seat symlink components, and resolved escapes out of `seat_dir` (JOSH-045)."""
        target_obj = Path(target)
        lexical_abs = Path(os.path.abspath(target_obj if target_obj.is_absolute() else (self.seat_dir / target_obj)))
        try:
            rel_parts = lexical_abs.relative_to(self.seat_dir).parts
        except ValueError as exc:
            raise PermissionError(f"Path escapes vessel workspace: {target}") from exc

        cur = self.seat_dir
        for part in rel_parts:
            cur = cur / part
            if cur.is_symlink():
                raise PermissionError(f"Symlink rejected inside vessel workspace: {cur}")

        resolved = cur.resolve()
        try:
            resolved.relative_to(self.seat_dir)
        except ValueError as exc:
            raise PermissionError(f"Path escapes vessel workspace: {target}") from exc
        return resolved

    def _read_regular_utf8(self, target: Path) -> str:
        verified = self._ensure_within_seat(target)
        st_mode = os.lstat(verified).st_mode
        if stat.S_ISLNK(st_mode) or not stat.S_ISREG(st_mode):
            raise PermissionError(f"Non-regular file rejected inside vessel workspace: {target}")
        return verified.read_text(encoding="utf-8", errors="ignore")

    def read_profile(self) -> str:
        if self.profile_path.is_symlink():
            raise PermissionError(f"Symlink rejected inside vessel workspace: {self.profile_path}")
        if not self.profile_path.exists():
            return ""
        return redact_secrets(self._read_regular_utf8(self.profile_path))

    def save_profile(
        self,
        *,
        operator_name: str = "",
        operator_email: str = "",
        focus: str = "",
        preferences: str = "",
        exclusions: str = "",
    ) -> Dict[str, Any]:
        self._ensure_within_seat(self.profile_path)
        field_budget = max(180, (self.max_profile_bytes - 320) // 3)
        clean_focus = truncate_on_boundary(redact_secrets(focus.strip()), field_budget, suffix=" ...")
        clean_prefs = truncate_on_boundary(redact_secrets(preferences.strip()), field_budget, suffix=" ...")
        clean_excl = truncate_on_boundary(redact_secrets(exclusions.strip()), field_budget, suffix=" ...")
        lines = [
            "# Operator Profile",
            "",
            f"> **Updated:** `{_utc_stamp()}`",
            "",
            f"- **Operator Name:** {truncate_on_boundary(redact_secrets(operator_name.strip()), 120) or '(not set)'}",
            f"- **Operator Email:** {truncate_on_boundary(redact_secrets(operator_email.strip()), 160) or '(not set)'}",
            f"- **Primary Focus / Domain:** {clean_focus or '(not set)'}",
            f"- **Communication & Style Preferences:** {clean_prefs or '(default concise)'}",
            f"- **Exclusions / Boundaries:** {clean_excl or '(none specified)'}",
            "",
        ]
        rendered_profile = "\n".join(lines)
        if utf8_len(rendered_profile) > self.max_profile_bytes:
            rendered_profile = truncate_on_boundary(rendered_profile, self.max_profile_bytes - 2) + "\n"
        _atomic_write_text(
            self.profile_path,
            rendered_profile,
            preserve_group_acl=self.preserve_group_acl,
        )
        return {"saved": True, "path": str(self.profile_path)}

    def update_memory_wiki(
        self,
        *,
        page_slug: str,
        title: str,
        content: str,
        summary: str = "",
    ) -> Dict[str, Any]:
        slug = _slugify(page_slug)
        self._ensure_within_seat(self.wiki_dir)
        self._ensure_within_seat(self.pages_dir)
        self._ensure_within_seat(self.index_path)
        self._ensure_within_seat(self.log_path)
        self.pages_dir.mkdir(parents=True, exist_ok=True)
        harden_sensitive_path(self.wiki_dir, is_dir=True, preserve_group_acl=self.preserve_group_acl)
        harden_sensitive_path(self.pages_dir, is_dir=True, preserve_group_acl=self.preserve_group_acl)
        page_path = self._ensure_within_seat(self.pages_dir / f"{slug}.md")

        clean_title = redact_secrets(title.strip()) or slug
        clean_content = redact_secrets(content.strip())
        clean_summary = redact_secrets(summary.strip()) or f"Updated page `{slug}.md` ({clean_title})."

        body = f"# {clean_title}\n\n> **Updated:** `{_utc_stamp()}`\n\n{clean_content}\n"
        _atomic_write_text(page_path, body, preserve_group_acl=self.preserve_group_acl)
        self._rebuild_index()

        existing_log = (
            self._read_regular_utf8(self.log_path)
            if (self.log_path.is_symlink() or self.log_path.exists())
            else "# Memory Wiki Consolidation Log\n\n"
        )
        entry = f"- **{_utc_stamp()} — `pages/{slug}.md`:** {clean_summary}\n"
        combined_log = existing_log + entry
        existing_arch = (
            self._read_regular_utf8(self.log_archive_path)
            if (self.log_archive_path.is_symlink() or self.log_archive_path.exists())
            else ""
        )
        active_log, rotated_arch = rotate_wiki_log_markdown(
            combined_log,
            existing_arch,
            max_entries=self.max_wiki_log_entries,
            max_bytes=self.max_wiki_log_bytes,
        )
        if rotated_arch is not None:
            self._ensure_within_seat(self.log_archive_path)
            _atomic_write_text(
                self.log_archive_path,
                rotated_arch,
                preserve_group_acl=self.preserve_group_acl,
            )
        _atomic_write_text(self.log_path, active_log, preserve_group_acl=self.preserve_group_acl)

        return {
            "page": f"pages/{slug}.md",
            "title": clean_title,
            "indexed": True,
        }

    def _rebuild_index(self) -> None:
        self._ensure_within_seat(self.wiki_dir)
        self._ensure_within_seat(self.index_path)
        pages: List[Path] = []
        if self.pages_dir.is_symlink() or self.pages_dir.exists():
            self._ensure_within_seat(self.pages_dir)
            for cand in sorted(self.pages_dir.iterdir()):
                if cand.name.endswith(".md"):
                    self._ensure_within_seat(cand)
                    pages.append(cand)
        lines = [
            "# Memory Wiki Index",
            "",
            f"> **Auto-maintained by J.O.S.H.U.A. Vessel** · Pages: `{len(pages)}`",
            "",
        ]
        if not pages:
            lines.append("- *(No durable pages yet — knowledge will compound here automatically.)*")
        else:
            for p in pages:
                first_heading = p.stem
                for raw_line in self._read_regular_utf8(p).splitlines():
                    if raw_line.startswith("# "):
                        first_heading = raw_line[2:].strip()
                        break
                lines.append(f"- [{first_heading}](pages/{p.name})")
        lines.append("")
        _atomic_write_text(self.index_path, "\n".join(lines), preserve_group_acl=self.preserve_group_acl)

    def search_memory_wiki(
        self,
        query: str,
        *,
        limit: int = 6,
        use_lancedb: bool = False,
    ) -> List[Dict[str, Any]]:
        """Lexical search over `memory-wiki/` with optional lazy read-only LanceDB enrichment."""
        lim = max(1, min(int(limit), 20))
        results: List[Dict[str, Any]] = []
        seen_paths: set[str] = set()

        if use_lancedb:
            for lance_cand in (
                self.seat_dir / "joshua_os" / "memory_lance",
                self.seat_dir / "memory_lance",
            ):
                if lance_cand.is_dir() and not lance_cand.is_symlink():
                    try:
                        import retriever

                        hits = retriever.perform_search_internal(
                            query,
                            top_k=lim,
                            db_path=str(lance_cand),
                            lexical_only=True,
                            include_sessions=False,
                        )
                        for h in hits:
                            src = str(h.get("source") or "")
                            if not src:
                                try:
                                    meta_obj = json.loads(str(h.get("metadata") or "{}"))
                                    if isinstance(meta_obj, dict):
                                        src = str(meta_obj.get("source") or "")
                                except Exception:
                                    src = ""
                            if not src:
                                src = str(h.get("session_id") or "memory_lance")
                            seen_paths.add(src)
                            results.append(
                                {
                                    "path": src,
                                    "score": round(float(h.get("score") or 0.0), 4),
                                    "excerpt": redact_secrets(str(h.get("content") or ""))[:1200],
                                    "backend": "lancedb",
                                }
                            )
                    except Exception:
                        pass
                    break

        if self.wiki_dir.is_symlink():
            raise PermissionError(f"Symlink rejected inside vessel workspace: {self.wiki_dir}")

        tokens = list(dict.fromkeys(t.lower() for t in re.findall(r"[a-zA-Z0-9_]+", query or "") if len(t) >= 2))
        if tokens and self.wiki_dir.exists():
            self._ensure_within_seat(self.wiki_dir)
            scored: List[tuple[int, int, int, Path, str]] = []
            for root_str, dirs, files in os.walk(self.wiki_dir, topdown=True, followlinks=False):
                dirs.sort()
                files.sort()
                root_p = Path(root_str)
                for dname in dirs:
                    self._ensure_within_seat(root_p / dname)
                for fname in files:
                    if not fname.endswith(".md"):
                        continue
                    md = root_p / fname
                    text = self._read_regular_utf8(md)
                    low = text.lower()
                    distinct = sum(1 for tok in tokens if tok in low)
                    score = sum(low.count(tok) for tok in tokens)
                    if score > 0:
                        is_page = 1 if md.name not in ("index.md", "log.md") else 0
                        scored.append((distinct, is_page, score, md, text))

            scored.sort(key=lambda item: (-item[0], -item[1], -item[2], str(item[3])))
            for _distinct, _is_page, score, path, text in scored:
                if len(results) >= lim:
                    break
                rel = str(path.relative_to(self.seat_dir)).replace("\\", "/")
                if rel in seen_paths:
                    continue
                results.append(
                    {
                        "path": rel,
                        "score": score,
                        "excerpt": redact_secrets(text)[:1200],
                    }
                )
        return results[:lim]

    def list_pages(self) -> List[str]:
        if self.pages_dir.is_symlink():
            raise PermissionError(f"Symlink rejected inside vessel workspace: {self.pages_dir}")
        if not self.pages_dir.exists():
            return []
        self._ensure_within_seat(self.pages_dir)
        out: List[str] = []
        for p in sorted(self.pages_dir.iterdir()):
            if p.name.endswith(".md"):
                self._ensure_within_seat(p)
                out.append(p.name)
        return out


# ---------------------------------------------------------------------------
# 4. Pluggable Toolpacks, Two-Tier Autonomy & Inbound Email Firewall
# ---------------------------------------------------------------------------


@dataclass
class ToolSpec:
    """Declarative specification for a Vessel tool."""

    name: str
    description: str
    handler: Callable[..., Any]
    tier: str = TIER1_AUTONOMOUS
    inbound_email_allowed: bool = False
    parameters: Optional[Dict[str, Any]] = None


class Toolpack:
    """Base class for pluggable domain toolpacks (Concierge, Analyst, Personal, etc.)."""

    name: str = "base"

    def tools(self) -> Iterable[ToolSpec]:
        return ()


class CoreMemoryToolpack(Toolpack):
    """Built-in autopilot memory & baton-handoff toolpack shared by every Vessel."""

    name = "core_memory"

    def __init__(self, memory: VesselMemory, baton: BatonRelayStore) -> None:
        self.memory = memory
        self.baton = baton

    def tools(self) -> List[ToolSpec]:
        return [
            ToolSpec(
                name="read_profile",
                description="Read the seat operator's profile.md preferences.",
                handler=lambda: {"profile": self.memory.read_profile()},
                tier=TIER1_AUTONOMOUS,
                inbound_email_allowed=True,
            ),
            ToolSpec(
                name="save_profile",
                description="Persist operator name, email, focus, preferences, and exclusions to profile.md.",
                handler=self.memory.save_profile,
                tier=TIER1_AUTONOMOUS,
                inbound_email_allowed=False,
            ),
            ToolSpec(
                name="search_memory_wiki",
                description="Search durable knowledge pages in memory-wiki/.",
                handler=self.memory.search_memory_wiki,
                tier=TIER1_AUTONOMOUS,
                inbound_email_allowed=True,
            ),
            ToolSpec(
                name="update_memory_wiki",
                description="Write or update a durable knowledge page in memory-wiki/pages/ and refresh index + log.",
                handler=self.memory.update_memory_wiki,
                tier=TIER1_AUTONOMOUS,
                inbound_email_allowed=False,
            ),
            ToolSpec(
                name="search_conversation_history",
                description="Full-text search across all sealed and active Baton-Relay generations (GEN 1..N).",
                handler=self.baton.search_conversation_history,
                tier=TIER1_AUTONOMOUS,
                inbound_email_allowed=True,
            ),
            ToolSpec(
                name="prepare_baton_handoff",
                description="Seal the active generation, write HANDOFF.md, and roll cleanly into GEN #(N+1).",
                handler=self.baton.prepare_baton_handoff,
                tier=TIER1_AUTONOMOUS,
                inbound_email_allowed=False,
            ),
        ]


class ToolRegistry:
    """Executes Vessel tools while enforcing Two-Tier Autonomy and Inbound Email Firewall rules."""

    def __init__(
        self,
        *,
        enforce_two_tier: bool = True,
        allowed_command_senders: Optional[Sequence[str]] = None,
        inbound_email_max_hops: int = 1,
    ) -> None:
        self.enforce_two_tier = enforce_two_tier
        self.allowed_command_senders: List[str] = [
            s.strip().lower() for s in (allowed_command_senders or ()) if s and s.strip()
        ]
        self.inbound_email_max_hops = max(1, int(inbound_email_max_hops))
        self._tools: Dict[str, ToolSpec] = {}
        self._toolpacks: List[str] = []

    def register_toolpack(self, pack: Toolpack) -> None:
        self._toolpacks.append(pack.name)
        for spec in pack.tools():
            self._tools[spec.name] = spec

    def register_tool(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def list_tools(self, *, channel: str = "chat") -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for spec in self._tools.values():
            if channel == "inbound_email" and not spec.inbound_email_allowed:
                continue
            out.append(
                {
                    "name": spec.name,
                    "description": spec.description,
                    "tier": spec.tier,
                    "inbound_email_allowed": spec.inbound_email_allowed,
                }
            )
        return out

    def invoke(
        self,
        name: str,
        *,
        channel: str = "chat",
        operator_approved: bool = False,
        sender: str = "",
        hop_count: int = 0,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        spec = self._tools.get(name)
        if spec is None:
            return {"ok": False, "error": f"Unknown tool: {name}"}

        if channel == "inbound_email":
            if int(hop_count) >= self.inbound_email_max_hops:
                return {
                    "ok": False,
                    "blocked": True,
                    "reason": "inbound_email_max_hops",
                    "error": f"Inbound email hop_count ({hop_count}) reached max_hops ({self.inbound_email_max_hops}).",
                }
            if self.allowed_command_senders and (sender or "").strip().lower() not in self.allowed_command_senders:
                return {
                    "ok": False,
                    "blocked": True,
                    "reason": "inbound_email_sender_not_allowed",
                    "error": f"Sender '{sender}' is not in allowed_command_senders.",
                }
            if not spec.inbound_email_allowed:
                return {
                    "ok": False,
                    "blocked": True,
                    "reason": "inbound_email_firewall",
                    "error": f"Tool '{name}' is blocked on the inbound_email channel.",
                }

        if self.enforce_two_tier and spec.tier == TIER2_APPROVAL and not operator_approved:
            return {
                "ok": False,
                "requires_approval": True,
                "tier": TIER2_APPROVAL,
                "tool": name,
                "proposed_args": kwargs,
                "message": f"Action '{name}' requires explicit human approval (Tier 2).",
            }

        result = spec.handler(**kwargs)
        return {"ok": True, "tool": name, "result": result}


# ---------------------------------------------------------------------------
# 5. Seat Scaffolder & `aim-vessel` CLI
# ---------------------------------------------------------------------------


DEVELOPER_ONLY_MANUALS = (
    "GITOPS_DEPLOYMENT.md",
    "PROJECTS_KANBAN.md",
    "FLEET_ORCHESTRATION.md",
    "GAMEPLAN_SOP.md",
    "AIM_CLI_TOOLS.md",
    "COGNITIVE_ARCHITECTURE.md",
    "HANDOFF_PROTOCOL.md",
    "PERSISTENT_WIKI.md",
    "HEADLESS_BOOTSTRAP_PROTOCOL.md",
    "TESTING_AND_VALIDATION.md",
    "SCRIPT_MAP.md",
)

VESSEL_DOCS_README_MD = """# J.O.S.H.U.A. Vessel Mode Manuals (`joshua_os/joshua_os_docs/`)

This seat runs **J.O.S.H.U.A. Vessel Mode (`--mode vessel`, `v1.11.1`)** — the self-managing Autopilot edition of J.O.S.H.U.A. Developer GitOps manuals (branch worktrees, Kanban boards, pull-request promotion, and remote Git push workflows) are intentionally excluded from this seat so your assistant receives only accurate Autopilot instructions.

## Re-Indexing Seat Knowledge
Whenever you add or edit Markdown files in `memory-wiki/`, `AGENTS.md`, `VESSEL.md`, or `docs/VESSEL_OS.md` on the host, refresh the local LanceDB hybrid index:

```bash
./aim index          # Windows PowerShell: .\\aim.ps1 index
```

## Active Vessel Manuals
- **`VESSEL_OS.md`**: Primary Autopilot Agent & Seat Handbook — seat file map, SQLite WAL (`conversations.db` `300k/500k` Baton-Relay) + lazy-loaded LanceDB (`memory_lance`) dual-memory architecture, `CoreMemoryToolpack` tools (`read_profile`, `save_profile`, `search_memory_wiki`, `update_memory_wiki`, `search_conversation_history`, `prepare_baton_handoff`), allowed Vessel CLI commands, `./aim seat-backup`, Two-Tier Autonomy, and Inbound Email Firewall.
- **`HYBRID_SEARCH.md`**: Tantivy BM25 query optimization, 768-dim hybrid Reciprocal Rank Fusion (RRF), N-1/N+1 context expansion, and `search_lancedb` / `recall_memory` MCP retrieval.
- **`LANCEDB_INGESTION_PROTOCOL.md`**: Paragraph-boundary chunking, SHA-256 cached incremental vector preservation, cross-platform `.lance.lock` safety, and reader-safe compaction.
- **`DATAJACK_SWARM.md`**: Mounting (`./aim jack-in`), listing, and unmounting (`./aim unplug`) portable Apache Arrow `.parquet` knowledge cartridges.
- **`BLACKBOX_VAULT.md`**: At-rest Fernet (`AES-128-CBC + HMAC-SHA256`) transcript encryption and key verification reference.
- **`AGENTS_AMENDMENT_PROTOCOL.md`**: Keeping `memory_lance` synchronized after editing `AGENTS.md` or `memory-wiki/`.
"""

VESSEL_BOOTSTRAP_MD = """# 🧠 J.O.S.H.U.A. Vessel Seat Personalization Guide

You are operating inside a **J.O.S.H.U.A. Vessel Mode (`--mode vessel`)** Autopilot seat. Consult **`docs/VESSEL_OS.md`** for your complete seat contract and built-in tools.

## 1. TURN-1 OPERATOR PERSONALIZATION
If `profile.md` or `AGENTS.md` does not yet contain the Operator's name, focus, or communication preferences:
1. Greet the Operator warmly in plain conversational English (zero developer or Git jargon).
2. Ask briefly for their name, primary goals/focus for this seat, and any communication preferences or boundaries.
3. Persist their answers immediately via **`save_profile`** (which atomically updates `profile.md` with secret redaction and hardened file permissions), and if placeholders remain in `AGENTS.md`, update `## 1` in `AGENTS.md` surgically without removing your Vessel guardrails.

## 2. AUTOPILOT CONTINUITY (NO DEVELOPER GITOPS)
- Maintain durable facts automatically in `memory-wiki/` via **`update_memory_wiki`** and search via **`search_memory_wiki`** or **`search_lancedb`** MCP.
- Let `conversations.db` track turns automatically; when token usage reaches the **300,000-token** `WARN` threshold (before the **500,000-token** `CLIFF`), finish answering completely and call **`prepare_baton_handoff`** to roll cleanly into the next generation.
- Never run developer GitOps commands (`fix`, `promote`, `push`, `projects`) or `git push`.
"""


def prune_developer_docs_for_vessel_seat(
    os_dir: Path | str,
    *,
    seat_dir: Optional[Path | str] = None,
) -> List[str]:
    """Remove developer-only GitOps manuals from a Vessel seat, write `VESSEL_OS.md`, and install Vessel-clean `README.md` + `BOOTSTRAP.md` (#210, #213)."""
    os_root = Path(os_dir)
    if os_root.is_dir():
        try:
            from mode_switcher import stash_developer_docs_vault

            stash_developer_docs_vault(os_root)
        except Exception:
            pass
    docs_dir = os_root / "joshua_os_docs"
    removed: List[str] = []
    vessel_os_text = ""
    try:
        vessel_os_text = _load_vessel_template("personal", "VESSEL_OS.md")
    except Exception:
        vessel_os_text = ""

    if docs_dir.is_dir():
        for fname in DEVELOPER_ONLY_MANUALS:
            target = docs_dir / fname
            if target.is_file():
                try:
                    target.unlink()
                    removed.append(fname)
                except OSError:
                    pass
        try:
            if vessel_os_text:
                _atomic_write_text(docs_dir / "VESSEL_OS.md", vessel_os_text, harden=False)
            _atomic_write_text(docs_dir / "README.md", VESSEL_DOCS_README_MD, harden=False)
        except Exception:
            pass

    if os_root.is_dir():
        try:
            _atomic_write_text(os_root / "BOOTSTRAP.md", VESSEL_BOOTSTRAP_MD, harden=False)
        except Exception:
            pass

    resolved_seat = Path(seat_dir) if seat_dir is not None else os_root.parent
    if vessel_os_text and resolved_seat.is_dir() and not resolved_seat.is_symlink():
        seat_docs = resolved_seat / "docs"
        if (resolved_seat / "config" / "vessel.json").is_file() or seat_dir is not None:
            try:
                seat_docs.mkdir(parents=True, exist_ok=True)
                if not (seat_docs / "VESSEL_OS.md").is_symlink():
                    _atomic_write_text(seat_docs / "VESSEL_OS.md", vessel_os_text, harden=False)
            except Exception:
                pass
    return removed


def _chunk_markdown_for_seed(text: str, max_chars: int = 1400) -> List[str]:
    """Lightweight stdlib paragraph chunker for lexical Vessel LanceDB seeding without heavy imports."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", (text or "").strip()) if p.strip()]
    if not paras:
        return []
    chunks: List[str] = []
    buf: List[str] = []
    cur_len = 0
    for para in paras:
        if buf and cur_len + len(para) + 2 > max_chars:
            chunks.append("\n\n".join(buf))
            buf = [para]
            cur_len = len(para)
        else:
            buf.append(para)
            cur_len += len(para) + (2 if buf else 0)
    if buf:
        chunks.append("\n\n".join(buf))
    return chunks


def sync_vessel_seat_lance_index(
    seat_dir: Path | str,
    os_dir: Path | str,
    *,
    replace_seed: bool = True,
) -> Dict[str, Any]:
    """Purge pruned developer GitOps manual rows from `<os_dir>/memory_lance` and seed `VESSEL_OS.md`/`VESSEL.md`/`AGENTS.md` (JOSH-047)."""
    import hashlib

    seat = Path(seat_dir).resolve()
    os_root = Path(os_dir).resolve()
    lance_dir = os_root / "memory_lance"
    if not lance_dir.is_dir() or importlib.util.find_spec("lancedb") is None:
        return {"synced": False, "reason": "no_lancedb"}

    dev_sids = frozenset(f"foundation-joshua_os/joshua_os_docs/{m}" for m in DEVELOPER_ONLY_MANUALS)
    try:
        from lance_backend import VectorBackend

        vb = VectorBackend(path=str(lance_dir))
        existing_rows = vb._projected_rows(vb.get_table(), ("fragment_id", "session_id"))
        existing_sids = {str(r.get("session_id") or "") for r in existing_rows}

        os_owned_sids = {
            "foundation-joshua_os/joshua_os_docs/VESSEL_OS.md",
            "foundation-joshua_os/joshua_os_docs/README.md",
        }
        targets: List[tuple[str, str, Path]] = [
            ("foundation-AGENTS.md", "AGENTS.md", seat / "AGENTS.md"),
            ("foundation-VESSEL.md", "VESSEL.md", seat / "VESSEL.md"),
            (
                "foundation-joshua_os/joshua_os_docs/VESSEL_OS.md",
                "joshua_os/joshua_os_docs/VESSEL_OS.md",
                os_root / "joshua_os_docs" / "VESSEL_OS.md",
            ),
            (
                "foundation-joshua_os/joshua_os_docs/README.md",
                "joshua_os/joshua_os_docs/README.md",
                os_root / "joshua_os_docs" / "README.md",
            ),
        ]
        fragments: List[Dict[str, Any]] = []
        incoming_sids: set[str] = set()
        now_iso = _utc_now_iso()
        for sid, rel_label, fpath in targets:
            if not replace_seed and sid not in os_owned_sids:
                if sid in existing_sids and sid != "foundation-AGENTS.md":
                    continue
                if sid == "foundation-AGENTS.md" and "foundation-joshua_os/joshua_os_docs/VESSEL_OS.md" in existing_sids:
                    continue
            if not fpath.is_file() or fpath.is_symlink():
                continue
            incoming_sids.add(sid)
            raw_text = fpath.read_text(encoding="utf-8", errors="ignore")
            chunks = _chunk_markdown_for_seed(raw_text)
            total = len(chunks)
            for idx, chunk in enumerate(chunks, 1):
                sha = hashlib.sha256(chunk.encode("utf-8")).hexdigest()
                meta = {
                    "source": rel_label,
                    "chunk": idx,
                    "total_chunks": total,
                    "sha256": sha,
                    "lexical_only": True,
                    "embed_model": "lexical:seed",
                    "embed_dim": 768,
                }
                fragments.append(
                    {
                        "session_id": sid,
                        "type": "foundation_knowledge",
                        "content": f"[Source: {rel_label} | Part {idx}/{total}]\n{chunk}",
                        "timestamp": now_iso,
                        "metadata": json.dumps(meta),
                        "source_db": "foundation_docs",
                        "vector": [0.0] * 768,
                    }
                )

        needs_purge = bool(existing_sids & dev_sids)
        if not fragments and not needs_purge:
            return {"synced": True, "upserted": 0, "purged_dev_manuals": False}

        vb.upsert_fragments(
            fragments,
            purge_predicate=lambda row, _incoming: (
                str(row.get("session_id") or "") in dev_sids
                or str(row.get("session_id") or "") in incoming_sids
            ),
            compact_immediate=False,
        )
        lock_file = lance_dir / ".lance.lock"
        if lock_file.is_file():
            try:
                lock_file.unlink()
            except OSError:
                pass
        return {"synced": True, "upserted": len(fragments), "purged_dev_manuals": needs_purge}
    except Exception as exc:
        return {"synced": False, "error": str(exc)}


def _load_vessel_template(template: str, kind: str) -> str:
    """Load bundled `templates/vessel_<template>_<kind>.md` or `templates/VESSEL_OS.md`."""
    tpl_dir = Path(_HERE) / "templates"
    if kind == "VESSEL_OS.md":
        p = tpl_dir / "VESSEL_OS.md"
        if p.is_file():
            return p.read_text(encoding="utf-8")
        raise FileNotFoundError("Missing bundled templates/VESSEL_OS.md")

    candidate = tpl_dir / f"vessel_{template}_{kind}"
    if candidate.is_file():
        return candidate.read_text(encoding="utf-8")
    fallback = tpl_dir / f"vessel_personal_{kind}"
    if fallback.is_file():
        return fallback.read_text(encoding="utf-8")
    raise FileNotFoundError(f"Missing bundled vessel template {kind} for '{template}'")


def scaffold_seat(
    target_dir: Path | str,
    *,
    vessel_name: str = "J.O.S.H.U.A. Vessel",
    template: str = "personal",
    operator_name: str = "",
    operator_email: str = "",
    local_git_ledger: bool = True,
    preserve_group_acl: Optional[bool] = None,
    overwrite_untouched_developer_files: bool = False,
) -> Dict[str, Any]:
    """Creates a clean, standardized J.O.S.H.U.A. Vessel seat directory."""
    if template not in VALID_TEMPLATES:
        raise ValueError(f"Unknown template '{template}'. Choose from: {', '.join(VALID_TEMPLATES)}")

    seat = Path(target_dir).resolve()
    seat.mkdir(parents=True, exist_ok=True)

    for sub in ("config", "data", "exports", "docs", "memory-wiki/pages"):
        (seat / sub).mkdir(parents=True, exist_ok=True)

    replacements = {
        "{{VESSEL_NAME}}": vessel_name,
        "{{OPERATOR_NAME}}": operator_name or "[ASK OPERATOR FOR THEIR NAME ON TURN 1 AND SAVE VIA save_profile]",
        "{{OPERATOR_EMAIL}}": operator_email or "[ASK OPERATOR FOR THEIR EMAIL ON TURN 1 AND SAVE VIA save_profile]",
    }

    if overwrite_untouched_developer_files:
        default_dev_agents_path = Path(_HERE) / "templates" / "default_AGENTS.md"
        seat_agents = seat / "AGENTS.md"
        if seat_agents.is_file() and not seat_agents.is_symlink() and default_dev_agents_path.is_file():
            try:
                cur_agents = seat_agents.read_text(encoding="utf-8", errors="ignore").strip()
                def_agents = default_dev_agents_path.read_text(encoding="utf-8", errors="ignore").strip()
                if cur_agents == def_agents:
                    seat_agents.unlink()
            except OSError:
                pass
        seat_tools = seat / "TOOLS.md"
        if seat_tools.is_file() and not seat_tools.is_symlink():
            try:
                cur_tools = seat_tools.read_text(encoding="utf-8", errors="ignore")
                if cur_tools.startswith("# J.O.S.H.U.A. Modular Tool Registry") and "aim fix <id>" in cur_tools:
                    seat_tools.unlink()
            except OSError:
                pass

    for fname in ("AGENTS.md", "VESSEL.md"):
        dest = seat / fname
        if not dest.exists():
            content = _load_vessel_template(template, fname)
            for k, v in replacements.items():
                content = content.replace(k, v)
            _atomic_write_text(dest, content, preserve_group_acl=preserve_group_acl, harden=False)

    vessel_os_dest = seat / "docs" / "VESSEL_OS.md"
    if not vessel_os_dest.exists():
        _atomic_write_text(
            vessel_os_dest,
            _load_vessel_template(template, "VESSEL_OS.md"),
            preserve_group_acl=preserve_group_acl,
            harden=False,
        )

    cfg = VesselConfig(
        mode="vessel",
        vessel_name=vessel_name,
        template=template,
        operator_name=operator_name,
        operator_email=operator_email,
        preserve_group_acl=preserve_group_acl,
        allowed_command_senders=[operator_email] if operator_email else [],
    )
    cfg_path = seat / "config" / "vessel.json"
    if not cfg_path.exists():
        cfg.save(cfg_path)

    mem = VesselMemory(seat, preserve_group_acl=preserve_group_acl)
    if not mem.profile_path.exists():
        mem.save_profile(
            operator_name=operator_name,
            operator_email=operator_email,
            focus=f"{template} assistant seat",
        )
    if not mem.index_path.exists():
        mem._rebuild_index()
    if not mem.log_path.exists():
        _atomic_write_text(
            mem.log_path,
            "# Memory Wiki Consolidation Log\n\n",
            preserve_group_acl=preserve_group_acl,
        )

    baton = BatonRelayStore(
        seat / "conversations.db",
        handoff_path=seat / "HANDOFF.md",
        context_window=cfg.model_context_window,
        warn_tokens=cfg.handoff_warn_tokens,
        cliff_tokens=cfg.handoff_cliff_tokens,
        operator_id=operator_name or "local",
        seat_email=operator_email,
        preserve_group_acl=preserve_group_acl,
    )
    if not baton.handoff_path.exists():
        _atomic_write_text(
            baton.handoff_path,
            f"# {vessel_name} — Active Working Memory (`HANDOFF.md`)\n\n"
            "> Auto-maintained by J.O.S.H.U.A. Vessel Mode (300k graceful warn / 500k hard cliff).\n\n"
            "## Active Objectives\n- Seat initialized and ready for first conversation.\n",
            preserve_group_acl=preserve_group_acl,
        )

    gitignore = seat / ".gitignore"
    if not gitignore.exists():
        _atomic_write_text(
            gitignore,
            ".env\n*.tmp\n*.secret\n__pycache__/\njoshua_os/\naim\naim.ps1\naim.cmd\n"
            "memory_lance/\ndata/sbox_home/\ndata/backups/\nconversations.db\nconversations.db-wal\n"
            "conversations.db-shm\n.pending_baton_handoff.json\n",
            preserve_group_acl=preserve_group_acl,
            harden=False,
        )

    git_initialized = False
    if local_git_ledger and not (seat / ".git").exists():
        try:
            subprocess.run(["git", "init", "-b", "main", "-q"], cwd=str(seat), check=True, timeout=30)
            hook_path = seat / ".git" / "hooks" / "pre-push"
            hook_path.parent.mkdir(parents=True, exist_ok=True)
            hook_path.write_text(LOCAL_ONLY_PRE_PUSH_HOOK, encoding="utf-8")
            if os.name != "nt":
                hook_path.chmod(0o755)
            git_initialized = True
        except Exception:
            git_initialized = False

    return {
        "seat_dir": str(seat),
        "mode": "vessel",
        "template": template,
        "vessel_name": vessel_name,
        "git_local_only": git_initialized,
        "schema_mode": baton.schema_mode,
        "active_generation": baton.get_active_generation()["generation_number"],
    }


def _cmd_init(args: argparse.Namespace) -> int:
    result = scaffold_seat(
        args.path,
        vessel_name=args.name,
        template=args.template,
        operator_name=args.operator_name,
        operator_email=args.operator_email,
        local_git_ledger=not args.no_git,
    )
    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        print(f"Scaffolded J.O.S.H.U.A. Vessel seat ({result['template']}) at {result['seat_dir']}")
        print(f"  Active Generation: GEN #{result['active_generation']} ({result['schema_mode']})")
        print(f"  Local-only Git ledger: {result['git_local_only']}")
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    raw_path = getattr(args, "path", None) or getattr(args, "default_seat", None) or "."
    seat = Path(raw_path).resolve()
    cfg = VesselConfig.load(seat / "config" / "vessel.json")
    baton = BatonRelayStore(
        seat / "conversations.db",
        handoff_path=seat / "HANDOFF.md",
        context_window=cfg.model_context_window,
        warn_tokens=cfg.handoff_warn_tokens,
        cliff_tokens=cfg.handoff_cliff_tokens,
        max_handoff_bytes=cfg.max_handoff_bytes,
        preserve_group_acl=cfg.preserve_group_acl,
    )
    mem = VesselMemory(
        seat,
        preserve_group_acl=cfg.preserve_group_acl,
        max_profile_bytes=cfg.max_profile_bytes,
        max_wiki_log_entries=cfg.max_wiki_log_entries,
    )
    ctx_budget = inspect_context_budgets(seat, mode="vessel", max_handoff_bytes=cfg.max_handoff_bytes)
    payload = {
        "vessel_version": get_vessel_version(),
        "seat_dir": str(seat),
        "vessel_name": cfg.vessel_name,
        "template": cfg.template,
        "schema_mode": baton.schema_mode,
        "handoff": baton.get_handoff_state().__dict__,
        "wiki_pages": mem.list_pages(),
        "has_profile": mem.profile_path.is_file(),
        "has_handoff_md": baton.handoff_path.is_file(),
        "context_budget": ctx_budget,
    }
    if args.as_json:
        print(json.dumps(payload, indent=2))
    else:
        h = payload["handoff"]
        print(f"Vessel: {cfg.vessel_name} ({cfg.template}) — {seat}")
        print(
            f"Stream: GEN #{h['generation_number']} | {h['total_tokens']:,} tokens "
            f"(warn {h['warn_tokens']:,} / cliff {h['cliff_tokens']:,}) | status={h['status']}"
        )
        print(
            f"Memory: profile.md={'OK' if payload['has_profile'] else 'MISSING'} | "
            f"wiki pages={len(payload['wiki_pages'])} | "
            f"prompt budget={'OK' if ctx_budget['within_budget'] else 'OVER (' + ', '.join(ctx_budget['over_budget_files']) + ')'}"
        )
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    raw_path = getattr(args, "path", None) or getattr(args, "default_seat", None) or "."
    seat = Path(raw_path).resolve()
    cfg = VesselConfig.load(seat / "config" / "vessel.json")
    required = [
        "AGENTS.md",
        "VESSEL.md",
        "profile.md",
        "HANDOFF.md",
        "config/vessel.json",
        "memory-wiki/index.md",
        "memory-wiki/log.md",
        "conversations.db",
    ]
    missing = [rel for rel in required if not (seat / rel).exists()]
    ctx_budget = inspect_context_budgets(seat, mode="vessel", max_handoff_bytes=cfg.max_handoff_bytes)
    checks = {
        "seat_dir": str(seat),
        "missing_files": missing,
        "bwrap_available": shutil.which("bwrap") is not None,
        "lancedb_installed": importlib.util.find_spec("lancedb") is not None,
        "context_budget": ctx_budget,
        "ok": len(missing) == 0,
    }
    if args.as_json:
        print(json.dumps(checks, indent=2))
    else:
        print(f"--- J.O.S.H.U.A. VESSEL DOCTOR (v{get_vessel_version()}) ---")
        print(f"Seat: {seat}")
        print(
            f"[{'OK' if not missing else 'FAIL'}] Seat contract files"
            + (f" (missing: {', '.join(missing)})" if missing else "")
        )
        if ctx_budget["within_budget"]:
            print(f"[OK] Seat prompt & handoff budgets ({ctx_budget['total_prompt_bytes']:,} bytes)")
        else:
            print(
                f"[WARN] Seat context budget exceeded ({', '.join(ctx_budget['over_budget_files'])}) — "
                "run './aim vessel compact'"
            )
        print(f"[{'OK' if checks['bwrap_available'] else 'INFO'}] Linux bwrap sandbox available: {checks['bwrap_available']}")
        print(f"[{'OK' if checks['lancedb_installed'] else 'INFO'}] LanceDB RAG engine installed: {checks['lancedb_installed']}")
    return 0 if checks["ok"] else 1


def _cmd_compact(args: argparse.Namespace) -> int:
    raw_path = getattr(args, "path", None) or getattr(args, "default_seat", None) or "."
    seat = Path(raw_path).resolve()
    cfg = VesselConfig.load(seat / "config" / "vessel.json")
    max_h_bytes = int(args.max_kb * 1024) if getattr(args, "max_kb", None) else cfg.max_handoff_bytes
    report = compact_vessel_seat_files(
        seat,
        max_handoff_bytes=max_h_bytes,
        max_profile_bytes=cfg.max_profile_bytes,
        max_wiki_log_entries=cfg.max_wiki_log_entries,
        dry_run=bool(getattr(args, "dry_run", False)),
        preserve_group_acl=cfg.preserve_group_acl,
    )
    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        if not report["actions"]:
            print(f"[OK] All Vessel seat files are already within budget ({seat}).")
        else:
            for act in report["actions"]:
                print(
                    f"[COMPACTED] {act['file']}: {act['before_bytes']:,} -> {act['after_bytes']:,} bytes"
                    + (f" (snapshot: {act.get('snapshot_path')})" if act.get("snapshot_path") else "")
                )
    return 0 if report["within_budget"] else 1


def _cmd_search(args: argparse.Namespace) -> int:
    opt_query = getattr(args, "optional_query", None)
    if opt_query is not None:
        seat = Path(args.target_or_query).resolve()
        query_text = opt_query
    else:
        seat = Path(getattr(args, "default_seat", None) or ".").resolve()
        query_text = args.target_or_query

    cfg = VesselConfig.load(seat / "config" / "vessel.json")
    mem = VesselMemory(seat, preserve_group_acl=cfg.preserve_group_acl)
    baton = BatonRelayStore(
        seat / "conversations.db",
        handoff_path=seat / "HANDOFF.md",
        context_window=cfg.model_context_window,
        warn_tokens=cfg.handoff_warn_tokens,
        cliff_tokens=cfg.handoff_cliff_tokens,
        preserve_group_acl=cfg.preserve_group_acl,
    )
    payload = {
        "query": query_text,
        "wiki_hits": mem.search_memory_wiki(query_text, limit=args.limit, use_lancedb=bool(args.lancedb)),
        "conversation_hits": baton.search_conversation_history(query_text, limit=args.limit),
    }
    if args.as_json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"Search: {query_text!r}")
        print(f"  Wiki hits: {len(payload['wiki_hits'])}")
        for h in payload["wiki_hits"]:
            print(f"    - {h['path']} (score={h['score']})")
        print(f"  Conversation hits: {len(payload['conversation_hits'])}")
        for h in payload["conversation_hits"]:
            print(f"    - GEN #{h['generation_number']} [{h['role']}]: {h['content'][:100]}")
    return 0


def configure_vessel_subparsers(sub: Any, *, default_seat: Optional[str] = None) -> None:
    p_init = sub.add_parser("init", help="Scaffold a new J.O.S.H.U.A. Vessel seat workspace.")
    p_init.add_argument("path", help="Target directory for the new seat.")
    p_init.add_argument("--name", default="J.O.S.H.U.A. Vessel", help="Friendly assistant persona name.")
    p_init.add_argument("--template", choices=VALID_TEMPLATES, default="personal")
    p_init.add_argument("--operator-name", default="")
    p_init.add_argument("--operator-email", default="")
    p_init.add_argument("--no-git", action="store_true", help="Skip initializing a local-only git ledger.")
    p_init.add_argument("--json", action="store_true", dest="as_json")
    p_init.set_defaults(func=_cmd_init, default_seat=default_seat)

    p_status = sub.add_parser("status", help="Inspect Baton-Relay generation, token budget, and memory health.")
    p_status.add_argument("path", nargs="?", default=None)
    p_status.add_argument("--json", action="store_true", dest="as_json")
    p_status.set_defaults(func=_cmd_status, default_seat=default_seat)

    p_doc = sub.add_parser("doctor", help="Validate Vessel seat files and optional sandbox/RAG dependencies.")
    p_doc.add_argument("path", nargs="?", default=None)
    p_doc.add_argument("--json", action="store_true", dest="as_json")
    p_doc.set_defaults(func=_cmd_doctor, default_seat=default_seat)

    p_search = sub.add_parser("search", help="Search memory-wiki/ and conversations.db FTS5 across all generations.")
    p_search.add_argument("target_or_query", help="Seat path (with 2 args) or search query (with 1 arg)")
    p_search.add_argument("optional_query", nargs="?", default=None, help="Search query when seat path is given")
    p_search.add_argument("--limit", type=int, default=6)
    p_search.add_argument("--lancedb", action="store_true", help="Lazily enrich wiki hits with local LanceDB index if present.")
    p_search.add_argument("--json", action="store_true", dest="as_json")
    p_search.set_defaults(func=_cmd_search, default_seat=default_seat)

    p_cmp = sub.add_parser("compact", help="Vault verbatim snapshots and trim oversized Vessel seat prompt/handoff files (#214).")
    p_cmp.add_argument("path", nargs="?", default=None)
    p_cmp.add_argument("--max-kb", type=int, default=None, help="Override HANDOFF.md budget ceiling in KiB (default 12).")
    p_cmp.add_argument("--dry-run", action="store_true")
    p_cmp.add_argument("--json", action="store_true", dest="as_json")
    p_cmp.set_defaults(func=_cmd_compact, default_seat=default_seat)

    p_bak = sub.add_parser("backup", help="Create, verify, or restore encrypted SQLite-safe Vessel seat backups (#210).")
    bak_sub = p_bak.add_subparsers(dest="backup_command", required=True)
    from vessel_backup import configure_seat_backup_subparsers, execute_seat_backup_args

    configure_seat_backup_subparsers(bak_sub)
    p_bak.set_defaults(
        func=lambda a: execute_seat_backup_args(a, default_seat=getattr(a, "default_seat", None)),
        default_seat=default_seat,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aim-vessel",
        description="J.O.S.H.U.A. Vessel Mode — Autopilot Agent Seat Scaffolder & Runtime CLI.",
    )
    parser.add_argument("--version", action="version", version=f"aim-vessel {get_vessel_version()}")
    sub = parser.add_subparsers(dest="vessel_command", required=True)
    configure_vessel_subparsers(sub)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
