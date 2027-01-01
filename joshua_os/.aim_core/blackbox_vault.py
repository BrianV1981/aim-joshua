#!/usr/bin/env python3
"""
Immutable Black Box — vessel-scoped encrypted seal of raw session transcripts.

Purpose (Operator forensic): answer "did something alter the story after the fact?"
Non-purpose: wiki, Engram, agent self-edit tooling.

Contract (issue #12):
  - One box per vessel install: <vessel_root>/archive/.raw_jsonl_blackbox/
  - Seal on reincarnate only (callers enforce); never bulk-scrape all sessions
  - Never fatal: return False + WARN; never block reincarnate/wiki
  - Key: OS keyring preferred, then ~/.aim/blackbox.key (0600)
  - Manifest line per seal with sha256 of plaintext
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

try:
    from cryptography.fernet import Fernet
except ImportError:  # pragma: no cover
    Fernet = None  # type: ignore

try:
    import keyring
except ImportError:  # pragma: no cover
    keyring = None  # type: ignore

SERVICE = "aim-system"
ACCOUNT = "blackbox-key"
DEFAULT_HOST_KEY = Path.home() / ".aim" / "blackbox.key"
MANIFEST_NAME = "manifest.jsonl"
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

_SECRET_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\bsk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{16,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bxai-[A-Za-z0-9_-]{16,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (
        re.compile(r"(?i)(\b(?:Authorization\s*[:=]\s*)?Bearer\s+)([A-Za-z0-9._~+/=-]{16,})"),
        r"\1[REDACTED_BEARER_TOKEN]",
    ),
    (
        re.compile(r"(?i)(\b(?:x-goog-api-key|x-api-key)\s*[:=]\s*['\"]?)([A-Za-z0-9._-]{12,})"),
        r"\1[REDACTED_API_KEY]",
    ),
    (
        re.compile(r"(?i)([?&](?:key|api_key|apikey|access_token|token)=)([A-Za-z0-9._~%-]{12,})"),
        r"\1[REDACTED_KEY]",
    ),
    (
        re.compile(r"(--(?:value|api-key|apikey|token|password|secret)(?:\s+|=))(?:'[^']*'|\"[^\"]*\"|\S+)"),
        r"\1[REDACTED_SECRET]",
    ),
    (
        re.compile(
            r"\b([A-Z0-9_]*(?:API_KEY|SECRET_KEY|ACCESS_TOKEN|AUTH_TOKEN|PRIVATE_KEY|GH_TOKEN|GITHUB_TOKEN)\s*=\s*)"
            r"(?:'[^']*'|\"[^\"]*\"|[^\s;'\"]+)"
        ),
        r"\1[REDACTED_SECRET]",
    ),
)


def redact_secrets(text: str) -> str:
    """Scrub credential patterns before persisting cleartext Flight Records or history.db rows (#197)."""
    if not text:
        return ""
    scrubbed = str(text)
    for pattern, repl in _SECRET_REDACTION_PATTERNS:
        scrubbed = pattern.sub(repl, scrubbed)
    return scrubbed


def sanitize_fts5_query(raw_query: str) -> str:
    """Convert arbitrary user search text (hyphens, dots, #, paths, unclosed quotes) into a safe SQLite FTS5 MATCH expression (#124, #186)."""
    tokens = (raw_query or "").strip().split()
    if not tokens:
        return ""

    out: list[str] = []
    pending_op: str | None = None
    for tok in tokens:
        if tok in ("AND", "OR", "NOT"):
            if out and pending_op is None:
                pending_op = tok
            continue
        cleaned = tok.strip('"')
        if not re.search(r"\w", cleaned):
            continue
        quoted = '"' + cleaned.replace('"', '""') + '"'
        if pending_op and out:
            out.append(pending_op)
        pending_op = None
        out.append(quoted)

    return " ".join(out)


def validate_session_id(session_id: str | None) -> str:
    """Strictly validate `session_id` to prevent path traversal (`../`) and glob injection (#197)."""
    if not session_id or not isinstance(session_id, str):
        raise ValueError(f"Invalid session_id: {session_id!r}")
    cleaned = session_id.strip()
    if not cleaned or ".." in cleaned or "/" in cleaned or "\\" in cleaned or not _SESSION_ID_RE.match(cleaned):
        raise ValueError(f"Invalid session_id: {session_id!r}")
    return cleaned


def _ensure_direct_child(target: Path, parent: Path) -> Path:
    parent_resolved = parent.resolve()
    target_resolved = target.resolve()
    if target_resolved.parent != parent_resolved:
        raise ValueError(f"Refusing path outside {parent_resolved}: {target_resolved}")
    return target


def _resolve_windows_user_trustee() -> str:
    domain = os.environ.get("USERDOMAIN", "").strip()
    user = os.environ.get("USERNAME", "").strip()
    if domain and user:
        return f"{domain}\\{user}"
    return user


def _apply_windows_user_acl(target_path: Path | str, *, is_dir: bool = False, runner=subprocess.run) -> bool:
    """Restrict NTFS ACLs on sensitive vault/history files to SYSTEM, Administrators, and current user (#197)."""
    trustee = _resolve_windows_user_trustee()
    if not trustee:
        return False
    perm = "(OI)(CI)F" if is_dir else "F"
    cmd = [
        "icacls",
        str(target_path),
        "/inheritance:r",
        "/grant:r",
        f"*S-1-5-18:{perm}",
        f"*S-1-5-32-544:{perm}",
        f"{trustee}:{perm}",
    ]
    try:
        res = runner(cmd, capture_output=True, text=True, timeout=15, check=False)
        return res.returncode == 0
    except Exception:
        return False


def _should_preserve_group_acl(target_path: Path, explicit: Optional[bool] = None) -> bool:
    """Detect multi-user service-group workspaces (e.g. setgid 0o3770/0o2775 or AIM_PRESERVE_GROUP_ACL=1) (#209)."""
    if explicit is not None:
        return bool(explicit)
    env_flag = os.environ.get("AIM_PRESERVE_GROUP_ACL", "").strip().lower()
    if env_flag in ("1", "true", "yes"):
        return True
    if os.name == "nt":
        return False
    import stat as _stat

    try:
        st = target_path.stat()
        if st.st_mode & _stat.S_ISGID:
            return True
        parent = target_path.parent
        if parent != target_path and parent.exists() and (parent.stat().st_mode & _stat.S_ISGID):
            return True
        # Dedicated non-primary service group (excluding root/wheel=0 and macOS default staff=20)
        if hasattr(os, "getgid") and st.st_gid != st.st_uid and st.st_gid != os.getgid() and st.st_gid not in (0, 20):
            return True
    except OSError:
        return False
    return False


def harden_sensitive_path(
    target_path: Path | str,
    *,
    is_dir: bool = False,
    preserve_group_acl: Optional[bool] = None,
) -> bool:
    """Enforce 0700/0600 (or o-rwx group-preserving mode on multi-user service seats) on POSIX and user-only NTFS icacls on Windows (#197, #209)."""
    import stat as _stat

    p = Path(target_path)
    if not p.exists():
        return False
    ok = True
    keep_group = _should_preserve_group_acl(p, explicit=preserve_group_acl)
    try:
        if keep_group and os.name != "nt":
            cur_mode = p.stat().st_mode
            special_bits = cur_mode & (_stat.S_ISUID | _stat.S_ISGID | _stat.S_ISVTX)
            perm_bits = (cur_mode & 0o777) & ~0o007  # strip all world/other bits (o-rwx)
            if is_dir:
                perm_bits |= 0o750
                if (cur_mode & 0o020) or (cur_mode & _stat.S_ISGID) or preserve_group_acl or os.environ.get(
                    "AIM_PRESERVE_GROUP_ACL", ""
                ).strip().lower() in ("1", "true", "yes"):
                    perm_bits |= 0o020
            else:
                perm_bits |= 0o640
                parent_setgid = False
                try:
                    parent_setgid = bool(p.parent.exists() and (p.parent.stat().st_mode & _stat.S_ISGID))
                except OSError:
                    parent_setgid = False
                if (cur_mode & 0o020) or parent_setgid or preserve_group_acl or os.environ.get(
                    "AIM_PRESERVE_GROUP_ACL", ""
                ).strip().lower() in ("1", "true", "yes"):
                    perm_bits |= 0o020
            os.chmod(p, special_bits | perm_bits)
        else:
            os.chmod(p, 0o700 if is_dir else 0o600)
    except OSError:
        ok = False
    if os.name == "nt":
        ok = _apply_windows_user_acl(p, is_dir=is_dir) and ok
    return ok


def _write_private_text_atomic(dest_path: Path, content: str) -> None:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    harden_sensitive_path(dest_path.parent, is_dir=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".hist_", suffix=".tmp", dir=str(dest_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        harden_sensitive_path(tmp_path, is_dir=False)
        os.replace(tmp_path, str(dest_path))
        harden_sensitive_path(dest_path, is_dir=False)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def find_vessel_root(start: Optional[str] = None) -> Path:
    """Vessel root (parent of joshua_os when nested)."""
    current = Path(start or os.getcwd()).resolve()
    for _ in range(12):
        if (current / "joshua_os" / "setup.sh").is_file():
            return current
        if (current / "setup.sh").is_file() and (current / ".aim_core").is_dir():
            # flat engine at vessel root
            return current
        if current.parent == current:
            break
        current = current.parent
    # fallback: engine dir's parent if we're under joshua_os/.aim_core
    here = Path(__file__).resolve()
    if here.parent.name == ".aim_core":
        engine = here.parent.parent
        if engine.name == "joshua_os":
            return engine.parent
        return engine
    return Path(os.getcwd()).resolve()


def blackbox_dir(vessel_root: Optional[str] = None) -> Path:
    root = Path(vessel_root) if vessel_root else find_vessel_root()
    return root / "archive" / ".raw_jsonl_blackbox"


def _load_settings(vessel_root: Path) -> Dict[str, Any]:
    settings: Dict[str, Any] = {
        "blackbox_enabled": True,
        "blackbox_on_reincarnate_only": True,
    }
    for cfg_path in (
        vessel_root / ".aim_core" / "CONFIG.json",
        vessel_root / "joshua_os" / ".aim_core" / "CONFIG.json",
        vessel_root / "core" / "CONFIG.json",
    ):
        if not cfg_path.is_file():
            continue
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8") or "{}")
            s = data.get("settings") or {}
            if isinstance(s, dict):
                settings.update({k: s[k] for k in s if k.startswith("blackbox")})
                if "blackbox_key_path" in s:
                    settings["blackbox_key_path"] = s["blackbox_key_path"]
        except Exception:
            pass
    return settings


def get_or_create_key(
    vessel_root: Optional[Path] = None,
    key_path_override: Optional[str] = None,
) -> Tuple[bytes, str]:
    """
    Return (fernet_key_bytes, source_label).
    Prefer OS keyring; fall back to host file ~/.aim/blackbox.key (0600).
    """
    if Fernet is None:
        raise RuntimeError("cryptography.fernet not installed")

    # 1) OS keyring
    if keyring is not None:
        try:
            key = keyring.get_password(SERVICE, ACCOUNT)
            if key:
                return key.encode("utf-8"), "keyring"
            # try create
            key = Fernet.generate_key().decode("utf-8")
            keyring.set_password(SERVICE, ACCOUNT, key)
            return key.encode("utf-8"), "keyring-created"
        except Exception as e:
            _log(f"[VAULT] WARN keyring unavailable ({e}); trying file key")

    # 2) File key
    if key_path_override:
        key_file = Path(key_path_override).expanduser()
    else:
        settings = _load_settings(vessel_root or find_vessel_root())
        override = settings.get("blackbox_key_path")
        key_file = Path(override).expanduser() if override else DEFAULT_HOST_KEY

    key_file.parent.mkdir(parents=True, exist_ok=True)
    if key_file.is_file():
        harden_sensitive_path(key_file, is_dir=False)
        raw = key_file.read_bytes().strip()
        if raw:
            return raw, f"file:{key_file}"
    key = Fernet.generate_key()
    # write 0600 + Windows user-only NTFS ACL (#197)
    fd = os.open(str(key_file), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, key)
    finally:
        os.close(fd)
    harden_sensitive_path(key_file, is_dir=False)
    _log(f"[VAULT] created file key at {key_file} (mode 0600)")
    return key, f"file-created:{key_file}"


def export_blackbox_key(
    dest_path: Optional[str | Path] = None,
    *,
    vessel_root: Optional[str | Path] = None,
) -> Tuple[Path, str]:
    """Export the active Blackbox key (from OS keyring or file) into a protected 0600/ACL backup file (#197)."""
    vroot = Path(vessel_root) if vessel_root else find_vessel_root()
    settings = _load_settings(vroot)
    target = (
        Path(dest_path).expanduser()
        if dest_path
        else (Path(settings["blackbox_key_path"]).expanduser() if settings.get("blackbox_key_path") else DEFAULT_HOST_KEY)
    )
    key_bytes, key_src = get_or_create_key(vroot, key_path_override=settings.get("blackbox_key_path"))
    target.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, key_bytes)
    finally:
        os.close(fd)
    harden_sensitive_path(target, is_dir=False)
    return target, key_src


def get_candidate_keys(
    vessel_root: Optional[Path] = None,
    key_path_override: Optional[str] = None,
    preferred_source: Optional[str] = None,
) -> list[Tuple[bytes, str]]:
    """
    Return all available candidate (fernet_key_bytes, source_label) pairs for decryption.
    Checks both OS keyring and host file key (~/.aim/blackbox.key) so blobs sealed under
    either environment (interactive keyring vs. headless/venv file key) always decrypt.
    """
    if Fernet is None:
        raise RuntimeError("cryptography.fernet not installed")

    candidates: list[Tuple[bytes, str]] = []

    # Collect OS keyring key if available
    kr_pair: Optional[Tuple[bytes, str]] = None
    if keyring is not None:
        try:
            k = keyring.get_password(SERVICE, ACCOUNT)
            if k and k.strip():
                kr_pair = (k.strip().encode("utf-8"), "keyring")
        except Exception:
            pass

    # Collect file key if available
    file_pair: Optional[Tuple[bytes, str]] = None
    if key_path_override:
        key_file = Path(key_path_override).expanduser()
    else:
        settings = _load_settings(vessel_root or find_vessel_root())
        override = settings.get("blackbox_key_path")
        key_file = Path(override).expanduser() if override else DEFAULT_HOST_KEY

    if key_file.is_file():
        try:
            raw = key_file.read_bytes().strip()
            if raw:
                file_pair = (raw, f"file:{key_file}")
        except Exception:
            pass

    if preferred_source and preferred_source.startswith("file"):
        if file_pair:
            candidates.append(file_pair)
        if kr_pair:
            candidates.append(kr_pair)
    else:
        if kr_pair:
            candidates.append(kr_pair)
        if file_pair:
            candidates.append(file_pair)

    if not candidates:
        candidates.append(get_or_create_key(vessel_root, key_path_override=key_path_override))

    # Deduplicate by key bytes while preserving order
    seen: set[bytes] = set()
    unique: list[Tuple[bytes, str]] = []
    for kbytes, src in candidates:
        if kbytes not in seen:
            seen.add(kbytes)
            unique.append((kbytes, src))
    return unique


def _resolve_os_dir(vessel_root: Path) -> Path:
    if (vessel_root / "joshua_os").is_dir():
        return vessel_root / "joshua_os"
    if (vessel_root / "aim-agy_os").is_dir():
        return vessel_root / "aim-agy_os"
    return vessel_root


def _lookup_conversation_title(session_id: str) -> str:
    from config_utils import get_agy_roots

    for agy_root in get_agy_roots():
        summary_db = Path(agy_root) / "conversation_summaries.db"
        if not summary_db.is_file():
            continue
        try:
            import sqlite3
            conn = sqlite3.connect(f"file:{summary_db}?mode=ro", uri=True)
            row = conn.execute(
                "SELECT title, preview FROM conversation_summaries WHERE conversation_id = ?",
                (session_id,),
            ).fetchone()
            conn.close()
            if row:
                title = (row[0] or "").strip()
                if title:
                    return title
                preview = (row[1] or "").strip().splitlines()
                if preview:
                    return preview[0][:80]
        except Exception:
            pass
    return ""


def _harden_history_db_files(db_path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        cand = Path(f"{db_path}{suffix}")
        if cand.is_file():
            harden_sensitive_path(cand, is_dir=False)


def connect_history_db(db_path: Path | str, *, readonly: bool = False):
    """Open history.db with WAL mode, 5s busy timeout, and 0600/NTFS user-only ACLs (#197, #186)."""
    import sqlite3

    p = Path(db_path)
    if readonly:
        if not p.is_file():
            raise FileNotFoundError(f"history.db not found: {p}")
        ro_uri = f"{p.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(ro_uri, uri=True, timeout=5.0)
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        fd = os.open(str(p), os.O_WRONLY | os.O_CREAT, 0o600)
        os.close(fd)
    harden_sensitive_path(p, is_dir=False)
    conn = sqlite3.connect(str(p), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    _harden_history_db_files(p)
    return conn


def index_session_to_history(
    raw_bytes: bytes,
    session_id: str,
    vessel_root: Path,
    sealed_at: Optional[str] = None,
    source_hint: str = "",
) -> bool:
    """
    Render raw session transcript bytes in-memory (zero /tmp files), redact secrets,
    write a 0600/ACL-protected Markdown Flight Record in `<os_dir>/archive/history/`,
    and index into `<os_dir>/archive/history.db` (`history` + `history_fts`) (#197).
    """
    if not raw_bytes:
        return False
    try:
        sid = validate_session_id(session_id)
    except ValueError as e:
        _log(f"[VAULT] ERROR history index rejected invalid session_id: {e}")
        return False
    if sid.startswith("hermetic-"):
        return False
    try:
        here = Path(__file__).resolve().parent
        if str(here) not in sys.path:
            sys.path.insert(0, str(here))
        from extract_signal import (
            conversational_turn_count,
            extract_signal_from_bytes,
            skeleton_to_markdown,
        )

        skeleton = extract_signal_from_bytes(raw_bytes, source_hint=source_hint)
        turns = conversational_turn_count(skeleton)
        md_content = redact_secrets(skeleton_to_markdown(skeleton, sid))

        title = _lookup_conversation_title(sid)
        if not title and isinstance(skeleton, list):
            for turn in skeleton:
                if isinstance(turn, dict) and (turn.get("role") or "").lower() == "user":
                    first_line = (turn.get("text") or "").strip().splitlines()
                    if first_line:
                        title = first_line[0].lstrip("#> ").strip()[:80]
                        break
        title = redact_secrets(title)[:120]

        ts_iso = sealed_at or datetime.now(timezone.utc).isoformat()
        date_prefix = ts_iso[:10] if len(ts_iso) >= 10 else datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_prefix):
            date_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        os_dir = _resolve_os_dir(vessel_root)
        hist_dir = os_dir / "archive" / "history"
        hist_dir.mkdir(parents=True, exist_ok=True)
        harden_sensitive_path(hist_dir, is_dir=True)

        # Safe glob.escape lookup + parent boundary check (#197)
        existing_md = [
            p for p in hist_dir.glob(f"*_{glob.escape(sid)}.md") if p.resolve().parent == hist_dir.resolve()
        ]
        md_path = existing_md[0] if existing_md else _ensure_direct_child(hist_dir / f"{date_prefix}_{sid}.md", hist_dir)
        _write_private_text_atomic(md_path, md_content)

        db_path = os_dir / "archive" / "history.db"
        conn = connect_history_db(db_path)
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS history (
                    session_id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    content TEXT NOT NULL,
                    turn_count INTEGER DEFAULT 0,
                    title TEXT DEFAULT ''
                )
                """
            )
            cols = {r[1] for r in conn.execute("PRAGMA table_info(history)").fetchall()}
            if "turn_count" not in cols:
                conn.execute("ALTER TABLE history ADD COLUMN turn_count INTEGER DEFAULT 0")
            if "title" not in cols:
                conn.execute("ALTER TABLE history ADD COLUMN title TEXT DEFAULT ''")

            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS history_fts USING fts5(
                    session_id,
                    timestamp,
                    content
                )
                """
            )
            conn.execute(
                """
                INSERT INTO history (session_id, timestamp, content, turn_count, title)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    timestamp = excluded.timestamp,
                    content = excluded.content,
                    turn_count = excluded.turn_count,
                    title = CASE WHEN excluded.title != '' THEN excluded.title ELSE history.title END
                """,
                (sid, ts_iso, md_content, turns, title),
            )
            row_info = conn.execute("SELECT rowid FROM history WHERE session_id = ?", (sid,)).fetchone()
            hist_rowid = int(row_info[0]) if row_info else None

            # Indexed O(log N) FTS5 cleanup by rowid + inverted-index MATCH (avoids full-table scan, #197)
            if hist_rowid is not None:
                conn.execute("DELETE FROM history_fts WHERE rowid = ?", (hist_rowid,))
            fts_sid_expr = 'session_id : "' + sid.replace('"', '""') + '"'
            conn.execute(
                "DELETE FROM history_fts WHERE rowid IN (SELECT rowid FROM history_fts WHERE history_fts MATCH ?)",
                (fts_sid_expr,),
            )
            if hist_rowid is not None:
                conn.execute(
                    "INSERT INTO history_fts (rowid, session_id, timestamp, content) VALUES (?, ?, ?, ?)",
                    (hist_rowid, sid, ts_iso, md_content),
                )
            else:
                conn.execute(
                    "INSERT INTO history_fts (session_id, timestamp, content) VALUES (?, ?, ?)",
                    (sid, ts_iso, md_content),
                )
            conn.commit()
        finally:
            conn.close()
        _harden_history_db_files(db_path)
        return True
    except Exception as e:
        _log(f"[VAULT] WARN history index skipped for {session_id}: {e}")
        return False


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _append_manifest(box: Path, entry: Dict[str, Any]) -> None:
    box.mkdir(parents=True, exist_ok=True)
    harden_sensitive_path(box, is_dir=True)
    man = box / MANIFEST_NAME
    if not man.exists():
        fd = os.open(str(man), os.O_WRONLY | os.O_CREAT, 0o600)
        os.close(fd)
    with man.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    harden_sensitive_path(man, is_dir=False)


def vault_session(
    source_path: str,
    *,
    session_id: Optional[str] = None,
    vessel_root: Optional[str] = None,
    reason: str = "reincarnate",
    force: bool = False,
    raw_bytes: Optional[bytes] = None,
) -> bool:
    """
    Encrypt raw session bytes into the vessel black box.
    Always non-fatal: returns False on skip/failure.
    """
    try:
        allowed = {"reincarnate", "cron", "handoff_vnext"}
        if reason not in allowed:
            _log(f"[VAULT] skip reason={reason!r} (allowed={sorted(allowed)})")
            return False

        root = Path(vessel_root) if vessel_root else find_vessel_root()
        settings = _load_settings(root)
        if settings.get("blackbox_enabled") is False:
            _log("[VAULT] skip blackbox_enabled=false")
            return False
        allow_cron = os.environ.get("AIM_BLACKBOX_ALLOW_CRON", "1") not in (
            "0",
            "false",
            "no",
        )
        if settings.get("blackbox_on_reincarnate_only", True):
            if reason == "reincarnate":
                pass
            elif reason in ("cron", "handoff_vnext") and allow_cron:
                pass
            else:
                _log("[VAULT] skip not reincarnate (and cron not allowed)")
                return False

        if raw_bytes is None and (not source_path or not os.path.isfile(source_path)):
            _log(f"[VAULT] WARN skip: source missing {source_path!r}")
            return False

        if session_id is not None:
            try:
                sid = validate_session_id(session_id)
            except ValueError as e:
                _log(f"[VAULT] ERROR invalid session_id: {e}")
                return False
        else:
            base = os.path.basename(source_path)
            if base in ("chat_history.jsonl", "updates.jsonl", "transcript.jsonl"):
                sid = os.path.basename(os.path.dirname(source_path))
            else:
                sid = base.replace(".jsonl", "").replace(".json", "")
            if sid in ("chat_history", "updates", "transcript", "history"):
                sid = os.path.basename(os.path.dirname(source_path))
            try:
                sid = validate_session_id(sid)
            except ValueError as e:
                _log(f"[VAULT] ERROR invalid session_id: {e}")
                return False

        box = blackbox_dir(str(root))
        box.mkdir(parents=True, exist_ok=True)
        harden_sensitive_path(box, is_dir=True)

        vault_path = _ensure_direct_child(box / f"{sid}.enc", box)
        raw = raw_bytes if raw_bytes is not None else Path(source_path).read_bytes()
        digest = _sha256(raw)
        resolved_source_label = (
            source_path if (raw_bytes is not None and "://" in str(source_path)) else str(Path(source_path).resolve())
        )

        # Inspect manifest for idempotency and shrink-overwrite protection
        man = box / MANIFEST_NAME
        prev_max_bytes = 0
        prev_last_digest: Optional[str] = None
        if man.is_file():
            for line in man.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    prev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if prev.get("session_id") != sid:
                    continue
                if prev.get("sha256_plaintext") == digest and vault_path.is_file():
                    index_session_to_history(
                        raw,
                        sid,
                        root,
                        sealed_at=prev.get("sealed_at"),
                        source_hint=source_path or "",
                    )
                    _log(f"[VAULT] already sealed session={sid} sha256={digest[:12]}…")
                    return True
                try:
                    prev_max_bytes = max(prev_max_bytes, int(prev.get("bytes") or 0))
                except (TypeError, ValueError):
                    pass
                if prev.get("sha256_plaintext"):
                    prev_last_digest = str(prev.get("sha256_plaintext"))

        if vault_path.is_file() and prev_max_bytes > len(raw) and not force:
            print(
                f"[VAULT] ERROR refusing to overwrite larger sealed session={sid} "
                f"(existing={prev_max_bytes}B > new={len(raw)}B) without --force",
                file=sys.stderr,
            )
            return False

        key, key_src = get_or_create_key(
            root, key_path_override=settings.get("blackbox_key_path")
        )
        fernet = Fernet(key)
        encrypted = fernet.encrypt(raw)

        archived_snapshot: Optional[str] = None
        if vault_path.is_file() and prev_last_digest and prev_last_digest != digest:
            snap_dir = box / "snapshots"
            snap_dir.mkdir(parents=True, exist_ok=True)
            harden_sensitive_path(snap_dir, is_dir=True)
            snap_path = _ensure_direct_child(snap_dir / f"{sid}.{prev_last_digest[:12]}.enc", snap_dir)
            if not snap_path.exists():
                snap_path.write_bytes(vault_path.read_bytes())
                harden_sensitive_path(snap_path, is_dir=False)
            archived_snapshot = str(snap_path)

        fd_enc, tmp_enc = tempfile.mkstemp(prefix=f".{sid}_", suffix=".enc.tmp", dir=str(box))
        try:
            with os.fdopen(fd_enc, "wb") as enc_f:
                enc_f.write(encrypted)
            harden_sensitive_path(tmp_enc, is_dir=False)
            os.replace(tmp_enc, str(vault_path))
            harden_sensitive_path(vault_path, is_dir=False)
        finally:
            if os.path.exists(tmp_enc):
                try:
                    os.unlink(tmp_enc)
                except OSError:
                    pass

        entry = {
            "session_id": sid,
            "source_path": resolved_source_label,
            "blob_path": str(vault_path),
            "sealed_at": datetime.now(timezone.utc).isoformat(),
            "sha256_plaintext": digest,
            "bytes": len(raw),
            "reason": reason,
            "vessel_root": str(root),
            "key_source": key_src.split(":")[0],
        }
        if archived_snapshot:
            entry["archived_blob_path"] = archived_snapshot
        _append_manifest(box, entry)
        index_session_to_history(
            raw,
            sid,
            root,
            sealed_at=entry["sealed_at"],
            source_hint=source_path or "",
        )
        _log(
            f"[VAULT] sealed session={sid} blob={vault_path.name} "
            f"sha256={digest[:16]}… key={entry['key_source']}"
        )
        return True
    except Exception as e:
        _log(f"[VAULT] WARN skipped: {e}")
        return False


def audit_vault(
    session_id: str,
    *,
    vessel_root: Optional[str] = None,
    to_stdout: bool = True,
) -> Optional[bytes]:
    """Operator decrypt. Tries all candidate keys (keyring + file key). Returns plaintext bytes or None."""
    try:
        sid = validate_session_id(session_id)
        root = Path(vessel_root) if vessel_root else find_vessel_root()
        box = blackbox_dir(str(root))
        vault_path = _ensure_direct_child(box / f"{sid}.enc", box)
        if not vault_path.is_file():
            _log(f"[VAULT] ERROR session {sid} not in black box ({box})")
            return None

        preferred_source: Optional[str] = None
        man = box / MANIFEST_NAME
        if man.is_file():
            for line in man.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    o = json.loads(line)
                    if o.get("session_id") == sid:
                        preferred_source = o.get("key_source")
                except Exception:
                    continue

        settings = _load_settings(root)
        cipher_bytes = vault_path.read_bytes()
        last_err: Optional[Exception] = None
        for key, _ in get_candidate_keys(
            root,
            key_path_override=settings.get("blackbox_key_path"),
            preferred_source=preferred_source,
        ):
            try:
                plain = Fernet(key).decrypt(cipher_bytes)
                if to_stdout:
                    sys.stdout.buffer.write(plain)
                    if not plain.endswith(b"\n"):
                        sys.stdout.buffer.write(b"\n")
                return plain
            except Exception as err:
                last_err = err
        _log(f"[VAULT] ERROR decrypt failed: {last_err}")
        return None
    except Exception as e:
        _log(f"[VAULT] ERROR decrypt failed: {e}")
        return None


def sync_vault_to_history(vessel_root: Optional[str] = None) -> int:
    """
    Ensure every non-hermetic .enc blob in <vessel_root>/archive/.raw_jsonl_blackbox/
    is decrypted, secret-redacted, and indexed into <os_dir>/archive/history/ and history.db.
    Also refreshes sessions whose manifest `sealed_at` is newer than `history.timestamp` (#197).
    """
    root = Path(vessel_root) if vessel_root else find_vessel_root()
    box = blackbox_dir(str(root))
    if not box.is_dir():
        return 0

    sealed_dates: Dict[str, str] = {}
    sealed_sources: Dict[str, str] = {}
    man = box / MANIFEST_NAME
    if man.is_file():
        for line in man.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                o = json.loads(line)
                sid = o.get("session_id")
                if sid:
                    if o.get("sealed_at"):
                        sealed_dates[sid] = str(o["sealed_at"])
                    if o.get("source_path"):
                        sealed_sources[sid] = str(o["source_path"])
            except Exception:
                continue

    os_dir = _resolve_os_dir(root)
    db_path = os_dir / "archive" / "history.db"
    existing_timestamps: Dict[str, str] = {}
    if db_path.is_file():
        conn = None
        try:
            conn = connect_history_db(db_path)
            existing_timestamps = {
                str(r[0]): str(r[1] or "")
                for r in conn.execute("SELECT session_id, timestamp FROM history").fetchall()
            }
        except Exception:
            existing_timestamps = {}
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    indexed = 0
    for enc_file in sorted(box.glob("*.enc")):
        sid = enc_file.stem
        try:
            sid = validate_session_id(sid)
        except ValueError:
            continue
        if sid.startswith("hermetic-"):
            continue
        target_ts = sealed_dates.get(sid) or datetime.fromtimestamp(
            enc_file.stat().st_mtime, tz=timezone.utc
        ).isoformat()
        prev_ts = existing_timestamps.get(sid)
        if prev_ts is not None and prev_ts >= target_ts:
            continue
        plain = audit_vault(sid, vessel_root=str(root), to_stdout=False)
        if plain:
            if index_session_to_history(
                plain,
                sid,
                root,
                sealed_at=target_ts,
                source_hint=sealed_sources.get(sid, ""),
            ):
                indexed += 1
    return indexed


def verify_manifest(
    session_id: str,
    *,
    vessel_root: Optional[str] = None,
    live_path: Optional[str] = None,
) -> bool:
    """Compare sealed sha256 to live file (or re-decrypt blob)."""
    try:
        sid = validate_session_id(session_id)
    except ValueError as e:
        _log(f"[VAULT] ERROR invalid session_id: {e}")
        return False
    root = Path(vessel_root) if vessel_root else find_vessel_root()
    box = blackbox_dir(str(root))
    man = box / MANIFEST_NAME
    if not man.is_file():
        _log("[VAULT] no manifest")
        return False
    entry = None
    for line in man.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            o = json.loads(line)
        except json.JSONDecodeError:
            continue
        if o.get("session_id") == sid:
            entry = o  # last wins
    if not entry:
        _log(f"[VAULT] no manifest entry for {sid}")
        return False
    expected = entry.get("sha256_plaintext")
    path = live_path or entry.get("source_path")
    if path and os.path.isfile(path):
        actual = _sha256(Path(path).read_bytes())
        ok = actual == expected
        _log(
            f"[VAULT] verify session={sid} live_match={ok} "
            f"expected={expected[:16]}… actual={actual[:16]}…"
        )
        return ok
    plain = audit_vault(sid, vessel_root=str(root), to_stdout=False)
    if plain is None:
        return False
    actual = _sha256(plain)
    ok = actual == expected
    _log(f"[VAULT] verify blob session={sid} match={ok}")
    return ok


def _resolve_reincarnate_transcripts(
    workspace: str, session_id: Optional[str]
) -> Tuple[list, Optional[str]]:
    """Resolve transcript path across AGY, Grok, OpenCode archive/raw, and Codex without cross-sealing (#197)."""
    from config_utils import find_agy_transcript, find_codex_transcript, find_grok_transcript

    sid: Optional[str] = None
    if session_id is not None:
        try:
            sid = validate_session_id(session_id)
        except ValueError as e:
            _log(f"[VAULT] ERROR invalid session_id: {e}")
            return [], None

    if sid:
        found_agy, _ = find_agy_transcript(sid)
        if found_agy:
            return [found_agy], None

        found_grok, _ = find_grok_transcript(sid)
        if found_grok:
            return [found_grok], None

    # OpenCode archive/raw session-*.json (with explicit `else:` so explicit session_id NEVER falls through!)
    raw_dirs = [
        Path(workspace) / "archive" / "raw",
        Path(workspace) / "joshua_os" / "archive" / "raw",
    ]
    for raw in raw_dirs:
        if not raw.is_dir():
            continue
        if sid:
            hits = sorted(
                raw.glob(f"*{glob.escape(sid)}*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if hits:
                return [str(hits[0])], None
        else:
            hits = sorted(raw.glob("session-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            if hits:
                return [str(hits[0])], None

    if sid:
        found_codex, _ = find_codex_transcript(sid)
        if found_codex:
            return [found_codex], None

    return [], None


def seal_for_reincarnate(
    workspace: str,
    session_id: Optional[str] = None,
    *,
    force: bool = False,
) -> bool:
    """
    Resolve raw transcript for reincarnating session and seal once.
    Used by reincarnation background pipeline only.
    """
    workspace = os.path.abspath(workspace or ".")
    try:
        paths, id_from_path = _resolve_reincarnate_transcripts(workspace, session_id)
        if not paths:
            _log("[VAULT] WARN no transcript to seal for reincarnate")
            return False
        src = paths[0]
        sid = session_id
        if not sid and id_from_path:
            try:
                sid = id_from_path(src)
            except Exception:
                sid = None
        if not sid:
            base = os.path.basename(src)
            if base in ("chat_history.jsonl", "updates.jsonl", "transcript.jsonl"):
                sid = os.path.basename(os.path.dirname(src))
            elif base.startswith("rollout-") and base.endswith(".jsonl"):
                # rollout-<ts>-<uuid>.jsonl — uuid often last 36-ish chars
                sid = base[len("rollout-") : -len(".jsonl")]
                if "-" in sid:
                    # prefer trailing uuid-looking segment
                    parts = sid.split("-")
                    if len(parts) >= 5:
                        sid = "-".join(parts[-5:])
            else:
                sid = base.replace(".jsonl", "").replace(".json", "")
        return vault_session(
            src,
            session_id=sid,
            vessel_root=workspace,
            reason="reincarnate",
            force=force,
        )
    except Exception as e:
        _log(f"[VAULT] WARN seal_for_reincarnate: {e}")
        return False


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(
            "Usage:\n"
            "  blackbox_vault.py seal <path> [--session-id ID] [--vessel ROOT] [--force]\n"
            "  blackbox_vault.py audit <session_id> [--vessel ROOT]\n"
            "  blackbox_vault.py verify <session_id> [--vessel ROOT] [--live PATH]\n"
        )
        sys.exit(1)
    cmd = sys.argv[1]
    # minimal argv parse
    def _opt(name, default=None):
        if name in sys.argv:
            i = sys.argv.index(name)
            if i + 1 < len(sys.argv):
                return sys.argv[i + 1]
        return default

    vessel = _opt("--vessel")
    force_flag = "--force" in sys.argv
    if cmd == "seal" and len(sys.argv) > 2:
        ok = vault_session(
            sys.argv[2],
            session_id=_opt("--session-id"),
            vessel_root=vessel,
            reason="reincarnate",
            force=force_flag,
        )
        sys.exit(0 if ok else 1)
    if cmd == "audit" and len(sys.argv) > 2:
        plain = audit_vault(sys.argv[2], vessel_root=vessel)
        sys.exit(0 if plain is not None else 1)
    if cmd == "verify" and len(sys.argv) > 2:
        ok = verify_manifest(
            sys.argv[2], vessel_root=vessel, live_path=_opt("--live")
        )
        sys.exit(0 if ok else 1)
    print("Unknown command")
    sys.exit(2)
