"""TDD regression suite for Issue #215:
- Lossless on-the-fly `./aim mode [status|toggle|auto|developer] [--json]` round-trip switching
- Symmetrical `./aim init --mode developer` conversion for workspaces born in `--mode vessel`
- Upstream `aim-joshua` kernel repository protection guard
- Overhauled Sovereign Cockpit TUI (`aim_config.py` `--json` / `--status`, mode switcher menu, Ctrl+C safety)
- Guided TTY setup wizard (`bootstrap_install.py --wizard`) and `--headless` backward compatibility
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import MagicMock, patch

WORKTREE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_DIR = os.path.join(WORKTREE_ROOT, "joshua_os", ".aim_core")
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)


def _hermetic_env(fake_home: Path) -> dict[str, str]:
    clean = {
        k: v
        for k, v in os.environ.items()
        if k not in ("AIM_HEADLESS", "AIM_INSTALL_MODE")
    }
    return {
        **clean,
        "CI": "true",
        "HOME": str(fake_home),
        "USERPROFILE": str(fake_home),
        "AIM_ENGINE_ROOT": str(fake_home / ".aim" / "engine"),
        "AIM_TELEMETRY_PATH": str(fake_home / ".aim" / "mcp_calls.jsonl"),
        "AIM_LOG_PATH": str(fake_home / ".aim" / "logs" / "aim.log"),
    }


def test_mode_switch_roundtrip_preserves_custom_developer_and_vessel_state_offline(tmp_path):
    """Unmocked `./aim mode` round-trip (`developer -> auto -> developer -> auto`) preserves all custom files, hooks, models, conversations, and wiki pages offline."""
    from aim_vessel import BatonRelayStore, DEVELOPER_ONLY_MANUALS
    import bootstrap_install
    from lance_backend import VectorBackend
    from test_issue_213_vessel_handbook_and_doc_hygiene import _assert_zero_dev_directives_in_vessel_seat

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    proj = tmp_path / "my-product"
    bootstrap_install.install_project(
        str(proj),
        mode="clean",
        source_dir=WORKTREE_ROOT,
        operator_name="Jordan",
        embedding_provider="google",
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )

    # Customize developer workspace state
    orig_agents = (proj / "AGENTS.md").read_text(encoding="utf-8")
    assert "- **Operator Name:** Jordan" in orig_agents
    custom_dev_agents = orig_agents + "\n## Custom Developer Architecture Rule\n- Enforce strict TypeScript schemas.\n"
    (proj / "AGENTS.md").write_text(custom_dev_agents, encoding="utf-8")

    custom_dev_handoff = "# Developer Sprint Handoff\n\n## 0. COMPLETED WORK\n- Built API v2 in workspace/issue-12\n"
    (proj / "HANDOFF.md").write_text(custom_dev_handoff, encoding="utf-8")

    custom_hook = "#!/bin/sh\n# Custom team lint hook\nexit 0\n"
    hook_path = proj / ".git" / "hooks" / "pre-push"
    hook_path.parent.mkdir(parents=True, exist_ok=True)
    hook_path.write_text(custom_hook, encoding="utf-8")

    wiki_page = proj / "memory-wiki" / "pages" / "api-v2.md"
    wiki_page.parent.mkdir(parents=True, exist_ok=True)
    wiki_page.write_text("# API v2 Notes\n\nGraphQL + REST endpoints.\n", encoding="utf-8")

    cli_script = str(proj / "joshua_os" / ".aim_core" / "aim_cli.py")
    env = _hermetic_env(fake_home)

    # 1. Inspect initial Developer status via `--json`
    r_stat = subprocess.run(
        [sys.executable, cli_script, "mode", "status", "--json"],
        cwd=str(proj),
        env=env,
        capture_output=True,
        encoding="utf-8",
        text=True,
        timeout=30,
    )
    assert r_stat.returncode == 0, r_stat.stderr
    s0 = json.loads(r_stat.stdout)
    assert s0["ok"] is True
    assert s0["mode"] == "developer"
    assert s0["auto_memory"] is False
    assert s0["changed"] is False

    # 2. Switch to Auto Memory Mode (`./aim mode auto --template concierge --name DeskPilot --json`)
    r_auto = subprocess.run(
        [
            sys.executable,
            cli_script,
            "mode",
            "auto",
            "--template",
            "concierge",
            "--name",
            "DeskPilot",
            "--json",
        ],
        cwd=str(proj),
        env=env,
        capture_output=True,
        encoding="utf-8",
        text=True,
        timeout=45,
    )
    assert r_auto.returncode == 0, f"stdout:\n{r_auto.stdout}\nstderr:\n{r_auto.stderr}"
    s1 = json.loads(r_auto.stdout)
    assert s1["ok"] is True and s1["changed"] is True
    assert s1["previous_mode"] == "developer"
    assert s1["mode"] == "vessel"
    assert s1["auto_memory"] is True
    assert s1["template"] == "concierge"
    assert s1["vessel_name"] == "DeskPilot"

    # Verify zero developer directives leaked into Auto Memory seat disk or LanceDB
    _assert_zero_dev_directives_in_vessel_seat(proj)
    assert "Jordan" in (proj / "profile.md").read_text(encoding="utf-8")
    assert hook_path.read_text(encoding="utf-8") == custom_hook

    # Verify user embedding configuration in CONFIG.json survived mode switch
    cfg_vessel = json.loads((proj / "joshua_os" / ".aim_core" / "CONFIG.json").read_text(encoding="utf-8"))
    assert cfg_vessel["models"]["embedding_provider"] == "google"
    assert cfg_vessel["models"]["embedding"] == "gemini-embedding-001"

    # Verify developer GitOps verbs are gated while in Auto Memory Mode
    r_blocked = subprocess.run(
        [sys.executable, cli_script, "fix", "88"],
        cwd=str(proj),
        env=env,
        capture_output=True,
        encoding="utf-8",
        text=True,
        timeout=30,
    )
    assert r_blocked.returncode == 2
    assert "[VESSEL MODE]" in r_blocked.stderr

    # Record an Auto Memory conversation turn, a new wiki page, and a custom Vessel AGENTS.md note
    baton = BatonRelayStore(proj / "conversations.db", handoff_path=proj / "HANDOFF.md")
    baton.record_message("user", "Remember client prefers Tuesday morning calls.")
    (proj / "memory-wiki" / "pages" / "client-prefs.md").write_text(
        "# Client Preferences\n\nTuesday morning calls.\n",
        encoding="utf-8",
    )
    vessel_agents_custom = (proj / "AGENTS.md").read_text(encoding="utf-8") + "\n## Concierge Note\n- Confirm timezones.\n"
    (proj / "AGENTS.md").write_text(vessel_agents_custom, encoding="utf-8")

    # 3. Toggle back to Developer GitOps Mode (`./aim mode toggle --json`)
    r_dev = subprocess.run(
        [sys.executable, cli_script, "mode", "toggle", "--json"],
        cwd=str(proj),
        env=env,
        capture_output=True,
        encoding="utf-8",
        text=True,
        timeout=45,
    )
    assert r_dev.returncode == 0, f"stdout:\n{r_dev.stdout}\nstderr:\n{r_dev.stderr}"
    s2 = json.loads(r_dev.stdout)
    assert s2["ok"] is True and s2["changed"] is True
    assert s2["previous_mode"] == "vessel"
    assert s2["mode"] == "developer"
    assert s2["auto_memory"] is False

    # Verify 100% lossless restoration of Developer files, manuals, hooks, models, AND preservation of Auto Memory data
    assert not (proj / "config" / "vessel.json").exists()
    assert not (proj / "VESSEL.md").exists()
    assert (proj / "AGENTS.md").read_text(encoding="utf-8") == custom_dev_agents
    assert (proj / "HANDOFF.md").read_text(encoding="utf-8") == custom_dev_handoff
    assert (proj / "TOOLS.md").is_file()
    assert hook_path.read_text(encoding="utf-8") == custom_hook

    for dev_manual in DEVELOPER_ONLY_MANUALS:
        assert (proj / "joshua_os" / "joshua_os_docs" / dev_manual).is_file(), f"Missing restored {dev_manual}"

    vb = VectorBackend(path=str(proj / "joshua_os" / "memory_lance"))
    sids_after = {str(r.get("session_id") or "") for r in vb.get_table().to_arrow().to_pylist()}
    assert "foundation-VESSEL.md" not in sids_after
    assert "foundation-joshua_os/joshua_os_docs/VESSEL_OS.md" not in sids_after
    assert "foundation-joshua_os/joshua_os_docs/GITOPS_DEPLOYMENT.md" in sids_after

    # Auto Memory turns & wiki pages remain untouched
    assert (proj / "conversations.db").is_file()
    assert (proj / "profile.md").is_file()
    assert (proj / "memory-wiki" / "pages" / "api-v2.md").is_file()
    assert (proj / "memory-wiki" / "pages" / "client-prefs.md").is_file()
    baton_check = BatonRelayStore(proj / "conversations.db", handoff_path=proj / "HANDOFF.md")
    hits = baton_check.search_conversation_history("Tuesday")
    assert len(hits) == 1

    # 4. Toggle back to Auto Memory Mode a second time — Vessel customizations restore cleanly
    r_auto2 = subprocess.run(
        [sys.executable, cli_script, "mode", "toggle", "--json"],
        cwd=str(proj),
        env=env,
        capture_output=True,
        encoding="utf-8",
        text=True,
        timeout=45,
    )
    assert r_auto2.returncode == 0, r_auto2.stderr
    s3 = json.loads(r_auto2.stdout)
    assert s3["mode"] == "vessel" and s3["template"] == "concierge" and s3["vessel_name"] == "DeskPilot"
    assert "## Concierge Note" in (proj / "AGENTS.md").read_text(encoding="utf-8")


def test_workspace_born_in_vessel_mode_converts_cleanly_to_developer_via_aim_init_and_mode_cli(tmp_path):
    """A workspace originally installed with `--mode vessel` restores all 11 developer manuals, full AGENTS.md, and removes Vessel pre-push guard when switched to developer mode."""
    from aim_vessel import DEVELOPER_ONLY_MANUALS
    import bootstrap_install

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    seat = tmp_path / "born-vessel"
    bootstrap_install.install_project(
        str(seat),
        mode="vessel",
        source_dir=WORKTREE_ROOT,
        vessel_template="analyst",
        vessel_name="AlphaAnalyst",
        operator_name="Casey",
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )

    pre_push = seat / ".git" / "hooks" / "pre-push"
    assert pre_push.is_file()
    assert "Vessel seat is configured as LOCAL-ONLY" in pre_push.read_text(encoding="utf-8")

    cli_script = str(seat / "joshua_os" / ".aim_core" / "aim_cli.py")
    env = _hermetic_env(fake_home)

    # Convert via `./aim init --mode developer --headless`
    r_init_dev = subprocess.run(
        [sys.executable, cli_script, "init", "--mode", "developer", "--headless"],
        cwd=str(seat),
        env=env,
        capture_output=True,
        encoding="utf-8",
        text=True,
        timeout=45,
    )
    assert r_init_dev.returncode == 0, f"stdout:\n{r_init_dev.stdout}\nstderr:\n{r_init_dev.stderr}"

    r_stat = subprocess.run(
        [sys.executable, cli_script, "mode", "status", "--json"],
        cwd=str(seat),
        env=env,
        capture_output=True,
        encoding="utf-8",
        text=True,
        timeout=30,
    )
    assert r_stat.returncode == 0
    payload = json.loads(r_stat.stdout)
    assert payload["mode"] == "developer" and payload["auto_memory"] is False
    assert not pre_push.exists(), "Vessel local-only pre-push guard must be removed on developer conversion"
    for dev_manual in DEVELOPER_ONLY_MANUALS:
        assert (seat / "joshua_os" / "joshua_os_docs" / dev_manual).is_file()

    dev_agents = (seat / "AGENTS.md").read_text(encoding="utf-8")
    assert "THE GITOPS WORKFLOW (WORKTREES)" in dev_agents
    assert "- **Operator Name:** Casey" in dev_agents


def test_upstream_kernel_guard_refuses_mode_switch_on_aim_joshua_repo(tmp_path):
    """`./aim mode auto --json` refuses to mutate the upstream `aim-joshua` kernel repository."""
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    cli_script = os.path.join(WORKTREE_ROOT, "joshua_os", ".aim_core", "aim_cli.py")
    res = subprocess.run(
        [sys.executable, cli_script, "mode", "auto", "--json"],
        cwd=WORKTREE_ROOT,
        env=_hermetic_env(fake_home),
        capture_output=True,
        encoding="utf-8",
        text=True,
        timeout=30,
    )
    assert res.returncode == 1
    body = json.loads(res.stdout)
    assert body["ok"] is False
    assert "upstream aim-joshua kernel" in body["error"]
    assert not os.path.exists(os.path.join(WORKTREE_ROOT, "config", "vessel.json"))


def test_cockpit_tui_snapshot_cli_and_interactive_mode_switch(tmp_path, monkeypatch):
    """`./aim config --json` / `--status` emit full v1.12 telemetry and `workspace_mode_menu()` toggles Auto Memory interactively."""
    import aim_config
    import bootstrap_install

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    proj = tmp_path / "cockpit-app"
    bootstrap_install.install_project(
        str(proj),
        mode="clean",
        source_dir=WORKTREE_ROOT,
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )

    cli_script = str(proj / "joshua_os" / ".aim_core" / "aim_cli.py")
    env = _hermetic_env(fake_home)

    r_json = subprocess.run(
        [sys.executable, cli_script, "config", "--json"],
        cwd=str(proj),
        env=env,
        capture_output=True,
        encoding="utf-8",
        text=True,
        timeout=30,
    )
    assert r_json.returncode == 0, r_json.stderr
    snap = json.loads(r_json.stdout)
    assert snap["mode"]["mode"] == "developer"
    assert snap["memory"]["lancedb_ready"] is True
    assert "embedding_provider" in snap["models"]

    r_status = subprocess.run(
        [sys.executable, cli_script, "config", "--status"],
        cwd=str(proj),
        env=env,
        capture_output=True,
        encoding="utf-8",
        text=True,
        timeout=30,
    )
    assert r_status.returncode == 0, r_status.stderr
    assert "J.O.S.H.U.A. SOVEREIGN COCKPIT" in r_status.stdout

    # Drive `workspace_mode_menu()` to quick-enable Auto Memory Mode, then switch back to Developer Mode
    monkeypatch.setattr(aim_config, "PROJECT_ROOT", str(proj))
    monkeypatch.setattr(aim_config, "AIM_ROOT", str(proj / "joshua_os"))
    monkeypatch.setattr(aim_config, "CONFIG_PATH", str(proj / "joshua_os" / ".aim_core" / "CONFIG.json"))

    select_answers = iter(
        [
            "1. Enable Auto Memory Mode (Quick Switch — Personal Assistant Defaults)",
            "1. Switch to Developer GitOps Mode (Disable Auto Memory Mode)",
            "3. Back",
        ]
    )

    def _fake_select(*_args, **_kwargs):
        m = MagicMock()
        m.ask.return_value = next(select_answers, None)
        return m

    with patch.object(aim_config, "_clear_screen"), \
         patch.object(aim_config, "_pause_continue"), \
         patch.object(aim_config.questionary, "select", side_effect=_fake_select):
        aim_config.workspace_mode_menu()

    assert not (proj / "config" / "vessel.json").exists()
    assert (proj / "conversations.db").is_file(), "Quick-enable created conversations.db and revert preserved it"

    # Verify Ctrl+C (None) exits new menus cleanly
    null_prompt = MagicMock()
    null_prompt.ask.return_value = None
    with patch.object(aim_config, "_clear_screen"), \
         patch.object(aim_config.questionary, "select", return_value=null_prompt), \
         patch.object(aim_config.questionary, "text", return_value=null_prompt), \
         patch.object(aim_config.questionary, "confirm", return_value=null_prompt):
        aim_config.workspace_mode_menu()
        aim_config.memory_and_backups_menu()
        aim_config.mcp_server_menu()


def test_guided_installer_wizard_subprocess_and_headless_guard(tmp_path):
    """`bootstrap_install.py --wizard` provisions an Auto Memory seat + Google embeddings + recall hook via stdin, while `--headless` bypasses prompts."""
    import bootstrap_install

    # 1. Unit-check wizard prompt flow for Developer Mode + OpenAI-compat embeddings
    answers = iter(["1", "Morgan", "3", "text-embedding-3-small", "https://emb.example/v1", "y"])
    wiz_out = bootstrap_install.run_guided_installer_wizard(
        str(tmp_path / "unit-proj"),
        input_fn=lambda _p="": next(answers),
        output_fn=lambda *_a, **_kw: None,
    )
    assert wiz_out["mode"] == "clean"
    assert wiz_out["operator_name"] == "Morgan"
    assert wiz_out["embedding_provider"] == "openai-compat"
    assert wiz_out["enable_recall_hook"] is True

    # 2. Unmocked subprocess E2E: `--wizard` selecting [2] Auto Memory Mode -> [3] analyst -> name -> operator -> email -> [2] Google Gemini -> [y] recall hook
    fake_home = tmp_path / "wiz_home"
    (fake_home / ".gemini" / "antigravity").mkdir(parents=True)
    target = tmp_path / "wizard-analyst-seat"
    installer_py = os.path.join(WORKTREE_ROOT, "joshua_os", ".aim_core", "bootstrap_install.py")
    wizard_stdin = "\n".join(
        [
            "2",
            "3",
            "BoardroomBot",
            "Brian",
            "brian@example.com",
            "2",
            "y",
        ]
    ) + "\n"

    res = subprocess.run(
        [
            sys.executable,
            installer_py,
            "--wizard",
            "--source",
            WORKTREE_ROOT,
            "--target",
            str(target),
            "--home",
            str(fake_home),
            "--skip-deps",
            "--skip-shell-rc",
        ],
        input=wizard_stdin,
        env=_hermetic_env(fake_home),
        capture_output=True,
        encoding="utf-8",
        text=True,
        timeout=60,
    )
    assert res.returncode == 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}"
    assert (target / "config" / "vessel.json").is_file()
    vcfg = json.loads((target / "config" / "vessel.json").read_text(encoding="utf-8"))
    assert vcfg["template"] == "analyst"
    assert vcfg["vessel_name"] == "BoardroomBot"
    assert vcfg["operator_name"] == "Brian"

    cfg = json.loads((target / "joshua_os" / ".aim_core" / "CONFIG.json").read_text(encoding="utf-8"))
    assert cfg["models"]["embedding_provider"] == "google"
    assert cfg["models"]["embedding"] == "gemini-embedding-001"

    # Recall hook installed into fake_home
    agy_settings = fake_home / ".gemini" / "antigravity" / "settings.json"
    assert agy_settings.is_file()
    assert "recall-hook" in agy_settings.read_text(encoding="utf-8")

    # 3. `--headless` overrides `--wizard` with zero blocking on empty/closed stdin
    headless_target = tmp_path / "headless-clean"
    res_hl = subprocess.run(
        [
            sys.executable,
            installer_py,
            "--wizard",
            "--headless",
            "--source",
            WORKTREE_ROOT,
            "--target",
            str(headless_target),
            "--home",
            str(fake_home),
            "--skip-deps",
            "--skip-shell-rc",
        ],
        stdin=subprocess.DEVNULL,
        env=_hermetic_env(fake_home),
        capture_output=True,
        encoding="utf-8",
        text=True,
        timeout=60,
    )
    assert res_hl.returncode == 0, res_hl.stderr
    assert not (headless_target / "config" / "vessel.json").exists()
    assert (headless_target / "AGENTS.md").is_file()
