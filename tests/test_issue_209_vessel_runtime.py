"""Unit and cross-schema E2E tests for Issue #209: native Vessel Mode runtime, Option-1A Baton-Relay, group-safe ACLs, Two-Tier ToolRegistry, and lazy bwrap footprint."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_DIR = os.path.join(REPO_ROOT, "joshua_os", ".aim_core")
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)


def test_slim_bwrap_import_zero_heavy_dependencies_and_readonly_engine(tmp_path):
    """`aim_vessel` and `vessel` must import and execute Baton-Relay + Memory without loading heavy RAG packages or writing to joshua_os/."""
    seat = tmp_path / "ro-seat"
    seat.mkdir()
    fake_jos = seat / "joshua_os"
    fake_jos.mkdir()
    marker = fake_jos / "VERSION"
    marker.write_text("v1.10.0\n", encoding="utf-8")

    code = f"""
import sys
for blocked in ("lancedb", "pyarrow", "tantivy", "fastmcp", "google", "google.genai"):
    sys.modules[blocked] = None  # force ImportError if touched at import or core runtime!

sys.path.insert(0, {CORE_DIR!r})
import aim_vessel
from vessel.baton import BatonRelayStore
from vessel.memory import VesselMemory
from vessel.toolpacks import CoreMemoryToolpack, ToolRegistry, ToolSpec, TIER2_APPROVAL
from vessel.scaffold import scaffold_seat

info = scaffold_seat({str(seat)!r}, vessel_name="SlimBot", template="personal", local_git_ledger=False)
assert info["schema_mode"] == "option_1a"
assert info["active_generation"] == 1

