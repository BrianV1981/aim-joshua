"""TDD regression & fault-injection suite for Issue #216:
- Ticket-tagged outgoing/incoming session title derivation from HANDOFF.md (ignoring `Project #7`)
- Stage 1 synchronous pre-flight guards (raw-shell foreground abort `rc=2`, missing/empty HANDOFF, loopback CSRF guard)
- Stages 2–5 state-machine retries (dual API+TUI idle proof, unsubmitted `/new` retry without `/new/new` duplication, swallowed-`Enter` `[Pasted text]` retry, secret-redacted timeout/unverified-reset aborts)
- Unmocked CLI subprocess tests (`--dry-run`, `status`, `rename` over real loopback HTTP `ConversationService` & SQLite fallback, non-tmux Desktop `CreateConversation` fallback, and Auto Memory `--mode vessel` `profile.md` + `HANDOFF.md` pinning)
- Live isolated `tmux -L` server E2E test verifying detached supervisor rotation on a real interactive TUI process
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

WORKTREE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_DIR = os.path.join(WORKTREE_ROOT, "joshua_os", ".aim_core")
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)


SAMPLE_HANDOFF = """# J.O.S.H.U.A. — Engineering Handoff

> **Updated:** 2027-01-02T07:00:00-05:00
> **Updated by:** Antigravity CLI (session `abc12345`)
> **Priority Mission:** SHIPPED `#215` + `aim-connect#441` COMPLETE ON Project #7. NEXT: EXECUTE `#174` & `#175` CLI JSON POLISH.
> **Operator:** Test Operator (`@testop`)

---

## 0. COMPLETED WORK (DO NOT REVISIT)
| Session | Work | Status |
|---------|------|--------|
| abc12345 (`#215` + `aim-connect#441`) | **Shipped Cockpit TUI & Auto Memory Switcher:** lossless `./aim mode` round-trip and guided wizard on Project #7. | ✅ SHIPPED |

---

## 2. YOUR MISSION: EXECUTE `#174` & `#175` CLI UX POLISH
Complete `--json` consistency across diagnostic routes on Board #7.

---

## 9. IMMEDIATE NEXT STEPS
1. Claim `#174` on Project #7 and spawn worktree.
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


def test_ticket_title_extraction_ignores_project_board_numbers_and_formats_both_sessions():
    """`derive_session_titles_from_handoff` extracts real issue IDs while ignoring `Project #7` / `Board #7`."""
    from aim_relay import build_pinned_turn1_payload, derive_session_titles_from_handoff

    titles = derive_session_titles_from_handoff(SAMPLE_HANDOFF, workspace_name="aim-joshua")
    assert "#7" not in titles["outgoing_title"]
    assert "#7" not in titles["incoming_title"]
    assert "#215" in titles["outgoing_title"]
    assert "aim-connect#441" in titles["outgoing_title"]
    assert "#174" in titles["incoming_title"]
    assert "#175" in titles["incoming_title"]

    pinned_vessel = build_pinned_turn1_payload(
        SAMPLE_HANDOFF,
        profile_text="# Operator Profile\n- **Operator Name:** Taylor\n",
        auto_memory_mode=True,
        incoming_title=titles["incoming_title"],
    )
    assert "AUTO MEMORY MODE (Vessel)" in pinned_vessel
    assert "Operator Profile" in pinned_vessel
    assert "Pinned Mission Digest" in pinned_vessel
    assert "do NOT echo the full HANDOFF.md back" in pinned_vessel


