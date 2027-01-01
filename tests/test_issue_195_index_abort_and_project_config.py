"""TDD regression suite for Issue #195 (closes #157, pairs with #176):
1. Offline or transient mid-run embedding failures in `aim index` abort BEFORE mutating LanceDB
   (never deleting edited chunks or printing [SUCCESS]).
2. Shared MCP engine / `retriever.perform_search_internal()` dynamically loads per-project
   `<workspace>/joshua_os/.aim_core/CONFIG.json` (including `AIM_MEMORY_DB` overrides) without
   mutating global `CONFIG` or rewriting target `CONFIG.json` files on disk.
3. `_load_existing_vector_map()` keys vectors on `(session_id, sha256, embed_model)`, records
   `embed_model` in fragment `metadata`, blocks model mixing unless `--reembed` is passed, and
   exposes `aim index --reembed` via CLI.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "joshua_os" / ".aim_core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))


def _make_two_chunk_markdown(chunk1_token: str, chunk2_token: str) -> str:
    para1 = f"# Section One\n{chunk1_token} " + ("alpha beta gamma delta " * 45)
    para2 = f"## Section Two\n{chunk2_token} " + ("epsilon zeta eta theta " * 45)
    return f"{para1.strip()}\n\n{para2.strip()}\n"


def test_offline_and_transient_outage_abort_before_deleting_edited_chunks(tmp_path, monkeypatch, capsys):
    """C5: Offline or mid-run embedding failure must NEVER purge previously indexed edited chunks."""
    import bootstrap_brain
    from lance_backend import VectorBackend

    proj = tmp_path / "proj"
    os_root = proj / "joshua_os"
    (proj / "memory-wiki").mkdir(parents=True)
    (os_root / "joshua_os_docs").mkdir(parents=True)
    (os_root / "foundry").mkdir(parents=True)

    agents_md = proj / "AGENTS.md"
    wiki_md = proj / "memory-wiki" / "architecture.md"
    agents_md.write_text("# Root Constitution\nKeepAgentsIntactToken\n", encoding="utf-8")
    wiki_md.write_text(_make_two_chunk_markdown("OriginalChunkOneToken", "OriginalChunkTwoToken"), encoding="utf-8")

    db_dir = os_root / "memory_lance"
    monkeypatch.setattr(bootstrap_brain, "PROJECT_ROOT", str(proj))
    monkeypatch.setattr(bootstrap_brain, "AIM_ROOT", str(os_root))

    # 1. Online initial index writes 3 non-zero fragments (1 AGENTS.md + 2 wiki chunks)
    monkeypatch.setattr(bootstrap_brain, "verify_embedding_engine", lambda: True)
    monkeypatch.setattr(bootstrap_brain, "get_embedding", lambda text, **kw: [0.25] * 768)
    bootstrap_brain.bootstrap_foundation(db_path=str(db_dir))
    capsys.readouterr()

    vb = VectorBackend(path=str(db_dir))
    initial_rows = vb.get_table().to_arrow().to_pylist()
    assert len(initial_rows) == 3
    assert any("OriginalChunkTwoToken" in r["content"] for r in initial_rows)

    # 2. Edit chunk 2 of wiki_md while embeddings are OFFLINE -> must abort BEFORE upsert_fragments!
    wiki_md.write_text(_make_two_chunk_markdown("OriginalChunkOneToken", "EditedChunkTwoToken"), encoding="utf-8")
    monkeypatch.setattr(bootstrap_brain, "verify_embedding_engine", lambda: False)
    monkeypatch.setattr(bootstrap_brain, "get_embedding", lambda text, **kw: None)

    with pytest.raises(SystemExit) as excinfo:
        bootstrap_brain.bootstrap_foundation(db_path=str(db_dir))
    assert excinfo.value.code == 1
    captured = capsys.readouterr()
    assert "[SUCCESS] Bootstrap complete." not in captured.out
    assert "Aborting before mutating LanceDB" in captured.err

    after_offline_rows = vb.get_table().to_arrow().to_pylist()
    assert len(after_offline_rows) == 3, "Offline index must not delete edited chunks from LanceDB!"
    assert any("OriginalChunkTwoToken" in r["content"] for r in after_offline_rows)
    assert any("OriginalChunkOneToken" in r["content"] for r in after_offline_rows)

    # 3. Transient mid-run outage (verify_embedding_engine succeeds, then get_embedding fails on edited chunk)
    monkeypatch.setattr(bootstrap_brain, "verify_embedding_engine", lambda: True)

    def _flaky_embed(text, **kw):
        if "EditedChunkTwoToken" in text:
            return None
        return [0.25] * 768

    monkeypatch.setattr(bootstrap_brain, "get_embedding", _flaky_embed)
    with pytest.raises(SystemExit) as excinfo_mid:
        bootstrap_brain.bootstrap_foundation(db_path=str(db_dir))
    assert excinfo_mid.value.code == 1
    captured_mid = capsys.readouterr()
    assert "[SUCCESS] Bootstrap complete." not in captured_mid.out

    after_flaky_rows = vb.get_table().to_arrow().to_pylist()
    assert len(after_flaky_rows) == 3, "Mid-run transient embedding failure must leave existing rows intact!"
    assert any("OriginalChunkTwoToken" in r["content"] for r in after_flaky_rows)

    # 4. Same guarantee on custom `--dir` partial indexing
    custom_dir = proj / "custom_docs"
    custom_dir.mkdir()
    cfile = custom_dir / "sop.md"
    cfile.write_text(_make_two_chunk_markdown("CustomOneToken", "CustomTwoOrigToken"), encoding="utf-8")
    monkeypatch.setattr(bootstrap_brain, "get_embedding", lambda text, **kw: [0.33] * 768)
    bootstrap_brain.bootstrap_foundation(target_dir=str(custom_dir), db_path=str(db_dir))

    cfile.write_text(_make_two_chunk_markdown("CustomOneToken", "CustomTwoEditedToken"), encoding="utf-8")
    monkeypatch.setattr(bootstrap_brain, "verify_embedding_engine", lambda: False)
    monkeypatch.setattr(bootstrap_brain, "get_embedding", lambda text, **kw: None)
    with pytest.raises(SystemExit) as exc_dir:
        bootstrap_brain.bootstrap_foundation(target_dir=str(custom_dir), db_path=str(db_dir))
    assert exc_dir.value.code == 1
    custom_rows = [
        r for r in vb.get_table().to_arrow().to_pylist() if r["session_id"].startswith("expert-custom_docs/")
    ]
    assert len(custom_rows) == 2
    assert any("CustomTwoOrigToken" in r["content"] for r in custom_rows)


def test_embed_model_metadata_cache_key_and_reembed_guard(tmp_path, monkeypatch):
    """AIM-RAG-03 / #157: metadata stores embed_model, cache keys on provider:model, and model switch requires --reembed."""
    import bootstrap_brain
    from lance_backend import VectorBackend
    from plugins.datajack import forensic_utils

    proj = tmp_path / "proj"
    os_root = proj / "joshua_os"
    (proj / "memory-wiki").mkdir(parents=True)
    (os_root / "joshua_os_docs").mkdir(parents=True)
    (os_root / "foundry").mkdir(parents=True)
    (proj / "AGENTS.md").write_text("# Root\nModelCacheVerificationToken\n", encoding="utf-8")

    db_dir = os_root / "memory_lance"
    monkeypatch.setattr(bootstrap_brain, "PROJECT_ROOT", str(proj))
    monkeypatch.setattr(bootstrap_brain, "AIM_ROOT", str(os_root))
    monkeypatch.setattr(bootstrap_brain, "verify_embedding_engine", lambda: True)

    calls: list[str] = []
    monkeypatch.setattr(forensic_utils, "PROVIDER_TYPE", "local")
    monkeypatch.setattr(forensic_utils, "PROVIDER_MODEL", "nomic-embed-text")
    monkeypatch.setattr(
        bootstrap_brain,
        "get_embedding",
        lambda text, **kw: (calls.append("local"), [0.11] * 768)[1],
    )

    bootstrap_brain.bootstrap_foundation(db_path=str(db_dir))
    assert len(calls) == 1

    vb = VectorBackend(path=str(db_dir))
    rows = vb.get_table().to_arrow().to_pylist()
    assert len(rows) == 1
    meta = json.loads(rows[0]["metadata"])
    assert meta["embed_model"] == "local:nomic-embed-text"
    assert meta["embed_dim"] == 768

    # Verify _load_existing_vector_map keys strictly by 3-tuple (session_id, sha256, embed_model)
    vmap = bootstrap_brain._load_existing_vector_map(vb)
    assert ("foundation-AGENTS.md", meta["sha256"], "local:nomic-embed-text") in vmap
    assert ("foundation-AGENTS.md", meta["sha256"], "google:gemini-embedding-001") not in vmap

    # Switching model without --reembed fails closed before mutating LanceDB (#157)
    monkeypatch.setattr(forensic_utils, "PROVIDER_TYPE", "google")
    monkeypatch.setattr(forensic_utils, "PROVIDER_MODEL", "gemini-embedding-001")
    monkeypatch.setattr(
        bootstrap_brain,
        "get_embedding",
        lambda text, **kw: (calls.append("google"), [0.77] * 768)[1],
    )
    with pytest.raises(SystemExit) as excinfo:
        bootstrap_brain.bootstrap_foundation(db_path=str(db_dir), reembed=False)
    assert excinfo.value.code == 1
    rows_unchanged = vb.get_table().to_arrow().to_pylist()
    assert json.loads(rows_unchanged[0]["metadata"])["embed_model"] == "local:nomic-embed-text"
    assert abs(rows_unchanged[0]["vector"][0] - 0.11) < 1e-5

    # Passing reembed=True rebuilds all vectors cleanly under the new model
    bootstrap_brain.bootstrap_foundation(db_path=str(db_dir), reembed=True)
    rows_rebuilt = vb.get_table().to_arrow().to_pylist()
    assert len(rows_rebuilt) == 1
    assert json.loads(rows_rebuilt[0]["metadata"])["embed_model"] == "google:gemini-embedding-001"
    assert abs(rows_rebuilt[0]["vector"][0] - 0.77) < 1e-5


