"""TDD test suite for Issue #188 (Part 2): Optional localhost Streamable-HTTP shared MCP daemon (`./aim engine serve`)."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "joshua_os" / ".aim_core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

AIM_BIN = str(REPO_ROOT / ("aim.cmd" if os.name == "nt" else "aim"))


def _pick_free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_port(port: int, proc: subprocess.Popen, timeout_sec: float = 15.0) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            out, err = proc.communicate(timeout=2)
            raise RuntimeError(f"Daemon exited prematurely (rc={proc.returncode}):\n{out}\n{err}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                return
        except OSError:
            time.sleep(0.1)
    raise TimeoutError(f"Timed out waiting for 127.0.0.1:{port}")


def _seed_isolated_project(project_dir: Path, token: str) -> None:
    import lance_backend

    os_dir = project_dir / "joshua_os"
    (os_dir / ".aim_core").mkdir(parents=True, exist_ok=True)
    vb = lance_backend.VectorBackend(path=str(os_dir / "memory_lance"))
    vb.upsert_fragments(
        [
            {
                "session_id": "foundation-AGENTS.md",
                "type": "foundation_knowledge",
                "content": f"Exclusive institutional knowledge secret marker {token} for {project_dir.name}.",
                "timestamp": "2027-01-01T00:00:00Z",
                "metadata": json.dumps({"source": "AGENTS.md", "chunk": 0, "total": 1}),
                "parent_id": None,
                "source_db": "AGENTS.md",
                "vector": [0.15] * 768,
            }
        ]
    )
    lance_backend.invalidate_vector_backend_cache(str(os_dir / "memory_lance"))


def test_loopback_host_validation_rejects_non_localhost():
    """#188: Shared HTTP MCP server must strictly bind to loopback (never 0.0.0.0 or LAN interfaces)."""
    import mcp_lancedb

    for allowed in ("127.0.0.1", "localhost", "::1"):
        assert mcp_lancedb.validate_loopback_host(allowed) == allowed

    for forbidden in ("0.0.0.0", "*", "::", "192.168.1.50", "10.0.0.5", "example.com", ""):
        with pytest.raises(ValueError):
            mcp_lancedb.validate_loopback_host(forbidden)

    # CLI `./aim engine serve --host 0.0.0.0` must fail closed immediately
    bad_cli = subprocess.run(
        [AIM_BIN, "engine", "serve", "--host", "0.0.0.0", "--port", "8765"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert bad_cli.returncode != 0
    assert "loopback" in (bad_cli.stderr + bad_cli.stdout).lower() or "127.0.0.1" in (bad_cli.stderr + bad_cli.stdout)


def test_live_streamable_http_daemon_concurrent_multi_project_isolation(tmp_path):
    """#188 (Unmocked Live HTTP E2E): Single daemon serves concurrent multi-project requests with zero bleed and fails closed without workspace."""
    from fastmcp import Client
    from fastmcp.client.transports import StreamableHttpTransport

    proj_alpha = tmp_path / "proj-alpha"
    proj_bravo = tmp_path / "proj-bravo"
    proj_unindexed = tmp_path / "proj-unindexed"
    proj_unindexed.mkdir()

    _seed_isolated_project(proj_alpha, "ALPHA_ONLY_TOKEN_7711")
    _seed_isolated_project(proj_bravo, "BRAVO_ONLY_TOKEN_8822")

    port = _pick_free_local_port()
    mcp_script = str(CORE_DIR / "mcp_lancedb.py")
    env = os.environ.copy()
    env["AIM_NO_TELEMETRY"] = "1"
    env.pop("AIM_MEMORY_DB", None)
    env.pop("AIM_WORKSPACE_ROOT", None)

    # Deliberately start daemon with cwd=proj_alpha to prove missing-workspace HTTP clients NEVER inherit daemon cwd!
    proc = subprocess.Popen(
        [
            sys.executable,
            mcp_script,
            "--transport",
            "streamable-http",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=str(proj_alpha),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_for_port(port, proc)
        base_url = f"http://127.0.0.1:{port}/mcp"

        async def _exercise_concurrent_clients() -> None:
            async def _query_with_header(ws_path: Path, query: str) -> str:
                transport = StreamableHttpTransport(
                    base_url,
                    headers={"X-AIM-Workspace": str(ws_path)},
                )
                async with Client(transport) as client:
                    res = await client.call_tool("search_lancedb", {"query": query, "top_k": 5})
                    return str(res)

            async def _query_with_tool_arg(ws_path: Path, query: str) -> str:
                transport = StreamableHttpTransport(base_url)
                async with Client(transport) as client:
                    res = await client.call_tool(
                        "recall_memory",
                        {"query": query, "top_k": 5, "workspace_path": str(ws_path)},
                    )
                    return str(res)

            async def _query_without_workspace(query: str) -> str:
                transport = StreamableHttpTransport(base_url)
                async with Client(transport) as client:
                    res = await client.call_tool("search_lancedb", {"query": query, "top_k": 5})
                    return str(res)

            out_a1, out_b1, out_a2, out_b2, out_unidx, out_missing = await asyncio.gather(
                _query_with_header(proj_alpha, "institutional knowledge secret marker"),
                _query_with_header(proj_bravo, "institutional knowledge secret marker"),
                _query_with_tool_arg(proj_alpha, "institutional knowledge secret marker"),
                _query_with_tool_arg(proj_bravo, "institutional knowledge secret marker"),
                _query_with_header(proj_unindexed, "institutional knowledge"),
                _query_without_workspace("institutional knowledge"),
            )

            # Alpha sees ONLY Alpha, never Bravo
            for out_a in (out_a1, out_a2):
                assert "ALPHA_ONLY_TOKEN_7711" in out_a
                assert "BRAVO_ONLY_TOKEN_8822" not in out_a

            # Bravo sees ONLY Bravo, never Alpha
            for out_b in (out_b1, out_b2):
                assert "BRAVO_ONLY_TOKEN_8822" in out_b
                assert "ALPHA_ONLY_TOKEN_7711" not in out_b

            # Unindexed workspace fails closed
            assert "[NO PROJECT MEMORY DB]" in out_unidx
            assert "ALPHA_ONLY_TOKEN_7711" not in out_unidx

            # Missing workspace header/arg fails closed even though daemon cwd == proj_alpha!
            assert "[NO PROJECT MEMORY DB]" in out_missing
            assert "ALPHA_ONLY_TOKEN_7711" not in out_missing

        asyncio.run(_exercise_concurrent_clients())
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_register_mcp_opt_in_daemon_and_default_stdio_roundtrip(tmp_path):
    """#188: register_mcp keeps stdio as default, supports opt-in --daemon localhost URL, and cleanly round-trips back to stdio."""
    import register_mcp

    fake_home = tmp_path / "home"
    for d in (
        fake_home / ".gemini",
        fake_home / ".grok",
        fake_home / ".codex",
        fake_home / ".config" / "opencode",
        fake_home / ".cursor",
    ):
        d.mkdir(parents=True)
    (fake_home / ".claude.json").write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")

    proj = tmp_path / "engine-proj"
    py_bin = proj / "joshua_os" / "venv" / "bin" / "python3"
    mcp_py = proj / "joshua_os" / ".aim_core" / "mcp_lancedb.py"
    py_bin.parent.mkdir(parents=True)
    mcp_py.parent.mkdir(parents=True)
    py_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    mcp_py.write_text("# mcp\n", encoding="utf-8")

    # 1. Opt-in daemon registration (`--daemon --port 8777`)
    rc_daemon = register_mcp.main(
        [
            "--project-root",
            str(proj),
            "--no-engine",
            "--home",
            str(fake_home),
            "--harnesses",
            "all",
            "--daemon",
            "--port",
            "8777",
            "--force",
        ]
    )
    assert rc_daemon == 0

    expected_url = "http://127.0.0.1:8777/mcp"
    agy_daemon = json.loads((fake_home / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8"))
    assert agy_daemon["mcpServers"]["search_lancedb"]["url"] == expected_url
    assert "command" not in agy_daemon["mcpServers"]["search_lancedb"]

    oc_daemon = json.loads((fake_home / ".config" / "opencode" / "opencode.json").read_text(encoding="utf-8"))
    assert oc_daemon["mcp"]["search_lancedb"]["type"] == "remote"
    assert oc_daemon["mcp"]["search_lancedb"]["url"] == expected_url
    assert "command" not in oc_daemon["mcp"]["search_lancedb"]

    codex_daemon = (fake_home / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert f'url = "{expected_url}"' in codex_daemon

    # 2. Default registration (`--force`, no `--daemon`) restores zero-daemon stdio cleanly!
    rc_stdio = register_mcp.main(
        [
            "--project-root",
            str(proj),
            "--no-engine",
            "--home",
            str(fake_home),
            "--harnesses",
            "all",
            "--force",
        ]
    )
    assert rc_stdio == 0

    agy_stdio = json.loads((fake_home / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8"))
    assert agy_stdio["mcpServers"]["search_lancedb"]["command"] == str(py_bin)
    assert "url" not in agy_stdio["mcpServers"]["search_lancedb"]

    oc_stdio = json.loads((fake_home / ".config" / "opencode" / "opencode.json").read_text(encoding="utf-8"))
    assert oc_stdio["mcp"]["search_lancedb"]["type"] == "local"
    assert oc_stdio["mcp"]["search_lancedb"]["command"] == [str(py_bin), str(mcp_py)]
    assert "url" not in oc_stdio["mcp"]["search_lancedb"]