def test_preflight_blocks_raw_shell_missing_handoff_and_non_loopback_csrf(tmp_path):
    """Stage 1 fails closed on raw shells (`bash`/`pwsh`), missing/empty HANDOFF.md, and non-loopback LS addresses."""
    import aim_relay
    import bootstrap_install

    # 1. Loopback guard blocks CSRF token exfiltration to external hosts or HTTPS redirects
    with pytest.raises(ValueError, match="non-loopback"):
        aim_relay.validate_loopback_address("evil.example.com:41164")
    with pytest.raises(ValueError, match="non-http"):
        aim_relay.validate_loopback_address("https://127.0.0.1:41164")
    base, host = aim_relay.validate_loopback_address("localhost:41164")
    assert base == "http://localhost:41164" and host == "localhost"

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    proj = tmp_path / "relay-guards"
    bootstrap_install.install_project(
        str(proj),
        mode="clean",
        source_dir=WORKTREE_ROOT,
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )

    # 2. Missing HANDOFF.md fails closed
    with pytest.raises(aim_relay.RelayError) as exc_missing:
        aim_relay.prepare_and_launch_relay(proj, tmux_target="%1", env=_hermetic_env(fake_home))
    assert exc_missing.value.code == "MISSING_HANDOFF"

    # 3. Empty/stub HANDOFF.md fails closed
    (proj / "HANDOFF.md").write_text("# Stub\n", encoding="utf-8")
    with pytest.raises(aim_relay.RelayError) as exc_empty:
        aim_relay.prepare_and_launch_relay(proj, tmux_target="%1", env=_hermetic_env(fake_home))
    assert exc_empty.value.code == "EMPTY_HANDOFF"

    # 4. Raw shell foreground (`bash` / `pwsh`) hard-aborts with rc=2 before detaching or pasting
    (proj / "HANDOFF.md").write_text(SAMPLE_HANDOFF, encoding="utf-8")

    def _fake_raw_shell_tmux(argv: list[str], _timeout: float):
        return subprocess.CompletedProcess(argv, 0, stdout="my-sess\t%9\tbash\n", stderr="")

    with pytest.raises(aim_relay.RelayError) as exc_shell:
        aim_relay.prepare_and_launch_relay(
            proj,
            tmux_target="%9",
            skip_seal=True,
            env=_hermetic_env(fake_home),
            run_tmux_fn=_fake_raw_shell_tmux,
        )
    assert exc_shell.value.code == "RAW_SHELL_FOREGROUND"
    assert exc_shell.value.exit_code == 2


