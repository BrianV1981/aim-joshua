"""Regression suite for Issue #193:
- Zero pandas imports anywhere in joshua_os/
- Exact runtime dependency parity between pyproject.toml and joshua_os/requirements.txt (pyarrow declared, pytest dev-only)
- Pure-PyArrow EntityIntersectionReranker & projected get_aggregated_knowledge_map
- Real PEP 517 wheel build (`setuptools.build_meta.build_wheel`) bundling templates/default_AGENTS.md and templates/BOOTSTRAP.md
- Hermetic site-packages wheel execution outside a repo checkout (`find_project_root`, `aim --help`, `aim doctor`, `_load_default_agents_template`, `mcp_lancedb`)
"""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

try:
    import tomllib
except ImportError:  # pragma: no cover
    import tomli as tomllib  # type: ignore


REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "joshua_os" / ".aim_core"


def test_zero_pandas_imports_and_exact_runtime_dependency_parity():
    """Issue #193 (C6): pandas is removed from runtime code & deps; pyarrow is declared; pytest is dev-only."""
    for py_file in (REPO_ROOT / "joshua_os").rglob("*.py"):
        if "venv" in py_file.parts:
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name != "pandas" and not alias.name.startswith("pandas."), f"pandas import in {py_file}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert mod != "pandas" and not mod.startswith("pandas."), f"pandas import in {py_file}"

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    py_deps = sorted(d.strip() for d in pyproject["project"]["dependencies"])
    req_lines = sorted(
        line.strip()
        for line in (REPO_ROOT / "joshua_os" / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    )
    assert py_deps == req_lines, "pyproject.toml dependencies and joshua_os/requirements.txt must stay in exact lockstep"
    assert any(d.startswith("pyarrow>=") for d in py_deps)
    assert not any(d.startswith("pandas") for d in py_deps)
    assert not any(d.startswith("pytest") for d in req_lines)
    dev_deps = pyproject["project"]["optional-dependencies"]["dev"]
    assert any("tomli" in d for d in dev_deps)
    assert any("pytest" in d for d in dev_deps)


def test_pyarrow_reranker_and_projected_knowledge_map(tmp_path):
    """Issue #193: EntityIntersectionReranker and get_aggregated_knowledge_map work strictly via PyArrow."""
    if str(CORE_DIR) not in sys.path:
        sys.path.insert(0, str(CORE_DIR))
    from lance_backend import EntityIntersectionReranker, FRAGMENT_SCHEMA, VectorBackend
    import retriever

    db_dir = tmp_path / "joshua_os" / "memory_lance"
    vb = VectorBackend(path=str(db_dir))
    vb.add_fragments(
        [
            {
                "fragment_id": 1,
                "session_id": "foundation-AGENTS.md",
                "type": "foundation_knowledge",
                "content": "GitOps Worktree isolation with LanceDB hybrid retrieval.",
                "source_db": "AGENTS.md",
                "vector": [0.5] * 768,
            },
            {
                "fragment_id": 2,
                "session_id": "expert-docs/guide.md",
                "type": "expert_knowledge",
                "content": "General helper utilities without target entity.",
                "source_db": "docs/guide.md",
                "vector": [0.5] * 768,
            },
        ]
    )

    # Exercise live hybrid search through EntityIntersectionReranker
    hits = vb.search([0.5] * 768, "LanceDB isolation", top_k=5)
    assert len(hits) >= 1
    assert hits[0]["session_id"] == "foundation-AGENTS.md"
    assert hits[0]["score"] > 0.0

    # Also test direct rerank_hybrid with disjoint vector (_distance) and FTS (_score) schemas
    vec_schema = FRAGMENT_SCHEMA.append(pa.field("_distance", pa.float32()))
    fts_schema = FRAGMENT_SCHEMA.append(pa.field("_score", pa.float32()))
    vec_tbl = pa.Table.from_pylist(
        [
            {
                "fragment_id": 2,
                "session_id": "s2",
                "type": "expert_knowledge",
                "content": "ordinary row",
                "timestamp": "2026-12-31T00:00:00Z",
                "metadata": "{}",
                "parent_id": None,
                "source_db": "b.md",
                "vector": [0.1] * 768,
                "_distance": 0.1,
            }
        ],
        schema=vec_schema,
    )
    fts_tbl = pa.Table.from_pylist(
        [
            {
                "fragment_id": 1,
                "session_id": "s1",
                "type": "foundation_knowledge",
                "content": "Mentions DataJack cartridge",
                "timestamp": "2026-12-31T00:00:00Z",
                "metadata": "{}",
                "parent_id": None,
                "source_db": "a.md",
                "vector": [0.2] * 768,
                "_score": 3.5,
            }
        ],
        schema=fts_schema,
    )
    reranked = EntityIntersectionReranker(proper_nouns=["DataJack"]).rerank_hybrid("DataJack", vec_tbl, fts_tbl)
    out_rows = reranked.to_pylist()
    assert [r["session_id"] for r in out_rows] == ["s1", "s2"]
    assert out_rows[0]["score"] > out_rows[1]["score"]

    # Add a Parquet cartridge and verify get_aggregated_knowledge_map reads both RAM and ROM
    cart_dir = tmp_path / "joshua_os" / "archive" / "cartridges"
    cart_dir.mkdir(parents=True)
    rom_tbl = pa.Table.from_pylist(
        [
            {
                "fragment_id": 1,
                "session_id": "rom-pytest",
                "type": "expert_knowledge",
                "content": "Pytest fixture guide",
                "timestamp": "2026-12-31T00:00:00Z",
                "metadata": "{}",
                "parent_id": None,
                "source_db": "pytest_rom.parquet",
                "vector": [0.3] * 768,
            }
        ],
        schema=FRAGMENT_SCHEMA,
    )
    pq.write_table(rom_tbl, str(cart_dir / "pytest_rom.parquet"))

    kmap = retriever.get_aggregated_knowledge_map(db_path=str(db_dir))
    assert any(item["id"] == "foundation-AGENTS.md" and item["fragments"] == 1 for item in kmap["foundation_knowledge"])
    assert any(item["id"] == "rom-pytest" and item["filename"] == "pytest_rom.parquet" for item in kmap["expert_knowledge"])


def test_real_wheel_build_bundles_templates_and_runs_standalone_from_site_packages(tmp_path):
    """Issue #193 (C1): build a real PEP 517 .whl and execute CLI/init/doctor/MCP from an isolated site-packages dir."""
    import shutil
    import setuptools.build_meta as build_meta

    wheel_out = tmp_path / "dist"
    wheel_out.mkdir()
    orig_cwd = os.getcwd()
    try:
        os.chdir(str(REPO_ROOT))
        wheel_name = build_meta.build_wheel(str(wheel_out))
    finally:
        os.chdir(orig_cwd)
        shutil.rmtree(REPO_ROOT / "build", ignore_errors=True)
        shutil.rmtree(CORE_DIR / "aim_joshua.egg-info", ignore_errors=True)

    wheel_path = wheel_out / wheel_name
    assert wheel_path.is_file()

    with zipfile.ZipFile(wheel_path) as zf:
        names = set(zf.namelist())
    assert "templates/default_AGENTS.md" in names, "default_AGENTS.md must be bundled in PyPI wheel"
    assert "templates/BOOTSTRAP.md" in names, "BOOTSTRAP.md must be bundled in PyPI wheel"
    assert any(n.endswith("/LICENSE") or n.endswith("licenses/LICENSE") for n in names)
    assert any(n.endswith("/NOTICE") or n.endswith("licenses/NOTICE") for n in names)

    # Extract wheel into a real '.../lib/python3.X/site-packages' layout outside REPO_ROOT
    site_pkgs = tmp_path / "fake_venv" / "lib" / "python3.12" / "site-packages"
    site_pkgs.mkdir(parents=True)
    with zipfile.ZipFile(wheel_path) as zf:
        zf.extractall(site_pkgs)

    empty_workspace = tmp_path / "fresh_user_app"
    empty_workspace.mkdir()
    fake_home = tmp_path / "home"
    fake_home.mkdir()

    env = os.environ.copy()
    env["PYTHONPATH"] = str(site_pkgs)
    env["HOME"] = str(fake_home)
    env["USERPROFILE"] = str(fake_home)
    env["AIM_ENGINE_ROOT"] = str(tmp_path / "isolated_engine")

    # 1. Verify root discovery, full default_AGENTS.md template, no import-time mkdirs under fake_venv/lib, and MCP import
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import json, config_utils, aim_init, handoff_pulse_generator, mcp_lancedb; "
                "tpl = aim_init._load_default_agents_template(); "
                "print(json.dumps({"
                "'project_root': config_utils.PROJECT_ROOT, "
                "'os_root': config_utils.OS_ROOT, "
                "'init_base': aim_init.BASE_DIR, "
                "'tpl_lines': len(tpl.splitlines()), "
                "'mcp_ok': callable(mcp_lancedb.main)"
                "}))"
            ),
        ],
        cwd=str(empty_workspace),
        env=env,
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0, probe.stderr
    info = json.loads(probe.stdout.strip())
    assert Path(info["project_root"]).resolve() == empty_workspace.resolve()
    assert Path(info["os_root"]).resolve() == (empty_workspace / "joshua_os").resolve()
    assert Path(info["init_base"]).resolve() == empty_workspace.resolve()
    assert info["tpl_lines"] >= 80, "Wheel must load full 10-section AGENTS.md, never 1-line stub"
    assert info["mcp_ok"] is True
    assert not (tmp_path / "fake_venv" / "lib" / "joshua_os").exists(), "Must never create dirs under <venv>/lib"

    # 2. Run `aim_cli.py --help` and `aim_cli.py doctor` directly from site-packages inside empty_workspace
    res_help = subprocess.run(
        [sys.executable, str(site_pkgs / "aim_cli.py"), "--help"],
        cwd=str(empty_workspace),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res_help.returncode == 0, res_help.stderr

    res_doc = subprocess.run(
        [sys.executable, str(site_pkgs / "aim_cli.py"), "doctor", "--timeout", "0.5"],
        cwd=str(empty_workspace),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res_doc.returncode == 0, res_doc.stdout + res_doc.stderr
    assert "[OK] pyarrow installed" in res_doc.stdout
    assert "pandas" not in res_doc.stdout
