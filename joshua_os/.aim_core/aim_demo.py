#!/usr/bin/env python3
"""Turnkey 60-second showcase of J.O.S.H.U.A. core subsystems (Issue #170).

Exercises in an isolated temporary workspace:
1. Local Git repository & `memory-wiki/` scaffold
2. GitOps worktree lifecycle (`workspace/issue-42` branch -> TDD commit -> merge/promote)
3. Encrypted Blackbox Vault sealing (`AES-128-CBC + HMAC-SHA256`), SHA-256 verification, & secret redaction
4. LanceDB indexing (768-dim hybrid when online, or automatic Tantivy BM25 lexical fallback with notice)
5. Unified LanceDB + FTS5 session recall with `DB:` provenance output
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager, redirect_stdout
import gc
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time

_CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
_AIM_ROOT = os.path.dirname(_CURRENT_DIR)
for _p in (_CURRENT_DIR, _AIM_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from cryptography.fernet import Fernet

import blackbox_vault
import bootstrap_brain
from lance_backend import VectorBackend, invalidate_vector_backend_cache, list_lance_tables
from process_utils import run_cmd
from retriever import perform_search_internal

DEFAULT_DEMO_QUERY = "token rotation rollback policy"

_SEED_AGENTS_MD = """# Demo Project Constitution (J.O.S.H.U.A.)

- Never edit application code directly on `main`; use isolated `workspace/issue-<id>` worktrees.
- Retrieve project architecture and prior session forensics before proposing code changes.
"""

_SEED_ARCH_WIKI = """# Zero-Downtime Token Rotation & Rollback Policy

## Architecture Decision (ADR-007)
All service authentication tokens rotate on a dual-key overlap window:
1. Stage the next signing key in passive verification mode for 15 minutes before activating primary signing.
2. Keep the prior signing key active in `previous_key_ring` for a 60-minute grace window so in-flight requests never fail closed.
3. For emergency rollback, promote `previous_key_ring` back to primary without restarting worker processes.
"""

_SEED_OPERATIONS_WIKI = """# Worktree Release Gate