def test_state_machine_retries_swallowed_reset_and_swallowed_enter_and_renames_sessions(tmp_path):
    """Fault-injection test: worker waits for dual API+TUI idle, retries unsubmitted `/new` without `/new/new`, retries swallowed `[Pasted text]` Enter, and renames incoming session."""
    import aim_relay
    import bootstrap_install

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    proj = tmp_path / "flaky-tui-proj"
    bootstrap_install.install_project(
        str(proj),
        mode="clean",
        source_dir=WORKTREE_ROOT,
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )
    (proj / "HANDOFF.md").write_text(SAMPLE_HANDOFF, encoding="utf-8")

    # Simulated state of ConversationService + flaky tmux TUI
    sim = {
        "idle_polls": 0,
        "phase": "busy_outgoing",
        "paste_calls": [],
        "enter_count": 0,
        "renamed": {},
        "new_conv_visible": False,
        "new_conv_running": False,
    }

    def _mock_http(url: str, _headers: dict, body: dict, _timeout: float) -> dict:
        if url.endswith("/GetConversation"):
            rstate = "RUN_STATE_RUNNING" if sim["phase"] == "busy_outgoing" else "RUN_STATE_IDLE"
            return {"id": body["conversationId"], "state": {"runState": rstate}}
        if url.endswith("/ListConversations"):
            convs = [{"id": "conv-old-111", "state": {"runState": "RUN_STATE_IDLE"}}]
            if sim["new_conv_visible"]:
                convs.insert(
                    0,
                    {
                        "id": "conv-new-222",
                        "state": {"runState": "RUN_STATE_RUNNING" if sim["new_conv_running"] else "RUN_STATE_IDLE"},
                    },
                )
            return {"conversations": convs}
        if url.endswith("/UpdateConversation"):
            cid = body["conversationId"]
            title = body["annotations"]["title"]
            sim["renamed"][cid] = title
            return {"id": cid, "annotations": {"title": title}}
        raise AssertionError(f"Unexpected URL: {url}")

    cs_client = aim_relay.ConversationServiceClient("127.0.0.1:41164", "secret-csrf", http_post_fn=_mock_http)

    buffers: dict[str, str] = {}

    def _mock_tmux(argv: list[str], _timeout: float):
        cmd_idx = 3 if (len(argv) > 2 and argv[1] == "-L") else 1
        verb = argv[cmd_idx]
        if verb == "display-message":
            return subprocess.CompletedProcess(argv, 0, stdout="aim-test\t%5\tagy.real\n", stderr="")
        if verb == "set-buffer":
            bname = argv[cmd_idx + 2]
            buffers[bname] = argv[-1]
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if verb == "paste-buffer":
            bname = argv[cmd_idx + 2]
            txt = buffers.pop(bname, "")
            sim["paste_calls"].append(txt)
            if txt == "/new":
                sim["phase"] = "reset_pasted_unsubmitted"
            elif "TURN-1 PINNED CONTEXT" in txt:
                sim["phase"] = "pin_pasted_unsubmitted"
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if verb == "send-keys" and argv[-1] == "Enter":
            sim["enter_count"] += 1
            # Fault 1: First Enter after `/new` is swallowed! Second Enter succeeds.
            if sim["phase"] == "reset_pasted_unsubmitted":
                sim["phase"] = "reset_swallowed_once"
            elif sim["phase"] == "reset_swallowed_once":
                sim["phase"] = "reset_complete"
                sim["new_conv_visible"] = True
            # Fault 2: First Enter after Turn-1 paste is swallowed! Second Enter triggers RUN_STATE_RUNNING.
            elif sim["phase"] == "pin_pasted_unsubmitted":
                sim["phase"] = "pin_swallowed_once"
            elif sim["phase"] == "pin_swallowed_once":
                sim["phase"] = "pin_submitted_running"
                sim["new_conv_running"] = True
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if verb == "capture-pane":
            if sim["phase"] == "busy_outgoing":
                sim["idle_polls"] += 1
                if sim["idle_polls"] >= 2:
                    sim["phase"] = "idle_ready"
                return subprocess.CompletedProcess(
                    argv, 0, stdout="⣯ Working...\n>\nesc to cancel\n", stderr=""
                )
            if sim["phase"] == "idle_ready":
                return subprocess.CompletedProcess(
                    argv, 0, stdout="Previous output line 1\nPrevious output line 2\n>\n? for shortcuts\n", stderr=""
                )
            if sim["phase"] in ("reset_pasted_unsubmitted", "reset_swallowed_once"):
                return subprocess.CompletedProcess(argv, 0, stdout="> /new\n? for shortcuts\n", stderr="")
            if sim["phase"] == "reset_complete":
                return subprocess.CompletedProcess(argv, 0, stdout="New conversation\n>\n? for shortcuts\n", stderr="")
            if sim["phase"] in ("pin_pasted_unsubmitted", "pin_swallowed_once"):
                return subprocess.CompletedProcess(
                    argv, 0, stdout="> [Pasted text #1 +38 lines]\n? for shortcuts\n", stderr=""
                )
            if sim["phase"] == "pin_submitted_running":
                return subprocess.CompletedProcess(
                    argv, 0, stdout="⢿ Loading...\n>\nesc to cancel\n", stderr=""
                )
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    fake_now = [100.0]

    def _fake_sleep(dt: float) -> None:
        fake_now[0] += dt

    spec = {
        "relay_id": "test_relay_001",
        "workspace_dir": str(proj),
        "pane_target": "%5",
        "harness": "agy",
        "outgoing_session_id": "conv-old-111",
        "outgoing_title": "[#215] Completed TUI",
        "incoming_title": "[#174, #175] CLI JSON Polish",
        "pinned_payload": aim_relay.build_pinned_turn1_payload(SAMPLE_HANDOFF, incoming_title="[#174, #175] CLI JSON Polish"),
        "idle_timeout": 10.0,
        "step_timeout": 6.0,
        "poll_interval": 0.1,
        "max_retries": 3,
    }

    receipt = aim_relay.execute_relay_worker(
        spec,
        env=_hermetic_env(fake_home),
        run_tmux_fn=_mock_tmux,
        cs_client=cs_client,
        sleep_fn=_fake_sleep,
        clock_fn=lambda: fake_now[0],
    )
    assert receipt["status"] == "COMPLETED", receipt
    assert receipt["incoming_session_id"] == "conv-new-222"
    assert receipt["retries"]["reset"] == 1
    assert receipt["retries"]["submit"] == 1
    # Crucial: `/new` was only pasted ONCE (retry sent Enter only, never `/new/new`!)
    assert sim["paste_calls"].count("/new") == 1
    assert sim["renamed"]["conv-new-222"] == "[#174, #175] CLI JSON Polish"