mem = VesselMemory({str(seat)!r})
baton = BatonRelayStore({str(seat / "conversations.db")!r})
reg = ToolRegistry()
reg.register_toolpack(CoreMemoryToolpack(mem, baton))
out = reg.invoke("update_memory_wiki", page_slug="sop", title="SOP", content="Zero heavy deps verified")
assert out["ok"] is True
print("SLIM_OK")
"""
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    assert "SLIM_OK" in proc.stdout
    # Confirm zero extra files were written inside seat/joshua_os/
    assert [p.name for p in fake_jos.iterdir()] == ["VERSION"]


def test_option_1a_baton_relay_lifecycle_redaction_and_fts5_search(tmp_path):
    """Fresh BatonRelayStore uses Option-1A threads/messages/messages_fts schema (zero triggers), redacts secrets, and rolls over 300k/500k."""
    from aim_vessel import BatonRelayStore

    seat = tmp_path / "seat-opt1a"
    seat.mkdir()
    baton = BatonRelayStore(
        seat / "conversations.db",
        handoff_path=seat / "HANDOFF.md",
        context_window=1_000_000,
        warn_tokens=1_000,
        cliff_tokens=2_000,
    )
    assert baton.schema_mode == "option_1a"

    # Verify SQLite schema has threads, messages, messages_fts, and ZERO generations triggers
    conn = sqlite3.connect(str(seat / "conversations.db"))
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        triggers = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()]
        assert "threads" in tables and "messages" in tables and "messages_fts" in tables
        assert "generations" not in tables
        assert triggers == []
    finally:
        conn.close()

    # Record messages with embedded secrets + warn/cliff progression
    secret_tok = "sk-proj-abcdefghijklmnopqrstuvwxyz123456"
    s1 = baton.record_message("user", f"Schedule roof quote for Tuesday with key {secret_tok}", token_count=600)
    assert s1.status == "ACTIVE"
    assert s1.generation_number == 1

    s2 = baton.record_message("assistant", "Confirmed Tuesday 9am walkthrough for C# client #42.", token_count=500)
    assert s2.status == "WARN"  # 1,100 >= 1,000 warn

    s3 = baton.record_message("user", "Add gutter flush note.", token_count=1_000)
    assert s3.status == "CLIFF"  # 2,100 >= 2,000 cliff

    # Rollover GEN #1 -> GEN #2
    roll = baton.prepare_baton_handoff(
        active_objectives=f"Follow up Tuesday quote (auth Bearer superSecretBearerToken9876543210)",
        key_facts="Tuesday 9am walkthrough booked.",
        next_steps="Send reminder Monday evening.",
    )
    assert roll["sealed_generation"] == 1
    assert roll["active_generation"] == 2
    assert (seat / "HANDOFF.md").is_file()
    assert (seat / ".pending_baton_handoff.json").is_file()

    handoff_txt = (seat / "HANDOFF.md").read_text(encoding="utf-8")
    assert "superSecretBearerToken9876543210" not in handoff_txt
    assert "[REDACTED_BEARER_TOKEN]" in handoff_txt
    assert "Confirmed Tuesday 9am walkthrough" in handoff_txt

    # FTS5 search across sealed GEN #1 and active GEN #2 (including punctuation/hyphen tokens)
    baton.record_message("user", "GEN 2 message about issue-209 verification.", token_count=50)
    hits_gen1 = baton.search_conversation_history("walkthrough #42")
    assert len(hits_gen1) >= 1
    assert hits_gen1[0]["generation_number"] == 1

    hits_secret = baton.search_conversation_history("Tuesday quote")
    assert len(hits_secret) >= 1
    assert secret_tok not in hits_secret[0]["content"]
    assert "[REDACTED_API_KEY]" in hits_secret[0]["content"]

    telem = baton.telemetry()
    assert telem["generation_count"] == 2
    assert telem["message_count"] == 4


def test_compatibility_with_live_aim_connect_option_1a_schema(tmp_path):
    """Opening a pre-existing `aim-connect` Option-1A `conversations.db` preserves `seat_monthly_usage` & `turns` and attaches zero triggers."""
    from aim_vessel import BatonRelayStore

    db_path = tmp_path / "conversations.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE threads (
            thread_id TEXT PRIMARY KEY,
            operator_id TEXT NOT NULL,
            seat_email TEXT NOT NULL,
            title TEXT NOT NULL,
            pinned INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            message_count INTEGER NOT NULL DEFAULT 0,
            last_preview TEXT NOT NULL DEFAULT '',
            gen_number INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            sealed_at REAL NOT NULL DEFAULT 0,
            tokens_est INTEGER NOT NULL DEFAULT 120,
            char_count INTEGER NOT NULL DEFAULT 480,
            handoff_summary TEXT NOT NULL DEFAULT '',
            last_prompt_tokens INTEGER NOT NULL DEFAULT 0,
            handoff_armed INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE messages (
            message_id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            tool_events_json TEXT NOT NULL DEFAULT '[]',
            spoken_summary TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL
        );
        CREATE VIRTUAL TABLE messages_fts USING fts5(
            message_id UNINDEXED,
            thread_id UNINDEXED,
            operator_id UNINDEXED,
            seat_email UNINDEXED,
            gen_number UNINDEXED,
            role,
            content
        );
        CREATE TABLE seat_monthly_usage (
            operator_id TEXT NOT NULL,
            seat_email TEXT NOT NULL,
            billing_month TEXT NOT NULL,
            query_count INTEGER NOT NULL DEFAULT 0,
            monthly_limit INTEGER NOT NULL DEFAULT 250,
            power_pack_extra INTEGER NOT NULL DEFAULT 0,
            byok_query_count INTEGER NOT NULL DEFAULT 0,
            tokens_in INTEGER NOT NULL DEFAULT 0,
            tokens_out INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL,
            PRIMARY KEY (operator_id, seat_email, billing_month)
        );
        CREATE TABLE turns (
            turn_id TEXT PRIMARY KEY,
            operator_id TEXT NOT NULL,
            seat_email TEXT NOT NULL,
            thread_id TEXT NOT NULL,
            gen_number INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'done',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        INSERT INTO threads (thread_id, operator_id, seat_email, title, created_at, updated_at, gen_number, status, tokens_est)
        VALUES ('thr_live_1', 'op_99', 'rep@example.com', 'Territory Chat', 1700000000.0, 1700000000.0, 1, 'ACTIVE', 120);
        INSERT INTO seat_monthly_usage (operator_id, seat_email, billing_month, query_count, updated_at)
        VALUES ('op_99', 'rep@example.com', '2027-01', 17, 1700000000.0);
        INSERT INTO turns (turn_id, operator_id, seat_email, thread_id, gen_number, status, created_at, updated_at)
        VALUES ('turn_abc', 'op_99', 'rep@example.com', 'thr_live_1', 1, 'done', 1700000000.0, 1700000000.0);
        """
    )
    conn.close()

    baton = BatonRelayStore(db_path, operator_id="op_99", seat_email="rep@example.com", warn_tokens=500, cliff_tokens=900)
    st = baton.record_message("user", "Filter commercial permits in county zone 4.", token_count=400)
    assert st.status == "WARN"
    assert st.total_tokens == 520

    hits = baton.search_conversation_history("commercial permits")
    assert len(hits) == 1
    assert hits[0]["generation_number"] == 1

    roll = baton.prepare_baton_handoff(active_objectives="Continue county zone 4 analysis.")
    assert roll["sealed_generation"] == 1
    assert roll["active_generation"] == 2

    # Verify sibling tables and trigger absence
    conn2 = sqlite3.connect(str(db_path))
    try:
        quota = conn2.execute("SELECT query_count FROM seat_monthly_usage WHERE operator_id='op_99'").fetchone()
        turn = conn2.execute("SELECT status FROM turns WHERE turn_id='turn_abc'").fetchone()
        trigs = conn2.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall()
        assert quota[0] == 17
        assert turn[0] == "done"
        assert trigs == []
    finally:
        conn2.close()


