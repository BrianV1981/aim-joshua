"""TDD test suite for Issue #186: Unified memory_lance + history.db session search."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from unittest.mock import patch

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "joshua_os" / ".aim_core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

AIM_BIN = str(REPO_ROOT / ("aim.cmd" if os.name == "nt" else "aim"))


def _seed_project_memory_and_history(
    project_root: Path,
    *,
    wiki_chunks: list[tuple[str, str]],
    sessions: list[tuple[str, str, str, str]] | None = None,
) -> Path:
    """Create an isolated project with both `joshua_os/memory_lance` and optional `joshua_os/archive/history.db`."""
    import lance_backend

    os_dir = project_root / "joshua_os"
    (os_dir / ".aim_core").mkdir(parents=True, exist_ok=True)
    db_dir = os_dir / "memory_lance"
    vb = lance_backend.VectorBackend(path=str(db_dir))

    frags = []
    for idx, (rel_path, text) in enumerate(wiki_chunks):
        vec = [0.02] * 768
        vec[idx % 768] = 0.85
        frags.append(
            {
                "session_id": f"foundation-{rel_path}",
                "type": "foundation_knowledge",
                "content": text,
                "timestamp": "2027-01-01T00:00:00Z",
                "metadata": json.dumps({"source": rel_path, "chunk": 0, "total": 1}),
                "parent_id": None,
                "source_db": rel_path,
                "vector": vec,
            }
        )
    if frags:
        vb.upsert_fragments(frags)

    if sessions is not None:
        from blackbox_vault import connect_history_db

        arch_dir = os_dir / "archive"
        arch_dir.mkdir(parents=True, exist_ok=True)
        hist_db = arch_dir / "history.db"
        conn = connect_history_db(hist_db)
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS history (
                    session_id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    content TEXT NOT NULL,
                    turn_count INTEGER DEFAULT 0,
                    title TEXT DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS history_fts USING fts5(
                    session_id,
                    timestamp,
                    content
                )
                """
            )
            for sid, ts, title, body in sessions:
                conn.execute(
                    "INSERT INTO history (session_id, timestamp, content, turn_count, title) VALUES (?, ?, ?, ?, ?)",
                    (sid, ts, body, 6, title),
                )
                conn.execute(
                    "INSERT INTO history_fts (session_id, timestamp, content) VALUES (?, ?, ?)",
                    (sid, ts, body),
                )
            conn.commit()
        finally:
            conn.close()

    lance_backend.invalidate_vector_backend_cache(str(db_dir))
    return db_dir


def test_unified_search_merges_lancedb_and_history_db_with_provenance_and_redaction(tmp_path, monkeypatch):
    """#186: perform_search & search_lancedb merge memory_lance + history.db with provenance, redaction, and <100ms latency."""
    import mcp_lancedb
    import retriever

    # Use space in project path to also verify cross-platform RFC 8089 SQLite RO URI encoding
    proj = tmp_path / "Project Alpha Space"
    fake_api_key = "sk-proj-" + ("A1b2C3d4E5f6G7h8I9j0")
    db_dir = _seed_project_memory_and_history(
        proj,
        wiki_chunks=[
            (
                "memory-wiki/pages/architecture.md",
                "Architecture mandate: QuantumBridge protocol enforces strict worktree isolation across modules.",
            ),
        ],
        sessions=[
            (
                "c2882ec5-b28c-435a-bc7e-1b4e474dae5b",
                "2026-12-30T14:22:00Z",
                "QuantumBridge Rollout & Hotfix",
                (
                    "Resolved QuantumBridge timeout in mcp_lancedb.py during issue #197 rollout. "
                    f"Rotated test token {fake_api_key} during debugging."
                ),
            ),
        ],
    )

    qvec = [0.02] * 768
    qvec[0] = 0.85
    monkeypatch.setattr(retriever, "get_embedding", lambda *a, **k: qvec)

    # 1. Direct perform_search returns both source_types on calibrated [0.0, 1.0] scale
    hits = retriever.perform_search("what happened with QuantumBridge in issue #197?", top_k=10, db_path=str(db_dir))
    source_types = {h.get("source_type") for h in hits}
    assert "wiki_docs" in source_types
    assert "session_history" in source_types

    for h in hits:
        assert 0.0 < float(h["score"]) <= 1.0

    sess_hit = next(h for h in hits if h.get("source_type") == "session_history")
    assert sess_hit["filename"] == "[Session: 2026-12-30 c2882ec5 — QuantumBridge Rollout & Hotfix]"
    assert fake_api_key not in sess_hit["content"], "Legacy unredacted secrets in history.db must be scrubbed on read"
    assert "[REDACTED_API_KEY]" in sess_hit["content"]

    # 2. include_sessions=False suppresses history.db hits
    docs_only = retriever.perform_search(
        "what happened with QuantumBridge in issue #197?",
        top_k=10,
        db_path=str(db_dir),
        include_sessions=False,
    )
    assert docs_only
    assert all(h.get("source_type") != "session_history" for h in docs_only)

    # 3. MCP search_lancedb & recall_memory render unified provenance + Sessions count under <100ms warm
    with patch("mcp_lancedb.os.getcwd", return_value=str(proj)):
        mcp_out = mcp_lancedb.search_lancedb("QuantumBridge #197", top_k=10)
        assert "Sessions: 1" in mcp_out
        assert "[Session: 2026-12-30 c2882ec5 — QuantumBridge Rollout & Hotfix]" in mcp_out
        assert "memory-wiki/pages/architecture.md" in mcp_out
        assert fake_api_key not in mcp_out

        # Warm latency check (<100ms)
        t0 = time.perf_counter()
        _ = mcp_lancedb.recall_memory("QuantumBridge #197", top_k=10)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert elapsed_ms < 100.0, f"Unified warm MCP search exceeded 100ms: {elapsed_ms:.1f}ms"

        # MCP include_sessions=False
        mcp_no_sess = mcp_lancedb.search_lancedb("QuantumBridge #197", top_k=10, include_sessions=False)
        assert "[Session:" not in mcp_no_sess
        assert "memory-wiki/pages/architecture.md" in mcp_no_sess


