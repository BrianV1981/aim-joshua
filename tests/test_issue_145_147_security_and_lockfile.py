"""Verification suite for Issue #145 (`SECURITY.md`) and Issue #147 (`requirements.lock` + Dependabot)."""
from __future__ import annotations

from pathlib import Path
import re

from packaging.requirements import Requirement

REPO_ROOT = Path(__file__).resolve().parent.parent


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).strip().lower()


def test_security_md_threat_model_completeness():
    """#145: SECURITY.md covers assets, Fernet AES-128-CBC + HMAC-SHA256, key precedence/rotation, MCP fail-closed, and reporting."""
    sec_path = REPO_ROOT / "SECURITY.md"
    assert sec_path.is_file(), "SECURITY.md missing at repository root"
    text = sec_path.read_text(encoding="utf-8")

    required_markers = (
        "Supported Versions",
        "Private Vulnerability Reporting",
        "security/advisories/new",
        "AES-128-CBC",
        "HMAC-SHA256",
        "aim-joshua-blackbox",
        "blackbox.key",
        "0600",
        "icacls",
        "export-key",
        "Key Rotation Procedure",
        "[NO PROJECT MEMORY DB]",
        "validate_loopback_host",
        "SHA256SUMS.txt",
        "safe_extract_zip",
        "requirements.lock",
    )
    for marker in required_markers:
        assert marker in text, f"SECURITY.md missing required threat-model section/detail: {marker!r}"


def test_requirements_lock_pins_all_runtime_deps_with_cross_platform_markers():
    """#147: joshua_os/requirements.lock exact-pins runtime closure with Linux/Windows/Python<3.12 markers and zero dev bloat."""
    req_txt = REPO_ROOT / "joshua_os" / "requirements.txt"
    lock_file = REPO_ROOT / "joshua_os" / "requirements.lock"
    assert lock_file.is_file(), "joshua_os/requirements.lock missing"

    direct_runtime = {
        _norm(Requirement(ln).name)
        for ln in req_txt.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith(("#", "-"))
    }

    locked_reqs: list[Requirement] = []
    for raw in lock_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        req = Requirement(line)
        specs = list(req.specifier)
        assert len(specs) == 1 and specs[0].operator == "==", f"Non-exact pin in requirements.lock: {line!r}"
        locked_reqs.append(req)

    locked_names = {_norm(r.name) for r in locked_reqs}
    missing_direct = sorted(direct_runtime - locked_names)
    assert not missing_direct, f"Direct runtime deps missing from requirements.lock: {missing_direct}"

    # Ensure dev/test/heavy-bloat packages never leak into runtime requirements.lock
    for forbidden in ("pytest", "pytest-cov", "ruff", "build", "pandas", "datasets", "pip-audit"):
        assert forbidden not in locked_names, f"Dev/bloat package {forbidden!r} leaked into runtime requirements.lock"

    # Verify cross-platform markers on OS-specific packages
    by_name: dict[str, list[Requirement]] = {}
    for r in locked_reqs:
        by_name.setdefault(_norm(r.name), []).append(r)

    for linux_only in ("secretstorage", "jeepney"):
        assert linux_only in by_name
        for r in by_name[linux_only]:
            assert r.marker is not None and "linux" in str(r.marker)

    assert "pywin32-ctypes" in by_name
    assert "win32" in str(by_name["pywin32-ctypes"][0].marker)


def test_lockfile_wired_into_venv_builders_ci_and_dependabot(tmp_path, monkeypatch):
    """#147: build_engine_venv(), setup.sh, aim_engine, requirements-dev.txt, CI, and dependabot.yml honor requirements.lock."""
    import sys

    core_dir = str(REPO_ROOT / "joshua_os" / ".aim_core")
    if core_dir not in sys.path:
        sys.path.insert(0, core_dir)
    import aim_engine
    import bootstrap_install

    assert "requirements.lock" in aim_engine._PAYLOAD_FILES
    req_dev = (REPO_ROOT / "joshua_os" / "requirements-dev.txt").read_text(encoding="utf-8")
    assert "-r requirements.txt" in req_dev  # Dependabot evaluates *.txt references natively
    setup_sh = (REPO_ROOT / "joshua_os" / "setup.sh").read_text(encoding="utf-8")
    assert "requirements.lock" in setup_sh
    smoke_wf = (REPO_ROOT / ".github" / "workflows" / "smoke-test.yml").read_text(encoding="utf-8")
    assert "pip_audit -r joshua_os/requirements.lock" in smoke_wf

    dependabot = REPO_ROOT / ".github" / "dependabot.yml"
    assert dependabot.is_file(), ".github/dependabot.yml missing"
    db_text = dependabot.read_text(encoding="utf-8")
    assert 'package-ecosystem: "pip"' in db_text
    assert 'directory: "/joshua_os"' in db_text
    assert 'package-ecosystem: "github-actions"' in db_text

    # Verify build_engine_venv prefers requirements.lock over requirements.txt in consumer workspaces
    os_dir = tmp_path / "consumer" / "joshua_os"
    os_dir.mkdir(parents=True)
    (os_dir / "requirements.txt").write_text("requests>=2.32.5\n", encoding="utf-8")
    (os_dir / "requirements.lock").write_text("requests==2.34.2\n", encoding="utf-8")

    recorded_cmds: list[list[str]] = []

    def _fake_run_cmd(cmd, **_kwargs):
        recorded_cmds.append([str(c) for c in cmd])

        class _Res:
            returncode = 0
            stdout = ""
            stderr = ""

        # Simulate venv python creation on `python -m venv`
        if "-m" in cmd and "venv" in cmd:
            vdir = Path(cmd[-1])
            bin_p = vdir / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python3")
            bin_p.parent.mkdir(parents=True, exist_ok=True)
            bin_p.write_text("", encoding="utf-8")
        return _Res()

    monkeypatch.setattr(bootstrap_install, "run_cmd", _fake_run_cmd)
    monkeypatch.setattr(bootstrap_install, "repair_venv_shebangs", lambda _p: 0)
    bootstrap_install.build_engine_venv(str(os_dir))

    pip_r_targets = [
        cmd[cmd.index("-r") + 1]
        for cmd in recorded_cmds
        if "-r" in cmd
    ]
    assert pip_r_targets == [str(os_dir / "requirements.lock")]
