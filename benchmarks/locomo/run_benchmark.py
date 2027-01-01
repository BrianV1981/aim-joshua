#!/usr/bin/env python3
"""Reproducible LoCoMo retrieval & QA benchmark runner for J.O.S.H.U.A. (Issue #168).

Evaluates the live `retriever.perform_search_internal()` engine (LanceDB 768-dim vectors +
Tantivy BM25 + `EntityIntersectionReranker` RRF + `expand_sandwich_context()`) against
the public 10-conversation, 1,986-question ACL 2024 LoCoMo benchmark:
- Evidence Recall@1, Recall@5, Recall@10 (both *Any-Evidence* and *Full-Evidence* recall)
- Mean Reciprocal Rank (MRR@10)
- Per-category breakdown (Multi-Hop, Temporal, Open-Domain, Single-Hop, Adversarial)
- Side-by-side comparison of Hybrid (768-dim + BM25) vs. Lexical-Only (Tantivy BM25)
- Zero host paths or private data emitted in JSON reports.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import gc
import io
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import sys
import tempfile
import time

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[1]
CORE_DIR = REPO_ROOT / "joshua_os" / ".aim_core"
for _p in (str(THIS_DIR), str(CORE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from fetch_dataset import DEFAULT_CACHE_PATH, fetch_locomo_dataset
from ingest import ingest_locomo_corpus, normalize_dia_id
from judge import CATEGORY_NAMES
from lance_backend import invalidate_vector_backend_cache
from plugins.datajack.forensic_utils import get_active_embed_model_id
from retriever import perform_search_internal

_DIA_TAG_RE = re.compile(r"\[(D\d+:\d+)\]", re.IGNORECASE)


def _extract_hit_dia_ids(hit: dict) -> set[str]:
    """Extract all `dia_id` markers covered by a retrieved (and sandwich-expanded) fragment."""
    found: set[str] = set()
    meta_raw = hit.get("metadata")
    if meta_raw:
        try:
            meta = meta_raw if isinstance(meta_raw, dict) else json.loads(str(meta_raw))
            if isinstance(meta, dict):
                for d in meta.get("dia_ids") or []:
                    nd = normalize_dia_id(d)
                    if nd:
                        found.add(nd)
        except Exception:
            pass
    content = str(hit.get("content") or "")
    for m in _DIA_TAG_RE.finditer(content):
        found.add(normalize_dia_id(m.group(1)))
    return found


def evaluate_ir_mode(
    samples: list[dict],
    manifest: dict[str, dict],
    *,
    top_k: int = 10,
    lexical_only: bool = False,
    limit_per_sample: int | None = None,
) -> dict:
    """Measure deterministic Evidence Recall@1/5/10 and MRR@10 over indexed LoCoMo LanceDBs."""
    total_eval = 0
    skipped_no_evidence = 0
    any_r1 = 0
    any_r5 = 0
    any_r10 = 0
    all_r5 = 0
    all_r10 = 0
    rr_sum = 0.0
    latencies_ms: list[float] = []
    by_cat: dict[str, dict] = {}

    for idx, sample in enumerate(samples):
        sample_id = str(sample.get("sample_id") or f"conv-{idx}")
        db_path = manifest[sample_id]["db_path"]

        # Build set of valid dia_ids actually present in this conversation so broken upstream labels don't skew denominators
        valid_conv_ids: set[str] = set()
        conv = sample.get("conversation") or {}
        for k, val in conv.items():
            if k.startswith("session_") and not k.endswith("_date_time") and isinstance(val, list):
                for turn in val:
                    if isinstance(turn, dict) and turn.get("dia_id"):
                        valid_conv_ids.add(normalize_dia_id(turn["dia_id"]))

        qa_items = list(sample.get("qa") or [])
        if limit_per_sample is not None:
            qa_items = qa_items[:limit_per_sample]

        for qa in qa_items:
            raw_ev = [normalize_dia_id(e) for e in (qa.get("evidence") or []) if normalize_dia_id(e)]
            # Expand accidental semi-colon concatenated upstream IDs like "D1:3; D1:4"
            expanded_ev: list[str] = []
            for token in raw_ev:
                for sub in re.findall(r"D\d+:\d+", token):
                    expanded_ev.append(sub.upper())
            gold_ids = {e for e in expanded_ev if e in valid_conv_ids}
            if not gold_ids:
                skipped_no_evidence += 1
                continue

            question = str(qa.get("question") or "").strip()
            if not question:
                skipped_no_evidence += 1
                continue

            t0 = time.perf_counter()
            hits = perform_search_internal(
                question,
                top_k=top_k,
                db_path=db_path,
                include_sessions=False,
                lexical_only=lexical_only,
            )
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)

            rank_dia_sets = [_extract_hit_dia_ids(h) for h in hits[:top_k]]

            first_hit_rank: int | None = None
            for rank_idx, dset in enumerate(rank_dia_sets, 1):
                if dset & gold_ids:
                    first_hit_rank = rank_idx
                    break

            union_5 = set().union(*rank_dia_sets[:5]) if rank_dia_sets[:5] else set()
            union_10 = set().union(*rank_dia_sets[:10]) if rank_dia_sets[:10] else set()

            hit_1 = first_hit_rank == 1
            hit_5 = first_hit_rank is not None and first_hit_rank <= 5
            hit_10 = first_hit_rank is not None and first_hit_rank <= 10
            full_5 = gold_ids.issubset(union_5)
            full_10 = gold_ids.issubset(union_10)
            rr = (1.0 / first_hit_rank) if first_hit_rank is not None else 0.0

            total_eval += 1
            any_r1 += int(hit_1)
            any_r5 += int(hit_5)
            any_r10 += int(hit_10)
            all_r5 += int(full_5)
            all_r10 += int(full_10)
            rr_sum += rr

            cat_num = int(qa.get("category") or 0)
            cat_name = CATEGORY_NAMES.get(cat_num, f"category_{cat_num}")
            b = by_cat.setdefault(
                cat_name,
                {"count": 0, "recall_at_1": 0, "recall_at_5": 0, "recall_at_10": 0, "full_recall_at_10": 0, "rr_sum": 0.0},
            )
            b["count"] += 1
            b["recall_at_1"] += int(hit_1)
            b["recall_at_5"] += int(hit_5)
            b["recall_at_10"] += int(hit_10)
            b["full_recall_at_10"] += int(full_10)
            b["rr_sum"] += rr

    denom = max(1, total_eval)
    sorted_lat = sorted(latencies_ms)
    p95_lat = sorted_lat[min(len(sorted_lat) - 1, int(len(sorted_lat) * 0.95))] if sorted_lat else 0.0

    cat_out = {}
    for cname, b in sorted(by_cat.items()):
        c_denom = max(1, b["count"])
        cat_out[cname] = {
            "questions": b["count"],
            "recall_at_1": round(b["recall_at_1"] / c_denom, 4),
            "recall_at_5": round(b["recall_at_5"] / c_denom, 4),
            "recall_at_10": round(b["recall_at_10"] / c_denom, 4),
            "full_evidence_recall_at_10": round(b["full_recall_at_10"] / c_denom, 4),
            "mrr_at_10": round(b["rr_sum"] / c_denom, 4),
        }

    return {
        "mode": "lexical_bm25" if lexical_only else "hybrid_vector_bm25_rrf",
        "evaluated_questions": total_eval,
        "skipped_missing_valid_evidence": skipped_no_evidence,
        "recall_at_1": round(any_r1 / denom, 4),
        "recall_at_5": round(any_r5 / denom, 4),
        "recall_at_10": round(any_r10 / denom, 4),
        "full_evidence_recall_at_5": round(all_r5 / denom, 4),
        "full_evidence_recall_at_10": round(all_r10 / denom, 4),
        "mrr_at_10": round(rr_sum / denom, 4),
        "hits_at_10": any_r10,
        "full_hits_at_10": all_r10,
        "latency_ms": {
            "median": round(statistics.median(sorted_lat), 2) if sorted_lat else 0.0,
            "p95": round(p95_lat, 2),
            "mean": round(statistics.mean(sorted_lat), 2) if sorted_lat else 0.0,
        },
        "by_category": cat_out,
    }


def run_locomo_suite(
    *,
    dataset_path: Path = DEFAULT_CACHE_PATH,
    sample_index: int | None = None,
    limit_per_sample: int | None = None,
    max_chars_per_chunk: int = 6000,
    lexical_only: bool = False,
    compare_both: bool = True,
    embed_fn=None,
) -> dict:
    """Run the reproducible LoCoMo IR suite in an isolated temp directory and return sanitized metrics."""
    os.environ["AIM_NO_TELEMETRY"] = "1"
    if not Path(dataset_path).is_file():
        fetch_locomo_dataset(Path(dataset_path))

    raw_bytes = Path(dataset_path).read_bytes()
    import hashlib

    dataset_sha = hashlib.sha256(raw_bytes).hexdigest()
    samples = json.loads(raw_bytes.decode("utf-8"))
    if sample_index is not None:
        samples = [samples[sample_index]]

    version_file = REPO_ROOT / "VERSION"
    engine_version = version_file.read_text(encoding="utf-8").strip() if version_file.is_file() else "unknown"

    tmp_work = Path(tempfile.mkdtemp(prefix="aim-locomo-bench-"))
    try:
        t_ingest = time.perf_counter()
        with redirect_stdout(io.StringIO()):
            manifest = ingest_locomo_corpus(
                samples,
                tmp_work,
                max_chars_per_chunk=max_chars_per_chunk,
                lexical_only=lexical_only,
                embed_fn=embed_fn,
            )
        ingest_sec = round(time.perf_counter() - t_ingest, 2)
        total_fragments = sum(v["fragments"] for v in manifest.values())

        runs: dict[str, dict] = {}
        if lexical_only:
            runs["lexical_bm25"] = evaluate_ir_mode(
                samples,
                manifest,
                top_k=10,
                lexical_only=True,
                limit_per_sample=limit_per_sample,
            )
        else:
            runs["hybrid_vector_bm25_rrf"] = evaluate_ir_mode(
                samples,
                manifest,
                top_k=10,
                lexical_only=False,
                limit_per_sample=limit_per_sample,
            )
            if compare_both:
                runs["lexical_bm25"] = evaluate_ir_mode(
                    samples,
                    manifest,
                    top_k=10,
                    lexical_only=True,
                    limit_per_sample=limit_per_sample,
                )

        return {
            "benchmark": "LoCoMo (ACL 2024, snap-research/locomo)",
            "engine": f"aim-joshua {engine_version}",
            "embed_model": "lexical:bm25" if lexical_only else get_active_embed_model_id(),
            "dataset_sha256": dataset_sha,
            "conversations": len(samples),
            "total_fragments": total_fragments,
            "max_chars_per_chunk": max_chars_per_chunk,
            "ingest_seconds": ingest_sec,
            "runs": runs,
        }
    finally:
        for info in locals().get("manifest", {}).values():
            invalidate_vector_backend_cache(info["db_path"])
        gc.collect()
        shutil.rmtree(tmp_work, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run J.O.S.H.U.A. reproducible LoCoMo retrieval benchmark (#168)")
    parser.add_argument("--dataset", default=str(DEFAULT_CACHE_PATH), help="Path to locomo10.json")
    parser.add_argument("--sample", type=int, default=None, help="Optional single conversation index (0-9)")
    parser.add_argument("--limit", type=int, default=None, help="Optional max QA items per conversation")
    parser.add_argument("--max-chars", type=int, default=6000, help="Max characters per session fragment")
    parser.add_argument("--lexical-only", action="store_true", help="Run zero-network Tantivy BM25 mode only")
    parser.add_argument("--no-compare", action="store_true", help="Skip side-by-side lexical baseline when online")
    parser.add_argument("--out", default=None, help="Write sanitized JSON metrics report to path")
    args = parser.parse_args(argv)

    report = run_locomo_suite(
        dataset_path=Path(args.dataset),
        sample_index=args.sample,
        limit_per_sample=args.limit,
        max_chars_per_chunk=args.max_chars,
        lexical_only=bool(args.lexical_only),
        compare_both=not bool(args.no_compare),
    )

    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(f"=== LoCoMo Retrieval Benchmark ({report['engine']}, model={report['embed_model']}) ===")
    print(
        f"Conversations: {report['conversations']} | Fragments: {report['total_fragments']} | "
        f"Ingest: {report['ingest_seconds']}s"
    )
    for mode_key, metrics in report["runs"].items():
        print(
            f"  [{mode_key}] Questions={metrics['evaluated_questions']} | "
            f"Recall@1={metrics['recall_at_1']*100:.2f}% | "
            f"Recall@5={metrics['recall_at_5']*100:.2f}% | "
            f"Recall@10={metrics['recall_at_10']*100:.2f}% "
            f"(Full-Evidence@10={metrics['full_evidence_recall_at_10']*100:.2f}%) | "
            f"MRR@10={metrics['mrr_at_10']:.4f} | "
            f"Median={metrics['latency_ms']['median']}ms"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
