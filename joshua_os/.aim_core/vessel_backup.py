#!/usr/bin/env python3
"""
J.O.S.H.U.A. Vessel Seat Backup & Restore CLI (`./aim seat-backup` / `vessel_backup.py`, #210).

Creates SQLite-safe atomic `.tar.gz` snapshots of a Vessel seat workspace and optionally
pushes them to client-side encrypted `rclone crypt` cloud remotes (Google Drive, OneDrive,
Dropbox, Cloudflare R2, AWS S3, Backblaze B2, OCI Object Storage, SFTP).

Security Invariants:
  1. SQLite Online Backup API: Uses `sqlite3.Connection.backup()` for `conversations.db`
     and any `data/*.db` files so live WAL databases never corrupt mid-write.
  2. Fail-Closed Encryption Guard: By default, refuses to upload to any `rclone` remote
     whose `rclone config dump` backend type is NOT `crypt` (`require_crypt=True`).
     Override only with explicit `--allow-unencrypted-remote` (never combinable with
     `--include-secrets`).
  3. Zero Secret Leakage by Default: Never bundles `.env` or `data/*.secret` unless
     `--include-secrets` is passed.
  4. Symlink & Boundary Containment (JOSH-045): Rejects in-seat symlinks (`is_symlink()` across
     every directory component and leaf, including SQLite `-wal`/`-shm` companions) and paths
     resolving outside `seat_dir` before reading a single byte, and defaults snapshot archives
     to a host-owned vault outside `seat_dir` (`~/.aim/vessel-backups/<seat>`, override
     `AIM_SEAT_BACKUP_DIR` or `--local-dir`) so `bwrap` RW mounts never expose host backups.
  5. Tar-Slip & Link Defense on Restore: Rejects absolute paths, `..` traversal, symlinks,
     hardlinks, and device/FIFO entries before extracting a single byte, and hardens permissions
     via `harden_sensitive_path()` (preserving group `o-rwx` ACLs on multi-user service seats).
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from blackbox_vault import harden_sensitive_path

SEAT_SINGLE_FILES: Tuple[str, ...] = (
    "VESSEL.md",
    "AGENTS.md",
    "ARCHITECTURE.md",
    "HANDOFF.md",
    "profile.md",
    "config/vessel.json",
    "config/persona.json",
    "config/backup.json",
)

SEAT_DIRECTORIES: Tuple[str, ...] = (
    "memory-wiki",
    "exports",
    "docs",
)


@dataclasses.dataclass(frozen=True)
class BackupTarget:
    name: str
    kind: str  # "local" | "rclone"
    destination: str
    require_crypt: bool = True


def _utc_stamp() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def default_seat_backup_dir(seat: Path) -> Path:
    """Return a host-owned backup directory outside `seat` so `bwrap` `/work` mounts cannot read archives (JOSH-045)."""
    env_override = (os.environ.get("AIM_SEAT_BACKUP_DIR") or "").strip()
    if env_override:
        return Path(env_override).expanduser().resolve()
    slug = "".join(c if (c.isalnum() or c in "-_") else "-" for c in (seat.name or "seat")).strip("-") or "seat"
    digest = hashlib.sha256(str(seat).encode("utf-8")).hexdigest()[:10]
    return (Path.home() / ".aim" / "vessel-backups" / f"{slug}-{digest}").resolve()


def _assert_regular_within_seat(seat: Path, rel_path: str | Path, *, expect_dir: bool = False) -> Path:
    """Reject any symlink component, special file, or path resolving outside `seat` (JOSH-045)."""
    rel_obj = Path(rel_path)
    if rel_obj.is_absolute():
        try:
            rel_obj = rel_obj.relative_to(seat)
        except ValueError as exc:
            raise PermissionError(f"Path escapes Vessel seat boundary: {rel_path}") from exc
    if ".." in rel_obj.parts:
        raise PermissionError(f"Parent traversal rejected inside Vessel seat: {rel_path}")

    cur = seat
    for part in rel_obj.parts:
        cur = cur / part
        if cur.is_symlink():
            raise PermissionError(f"Symlink rejected inside Vessel seat: {cur}")

    resolved = cur.resolve()
    try:
        resolved.relative_to(seat)
    except ValueError as exc:
        raise PermissionError(f"Resolved path escapes Vessel seat boundary: {cur} -> {resolved}") from exc

    st_mode = os.lstat(cur).st_mode
    if stat.S_ISLNK(st_mode):
        raise PermissionError(f"Symlink rejected inside Vessel seat: {cur}")
    if expect_dir:
        if not stat.S_ISDIR(st_mode):
            raise PermissionError(f"Expected regular directory inside Vessel seat: {cur}")
    else:
        if not stat.S_ISREG(st_mode):
            raise PermissionError(f"Non-regular file rejected inside Vessel seat: {cur}")
    return cur


def _assert_sqlite_companions_safe(seat: Path, rel_db: str) -> Path:
    db_file = _assert_regular_within_seat(seat, rel_db, expect_dir=False)
    for suffix in ("-wal", "-shm", "-journal"):
        comp_rel = f"{rel_db}{suffix}"
        comp_path = seat / comp_rel
        if comp_path.is_symlink():
            raise PermissionError(f"SQLite companion symlink rejected inside Vessel seat: {comp_path}")
        if comp_path.exists():
            _assert_regular_within_seat(seat, comp_rel, expect_dir=False)
    return db_file


def _sqlite_safe_copy(src_db: Path, dst_db: Path) -> None:
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    uri = src_db.resolve().as_uri() + "?mode=ro"
    src_conn = sqlite3.connect(uri, uri=True, timeout=15.0)
    dst_conn = sqlite3.connect(str(dst_db), timeout=15.0)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()


def _discover_seat_sqlite_dbs(seat: Path) -> List[str]:
    found: List[str] = []
    conv = seat / "conversations.db"
    if conv.is_symlink() or conv.exists():
        _assert_sqlite_companions_safe(seat, "conversations.db")
        found.append("conversations.db")
    data_dir = seat / "data"
    if data_dir.is_symlink():
        raise PermissionError(f"Symlink directory rejected inside Vessel seat: {data_dir}")
    if data_dir.is_dir():
        _assert_regular_within_seat(seat, "data", expect_dir=True)
        for p in sorted(data_dir.iterdir()):
            if p.name.endswith(".db"):
                rel = f"data/{p.name}"
                _assert_sqlite_companions_safe(seat, rel)
                found.append(rel)
    return found


def _discover_secret_files(seat: Path) -> List[str]:
    data_dir = seat / "data"
    if data_dir.is_symlink():
        raise PermissionError(f"Symlink directory rejected inside Vessel seat: {data_dir}")
    if not data_dir.is_dir():
        return []
    _assert_regular_within_seat(seat, "data", expect_dir=True)
    out: List[str] = []
    for p in sorted(data_dir.iterdir()):
        if p.name.endswith(".secret"):
            rel = f"data/{p.name}"
            _assert_regular_within_seat(seat, rel, expect_dir=False)
            out.append(rel)
    return out


def create_seat_snapshot(
    seat_dir: Path | str,
    output_dir: Optional[Path | str] = None,
    *,
    include_secrets: bool = False,
    label: str = "vessel-seat",
    stamp: Optional[str] = None,
    preserve_group_acl: Optional[bool] = None,
) -> Dict[str, Any]:
    """Create an atomic, permission-hardened `.tar.gz` snapshot of a Vessel seat."""
    raw_seat = Path(seat_dir)
    if raw_seat.is_symlink():
        raise PermissionError(f"Refusing to snapshot symlinked seat root: {raw_seat}")
    seat = raw_seat.resolve()
    out_dir = Path(output_dir).resolve() if output_dir else default_seat_backup_dir(seat)
    out_dir.mkdir(parents=True, exist_ok=True)
    harden_sensitive_path(out_dir, is_dir=True, preserve_group_acl=preserve_group_acl)

    ts = stamp or _utc_stamp()
    safe_label = "".join(c if (c.isalnum() or c in "-_") else "-" for c in (label or "vessel-seat")).strip("-") or "vessel-seat"
    archive_name = f"{safe_label}_{ts}.tar.gz"
    archive_path = out_dir / archive_name

    included_files: List[str] = []
    manifest: Dict[str, Any] = {
        "schema": "joshua-vessel-seat-backup-v1",
        "created_at_utc": ts,
        "label": safe_label,
        "includes_secrets": bool(include_secrets),
        "files": [],
    }

    # Preflight: validate all candidate files & directories for symlinks/escapes BEFORE opening SQLite or copying
    verified_singles: List[tuple[str, Path]] = []
    for rel in SEAT_SINGLE_FILES:
        cand = seat / rel
        parent_rel = Path(rel).parent
        if str(parent_rel) not in ("", ".") and (seat / parent_rel).is_symlink():
            raise PermissionError(f"Symlink directory rejected inside Vessel seat: {seat / parent_rel}")
        if cand.is_symlink() or cand.exists():
            verified_singles.append((rel, _assert_regular_within_seat(seat, rel, expect_dir=False)))

    verified_walked: List[tuple[str, Path]] = []
    for rel_dir in SEAT_DIRECTORIES:
        src_dir = seat / rel_dir
        if src_dir.is_symlink():
            raise PermissionError(f"Symlink directory rejected inside Vessel seat: {src_dir}")
        if src_dir.exists():
            _assert_regular_within_seat(seat, rel_dir, expect_dir=True)
            for root_str, dirs, files in os.walk(src_dir, topdown=True, followlinks=False):
                dirs.sort()
                files.sort()
                root_p = Path(root_str)
                for dname in dirs:
                    d_cand = root_p / dname
                    if d_cand.is_symlink():
                        raise PermissionError(f"Symlink directory rejected inside Vessel seat: {d_cand}")
                    _assert_regular_within_seat(seat, d_cand.relative_to(seat), expect_dir=True)
                for fname in files:
                    f_cand = root_p / fname
                    rel = str(f_cand.relative_to(seat)).replace("\\", "/")
                    verified_walked.append((rel, _assert_regular_within_seat(seat, rel, expect_dir=False)))

    verified_dbs: List[tuple[str, Path]] = [
        (rel_db, _assert_sqlite_companions_safe(seat, rel_db))
        for rel_db in _discover_seat_sqlite_dbs(seat)
    ]
    verified_secrets: List[tuple[str, Path]] = (
        [(rel_sec, _assert_regular_within_seat(seat, rel_sec, expect_dir=False)) for rel_sec in _discover_secret_files(seat)]
        if include_secrets
        else []
    )

    with tempfile.TemporaryDirectory(prefix="vessel_snap_stage_") as stage_raw:
        stage = Path(stage_raw)

        for rel, src in verified_singles:
            dst = stage / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst, follow_symlinks=False)
            included_files.append(rel)

        for rel, verified in verified_walked:
            dst = stage / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(verified, dst, follow_symlinks=False)
            included_files.append(rel)

        for rel_db, src_db in verified_dbs:
            _sqlite_safe_copy(src_db, stage / rel_db)
            included_files.append(rel_db)

        for rel_sec, src_sec in verified_secrets:
            dst_sec = stage / rel_sec
            dst_sec.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_sec, dst_sec, follow_symlinks=False)
            included_files.append(rel_sec)

        manifest["files"] = sorted(included_files)
        (stage / "backup_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        tmp_archive = archive_path.with_suffix(".gz.tmp")
        fd = os.open(str(tmp_archive), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as raw_f:
                with tarfile.open(fileobj=raw_f, mode="w:gz") as tar:
                    for item in sorted(stage.rglob("*")):
                        if item.is_file():
                            arcname = str(item.relative_to(stage)).replace("\\", "/")
                            tar.add(item, arcname=arcname)
            harden_sensitive_path(tmp_archive, is_dir=False, preserve_group_acl=preserve_group_acl)
            os.replace(tmp_archive, archive_path)
            harden_sensitive_path(archive_path, is_dir=False, preserve_group_acl=preserve_group_acl)
        finally:
            if tmp_archive.exists():
                tmp_archive.unlink(missing_ok=True)

    return {
        "ok": True,
        "archive_path": str(archive_path),
        "archive_name": archive_name,
        "size_bytes": archive_path.stat().st_size,
        "sha256": _sha256_file(archive_path),
        "file_count": len(included_files),
        "includes_secrets": bool(include_secrets),
    }


def prune_local_snapshots(
    backup_dir: Path | str,
    *,
    keep_last: int = 14,
    label: str = "vessel-seat",
) -> List[str]:
    """Keep only the newest `keep_last` snapshot archives matching `label` in `backup_dir`."""
    bdir = Path(backup_dir)
    if not bdir.is_dir():
        return []
    keep = max(1, int(keep_last))
    safe_label = "".join(c if (c.isalnum() or c in "-_") else "-" for c in (label or "vessel-seat")).strip("-") or "vessel-seat"
    archives = sorted(bdir.glob(f"{safe_label}_*.tar.gz"))
    removed: List[str] = []
    if len(archives) > keep:
        for old in archives[: len(archives) - keep]:
            old.unlink()
            removed.append(old.name)
    return removed


def verify_and_restore_snapshot(
    archive_path: Path | str,
    dest_dir: Optional[Path | str] = None,
    *,
    preserve_group_acl: Optional[bool] = None,
) -> Dict[str, Any]:
    """Verify archive integrity and tar-slip safety; optionally extract into `dest_dir`."""
    arch = Path(archive_path).resolve()
    if not arch.is_file():
        raise FileNotFoundError(f"Backup archive not found: {arch}")

    members_clean: List[str] = []
    manifest: Dict[str, Any] = {}
    with tarfile.open(arch, mode="r:gz") as tar:
        members = tar.getmembers()
        for m in members:
            raw_name = m.name.replace("\\", "/")
            norm = Path(raw_name)
            if (
                raw_name.startswith("/")
                or re_match_drive(raw_name)
                or norm.is_absolute()
                or ".." in norm.parts
                or m.issym()
                or m.islnk()
                or not (m.isfile() or m.isdir())
            ):
                raise PermissionError(f"Unsafe archive member rejected: {m.name}")
            if m.isfile():
                members_clean.append(raw_name)
        try:
            mf = tar.extractfile("backup_manifest.json")
            if mf is not None:
                manifest = json.loads(mf.read().decode("utf-8"))
        except KeyError:
            manifest = {}

        if dest_dir is not None:
            dst_root = Path(dest_dir).resolve()
            dst_root.mkdir(parents=True, exist_ok=True)
            for m in members:
                if not m.isfile():
                    continue
                rel_name = m.name.replace("\\", "/")
                target_path = (dst_root / rel_name).resolve()
                target_path.relative_to(dst_root)
                target_path.parent.mkdir(parents=True, exist_ok=True)
                extracted = tar.extractfile(m)
                if extracted is not None:
                    with target_path.open("wb") as out_f:
                        shutil.copyfileobj(extracted, out_f)
                    if rel_name.endswith((".secret", ".db")) or rel_name in ("profile.md", "HANDOFF.md"):
                        harden_sensitive_path(target_path, is_dir=False, preserve_group_acl=preserve_group_acl)

    return {
        "ok": True,
        "archive": str(arch),
        "sha256": _sha256_file(arch),
        "member_count": len(members_clean),
        "manifest": manifest,
        "restored_to": str(Path(dest_dir).resolve()) if dest_dir is not None else None,
    }


def re_match_drive(raw_name: str) -> bool:
    return len(raw_name) >= 2 and raw_name[0].isalpha() and raw_name[1] == ":"


def _default_run_cmd(argv: List[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)


def inspect_rclone_remote_type(
    remote_spec: str,
    *,
    run_cmd: Callable[..., subprocess.CompletedProcess[str]] = _default_run_cmd,
) -> Optional[str]:
    """Return the rclone backend type (e.g. 'crypt', 'drive', 'onedrive', 's3', 'sftp')."""
    if ":" not in remote_spec:
        raise ValueError(f"Invalid rclone remote '{remote_spec}'. Expected format 'remote_name:path'.")
    remote_name = remote_spec.split(":", 1)[0].strip()
    proc = run_cmd(["rclone", "config", "dump"], timeout=20)
    if proc.returncode != 0:
        raise RuntimeError(f"rclone config dump failed: {proc.stderr.strip() or proc.stdout.strip()}")
    data = json.loads(proc.stdout or "{}")
    section = data.get(remote_name)
    if not isinstance(section, dict):
        return None
    return str(section.get("type") or "").strip().lower() or None


def push_to_rclone_remote(
    archive_path: Path | str,
    remote_spec: str,
    *,
    require_crypt: bool = True,
    dry_run: bool = False,
    run_cmd: Callable[..., subprocess.CompletedProcess[str]] = _default_run_cmd,
) -> Dict[str, Any]:
    """Push a snapshot archive to a configured rclone remote (enforcing `crypt` by default)."""
    arch = Path(archive_path).resolve()
    remote_type = inspect_rclone_remote_type(remote_spec, run_cmd=run_cmd)
    if remote_type is None:
        raise RuntimeError(f"rclone remote '{remote_spec.split(':', 1)[0]}' is not configured in rclone.")
    if require_crypt and remote_type != "crypt":
        raise PermissionError(
            f"Refusing to upload to unencrypted rclone remote '{remote_spec}' (type='{remote_type}'). "
            "Wrap it in an `rclone crypt` remote for client-side encryption, or pass --allow-unencrypted-remote."
        )

    argv = ["rclone", "copyto", str(arch), f"{remote_spec.rstrip('/')}/{arch.name}"]
    if dry_run:
        argv.append("--dry-run")
    proc = run_cmd(argv, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(f"rclone upload failed (rc={proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}")
    return {
        "ok": True,
        "remote": remote_spec,
        "remote_type": remote_type,
        "encrypted_crypt": remote_type == "crypt",
        "dry_run": bool(dry_run),
        "uploaded_file": arch.name,
    }


def run_backup_pipeline(
    seat_dir: Path | str,
    *,
    local_dir: Optional[Path | str] = None,
    rclone_remotes: Sequence[str] = (),
    keep_last: int = 14,
    label: str = "vessel-seat",
    include_secrets: bool = False,
    allow_unencrypted_remote: bool = False,
    dry_run: bool = False,
    preserve_group_acl: Optional[bool] = None,
    run_cmd: Callable[..., subprocess.CompletedProcess[str]] = _default_run_cmd,
) -> Dict[str, Any]:
    """Execute SQLite-safe local snapshot + retention prune + optional fail-closed `rclone crypt` push."""
    if include_secrets and allow_unencrypted_remote and rclone_remotes:
        raise PermissionError("Cannot combine --include-secrets with --allow-unencrypted-remote.")

    raw_seat = Path(seat_dir)
    if raw_seat.is_symlink():
        raise PermissionError(f"Refusing to snapshot symlinked seat root: {raw_seat}")
    seat = raw_seat.resolve()
    target_local = Path(local_dir).resolve() if local_dir else default_seat_backup_dir(seat)
    snap = create_seat_snapshot(
        seat,
        target_local,
        include_secrets=include_secrets,
        label=label,
        preserve_group_acl=preserve_group_acl,
    )
    pruned = prune_local_snapshots(target_local, keep_last=keep_last, label=label)

    remote_results: List[Dict[str, Any]] = []
    for spec in rclone_remotes:
        clean = spec.strip()
        if not clean:
            continue
        res = push_to_rclone_remote(
            snap["archive_path"],
            clean,
            require_crypt=not allow_unencrypted_remote,
            dry_run=dry_run,
            run_cmd=run_cmd,
        )
        remote_results.append(res)

    return {
        "ok": True,
        "snapshot": snap,
        "pruned_local": pruned,
        "remote_uploads": remote_results,
    }


def configure_seat_backup_subparsers(sub: Any) -> None:
    p_run = sub.add_parser("run", help="Create a SQLite-safe local snapshot and optionally push to encrypted rclone remotes")
    p_run.add_argument("--seat", default=None, help="Path to Vessel seat workspace (default: active workspace / cwd)")
    p_run.add_argument(
        "--local-dir",
        default=None,
        help="Output backup directory (default: ~/.aim/vessel-backups/<seat>, outside bwrap RW mount)",
    )
    p_run.add_argument(
        "--remote",
        action="append",
        default=[],
        help="rclone remote destination (repeatable), e.g. gdrive-crypt:vessel-backups",
    )
    p_run.add_argument("--label", default="vessel-seat", help="Archive filename prefix (default: vessel-seat)")
    p_run.add_argument("--keep-last", type=int, default=14, help="Rolling local archives to keep (default: 14)")
    p_run.add_argument("--include-secrets", action="store_true", help="Include data/*.secret files (requires crypt remotes)")
    p_run.add_argument("--allow-unencrypted-remote", action="store_true", help="Allow non-crypt rclone remote (never with --include-secrets)")
    p_run.add_argument("--dry-run", action="store_true", help="Verify rclone remotes without transferring bytes")

    p_ver = sub.add_parser("verify", help="Verify snapshot archive integrity and tar-slip safety")
    p_ver.add_argument("archive", help="Path to .tar.gz snapshot archive")

    p_res = sub.add_parser("restore", help="Safely restore a verified snapshot archive into a target directory")
    p_res.add_argument("archive", help="Path to .tar.gz snapshot archive")
    p_res.add_argument("--dest", required=True, help="Target destination directory")


def execute_seat_backup_args(args: argparse.Namespace, *, default_seat: Optional[str] = None) -> int:
    action = getattr(args, "backup_command", None)
    if action == "run":
        seat_path = getattr(args, "seat", None) or default_seat or "."
        remotes = list(getattr(args, "remote", []) or [])
        env_remotes = (
            os.environ.get("AIM_SEAT_BACKUP_REMOTES")
            or os.environ.get("AIDA_BACKUP_REMOTES")
            or ""
        ).strip()
        if env_remotes and not remotes:
            remotes = [r.strip() for r in env_remotes.split(",") if r.strip()]
        out = run_backup_pipeline(
            seat_path,
            local_dir=getattr(args, "local_dir", None),
            rclone_remotes=remotes,
            keep_last=int(getattr(args, "keep_last", 14)),
            label=str(getattr(args, "label", "vessel-seat")),
            include_secrets=bool(getattr(args, "include_secrets", False)),
            allow_unencrypted_remote=bool(getattr(args, "allow_unencrypted_remote", False)),
            dry_run=bool(getattr(args, "dry_run", False)),
        )
        print(json.dumps(out, indent=2))
        return 0
    if action == "verify":
        print(json.dumps(verify_and_restore_snapshot(args.archive), indent=2))
        return 0
    if action == "restore":
        print(json.dumps(verify_and_restore_snapshot(args.archive, dest_dir=args.dest), indent=2))
        return 0
    print("[ERROR] Specify a seat-backup action: run | verify | restore", file=sys.stderr)
    return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aim seat-backup",
        description="J.O.S.H.U.A. Vessel Seat SQLite-Safe & Encrypted Multi-Cloud Backup CLI",
    )
    sub = parser.add_subparsers(dest="backup_command", required=True)
    configure_seat_backup_subparsers(sub)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return execute_seat_backup_args(args)
    except Exception as exc:
        print(f"[ERROR] Seat backup failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
