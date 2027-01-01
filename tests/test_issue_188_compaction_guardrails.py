"""TDD test suite for Issue #188 (Part 1): LanceDB fragment-bloat diagnostics and reader-safe threshold compaction."""
from __future__ import annotations

from datetime import timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "joshua_os" / ".aim_core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

AIM_BIN = str(REPO_ROOT / ("aim.cmd" if os.name == "nt" else "aim"))


def _populate_dummy_lance_files(db_dir: Path, count: int, *, bytes_each: int = 128) -> None:
    frag_dir = db_dir / "fragments.lance" / "data"
    frag_dir.mkdir(parents=True, exist_ok=True)
    payload = b"x" * bytes_each
    for idx in range(count):
        (frag_dir / f"frag_{idx:04d}.lance").write_bytes(payload)


def test_inspect_lance_bloat_counts_files_and_mb_ignoring_lock_and_tmp(tmp_path):
    """#188: inspect_lance_bloat ignores .lance.lock/.tmp and flags >=150 files or >=50 MB."""
    import lance_backend

    db_dir = tmp_path / "memory_lance"
    db_dir.mkdir()
    (db_dir / ".lance.lock").write_bytes(b"\x00")
    (db_dir / "staging.tmp").write_bytes(b"ignore-me")
    _populate_dummy_lance_files(db_dir, 10, bytes_each=1024)

    s1 = lance_backend.inspect_lance_bloat(str(db_dir))
    assert s1["exists"] is True
    assert s1["file_count"] == 10
    assert s1["bloated"] is False

    # Exceed file threshold (150)
    _populate_dummy_lance_files(db_dir, 155, bytes_each=64)
    s2 = lance_backend.inspect_lance_bloat(str(db_dir))
    assert s2["file_count"] == 155
    assert s2["bloated"] is True

    # Custom MB threshold check without writing 50 MB to disk
    s3 = lance_backend.inspect_lance_bloat(str(db_dir), file_warn_threshold=1000, mb_warn_threshold=0.005)
    assert s3["bloated"] is True


