import json
import os
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_DIR = os.path.join(REPO_ROOT, "joshua_os", ".aim_core")
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)

AIM_BIN = os.path.join(REPO_ROOT, "aim.cmd" if os.name == "nt" else "aim")


def test_telemetry_privacy_opt_out_rotation_and_fail_silent(tmp_path, monkeypatch):
    """#177: SHA-256 query hashing by default, AIM_NO_TELEMETRY=1, 5MB rotation, fail-silent."""
    import mcp_telemetry

    log_path = tmp_path / "mcp_calls.jsonl"
    monkeypatch.setenv("AIM_TELEMETRY_PATH", str(log_path))
    monkeypatch.delenv("AIM_NO_TELEMETRY", raising=False)
    monkeypatch.delenv("AIM_TELEMETRY_LOG_QUERY", raising=False)

    secret_query = "super-secret-internal-query-token-98765"
    ok = mcp_telemetry.record_query(
        via="mcp",
        query=secret_query,
        hits=3,
        latency_ms=42,
        db_path=str(tmp_path / "demo-proj" / "joshua_os" / "memory_lance"),
        top_k=10,
        top_score=0.875,
        mode="hybrid",
    )
    assert ok is True
    raw = log_path.read_text(encoding="utf-8")
    assert secret_query not in raw, "Raw query text must never be logged by default"
    rec = json.loads(raw.strip())
    assert rec["via"] == "mcp"
    assert rec["project"] == "demo-proj"
    assert rec["hits"] == 3
    assert rec["zero_hits"] is False
    assert rec["latency_ms"] == 42
    assert len(rec["query_sha256"]) == 12
    assert "query" not in rec

    # Opt-in raw query logging
    monkeypatch.setenv("AIM_TELEMETRY_LOG_QUERY", "1")
    mcp_telemetry.record_query(via="cli", query="visible debug query", hits=0, latency_ms=5)
    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[-1])["query"] == "visible debug query"
    assert json.loads(lines[-1])["zero_hits"] is True
    monkeypatch.delenv("AIM_TELEMETRY_LOG_QUERY", raising=False)

    # AIM_NO_TELEMETRY=1 disables writes completely
    monkeypatch.setenv("AIM_NO_TELEMETRY", "1")
    before_len = len(log_path.read_text(encoding="utf-8").splitlines())
    assert mcp_telemetry.record_query(via="mcp", query="ignored", hits=1, latency_ms=1) is False
    assert len(log_path.read_text(encoding="utf-8").splitlines()) == before_len
    monkeypatch.delenv("AIM_NO_TELEMETRY", raising=False)

    # Rotation when file exceeds max_bytes
    assert mcp_telemetry.record_query(via="hook", query="rotate-me", hits=2, latency_ms=9, max_bytes=10) is True
    prev_path = log_path.with_suffix(".jsonl.prev")
    assert prev_path.is_file()
    assert len(log_path.read_text(encoding="utf-8").splitlines()) == 1

    # Fail-silent when target path is actually a directory (unwritable as file)
    bad_dir = tmp_path / "is_a_directory"
    bad_dir.mkdir()
    assert mcp_telemetry.record_query(via="mcp", query="fail-safe", hits=0, latency_ms=1, path=bad_dir) is False