def test_unified_search_missing_or_empty_or_corrupt_history_db_graceful(tmp_path, monkeypatch, capsys):
    """#186: Missing, empty, or corrupt history.db never breaks unified search (warns on stderr only)."""
    import retriever

    monkeypatch.setattr(retriever, "get_embedding", lambda *a, **k: [0.1] * 768)

    # Case 1: Brand-new project without history.db
    proj_new = tmp_path / "brand-new"
    db_new = _seed_project_memory_and_history(
        proj_new,
        wiki_chunks=[("AGENTS.md", "Sovereign Worktree Protocol active.")],
        sessions=None,
    )
    hits_new = retriever.perform_search("Worktree Protocol", top_k=5, db_path=str(db_new))
    assert len(hits_new) == 1
    assert hits_new[0]["filename"] == "AGENTS.md"
    assert not (proj_new / "joshua_os" / "archive" / "history.db").exists(), "Read path must never create history.db"

    # Case 2: Empty history.db (0 rows)
    proj_empty = tmp_path / "empty-hist"
    db_empty = _seed_project_memory_and_history(
        proj_empty,
        wiki_chunks=[("AGENTS.md", "Sovereign Worktree Protocol active.")],
        sessions=[],
    )
    hits_empty = retriever.perform_search("Worktree Protocol", top_k=5, db_path=str(db_empty))
    assert len(hits_empty) == 1
    assert hits_empty[0]["filename"] == "AGENTS.md"

    # Case 3: Corrupt history.db degrades gracefully with stderr warning (zero stdout pollution)
    corrupt_hist = proj_empty / "joshua_os" / "archive" / "history.db"
    corrupt_hist.write_bytes(b"NOT_A_VALID_SQLITE_HEADER_12345")
    capsys.readouterr()
    hits_corrupt = retriever.perform_search("Worktree Protocol", top_k=5, db_path=str(db_empty))
    captured = capsys.readouterr()
    assert len(hits_corrupt) == 1
    assert hits_corrupt[0]["filename"] == "AGENTS.md"
    assert captured.out == "", "Corrupt history.db warning must never pollute stdout (MCP stdio / --json)"
    assert "history.db" in captured.err.lower() or "session history" in captured.err.lower()