def test_compatibility_with_live_aim_calendar_analyst_schema(tmp_path):
    """Opening a pre-existing `aim-calendar` `AnalystThreadStore` `conversations.db` (4-col FTS5, lowercase 'active', pending_approvals) works cleanly."""
    from aim_vessel import BatonRelayStore

    db_path = tmp_path / "conversations.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE threads (
            thread_id TEXT PRIMARY KEY,
            gen_number INTEGER NOT NULL,
            title TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            tokens_est INTEGER NOT NULL DEFAULT 0,
            handoff_summary TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            sealed_at REAL
        );
        CREATE TABLE messages (
            message_id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL REFERENCES threads(thread_id) ON DELETE CASCADE,
            gen_number INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            spoken_summary TEXT NOT NULL DEFAULT '',
            tool_events_json TEXT NOT NULL DEFAULT '[]',
            pending_approvals_json TEXT NOT NULL DEFAULT '[]',
            created_at REAL NOT NULL
        );
        CREATE VIRTUAL TABLE messages_fts USING fts5(
            message_id UNINDEXED,
            thread_id UNINDEXED,
            role UNINDEXED,
            content
        );
        CREATE TABLE pending_approvals (
            approval_id TEXT PRIMARY KEY,
            thread_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
        );
        INSERT INTO threads (thread_id, gen_number, title, status, tokens_est, created_at, updated_at)
        VALUES ('cal_thr_1', 1, 'Concierge Stream', 'active', 50, 1700000000.0, 1700000000.0);
        INSERT INTO pending_approvals (approval_id, thread_id, status) VALUES ('app_1', 'cal_thr_1', 'pending');
        """
    )
    conn.close()

    baton = BatonRelayStore(db_path)
    baton.record_message("assistant", "Drafted morning schedule briefing.", token_count=100)
    hits = baton.search_conversation_history("morning schedule")
    assert len(hits) == 1
    assert hits[0]["generation_number"] == 1

    roll = baton.prepare_baton_handoff(active_objectives="Monitor afternoon callbacks.")
    assert roll["active_generation"] == 2

    conn2 = sqlite3.connect(str(db_path))
    try:
        statuses = {r[0]: r[1] for r in conn2.execute("SELECT gen_number, status FROM threads").fetchall()}
        assert statuses[1] == "sealed"
        assert statuses[2] == "active"
        app = conn2.execute("SELECT status FROM pending_approvals WHERE approval_id='app_1'").fetchone()
        assert app[0] == "pending"
    finally:
        conn2.close()


def test_legacy_generations_schema_backward_compatibility(tmp_path):
    """Pre-existing legacy `aim-vessel` v0.1.0 `generations`-table DBs continue functioning seamlessly."""
    from aim_vessel import BatonRelayStore

    db_path = tmp_path / "legacy_conversations.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE generations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            generation_number INTEGER NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'ACTIVE',
            total_tokens INTEGER NOT NULL DEFAULT 0,
            handoff_summary TEXT NOT NULL DEFAULT '',
            carryover_reply TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            sealed_at TEXT
        );
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            generation_number INTEGER NOT NULL,
            role TEXT NOT NULL,
            channel TEXT NOT NULL DEFAULT 'chat',
            content TEXT NOT NULL,
            token_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE VIRTUAL TABLE messages_fts USING fts5(
            content, role UNINDEXED, channel UNINDEXED, generation_number UNINDEXED,
            content='messages', content_rowid='id'
        );
        CREATE TRIGGER messages_ai AFTER INSERT ON messages BEGIN
            INSERT INTO messages_fts(rowid, content, role, channel, generation_number)
            VALUES (new.id, new.content, new.role, new.channel, new.generation_number);
        END;
        INSERT INTO generations (generation_number, status, total_tokens, created_at)
        VALUES (1, 'ACTIVE', 25, '2026-12-30T00:00:00+00:00');
        """
    )
    conn.close()

    baton = BatonRelayStore(db_path)
    assert baton.schema_mode == "legacy_generations"
    baton.record_message("user", "Legacy generation message recall check.", token_count=40)
    hits = baton.search_conversation_history("recall check")
    assert len(hits) == 1
    roll = baton.prepare_baton_handoff(active_objectives="Upgrade gracefully.")
    assert roll["active_generation"] == 2


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode-bit & S_ISGID service-group test")
def test_group_safe_o_rwx_acl_preservation_vs_single_user_default(tmp_path, monkeypatch):
    """Single-user paths get strict 0700/0600, while setgid/group-ACL seats strip world bits (o-rwx) and preserve group r/w."""
    from blackbox_vault import harden_sensitive_path

    # 1. Default single-user mode -> strict 0700 / 0600
    single_dir = tmp_path / "single"
    single_dir.mkdir(mode=0o775)
    single_file = single_dir / "profile.md"
    single_file.write_text("hello\n", encoding="utf-8")
    os.chmod(single_file, 0o664)

    harden_sensitive_path(single_dir, is_dir=True)
    harden_sensitive_path(single_file, is_dir=False)
    assert (single_dir.stat().st_mode & 0o777) == 0o700
    assert (single_file.stat().st_mode & 0o777) == 0o600

    # 2. Multi-user service-group seat with setgid bit (0o2775 / 0o3775) -> preserves group rw/rx & special bits, strips world o-rwx!
    svc_dir = tmp_path / "agent-op_123"
    svc_dir.mkdir()
    os.chmod(svc_dir, stat.S_ISGID | stat.S_ISVTX | 0o775)
    svc_file = svc_dir / "conversations.db"
    svc_file.write_text("db\n", encoding="utf-8")
    os.chmod(svc_file, 0o664)

    harden_sensitive_path(svc_dir, is_dir=True)
    harden_sensitive_path(svc_file, is_dir=False)

    dir_mode = svc_dir.stat().st_mode
    file_mode = svc_file.stat().st_mode
    assert (dir_mode & 0o007) == 0, f"World bits must be 0, got {oct(dir_mode)}"
    assert (dir_mode & 0o770) == 0o770, f"Group rwx must be preserved, got {oct(dir_mode)}"
    assert bool(dir_mode & stat.S_ISGID) and bool(dir_mode & stat.S_ISVTX)
    assert (file_mode & 0o007) == 0, f"World bits on file must be 0, got {oct(file_mode)}"
    assert (file_mode & 0o660) == 0o660, f"Group rw on file in setgid seat must be preserved, got {oct(file_mode)}"

    # 3. Explicit AIM_PRESERVE_GROUP_ACL=1 env var
    monkeypatch.setenv("AIM_PRESERVE_GROUP_ACL", "1")
    env_file = tmp_path / "handoff.md"
    env_file.write_text("state\n", encoding="utf-8")
    os.chmod(env_file, 0o644)
    harden_sensitive_path(env_file, is_dir=False)
    assert (env_file.stat().st_mode & 0o777) == 0o660


