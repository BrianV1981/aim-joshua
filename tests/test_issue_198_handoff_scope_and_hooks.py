"""TDD regression suite for Issue #198:
1. `AgyAdapter` and `blackbox_cron.py` strictly scope session discovery to the active workspace `cwd`
   (preventing cross-project scraping of unrelated AGY transcripts), and dead `handoff/embed_store.py`
   plus `handoff.paths.wiki_root` (`joshua_os/memory-wiki`) are removed.
2. `aim_router.py` reads >64 KB hook payloads without `O_NONBLOCK` `BlockingIOError` truncation and
   enforces a child subprocess timeout (`AIM_HOOK_TIMEOUT`, default 5s).
3. `cognitive_mantra.py` parses `.jsonl` transcripts accurately and maintains a per-session LRU state
   map in `joshua_os/hooks/.state/mantra_state.json` (gitignored).
4. `aim_cli.ensure_hooks_mapped()` detects and heals dead `VENV_PYTHON` paths even when `"aim_router.py"`
   is already present in the command string.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from unittest.mock import patch

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
OS_ROOT = REPO_ROOT / "joshua_os"
CORE_DIR = OS_ROOT / ".aim_core"
for _p in (str(OS_ROOT), str(CORE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _write_agy_transcript(brain_dir: Path, sid: str, text: str, *, cwd_marker: str | None = None) -> Path:
    tpath = brain_dir / sid / ".system_generated" / "logs" / "transcript.jsonl"
    tpath.parent.mkdir(parents=True, exist_ok=True)
    header = f"Command Working Directory: {cwd_marker}\n" if cwd_marker else ""
    rows = [
        {
            "type": "USER_INPUT",
            "source": "USER_EXPLICIT",
            "created_at": "2027-01-01T00:00:00Z",
            "content": f"{header}{text}",
        },
        {
            "type": "PLANNER_RESPONSE",
            "source": "MODEL",
            "created_at": "2027-01-01T00:00:02Z",
            "content": f"Ack {text}",
        },
    ]
    tpath.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return tpath


def test_agy_adapter_and_blackbox_cron_strictly_workspace_scoped_and_dead_modules_removed(tmp_path):
    """AIM-DEAD-01: AgyAdapter & blackbox_cron must never scrape sessions belonging to unrelated workspaces."""
    from handoff import paths as handoff_paths
    from handoff.adapters.agy import AgyAdapter
    from handoff.blackbox_cron import run_blackbox_cron

    # 1. Dead modules / helpers must be removed
    assert not (OS_ROOT / "handoff" / "embed_store.py").exists()
    assert not hasattr(handoff_paths, "wiki_root")
    assert not hasattr(handoff_paths, "memory_db_dir")

    # 2. Set up fake AGY root with conversation_summaries.db + 3 sessions (proj_a, proj_b, unknown)
    agy_root = tmp_path / "agy"
    brain_dir = agy_root / "brain"
    brain_dir.mkdir(parents=True)

    proj_a = tmp_path / "proj-a"
    (proj_a / "joshua_os" / ".aim_core").mkdir(parents=True)
    (proj_a / "joshua_os" / "setup.sh").write_text("# marker\n", encoding="utf-8")
    proj_b = tmp_path / "proj-b"
    proj_b.mkdir(parents=True)

    _write_agy_transcript(brain_dir, "sid-proj-a-db", "BelongsToProjADb")
    _write_agy_transcript(brain_dir, "sid-proj-a-wt", "BelongsToProjAWorktree", cwd_marker=str(proj_a / "workspace" / "issue-9"))
    _write_agy_transcript(brain_dir, "sid-proj-b-other", "SecretOtherProjectSession")
    _write_agy_transcript(brain_dir, "sid-unattributed", "UnattributedOrphanSession")

    summary_db = agy_root / "conversation_summaries.db"
    conn = sqlite3.connect(str(summary_db))
    conn.execute("CREATE TABLE conversation_summaries (conversation_id TEXT PRIMARY KEY, workspace_uris TEXT)")
    conn.execute(
        "INSERT INTO conversation_summaries VALUES (?, ?)",
        ("sid-proj-a-db", json.dumps([proj_a.resolve().as_uri()])),
    )
    conn.execute(
        "INSERT INTO conversation_summaries VALUES (?, ?)",
        ("sid-proj-b-other", json.dumps([proj_b.resolve().as_uri()])),
    )
    conn.commit()
    conn.close()

    adapter = AgyAdapter(brain_root=brain_dir)
    listed = adapter.list_sessions(cwd=proj_a)
    listed_ids = {r.session_id for r in listed}
    assert listed_ids == {"sid-proj-a-db", "sid-proj-a-wt"}
    assert "sid-proj-b-other" not in listed_ids
    assert "sid-unattributed" not in listed_ids

    # Un-ID'd resolve(None, proj_a) also resolves strictly within proj_a (even if sid-proj-b-other has newer mtime!)
    resolved = adapter.resolve(None, proj_a)
    assert resolved.session_id in {"sid-proj-a-db", "sid-proj-a-wt"}

    with pytest.raises(FileNotFoundError):
        adapter.resolve(None, tmp_path / "empty-proj")

    # run_blackbox_cron seals ONLY proj_a's 2 sessions, never proj_b's or unattributed!
    job_res = run_blackbox_cron(adapter=adapter, root=proj_a)
    assert set(job_res.extras["sealed"]) == {"sid-proj-a-db", "sid-proj-a-wt"}
    box = proj_a / "archive" / ".raw_jsonl_blackbox"
    assert not (box / "sid-proj-b-other.enc").exists()
    assert not (box / "sid-unattributed.enc").exists()


def test_aim_router_handles_large_gt_64kb_payloads_and_child_timeout(tmp_path):
    """M4: aim_router.py drains >64 KB stdin payloads completely and times out hung hooks cleanly."""
    fake_proj = tmp_path / "hook-proj"
    hooks_dir = fake_proj / "joshua_os" / "hooks"
    core_sub = fake_proj / "joshua_os" / ".aim_core"
    hooks_dir.mkdir(parents=True)
    core_sub.mkdir(parents=True)
    (core_sub / "aim_cli.py").write_text("# marker\n", encoding="utf-8")

    # Hook 1: echoes byte length and last marker of a 256 KB JSON payload (> 4x Linux 64KB pipe buffer)
    (hooks_dir / "echo_large.py").write_text(
        "import json, sys\n"
        "raw = sys.stdin.read()\n"
        "obj = json.loads(raw)\n"
        "print(json.dumps({'received_chars': len(obj['big']), 'tail': obj['big'][-12:]}))\n",
        encoding="utf-8",
    )

    big_str = ("X" * (260 * 1024)) + "TAIL_OK_9876"
    payload = json.dumps({"big": big_str})

    router_script = CORE_DIR / "aim_router.py"
    res = subprocess.run(
        [sys.executable, str(router_script), "echo_large.py"],
        input=payload,
        cwd=str(fake_proj),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["received_chars"] == len(big_str)
    assert out["tail"] == "TAIL_OK_9876"

    # Hook 2: hung child hook is terminated by AIM_HOOK_TIMEOUT and returns "{}" cleanly
    (hooks_dir / "sleepy_hook.py").write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
    env = os.environ.copy()
    env["AIM_HOOK_TIMEOUT"] = "0.4"
    res_timeout = subprocess.run(
        [sys.executable, str(router_script), "sleepy_hook.py"],
        input="{}",
        cwd=str(fake_proj),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert res_timeout.returncode == 0
    assert json.loads(res_timeout.stdout) == {}
    assert "timed out" in res_timeout.stderr


def test_cognitive_mantra_jsonl_parsing_and_multi_session_state(tmp_path):
    """M4: cognitive_mantra.py parses .jsonl transcripts and tracks per-session state independently."""
    spec = importlib.util.spec_from_file_location(
        "cognitive_mantra_mod", str(OS_ROOT / "hooks" / "cognitive_mantra.py")
    )
    assert spec and spec.loader
    mantra_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mantra_mod)

    # Verify joshua_os/hooks/.state/ is explicitly gitignored
    gitignore_lines = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "joshua_os/hooks/.state/" in gitignore_lines

    state_dir = tmp_path / ".state"
    cfg = {"settings": {"cognitive_mantra": {"enabled": True, "mantra_interval": 3}}}

    # Session A uses a 3-tool `.jsonl` AGY transcript (previously crashed json.load with JSONDecodeError!)
    jsonl_a = tmp_path / "sess_a_transcript.jsonl"
    jsonl_a.write_text(
        "\n".join(
            [
                json.dumps({"type": "USER_INPUT", "content": "Go"}),
                json.dumps({"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "t1"}, {"name": "t2"}]}),
                json.dumps({"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "t3"}]}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    out_a1 = mantra_mod.process_hook_payload(
        json.dumps({"sessionId": "sess-A", "transcript_path": str(jsonl_a)}),
        state_dir=str(state_dir),
        config_override=cfg,
    )
    assert "hookSpecificOutput" in out_a1
    assert "3 autonomous tool calls" in out_a1["hookSpecificOutput"]["additionalContext"]

    # Session B triggers independently without wiping Session A's last_mantra=3!
    out_b1 = mantra_mod.process_hook_payload(
        json.dumps(
            {
                "sessionId": "sess-B",
                "messages": [{"toolCalls": [{"name": "b1"}, {"name": "b2"}, {"name": "b3"}]}],
            }
        ),
        state_dir=str(state_dir),
        config_override=cfg,
    )
    assert "hookSpecificOutput" in out_b1

    # Re-running Session A still at 3 tool calls must NOT re-fire mantra (proves Session B didn't overwrite Session A!)
    out_a2 = mantra_mod.process_hook_payload(
        json.dumps({"sessionId": "sess-A", "transcript_path": str(jsonl_a)}),
        state_dir=str(state_dir),
        config_override=cfg,
    )
    assert out_a2 == {}


def test_ensure_hooks_mapped_heals_dead_venv_python_path(tmp_path):
    """AIM-DEAD-02: ensure_hooks_mapped() triggers register_hooks() when python binary in hook command is dead."""
    import aim_cli
    import aim_init

    router_file = tmp_path / "aim_router.py"
    router_file.write_text("# router\n", encoding="utf-8")

    dead_py = tmp_path / "deleted_venv" / "bin" / "python3"
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(
        json.dumps(
            {
                "hooks": {
                    "AfterTool": [
                        {
                            "hooks": [
                                {
                                    "name": "cognitive-mantra",
                                    "type": "command",
                                    "command": f"{dead_py} {router_file} cognitive_mantra.py",
                                }
                            ]
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )

    with patch.object(aim_init, "register_hooks") as mock_reg:
        healed = aim_cli.ensure_hooks_mapped(settings_paths=[str(settings_file)])
    assert healed is True
    assert mock_reg.call_count == 1

    # Once command uses a live Python executable and live router_file, ensure_hooks_mapped() is a no-op
    settings_file.write_text(
        json.dumps(
            {
                "hooks": {
                    "AfterTool": [
                        {
                            "hooks": [
                                {
                                    "name": "cognitive-mantra",
                                    "type": "command",
                                    "command": f'"{sys.executable}" "{router_file}" cognitive_mantra.py',
                                }
                            ]
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    with patch.object(aim_init, "register_hooks") as mock_reg_healthy:
        healed_healthy = aim_cli.ensure_hooks_mapped(settings_paths=[str(settings_file)])
    assert healed_healthy is False
    assert mock_reg_healthy.call_count == 0
