from __future__ import annotations

import json
import os
import re
import sqlite3
import urllib.parse
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from handoff.models import TranscriptRef, Turn

_VALID_SID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _uri_or_path_to_norm(raw: str) -> str:
    if not raw:
        return ""
    val = raw.strip()
    if val.startswith("file://"):
        parsed = urllib.parse.urlparse(val)
        path = urllib.parse.unquote(parsed.path or "")
        if parsed.netloc and parsed.netloc.lower() != "localhost":
            path = f"//{parsed.netloc}{path}"
        if re.match(r"^/[A-Za-z]:(/|$)", path):
            path = path[1:]
        val = path
    try:
        return os.path.normcase(os.path.abspath(str(Path(val).resolve()))).rstrip("/\\")
    except OSError:
        return os.path.normcase(os.path.abspath(val)).rstrip("/\\")


def _workspace_matches(candidate_uri_or_path: str, target_cwd: Path) -> bool:
    cand_norm = _uri_or_path_to_norm(candidate_uri_or_path)
    if not cand_norm:
        return False
    target_norm = _uri_or_path_to_norm(str(target_cwd))
    if not target_norm:
        return False
    if cand_norm == target_norm:
        return True
    wt_prefix = os.path.join(target_norm, "workspace") + os.sep
    return cand_norm.startswith(wt_prefix)


def _load_summary_workspaces(brain_root: Path) -> Dict[str, List[str]]:
    """Read `conversation_id -> workspace_uris` map from `<agy_root>/conversation_summaries.db` (#198)."""
    summary_db = brain_root.parent / "conversation_summaries.db"
    mapping: Dict[str, List[str]] = {}
    if not summary_db.is_file():
        return mapping
    conn = None
    try:
        conn = sqlite3.connect(f"file:{summary_db}?mode=ro", uri=True, timeout=3.0)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(conversation_summaries)").fetchall()}
        if "conversation_id" not in cols or "workspace_uris" not in cols:
            return mapping
        for cid, raw_uris in conn.execute(
            "SELECT conversation_id, workspace_uris FROM conversation_summaries"
        ).fetchall():
            if not cid or not raw_uris:
                continue
            try:
                parsed = json.loads(raw_uris)
                if isinstance(parsed, list):
                    uris = [str(u).strip() for u in parsed if str(u).strip()]
                    if uris:
                        mapping[str(cid)] = uris
            except Exception:
                continue
    except Exception:
        return mapping
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return mapping


_TRANSCRIPT_CWD_PATTERNS = (
    re.compile(r"Command Working Directory:\s*(.+)"),
    re.compile(r"RULE\[(.+?)[/\\]AGENTS\.md\]"),
    re.compile(r'"cwd"\s*:\s*"([^"]+)"'),
    re.compile(r'"workspace"\s*:\s*"([^"]+)"'),
)


def _extract_transcript_workspaces(session_dir: Path, transcript_path: Path) -> List[str]:
    """Fallback workspace discovery from `<session_dir>/meta.json` or leading transcript header lines (#198)."""
    found: List[str] = []
    meta_file = session_dir / "meta.json"
    if meta_file.is_file():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            if isinstance(meta, dict):
                for key in ("cwd", "workspace", "project_root"):
                    val = meta.get(key)
                    if isinstance(val, str) and val.strip():
                        found.append(val.strip())
                ws_list = meta.get("workspaces") or meta.get("workspace_uris")
                if isinstance(ws_list, list):
                    found.extend(str(u).strip() for u in ws_list if str(u).strip())
        except Exception:
            pass
    if found:
        return found

    try:
        with transcript_path.open("r", encoding="utf-8", errors="replace") as fh:
            for _ in range(40):
                line = fh.readline(65536)
                if not line:
                    break
                for pat in _TRANSCRIPT_CWD_PATTERNS:
                    for match in pat.findall(line):
                        cleaned = match.strip()
                        if cleaned:
                            found.append(cleaned)
                if "Active Workspaces:" in line:
                    after = line.split("Active Workspaces:", 1)[1]
                    for m in re.findall(r"(?:\\n|\n)\s*-\s*([^\n\\<\"]+)", after):
                        if m.strip():
                            found.append(m.strip())
                if found:
                    break
    except OSError:
        pass
    return found


