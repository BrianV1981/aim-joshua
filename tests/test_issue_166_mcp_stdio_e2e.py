"""Real unmocked `stdio` MCP client integration tests for `mcp_lancedb.py` (Issue #166).

Spawns `joshua_os/.aim_core/mcp_lancedb.py` over a real `stdio` subprocess transport
via `fastmcp.Client` + `StdioTransport` (zero mocks on `retriever.perform_search`)
and verifies:
1. Full JSON-RPC `stdio` handshake, tool listing (`search_lancedb` + `recall_memory`),
   real temp LanceDB + `history.db` retrieval, and `DB:` / `Chunks:` / `Sessions:` provenance.
2. Strict fail-closed `[NO PROJECT MEMORY DB]` behavior when spawned from `$HOME` or an
   unindexed workspace (never borrowing sibling project databases).
3. Opt-in `AIM_UMBRELLA_SCAN=1` multi-project federation and `AIM_MEMORY_DB` explicit override.
"""
from __future__ import annotations

import asyncio
import gc
import json
import os
from pathlib import Path
import sys

from cryptography.fernet import Fernet

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "joshua_os" / ".aim_core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

MCP_SCRIPT = str(CORE_DIR / "mcp_lancedb.py")


def _tool_text(call_result) -> str:
    """Extract unescaped text blocks from FastMCP `CallToolResult` across POSIX & Windows."""
    parts = [getattr(block, "text", str(block)) for block in getattr(call_result, "content", []) or []]
    return "\n".join(parts) if parts else str(call_result)


def _seed_real_project_lance_and_session(
    project_dir: Path,
    *,
    doc_phrase: str,
    session_phrase: str | None = None,
) -> Path:
    """Create a real on-disk LanceDB table (and optional sealed session history.db) under `project_dir`."""
    import blackbox_vault
    import lance_backend

    os_dir = project_dir / "joshua_os"
    core_dir = os_dir / ".aim_core"
    lance_dir = os_dir / "memory_lance"
    core_dir.mkdir(parents=True, exist_ok=True)

    # Configure lexical-compatible local config & isolated file key
    key_path = core_dir / "stdio_test.key"
    key_path.write_bytes(Fernet.generate_key())
    (core_dir / "CONFIG.json").write_text(
        json.dumps(
            {
                "models": {
                    "embedding_provider": "local",
                    "embedding": "nomic-embed-text",
                    # Unreachable loopback port so stdio server exercises deterministic lexical BM25 without external network
                    "embedding_endpoint": "http://127.0.0.1:1/api/embeddings",
                },
                "settings": {
                    "blackbox_enabled": True,
                    "blackbox_key_path": str(key_path),
                },
            }
        ),
        encoding="utf-8",
    )

    vb = lance_backend.VectorBackend(path=str(lance_dir))
    vb.upsert_fragments(
        [
            {
                "session_id": "foundation-AGENTS.md",
                "type": "foundation_knowledge",
                "content": f"Project sovereign architecture rule with marker {doc_phrase} for stdio verification.",
                "timestamp": "2027-01-01T00:00:00Z",
                "metadata": json.dumps(
                    {
                        "source": "AGENTS.md",
                        "chunk": 0,
                        "total": 1,
                        "embed_model": "lexical:bm25",
                        "embed_dim": 768,
                    }
                ),
                "parent_id": None,
                "source_db": "AGENTS.md",
                "vector": [0.0] * 768,
            }
        ],
        compact_immediate=False,
    )
    lance_backend.invalidate_vector_backend_cache(str(lance_dir))

    if session_phrase:
        old_kr = getattr(blackbox_vault, "keyring", None)
        blackbox_vault.keyring = None
        try:
            transcript = (
                json.dumps({"role": "user", "content": f"Audit stdio session {session_phrase}"})
                + "\n"
                + json.dumps({"role": "assistant", "content": f"Verified stdio recall phrase {session_phrase}."})
                + "\n"
            ).encode("utf-8")
            assert blackbox_vault.vault_session(
                "memory://stdio-e2e.jsonl",
                session_id="stdio-session-01",
                vessel_root=str(project_dir),
                reason="reincarnate",
                raw_bytes=transcript,
            )
        finally:
            blackbox_vault.keyring = old_kr

    gc.collect()
    return lance_dir


