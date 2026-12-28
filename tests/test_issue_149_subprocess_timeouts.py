"""Tests for Issue #149: shared run_cmd() subprocess timeout wrapper."""

import ast
import os
import subprocess
import sys

import pytest

CORE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "joshua_os", ".aim_core")
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)


def test_resolve_timeout_per_command_defaults():
    import process_utils

    assert process_utils.resolve_timeout(["git", "status"]) == 120
    assert process_utils.resolve_timeout(["gh", "issue", "list"]) == 60
    assert process_utils.resolve_timeout(["pip", "install", "foo"]) == 900
    assert process_utils.resolve_timeout([sys.executable, "-m", "pip", "install", "foo"]) == 900
    assert process_utils.resolve_timeout(["custom-tool", "--flag"]) == 120
    assert process_utils.resolve_timeout(["git", "status"], timeout=15) == 15
    assert process_utils.resolve_timeout(["git", "status"], timeout=None) is None


def test_run_cmd_executes_and_passes_resolved_timeout(monkeypatch):
    import process_utils

    seen = {}

    def _fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["timeout"] = kwargs.get("timeout")
        return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_run)

    res = process_utils.run_cmd(["gh", "api", "rate_limit"], capture_output=True, text=True)
    assert res.returncode == 0
    assert seen["cmd"] == ["gh", "api", "rate_limit"]
    assert seen["timeout"] == 60


def test_run_cmd_kills_and_reports_hung_subprocess(capsys):
    import process_utils

    with pytest.raises(subprocess.TimeoutExpired):
        process_utils.run_cmd(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            timeout=0.15,
            capture_output=True,
            text=True,
        )

    err = capsys.readouterr().err
    assert "Command timed out after 0.15s" in err


def test_high_risk_modules_have_zero_untimed_subprocess_run():
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    core_dir = os.path.join(repo_root, "joshua_os", ".aim_core")
    checked = ["aim_cli.py", "aim_projects.py", "aim_batch_merge.py"]
    untimed = []
    for name in checked:
        path = os.path.join(core_dir, name)
        tree = ast.parse(open(path, encoding="utf-8").read(), filename=name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Attribute) and fn.attr == "run" and isinstance(fn.value, ast.Name) and fn.value.id == "subprocess":
                    if not any(kw.arg == "timeout" for kw in node.keywords):
                        untimed.append(f"{name}:{node.lineno}")
    assert not untimed, f"Untimed subprocess.run calls remain: {untimed}"
