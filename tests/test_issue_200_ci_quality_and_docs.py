"""TDD regression suite for Issue #200 (and #146, #163, #164, #167):
- CI workflows (Python 3.10/3.12 + macOS + Windows, ruff, pip-audit, gitleaks fix/** + schedule, permissions)
- Zero bare `except:` blocks across entire repo
- Subprocess timeout coverage (`py -3 -m pip` 900s + zero untimed subprocess.run in installer/init/memory/trust/reasoning)
- Windows `RotatingFileHandler.doRollover()` WinError 32 resilience
- `mcp_telemetry.load_records()` reading rotated `mcp_calls.jsonl.prev` + active log
- Direct unit tests for `extract_signal.py`, `handoff_pulse_generator.py`, `aim_delegate.py`, `audit_tools.py`, and `recall_tools.py`
"""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "joshua_os" / ".aim_core"

if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))


def _iter_repo_python_files():
    excluded_parts = {"venv", ".venv", "archive", "workspace", "__pycache__", ".git"}
    for root_sub in ("joshua_os", "tests"):
        base = REPO_ROOT / root_sub
        for py_file in sorted(base.rglob("*.py")):
            rel_parts = set(py_file.relative_to(REPO_ROOT).parts)
            if rel_parts & excluded_parts:
                continue
            yield py_file


def test_ci_workflows_enforce_matrix_ruff_pip_audit_gitleaks_and_permissions():
    """#200, #146, #163, #164: smoke-test.yml & gitleaks.yml enforce least-privilege permissions, matrix, ruff, and pip-audit."""
    smoke = (REPO_ROOT / ".github" / "workflows" / "smoke-test.yml").read_text(encoding="utf-8")
    gitleaks = (REPO_ROOT / ".github" / "workflows" / "gitleaks.yml").read_text(encoding="utf-8")

    assert "permissions:\n  contents: read" in smoke
    assert "timeout-minutes: 15" in smoke
    assert "PYTHON_KEYRING_BACKEND: keyring.backends.fail.Keyring" in smoke
    assert os.environ.get("PYTHON_KEYRING_BACKEND") == "keyring.backends.fail.Keyring"
    assert "python-version: '3.10'" in smoke
    assert "python-version: '3.12'" in smoke
    assert "macos-latest" in smoke
    assert "windows-latest" in smoke
    assert "ruff check" in smoke
    assert "pip_audit -r joshua_os/requirements.txt" in smoke
    assert "'fix/**'" in smoke

    assert "permissions:\n  contents: read" in gitleaks
    assert "'fix/**'" in gitleaks
    assert "'feature/**'" in gitleaks
    assert "schedule:" in gitleaks
    assert "workflow_dispatch:" in gitleaks


def test_zero_bare_except_and_complete_subprocess_timeout_sweep():
    """#200 (M1): Zero bare `except:` across repo; `py -3 -m pip` resolves to 900s; zero untimed subprocess.run."""
    import process_utils

    bare_excepts: list[str] = []
    for py_file in _iter_repo_python_files():
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                bare_excepts.append(f"{py_file.relative_to(REPO_ROOT)}:{node.lineno}")
    assert not bare_excepts, f"Bare except: handlers remain: {bare_excepts}"

    # Windows `py -3 -m pip` and `python3 -m venv` timeout classification
    assert process_utils.resolve_timeout(["py", "-3", "-m", "pip", "install", "-r", "requirements.txt"]) == 900
    assert process_utils.resolve_timeout(["py.exe", "-3.12", "-m", "pip", "install", "lancedb"]) == 900
    assert process_utils.resolve_timeout([sys.executable, "-m", "venv", "/tmp/v"]) == 300
    assert process_utils.resolve_timeout(["tmux", "has-session", "-t", "foo"]) == 15

    checked_modules = (
        "aim_cli.py",
        "aim_projects.py",
        "aim_batch_merge.py",
        "bootstrap_install.py",
        "aim_init.py",
        "cli_memory.py",
        "agy_workspace_trust.py",
        "reasoning_utils.py",
        "aim_router.py",
        "aim_engine.py",
        "aim_config.py",
        "aim_relay.py",
        "mode_switcher.py",
    )
    untimed: list[str] = []
    for mod_name in checked_modules:
        mod_path = CORE_DIR / mod_name
        tree = ast.parse(mod_path.read_text(encoding="utf-8"), filename=mod_name)
        for func_node in ast.walk(tree):
            if isinstance(func_node, ast.FunctionDef) and func_node.name == "run_cmd":
                continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                if (
                    isinstance(fn, ast.Attribute)
                    and fn.attr == "run"
                    and isinstance(fn.value, ast.Name)
                    and fn.value.id == "subprocess"
                ):
                    if not any(kw.arg == "timeout" for kw in node.keywords):
                        untimed.append(f"{mod_name}:{node.lineno}")
    assert not untimed, f"Untimed subprocess.run calls remain: {untimed}"