class AgyAdapter:
    name = "agy"

    def __init__(self, brain_root: Optional[Path] = None):
        if brain_root is not None:
            resolved = Path(brain_root)
            self.brain_roots = [resolved]
            self.brain_root = resolved
        else:
            home = Path(os.path.expanduser("~"))
            self.brain_roots = [
                home / ".gemini" / "antigravity" / "brain",
                home / ".gemini" / "antigravity-cli" / "brain",
            ]
            self.brain_root = next((p for p in self.brain_roots if p.is_dir()), self.brain_roots[0])

    def _session_belongs_to_cwd(
        self,
        root: Path,
        sid: str,
        transcript_path: Path,
        cwd: Path,
        summary_map: Dict[str, List[str]],
    ) -> bool:
        uris = summary_map.get(sid)
        if uris:
            return any(_workspace_matches(u, cwd) for u in uris)
        discovered = _extract_transcript_workspaces(root / sid, transcript_path)
        if discovered:
            return any(_workspace_matches(u, cwd) for u in discovered)
        return False

    def resolve(self, session_id: Optional[str], cwd: Path) -> TranscriptRef:
        if session_id:
            cleaned = session_id.strip()
            if not _VALID_SID_RE.match(cleaned) or ".." in cleaned:
                raise ValueError(f"Invalid AGY session_id: {session_id!r}")
            for root in self.brain_roots:
                path = root / cleaned / ".system_generated" / "logs" / "transcript.jsonl"
                if path.is_file():
                    return TranscriptRef(
                        session_id=cleaned,
                        path=path,
                        host=self.name,
                        cwd=str(cwd.resolve()),
                    )
            searched = ", ".join(str(r) for r in self.brain_roots)
            raise FileNotFoundError(
                f"AGY session not found: {cleaned} under [{searched}]"
            )

        # Unspecified session_id: strictly scope to sessions belonging to `cwd` (#198)
        scoped = self.list_sessions(cwd=cwd)
        if not scoped:
            existing_roots = [str(r) for r in self.brain_roots if r.is_dir()]
            raise FileNotFoundError(
                f"No AGY session matching workspace '{cwd.resolve()}' found under [{', '.join(existing_roots)}]"
            )
        return scoped[0]

    def iter_turns(self, ref: TranscriptRef) -> Iterable[Turn]:
        with ref.path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                
                source = msg.get("source")
                msg_type = msg.get("type")
                
                if source == "USER_EXPLICIT" and msg_type == "USER_INPUT":
                    text = msg.get("content", "")
                    if text and text.strip():
                        yield Turn(
                            role="user",
                            text=text.strip(),
                            timestamp=msg.get("created_at", ""),
                        )
                elif source == "MODEL" and msg_type == "PLANNER_RESPONSE":
                    text = msg.get("content", "")
                    if text and text.strip():
                        yield Turn(
                            role="assistant",
                            text=text.strip(),
                            timestamp=msg.get("created_at", ""),
                        )

    def list_sessions(
        self, cwd: Optional[Path] = None, since_mtime: float = 0.0
    ) -> List[TranscriptRef]:
        target_cwd = Path(cwd).resolve() if cwd is not None else None
        out: List[TranscriptRef] = []
        seen_sids: set[str] = set()
        for root in self.brain_roots:
            if not root.is_dir():
                continue
            summary_map = _load_summary_workspaces(root) if target_cwd is not None else {}
            for updates in root.glob("*/.system_generated/logs/transcript.jsonl"):
                try:
                    mtime = updates.stat().st_mtime
                except OSError:
                    continue
                if mtime < since_mtime:
                    continue

                sid = updates.parent.parent.parent.name
                if sid in seen_sids or not _VALID_SID_RE.match(sid):
                    continue
                if target_cwd is not None and not self._session_belongs_to_cwd(
                    root, sid, updates, target_cwd, summary_map
                ):
                    continue
                seen_sids.add(sid)
                out.append(
                    TranscriptRef(
                        session_id=sid,
                        path=updates,
                        host=self.name,
                        cwd=str(target_cwd) if target_cwd else None,
                    )
                )

        out.sort(key=lambda r: r.path.stat().st_mtime, reverse=True)
        return out