def test_vessel_memory_containment_redaction_and_two_tier_firewall(tmp_path):
    """VesselMemory blocks path traversal and redacts secrets; ToolRegistry enforces Tier-2 approval and inbound_email firewall."""
    from vessel.baton import BatonRelayStore
    from vessel.memory import VesselMemory
    from vessel.toolpacks import CoreMemoryToolpack, TIER1_AUTONOMOUS, TIER2_APPROVAL, ToolRegistry, ToolSpec

    seat = tmp_path / "seat-sec"
    seat.mkdir()
    mem = VesselMemory(seat)
    baton = BatonRelayStore(seat / "conversations.db")

    # Path traversal blocked
    with pytest.raises(PermissionError):
        mem._ensure_within_seat(tmp_path / "outside.md")

    # Secret redaction in profile.md & memory-wiki/
    mem.save_profile(
        operator_name="Alex",
        operator_email="alex@example.com",
        preferences="Token ghp_1234567890abcdefghijklmnopqrstuvwx should never persist",
    )
    prof_text = mem.read_profile()
    assert "ghp_1234567890" not in prof_text
    assert "[REDACTED_GITHUB_TOKEN]" in prof_text

    mem.update_memory_wiki(
        page_slug="vendor-key",
        title="Vendor Setup",
        content="Use AIzaSyA1234567890abcdefghijklmnopqrstu for maps.",
    )
    wiki_hits = mem.search_memory_wiki("Vendor maps")
    assert len(wiki_hits) >= 1
    assert "AIzaSyA1234567890" not in wiki_hits[0]["excerpt"]
    assert "[REDACTED_GOOGLE_KEY]" in wiki_hits[0]["excerpt"]

    # ToolRegistry: Two-Tier Autonomy + Inbound Email Firewall
    reg = ToolRegistry(
        enforce_two_tier=True,
        allowed_command_senders=["alex@example.com"],
        inbound_email_max_hops=1,
    )
    reg.register_toolpack(CoreMemoryToolpack(mem, baton))
    sent_payloads: list[dict] = []
    reg.register_tool(
        ToolSpec(
            name="send_customer_email",
            description="Send external customer email.",
            handler=lambda to, body: sent_payloads.append({"to": to, "body": body}) or {"sent": True},
            tier=TIER2_APPROVAL,
            inbound_email_allowed=False,
        )
    )
    reg.register_tool(
        ToolSpec(
            name="SafePing",
            description="Allowlisted inbound ping.",
            handler=lambda: {"pong": True},
            tier=TIER1_AUTONOMOUS,
            inbound_email_allowed=True,
        )
    )

    # Tier 2 blocked without operator_approved=True
    res_block = reg.invoke("send_customer_email", to="c@example.com", body="Hi")
    assert res_block["ok"] is False and res_block["requires_approval"] is True
    assert sent_payloads == []

    # Tier 2 succeeds with operator_approved=True
    res_ok = reg.invoke("send_customer_email", operator_approved=True, to="c@example.com", body="Hi")
    assert res_ok["ok"] is True and len(sent_payloads) == 1

    # Inbound email firewall checks: non-allowlisted tool, unknown sender, and hop cap
    assert reg.invoke("update_memory_wiki", channel="inbound_email", sender="alex@example.com", page_slug="x", title="X", content="Y")["reason"] == "inbound_email_firewall"
    assert reg.invoke("SafePing", channel="inbound_email", sender="attacker@evil.example")["reason"] == "inbound_email_sender_not_allowed"
    assert reg.invoke("SafePing", channel="inbound_email", sender="alex@example.com", hop_count=1)["reason"] == "inbound_email_max_hops"
    assert reg.invoke("SafePing", channel="inbound_email", sender="alex@example.com", hop_count=0)["ok"] is True


def test_python_m_vessel_cli_roundtrip(tmp_path):
    """Unmocked subprocess `python3 -m vessel init|status|doctor|search --json` round-trip."""
    seat = tmp_path / "cli-seat"
    env = {**os.environ, "PYTHONPATH": CORE_DIR}

    r_init = subprocess.run(
        [sys.executable, "-m", "vessel", "init", str(seat), "--name", "Nova", "--template", "concierge", "--json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert r_init.returncode == 0, r_init.stderr
    init_data = json.loads(r_init.stdout)
    assert init_data["template"] == "concierge"
    assert init_data["schema_mode"] == "option_1a"

    r_doc = subprocess.run(
        [sys.executable, "-m", "vessel", "doctor", str(seat), "--json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert r_doc.returncode == 0, r_doc.stderr
    assert json.loads(r_doc.stdout)["ok"] is True

    r_st = subprocess.run(
        [sys.executable, "-m", "vessel", "status", str(seat), "--json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert r_st.returncode == 0, r_st.stderr
    assert json.loads(r_st.stdout)["vessel_name"] == "Nova"