def test_shared_mcp_engine_loads_per_project_config_json_dynamically(tmp_path, monkeypatch):
    """H1 / #176: MCP queries dynamically resolve `<workspace>/joshua_os/.aim_core/CONFIG.json` without mutating disk."""
    import mcp_lancedb
    from lance_backend import VectorBackend
    from plugins.datajack import forensic_utils

    # Project A uses OpenAI-compat custom endpoint
    proj_a = tmp_path / "proj-openai"
    cfg_a_path = proj_a / "joshua_os" / ".aim_core" / "CONFIG.json"
    cfg_a_path.parent.mkdir(parents=True)
    orig_cfg_a = {
        "paths": {
            "project_root": str(proj_a),
            "os_root": str(proj_a / "joshua_os"),
            "aim_root": str(proj_a / "joshua_os"),
        },
        "models": {
            "embedding_provider": "openai-compat",
            "embedding": "text-embedding-3-small",
            "embedding_endpoint": "http://127.0.0.1:19999/v1/embeddings",
        },
    }
    cfg_a_path.write_text(json.dumps(orig_cfg_a, indent=2), encoding="utf-8")
    cfg_a_before_bytes = cfg_a_path.read_bytes()

    db_a = proj_a / "joshua_os" / "memory_lance"
    vb_a = VectorBackend(path=str(db_a))
    vb_a.upsert_fragments(
        [
            {
                "session_id": "foundation-AGENTS.md",
                "type": "foundation_knowledge",
                "content": "OpenAI project memory fragment UniqueAlphaToken",
                "source_db": "AGENTS.md",
                "metadata": json.dumps({"embed_model": "openai-compat:text-embedding-3-small"}),
                "vector": [0.5] * 768,
            }
        ]
    )

    # Project B uses Google Gemini embeddings (tested via AIM_MEMORY_DB override too — #176)
    proj_b = tmp_path / "proj-google"
    cfg_b_path = proj_b / "joshua_os" / ".aim_core" / "CONFIG.json"
    cfg_b_path.parent.mkdir(parents=True)
    cfg_b_path.write_text(
        json.dumps(
            {
                "models": {
                    "embedding_provider": "google",
                    "embedding": "gemini-embedding-001",
                }
            }
        ),
        encoding="utf-8",
    )
    db_b = proj_b / "custom_db_dir"
    vb_b = VectorBackend(path=str(db_b))
    vb_b.upsert_fragments(
        [
            {
                "session_id": "foundation-AGENTS.md",
                "type": "foundation_knowledge",
                "content": "Google project memory fragment UniqueBetaToken",
                "source_db": "AGENTS.md",
                "metadata": json.dumps({"embed_model": "google:gemini-embedding-001"}),
                "vector": [0.5] * 768,
            }
        ]
    )

    seen_http: list[tuple[str, dict]] = []
    mock_oa_resp = MagicMock()
    mock_oa_resp.raise_for_status.return_value = None
    mock_oa_resp.json.return_value = {"data": [{"embedding": [0.5] * 768}]}

    def _fake_post(url, **kwargs):
        seen_http.append((url, kwargs.get("json", {})))
        return mock_oa_resp

    fake_genai_client = MagicMock()
    fake_genai_client.models.embed_content.return_value = SimpleNamespace(
        embeddings=[SimpleNamespace(values=[0.5] * 768)]
    )

    monkeypatch.setattr(forensic_utils.requests, "post", _fake_post)
    monkeypatch.setattr(forensic_utils.keyring, "get_password", lambda _svc, _key: "test-key")

    with patch.object(forensic_utils.genai, "Client", return_value=fake_genai_client):
        # Query 1: workspace=proj_a -> must hit OpenAI-compat custom endpoint, NOT local Ollama!
        with patch("mcp_lancedb.os.getcwd", return_value=str(proj_a)):
            out_a = mcp_lancedb.search_lancedb("UniqueAlphaToken", top_k=3)
        assert "UniqueAlphaToken" in out_a
        assert len(seen_http) == 1
        assert seen_http[0][0] == "http://127.0.0.1:19999/v1/embeddings"
        assert seen_http[0][1]["model"] == "text-embedding-3-small"
        # CONFIG.json on disk must NEVER be rewritten by shared MCP engine path remapping!
        assert cfg_a_path.read_bytes() == cfg_a_before_bytes

        # Query 2: AIM_MEMORY_DB=db_b from $HOME -> must walk up to proj_b CONFIG.json and invoke Google Gemini!
        with patch("mcp_lancedb.os.getcwd", return_value=os.path.expanduser("~")), patch.dict(
            os.environ, {"AIM_MEMORY_DB": str(db_b)}
        ):
            out_b = mcp_lancedb.search_lancedb("UniqueBetaToken", top_k=3)
        assert "UniqueBetaToken" in out_b
        assert fake_genai_client.models.embed_content.call_count == 1
        assert fake_genai_client.models.embed_content.call_args[1]["model"] == "gemini-embedding-001"