def test_state_machine_aborts_cleanly_on_idle_timeout_and_unverified_reset_with_secret_redaction(tmp_path):
    """Worker aborts without pasting HANDOFF.md when outgoing turn never idles or `/clear` never resets, redacting secrets in diagnostics."""
    import aim_relay
    import bootstrap_install

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    proj = tmp_path / "abort-proj"
    bootstrap_install.install_project(
        str(proj),
        mode="clean",
        source_dir=WORKTREE_ROOT,
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )

    pasted: list[str] = []
    fake_clock = [0.0]

    def _always_busy_tmux(argv: list[str], _timeout: float):
        verb = argv[1]
        if verb == "display-message":
            return subprocess.CompletedProcess(argv, 0, stdout="s\t%1\tagy.real\n", stderr="")
        if verb == "paste-buffer":
            pasted.append("PASTED")
        if verb == "capture-pane":
            return subprocess.CompletedProcess(
                argv,
                0,
                stdout="Leak sk-1234567890abcdefghijklmnop\n⣯ Working...\nesc to cancel\n",
                stderr="",
            )
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    rec_timeout = aim_relay.execute_relay_worker(
        {
            "relay_id": "t_idle_fail",
            "workspace_dir": str(proj),
            "pane_target": "%1",
            "harness": "agy",
            "pinned_payload": "SECRET HANDOFF",
            "idle_timeout": 1.0,
            "step_timeout": 2.0,
            "poll_interval": 0.3,
            "max_retries": 2,
        },
        env=_hermetic_env(fake_home),
        run_tmux_fn=_always_busy_tmux,
        sleep_fn=lambda dt: fake_clock.__setitem__(0, fake_clock[0] + dt),
        clock_fn=lambda: fake_clock[0],
    )
    assert rec_timeout["status"] == "FAILED_IDLE_TIMEOUT"
    assert not pasted, "Must NEVER paste /new or HANDOFF.md while outgoing turn is still busy"
    assert "sk-1234567890" not in rec_timeout.get("diagnostic_tail", "")

    # Case 2: Idle succeeds, `/clear` on `claude` never clears old history -> aborts with FAILED_RESET_UNVERIFIED
    pasted_buffers: list[str] = []
    buf_store: dict[str, str] = {}
    clock2 = [0.0]

    def _stuck_reset_tmux(argv: list[str], _timeout: float):
        verb = argv[1]
        if verb == "display-message":
            return subprocess.CompletedProcess(argv, 0, stdout="s\t%2\tclaude\n", stderr="")
        if verb == "set-buffer":
            buf_store[argv[3]] = argv[-1]
        if verb == "paste-buffer":
            pasted_buffers.append(buf_store.get(argv[3], ""))
        if verb == "capture-pane":
            return subprocess.CompletedProcess(
                argv,
                0,
                stdout="Old message A\nOld message B\nOld message C\nOld message D\n>\n? for shortcuts\n",
                stderr="",
            )
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    rec_rst = aim_relay.execute_relay_worker(
        {
            "relay_id": "t_rst_fail",
            "workspace_dir": str(proj),
            "pane_target": "%2",
            "harness": "claude",
            "pinned_payload": "FULL HANDOFF CONTENT",
            "idle_timeout": 2.0,
            "step_timeout": 1.2,
            "poll_interval": 0.2,
            "max_retries": 2,
        },
        env=_hermetic_env(fake_home),
        run_tmux_fn=_stuck_reset_tmux,
        sleep_fn=lambda dt: clock2.__setitem__(0, clock2[0] + dt),
        clock_fn=lambda: clock2[0],
    )
    assert rec_rst["status"] == "FAILED_RESET_UNVERIFIED"
    assert all("FULL HANDOFF CONTENT" not in p for p in pasted_buffers), "Must abort before pasting HANDOFF into stale session"


