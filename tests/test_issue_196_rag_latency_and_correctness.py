"""TDD regression suite for Issue #196 (closes #155):
1. Warm MCP search latency <100ms via pre-sliced batched sandwich expansion, cached VectorBackend,
   cached Parquet `memory://` tables by `(path, mtime)` (#155), and lazy `google.genai` import.
2. Empty `fts_query` ("what is this?", "C#", "#1") pure-vector fallback, offline FTS `_score` mapping,
   non-blank `expand_sandwich_context()` misses, and `metadata.chunk` contiguous neighbor ordering
   after incremental `#154` `global_max + k` upserts.
3. Real `Chunks: N` rendering in `mcp_lancedb` + `_get_db_freshness()` against indexed docs ignoring `.lance.lock`.
4. `lance_backend.py` zero-stdout guarantee + Windows 60s `LK_NBLCK` backoff helper.
5. DataJack 768-dim Parquet schema guard on `jack-in`, exact-match guard on `unplug`, fail-closed `aim_bake.py`,
   and `ROADMAP_2026-11-26.md` excluded from `artifacts/AUDIT_*.md`.
"""
from __future__ import annotations

import glob
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "joshua_os" / ".aim_core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))


def _valid_cartridge_table(rows: list[dict]) -> pa.Table:
    from lance_backend import FRAGMENT_SCHEMA

    return pa.Table.from_pylist(rows, schema=FRAGMENT_SCHEMA)


def test_forensic_utils_lazy_imports_google_genai():
    """H2: Importing forensic_utils and retriever in a cold Python process must NOT import google.genai."""
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(CORE_DIR)!r}); "
        "import retriever; "
        "from plugins.datajack import forensic_utils; "
        "assert 'google.genai' not in sys.modules, f'Eagerly imported: {list(sys.modules)}'; "
        "print('LAZY_OK')"
    )
    res = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res.returncode == 0, res.stderr
    assert "LAZY_OK" in res.stdout


def test_warm_mcp_search_under_100ms_and_cartridge_cache_invalidation(tmp_path, monkeypatch):
    """H2 & #155: Warm MCP search with 200+ LanceDB chunks + mounted Parquet cartridge runs <100ms and caches ROMs."""
    import lance_backend
    import mcp_lancedb
    import retriever

    ws = tmp_path / "fast-proj"
    db_dir = ws / "joshua_os" / "memory_lance"
    cart_dir = ws / "joshua_os" / "archive" / "cartridges"
    cart_dir.mkdir(parents=True)

    vb = lance_backend.VectorBackend(path=str(db_dir))
    seed_frags = []
    for doc_i in range(40):
        for chunk_j in range(6):
            vec = [0.01] * 768
            vec[doc_i % 768] = 0.9
            seed_frags.append(
                {
                    "session_id": f"foundation-doc-{doc_i}.md",
                    "type": "foundation_knowledge",
                    "content": f"Document {doc_i} chunk {chunk_j} discusses Worktree Architecture and LanceDB performance.",
                    "timestamp": "2026-12-31T00:00:00Z",
                    "metadata": json.dumps({"chunk": chunk_j, "total": 6}),
                    "parent_id": None,
                    "source_db": f"doc-{doc_i}.md",
                    "vector": vec,
                }
            )
    vb.upsert_fragments(seed_frags)

    rom_path = cart_dir / "ext_guide.parquet"
    rom_tbl = _valid_cartridge_table(
        [
            {
                "fragment_id": 1,
                "session_id": "factory-ext.md",
                "type": "factory_export",
                "content": "Cartridge ROM V1 TokenAlpha about LanceDB architecture.",
                "timestamp": "2026-12-31T00:00:00Z",
                "metadata": json.dumps({"chunk": 0, "total": 1}),
                "parent_id": None,
                "source_db": "ext_guide.parquet",
                "vector": [0.2] * 768,
            }
        ]
    )
    pq.write_table(rom_tbl, str(rom_path))
    lance_backend.invalidate_cartridge_cache()
    lance_backend.invalidate_vector_backend_cache()

    qvec = [0.01] * 768
    qvec[0] = 0.9
    monkeypatch.setattr(retriever, "get_embedding", lambda *a, **k: qvec)

    fts_builds = []
    orig_rebuild = lance_backend.rebuild_fts_index

    def _counted_rebuild(tbl, col="content"):
        fts_builds.append(col)
        return orig_rebuild(tbl, col)

    monkeypatch.setattr(lance_backend, "rebuild_fts_index", _counted_rebuild)

    with patch("mcp_lancedb.os.getcwd", return_value=str(ws)):
        # Cold warmup call (mounts cartridge once)
        first_out = mcp_lancedb.search_lancedb("LanceDB architecture TokenAlpha", top_k=10)
        assert "Chunks: 240" in first_out
        assert len(fts_builds) == 1

        # 5 warm MCP queries: must NOT rebuild cartridge FTS and median latency must be <100ms
        samples_ms = []
        for _ in range(5):
            t0 = time.perf_counter()
            out = mcp_lancedb.search_lancedb("LanceDB architecture TokenAlpha", top_k=10)
            samples_ms.append((time.perf_counter() - t0) * 1000.0)
            assert "Chunks: 240" in out

        assert len(fts_builds) == 1, "Mounted Parquet cartridge FTS index must be cached across queries (#155)"
        median_ms = statistics.median(samples_ms)
        assert median_ms < 100.0, f"Expected warm MCP search <100ms, got median {median_ms:.1f}ms ({samples_ms})"

        # Updating Parquet cartridge on disk (new mtime/size) automatically invalidates cache
        rom_tbl_v2 = _valid_cartridge_table(
            [
                {
                    "fragment_id": 1,
                    "session_id": "factory-ext.md",
                    "type": "factory_export",
                    "content": "Cartridge ROM V2 UpdatedTokenOmega with extra payload bytes.",
                    "timestamp": "2026-12-31T01:00:00Z",
                    "metadata": json.dumps({"chunk": 0, "total": 1}),
                    "parent_id": None,
                    "source_db": "ext_guide.parquet",
                    "vector": [0.3] * 768,
                }
            ]
        )
        pq.write_table(rom_tbl_v2, str(rom_path))
        v2_out = mcp_lancedb.search_lancedb("UpdatedTokenOmega", top_k=5)
        assert "UpdatedTokenOmega" in v2_out
        assert len(fts_builds) == 2