def test_aim_index_subprocess_offline_preserves_existing_db_and_exposes_reembed(tmp_path):
    """Unmocked subprocess CLI test: offline `aim index` exits 1 without deleting pre-indexed LanceDB rows."""
    from lance_backend import VectorBackend

    # 1. Verify `--reembed` flag is exposed on `aim index --help`
    help_res = subprocess.run(
        [sys.executable, str(CORE_DIR / "aim_cli.py"), "index", "--help"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert help_res.returncode == 0, help_res.stderr
    assert "--reembed" in help_res.stdout

    # 2. Build a standalone consumer project pointing at a dead local port (127.0.0.1:9)
    proj = tmp_path / "subproc-proj"
    os_root = proj / "joshua_os"
    (os_root / ".aim_core").mkdir(parents=True)
    (proj / "memory-wiki").mkdir(parents=True)
    (proj / "AGENTS.md").write_text("# Agents\nSubprocOriginalAgentsToken\n", encoding="utf-8")
    (proj / "memory-wiki" / "note.md").write_text("# Note\nSubprocEditedNoteToken\n", encoding="utf-8")

    (os_root / ".aim_core" / "CONFIG.json").write_text(
        json.dumps(
            {
                "models": {
                    "embedding_provider": "local",
                    "embedding": "nomic-embed-text",
                    "embedding_endpoint": "http://127.0.0.1:9/api/embeddings",
                }
            }
        ),
        encoding="utf-8",
    )

    db_dir = os_root / "memory_lance"
    vb = VectorBackend(path=str(db_dir))
    vb.upsert_fragments(
        [
            {
                "session_id": "foundation-AGENTS.md",
                "type": "foundation_knowledge",
                "content": "# Agents\nSubprocOriginalAgentsToken\n",
                "source_db": "AGENTS.md",
                "metadata": json.dumps({"embed_model": "local:nomic-embed-text"}),
                "vector": [0.44] * 768,
            },
            {
                "session_id": "foundation-memory-wiki/note.md",
                "type": "foundation_knowledge",
                "content": "# Note\nSubprocPriorIndexedNoteToken\n",
                "source_db": "memory-wiki/note.md",
                "metadata": json.dumps({"embed_model": "local:nomic-embed-text"}),
                "vector": [0.44] * 768,
            },
        ]
    )

    proc = subprocess.run(
        [sys.executable, str(CORE_DIR / "bootstrap_brain.py")],
        cwd=str(proj),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 1
    assert "[SUCCESS] Bootstrap complete." not in proc.stdout

    surviving = VectorBackend(path=str(db_dir)).get_table().to_arrow().to_pylist()
    assert len(surviving) == 2
    assert any("SubprocPriorIndexedNoteToken" in r["content"] for r in surviving)
