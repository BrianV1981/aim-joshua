"""TDD regression suite for Issue #213: Complete zero-GitOps Vessel Agent Handbook, SQLite+LanceDB architecture docs, and 100% developer-doc pruning across Vessel seats."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

WORKTREE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_DIR = os.path.join(WORKTREE_ROOT, "joshua_os", ".aim_core")
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)

FORBIDDEN_DEV_DIRECTIVES = (
    "git push origin main",
    "workspace/issue-",
    "./aim fix ",
    "aim fix <",
    "../../aim promote",
    "./aim promote",
    "./aim projects ",
    "aim projects in-progress",
    "/aim-handoff",
    "/aim-memory-wiki",
)


def _assert_zero_dev_directives_in_vessel_seat(seat: Path) -> None:
    from aim_vessel import DEVELOPER_ONLY_MANUALS
    from lance_backend import VectorBackend

    docs_dir = seat / "joshua_os" / "joshua_os_docs"
    for dev_manual in DEVELOPER_ONLY_MANUALS:
        assert not (docs_dir / dev_manual).exists(), f"Developer manual {dev_manual} leaked onto Vessel disk"

    assert not (seat / "TOOLS.md").exists(), "Developer TOOLS.md must not sit in a Vessel seat root"

    # Check every markdown manual/blueprint inside the seat
    md_targets = [
        seat / "AGENTS.md",
        seat / "VESSEL.md",
        seat / "docs" / "VESSEL_OS.md",
        seat / "joshua_os" / "BOOTSTRAP.md",
        *sorted(docs_dir.rglob("*.md")),
    ]
    for md_path in md_targets:
        assert md_path.is_file(), f"Expected Vessel doc missing: {md_path}"
        body = md_path.read_text(encoding="utf-8")
        for bad in FORBIDDEN_DEV_DIRECTIVES:
            assert bad not in body, f"Forbidden developer directive {bad!r} found in Vessel doc {md_path}"

    docs_readme = (docs_dir / "README.md").read_text(encoding="utf-8")
    for dev_manual in DEVELOPER_ONLY_MANUALS:
        assert dev_manual not in docs_readme, f"joshua_os_docs/README.md still references pruned {dev_manual}"
    assert "--seed-default-lance" not in docs_readme

    # Check every indexed fragment inside `<seat>/joshua_os/memory_lance`
    vb = VectorBackend(path=str(seat / "joshua_os" / "memory_lance"))
    rows = vb.get_table().to_arrow().to_pylist()
    sids = {str(r.get("session_id") or "") for r in rows}
    for dev_manual in DEVELOPER_ONLY_MANUALS:
        dev_sid = f"foundation-joshua_os/joshua_os_docs/{dev_manual}"
        assert dev_sid not in sids, f"Developer manual {dev_sid} leaked into Vessel memory_lance"

    assert "foundation-AGENTS.md" in sids
    assert "foundation-VESSEL.md" in sids
    assert "foundation-joshua_os/joshua_os_docs/VESSEL_OS.md" in sids
    assert "foundation-joshua_os/joshua_os_docs/README.md" in sids

    for row in rows:
        sid = str(row.get("session_id") or "")
        text = str(row.get("content") or "")
        for bad in FORBIDDEN_DEV_DIRECTIVES:
            assert bad not in text, f"Forbidden developer directive {bad!r} leaked in LanceDB chunk {sid}"


def test_vessel_seat_install_has_complete_handbook_and_zero_developer_gitops_contamination(tmp_path):
    """Fresh `--mode vessel` seats ship a complete `VESSEL_OS.md` handbook and zero developer GitOps instructions across disk and LanceDB (even after `aim update` and `aim index`)."""
    from aim_vessel import DEVELOPER_ONLY_MANUALS
    import bootstrap_install

    expected_pruned = {
        "GITOPS_DEPLOYMENT.md",
        "PROJECTS_KANBAN.md",
        "FLEET_ORCHESTRATION.md",
        "GAMEPLAN_SOP.md",
        "AIM_CLI_TOOLS.md",
        "COGNITIVE_ARCHITECTURE.md",
        "HANDOFF_PROTOCOL.md",
        "PERSISTENT_WIKI.md",
        "HEADLESS_BOOTSTRAP_PROTOCOL.md",
        "TESTING_AND_VALIDATION.md",
        "SCRIPT_MAP.md",
    }
    assert expected_pruned.issubset(set(DEVELOPER_ONLY_MANUALS))

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    seat = tmp_path / "easy-concierge"
    bootstrap_install.install_project(
        str(seat),
        mode="vessel",
        source_dir=WORKTREE_ROOT,
        vessel_template="concierge",
        vessel_name="EasyConcierge",
        operator_name="Taylor",
        operator_email="taylor@example.com",
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )

    handbook_seat = (seat / "docs" / "VESSEL_OS.md").read_text(encoding="utf-8")
    handbook_os = (seat / "joshua_os" / "joshua_os_docs" / "VESSEL_OS.md").read_text(encoding="utf-8")
    assert handbook_seat == handbook_os

    for required_token in (
        "conversations.db",
        "memory_lance",
        "SQLite",
        "LanceDB",
        "read_profile",
        "save_profile",
        "search_memory_wiki",
        "update_memory_wiki",
        "search_conversation_history",
        "prepare_baton_handoff",
        "search_lancedb",
        "seat-backup",
        "300,000",
        "500,000",
        "Tier 1",
        "Tier 2",
        "inbound_email",
    ):
        assert required_token in handbook_seat, f"VESSEL_OS.md missing key concept: {required_token}"

    _assert_zero_dev_directives_in_vessel_seat(seat)

    # Verify purity survives both `./aim update --source ... --skip-deps` and `./aim index --allow-lexical-only`
    cli_script = str(seat / "joshua_os" / ".aim_core" / "aim_cli.py")
    env = {
        **os.environ,
        "HOME": str(fake_home),
        "USERPROFILE": str(fake_home),
        "AIM_ENGINE_ROOT": str(fake_home / ".aim" / "engine"),
    }

    # Simulate an outdated seat handbook copy before `aim update` to ensure OS handbook refreshes cleanly
    (seat / "docs" / "VESSEL_OS.md").write_text("# Old Handbook\n", encoding="utf-8")
    r_upd = subprocess.run(
        [sys.executable, cli_script, "update", "--source", WORKTREE_ROOT, "--skip-deps"],
        cwd=str(seat),
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert r_upd.returncode == 0, f"stdout:\n{r_upd.stdout}\nstderr:\n{r_upd.stderr}"
    assert (seat / "docs" / "VESSEL_OS.md").read_text(encoding="utf-8") == handbook_os
    _assert_zero_dev_directives_in_vessel_seat(seat)

    r_idx = subprocess.run(
        [sys.executable, cli_script, "index", "--allow-lexical-only"],
        cwd=str(seat),
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert r_idx.returncode == 0, f"stdout:\n{r_idx.stdout}\nstderr:\n{r_idx.stderr}"
    _assert_zero_dev_directives_in_vessel_seat(seat)


def test_aim_init_mode_vessel_replaces_untouched_developer_agents_and_tools_md_while_preserving_custom(tmp_path):
    """Converting an untouched `--mode clean` project via `./aim init --mode vessel` replaces untouched developer `AGENTS.md`/`TOOLS.md` and purges developer LanceDB docs."""
    import bootstrap_install

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    seat = tmp_path / "converted-seat"
    bootstrap_install.install_project(
        str(seat),
        mode="clean",
        source_dir=WORKTREE_ROOT,
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )
    assert (seat / "TOOLS.md").is_file()
    assert "THE GITOPS WORKFLOW (WORKTREES)" in (seat / "AGENTS.md").read_text(encoding="utf-8")

    cli_script = str(seat / "joshua_os" / ".aim_core" / "aim_cli.py")
    env = {
        **os.environ,
        "HOME": str(fake_home),
        "USERPROFILE": str(fake_home),
        "AIM_ENGINE_ROOT": str(fake_home / ".aim" / "engine"),
    }
    r_init = subprocess.run(
        [
            sys.executable,
            cli_script,
            "init",
            "--mode",
            "vessel",
            "--template",
            "personal",
            "--name",
            "AuraBot",
            "--headless",
        ],
        cwd=str(seat),
        capture_output=True,
        text=True,
        env=env,
        timeout=45,
    )
    assert r_init.returncode == 0, f"stdout:\n{r_init.stdout}\nstderr:\n{r_init.stderr}"
    agents_after = (seat / "AGENTS.md").read_text(encoding="utf-8")
    assert "AuraBot" in agents_after
    assert "THE GITOPS WORKFLOW (WORKTREES)" not in agents_after
    _assert_zero_dev_directives_in_vessel_seat(seat)

    # Custom edits to Vessel AGENTS.md must remain protected on subsequent `aim init --mode vessel`
    custom_note = "\n## Custom Seat Rule\n- Always summarize action items in bullets.\n"
    (seat / "AGENTS.md").write_text(agents_after + custom_note, encoding="utf-8")
    r_reinit = subprocess.run(
        [sys.executable, cli_script, "init", "--mode", "vessel", "--headless"],
        cwd=str(seat),
        capture_output=True,
        text=True,
        env=env,
        timeout=45,
    )
    assert r_reinit.returncode == 0, r_reinit.stderr
    assert custom_note in (seat / "AGENTS.md").read_text(encoding="utf-8")


def test_all_three_vessel_templates_and_upstream_docs_explain_sqlite_plus_lancedb_architecture(tmp_path):
    """All 3 starter templates point to `docs/VESSEL_OS.md` & `CoreMemoryToolpack`, and upstream `README.md` / `joshua_os_docs/` explain SQLite WAL + lazy LanceDB."""
    from aim_vessel import VALID_TEMPLATES, scaffold_seat

    for tpl in VALID_TEMPLATES:
        tdir = tmp_path / f"tpl-{tpl}"
        scaffold_seat(tdir, vessel_name=f"Bot-{tpl}", template=tpl, local_git_ledger=False)
        agents_txt = (tdir / "AGENTS.md").read_text(encoding="utf-8")
        assert "docs/VESSEL_OS.md" in agents_txt, f"{tpl} AGENTS.md must point to docs/VESSEL_OS.md"
        assert "conversations.db" in agents_txt
        assert "prepare_baton_handoff" in agents_txt
        assert "update_memory_wiki" in agents_txt
        assert "save_profile" in agents_txt

    readme = Path(WORKTREE_ROOT, "README.md").read_text(encoding="utf-8")
    assert "conversations.db" in readme and "memory_lance" in readme
    assert "CoreMemoryToolpack" in readme or "update_memory_wiki" in readme

    cog = Path(WORKTREE_ROOT, "joshua_os/joshua_os_docs/COGNITIVE_ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "--mode vessel" in cog and "conversations.db" in cog and "VESSEL_OS.md" in cog

    headless = Path(WORKTREE_ROOT, "joshua_os/joshua_os_docs/HEADLESS_BOOTSTRAP_PROTOCOL.md").read_text(encoding="utf-8")
    assert "--mode vessel" in headless and "install-vessel.sh" in headless and "install-vessel.ps1" in headless

    handoff_doc = Path(WORKTREE_ROOT, "joshua_os/joshua_os_docs/HANDOFF_PROTOCOL.md").read_text(encoding="utf-8")
    assert "prepare_baton_handoff" in handoff_doc and "VESSEL_OS.md" in handoff_doc

    wiki_doc = Path(WORKTREE_ROOT, "joshua_os/joshua_os_docs/PERSISTENT_WIKI.md").read_text(encoding="utf-8")
    assert "update_memory_wiki" in wiki_doc and "VESSEL_OS.md" in wiki_doc