def test_unified_search_strict_per_project_and_umbrella_isolation(tmp_path, monkeypatch):
    """#186 & #141: Project A never leaks Project B's history.db; umbrella mode tags subproject sessions cleanly."""
    import lance_backend
    import mcp_lancedb
    import retriever

    orig_global_lance = lance_backend.LANCE_DB_PATH
    monkeypatch.setattr(retriever, "get_embedding", lambda *a, **k: [0.05] * 768)

    umbrella = tmp_path / "fleet-umbrella"
    proj_a = umbrella / "desk-alpha"
    proj_b = umbrella / "desk-bravo"

    db_a = _seed_project_memory_and_history(
        proj_a,
        wiki_chunks=[("AGENTS.md", "Desk Alpha operational rules.")],
        sessions=[
            ("aaaa1111-0000-0000-0000-000000000001", "2026-12-28T10:00:00Z", "Alpha Deploy", "Deployed NebulaSharedKey on Alpha."),
        ],
    )
    db_b = _seed_project_memory_and_history(
        proj_b,
        wiki_chunks=[("AGENTS.md", "Desk Bravo operational rules.")],
        sessions=[
            ("bbbb2222-0000-0000-0000-000000000002", "2026-12-29T10:00:00Z", "Bravo Deploy", "Deployed NebulaSharedKey on Bravo."),
        ],
    )

    # 1. Explicit db_path=db_a must ONLY see Alpha's history.db and never mutate LANCE_DB_PATH
    hits_a = retriever.perform_search("NebulaSharedKey", top_k=10, db_path=str(db_a))
    assert any("aaaa1111" in h["filename"] for h in hits_a)
    assert all("bbbb2222" not in h["filename"] and "Bravo" not in h["content"] for h in hits_a)
    assert lance_backend.LANCE_DB_PATH == orig_global_lance

    hits_b = retriever.perform_search("NebulaSharedKey", top_k=10, db_path=str(db_b))
    assert any("bbbb2222" in h["filename"] for h in hits_b)
    assert all("aaaa1111" not in h["filename"] and "Alpha" not in h["content"] for h in hits_b)

    # 2. AIM_UMBRELLA_SCAN=1 resolves each subproject's own history.db and prefixes [<subproject>]
    with patch("mcp_lancedb.os.getcwd", return_value=str(umbrella)), patch.dict(
        os.environ, {"AIM_UMBRELLA_SCAN": "1"}
    ):
        umb_out = mcp_lancedb.search_lancedb("NebulaSharedKey", top_k=10)
    assert "[desk-alpha] [Session: 2026-12-28 aaaa1111 — Alpha Deploy]" in umb_out
    assert "[desk-bravo] [Session: 2026-12-29 bbbb2222 — Bravo Deploy]" in umb_out


def test_unified_search_hostile_fts5_queries_and_cli_no_sessions_subprocess(tmp_path, monkeypatch):
    """#186: Hostile FTS5 syntax never crashes search, and unmocked `./aim search [--no-sessions] --json` works."""
    import retriever

    proj = tmp_path / "hostile-fts-proj"
    db_dir = _seed_project_memory_and_history(
        proj,
        wiki_chunks=[("AGENTS.md", "Shipped v1.8.0 fix for #183 in mcp_lancedb.py.")],
        sessions=[
            (
                "f755dead-beef-4000-8000-123456789abc",
                "2026-12-31T23:59:00Z",
                "Windows Launcher #183",
                "Fixed v1.8.0 UTF-8 launcher bug #183 inside mcp_lancedb.py and aim.cmd.",
            )
        ],
    )
    monkeypatch.setattr(retriever, "get_embedding", lambda *a, **k: None)

    hostile_queries = [
        "v1.8.0",
        "#183",
        "mcp_lancedb.py",
        'unclosed "quote #183',
        "AND OR NOT",
        "NOT mcp_lancedb.py",
        "v1.8.0 AND #183",
        "C# ??? *** ((( )))",
    ]
    for q in hostile_queries:
        res = retriever.perform_search(q, top_k=5, db_path=str(db_dir))
        assert isinstance(res, list)

    exact_hits = retriever.perform_search('unclosed "quote #183', top_k=5, db_path=str(db_dir))
    assert any(h.get("source_type") == "session_history" for h in exact_hits)

    # Unmocked CLI E2E subprocess test against `proj` cwd using the worktree launcher
    env = os.environ.copy()
    env["AIM_NO_TELEMETRY"] = "1"

    cli_with_sess = subprocess.run(
        [AIM_BIN, "search", "UTF-8 launcher #183", "--json"],
        cwd=str(proj),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert cli_with_sess.returncode == 0, cli_with_sess.stderr
    parsed_with = json.loads(cli_with_sess.stdout)
    assert any(item.get("source_type") == "session_history" for item in parsed_with)

    cli_no_sess = subprocess.run(
        [AIM_BIN, "search", "UTF-8 launcher #183", "--no-sessions", "--json"],
        cwd=str(proj),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert cli_no_sess.returncode == 0, cli_no_sess.stderr
    parsed_without = json.loads(cli_no_sess.stdout)
    assert all(item.get("source_type") != "session_history" for item in parsed_without)
