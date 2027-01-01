#!/usr/bin/env python3
"""Download or stage the public ACL 2024 LoCoMo benchmark dataset (`locomo10.json`, Issue #168).

Upstream source: https://github.com/snap-research/locomo (`data/locomo10.json`)
Dataset cache lives under `benchmarks/locomo/.cache/locomo10.json` (gitignored so external
academic corpora never bloat git history).
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import urllib.request

UPSTREAM_LOCOMO_URL = "https://raw.githubusercontent.com/snap-research/locomo/main/data/locomo10.json"
DEFAULT_CACHE_PATH = Path(__file__).resolve().parent / ".cache" / "locomo10.json"


def validate_locomo_payload(data: object) -> dict:
    """Validate basic schema of `locomo10.json` and return summary counts."""
    if not isinstance(data, list) or not data:
        raise ValueError("Invalid LoCoMo dataset: expected a non-empty JSON list of conversations.")
    total_qa = 0
    total_turns = 0
    for idx, item in enumerate(data):
        if not isinstance(item, dict) or "conversation" not in item or "qa" not in item:
            raise ValueError(f"Conversation entry {idx} is missing 'conversation' or 'qa' keys.")
        conv = item["conversation"]
        if not isinstance(conv, dict):
            raise ValueError(f"Conversation entry {idx} 'conversation' must be an object.")
        for key, val in conv.items():
            if key.startswith("session_") and not key.endswith("_date_time") and isinstance(val, list):
                total_turns += len(val)
        qa_list = item["qa"]
        if not isinstance(qa_list, list):
            raise ValueError(f"Conversation entry {idx} 'qa' must be a list.")
        total_qa += len(qa_list)
    return {
        "conversations": len(data),
        "total_turns": total_turns,
        "total_qa": total_qa,
    }


def fetch_locomo_dataset(
    dest: Path = DEFAULT_CACHE_PATH,
    *,
    source: str | None = None,
    url: str = UPSTREAM_LOCOMO_URL,
    force: bool = False,
) -> dict:
    """Fetch or copy `locomo10.json` to `dest`, validate schema, and return metadata."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)

    if dest.is_file() and not force and not source:
        raw = dest.read_bytes()
        stats = validate_locomo_payload(json.loads(raw.decode("utf-8")))
        return {
            "path": str(dest),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "cached": True,
            **stats,
        }

    if source:
        src_path = Path(source).expanduser().resolve()
        if not src_path.is_file():
            raise FileNotFoundError(f"Local dataset source not found: {src_path}")
        raw = src_path.read_bytes()
    else:
        req = urllib.request.Request(url, headers={"User-Agent": "aim-joshua-locomo-bench/1.10"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read()

    stats = validate_locomo_payload(json.loads(raw.decode("utf-8")))
    tmp = dest.with_suffix(".json.tmp")
    tmp.write_bytes(raw)
    shutil.move(str(tmp), str(dest))
    return {
        "path": str(dest),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "cached": False,
        **stats,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch or stage the public LoCoMo `locomo10.json` dataset (#168)")
    parser.add_argument("--dest", default=str(DEFAULT_CACHE_PATH), help="Output cache path")
    parser.add_argument("--source", default=None, help="Optional local path to an existing locomo10.json")
    parser.add_argument("--url", default=UPSTREAM_LOCOMO_URL, help="Upstream raw dataset URL")
    parser.add_argument("--force", action="store_true", help="Re-download even if cached")
    args = parser.parse_args(argv)

    try:
        info = fetch_locomo_dataset(Path(args.dest), source=args.source, url=args.url, force=args.force)
    except Exception as exc:
        print(f"[ERROR] Failed to prepare LoCoMo dataset: {exc}", file=sys.stderr)
        return 1

    status = "Cached" if info["cached"] else "Fetched"
    print(
        f"[{status}] LoCoMo dataset ready: {info['conversations']} conversations, "
        f"{info['total_turns']} turns, {info['total_qa']} QA pairs (sha256={info['sha256'][:16]}...)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
