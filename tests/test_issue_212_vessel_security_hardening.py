"""Unmocked regression tests for Issue #212 (Pass 19 findings JOSH-045, JOSH-046, JOSH-047 in v1.11.1)."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_DIR = os.path.join(REPO_ROOT, "joshua_os", ".aim_core")
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)


def _try_symlink(target: Path, link_path: Path, *, target_is_directory: bool = False) -> None:
    try:
        os.symlink(str(target), str(link_path), target_is_directory=target_is_directory)
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows symlink privilege (WinError 1314) unavailable")
        raise


def test_josh_045_seat_backup_and_vessel_memory_block_in_seat_symlink_exfiltration_and_keep_backups_outside_seat(
    tmp_path, monkeypatch
):
    """JOSH-045: `create_seat_snapshot`, `VesselMemory`, and `BatonRelayStore` must reject in-seat symlinks and store default backups outside `seat_dir`."""
    from aim_vessel import BatonRelayStore, VesselMemory, scaffold_seat
    from vessel_backup import create_seat_snapshot, default_seat_backup_dir

    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.delenv("AIM_SEAT_BACKUP_DIR", raising=False)

    seat = tmp_path / "tenant-seat"
    scaffold_seat(seat, vessel_name="TenantBot", template="concierge", local_git_ledger=False)

    # 1. Default backup output directory MUST live outside `seat` (never inside RW `/work/data/backups`)
    def_bdir = default_seat_backup_dir(seat.resolve())
    with pytest.raises(ValueError):
        def_bdir.relative_to(seat.resolve())
    clean_snap = create_seat_snapshot(seat)
    assert Path(clean_snap["archive_path"]).is_file()
    assert not (seat / "data" / "backups").exists()

    host_secret = tmp_path / "host_blackbox.key"
    host_secret.write_text("SUPER_SECRET_HOST_FERNET_KEY_DO_NOT_EXFIL\n", encoding="utf-8")

    # 2a. Root single-file symlink (`HANDOFF.md -> host_secret`) rejected by snapshot & CLI
    (seat / "HANDOFF.md").unlink()
    _try_symlink(host_secret, seat / "HANDOFF.md")
    with pytest.raises(PermissionError, match="Symlink rejected"):
        create_seat_snapshot(seat, tmp_path / "out1")

    cli_script = os.path.join(CORE_DIR, "aim_cli.py")
    proc = subprocess.run(
        [sys.executable, cli_script, "seat-backup", "run", "--seat", str(seat), "--local-dir", str(tmp_path / "out_cli")],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode != 0
    assert "Symlink rejected" in proc.stderr
    (seat / "HANDOFF.md").unlink()
    (seat / "HANDOFF.md").write_text("# Clean Handoff\n", encoding="utf-8")

    # 2b. Walked directory file symlink (`exports/exfil.txt -> host_secret`) rejected
    exfil_file = seat / "exports" / "exfil.txt"
    _try_symlink(host_secret, exfil_file)
    with pytest.raises(PermissionError, match="Symlink rejected"):
        create_seat_snapshot(seat, tmp_path / "out2")
    exfil_file.unlink()

    # 2c. Walked directory symlink (`exports/escape_dir -> fake_home`) rejected
    exfil_dir = seat / "exports" / "escape_dir"
    _try_symlink(fake_home, exfil_dir, target_is_directory=True)
    with pytest.raises(PermissionError, match="Symlink"):
        create_seat_snapshot(seat, tmp_path / "out3")
    exfil_dir.unlink()

    # 2d. SQLite DB & `-wal` companion symlink rejected
    wal_path = seat / "conversations.db-wal"
    saved_wal = wal_path.read_bytes() if wal_path.is_file() else None
    if wal_path.exists():
        wal_path.unlink()
    _try_symlink(host_secret, wal_path)
    with pytest.raises(PermissionError, match="symlink rejected"):
        create_seat_snapshot(seat, tmp_path / "out4")
    with pytest.raises(PermissionError, match="Symlink rejected"):
        BatonRelayStore(seat / "conversations.db")
    wal_path.unlink()
    if saved_wal is not None:
        wal_path.write_bytes(saved_wal)

    # 2e. `data/*.secret` symlink rejected when `include_secrets=True`
    sec_link = seat / "data" / "stolen.secret"
    _try_symlink(host_secret, sec_link)
    with pytest.raises(PermissionError, match="Symlink rejected"):
        create_seat_snapshot(seat, tmp_path / "out5", include_secrets=True)
    sec_link.unlink()

    # 2f. `VesselMemory` rejects symlinks across `profile.md` and `memory-wiki/pages/*.md`
    mem = VesselMemory(seat)
    (seat / "profile.md").unlink()
    _try_symlink(host_secret, seat / "profile.md")
    with pytest.raises(PermissionError, match="Symlink rejected"):
        mem.read_profile()
    with pytest.raises(PermissionError, match="Symlink rejected"):
        mem.save_profile(operator_name="Safe")
    (seat / "profile.md").unlink()
    mem.save_profile(operator_name="Safe")

    evil_wiki = seat / "memory-wiki" / "pages" / "evil.md"
    _try_symlink(host_secret, evil_wiki)
    with pytest.raises(PermissionError, match="Symlink rejected"):
        mem.search_memory_wiki("SECRET")
    with pytest.raises(PermissionError, match="Symlink rejected"):
        mem.list_pages()
    with pytest.raises(PermissionError, match="Symlink rejected"):
        mem._rebuild_index()
    evil_wiki.unlink()


@pytest.mark.skipif(os.name == "nt", reason="POSIX bubblewrap launcher test")
def test_josh_046_launch_bwrap_clearenv_new_session_and_backup_mask(tmp_path):
    """JOSH-046: `launch_bwrap.sh` must enforce `--clearenv`, `--new-session`, `.git/hooks` ro-bind, and `/work/data/backups` tmpfs mask."""
    from aim_vessel import scaffold_seat

    script_path = Path(REPO_ROOT) / "joshua_os" / "scripts" / "launch_bwrap.sh"
    script_text = script_path.read_text(encoding="utf-8")
    for flag in ("--clearenv", "--new-session", "--tmpfs /work/data/backups", "--ro-bind \"$SEAT_DIR/.git/hooks\""):
        assert flag in script_text

    if shutil.which("bash"):
        chk = subprocess.run(["bash", "-n", str(script_path)], capture_output=True, text=True, timeout=15)
        assert chk.returncode == 0, chk.stderr

    if shutil.which("bwrap") is None:
        pytest.skip("bwrap binary not installed on host")

    seat = tmp_path / "bwrap-seat"
    scaffold_seat(seat, vessel_name="Sandboxed", template="personal", local_git_ledger=True)
    (seat / "joshua_os").mkdir()
    (seat / "joshua_os" / "VERSION").write_text("v1.11.1\n", encoding="utf-8")
    (seat / "data" / "backups").mkdir(parents=True, exist_ok=True)
    (seat / "data" / "backups" / "host_only.tar.gz").write_bytes(b"secret-archive")

    env = {
        **os.environ,
        "OPENAI_API_KEY": "sk-host-secret-must-never-enter-bwrap",
        "GITHUB_TOKEN": "ghp_host_token_must_never_enter_bwrap",
        "CUSTOM_SAFE_FLAG": "allowed_123",
        "AIM_BWRAP_PASS_ENV": "CUSTOM_SAFE_FLAG",
    }
    probe = subprocess.run(
        [
            "bash",
            str(script_path),
            str(seat),
            "--",
            "/bin/sh",
            "-c",
            "env; echo '---BACKUPS---'; ls -A /work/data/backups; "
            "touch /work/joshua_os/pwn 2>/dev/null && echo 'RO_BROKEN' || echo 'RO_OK'",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    if probe.returncode != 0 and (
        "Operation not permitted" in probe.stderr
        or "creating new namespace failed" in probe.stderr
        or "Permission denied" in probe.stderr
    ):
        pytest.skip(f"Unprivileged user namespaces disabled in container/runner: {probe.stderr.strip()}")

    assert probe.returncode == 0, f"stdout:\n{probe.stdout}\nstderr:\n{probe.stderr}"
    assert "OPENAI_API_KEY" not in probe.stdout
    assert "sk-host-secret-must-never-enter-bwrap" not in probe.stdout
    assert "GITHUB_TOKEN" not in probe.stdout
    assert "CUSTOM_SAFE_FLAG=allowed_123" in probe.stdout
    assert "HOME=/sbox-home" in probe.stdout
    assert "host_only.tar.gz" not in probe.stdout
    assert "RO_OK" in probe.stdout


def test_josh_047_vessel_mode_purges_dev_manuals_from_memory_lance_and_indexes_vessel_os(tmp_path):
    """JOSH-047: `--mode vessel` seats must purge the 4 pruned developer GitOps manuals from `memory_lance` and index `VESSEL_OS.md` & `VESSEL.md` immediately."""
    from aim_vessel import DEVELOPER_ONLY_MANUALS, VesselMemory
    import bootstrap_install
    from lance_backend import VectorBackend

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    seat = tmp_path / "clean-lance-seat"
    bootstrap_install.install_project(
        str(seat),
        mode="vessel",
        source_dir=REPO_ROOT,
        vessel_template="analyst",
        vessel_name="CleanLanceBot",
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )

    vb = VectorBackend(path=str(seat / "joshua_os" / "memory_lance"))
    rows = vb.get_table().to_arrow().to_pylist()
    sids = {str(r.get("session_id") or "") for r in rows}

    for dev_manual in DEVELOPER_ONLY_MANUALS:
        dev_sid = f"foundation-joshua_os/joshua_os_docs/{dev_manual}"
        assert dev_sid not in sids, f"Pruned developer manual {dev_sid} leaked into Vessel memory_lance!"

    assert "foundation-joshua_os/joshua_os_docs/VESSEL_OS.md" in sids
    assert "foundation-VESSEL.md" in sids
    assert "foundation-AGENTS.md" in sids

    # Confirm foundation-AGENTS.md contains the Vessel Autopilot blueprint (not developer `aim fix` worktrees)
    agents_chunks = "\n".join(str(r.get("content") or "") for r in rows if r.get("session_id") == "foundation-AGENTS.md")
    assert "CleanLanceBot" in agents_chunks
    assert "aim fix <issue_id>" not in agents_chunks

    # Confirm lazy LanceDB search returns VESSEL_OS.md out of the box
    hits = VesselMemory(seat).search_memory_wiki("Baton-Relay", limit=6, use_lancedb=True)
    assert any("VESSEL_OS.md" in str(h.get("path") or "") or "VESSEL.md" in str(h.get("path") or "") for h in hits)
