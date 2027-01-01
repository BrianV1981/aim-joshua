"""Unmocked E2E and unit tests for `./aim demo` turnkey 60-second proof (Issue #170)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AIM_BIN = os.path.join(REPO_ROOT, "aim.cmd" if os.name == "nt" else "aim")
CORE_DIR = os.path.join(REPO_ROOT, "joshua_os", ".aim_core")
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)


def test_aim_demo_offline_cli_prints_notice_provenance_and_cleans_up(tmp_path):
    """Unmocked subprocess `./aim demo --offline` succeeds offline, prints DB: provenance & lexical notice, and cleans up."""
    caller_dir = tmp_path / "caller"
    caller_dir.mkdir()

    res = subprocess.run(
        [AIM_BIN, "demo", "--offline"],
        cwd=str(caller_dir),
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert res.returncode == 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}"
    out = res.stdout
    assert "[NOTICE] Offline lexical fallback active" in out
    assert "DB: " in out and "Chunks: " in out and "Sessions: 1" in out
    assert "[PASS] Demo verified 5/5 stages" in out
    assert "demoSecretKey9876543210abcdefghij" not in out


def test_aim_demo_json_and_dir_keep_preserves_workspace_and_redacts_secrets(tmp_path):
    """`./aim demo --offline --json --dir <target>` emits pure JSON and leaves a verified workspace behind."""
    target = tmp_path / "preserved-demo"

    res = subprocess.run(
        [AIM_BIN, "demo", "--offline", "--json", "--dir", str(target)],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert res.returncode == 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}"
    payload = json.loads(res.stdout)
    assert payload["ok"] is True
    assert payload["mode"] == "lexical-fallback"
    assert payload["kept"] is True
    assert payload["worktree_promoted"] is True
    assert payload["git_commits"] >= 3
    assert payload["vault_verified"] is True
    assert payload["vault_redacted"] is True
    assert payload["chunks"] >= 2
    assert payload["sessions"] == 1
    assert payload["provenance"].startswith("DB: ")
    assert Path(payload["db_path"]).is_dir()

    sources = [r["source"] for r in payload["results"]]
    assert any("architecture.md" in s for s in sources), f"Expected wiki hit in {sources}"
    assert any(s.startswith("[Session:") for s in sources), f"Expected session hit in {sources}"

    # Verify GitOps worktree was removed after merge while merged code lives on main
    assert not (target / "workspace" / "issue-42").exists()
    assert "can_rollback_without_restart" in (target / "token_guard.py").read_text(encoding="utf-8")
    assert (target / "archive" / ".raw_jsonl_blackbox" / "demo-session-001.enc").is_file()


def test_aim_demo_hybrid_online_mode_and_py_modules_packaging_sync(tmp_path, monkeypatch):
    """Verify `run_demo()` uses hybrid mode when embeddings are online and pyproject.toml lists all .aim_core modules."""
    import aim_demo

    monkeypatch.setattr(aim_demo, "_probe_embeddings_online", lambda models_config=None: True)
    monkeypatch.setattr(
        aim_demo.bootstrap_brain,
        "_call_get_embedding",
        lambda text, models_config=None: [0.125] * 768,
    )
    monkeypatch.setattr(
        "retriever.get_embedding",
        lambda text, task_type="RETRIEVAL_QUERY", models_config=None: [0.125] * 768,
    )

    result = aim_demo.run_demo(offline=False, keep=False, as_json=True)
    assert result["ok"] is True
    assert result["mode"] == "hybrid"
    assert result["notice"] is None
    assert not os.path.exists(result["workspace_dir"])

    # Guard against missing modules in pyproject.toml [tool.setuptools] py-modules
    try:
        import tomllib
    except ImportError:
        import tomli as tomllib  # type: ignore[no-redef]

    with open(os.path.join(REPO_ROOT, "pyproject.toml"), "rb") as fh:
        declared = set(tomllib.load(fh)["tool"]["setuptools"]["py-modules"])
    actual = {
        p.stem
        for p in Path(CORE_DIR).glob("*.py")
        if p.name != "__init__.py"
    }
    missing = sorted(actual - declared)
    assert not missing, f"Core modules missing from pyproject.toml py-modules: {missing}"
