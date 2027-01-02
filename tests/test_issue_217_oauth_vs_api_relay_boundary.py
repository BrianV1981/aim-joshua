"""TDD regression suite for Issue #217:
Enforce strict Two-Lane boundary separating pure API / OpenCode / BatonRelayStore continuity
from the OAuth-TUI `./aim relay` workaround (`agy`, `claude`, `codex`, `grok` only).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

WORKTREE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_DIR = os.path.join(WORKTREE_ROOT, "joshua_os", ".aim_core")
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)


SAMPLE_HANDOFF = """# J.O.S.H.U.A. — Engineering Handoff

> **Updated:** 2027-01-02T15:00:00-05:00
> **Updated by:** Antigravity CLI (session `test217`)
> **Priority Mission:** SHIPPED `#217` TWO-LANE API BOUNDARY. NEXT: `#174` CLI JSON.
> **Operator:** Test Operator (`@testop`)

---

## 0. COMPLETED WORK (DO NOT REVISIT)
| Session | Work | Status |
|---------|------|--------|
| test217 (`#217`) | Enforced OAuth-TUI vs API/OpenCode boundary. | ✅ SHIPPED |

---

## 2. YOUR MISSION: `#174` CLI JSON
Execute next deliverable.

---

## 9. IMMEDIATE NEXT STEPS
1. Claim `#174`.
"""


def _hermetic_env(fake_home: Path) -> dict[str, str]:
    clean = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("ANTIGRAVITY_") and k not in ("TMUX", "TMUX_PANE", "AIM_TMUX_SOCKET")
    }
    return {
        **clean,
        "HOME": str(fake_home),
        "USERPROFILE": str(fake_home),
        "AIM_ENGINE_ROOT": str(fake_home / ".aim" / "engine"),
        "AIM_TELEMETRY_PATH": str(fake_home / ".aim" / "mcp_calls.jsonl"),
        "AIM_LOG_PATH": str(fake_home / ".aim" / "logs" / "aim.log"),
    }


def test_vessel_handbook_and_seat_lance_index_contain_zero_tmux_relay_references(tmp_path):
    """`VESSEL_OS.md` and `--mode vessel` seats must keep BatonRelayStore pure with zero `aim relay` references."""
    import bootstrap_install
    from lance_backend import VectorBackend

    tpl_vessel_os = Path(CORE_DIR, "templates", "VESSEL_OS.md").read_text(encoding="utf-8")
    assert "aim relay" not in tpl_vessel_os
    assert "prepare_baton_handoff" in tpl_vessel_os
    assert "conversations.db" in tpl_vessel_os

    root_agents = Path(WORKTREE_ROOT, "AGENTS.md").read_text(encoding="utf-8")
    tpl_agents = Path(CORE_DIR, "templates", "default_AGENTS.md").read_text(encoding="utf-8")
    assert root_agents == tpl_agents
    assert "BatonRelayStore" in root_agents and "opencode" in root_agents

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    seat = tmp_path / "pure-api-seat"
    bootstrap_install.install_project(
        str(seat),
        mode="vessel",
        source_dir=WORKTREE_ROOT,
        vessel_template="analyst",
        vessel_name="PureAnalyst",
        operator_name="Taylor",
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )

    for rel in ("AGENTS.md", "VESSEL.md", "docs/VESSEL_OS.md", "joshua_os/joshua_os_docs/VESSEL_OS.md"):
        doc_txt = (seat / rel).read_text(encoding="utf-8")
        assert "aim relay" not in doc_txt, f"TUI relay reference leaked into Vessel seat file {rel}"

    vb = VectorBackend(path=str(seat / "joshua_os" / "memory_lance"))
    for row in vb.get_table().to_arrow().to_pylist():
        assert "aim relay" not in str(row.get("content") or ""), (
            f"TUI relay reference leaked into Vessel memory_lance chunk {row.get('session_id')}"
        )


def test_opencode_and_vessel_api_lane_fail_closed_with_rc_2_before_any_mutation(tmp_path):
    """`opencode` panes/flags and `--mode vessel` seats fail closed (`rc=2`, `API_PIPELINE_PROTECTED`) without touching tmux buffers or seat files."""
    import aim_relay
    import bootstrap_install

    assert set(aim_relay.HARNESS_RESET_COMMANDS.keys()) == {"agy", "claude", "codex", "grok"}
    assert "opencode" not in aim_relay.OAUTH_TUI_HARNESSES
    assert "opencode" in aim_relay.API_NATIVE_HARNESSES

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    dev_proj = tmp_path / "dev-opencode"
    bootstrap_install.install_project(
        str(dev_proj),
        mode="clean",
        source_dir=WORKTREE_ROOT,
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )
    (dev_proj / "HANDOFF.md").write_text(SAMPLE_HANDOFF, encoding="utf-8")

    tmux_calls: list[list[str]] = []

    def _fake_opencode_pane(argv: list[str], _timeout: float):
        tmux_calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, stdout="oc-sess\t%3\topencode\n", stderr="")

    # 1. Auto-detected `opencode` foreground pane is blocked fail-closed (even on dry_run or allow_oauth_vessel)
    for dry in (True, False):
        with pytest.raises(aim_relay.RelayError) as exc_oc:
            aim_relay.prepare_and_launch_relay(
                dev_proj,
                tmux_target="%3",
                harness="auto",
                allow_oauth_vessel=True,
                dry_run=dry,
                skip_seal=True,
                env=_hermetic_env(fake_home),
                run_tmux_fn=_fake_opencode_pane,
            )
        assert exc_oc.value.code == "API_PIPELINE_PROTECTED"
        assert exc_oc.value.exit_code == 2
        assert "OpenCode" in str(exc_oc.value)

    # Zero paste-buffer / set-buffer / send-keys calls occurred
    assert all("paste-buffer" not in c and "send-keys" not in c for c in tmux_calls)

    # 2. Explicit `--harness opencode` on CLI is rejected with exit code 2
    cli_script = str(dev_proj / "joshua_os" / ".aim_core" / "aim_cli.py")
    r_bad_flag = subprocess.run(
        [sys.executable, cli_script, "relay", "--harness", "opencode", "--dry-run", "--json"],
        cwd=str(dev_proj),
        env=_hermetic_env(fake_home),
        capture_output=True,
        encoding="utf-8",
        text=True,
        timeout=20,
    )
    assert r_bad_flag.returncode == 2

    # 3. `--mode vessel` workspace fails closed (`rc=2` `API_PIPELINE_PROTECTED`) BEFORE touching or compacting HANDOFF.md
    seat = tmp_path / "vessel-protected"
    bootstrap_install.install_project(
        str(seat),
        mode="vessel",
        source_dir=WORKTREE_ROOT,
        vessel_template="personal",
        vessel_name="ProtectedSeat",
        operator_name="Brian",
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )
    # Write an intentionally oversized HANDOFF.md (>12 KB) to prove `relay` aborts BEFORE compacting or touching seat files
    oversized = SAMPLE_HANDOFF + ("\n- Extra context line for budget test.\n" * 400)
    handoff_file = seat / "HANDOFF.md"
    handoff_file.write_text(oversized, encoding="utf-8")
    before_bytes = handoff_file.read_bytes()

    seat_cli = str(seat / "joshua_os" / ".aim_core" / "aim_cli.py")
    r_seat_block = subprocess.run(
        [sys.executable, seat_cli, "relay", "--json"],
        cwd=str(seat),
        env=_hermetic_env(fake_home),
        capture_output=True,
        encoding="utf-8",
        text=True,
        timeout=20,
    )
    assert r_seat_block.returncode == 2
    payload = json.loads(r_seat_block.stdout)
    assert payload["ok"] is False
    assert payload["code"] == "API_PIPELINE_PROTECTED"
    assert "BatonRelayStore" in payload["error"]
    assert handoff_file.read_bytes() == before_bytes, "Protected Vessel HANDOFF.md must never be mutated by aim relay"
