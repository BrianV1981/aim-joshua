"""Tests for Issue #148: structured rotating logging replacing silent except:pass sites."""

import ast
import os
import sys

CORE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "joshua_os", ".aim_core")
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)


def test_log_swallowed_writes_structured_line_to_isolated_log(tmp_path, monkeypatch):
    import aim_logging

    log_file = tmp_path / "logs" / "aim.log"
    monkeypatch.setenv("AIM_LOG_PATH", str(log_file))
    monkeypatch.delenv("AIM_DEBUG", raising=False)
    monkeypatch.delenv("AIM_NO_LOGS", raising=False)

    aim_logging.log_swallowed("unit.test.context", ValueError("sample failure"))

    assert log_file.is_file()
    text = log_file.read_text(encoding="utf-8")
    assert "unit.test.context" in text
    assert "ValueError: sample failure" in text


def test_log_swallowed_emits_traceback_and_stderr_when_aim_debug_enabled(tmp_path, monkeypatch, capsys):
    import aim_logging

    log_file = tmp_path / "debug" / "aim.log"
    monkeypatch.setenv("AIM_LOG_PATH", str(log_file))
    monkeypatch.setenv("AIM_DEBUG", "1")
    monkeypatch.delenv("AIM_NO_LOGS", raising=False)

    try:
        raise RuntimeError("boom-debug")
    except RuntimeError as exc:
        aim_logging.log_swallowed("unit.debug.path", exc)

    err = capsys.readouterr().err
    assert "[AIM_DEBUG] unit.debug.path | RuntimeError: boom-debug" in err
    text = log_file.read_text(encoding="utf-8")
    assert "Traceback (most recent call last):" in text
    assert "boom-debug" in text


def test_log_swallowed_rotates_and_never_raises(tmp_path, monkeypatch):
    import aim_logging

    log_file = tmp_path / "rotate" / "aim.log"
    monkeypatch.setenv("AIM_LOG_PATH", str(log_file))
    monkeypatch.delenv("AIM_DEBUG", raising=False)
    monkeypatch.delenv("AIM_NO_LOGS", raising=False)

    logger = aim_logging.get_logger(max_bytes=200, backup_count=2)
    for i in range(25):
        logger.warning("rotation-entry-%d %s", i, "x" * 30)

    assert log_file.is_file()
    assert (tmp_path / "rotate" / "aim.log.1").is_file()

    # Best-effort semantics: logging must never raise even if get_logger fails.
    monkeypatch.setattr(aim_logging, "get_logger", lambda **_kw: (_ for _ in ()).throw(OSError("disk full")))
    aim_logging.log_swallowed("never.raise", RuntimeError("ignored"))


def test_critical_path_modules_have_zero_silent_except_pass():
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    core_dir = os.path.join(repo_root, "joshua_os", ".aim_core")
    critical = [
        "mcp_lancedb.py",
        "bootstrap_brain.py",
        "aim_cli.py",
        "aim_engine.py",
        "register_mcp.py",
        "retriever.py",
        "lance_backend.py",
    ]
    leftovers = []
    for name in critical:
        path = os.path.join(core_dir, name)
        tree = ast.parse(open(path, encoding="utf-8").read(), filename=name)
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                leftovers.append(f"{name}:{node.lineno}")
    assert not leftovers, f"Silent except:pass remaining in critical paths: {leftovers}"