def test_empty_fts_vector_fallback_offline_bm25_score_and_zero_stdout(tmp_path, capsys):
    """H3: Stopword/symbol queries fall back to vector search, FTS preserves _score > 0, and lance_backend emits 0 stdout."""
    import lance_backend

    db_dir = tmp_path / "rag_edge_db"
    vb = lance_backend.VectorBackend(path=str(db_dir))

    v_csharp = [0.0] * 768
    v_csharp[0] = 1.0
    v_other = [0.0] * 768
    v_other[1] = 1.0

    vb.upsert_fragments(
        [
            {
                "session_id": "doc-csharp",
                "type": "foundation_knowledge",
                "content": "DotNet language guide for C# developers and issue #1.",
                "metadata": json.dumps({"chunk": 0, "total": 1}),
                "source_db": "csharp.md",
                "vector": v_csharp,
            },
            {
                "session_id": "doc-rust",
                "type": "foundation_knowledge",
                "content": "Systems guide for Rust borrow checker.",
                "metadata": json.dumps({"chunk": 0, "total": 1}),
                "source_db": "rust.md",
                "vector": v_other,
            },
        ]
    )
    # Zero stdout during upsert_fragments (protects MCP stdio!)
    assert capsys.readouterr().out == ""

    # 1. Stopword / symbol queries produce empty fts_query -> must fall back to pure vector search without ValueError!
    for tricky_query in ("what is this?", "C#", "#1"):
        fts_q, _ = lance_backend.generate_tantivy_query(tricky_query)
        assert fts_q == ""
        hits = vb.search(v_csharp, tricky_query, top_k=2)
        assert len(hits) == 2
        assert hits[0]["session_id"] == "doc-csharp"
        assert hits[0]["score"] > hits[1]["score"] > 0.0

    # 2. Offline FTS search (query_vec=None) preserves real Tantivy BM25 _score > 0
    fts_hits = vb.search(None, "Rust borrow checker", top_k=5)
    assert len(fts_hits) == 1
    assert fts_hits[0]["session_id"] == "doc-rust"
    assert fts_hits[0]["score"] > 0.0

    # 3. Corrupt Parquet file in archive/cartridges logs warning to stderr, NEVER stdout
    cart_dir = tmp_path / "archive" / "cartridges"
    cart_dir.mkdir(parents=True)
    (cart_dir / "corrupt.parquet").write_bytes(b"not a parquet file")
    capsys.readouterr()
    _ = vb.search(None, "Rust", top_k=2)
    captured = capsys.readouterr()
    assert captured.out == "", f"lance_backend wrote to stdout: {captured.out!r}"


