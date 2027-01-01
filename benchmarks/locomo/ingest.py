#!/usr/bin/env python3
"""Ingest LoCoMo conversations into isolated per-conversation LanceDB tables (Issue #168).

Each conversation (`sample_id`) is chunked deterministically by dialogue session
(with an optional max-character split preserving turn boundaries), prefixing every
utterance with its session timestamp and ground-truth `dia_id` (`[D1:3]`) so:
1. Temporal questions carry anchored calendar context without LLM rewriting at write time.
2. Information Retrieval (IR) Evidence Recall@K against LoCoMo `evidence` IDs is 100% deterministic.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
CORE_DIR = REPO_ROOT / "joshua_os" / ".aim_core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from lance_backend import VectorBackend, invalidate_vector_backend_cache
from plugins.datajack.forensic_utils import get_active_embed_model_id, get_embedding

_SESSION_KEY_RE = re.compile(r"^session_(\d+)$")


def normalize_dia_id(raw_id: str) -> str:
    """Normalize minor upstream LoCoMo annotation typos (e.g. whitespace or lowercase 'd1:3')."""
    cleaned = re.sub(r"\s+", "", str(raw_id or "")).upper()
    return cleaned


def build_conversation_fragments(
    sample: dict,
    *,
    max_chars_per_chunk: int = 6000,
    lexical_only: bool = False,
    embed_fn=None,
) -> list[dict]:
    """Convert one LoCoMo conversation entry into LanceDB fragment dicts."""
    sample_id = str(sample.get("sample_id") or "conv-unknown")
    conv = sample.get("conversation") or {}
    speaker_a = str(conv.get("speaker_a") or "SpeakerA")
    speaker_b = str(conv.get("speaker_b") or "SpeakerB")

    session_nums: list[int] = []
    for key in conv:
        m = _SESSION_KEY_RE.match(str(key))
        if m and isinstance(conv.get(key), list):
            session_nums.append(int(m.group(1)))
    session_nums.sort()

    active_model = "lexical:bm25" if lexical_only else get_active_embed_model_id()
    resolve_vec = embed_fn or get_embedding
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    fragments: list[dict] = []
    frag_seq = 0

    for s_num in session_nums:
        turns = conv.get(f"session_{s_num}") or []
        dt_str = str(conv.get(f"session_{s_num}_date_time") or f"Session {s_num}").strip()
        header = (
            f"=== Conversation {sample_id} | Session {s_num} ({dt_str}) | "
            f"Participants: {speaker_a} & {speaker_b} ==="
        )

        rendered_turns: list[tuple[str, str]] = []
        for turn in turns:
            if not isinstance(turn, dict):
                continue
            dia_id = normalize_dia_id(turn.get("dia_id") or "")
            speaker = str(turn.get("speaker") or "Speaker").strip()
            text = str(turn.get("text") or "").strip()
            blip = str(turn.get("blip_caption") or "").strip()
            line = f"[{dt_str}] [{dia_id}] {speaker}: {text}"
            if blip:
                line += f" (Shared image caption: {blip})"
            rendered_turns.append((dia_id, line))

        if not rendered_turns:
            continue

        # Group turns into bounded chunks within the session while never splitting mid-turn
        sub_chunks: list[tuple[list[str], str]] = []
        cur_ids: list[str] = []
        cur_lines: list[str] = [header]
        cur_len = len(header)

        for dia_id, line in rendered_turns:
            if len(cur_lines) > 1 and (cur_len + len(line) + 1) > max_chars_per_chunk:
                sub_chunks.append((cur_ids, "\n".join(cur_lines)))
                cur_ids = []
                cur_lines = [header]
                cur_len = len(header)
            if dia_id:
                cur_ids.append(dia_id)
            cur_lines.append(line)
            cur_len += len(line) + 1

        if len(cur_lines) > 1:
            sub_chunks.append((cur_ids, "\n".join(cur_lines)))

        session_key = f"{sample_id}/session_{s_num:02d}"
        for chunk_idx, (chunk_dia_ids, chunk_body) in enumerate(sub_chunks):
            frag_seq += 1
            if lexical_only:
                vec = [0.0] * 768
            else:
                vec = resolve_vec(chunk_body)
                if not vec or len(vec) != 768 or not any(float(v) != 0.0 for v in vec):
                    raise RuntimeError(
                        f"Embedding failed for {session_key} chunk {chunk_idx}. "
                        "Start your embedding provider or pass --lexical-only."
                    )
            fragments.append(
                {
                    "fragment_id": frag_seq,
                    "session_id": session_key,
                    "type": "session_history",
                    "content": chunk_body,
                    "timestamp": now_iso,
                    "metadata": json.dumps(
                        {
                            "sample_id": sample_id,
                            "session_num": s_num,
                            "session_date_time": dt_str,
                            "chunk": chunk_idx,
                            "total": len(sub_chunks),
                            "dia_ids": chunk_dia_ids,
                            "embed_model": active_model,
                            "embed_dim": 768,
                        }
                    ),
                    "parent_id": None,
                    "source_db": f"{sample_id}_session_{s_num:02d}.md",
                    "vector": [float(x) for x in vec],
                }
            )
    return fragments


def ingest_locomo_corpus(
    samples: list[dict],
    work_dir: Path,
    *,
    max_chars_per_chunk: int = 6000,
    lexical_only: bool = False,
    embed_fn=None,
) -> dict[str, dict]:
    """Index each LoCoMo conversation into `<work_dir>/<sample_id>/memory_lance`."""
    work_dir = Path(work_dir)
    manifest: dict[str, dict] = {}
    for idx, sample in enumerate(samples):
        sample_id = str(sample.get("sample_id") or f"conv-{idx}")
        db_dir = work_dir / sample_id / "memory_lance"
        db_dir.mkdir(parents=True, exist_ok=True)
        frags = build_conversation_fragments(
            sample,
            max_chars_per_chunk=max_chars_per_chunk,
            lexical_only=lexical_only,
            embed_fn=embed_fn,
        )
        vb = VectorBackend(path=str(db_dir))
        vb.upsert_fragments(frags, compact_immediate=False)
        invalidate_vector_backend_cache(str(db_dir))
        manifest[sample_id] = {
            "db_path": str(db_dir),
            "fragments": len(frags),
            "qa_count": len(sample.get("qa") or []),
        }
    return manifest


def main(argv: list[str] | None = None) -> int:
    from fetch_dataset import DEFAULT_CACHE_PATH

    parser = argparse.ArgumentParser(description="Ingest LoCoMo conversations into isolated LanceDB tables (#168)")
    parser.add_argument("--dataset", default=str(DEFAULT_CACHE_PATH), help="Path to locomo10.json")
    parser.add_argument(
        "--work-dir",
        default=str(Path(__file__).resolve().parent / ".bench_work"),
        help="Directory for per-conversation LanceDB indexes",
    )
    parser.add_argument("--max-chars", type=int, default=6000, help="Max characters per session sub-chunk")
    parser.add_argument("--lexical-only", action="store_true", help="Build Tantivy BM25 index without embeddings")
    parser.add_argument("--sample", type=int, default=None, help="Optional single conversation index (0-9)")
    args = parser.parse_args(argv)

    data_path = Path(args.dataset)
    if not data_path.is_file():
        print(f"[ERROR] Dataset not found at {data_path}. Run fetch_dataset.py first.", file=sys.stderr)
        return 1

    samples = json.loads(data_path.read_text(encoding="utf-8"))
    if args.sample is not None:
        samples = [samples[args.sample]]

    manifest = ingest_locomo_corpus(
        samples,
        Path(args.work_dir),
        max_chars_per_chunk=args.max_chars,
        lexical_only=args.lexical_only,
    )
    total_frags = sum(v["fragments"] for v in manifest.values())
    print(f"[SUCCESS] Indexed {len(manifest)} conversations ({total_frags} total fragments).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