def _base_stdio_env(tmp_path: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["AIM_NO_TELEMETRY"] = "1"
    env["AIM_LOG_PATH"] = str(tmp_path / "stdio_aim.log")
    env["PYTHON_KEYRING_BACKEND"] = "keyring.backends.fail.Keyring"
    env.pop("AIM_MEMORY_DB", None)
    env.pop("AIM_WORKSPACE_ROOT", None)
    env.pop("AIM_UMBRELLA_SCAN", None)
    if extra:
        env.update(extra)
    return env


def test_stdio_mcp_handshake_query_and_db_provenance(tmp_path):
    """#166: Spawn `mcp_lancedb.py` over stdio, verify tool discovery, and assert `DB:` provenance + unified recall."""
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    proj = tmp_path / "stdio-project"
    expected_db = _seed_real_project_lance_and_session(
        proj,
        doc_phrase="STDIO_LANCE_MARKER_4242",
        session_phrase="STDIO_SESSION_MARKER_4242",
    )
    env = _base_stdio_env(tmp_path)

    async def _run() -> None:
        transport = StdioTransport(
            command=sys.executable,
            args=[MCP_SCRIPT],
            env=env,
            cwd=str(proj),
            keep_alive=False,
        )
        async with Client(transport) as client:
            tools = await client.list_tools()
            tool_names = {t.name for t in tools}
            assert "search_lancedb" in tool_names
            assert "recall_memory" in tool_names

            res_lance = _tool_text(
                await client.call_tool("search_lancedb", {"query": "STDIO_LANCE_MARKER_4242", "top_k": 5})
            )
            assert f"DB: {expected_db}" in res_lance
            assert "Chunks: 1" in res_lance
            assert "Sessions: 1" in res_lance
            assert "STDIO_LANCE_MARKER_4242" in res_lance

            res_alias = _tool_text(
                await client.call_tool("recall_memory", {"query": "STDIO_SESSION_MARKER_4242", "top_k": 5})
            )
            assert f"DB: {expected_db}" in res_alias
            assert "STDIO_SESSION_MARKER_4242" in res_alias
            assert "[Session:" in res_alias

    asyncio.run(_run())


def test_stdio_mcp_fails_closed_from_home_and_unindexed_workspace(tmp_path):
    """#166: Spawned from `$HOME` or an unindexed folder over stdio, `search_lancedb` must fail closed."""
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    fake_home = tmp_path / "fake-home"
    fake_home.mkdir(parents=True)
    # Seed a child project inside $HOME to prove $HOME cwd NEVER borrows child DBs
    _seed_real_project_lance_and_session(fake_home / "child-repo", doc_phrase="HOME_CHILD_PHRASE_8888")

    home_env = _base_stdio_env(
        tmp_path,
        {
            "HOME": str(fake_home),
            "USERPROFILE": str(fake_home),
            "AIM_UMBRELLA_SCAN": "1",  # Even with AIM_UMBRELLA_SCAN=1, $HOME must refuse umbrella scan!
        },
    )

    unindexed = tmp_path / "unindexed-repo"
    unindexed.mkdir()
    unindexed_env = _base_stdio_env(tmp_path)

    async def _run() -> None:
        home_transport = StdioTransport(
            command=sys.executable,
            args=[MCP_SCRIPT],
            env=home_env,
            cwd=str(fake_home),
            keep_alive=False,
        )
        async with Client(home_transport) as client:
            out_home = _tool_text(await client.call_tool("search_lancedb", {"query": "HOME_CHILD_PHRASE_8888"}))
            assert "[NO PROJECT MEMORY DB]" in out_home
            assert "$HOME or a filesystem root" in out_home
            assert "HOME_CHILD_PHRASE_8888" not in out_home

        empty_transport = StdioTransport(
            command=sys.executable,
            args=[MCP_SCRIPT],
            env=unindexed_env,
            cwd=str(unindexed),
            keep_alive=False,
        )
        async with Client(empty_transport) as client:
            out_empty = _tool_text(await client.call_tool("search_lancedb", {"query": "architecture"}))
            assert "[NO PROJECT MEMORY DB]" in out_empty

    asyncio.run(_run())


def test_stdio_mcp_umbrella_opt_in_and_explicit_memory_db(tmp_path):
    """#166: Over real stdio, umbrella parent fails closed by default and federates only when AIM_UMBRELLA_SCAN=1."""
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    umbrella = tmp_path / "umbrella-workspace"
    alpha_db = _seed_real_project_lance_and_session(
        umbrella / "svc-alpha",
        doc_phrase="SHARED_UMBRELLA_PHRASE_ALPHA",
    )
    _seed_real_project_lance_and_session(
        umbrella / "svc-beta",
        doc_phrase="SHARED_UMBRELLA_PHRASE_BETA",
    )

    async def _run() -> None:
        # 1. Default (AIM_UMBRELLA_SCAN unset) -> fails closed
        off_transport = StdioTransport(
            command=sys.executable,
            args=[MCP_SCRIPT],
            env=_base_stdio_env(tmp_path),
            cwd=str(umbrella),
            keep_alive=False,
        )
        async with Client(off_transport) as client:
            out_off = _tool_text(await client.call_tool("search_lancedb", {"query": "SHARED_UMBRELLA_PHRASE"}))
            assert "[NO PROJECT MEMORY DB]" in out_off

        # 2. Opt-in AIM_UMBRELLA_SCAN=1 -> queries immediate child project DBs read-only
        on_transport = StdioTransport(
            command=sys.executable,
            args=[MCP_SCRIPT],
            env=_base_stdio_env(tmp_path, {"AIM_UMBRELLA_SCAN": "1"}),
            cwd=str(umbrella),
            keep_alive=False,
        )
        async with Client(on_transport) as client:
            out_on = _tool_text(await client.call_tool("search_lancedb", {"query": "SHARED_UMBRELLA_PHRASE", "top_k": 10}))
            assert "DB: [umbrella] svc-alpha, svc-beta" in out_on
            assert "[svc-alpha]" in out_on
            assert "[svc-beta]" in out_on

        # 3. Explicit AIM_MEMORY_DB override from an unrelated empty working directory
        scratch = tmp_path / "scratch-caller"
        scratch.mkdir()
        override_transport = StdioTransport(
            command=sys.executable,
            args=[MCP_SCRIPT],
            env=_base_stdio_env(tmp_path, {"AIM_MEMORY_DB": str(alpha_db)}),
            cwd=str(scratch),
            keep_alive=False,
        )
        async with Client(override_transport) as client:
            out_ovr = _tool_text(await client.call_tool("search_lancedb", {"query": "SHARED_UMBRELLA_PHRASE_ALPHA"}))
            assert f"DB: {alpha_db}" in out_ovr
            assert "SHARED_UMBRELLA_PHRASE_ALPHA" in out_ovr
            assert "SHARED_UMBRELLA_PHRASE_BETA" not in out_ovr

    asyncio.run(_run())
