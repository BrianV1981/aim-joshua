"""Regression tests for Issue #164: conservative Ruff ruleset and CI coverage ratchet configuration."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_pyproject() -> dict:
    try:
        import tomllib
    except ImportError:
        import tomli as tomllib  # type: ignore[no-redef]
    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        return tomllib.load(fh)


def test_pyproject_ruff_and_coverage_ratchet_configured():
    """#164: pyproject.toml defines conservative Ruff lint rules and a >=52% coverage fail_under gate."""
    data = _load_pyproject()

    dev_deps = " ".join(data["project"]["optional-dependencies"]["dev"])
    assert "pytest-cov" in dev_deps
    assert "ruff" in dev_deps

    req_dev = (REPO_ROOT / "joshua_os" / "requirements-dev.txt").read_text(encoding="utf-8")
    assert "pytest-cov" in req_dev

    ruff_cfg = data["tool"]["ruff"]
    assert ruff_cfg["target-version"] == "py310"
    selected = set(ruff_cfg["lint"]["select"])
    assert {"E9", "F63", "F7", "F82", "E722"}.issubset(selected)

    cov_run = data["tool"]["coverage"]["run"]
    assert "joshua_os/.aim_core" in cov_run["source"]
    assert "joshua_os/handoff" in cov_run["source"]

    cov_report = data["tool"]["coverage"]["report"]
    assert int(cov_report["fail_under"]) >= 52


def test_ci_workflow_enforces_ruff_and_coverage_gate_and_ruff_passes():
    """#164: smoke-test.yml runs both ruff check and pytest --cov-fail-under on the primary job."""
    wf = (REPO_ROOT / ".github" / "workflows" / "smoke-test.yml").read_text(encoding="utf-8")
    assert "ruff check joshua_os tests benchmarks" in wf
    assert "--cov=joshua_os/.aim_core" in wf
    assert "--cov-fail-under=" in wf

    res = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "joshua_os", "tests", "benchmarks"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert res.returncode == 0, f"Ruff lint violations:\n{res.stdout}\n{res.stderr}"