def test_health_doctor_and_mcp_surface_fragment_bloat_warnings(tmp_path, monkeypatch, capsys):
    """#188: aim health, aim doctor (--strict), and mcp_lancedb warn on fragment bloat and recommend './aim clean' (never --immediate)."""
    import aim_doctor
    import heartbeat
    import lance_backend
    import mcp_lancedb

    proj = tmp_path / "bloated-proj"
    os_dir = proj / "joshua_os"
    (os_dir / ".aim_core").mkdir(parents=True)
    db_dir = os_dir / "memory_lance"

    vb = lance_backend.VectorBackend(path=str(db_dir))
    vb.upsert_fragments(
        [
            {
                "session_id": "foundation-AGENTS.md",
                "type": "foundation_knowledge",
                "content": "Worktree isolation mandate.",
                "source_db": "AGENTS.md",
                "vector": [0.1] * 768,
            }
        ]
    )
    capsys.readouterr()

    # 1. Healthy DB (< 150 files) -> PASS in health, no bloat note in MCP
    monkeypatch.setattr(heartbeat, "OS_ROOT", str(os_dir))
    assert heartbeat.check_lancedb() is True
    healthy_out = capsys.readouterr().out
    assert "PASS" in healthy_out
    assert "files" in healthy_out and "MB" in healthy_out

    # 2. Simulate 160 fragment files -> WARN in health, WARNING in doctor, NOTE in MCP
    _populate_dummy_lance_files(db_dir, 160, bytes_each=64)
    assert heartbeat.check_lancedb() is True
    warn_out = capsys.readouterr().out
    assert "WARN" in warn_out
    assert "./aim clean" in warn_out
    assert "--immediate" not in warn_out

    # Unmocked subprocess `./aim health` inside bloated consumer workspace
    res_sub = subprocess.run(
        [AIM_BIN, "health"],
        cwd=str(proj),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert res_sub.returncode == 0, res_sub.stderr
    assert "WARN" in res_sub.stdout
    assert "./aim clean" in res_sub.stdout
    assert "--immediate" not in res_sub.stdout

    # aim_doctor warns on bloat and returns 1 under --strict
    monkeypatch.setattr(aim_doctor, "_resolve_active_os_dir", lambda: str(os_dir))
    monkeypatch.setattr(
        aim_doctor,
        "probe_embedding_provider",
        lambda timeout=2.0: {
            "status": "ok",
            "provider": "local",
            "model": "nomic-embed-text",
            "dim": 768,
            "latency_ms": 5.0,
            "detail": "",
        },
    )
    capsys.readouterr()
    rc_non_strict = aim_doctor.run_doctor([])
    doc_out = capsys.readouterr().out
    assert rc_non_strict == 0
    assert "[WARNING]" in doc_out and "./aim clean" in doc_out
    assert "--immediate" not in doc_out

    rc_strict = aim_doctor.run_doctor(["--strict"])
    capsys.readouterr()
    assert rc_strict >= 1

    # mcp_lancedb emits non-blocking bloat [NOTE] recommending './aim clean' (never --immediate)
    with patch("retriever.perform_search", return_value=[{"filename": "AGENTS.md", "content": "Rule", "score": 0.9}]), patch(
        "mcp_lancedb.os.getcwd", return_value=str(proj)
    ):
        mcp_out = mcp_lancedb.search_lancedb("isolation", top_k=3)
    assert "[NOTE]" in mcp_out and "fragment bloat" in mcp_out.lower()
    assert "./aim clean" in mcp_out
    assert "--immediate" not in mcp_out


def test_threshold_auto_compaction_retains_5min_reader_window_and_skips_below_threshold(tmp_path, monkeypatch):
    """#188: bootstrap_foundation skips optimize() below threshold, runs immediate=False (5m window) above threshold, and honors threshold=0."""
    import bootstrap_brain
    import lance_backend

    proj = tmp_path / "auto-compact-proj"
    os_dir = proj / "joshua_os"
    (os_dir / ".aim_core").mkdir(parents=True)
    (proj / "memory-wiki").mkdir(parents=True)
    (os_dir / "joshua_os_docs").mkdir(parents=True)
    (proj / "AGENTS.md").write_text("# Constitution\nTest empirically.\n", encoding="utf-8")
    (proj / "memory-wiki" / "index.md").write_text("# Index\nCompaction lore.\n", encoding="utf-8")

    db_dir = os_dir / "memory_lance"
    cfg_path = os_dir / ".aim_core" / "CONFIG.json"

    monkeypatch.setattr(bootstrap_brain, "PROJECT_ROOT", str(proj))
    monkeypatch.setattr(bootstrap_brain, "AIM_ROOT", str(os_dir))
    monkeypatch.setattr(bootstrap_brain, "verify_embedding_engine", lambda *a, **k: True)
    monkeypatch.setattr(bootstrap_brain, "get_embedding", lambda *a, **k: [0.25] * 768)

    compact_calls: list[bool] = []
    orig_compact = lance_backend.VectorBackend.compact

    def _spy_compact(self, *, immediate=False):
        compact_calls.append(immediate)
        return orig_compact(self, immediate=immediate)

    monkeypatch.setattr(lance_backend.VectorBackend, "compact", _spy_compact)

    # 1. Below default threshold (200 files) -> compact() MUST NOT run (preserves #154 hot-path speed!)
    cfg_path.write_text(json.dumps({"settings": {"lance_auto_compact_threshold": 200}}), encoding="utf-8")
    bootstrap_brain.bootstrap_foundation(db_path=str(db_dir))
    assert compact_calls == []

    # 2. Above threshold (set threshold=5, populate 12 dummy files) -> compact(immediate=False) runs once!
    _populate_dummy_lance_files(db_dir, 12, bytes_each=64)
    cfg_path.write_text(json.dumps({"settings": {"lance_auto_compact_threshold": 5}}), encoding="utf-8")
    bootstrap_brain.bootstrap_foundation(db_path=str(db_dir))
    assert compact_calls == [False], "Auto-compaction must strictly pass immediate=False (5-minute live reader retention)"

    # Verify VectorBackend.compact(immediate=False) passes cleanup_older_than=timedelta(minutes=5) to table.optimize
    seen_retentions: list[timedelta] = []
    vb = lance_backend.VectorBackend(path=str(db_dir))
    tbl = vb.get_table()
    with patch.object(tbl, "optimize", side_effect=lambda cleanup_older_than=None: seen_retentions.append(cleanup_older_than)), patch.object(
        vb, "get_table", return_value=tbl
    ):
        orig_compact(vb, immediate=False)
    assert seen_retentions == [timedelta(minutes=5)]

    # 3. Disabled threshold (0) -> compact() MUST NOT run even when file count is high
    compact_calls.clear()
    _populate_dummy_lance_files(db_dir, 250, bytes_each=32)
    cfg_path.write_text(json.dumps({"settings": {"lance_auto_compact_threshold": 0}}), encoding="utf-8")
    bootstrap_brain.bootstrap_foundation(db_path=str(db_dir))
    assert compact_calls == []


def test_try_compact_prints_notice_without_blocking_when_lock_held(tmp_path, capsys):
    """#188: When another process holds .lance.lock, try_compact skips non-blockingly so bootstrap prints an actionable notice."""
    import lance_backend

    db_dir = tmp_path / "locked_db"
    vb = lance_backend.VectorBackend(path=str(db_dir))
    vb.ensure_table()

    # Hold lock in a child Python process for 10s while parent calls try_compact() -> must return immediately (<2s)
    holder_code = (
        "import os, sys, time; "
        f"sys.path.insert(0, {str(CORE_DIR)!r}); "
        "import lance_backend; "
        f"ctx = lance_backend._lance_write_lock({str(db_dir)!r}); "
        "ctx.__enter__(); "
        "sys.stdout.write('LOCKED\\n'); sys.stdout.flush(); "
        "time.sleep(10)"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", holder_code],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        ready = proc.stdout.readline().strip() if proc.stdout else ""
        assert ready == "LOCKED"
        ok, status = vb.try_compact(immediate=False)
        assert ok is False
        assert status == "locked"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