def test_unmocked_cli_rename_http_and_sqlite_and_desktop_create_and_vessel_mode(tmp_path):
    """Unmocked subprocess E2E across `./aim relay rename`, Desktop `CreateConversation` fallback, and Auto Memory (`--mode vessel`) seats."""
    import bootstrap_install

    fake_home = tmp_path / "home"
    agy_legacy = fake_home / ".gemini" / "antigravity-cli"
    (agy_legacy / "cache").mkdir(parents=True)

    # Seed SQLite + JSON metadata fallback fixture
    db_file = agy_legacy / "conversation_summaries.db"
    with sqlite3.connect(str(db_file)) as conn:
        conn.execute("CREATE TABLE conversation_summaries (conversation_id TEXT PRIMARY KEY, title TEXT, preview TEXT)")
        conn.execute("INSERT INTO conversation_summaries VALUES ('sid-sqlite-1', 'Old Title', 'Old Preview')")
        conn.commit()
    meta_file = agy_legacy / "cache" / "conversation_metadata.json"
    meta_file.write_text(
        json.dumps({"conversations": {"sid-sqlite-1": {"summary": {"Title": "Old Title", "Preview": "Old Preview"}}}}),
        encoding="utf-8",
    )

    seat = tmp_path / "vessel-relay-seat"
    bootstrap_install.install_project(
        str(seat),
        mode="vessel",
        source_dir=WORKTREE_ROOT,
        vessel_template="personal",
        vessel_name="RelayPilot",
        operator_name="Brian",
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )
    (seat / "HANDOFF.md").write_text(SAMPLE_HANDOFF, encoding="utf-8")

    cli_script = str(seat / "joshua_os" / ".aim_core" / "aim_cli.py")
    env = _hermetic_env(fake_home)

    # 1. SQLite fallback rename via `./aim relay rename --from-handoff --session-id sid-sqlite-1 --json`
    r_ren_sql = subprocess.run(
        [sys.executable, cli_script, "relay", "rename", "--from-handoff", "--session-id", "sid-sqlite-1", "--json"],
        cwd=str(seat),
        env=env,
        capture_output=True,
        encoding="utf-8",
        text=True,
        timeout=30,
    )
    assert r_ren_sql.returncode == 0, r_ren_sql.stderr
    ren_payload = json.loads(r_ren_sql.stdout)
    assert ren_payload["ok"] is True and ren_payload["method"] == "sqlite_fallback"
    assert "#215" in ren_payload["title"]
    with sqlite3.connect(str(db_file)) as conn:
        row = conn.execute("SELECT title FROM conversation_summaries WHERE conversation_id = 'sid-sqlite-1'").fetchone()
    assert row is not None and "#215" in row[0]

    # 2. Spin up a real local loopback HTTP ConversationService server to test Desktop/Win11 CreateConversation + HTTP rename
    recorded_http: list[tuple[str, dict]] = []

    class _FakeCSHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            recorded_http.append((self.path, body))
            if self.path.endswith("/UpdateConversation"):
                resp = {"id": body["conversationId"], "annotations": body["annotations"]}
            elif self.path.endswith("/CreateConversation"):
                resp = {"conversation": {"id": "conv-created-777", "annotations": {"title": body.get("title", "")}}}
            else:
                resp = {"id": body.get("conversationId", ""), "state": {"runState": "RUN_STATE_IDLE"}}
            raw = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_args):
            return

    server = HTTPServer(("127.0.0.1", 0), _FakeCSHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        cs_env = {
            **env,
            "ANTIGRAVITY_LS_ADDRESS": f"127.0.0.1:{port}",
            "ANTIGRAVITY_CSRF_TOKEN": "loopback-test-csrf",
            "ANTIGRAVITY_CONVERSATION_ID": "conv-out-555",
            "ANTIGRAVITY_PROJECT_ID": "proj-vessel",
        }
        r_blocked_vessel = subprocess.run(
            [sys.executable, cli_script, "relay", "--skip-seal", "--json"],
            cwd=str(seat),
            env=cs_env,
            capture_output=True,
            encoding="utf-8",
            text=True,
            timeout=30,
        )
        assert r_blocked_vessel.returncode == 2, "Vessel API seats must reject ./aim relay by default (#217)"
        blocked_out = json.loads(r_blocked_vessel.stdout)
        assert blocked_out["ok"] is False
        assert blocked_out["code"] == "API_PIPELINE_PROTECTED"
        assert "BatonRelayStore" in blocked_out["error"]

        # Explicit `--allow-oauth-vessel` opt-in permits an OAuth CLI inside a Vessel directory
        r_relay = subprocess.run(
            [sys.executable, cli_script, "relay", "--allow-oauth-vessel", "--skip-seal", "--json"],
            cwd=str(seat),
            env=cs_env,
            capture_output=True,
            encoding="utf-8",
            text=True,
            timeout=30,
        )
        assert r_relay.returncode == 0, f"stdout:\n{r_relay.stdout}\nstderr:\n{r_relay.stderr}"
        rel_out = json.loads(r_relay.stdout)
        assert rel_out["ok"] is True
        assert rel_out["status"] == "COMPLETED"
        assert rel_out["transport"] == "conversation_service_create"
        assert rel_out["incoming_session_id"] == "conv-created-777"

        # Verify CreateConversation received both `profile.md` (Auto Memory Mode) and `HANDOFF.md`
        create_calls = [b for p, b in recorded_http if p.endswith("/CreateConversation")]
        assert len(create_calls) == 1
        sent_prompt = create_calls[0]["prompt"][0]["text"]
        assert "Operator Profile" in sent_prompt and "Brian" in sent_prompt
        assert "EXECUTE `#174` & `#175`" in sent_prompt

        # Verify `./aim relay status --json` reads the persisted receipt with ZERO leaked CSRF tokens on disk
        r_stat = subprocess.run(
            [sys.executable, cli_script, "relay", "status", "--json"],
            cwd=str(seat),
            env=env,
            capture_output=True,
            encoding="utf-8",
            text=True,
            timeout=30,
        )
        assert r_stat.returncode == 0
        stat_json = json.loads(r_stat.stdout)
        assert stat_json["status"] == "COMPLETED"
        assert "loopback-test-csrf" not in (seat / "joshua_os" / "archive" / "relay" / "last_relay.json").read_text(
            encoding="utf-8"
        )
    finally:
        server.shutdown()


@pytest.mark.skipif(shutil.which("tmux") is None, reason="POSIX live tmux server E2E test")
def test_live_isolated_tmux_server_end_to_end_detached_relay(tmp_path):
    """Real detached `./aim relay` E2E against a private `tmux -L` socket running a simulated interactive CLI TUI."""
    import bootstrap_install

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    proj = tmp_path / "live-tmux-proj"
    bootstrap_install.install_project(
        str(proj),
        mode="clean",
        source_dir=WORKTREE_ROOT,
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )
    (proj / "HANDOFF.md").write_text(SAMPLE_HANDOFF, encoding="utf-8")

    received_file = tmp_path / "turn1_received.txt"
    sim_harness = tmp_path / "agy_sim_tui.py"
    sim_harness.write_text(
        f"""#!/usr/bin/env python3
import sys, time

# Start mid-turn busy for 0.6s (simulating outgoing agent finishing its final response)
print("⣯ Working...", flush=True)
print("esc to cancel", flush=True)
time.sleep(0.6)
print("\\033[2J\\033[HOld turn output line 1\\nOld turn output line 2\\nOld turn output line 3", flush=True)
print("> ", flush=True)
print("? for shortcuts", flush=True)

buf = []
reset_done = False
for raw_line in sys.stdin:
    line = raw_line.rstrip("\\r\\n")
    if not reset_done:
        if "/new" in line:
            reset_done = True
            print("\\033[2J\\033[HNew conversation started", flush=True)
            print("> ", flush=True)
            print("? for shortcuts", flush=True)
        continue
    buf.append(line)
    joined = "\\n".join(buf)
    if "IMMEDIATE NEXT STEPS" in joined:
        with open({str(received_file)!r}, "w", encoding="utf-8") as fh:
            fh.write(joined)
        print("⢿ Loading...", flush=True)
        print("esc to cancel", flush=True)
        time.sleep(3.0)
        break
""",
        encoding="utf-8",
    )
    sim_harness.chmod(0o755)

    # Create a symlink named `agy-sim` -> python3 so `#{pane_current_command}` reports `agy-sim` (not raw `bash`)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    agy_link = bin_dir / "agy-sim"
    agy_link.symlink_to(sys.executable)

    sock_name = f"aim_relay_t216_{os.getpid()}"
    env = {**_hermetic_env(fake_home), "AIM_TMUX_SOCKET": sock_name}
    try:
        subprocess.run(
            ["tmux", "-L", sock_name, "new-session", "-d", "-s", "relaytest", str(agy_link), "-u", str(sim_harness)],
            env=env,
            check=True,
            timeout=15,
        )
        time.sleep(0.2)

        cli_script = str(proj / "joshua_os" / ".aim_core" / "aim_cli.py")
        r_launch = subprocess.run(
            [
                sys.executable,
                cli_script,
                "relay",
                "--tmux-target",
                "=relaytest:",
                "--harness",
                "agy",
                "--skip-seal",
                "--idle-timeout",
                "10",
                "--step-timeout",
                "8",
                "--json",
            ],
            cwd=str(proj),
            env=env,
            capture_output=True,
            encoding="utf-8",
            text=True,
            timeout=20,
        )
        assert r_launch.returncode == 0, f"stdout:\n{r_launch.stdout}\nstderr:\n{r_launch.stderr}"
        launched = json.loads(r_launch.stdout)
        assert launched["status"] == "PENDING"
        assert int(launched["worker_pid"]) > 0

        # Poll `./aim relay status --json` for detached completion
        final_status = None
        for _ in range(40):
            time.sleep(0.25)
            r_st = subprocess.run(
                [sys.executable, cli_script, "relay", "status", "--json"],
                cwd=str(proj),
                env=env,
                capture_output=True,
                encoding="utf-8",
                text=True,
                timeout=10,
            )
            st_obj = json.loads(r_st.stdout)
            if st_obj.get("status") not in ("PENDING", "WAIT_IDLE", "RESETTING", "INJECTING"):
                final_status = st_obj
                break

        assert final_status is not None, "Detached relay worker did not complete within 10s"
        assert final_status["status"] == "COMPLETED", final_status
        assert received_file.is_file(), "Simulated TUI never received Turn-1 pinned HANDOFF.md"
        received_txt = received_file.read_text(encoding="utf-8")
        assert "TURN-1 PINNED CONTEXT" in received_txt
        assert "EXECUTE `#174` & `#175` CLI UX POLISH" in received_txt
    finally:
        subprocess.run(["tmux", "-L", sock_name, "kill-server"], capture_output=True, timeout=10)
