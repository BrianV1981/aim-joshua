"""Unit and unmocked CLI subprocess tests for Issue #210: `--mode vessel` installers, GitOps command gating, manual pruning across init/update, and SQLite-safe + `rclone crypt` encrypted seat backups."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_DIR = os.path.join(REPO_ROOT, "joshua_os", ".aim_core")
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)


def test_bootstrap_install_mode_vessel_scaffolds_seat_and_prunes_dev_manuals(tmp_path):
    """`bootstrap_install.install_project(..., mode='vessel')` provisions an Option-1A seat, prunes GitOps manuals, and guards AGENTS.md."""
    import aim_init
    from aim_vessel import DEVELOPER_ONLY_MANUALS, is_vessel_workspace
    import bootstrap_install

    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    seat = tmp_path / "concierge-seat"

    installed = bootstrap_install.install_project(
        str(seat),
        mode="vessel",
        source_dir=REPO_ROOT,
        vessel_template="concierge",
        vessel_name="AIDA Concierge",
        operator_name="Jordan Rivera",
        operator_email="jordan@example.com",
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )
    assert installed == seat.resolve()
    assert is_vessel_workspace(seat) is True

    for rel in (
        "AGENTS.md",
        "VESSEL.md",
        "profile.md",
        "HANDOFF.md",
        "config/vessel.json",
        "conversations.db",
        "docs/VESSEL_OS.md",
        "joshua_os/joshua_os_docs/VESSEL_OS.md",
        "joshua_os/.aim_core/CONFIG.json",
        ".git/hooks/pre-push",
    ):
        assert (seat / rel).is_file(), f"Expected file missing: {rel}"

    for dev_manual in DEVELOPER_ONLY_MANUALS:
        assert not (seat / "joshua_os" / "joshua_os_docs" / dev_manual).exists(), (
            f"Developer manual {dev_manual} must be pruned in --mode vessel"
        )

    cfg = json.loads((seat / "joshua_os" / ".aim_core" / "CONFIG.json").read_text(encoding="utf-8"))
    assert cfg["mode"] == "vessel"
    assert cfg["settings"]["vessel_template"] == "concierge"

    vessel_agents_before = (seat / "AGENTS.md").read_text(encoding="utf-8")
    assert "AIDA Concierge" in vessel_agents_before
    assert aim_init.provision_agents_md(str(seat)) == "preserved_vessel"
    assert (seat / "AGENTS.md").read_text(encoding="utf-8") == vessel_agents_before


def test_unmocked_aim_cli_vessel_gating_subcommands_and_update_preservation(tmp_path):
    """Inside a `--mode vessel` seat, `./aim vessel ...` works, developer GitOps commands exit 2, and `./aim update` keeps dev docs pruned."""
    from aim_vessel import BatonRelayStore, DEVELOPER_ONLY_MANUALS, VesselMemory
    import bootstrap_install

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    seat = tmp_path / "analyst-seat"
    bootstrap_install.install_project(
        str(seat),
        mode="vessel",
        source_dir=REPO_ROOT,
        vessel_template="analyst",
        vessel_name="OpsBot",
        operator_name="Morgan",
        operator_email="morgan@example.com",
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )

    # Seed memory & conversation data to test 1-arg `./aim vessel search "<query>"`
    VesselMemory(seat).update_memory_wiki(
        page_slug="territory-q2",
        title="Q2 Territory Forecast",
        content="Commercial solar permits rose 24% across district north.",
    )
    BatonRelayStore(seat / "conversations.db").record_message(
        "user", "Review the district north commercial solar permits.", token_count=30
    )

    cli_script = str(seat / "joshua_os" / ".aim_core" / "aim_cli.py")
    env = {
        **os.environ,
        "HOME": str(fake_home),
        "USERPROFILE": str(fake_home),
        "AIM_ENGINE_ROOT": str(fake_home / ".aim" / "engine"),
    }

    r_status = subprocess.run(
        [sys.executable, cli_script, "vessel", "status", "--json"],
        cwd=str(seat),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert r_status.returncode == 0, r_status.stderr
    st_payload = json.loads(r_status.stdout)
    assert st_payload["vessel_name"] == "OpsBot"
    assert st_payload["template"] == "analyst"

    r_doc = subprocess.run(
        [sys.executable, cli_script, "vessel", "doctor", "--json"],
        cwd=str(seat),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert r_doc.returncode == 0, r_doc.stderr
    assert json.loads(r_doc.stdout)["ok"] is True

    r_search = subprocess.run(
        [sys.executable, cli_script, "vessel", "search", "district north solar", "--json"],
        cwd=str(seat),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert r_search.returncode == 0, r_search.stderr
    s_payload = json.loads(r_search.stdout)
    assert len(s_payload["wiki_hits"]) >= 1
    assert len(s_payload["conversation_hits"]) >= 1

    # Developer GitOps routes must fail closed with rc=2 inside a Vessel workspace
    for blocked_argv in (
        ["fix", "99"],
        ["promote", "--yes"],
        ["push", "feat: forbidden"],
        ["projects", "board"],
        ["prune-remote"],
        ["bug", "Forbidden", "--context", "x"],
    ):
        proc = subprocess.run(
            [sys.executable, cli_script] + blocked_argv,
            cwd=str(seat),
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        assert proc.returncode == 2, f"Expected rc=2 for {blocked_argv}, got {proc.returncode}"
        assert "[VESSEL MODE]" in proc.stderr

    # Custom seat AGENTS.md & VESSEL.md survive `./aim update --source ... --skip-deps` AND dev manuals stay pruned
    custom_marker = "\n<!-- CUSTOM_VESSEL_SEAT_MARKER -->\n"
    (seat / "AGENTS.md").write_text((seat / "AGENTS.md").read_text(encoding="utf-8") + custom_marker, encoding="utf-8")
    r_upd = subprocess.run(
        [sys.executable, cli_script, "update", "--source", REPO_ROOT, "--skip-deps"],
        cwd=str(seat),
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert r_upd.returncode == 0, f"stdout:\n{r_upd.stdout}\nstderr:\n{r_upd.stderr}"
    assert custom_marker in (seat / "AGENTS.md").read_text(encoding="utf-8")
    for dev_manual in DEVELOPER_ONLY_MANUALS:
        assert not (seat / "joshua_os" / "joshua_os_docs" / dev_manual).exists()
    assert (seat / "joshua_os" / "joshua_os_docs" / "VESSEL_OS.md").is_file()

    # Test `./aim init --mode vessel` on a standard project converts/provisions Vessel mode cleanly
    conv_seat = tmp_path / "init-vessel-seat"
    bootstrap_install.install_project(
        str(conv_seat),
        mode="clean",
        source_dir=REPO_ROOT,
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )
    conv_cli = str(conv_seat / "joshua_os" / ".aim_core" / "aim_cli.py")
    r_init_v = subprocess.run(
        [
            sys.executable,
            conv_cli,
            "init",
            "--mode",
            "vessel",
            "--template",
            "personal",
            "--name",
            "Aura",
            "--headless",
        ],
        cwd=str(conv_seat),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert r_init_v.returncode == 0, f"stdout:\n{r_init_v.stdout}\nstderr:\n{r_init_v.stderr}"
    assert (conv_seat / "config" / "vessel.json").is_file()
    assert (conv_seat / "VESSEL.md").is_file()
    assert (conv_seat / "conversations.db").is_file()


def test_vessel_backup_sqlite_online_snapshot_restore_and_tarslip_defense(tmp_path):
    """`./aim seat-backup run|verify|restore` backs up live WAL SQLite DBs safely, omits `.secret` by default, and blocks tar-slip/symlinks."""
    from aim_vessel import BatonRelayStore, scaffold_seat
    from vessel_backup import create_seat_snapshot, prune_local_snapshots, verify_and_restore_snapshot

    seat = tmp_path / "live-seat"
    scaffold_seat(seat, vessel_name="VaultSeat", template="concierge", operator_name="Casey", local_git_ledger=False)
    baton = BatonRelayStore(seat / "conversations.db")
    baton.record_message("user", "Backup integrity message one.", token_count=20)

    # Extra data/*.db + data/*.secret
    rem_db = seat / "data" / "reminders.db"
    rem_conn = sqlite3.connect(str(rem_db))
    rem_conn.execute("PRAGMA journal_mode=WAL")
    rem_conn.execute("CREATE TABLE reminders (id INTEGER PRIMARY KEY, note TEXT)")
    rem_conn.execute("INSERT INTO reminders (note) VALUES ('Call client at 3pm')")
    rem_conn.commit()
    (seat / "data" / "oauth_refresh.secret").write_text("top-secret-refresh-token\n", encoding="utf-8")

    # Keep a live SQLite connection open during snapshot to verify online backup works under WAL
    cli_script = os.path.join(CORE_DIR, "aim_cli.py")
    out_dir = tmp_path / "backups"
    try:
        r_run = subprocess.run(
            [
                sys.executable,
                cli_script,
                "seat-backup",
                "run",
                "--seat",
                str(seat),
                "--local-dir",
                str(out_dir),
                "--label",
                "daily",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert r_run.returncode == 0, r_run.stderr
        run_payload = json.loads(r_run.stdout)
        archive_path = Path(run_payload["snapshot"]["archive_path"])
        assert archive_path.is_file()
        assert run_payload["snapshot"]["includes_secrets"] is False
    finally:
        rem_conn.close()

    # Verify CLI & restore CLI
    r_ver = subprocess.run(
        [sys.executable, cli_script, "seat-backup", "verify", str(archive_path)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r_ver.returncode == 0, r_ver.stderr
    assert json.loads(r_ver.stdout)["ok"] is True

    restored = tmp_path / "restored-seat"
    r_res = subprocess.run(
        [sys.executable, cli_script, "seat-backup", "restore", str(archive_path), "--dest", str(restored)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r_res.returncode == 0, r_res.stderr
    assert not (restored / "data" / "oauth_refresh.secret").exists()

    restored_baton = BatonRelayStore(restored / "conversations.db")
    assert len(restored_baton.search_conversation_history("Backup integrity")) == 1
    check_rem = sqlite3.connect(str(restored / "data" / "reminders.db"))
    try:
        row = check_rem.execute("SELECT note FROM reminders").fetchone()
        assert row == ("Call client at 3pm",)
    finally:
        check_rem.close()

    # Snapshot WITH include_secrets=True + local pruning
    for idx, stamp in enumerate(("20270101T010000Z", "20270101T020000Z", "20270101T030000Z"), 1):
        snap_sec = create_seat_snapshot(seat, out_dir, include_secrets=True, label="sec", stamp=stamp)
        if idx == 3:
            restored_sec = tmp_path / "restored-sec"
            verify_and_restore_snapshot(snap_sec["archive_path"], dest_dir=restored_sec)
            assert (restored_sec / "data" / "oauth_refresh.secret").is_file()
            if os.name != "nt":
                assert ((restored_sec / "data" / "oauth_refresh.secret").stat().st_mode & 0o777) == 0o600
    removed = prune_local_snapshots(out_dir, keep_last=2, label="sec")
    assert removed == ["sec_20270101T010000Z.tar.gz"]

    # Tar-slip (`../escape.txt`) and symlink rejection
    bad_traversal = tmp_path / "bad_traversal.tar.gz"
    with tarfile.open(bad_traversal, "w:gz") as tf:
        ti = tarfile.TarInfo(name="../escape.txt")
        payload = b"pwned"
        ti.size = len(payload)
        tf.addfile(ti, io.BytesIO(payload))
    with pytest.raises(PermissionError, match="Unsafe archive member"):
        verify_and_restore_snapshot(bad_traversal, dest_dir=tmp_path / "never1")

    bad_symlink = tmp_path / "bad_symlink.tar.gz"
    with tarfile.open(bad_symlink, "w:gz") as tf:
        ti = tarfile.TarInfo(name="profile.md")
        ti.type = tarfile.SYMTYPE
        ti.linkname = "/etc/passwd"
        tf.addfile(ti)
    with pytest.raises(PermissionError, match="Unsafe archive member"):
        verify_and_restore_snapshot(bad_symlink, dest_dir=tmp_path / "never2")


def test_vessel_backup_rclone_crypt_enforcement(tmp_path):
    """Remote rclone uploads fail closed unless the configured remote type is `crypt`."""
    from aim_vessel import scaffold_seat
    from vessel_backup import run_backup_pipeline

    seat = tmp_path / "cloud-seat"
    scaffold_seat(seat, vessel_name="CloudBot", template="personal", local_git_ledger=False)
    (seat / "data" / "api.secret").write_text("secret\n", encoding="utf-8")

    copied_cmds: list[list[str]] = []

    def fake_rclone_cmd(argv: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
        if argv[:3] == ["rclone", "config", "dump"]:
            cfg = {
                "raw-gdrive": {"type": "drive"},
                "gdrive-crypt": {"type": "crypt", "remote": "raw-gdrive:enc"},
            }
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(cfg), stderr="")
        copied_cmds.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    # 1. Plain `drive` remote rejected by default
    with pytest.raises(PermissionError, match="Refusing to upload to unencrypted rclone remote"):
        run_backup_pipeline(
            seat,
            rclone_remotes=["raw-gdrive:vessel-backups"],
            run_cmd=fake_rclone_cmd,
        )
    assert copied_cmds == []

    # 2. `--include-secrets` + `--allow-unencrypted-remote` rejected unconditionally
    with pytest.raises(PermissionError, match="Cannot combine --include-secrets with --allow-unencrypted-remote"):
        run_backup_pipeline(
            seat,
            rclone_remotes=["raw-gdrive:vessel-backups"],
            include_secrets=True,
            allow_unencrypted_remote=True,
            run_cmd=fake_rclone_cmd,
        )

    # 3. `crypt` remote succeeds cleanly (even with include_secrets=True)
    res = run_backup_pipeline(
        seat,
        rclone_remotes=["gdrive-crypt:vessel-backups"],
        include_secrets=True,
        run_cmd=fake_rclone_cmd,
    )
    assert res["ok"] is True
    assert res["remote_uploads"][0]["encrypted_crypt"] is True
    assert len(copied_cmds) == 1
    assert copied_cmds[0][:2] == ["rclone", "copyto"]
