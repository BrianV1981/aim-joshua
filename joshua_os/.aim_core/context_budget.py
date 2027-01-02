#!/usr/bin/env python3
"""
Deterministic Zero-LLM Prompt & Handoff Context-Budget Governance (#214).

Enforces predictable byte/token ceilings across always-loaded prompt files and Turn-1
handoff relays in both Autopilot Vessel Mode (`--mode vessel`) and Developer workspaces:
  1. Verbatim-First Snapshot Safety: Never trims a single byte without first saving an
     immutable SHA-256-manifested snapshot (`<seat>/data/handoff_archives/` in Vessel
     seats; `<project>/joshua_os/archive/handoff_snapshots/` in Developer workspaces).
  2. Automatic Vessel Seat Caps: Bounds `HANDOFF.md` (`<= 12 KB`), `profile.md` (`<= 4 KB`),
     and rotates `memory-wiki/log.md` (`<= 50` entries / `<= 16 KB`) into `log_archive.md`.
  3. Developer `0-9` Rolling-Window Compactor (`./aim compact-handoff`): Condenses retired
     `§0. COMPLETED WORK` table rows while keeping recent active sprints, era pointers,
     and Sections `§1` through `§9` (`§5` Critical Traps) intact.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from blackbox_vault import harden_sensitive_path

DEFAULT_VESSEL_MAX_HANDOFF_BYTES = 12_288
DEFAULT_VESSEL_MAX_PROFILE_BYTES = 4_096
DEFAULT_VESSEL_MAX_AGENTS_BYTES = 6_144
DEFAULT_VESSEL_MAX_VESSEL_CARD_BYTES = 4_096
DEFAULT_VESSEL_MAX_WIKI_LOG_BYTES = 16_384
DEFAULT_VESSEL_MAX_WIKI_LOG_ENTRIES = 50

DEFAULT_DEV_MAX_HANDOFF_BYTES = 16_384
DEFAULT_DEV_MAX_AGENTS_BYTES = 16_384


def _utc_stamp_compact() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def utf8_len(text: str) -> int:
    return len((text or "").encode("utf-8"))


def truncate_on_boundary(text: str, max_bytes: int, suffix: str = "") -> str:
    """Truncate `text` cleanly on a line or word boundary so UTF-8 bytes never exceed `max_bytes`."""
    raw = (text or "").replace("\r\n", "\n")
    if max_bytes <= 0:
        return ""
    if utf8_len(raw) <= max_bytes:
        return raw

    suf = suffix or ""
    suf_bytes = utf8_len(suf)
    if suf_bytes >= max_bytes:
        encoded = raw.encode("utf-8")[:max_bytes]
        return encoded.decode("utf-8", errors="ignore")

    budget = max_bytes - suf_bytes
    encoded = raw.encode("utf-8")[:budget]
    clipped = encoded.decode("utf-8", errors="ignore")

    last_nl = clipped.rfind("\n")
    if last_nl >= int(len(clipped) * 0.55):
        clipped = clipped[:last_nl].rstrip()
    else:
        last_sp = clipped.rfind(" ")
        if last_sp >= int(len(clipped) * 0.6):
            clipped = clipped[:last_sp].rstrip()
        else:
            clipped = clipped.rstrip()

    return f"{clipped}{suf}"


def _atomic_write_utf8(
    dest: Path,
    content: str,
    *,
    preserve_group_acl: Optional[bool] = None,
    harden: bool = True,
) -> Path:
    if dest.is_symlink():
        raise PermissionError(f"Refusing to write through symlink: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_raw = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        if harden:
            harden_sensitive_path(tmp_raw, is_dir=False, preserve_group_acl=preserve_group_acl)
        os.replace(tmp_raw, str(dest))
        if harden:
            harden_sensitive_path(dest, is_dir=False, preserve_group_acl=preserve_group_acl)
    finally:
        if os.path.exists(tmp_raw):
            try:
                os.unlink(tmp_raw)
            except OSError:
                pass
    return dest


def detect_workspace_mode(workspace_dir: Path | str) -> str:
    root = Path(workspace_dir)
    if (root / "config" / "vessel.json").is_file():
        return "vessel"
    cfg_path = root / "joshua_os" / ".aim_core" / "CONFIG.json"
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            mode = str(data.get("mode") or data.get("settings", {}).get("mode") or "").strip().lower()
            if mode == "vessel":
                return "vessel"
        except Exception:
            pass
    return "developer"


def default_snapshot_dir(workspace_dir: Path | str, *, mode: Optional[str] = None) -> Path:
    root = Path(workspace_dir).resolve()
    resolved_mode = mode or detect_workspace_mode(root)
    if resolved_mode == "vessel":
        return root / "data" / "handoff_archives"
    if (root / "joshua_os").is_dir():
        return root / "joshua_os" / "archive" / "handoff_snapshots"
    return root / "archive" / "handoff_snapshots"


def vault_verbatim_snapshot(
    file_path: Path | str,
    *,
    snapshot_dir: Path | str,
    label: str = "HANDOFF",
    preserve_group_acl: Optional[bool] = None,
) -> Dict[str, Any]:
    """Save a byte-for-byte immutable snapshot of `file_path` and record its SHA-256 in `manifest.jsonl`."""
    src = Path(file_path)
    if src.is_symlink():
        raise PermissionError(f"Symlink rejected for context snapshot: {src}")
    if not src.is_file():
        raise FileNotFoundError(f"Snapshot source not found: {src}")

    snap_root = Path(snapshot_dir)
    if snap_root.is_symlink():
        raise PermissionError(f"Symlink rejected on snapshot directory: {snap_root}")
    snap_root.mkdir(parents=True, exist_ok=True)
    harden_sensitive_path(snap_root, is_dir=True, preserve_group_acl=preserve_group_acl)

    raw_bytes = src.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()
    safe_label = re.sub(r"[^A-Za-z0-9._-]+", "_", label.strip() or "SNAPSHOT")
    stamp = _utc_stamp_compact()
    snap_name = f"{safe_label}_{stamp}_{digest[:12]}.md"
    snap_path = snap_root / snap_name
    if snap_path.is_symlink():
        raise PermissionError(f"Symlink rejected on snapshot target: {snap_path}")

    fd, tmp_raw = tempfile.mkstemp(prefix=f".{snap_name}.", suffix=".tmp", dir=str(snap_root))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw_bytes)
        harden_sensitive_path(tmp_raw, is_dir=False, preserve_group_acl=preserve_group_acl)
        os.replace(tmp_raw, str(snap_path))
        harden_sensitive_path(snap_path, is_dir=False, preserve_group_acl=preserve_group_acl)
    finally:
        if os.path.exists(tmp_raw):
            try:
                os.unlink(tmp_raw)
            except OSError:
                pass

    manifest_path = snap_root / "manifest.jsonl"
    if manifest_path.is_symlink():
        raise PermissionError(f"Symlink rejected on snapshot manifest: {manifest_path}")
    entry = {
        "timestamp_utc": _utc_now_iso(),
        "source": src.name,
        "snapshot": snap_name,
        "bytes": len(raw_bytes),
        "sha256": digest,
    }
    existing_manifest = manifest_path.read_text(encoding="utf-8", errors="ignore") if manifest_path.is_file() else ""
    _atomic_write_utf8(
        manifest_path,
        existing_manifest + json.dumps(entry) + "\n",
        preserve_group_acl=preserve_group_acl,
        harden=True,
    )
    return {
        "snapshot_path": str(snap_path),
        "sha256": digest,
        "bytes": len(raw_bytes),
    }


def _load_workspace_budget_limits(workspace_dir: Path, mode: str) -> Dict[str, int]:
    if mode == "vessel":
        limits = {
            "AGENTS.md": DEFAULT_VESSEL_MAX_AGENTS_BYTES,
            "VESSEL.md": DEFAULT_VESSEL_MAX_VESSEL_CARD_BYTES,
            "profile.md": DEFAULT_VESSEL_MAX_PROFILE_BYTES,
            "HANDOFF.md": DEFAULT_VESSEL_MAX_HANDOFF_BYTES,
            "memory-wiki/log.md": DEFAULT_VESSEL_MAX_WIKI_LOG_BYTES,
        }
        vcfg = workspace_dir / "config" / "vessel.json"
        if vcfg.is_file() and not vcfg.is_symlink():
            try:
                data = json.loads(vcfg.read_text(encoding="utf-8"))
                if "max_handoff_bytes" in data:
                    limits["HANDOFF.md"] = max(2_048, int(data["max_handoff_bytes"]))
                if "max_profile_bytes" in data:
                    limits["profile.md"] = max(1_024, int(data["max_profile_bytes"]))
            except Exception:
                pass
        if os.environ.get("AIM_VESSEL_MAX_HANDOFF_BYTES"):
            try:
                limits["HANDOFF.md"] = max(2_048, int(os.environ["AIM_VESSEL_MAX_HANDOFF_BYTES"]))
            except ValueError:
                pass
        if os.environ.get("AIM_VESSEL_MAX_PROFILE_BYTES"):
            try:
                limits["profile.md"] = max(1_024, int(os.environ["AIM_VESSEL_MAX_PROFILE_BYTES"]))
            except ValueError:
                pass
        return limits

    limits = {
        "AGENTS.md": DEFAULT_DEV_MAX_AGENTS_BYTES,
        "HANDOFF.md": DEFAULT_DEV_MAX_HANDOFF_BYTES,
    }
    cfg_path = workspace_dir / "joshua_os" / ".aim_core" / "CONFIG.json"
    if cfg_path.is_file() and not cfg_path.is_symlink():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            settings = (data.get("settings") or {}) if isinstance(data, dict) else {}
            if "handoff_warn_bytes" in settings:
                limits["HANDOFF.md"] = max(4_096, int(settings["handoff_warn_bytes"]))
            if "agents_warn_bytes" in settings:
                limits["AGENTS.md"] = max(4_096, int(settings["agents_warn_bytes"]))
        except Exception:
            pass
    if os.environ.get("AIM_MAX_HANDOFF_BYTES"):
        try:
            limits["HANDOFF.md"] = max(4_096, int(os.environ["AIM_MAX_HANDOFF_BYTES"]))
        except ValueError:
            pass
    return limits


def inspect_context_budgets(
    workspace_dir: Path | str,
    *,
    mode: Optional[str] = None,
    max_handoff_bytes: Optional[int] = None,
) -> Dict[str, Any]:
    """Measure prompt/handoff file sizes against deterministic mode budgets."""
    root = Path(workspace_dir).resolve()
    resolved_mode = mode or detect_workspace_mode(root)
    limits = _load_workspace_budget_limits(root, resolved_mode)
    if max_handoff_bytes is not None:
        limits["HANDOFF.md"] = max(2_048, int(max_handoff_bytes))

    files_report: Dict[str, Dict[str, Any]] = {}
    over_budget: List[str] = []
    total_bytes = 0
    total_tokens = 0

    for rel_key, limit_bytes in limits.items():
        fpath = root / rel_key
        if fpath.is_symlink():
            files_report[rel_key] = {
                "exists": True,
                "symlink_rejected": True,
                "bytes": 0,
                "lines": 0,
                "tokens_est": 0,
                "limit_bytes": limit_bytes,
                "over_budget": True,
            }
            over_budget.append(rel_key)
            continue
        if not fpath.is_file():
            files_report[rel_key] = {
                "exists": False,
                "bytes": 0,
                "lines": 0,
                "tokens_est": 0,
                "limit_bytes": limit_bytes,
                "over_budget": False,
            }
            continue
        disk_bytes = fpath.stat().st_size
        raw = fpath.read_text(encoding="utf-8", errors="ignore")
        l_cnt = len(raw.splitlines())
        t_est = estimate_tokens(raw)
        is_over = disk_bytes > limit_bytes
        if is_over:
            over_budget.append(rel_key)
        if rel_key != "memory-wiki/log.md":
            total_bytes += disk_bytes
            total_tokens += t_est
        files_report[rel_key] = {
            "exists": True,
            "bytes": disk_bytes,
            "lines": l_cnt,
            "tokens_est": t_est,
            "limit_bytes": limit_bytes,
            "over_budget": is_over,
        }

    return {
        "workspace_dir": str(root),
        "mode": resolved_mode,
        "within_budget": len(over_budget) == 0,
        "over_budget_files": over_budget,
        "total_prompt_bytes": total_bytes,
        "total_prompt_tokens": total_tokens,
        "files": files_report,
    }


def rotate_wiki_log_markdown(
    log_text: str,
    existing_archive_text: str = "",
    *,
    max_entries: int = DEFAULT_VESSEL_MAX_WIKI_LOG_ENTRIES,
    max_bytes: int = DEFAULT_VESSEL_MAX_WIKI_LOG_BYTES,
) -> Tuple[str, Optional[str]]:
    """
    Keep the newest `max_entries` fitting within `max_bytes` in `memory-wiki/log.md` and
    return `(active_log_md, updated_archive_md_or_None)` so zero log entries are ever lost.
    """
    cap_entries = max(1, int(max_entries))
    cap_bytes = max(1_024, int(max_bytes))

    lines = (log_text or "").splitlines()
    header_lines: List[str] = []
    entries: List[str] = []
    cur_buf: List[str] = []

    for ln in lines:
        is_entry_start = ln.startswith("- **") or ln.startswith("## [")
        if is_entry_start:
            if cur_buf:
                entries.append("\n".join(cur_buf).rstrip())
            cur_buf = [ln]
        else:
            if cur_buf:
                cur_buf.append(ln)
            else:
                header_lines.append(ln)
    if cur_buf:
        entries.append("\n".join(cur_buf).rstrip())

    header = "\n".join(header_lines).strip() or "# Memory Wiki Consolidation Log"
    header_block = f"{header}\n\n"

    # Notice: Vessel log entries are appended chronologically at the bottom (`- **timestamp...`),
    # whereas Developer wiki logs prepend `## [YYYY-MM-DD]` blocks at the top. Detect order by marker!
    prepended_style = bool(entries and entries[0].startswith("## ["))

    if len(entries) <= cap_entries and utf8_len(log_text or "") <= cap_bytes:
        return log_text, None

    if prepended_style:
        # Newest entries are at index 0..k
        kept: List[str] = []
        rotated: List[str] = []
        running = utf8_len(header_block)
        for ent in entries:
            ent_cost = utf8_len(ent) + 2
            if len(kept) < cap_entries and (not kept or running + ent_cost <= cap_bytes):
                kept.append(ent)
                running += ent_cost
            else:
                rotated.append(ent)
        if not rotated:
            return log_text, None
        new_active = header_block + "\n\n".join(kept).rstrip() + "\n"
        arch_hdr = (existing_archive_text or "").strip() or "# Memory Wiki Historical Log Archive"
        new_archive = f"{arch_hdr}\n\n" + "\n\n".join(rotated).rstrip() + "\n"
        return new_active, new_archive

    # Appended bullet style (`- **UTC — pages/...`): newest entries are at the END!
    kept_rev: List[str] = []
    running = utf8_len(header_block)
    for ent in reversed(entries):
        ent_cost = utf8_len(ent) + 1
        if len(kept_rev) < cap_entries and (not kept_rev or running + ent_cost <= cap_bytes):
            kept_rev.append(ent)
            running += ent_cost
        else:
            break
    kept_chron = list(reversed(kept_rev))
    rotated_count = len(entries) - len(kept_chron)
    if rotated_count <= 0:
        return log_text, None

    rotated_chron = entries[:rotated_count]
    new_active = header_block + "\n".join(kept_chron).rstrip() + "\n"
    base_arch = (existing_archive_text or "").rstrip()
    if not base_arch:
        base_arch = "# Memory Wiki Historical Log Archive\n"
    new_archive = base_arch + "\n" + "\n".join(rotated_chron).rstrip() + "\n"
    return new_active, new_archive


def render_bounded_vessel_handoff(
    *,
    header_md: str,
    active_objectives: str,
    key_facts: str,
    insights_and_traps: str,
    next_steps: str,
    verbatim_last_reply: str = "",
    max_bytes: int = DEFAULT_VESSEL_MAX_HANDOFF_BYTES,
) -> str:
    """Render a Vessel Baton-Relay `HANDOFF.md` guaranteed to stay within `max_bytes`."""
    cap = max(2_048, int(max_bytes))
    trunc_note = "\n- *(... trimmed to fit seat handoff budget; full history in `conversations.db` FTS5 ...)*"

    sections: List[Tuple[str, str, float]] = [
        ("## Active Objectives", (active_objectives or "").strip() or "- None recorded.", 0.24),
        ("## Key Facts & Entities", (key_facts or "").strip() or "- None recorded.", 0.24),
        ("## Insights & Guardrails", (insights_and_traps or "").strip() or "- None recorded.", 0.20),
        ("## Pending Next Steps", (next_steps or "").strip() or "- Ready for next operator request.", 0.16),
    ]
    clean_reply = (verbatim_last_reply or "").strip()
    if clean_reply:
        sections.append(("## Prior Generation Final Reply (Verbatim Carry-Over)", clean_reply, 0.16))

    def _assemble(bodies: List[Tuple[str, str]]) -> str:
        chunks = [header_md.rstrip()]
        for title, body in bodies:
            chunks.append(f"{title}\n{body.strip()}")
        return "\n\n".join(chunks).rstrip() + "\n"

    initial = _assemble([(t, b) for t, b, _w in sections])
    if utf8_len(initial) <= cap:
        return initial

    scaffold_overhead = utf8_len(header_md) + sum(utf8_len(t) + 8 for t, _b, _w in sections) + 64
    avail = max(512, cap - scaffold_overhead)
    total_w = sum(w for _t, _b, w in sections)

    bounded_pairs: List[Tuple[str, str]] = []
    for title, body, weight in sections:
        sec_budget = max(160, int(avail * (weight / total_w)))
        bounded_body = truncate_on_boundary(body, sec_budget, suffix=trunc_note)
        bounded_pairs.append((title, bounded_body))

    rendered = _assemble(bounded_pairs)
    if utf8_len(rendered) > cap:
        rendered = truncate_on_boundary(rendered, cap - 2, suffix="\n") + "\n"
    return rendered


_TOP_SECTION_RE = re.compile(r"^##\s+(\d+)\.\s+.*$", re.MULTILINE)


def _compact_table_cell(cell: str, max_chars: int) -> str:
    clean = cell.strip()
    if len(clean) <= max_chars:
        return clean
    clipped = clean[: max(40, max_chars - 18)].rsplit(" ", 1)[0].rstrip(" ,;:")
    return f"{clipped} *(... archived)*"


def compact_handoff_markdown(
    text: str,
    *,
    keep_recent_rows: int = 4,
    max_bytes: int = DEFAULT_DEV_MAX_HANDOFF_BYTES,
    snapshot_note: str = "",
) -> Tuple[str, Dict[str, Any]]:
    """
    Deterministically compact `HANDOFF.md` without LLM calls:
      - Developer `0-9` format: condenses older `§0. COMPLETED WORK` rows into a single
        archive pointer row (preserving `keep_recent_rows` active rows, existing `📚 ARCHIVED`
        era rows, and Sections `§1`-`§9` including `§5` Critical Traps verbatim).
      - Vessel Baton-Relay format: trims oversized sections cleanly on line boundaries.
    """
    raw = (text or "").replace("\r\n", "\n")
    before_bytes = utf8_len(raw)
    cap = max(2_048, int(max_bytes))
    keep_n = max(1, int(keep_recent_rows))

    matches = list(_TOP_SECTION_RE.finditer(raw))
    has_numbered_zero = any(m.group(1) == "0" for m in matches)

    if not has_numbered_zero:
        # Vessel Baton-Relay or freeform HANDOFF.md
        if before_bytes <= cap:
            return raw, {
                "format": "vessel",
                "compacted": False,
                "before_bytes": before_bytes,
                "after_bytes": before_bytes,
                "archived_rows": 0,
            }
        note = "\n\n> *(Compacted to fit seat context budget; verbatim snapshot vaulted in `data/handoff_archives/`.)*\n"
        trimmed = truncate_on_boundary(raw, cap - utf8_len(note), suffix="") + note
        return trimmed, {
            "format": "vessel",
            "compacted": True,
            "before_bytes": before_bytes,
            "after_bytes": utf8_len(trimmed),
            "archived_rows": 0,
        }

    # Locate Section 0 slice (`sec0_start` .. `sec0_end`) and keep `tail` (`§1`..`§9`) 100% untouched!
    zero_match = next(m for m in matches if m.group(1) == "0")
    zero_idx = matches.index(zero_match)
    sec0_start = zero_match.start()
    sec0_end = matches[zero_idx + 1].start() if (zero_idx + 1) < len(matches) else len(raw)

    preamble = raw[:sec0_start]
    sec0_body = raw[sec0_start:sec0_end]
    tail_sections = raw[sec0_end:]  # §1 through §9 preserved byte-for-byte!

    sec0_lines = sec0_body.splitlines()
    heading_line = sec0_lines[0]
    pre_table: List[str] = []
    table_header: List[str] = []
    data_rows: List[str] = []
    post_table: List[str] = []

    state = "pre"
    for ln in sec0_lines[1:]:
        stripped = ln.strip()
        if state == "pre":
            if stripped.startswith("|"):
                table_header.append(ln)
                state = "header_sep"
            else:
                pre_table.append(ln)
        elif state == "header_sep":
            if stripped.startswith("|"):
                table_header.append(ln)
                state = "rows"
            else:
                post_table.append(ln)
                state = "post"
        elif state == "rows":
            if stripped.startswith("|"):
                data_rows.append(ln)
            else:
                post_table.append(ln)
                state = "post"
        else:
            post_table.append(ln)

    if not table_header or len(data_rows) <= keep_n and before_bytes <= cap:
        return raw, {
            "format": "developer_0_9",
            "compacted": False,
            "before_bytes": before_bytes,
            "after_bytes": before_bytes,
            "archived_rows": 0,
        }

    active_rows: List[str] = []
    era_rows: List[str] = []
    prior_rollup_count = 0
    for row in data_rows:
        if "Rolling Archive (" in row and "📚 ARCHIVED" in row:
            m_prev = re.search(r"Rolling Archive \((\d+)\s+sessions?\)", row)
            prior_rollup_count += int(m_prev.group(1)) if m_prev else 1
            continue
        if "📚 ARCHIVED" in row:
            era_rows.append(row)
        else:
            active_rows.append(row)

    kept_active = active_rows[:keep_n]
    retired_active = active_rows[keep_n:]
    total_archived = prior_rollup_count + len(retired_active)

    snap_ref = f" (`{snapshot_note}`)" if snapshot_note else ""

    def _build_doc(cell_cap: Optional[int]) -> str:
        rendered_active: List[str] = []
        for r in kept_active:
            if cell_cap is None:
                rendered_active.append(r)
            else:
                parts = r.split("|")
                if len(parts) >= 5:
                    parts[2] = f" {_compact_table_cell(parts[2], cell_cap)} "
                    rendered_active.append("|".join(parts))
                else:
                    rendered_active.append(r)

        rebuilt_rows = list(rendered_active)
        if total_archived > 0:
            rebuilt_rows.append(
                f"| Rolling Archive ({total_archived} sessions) | "
                f"Verbatim pre-compaction rows vaulted in local SHA-256 snapshot{snap_ref}, "
                "`CHANGELOG.md`, and `memory-wiki/log.md`. | 📚 ARCHIVED |"
            )
        rebuilt_rows.extend(era_rows)

        new_sec0_lines = [heading_line, *pre_table, *table_header, *rebuilt_rows, *post_table]
        new_sec0 = "\n".join(new_sec0_lines)
        if sec0_body.endswith("\n") and not new_sec0.endswith("\n"):
            new_sec0 += "\n"
        return preamble + new_sec0 + tail_sections

    candidate = _build_doc(cell_cap=None)
    if utf8_len(candidate) > cap:
        for cell_limit in (700, 420, 260, 160):
            candidate = _build_doc(cell_cap=cell_limit)
            if utf8_len(candidate) <= cap:
                break

    after_bytes = utf8_len(candidate)
    changed = candidate != raw
    meta: Dict[str, Any] = {
        "format": "developer_0_9",
        "compacted": changed,
        "before_bytes": before_bytes,
        "after_bytes": after_bytes,
        "kept_recent_rows": len(kept_active),
        "archived_rows": len(retired_active),
        "total_archived_rows": total_archived,
        "within_budget": after_bytes <= cap,
    }
    if after_bytes > cap:
        meta["remaining_over_budget_reason"] = "sections_1_to_9_prose_exceed_max_bytes"
    return candidate, meta


def compact_workspace_handoff(
    workspace_dir: Path | str,
    *,
    handoff_path: Optional[Path | str] = None,
    keep_recent_rows: int = 4,
    max_bytes: Optional[int] = None,
    dry_run: bool = False,
    preserve_group_acl: Optional[bool] = None,
) -> Dict[str, Any]:
    """Vault a verbatim SHA-256 snapshot and compact `<workspace>/HANDOFF.md` atomically."""
    root = Path(workspace_dir).resolve()
    mode = detect_workspace_mode(root)
    target = Path(handoff_path).resolve() if handoff_path else (root / "HANDOFF.md")
    if target.is_symlink():
        raise PermissionError(f"Symlink rejected on HANDOFF.md: {target}")
    if not target.is_file():
        raise FileNotFoundError(f"HANDOFF.md not found at {target}")

    default_cap = DEFAULT_VESSEL_MAX_HANDOFF_BYTES if mode == "vessel" else DEFAULT_DEV_MAX_HANDOFF_BYTES
    cap = max(2_048, int(max_bytes)) if max_bytes is not None else default_cap

    orig_text = target.read_text(encoding="utf-8")
    before_bytes = utf8_len(orig_text)
    snap_dir = default_snapshot_dir(root, mode=mode)

    compacted_text, stats = compact_handoff_markdown(
        orig_text,
        keep_recent_rows=keep_recent_rows,
        max_bytes=cap,
        snapshot_note="joshua_os/archive/handoff_snapshots/" if mode != "vessel" else "data/handoff_archives/",
    )

    snapshot_info: Optional[Dict[str, Any]] = None
    if stats["compacted"] and not dry_run:
        snapshot_info = vault_verbatim_snapshot(
            target,
            snapshot_dir=snap_dir,
            label="HANDOFF",
            preserve_group_acl=preserve_group_acl,
        )
        _atomic_write_utf8(
            target,
            compacted_text,
            preserve_group_acl=preserve_group_acl,
            harden=(mode == "vessel"),
        )

    return {
        "workspace_dir": str(root),
        "handoff_path": str(target),
        "mode": mode,
        "dry_run": dry_run,
        "limit_bytes": cap,
        "before_bytes": before_bytes,
        "before_tokens_est": estimate_tokens(orig_text),
        "after_bytes": stats["after_bytes"],
        "after_tokens_est": estimate_tokens(compacted_text),
        "compacted": stats["compacted"],
        "within_budget": stats["after_bytes"] <= cap,
        "archived_rows": stats.get("archived_rows", 0),
        "snapshot_path": snapshot_info["snapshot_path"] if snapshot_info else None,
        "snapshot_sha256": snapshot_info["sha256"] if snapshot_info else None,
        "remaining_over_budget_reason": stats.get("remaining_over_budget_reason"),
    }


def compact_vessel_seat_files(
    seat_dir: Path | str,
    *,
    max_handoff_bytes: Optional[int] = None,
    max_profile_bytes: Optional[int] = None,
    max_wiki_log_entries: int = DEFAULT_VESSEL_MAX_WIKI_LOG_ENTRIES,
    dry_run: bool = False,
    preserve_group_acl: Optional[bool] = None,
) -> Dict[str, Any]:
    """Vault verbatim snapshots and bring `HANDOFF.md`, `profile.md`, and `memory-wiki/log.md` within Vessel seat budgets."""
    seat = Path(seat_dir).resolve()
    if seat.is_symlink():
        raise PermissionError(f"Symlinked Vessel seat root rejected: {seat}")

    limits = _load_workspace_budget_limits(seat, "vessel")
    h_cap = max(2_048, int(max_handoff_bytes)) if max_handoff_bytes is not None else limits["HANDOFF.md"]
    p_cap = max(1_024, int(max_profile_bytes)) if max_profile_bytes is not None else limits["profile.md"]
    snap_dir = default_snapshot_dir(seat, mode="vessel")

    actions: List[Dict[str, Any]] = []

    handoff_file = seat / "HANDOFF.md"
    if handoff_file.is_file() and not handoff_file.is_symlink() and handoff_file.stat().st_size > h_cap:
        res_h = compact_workspace_handoff(
            seat,
            handoff_path=handoff_file,
            max_bytes=h_cap,
            dry_run=dry_run,
            preserve_group_acl=preserve_group_acl,
        )
        actions.append({"file": "HANDOFF.md", **res_h})

    profile_file = seat / "profile.md"
    if profile_file.is_file() and not profile_file.is_symlink() and profile_file.stat().st_size > p_cap:
        raw_p = profile_file.read_text(encoding="utf-8")
        trimmed_p = truncate_on_boundary(
            raw_p,
            p_cap,
            suffix="\n- *(... trimmed to fit 4 KB profile budget; put detailed notes in `memory-wiki/` ...)*\n",
        )
        snap = None
        if not dry_run:
            snap = vault_verbatim_snapshot(
                profile_file,
                snapshot_dir=snap_dir,
                label="profile",
                preserve_group_acl=preserve_group_acl,
            )
            _atomic_write_utf8(profile_file, trimmed_p, preserve_group_acl=preserve_group_acl, harden=True)
        actions.append(
            {
                "file": "profile.md",
                "before_bytes": utf8_len(raw_p),
                "after_bytes": utf8_len(trimmed_p),
                "snapshot_path": snap["snapshot_path"] if snap else None,
            }
        )

    log_file = seat / "memory-wiki" / "log.md"
    arch_file = seat / "memory-wiki" / "log_archive.md"
    if log_file.is_file() and not log_file.is_symlink():
        raw_log = log_file.read_text(encoding="utf-8")
        existing_arch = arch_file.read_text(encoding="utf-8") if (arch_file.is_file() and not arch_file.is_symlink()) else ""
        new_log, new_arch = rotate_wiki_log_markdown(
            raw_log,
            existing_arch,
            max_entries=max_wiki_log_entries,
            max_bytes=limits["memory-wiki/log.md"],
        )
        if new_arch is not None:
            if not dry_run:
                _atomic_write_utf8(arch_file, new_arch, preserve_group_acl=preserve_group_acl, harden=True)
                _atomic_write_utf8(log_file, new_log, preserve_group_acl=preserve_group_acl, harden=True)
            actions.append(
                {
                    "file": "memory-wiki/log.md",
                    "before_bytes": utf8_len(raw_log),
                    "after_bytes": utf8_len(new_log),
                    "rotated_to": "memory-wiki/log_archive.md",
                }
            )

    post_budget = inspect_context_budgets(seat, mode="vessel", max_handoff_bytes=h_cap)
    return {
        "seat_dir": str(seat),
        "dry_run": dry_run,
        "actions": actions,
        "within_budget": post_budget["within_budget"],
        "context_budget": post_budget,
    }
