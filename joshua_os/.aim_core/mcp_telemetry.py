#!/usr/bin/env python3
"""Privacy-safe, fail-silent query telemetry for J.O.S.H.U.A. retrieval (#177).

Records one bounded JSONL line per retrieval call across MCP (`mcp`),
CLI (`cli`), and future prompt hooks (`hook`). Never logs raw query text
or absolute paths by default; respects ``AIM_NO_TELEMETRY=1`` and never
raises into caller retrieval paths.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Any

DEFAULT_MAX_BYTES = 5 * 1024 * 1024  # 5 MB rotation cap


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def telemetry_enabled() -> bool:
    return not _env_truthy("AIM_NO_TELEMETRY")


def resolve_telemetry_path() -> Path:
    override = os.environ.get("AIM_TELEMETRY_PATH", "").strip()
    if override:
        return Path(os.path.expanduser(override))
    return Path.home() / ".aim" / "mcp_calls.jsonl"


def _hash_short(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()[:12]


def _derive_project_name(db_path: str | None, project: str | None = None) -> str:
    if project:
        return os.path.basename(project.rstrip("/\\")) or "unknown"
    if not db_path:
        return "unknown"
    p = Path(db_path)
    # Typical layout: <project>/joshua_os/memory_lance
    if p.name == "memory_lance" and p.parent.name == "joshua_os" and p.parent.parent.name:
        return p.parent.parent.name
    if p.name == "joshua_os" and p.parent.name:
        return p.parent.name
    return p.name or "unknown"


def _rotate_if_needed(path: Path, max_bytes: int) -> None:
    if max_bytes <= 0 or not path.exists():
        return
    try:
        if path.stat().st_size >= max_bytes:
            prev = path.with_suffix(path.suffix + ".prev")
            os.replace(path, prev)
    except OSError:
        pass


def record_query(
    *,
    via: str,
    query: str,
    hits: int,
    latency_ms: int,
    db_path: str | None = None,
    project: str | None = None,
    top_k: int = 10,
    top_score: float = 0.0,
    mode: str = "hybrid",
    fail_closed: bool = False,
    max_bytes: int = DEFAULT_MAX_BYTES,
    path: Path | None = None,
) -> bool:
    """Append one telemetry event to JSONL. Returns True on write, False if skipped/failed."""
    if not telemetry_enabled():
        return False

    try:
        target = path if path is not None else resolve_telemetry_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        _rotate_if_needed(target, max_bytes)

        norm_hits = max(0, int(hits))
        entry: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "via": str(via or "mcp"),
            "project": _derive_project_name(db_path, project=project),
            "db_path_hash": _hash_short(str(db_path or "")),
            "query_sha256": _hash_short(str(query or "")),
            "top_k": int(top_k),
            "hits": norm_hits,
            "top_score": round(float(top_score or 0.0), 4),
            "zero_hits": norm_hits == 0,
            "latency_ms": max(0, int(latency_ms)),
            "mode": str(mode or "hybrid"),
            "fail_closed": bool(fail_closed),
        }
        if _env_truthy("AIM_TELEMETRY_LOG_QUERY"):
            entry["query"] = str(query or "")[:200]

        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, separators=(",", ":")) + "\n")
        return True
    except Exception:
        return False


def _parse_ts(ts_str: str) -> datetime | None:
    if not ts_str:
        return None
    try:
        if ts_str.endswith("Z"):
            ts_str = ts_str[:-1] + "+00:00"
        return datetime.fromisoformat(ts_str)
    except ValueError:
        return None


def load_records(
    *,
    days: int | None = None,
    project: str | None = None,
    path: Path | None = None,
) -> list[dict[str, Any]]:
    """Read telemetry records across rotated `<path>.prev` and active `<path>` (#177, #200)."""
    target = path if path is not None else resolve_telemetry_path()
    prev_target = target.with_suffix(target.suffix + ".prev")
    sources = [cand for cand in (prev_target, target) if cand.is_file()]
    if not sources:
        return []

    cutoff = None
    if days is not None and days > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    proj_filter = project.strip().lower() if project else None
    records: list[dict[str, Any]] = []
    for src_file in sources:
        try:
            with src_file.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(rec, dict):
                        continue
                    if cutoff is not None:
                        dt = _parse_ts(str(rec.get("ts", "")))
                        if dt is not None and dt < cutoff:
                            continue
                    if proj_filter and str(rec.get("project", "")).lower() != proj_filter:
                        continue
                    records.append(rec)
        except OSError:
            continue
    return records


def _percentile(sorted_vals: list[int], pct: float) -> int:
    if not sorted_vals:
        return 0
    idx = int(round((len(sorted_vals) - 1) * pct))
    idx = max(0, min(len(sorted_vals) - 1, idx))
    return sorted_vals[idx]


def summarize_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(records)
    zero_hits = sum(1 for r in records if r.get("zero_hits") or int(r.get("hits", 0)) == 0)
    fail_closed = sum(1 for r in records if r.get("fail_closed"))
    hits_calls = total - zero_hits
    hit_rate = round(hits_calls / total, 4) if total else 0.0

    by_via = dict(sorted(Counter(str(r.get("via", "unknown")) for r in records).items()))
    latencies = sorted(max(0, int(r.get("latency_ms", 0))) for r in records)
    lat_summary = {
        "median": _percentile(latencies, 0.50),
        "p95": _percentile(latencies, 0.95),
        "avg": round(sum(latencies) / total, 1) if total else 0.0,
    }

    proj_buckets: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        pname = str(r.get("project", "unknown"))
        proj_buckets.setdefault(pname, []).append(r)

    by_project = []
    for pname, items in proj_buckets.items():
        n = len(items)
        z = sum(1 for r in items if r.get("zero_hits") or int(r.get("hits", 0)) == 0)
        p_via = dict(sorted(Counter(str(r.get("via", "unknown")) for r in items).items()))
        by_project.append(
            {
                "project": pname,
                "calls": n,
                "hit_rate": round((n - z) / n, 4) if n else 0.0,
                "by_via": p_via,
            }
        )
    by_project.sort(key=lambda item: (-item["calls"], item["project"]))

    return {
        "total_calls": total,
        "hits_calls": hits_calls,
        "zero_hit_calls": zero_hits,
        "fail_closed_calls": fail_closed,
        "hit_rate": hit_rate,
        "by_via": by_via,
        "latency_ms": lat_summary,
        "by_project": by_project,
    }


def format_stats_report(
    summary: dict[str, Any],
    *,
    days: int | None = None,
    project: str | None = None,
    telemetry_path: Path | None = None,
) -> str:
    scope_parts = []
    if days is not None:
        scope_parts.append(f"last {days}d")
    if project:
        scope_parts.append(f"project={project}")
    scope = f" ({', '.join(scope_parts)})" if scope_parts else ""

    lines = [f"--- A.I.M. RETRIEVAL TELEMETRY STATS{scope} ---"]
    if telemetry_path is not None:
        lines.append(f"Log:         {telemetry_path}")

    total = summary.get("total_calls", 0)
    if total == 0:
        lines.append("Total Calls: 0 (no retrieval telemetry recorded yet)")
        return "\n".join(lines)

    lat = summary.get("latency_ms", {})
    via_str = ", ".join(f"{k}={v}" for k, v in (summary.get("by_via") or {}).items()) or "none"
    lines.append(
        f"Total Calls: {total} | Hit Rate: {summary.get('hit_rate', 0.0) * 100:.1f}% "
        f"(zero-hit: {summary.get('zero_hit_calls', 0)}, fail-closed: {summary.get('fail_closed_calls', 0)})"
    )
    lines.append(f"Channels:    {via_str}")
    lines.append(
        f"Latency:     median={lat.get('median', 0)}ms | p95={lat.get('p95', 0)}ms | avg={lat.get('avg', 0.0)}ms"
    )

    projects = summary.get("by_project") or []
    if projects:
        lines.append("")
        lines.append("Top Projects:")
        for p in projects[:15]:
            p_via = ", ".join(f"{k}={v}" for k, v in p["by_via"].items())
            lines.append(
                f"  - {p['project']:<28} calls={p['calls']:<4} hit_rate={p['hit_rate'] * 100:5.1f}%  ({p_via})"
            )
    return "\n".join(lines)