def test_sandwich_expansion_preserves_missed_content_and_uses_chunk_order(tmp_path):
    """H3: expand_sandwich_context never blanks missed rows and orders edited global_max+k chunks by metadata.chunk."""
    import lance_backend
    import retriever

    db_dir = tmp_path / "sandwich_db"
    vb = lance_backend.VectorBackend(path=str(db_dir))

    # 1. Mock/synthetic hit not present in LanceDB must keep its original content (never blanked to "")
    synthetic = [
        {
            "id": 99999,
            "session_id": "missing-session",
            "type": "foundation_knowledge",
            "content": "KeepOriginalContentOnMiss",
            "metadata": "{}",
            "parent_id": None,
            "score": 0.9,
            "filename": "AGENTS.md",
        }
    ]
    expanded_miss = retriever.expand_sandwich_context(synthetic, db_path=str(db_dir))
    assert len(expanded_miss) == 1
    assert expanded_miss[0]["content"] == "KeepOriginalContentOnMiss"

    # 2. Seed a 3-chunk document + another doc so global_max advances, then edit chunk 1 (gets fragment_id = global_max + 1)
    vec = [0.1] * 768
    vb.upsert_fragments(
        [
            {
                "session_id": "foundation-guide.md",
                "type": "foundation_knowledge",
                "content": "CHUNK_ZERO_START",
                "metadata": json.dumps({"chunk": 0, "total": 3}),
                "source_db": "guide.md",
                "vector": vec,
            },
            {
                "session_id": "foundation-guide.md",
                "type": "foundation_knowledge",
                "content": "CHUNK_ONE_ORIG",
                "metadata": json.dumps({"chunk": 1, "total": 3}),
                "source_db": "guide.md",
                "vector": vec,
            },
            {
                "session_id": "foundation-guide.md",
                "type": "foundation_knowledge",
                "content": "CHUNK_TWO_END",
                "metadata": json.dumps({"chunk": 2, "total": 3}),
                "source_db": "guide.md",
                "vector": vec,
            },
            {
                "session_id": "foundation-other.md",
                "type": "foundation_knowledge",
                "content": "UNRELATED_INTERLEAVED_DOC",
                "metadata": json.dumps({"chunk": 0, "total": 1}),
                "source_db": "other.md",
                "vector": vec,
            },
        ]
    )

    # Incremental update edits chunk 1 -> chunk 0 keeps id=1, chunk 2 keeps id=3, chunk 1 gets id=5!
    vb.upsert_fragments(
        [
            {
                "session_id": "foundation-guide.md",
                "type": "foundation_knowledge",
                "content": "CHUNK_ZERO_START",
                "metadata": json.dumps({"chunk": 0, "total": 3}),
                "source_db": "guide.md",
                "vector": vec,
            },
            {
                "session_id": "foundation-guide.md",
                "type": "foundation_knowledge",
                "content": "CHUNK_ONE_EDITED",
                "metadata": json.dumps({"chunk": 1, "total": 3}),
                "source_db": "guide.md",
                "vector": vec,
            },
            {
                "session_id": "foundation-guide.md",
                "type": "foundation_knowledge",
                "content": "CHUNK_TWO_END",
                "metadata": json.dumps({"chunk": 2, "total": 3}),
                "source_db": "guide.md",
                "vector": vec,
            },
        ]
    )

    hits = vb.search(None, "CHUNK_ONE_EDITED", top_k=3)
    assert len(hits) >= 1
    assert hits[0]["content"] == "CHUNK_ONE_EDITED"
    assert hits[0]["id"] > 3  # Non-contiguous fragment_id (6 > chunk_2's id=3) after incremental upsert!

    stitched = retriever.expand_sandwich_context(hits, db_path=str(db_dir))
    assert len(stitched) == 1
    assert stitched[0]["content"] == "CHUNK_ZERO_START\n\n---\n\nCHUNK_ONE_EDITED\n\n---\n\nCHUNK_TWO_END"