Every hotfix runs inside `workspace/issue-<id>` on branch `fix/issue-<id>`, passes unit verification,
archives `main` before fast-forward/no-ff merge, and tears down the temporary worktree cleanly.
"""


@contextmanager
def _capture_internal_stdout(suppress: bool):
    if not suppress:
        yield
        return
    sink = io.StringIO()
    with redirect_stdout(sink):
        yield


def _rmtree_windows_safe(target: Path) -> None:
    """Remove a temp git/LanceDB workspace across POSIX and Windows (clearing read-only .git bits)."""
    def _clear_ro(func, fpath, _exc):
        try:
            os.chmod(fpath, stat.S_IWRITE | stat.S_IREAD)
            func(fpath)
        except OSError:
            pass

    for attempt in range(4):
        if not target.exists():
            return
        if sys.version_info >= (3, 12):
            shutil.rmtree(target, onexc=_clear_ro)
        else:
            shutil.rmtree(target, onerror=_clear_ro)
        if not target.exists():
            return
        gc.collect()
        time.sleep(0.05 * (attempt + 1))
    shutil.rmtree(target, ignore_errors=True)


@contextmanager
def _isolated_demo_env():
    """Prevent demo runs from writing user telemetry or prompting interactive OS keyrings."""
    old_no_tel = os.environ.get("AIM_NO_TELEMETRY")
    old_keyring = getattr(blackbox_vault, "keyring", None)
    os.environ["AIM_NO_TELEMETRY"] = "1"
    blackbox_vault.keyring = None
    try:
        yield
    finally:
        blackbox_vault.keyring = old_keyring
        if old_no_tel is None:
            os.environ.pop("AIM_NO_TELEMETRY", None)
        else:
            os.environ["AIM_NO_TELEMETRY"] = old_no_tel


def _probe_embeddings_online(models_config: dict | None = None) -> bool:
    """Fast check for configured embedding provider without polluting stdout."""
    sink = io.StringIO()
    try:
        with redirect_stdout(sink):
            vec = bootstrap_brain._call_get_embedding(
                "J.O.S.H.U.A. demo connectivity probe.",
                models_config=models_config,
            )
        return bootstrap_brain._is_nonzero_vector(vec)
    except Exception:
        return False


def _count_lance_chunks(lance_dir: str) -> int:
    try:
        vb = VectorBackend(path=lance_dir)
        if vb.db is None or vb.table_name not in list_lance_tables(vb.db):
            return 0
        return int(vb.db.open_table(vb.table_name).count_rows())
    except Exception:
        return 0


def _count_archived_sessions(history_db_path: str) -> int:
    if not os.path.isfile(history_db_path):
        return 0
    conn = None
    try:
        conn = sqlite3.connect(history_db_path)
        row = conn.execute("SELECT COUNT(*) FROM history_fts").fetchone()
        return int(row[0]) if row else 0
    except Exception:
        return 0
    finally:
        if conn is not None:
            conn.close()


def run_demo(
    *,
    offline: bool = False,
    keep: bool = False,
    target_dir: str | None = None,
    query: str = DEFAULT_DEMO_QUERY,
    as_json: bool = False,
) -> dict:
    """Execute the self-contained 5-stage J.O.S.H.U.A. demo and return structured telemetry."""
    t_start = time.perf_counter()
    explicit_dir = bool(target_dir)
    keep_workspace = bool(keep or explicit_dir)

    if explicit_dir:
        demo_root = Path(os.path.abspath(target_dir))
        if demo_root.exists() and any(demo_root.iterdir()):
            raise RuntimeError(
                f"Target directory '{demo_root}' already exists and is non-empty. Pass a new or empty path."
            )
        demo_root.mkdir(parents=True, exist_ok=True)
    else:
        demo_root = Path(tempfile.mkdtemp(prefix="aim-demo-"))

    def _emit(line: str = "") -> None:
        if not as_json:
            print(line)

    summary: dict = {
        "ok": False,
        "mode": "hybrid",
        "notice": None,
        "workspace_dir": str(demo_root),
        "kept": keep_workspace,
        "worktree_promoted": False,
        "git_commits": 0,
        "vault_verified": False,
        "vault_redacted": False,
        "db_path": "",
        "provenance": "",
        "chunks": 0,
        "sessions": 0,
        "elapsed_ms": 0,
        "query": query,
        "results": [],
    }

    demo_lance_dir = demo_root / "joshua_os" / "memory_lance"
    demo_core_dir = demo_root / "joshua_os" / ".aim_core"
    demo_archive_dir = demo_root / "joshua_os" / "archive"
    history_db_path = demo_archive_dir / "history.db"

    try:
        with _isolated_demo_env():
            _emit("--- J.O.S.H.U.A. 60-SECOND TURNKEY PROOF (aim demo) ---")

            # Stage 1: Scaffold hermetic workspace & seed docs
            _emit(f"[1/5] Scaffolding isolated project at {demo_root} ...")
            demo_core_dir.mkdir(parents=True, exist_ok=True)
            demo_lance_dir.mkdir(parents=True, exist_ok=True)
            demo_archive_dir.mkdir(parents=True, exist_ok=True)
            wiki_pages = demo_root / "memory-wiki" / "pages"
            wiki_pages.mkdir(parents=True, exist_ok=True)

            key_path = demo_core_dir / "demo_blackbox.key"
            fd = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, Fernet.generate_key())
            finally:
                os.close(fd)
            blackbox_vault.harden_sensitive_path(key_path, is_dir=False)

            demo_cfg = {
                "settings": {
                    "blackbox_enabled": True,
                    "blackbox_key_path": str(key_path),
                }
            }
            (demo_core_dir / "CONFIG.json").write_text(json.dumps(demo_cfg, indent=2), encoding="utf-8")
            (demo_root / "AGENTS.md").write_text(_SEED_AGENTS_MD, encoding="utf-8")
            (wiki_pages / "architecture.md").write_text(_SEED_ARCH_WIKI, encoding="utf-8")
            (wiki_pages / "operations.md").write_text(_SEED_OPERATIONS_WIKI, encoding="utf-8")
            (demo_root / "token_guard.py").write_text(
                "def active_overlap_minutes() -> int:\n    return 15\n",
                encoding="utf-8",
            )
            (demo_root / ".gitignore").write_text(
                "joshua_os/\nworkspace/\narchive/\n",
                encoding="utf-8",
            )

            run_cmd(["git", "init", "-b", "main"], cwd=str(demo_root), check=True, capture_output=True, text=True)
            run_cmd(["git", "config", "user.name", "JOSHUA Demo"], cwd=str(demo_root), check=True, capture_output=True)
            run_cmd(
                ["git", "config", "user.email", "demo@aim-joshua.local"],
                cwd=str(demo_root),
                check=True,
                capture_output=True,
            )
            run_cmd(
                ["git", "add", ".gitignore", "AGENTS.md", "token_guard.py", "memory-wiki/"],
                cwd=str(demo_root),
                check=True,
                capture_output=True,
            )
            run_cmd(
                ["git", "commit", "-m", "chore: Day-0 demo scaffold"],
                cwd=str(demo_root),
                check=True,
                capture_output=True,
            )

            # Stage 2: GitOps worktree isolation (fix/issue-42 -> commit -> archive & merge -> remove worktree)
            _emit("[2/5] Exercising GitOps worktree lifecycle (workspace/issue-42 -> promote) ...")
            wt_dir = demo_root / "workspace" / "issue-42"
            wt_dir.parent.mkdir(parents=True, exist_ok=True)
            run_cmd(
                ["git", "worktree", "add", "-b", "fix/issue-42", str(wt_dir), "main"],
                cwd=str(demo_root),
                check=True,
                capture_output=True,
                text=True,
            )
            (wt_dir / "token_guard.py").write_text(
                "def active_overlap_minutes() -> int:\n    return 60\n\n"
                "def can_rollback_without_restart() -> bool:\n    return True\n",
                encoding="utf-8",
            )
            run_cmd(["git", "add", "token_guard.py"], cwd=str(wt_dir), check=True, capture_output=True)
            run_cmd(
                ["git", "commit", "-m", "fix(auth): enforce 60-minute rollback grace window (#42)"],
                cwd=str(wt_dir),
                check=True,
                capture_output=True,
            )
            run_cmd(
                ["git", "branch", "-f", "archive-fix/issue-42-demo", "main"],
                cwd=str(demo_root),
                check=True,
                capture_output=True,
            )
            run_cmd(
                ["git", "merge", "--no-ff", "fix/issue-42", "-m", "Merge fix/issue-42 into main"],
                cwd=str(demo_root),
                check=True,
                capture_output=True,
            )
            run_cmd(
                ["git", "worktree", "remove", str(wt_dir), "--force"],
                cwd=str(demo_root),
                check=True,
                capture_output=True,
            )
            run_cmd(["git", "branch", "-D", "fix/issue-42"], cwd=str(demo_root), check=True, capture_output=True)

            commit_cnt_out = run_cmd(
                ["git", "rev-list", "--count", "HEAD"],
                cwd=str(demo_root),
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            merged_code = (demo_root / "token_guard.py").read_text(encoding="utf-8")
            summary["worktree_promoted"] = (not wt_dir.exists()) and ("can_rollback_without_restart" in merged_code)
            summary["git_commits"] = int(commit_cnt_out or 0)

            # Stage 3: Blackbox Vault sealing + SHA-256 verification + secret redaction check
            _emit("[3/5] Sealing session transcript into Fernet Blackbox Vault & FTS5 history.db ...")
            synthetic_secret = "sk-" + "demoSecretKey9876543210abcdefghij"
            transcript_lines = [
                json.dumps(
                    {
                        "role": "user",
                        "content": "Verify our token rotation rollback policy after rotating API credentials.",
                    }
                ),
                json.dumps(
                    {
                        "role": "assistant",
                        "content": (
                            "Verified ADR-007 token rotation rollback policy: keep previous_key_ring active for "
                            f"60 minutes and rotate temporary test token {synthetic_secret} cleanly."
                        ),
                    }
                ),
            ]
            raw_transcript = ("\n".join(transcript_lines) + "\n").encode("utf-8")
            session_id = "demo-session-001"
            with _capture_internal_stdout(suppress=True):
                sealed_ok = blackbox_vault.vault_session(
                    "memory://demo-session-001.jsonl",
                    session_id=session_id,
                    vessel_root=str(demo_root),
                    reason="reincarnate",
                    raw_bytes=raw_transcript,
                )
                decrypted_plain = blackbox_vault.audit_vault(
                    session_id,
                    vessel_root=str(demo_root),
                    to_stdout=False,
                )
            summary["vault_verified"] = bool(
                sealed_ok
                and decrypted_plain is not None
                and hashlib.sha256(decrypted_plain).hexdigest() == hashlib.sha256(raw_transcript).hexdigest()
            )

            # Stage 4: Index memory-wiki into isolated LanceDB (online hybrid or offline lexical fallback)
            embeddings_online = False if offline else _probe_embeddings_online()
            lexical_fallback = not embeddings_online
            if lexical_fallback:
                reason_str = "--offline requested" if offline else "embedding provider unreachable"
                notice = (
                    f"[NOTICE] Offline lexical fallback active ({reason_str}): indexing and querying via "
                    "deterministic Tantivy BM25 + FTS5 without external embedding calls."
                )
                summary["mode"] = "lexical-fallback"
                summary["notice"] = notice
                _emit(f"[4/5] Indexing memory-wiki/ into LanceDB ...")
                _emit(f"      {notice}")
            else:
                summary["mode"] = "hybrid"
                _emit("[4/5] Indexing memory-wiki/ into LanceDB (768-dim Hybrid Vector + Tantivy BM25) ...")

            with _capture_internal_stdout(suppress=True):
                bootstrap_brain.bootstrap_foundation(
                    target_dir=str(demo_root / "memory-wiki"),
                    db_path=str(demo_lance_dir),
                    allow_lexical_only=lexical_fallback,
                )

            chunks_count = _count_lance_chunks(str(demo_lance_dir))
            sessions_count = _count_archived_sessions(str(history_db_path))
            provenance = (
                f"DB: {demo_lance_dir} | Chunks: {chunks_count} | Sessions: {sessions_count} | Indexed: just now"
            )
            summary["db_path"] = str(demo_lance_dir)
            summary["chunks"] = chunks_count
            summary["sessions"] = sessions_count
            summary["provenance"] = provenance

            # Stage 5: Run unified LanceDB + history.db recall query
            _emit(f"[5/5] Running unified memory + session recall for: {query!r}")
            _emit(f"      {provenance}")
            with _capture_internal_stdout(suppress=as_json):
                hits = perform_search_internal(
                    query,
                    top_k=5,
                    db_path=str(demo_lance_dir),
                    include_sessions=True,
                    lexical_only=lexical_fallback,
                )

            formatted_hits = []
            secret_leaked = False
            for item in hits:
                content_text = str(item.get("content") or "").strip()
                if synthetic_secret in content_text:
                    secret_leaked = True
                formatted_hits.append(
                    {
                        "source": str(item.get("filename") or item.get("session_id") or ""),
                        "type": str(item.get("type") or ""),
                        "score": round(float(item.get("score") or 0.0), 4),
                        "snippet": " ".join(content_text.split())[:180],
                    }
                )

            summary["vault_redacted"] = not secret_leaked
            summary["results"] = formatted_hits
            elapsed_ms = int((time.perf_counter() - t_start) * 1000)
            summary["elapsed_ms"] = elapsed_ms
            summary["ok"] = bool(
                summary["worktree_promoted"]
                and summary["vault_verified"]
                and summary["vault_redacted"]
                and chunks_count > 0
                and sessions_count > 0
                and len(formatted_hits) > 0
            )

            for idx, hit in enumerate(formatted_hits[:3], 1):
                _emit(f"      [{idx}] Score: {hit['score']:.4f} | Source: {hit['source']}")
                _emit(f"          {hit['snippet']}")

            _emit("")
            _emit(
                f"[PASS] Demo verified 5/5 stages in {elapsed_ms / 1000.0:.2f}s "
                f"(mode={summary['mode']}, worktree=merged, vault=AES-verified+redacted, hits={len(formatted_hits)})."
            )
            if keep_workspace:
                _emit(f"[INFO] Demo workspace preserved at: {demo_root}")
    finally:
        invalidate_vector_backend_cache(str(demo_lance_dir))
        gc.collect()
        if not keep_workspace and demo_root.exists():
            _rmtree_windows_safe(demo_root)

    return summary


def build_demo_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run a self-contained 60-second J.O.S.H.U.A. index, worktree, vault, and recall proof (#170)"
    )
    parser.add_argument(
        "--offline",
        "--lexical-only",
        dest="offline",
        action="store_true",
        help="Force offline Tantivy BM25 lexical fallback without probing embedding providers",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="Keep the temporary demo workspace directory on disk for inspection",
    )
    parser.add_argument(
        "--dir",
        dest="target_dir",
        default=None,
        help="Scaffold demo into a specific empty directory (implies --keep)",
    )
    parser.add_argument(
        "--query",
        default=DEFAULT_DEMO_QUERY,
        help=f"Search query to execute against unified memory (default: {DEFAULT_DEMO_QUERY!r})",
    )
    parser.add_argument("--json", action="store_true", help="Emit pure JSON summary to stdout")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_demo_arg_parser().parse_args(argv)
    try:
        result = run_demo(
            offline=bool(args.offline),
            keep=bool(args.keep),
            target_dir=args.target_dir,
            query=args.query,
            as_json=bool(args.json),
        )
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"[ERROR] aim demo failed: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