def test_windows_safe_log_rollover_and_rotated_telemetry_prev_loading(tmp_path, monkeypatch):
    """#200 (M2): aim_logging survives WinError 32 PermissionError on rollover; mcp_telemetry loads .prev + active."""
    from logging.handlers import RotatingFileHandler
    import aim_logging
    import mcp_telemetry

    log_file = tmp_path / "logs" / "aim.log"
    monkeypatch.setenv("AIM_LOG_PATH", str(log_file))
    monkeypatch.delenv("AIM_NO_LOGS", raising=False)

    logger = aim_logging.get_logger(max_bytes=64, backup_count=2)
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
    logger = aim_logging.get_logger(max_bytes=64, backup_count=2)

    with patch.object(RotatingFileHandler, "rotate", side_effect=PermissionError("[WinError 32] file in use")):
        for idx in range(6):
            aim_logging.log_swallowed(f"win_lock_test_{idx}", RuntimeError("boom"))

    assert log_file.is_file()
    text = log_file.read_text(encoding="utf-8")
    assert "win_lock_test_0" in text and "win_lock_test_5" in text

    # Rotated telemetry `.prev` + active `.jsonl`
    tpath = tmp_path / "mcp_calls.jsonl"
    monkeypatch.delenv("AIM_NO_TELEMETRY", raising=False)
    for i in range(10):
        mcp_telemetry.record_query(
            via="mcp" if i % 2 == 0 else "cli",
            query=f"query-{i}",
            hits=2,
            latency_ms=20 + i,
            project="aim-joshua",
            max_bytes=350,
            path=tpath,
        )
    prev_path = tpath.with_suffix(".jsonl.prev")
    assert prev_path.is_file() and tpath.is_file()

    loaded = mcp_telemetry.load_records(path=tpath)
    prev_lines = len(prev_path.read_text(encoding="utf-8").splitlines())
    curr_lines = len(tpath.read_text(encoding="utf-8").splitlines())
    assert len(loaded) == prev_lines + curr_lines
    assert len(loaded) > curr_lines