def test_mcp_freshness_checks_indexed_docs_and_ignores_lance_lock(tmp_path):
    """M6 / #187: _count_lance_rows returns real row count and _get_db_freshness ignores .lance.lock & HANDOFF.md."""
    import lance_backend
    import mcp_lancedb

    ws = tmp_path / "fresh-proj"
    (ws / "joshua_os" / "joshua_os_docs").mkdir(parents=True)
    db_dir = ws / "joshua_os" / "memory_lance"

    vb = lance_backend.VectorBackend(path=str(db_dir))
    vb.upsert_fragments(
        [
            {
                "session_id": "foundation-AGENTS.md",
                "type": "foundation_knowledge",
                "content": "Indexed rule one",
                "source_db": "AGENTS.md",
                "vector": [0.2] * 768,
            },
            {
                "session_id": "foundation-AGENTS.md",
                "type": "foundation_knowledge",
                "content": "Indexed rule two",
                "source_db": "AGENTS.md",
                "vector": [0.3] * 768,
            },
        ]
    )

    # Backdate all real LanceDB files to 2 hours ago, but touch .lance.lock to 'now' -> Indexed must STILL say 2h ago!
    old_ts = time.time() - 7200
    for root, dirs, files in os.walk(db_dir):
        for fn in files:
            os.utime(os.path.join(root, fn), (old_ts, old_ts))
        for dn in dirs:
            os.utime(os.path.join(root, dn), (old_ts, old_ts))
    os.utime(db_dir, (old_ts, old_ts))
    lock_file = db_dir / ".lance.lock"
    lock_file.write_bytes(b"\x00")  # current mtime

    # Touching unindexed HANDOFF.md must NOT mark DB stale
    (ws / "HANDOFF.md").write_text("# Unindexed handoff\n", encoding="utf-8")
    meta1 = mcp_lancedb._get_db_freshness(str(db_dir), workspace_path=str(ws))
    assert meta1["chunks"] == 2
    assert meta1["indexed_age"] == "2h ago"
    assert meta1["stale"] is False

    # Touching an indexed manual under joshua_os/joshua_os_docs/ MUST mark DB stale
    (ws / "joshua_os" / "joshua_os_docs" / "GUIDE.md").write_text("# Updated manual\n", encoding="utf-8")
    meta2 = mcp_lancedb._get_db_freshness(str(db_dir), workspace_path=str(ws))
    assert meta2["chunks"] == 2
    assert meta2["stale"] is True


def test_windows_lock_helper_retries_lk_nblck_with_60s_backoff(tmp_path):
    """M6: _acquire_windows_file_lock retries LK_NBLCK before succeeding or timing out at deadline."""
    import lance_backend

    f = tmp_path / ".lance.lock"
    f.write_bytes(b"\x00")

    class FakeMsvcrt:
        LK_NBLCK = 2

        def __init__(self, fail_times: int):
            self.fail_times = fail_times
            self.calls = 0

        def locking(self, _fd, mode, nbytes):
            assert mode == self.LK_NBLCK
            assert nbytes == 1
            self.calls += 1
            if self.calls <= self.fail_times:
                raise OSError("locked")

    now = [0.0]

    def _fake_sleep(dt):
        now[0] += dt

    def _fake_clock():
        return now[0]

    with open(f, "r+b") as fh:
        flaky = FakeMsvcrt(fail_times=4)
        lance_backend._acquire_windows_file_lock(
            flaky,
            fh.fileno(),
            timeout_sec=60.0,
            sleep_fn=_fake_sleep,
            clock_fn=_fake_clock,
        )
        assert flaky.calls == 5

        now[0] = 0.0
        stuck = FakeMsvcrt(fail_times=999999)
        with pytest.raises(OSError):
            lance_backend._acquire_windows_file_lock(
                stuck,
                fh.fileno(),
                timeout_sec=60.0,
                sleep_fn=_fake_sleep,
                clock_fn=_fake_clock,
            )
        assert now[0] >= 60.0