def test_mcp_search_and_recall_memory_ergonomics_freshness_and_telemetry(tmp_path, monkeypatch):
    """#177 & #187: recall_memory alias, sharper docstring, Indexed freshness, stale doc note, MCP telemetry."""
    import mcp_lancedb
    import mcp_telemetry

    log_path = tmp_path / "telemetry.jsonl"
    monkeypatch.setenv("AIM_TELEMETRY_PATH", str(log_path))
    monkeypatch.delenv("AIM_NO_TELEMETRY", raising=False)

    # Docstring intent signals for LLMs
    doc = (mcp_lancedb.search_lancedb.__doc__ or "").lower()
    assert "before grepping" in doc or "institutional memory" in doc
    assert callable(mcp_lancedb.recall_memory)

    ws = tmp_path / "sample-app"
    db_dir = ws / "joshua_os" / "memory_lance"
    db_dir.mkdir(parents=True)
    marker = db_dir / "manifest.dat"
    marker.write_bytes(b"ok")

    # Backdate DB mtime by 2 hours while an indexed doc (AGENTS.md) is current -> should trigger stale hint
    old_ts = time.time() - 7200
    os.utime(marker, (old_ts, old_ts))
    os.utime(db_dir, (old_ts, old_ts))
    (ws / "AGENTS.md").write_text("# Fresh indexed constitution\n", encoding="utf-8")

    with patch("retriever.perform_search", return_value=[{"filename": "guide.md", "content": "Details", "score": 0.91}]), patch(
        "mcp_lancedb.os.getcwd", return_value=str(ws)
    ):
        out_search = mcp_lancedb.search_lancedb("architecture decision", top_k=5)
        out_alias = mcp_lancedb.recall_memory("architecture decision", top_k=5)

    for out in (out_search, out_alias):
        assert f"DB: {db_dir}" in out
        assert "Indexed: 2h ago" in out
        assert "Project docs updated after last index" in out
        assert "Source: guide.md" in out

    # Fail-closed call also logs telemetry with fail_closed=True
    empty_ws = tmp_path / "no-db-ws"
    empty_ws.mkdir()
    with patch("mcp_lancedb.os.getcwd", return_value=str(empty_ws)):
        fc_out = mcp_lancedb.search_lancedb("missing db query")
    assert "[NO PROJECT MEMORY DB]" in fc_out

    recs = mcp_telemetry.load_records(path=log_path)
    assert len(recs) == 3
    assert sum(1 for r in recs if r["via"] == "mcp" and not r["fail_closed"]) == 2
    assert sum(1 for r in recs if r["fail_closed"]) == 1
    assert all("architecture decision" not in json.dumps(r) for r in recs)


def test_aim_stats_and_cli_search_telemetry_subprocess(tmp_path):
    """#177 (Unmocked CLI E2E): aim stats --json, filters, empty state, and aim search CLI recording."""
    log_path = tmp_path / "cli_telemetry.jsonl"
    env = os.environ.copy()
    env["AIM_TELEMETRY_PATH"] = str(log_path)
    env.pop("AIM_NO_TELEMETRY", None)

    # 1. Empty state exits 0 with clean JSON and text
    empty_res = subprocess.run(
        [AIM_BIN, "stats", "--json"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert empty_res.returncode == 0, empty_res.stderr
    empty_data = json.loads(empty_res.stdout)
    assert empty_data["total_calls"] == 0

    # 2. Running real `aim search --json` writes one `via=cli` telemetry record without polluting stdout JSON
    search_res = subprocess.run(
        [AIM_BIN, "search", "worktree", "--top-k", "1", "--json"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert search_res.returncode == 0, search_res.stderr
    parsed_search = json.loads(search_res.stdout)
    assert isinstance(parsed_search, list)

    # 3. `aim stats --json` reflects the recorded CLI call
    stats_json = subprocess.run(
        [AIM_BIN, "stats", "--days", "7", "--json"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert stats_json.returncode == 0, stats_json.stderr
    summary = json.loads(stats_json.stdout)
    assert summary["total_calls"] == 1
    assert summary["by_via"] == {"cli": 1}
    assert len(summary["by_project"]) == 1

    # 4. Human-readable `aim stats` succeeds with rc=0
    stats_txt = subprocess.run(
        [AIM_BIN, "stats"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert stats_txt.returncode == 0, stats_txt.stderr
    assert "A.I.M. RETRIEVAL TELEMETRY STATS" in stats_txt.stdout
    assert "cli=1" in stats_txt.stdout