def test_extract_signal_and_handoff_pulse_generator_unit_coverage(tmp_path, monkeypatch):
    """#200 (TEST-01): Direct unit coverage for extract_signal.py and handoff_pulse_generator.py."""
    import extract_signal
    import handoff_pulse_generator

    # 1. Grok durable stream coalescing
    grok_raw = "\n".join(
        [
            json.dumps(
                {
                    "method": "session/update",
                    "timestamp": "2027-01-01T00:00:00Z",
                    "params": {"update": {"sessionUpdate": "user_message_chunk", "content": "Hello "}},
                }
            ),
            json.dumps(
                {
                    "method": "session/update",
                    "timestamp": "2027-01-01T00:00:01Z",
                    "params": {"update": {"sessionUpdate": "user_message_chunk", "content": "Grok!"}},
                }
            ),
            json.dumps(
                {
                    "method": "session/update",
                    "timestamp": "2027-01-01T00:00:02Z",
                    "params": {"update": {"sessionUpdate": "agent_message_chunk", "content": "Ready to assist."}},
                }
            ),
            json.dumps(
                {
                    "method": "session/update",
                    "timestamp": "2027-01-01T00:00:03Z",
                    "params": {"update": {"sessionUpdate": "turn_completed"}},
                }
            ),
        ]
    )
    grok_sig = extract_signal.extract_signal_from_text(grok_raw, source_hint="updates.jsonl")
    assert isinstance(grok_sig, list) and extract_signal.conversational_turn_count(grok_sig) == 2
    assert grok_sig[0]["text"] == "Hello Grok!"
    md = extract_signal.skeleton_to_markdown(grok_sig, "grok-1")
    assert "Hello Grok!" in md and "Ready to assist." in md

    # 2. Codex rollout extraction (filters leading `# AGENTS.md` prompt injection)
    codex_raw = "\n".join(
        [
            json.dumps({"type": "session_meta", "payload": {"id": "c1"}}),
            json.dumps(
                {
                    "type": "response_item",
                    "timestamp": "2027-01-01T01:00:00Z",
                    "payload": {"type": "message", "role": "user", "content": "# AGENTS.md\nSystem boilerplate"},
                }
            ),
            json.dumps(
                {
                    "type": "response_item",
                    "timestamp": "2027-01-01T01:00:01Z",
                    "payload": {"type": "message", "role": "user", "content": [{"text": "Fix the bug"}]},
                }
            ),
            json.dumps(
                {
                    "type": "response_item",
                    "timestamp": "2027-01-01T01:00:02Z",
                    "payload": {"type": "message", "role": "assistant", "content": "Fixed and tested."},
                }
            ),
        ]
    )
    codex_sig = extract_signal.extract_signal_from_text(codex_raw, source_hint="rollout-2027.jsonl")
    assert extract_signal.conversational_turn_count(codex_sig) == 2
    assert codex_sig[0]["text"] == "Fix the bug"

    # 3. handoff_pulse_generator E2E in tmp_path
    sid = "pulse-uuid-2027"
    transcript = tmp_path / "brain" / sid / ".system_generated" / "logs" / "transcript.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        "\n".join(
            [
                json.dumps({"type": "USER_INPUT", "created_at": "2027-01-01T02:00:00Z", "content": "Run pulse check"}),
                json.dumps(
                    {
                        "type": "PLANNER_RESPONSE",
                        "created_at": "2027-01-01T02:00:05Z",
                        "content": "Pulse check green.",
                        "thinking": "Checking state",
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    assert handoff_pulse_generator.session_id_from_agy_path(str(transcript)) == sid

    cont_dir = tmp_path / "continuity"
    arch_raw = tmp_path / "archive" / "raw"
    monkeypatch.setattr(handoff_pulse_generator, "AIM_ROOT", str(tmp_path))
    monkeypatch.setattr(handoff_pulse_generator, "PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(handoff_pulse_generator, "CONTINUITY_DIR", str(cont_dir))
    monkeypatch.setattr(handoff_pulse_generator, "ARCHIVE_RAW_DIR", str(arch_raw))

    with patch.object(handoff_pulse_generator, "find_agy_transcripts", return_value=[str(transcript)]):
        rc = handoff_pulse_generator.generate_handoff_pulse(explicit_session_id=sid)
    assert rc == 0
    assert "Pulse check green." in (cont_dir / "CURRENT_PULSE.md").read_text(encoding="utf-8")
    assert (cont_dir / "LAST_SESSION_FLIGHT_RECORDER.md").is_file()

    # Empty transcript returns rc=1 and writes HANDOFF FAILED marker
    empty_tx = tmp_path / "brain" / "empty-sid" / ".system_generated" / "logs" / "transcript.jsonl"
    empty_tx.parent.mkdir(parents=True)
    empty_tx.write_text(json.dumps({"type": "GENERIC"}) + "\n", encoding="utf-8")
    with patch.object(handoff_pulse_generator, "find_agy_transcripts", return_value=[str(empty_tx)]):
        rc_empty = handoff_pulse_generator.generate_handoff_pulse(explicit_session_id="empty-sid")
    assert rc_empty == 1
    assert "HANDOFF FAILED" in (cont_dir / "CURRENT_PULSE.md").read_text(encoding="utf-8")


def test_aim_delegate_audit_tools_and_recall_tools_unit_coverage(tmp_path, monkeypatch, capsys):
    """#200 (TEST-01): Direct unit coverage for aim_delegate.py, audit_tools.py, and recall_tools.py."""
    import aim_delegate
    import audit_tools
    import blackbox_vault
    import recall_tools

    # 1. aim_delegate.process_file & main()
    f1 = tmp_path / "mod_a.py"
    f1.write_text("def alpha():\n    return 42\n", encoding="utf-8")
    missing_f = tmp_path / "missing.py"

    fp_miss, err_miss = aim_delegate.process_file(str(missing_f), "Check alpha")
    assert fp_miss == str(missing_f) and "[ERROR] File not found" in err_miss

    with patch.object(aim_delegate, "generate_reasoning", return_value="  YES: alpha returns 42  "):
        fp_ok, ans_ok = aim_delegate.process_file(str(f1), "Check alpha")
        assert fp_ok == str(f1) and ans_ok == "YES: alpha returns 42"

        monkeypatch.setattr(sys, "argv", ["aim_delegate.py", "Inspect files", "--files", str(f1), str(missing_f)])
        aim_delegate.main()
        delegate_out = capsys.readouterr().out
        assert "YES: alpha returns 42" in delegate_out
        assert "[ERROR] File not found" in delegate_out

    # 2. Seed a real history.db for audit_tools.run_audit() and recall_tools.run_recall()
    proj_dir = tmp_path / "proj"
    os_dir = proj_dir / "joshua_os"
    arch_dir = os_dir / "archive"
    arch_dir.mkdir(parents=True)
    db_path = arch_dir / "history.db"
    conn = blackbox_vault.connect_history_db(str(db_path))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS history (session_id TEXT PRIMARY KEY, timestamp TEXT, content TEXT, turn_count INTEGER, title TEXT)"
    )
    conn.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS history_fts USING fts5(session_id, timestamp, content)"
    )
    conn.execute(
        "INSERT INTO history (session_id, timestamp, content, turn_count, title) VALUES (?, ?, ?, ?, ?)",
        ("sess-200", "2027-01-01T03:00:00Z", "Implemented sub-100ms LanceDB sandwich batching.", 4, "Phase 2 RAG"),
    )
    conn.execute(
        "INSERT INTO history_fts (session_id, timestamp, content) VALUES (?, ?, ?)",
        ("sess-200", "2027-01-01T03:00:00Z", "Implemented sub-100ms LanceDB sandwich batching."),
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(audit_tools, "PROJECT_ROOT", str(proj_dir))
    monkeypatch.setattr(audit_tools, "OS_ROOT", str(os_dir))
    with patch.object(audit_tools, "generate_reasoning", return_value="# Weekly Sitrep\n- Shipped sub-100ms RAG\n"):
        assert audit_tools.run_audit(n_sessions=3) is True
    sitrep = (os_dir / "WEEKLY_SITREP.md").read_text(encoding="utf-8")
    assert "Shipped sub-100ms RAG" in sitrep

    monkeypatch.setattr(recall_tools, "PROJECT_ROOT", str(proj_dir))
    monkeypatch.setattr(recall_tools, "OS_ROOT", str(os_dir))
    with patch.object(recall_tools, "generate_reasoning", return_value="Recalled: LanceDB sandwich batching shipped."):
        recalled = recall_tools.run_recall("sandwich batching")
    assert recalled == "Recalled: LanceDB sandwich batching shipped."