def test_datajack_schema_validation_exact_unplug_and_fail_closed_bake(tmp_path, monkeypatch):
    """M6: jack-in rejects invalid Parquet schemas, unplug refuses ambiguous prefix deletes, bake fails closed on drops."""
    from plugins.datajack import aim_bake, aim_exchange

    os_dir = tmp_path / "joshua_os"
    (os_dir / "archive" / "cartridges").mkdir(parents=True)
    monkeypatch.setattr(aim_exchange, "AIM_ROOT", str(os_dir))

    # 1. Corrupt & wrong-dim Parquet files must fail closed on import
    bad_dim = tmp_path / "wrong_dim.parquet"
    pq.write_table(
        pa.table(
            {
                "fragment_id": [1],
                "session_id": ["s1"],
                "type": ["factory_export"],
                "content": ["bad dim"],
                "vector": [[0.1] * 384],
            }
        ),
        str(bad_dim),
    )
    with pytest.raises(SystemExit) as exc_bad:
        aim_exchange.import_cartridge(str(bad_dim))
    assert exc_bad.value.code == 1
    assert not (os_dir / "archive" / "cartridges" / "wrong_dim.parquet").exists()

    # 2. Mount two sibling cartridges sharing prefix 'python' and verify prefix 'py' / 'python' safety
    for name in ("python.parquet", "python-asyncio.parquet"):
        src = tmp_path / name
        pq.write_table(
            _valid_cartridge_table(
                [
                    {
                        "fragment_id": 1,
                        "session_id": f"s-{name}",
                        "type": "factory_export",
                        "content": f"Content for {name}",
                        "timestamp": "2026-12-31T00:00:00Z",
                        "metadata": "{}",
                        "parent_id": None,
                        "source_db": name,
                        "vector": [0.2] * 768,
                    }
                ]
            ),
            str(src),
        )
        aim_exchange.import_cartridge(str(src))

    # Ambiguous prefix 'py' refuses to delete either file!
    with pytest.raises(SystemExit) as exc_pfx:
        aim_exchange.unplug_cartridge("py")
    assert exc_pfx.value.code == 1
    assert (os_dir / "archive" / "cartridges" / "python.parquet").exists()
    assert (os_dir / "archive" / "cartridges" / "python-asyncio.parquet").exists()

    # Exact stem 'python' removes ONLY python.parquet, leaving python-asyncio.parquet untouched!
    aim_exchange.unplug_cartridge("python")
    assert not (os_dir / "archive" / "cartridges" / "python.parquet").exists()
    assert (os_dir / "archive" / "cartridges" / "python-asyncio.parquet").exists()

    # 3. aim_bake fails closed (rc=1, no output file) if any chunk returns None or zero vector
    raw_docs = tmp_path / "raw_docs"
    raw_docs.mkdir()
    (raw_docs / "guide.md").write_text(
        "# Part 1\n" + ("alpha beta gamma " * 55) + "\n\n# Part 2\n" + ("delta epsilon zeta " * 55),
        encoding="utf-8",
    )
    out_rom = tmp_path / "baked.parquet"

    from plugins.datajack import forensic_utils

    call_idx = [0]

    def _flaky_embed(_text, **_kw):
        call_idx[0] += 1
        return [0.5] * 768 if call_idx[0] == 1 else None

    monkeypatch.setattr(forensic_utils, "_resolve_active_embedding_settings", lambda *a, **k: ("openai-compat", "m", "http://x"))
    monkeypatch.setattr(forensic_utils, "get_embedding", _flaky_embed)
    with pytest.raises(SystemExit) as exc_bake:
        aim_bake.bake_cartridge(str(raw_docs), str(out_rom))
    assert exc_bake.value.code == 1
    assert not out_rom.exists()


def test_audit_roadmap_excluded_from_audit_glob():
    """M6: Historical roadmap packet must not match artifacts/AUDIT_*.md foundation auto-ingest glob."""
    matched = [
        os.path.basename(p)
        for p in glob.glob(os.path.join(str(REPO_ROOT), "artifacts", "AUDIT_*.md"))
    ]
    assert "AUDIT_ROADMAP_2026-11-26.md" not in matched
    assert (REPO_ROOT / "artifacts" / "ROADMAP_2026-11-26.md").is_file()
