#!/usr/bin/env python3
"""Fixed 50-query code-retrieval Recall@10 & MRR benchmark: `aim search` vs `grep` vs Serena (Issue #169).

Evaluates file-level code retrieval over all tracked Python modules under `joshua_os/` across
5 query categories (10 queries each = 50 total in `queries.json`):
1. `aim_search_hybrid`: J.O.S.H.U.A. 768-dim Embeddings + Tantivy BM25 + RRF + Sandwich expansion
2. `aim_search_lexical`: J.O.S.H.U.A. zero-network Tantivy BM25 + Sandwich expansion (`--lexical-only`)
3. `grep_baseline`: Tokenized keyword/substring `grep` ranker over the exact same `.py` corpus
4. `serena_ast_symbol`: Symbol, call-reference, and docstring AST retriever modeling Serena's LSP
   `find_symbol` / `find_referencing_symbols` / `get_symbols_overview` tools (automatically notes
   whether external `serena` CLI is installed on PATH; uses deterministic Python `ast` symbol indexing
   so anyone can reproduce the benchmark offline with zero external daemon setup).
"""
from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import gc
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parents[1]
CORE_DIR = REPO_ROOT / "joshua_os" / ".aim_core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from lance_backend import VectorBackend, invalidate_vector_backend_cache
from plugins.datajack.forensic_utils import chunk_text, get_active_embed_model_id, get_embedding
from retriever import perform_search_internal

DEFAULT_QUERIES_PATH = THIS_DIR / "queries.json"

_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "before", "by", "does", "for", "from",
        "has", "have", "how", "in", "into", "is", "it", "its", "no", "not", "of", "on",
        "or", "over", "so", "than", "that", "the", "their", "to", "under", "via", "when",
        "where", "which", "while", "with", "without",
    }
)


def _split_identifier_tokens(name: str) -> list[str]:
    """Split `snake_case` and `CamelCase` identifiers into lowercase sub-tokens."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    spaced = spaced.replace("_", " ").replace("-", " ")
    return [t.lower() for t in re.findall(r"[A-Za-z0-9]+", spaced) if len(t) > 1]


def _tokenize_query(query: str) -> list[str]:
    raw = re.findall(r"[A-Za-z0-9_.-]+", query)
    out: list[str] = []
    for tok in raw:
        clean = tok.strip("._-")
        if not clean:
            continue
        low = clean.lower()
        if low in _STOPWORDS or len(low) <= 1:
            continue
        out.append(low)
    return list(dict.fromkeys(out))


def list_corpus_python_files(repo_root: Path = REPO_ROOT) -> list[str]:
    """Return sorted repo-relative paths of all tracked Python modules under `joshua_os/`."""
    res = subprocess.run(
        ["git", "ls-files", "joshua_os/*.py", "joshua_os/**/*.py"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    files: list[str] = []
    if res.returncode == 0 and res.stdout.strip():
        for ln in res.stdout.splitlines():
            rel = ln.strip().replace("\\", "/")
            if rel and "/venv/" not in rel and (repo_root / rel).is_file():
                files.append(rel)
    else:
        for p in sorted((repo_root / "joshua_os").rglob("*.py")):
            if "venv" in p.parts or "__pycache__" in p.parts:
                continue
            files.append(p.relative_to(repo_root).as_posix())
    return sorted(dict.fromkeys(files))


# ---------------------------------------------------------------------------
# Baseline 1: `grep` (line/keyword frequency + exact-identifier ranker)
# ---------------------------------------------------------------------------

def build_grep_corpus(repo_root: Path, rel_files: list[str]) -> dict[str, str]:
    return {rel: (repo_root / rel).read_text(encoding="utf-8", errors="replace") for rel in rel_files}


def search_grep_baseline(query: str, corpus: dict[str, str], *, top_k: int = 10) -> list[str]:
    """Rank files using literal/regex token matches (`grep -i` semantics)."""
    q_trim = query.strip()
    tokens = _tokenize_query(q_trim)
    if not tokens and not q_trim:
        return []

    scored: list[tuple[float, str]] = []
    q_low = q_trim.lower()
    for rel_path, content in corpus.items():
        low_content = content.lower()
        score = 0.0
        # Exact full-query substring hit (e.g. single symbol `grep -F "validate_loopback_host"`)
        if q_low and q_low in low_content:
            score += 25.0 + min(5.0, low_content.count(q_low) * 0.5)

        matched_distinct = 0
        tf_bonus = 0.0
        for tok in tokens:
            cnt = len(re.findall(re.escape(tok), low_content))
            if cnt > 0:
                matched_distinct += 1
                tf_bonus += 1.0 + math.log1p(cnt) * 0.35
                if tok in rel_path.lower():
                    tf_bonus += 0.75

        if matched_distinct > 0:
            coverage = matched_distinct / max(1, len(tokens))
            score += (matched_distinct * 3.0 * coverage) + tf_bonus

        if score > 0.0:
            scored.append((score, rel_path))

    scored.sort(key=lambda x: (-x[0], x[1]))
    return [rel for _, rel in scored[:top_k]]


# ---------------------------------------------------------------------------
# Baseline 2: Serena-style LSP/AST Symbol & Reference Graph Retriever
# ---------------------------------------------------------------------------

def build_serena_ast_index(repo_root: Path, rel_files: list[str]) -> dict[str, dict]:
    """Extract LSP-equivalent symbol definitions, call/attribute references, imports, and symbol docstrings."""
    index: dict[str, dict] = {}
    for rel in rel_files:
        src = (repo_root / rel).read_text(encoding="utf-8", errors="replace")
        defs: set[str] = set()
        refs: set[str] = set()
        doc_tokens: set[str] = set()
        sub_tokens: set[str] = set()

        stem = Path(rel).stem
        defs.add(stem.lower())
        sub_tokens.update(_split_identifier_tokens(stem))

        try:
            tree = ast.parse(src, filename=rel)
        except SyntaxError:
            index[rel] = {"defs": defs, "refs": refs, "sub_tokens": sub_tokens, "doc_tokens": doc_tokens}
            continue

        mod_doc = ast.get_docstring(tree) or ""
        if mod_doc:
            doc_tokens.update(_tokenize_query(mod_doc))

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                defs.add(node.name.lower())
                sub_tokens.update(_split_identifier_tokens(node.name))
                sdoc = ast.get_docstring(node) or ""
                if sdoc:
                    doc_tokens.update(_tokenize_query(sdoc))
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for arg in node.args.args + node.args.kwonlyargs:
                        sub_tokens.update(_split_identifier_tokens(arg.arg))
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        defs.add(target.id.lower())
                        sub_tokens.update(_split_identifier_tokens(target.id))
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    refs.add(node.func.id.lower())
                    sub_tokens.update(_split_identifier_tokens(node.func.id))
                elif isinstance(node.func, ast.Attribute):
                    refs.add(node.func.attr.lower())
                    sub_tokens.update(_split_identifier_tokens(node.func.attr))
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                if isinstance(node, ast.ImportFrom) and node.module:
                    refs.add(node.module.lower())
                    sub_tokens.update(_split_identifier_tokens(node.module))
                for alias in node.names:
                    refs.add(alias.name.lower())
                    sub_tokens.update(_split_identifier_tokens(alias.name))

        index[rel] = {
            "defs": defs,
            "refs": refs,
            "sub_tokens": sub_tokens,
            "doc_tokens": doc_tokens,
        }
    return index


def search_serena_ast_baseline(query: str, ast_index: dict[str, dict], *, top_k: int = 10) -> list[str]:
    """Rank files using Serena LSP symbol semantics (`find_symbol` > `find_referencing_symbols` > symbol docstrings)."""
    q_trim = query.strip().lower()
    raw_tokens = _tokenize_query(query)
    expanded_subtokens: list[str] = []
    for t in raw_tokens:
        expanded_subtokens.extend(_split_identifier_tokens(t) or [t])
    expanded_subtokens = list(dict.fromkeys(expanded_subtokens))

    scored: list[tuple[float, str]] = []
    for rel_path, entry in ast_index.items():
        score = 0.0
        defs = entry["defs"]
        refs = entry["refs"]
        sub_tokens = entry["sub_tokens"]
        doc_tokens = entry["doc_tokens"]

        if q_trim in defs:
            score += 50.0
        elif q_trim in refs:
            score += 18.0

        for tok in raw_tokens:
            if tok in defs:
                score += 15.0
            elif tok in refs:
                score += 5.0

        for st in expanded_subtokens:
            if st in sub_tokens:
                score += 2.5
            if st in doc_tokens:
                score += 1.25

        if score > 0.0:
            scored.append((score, rel_path))

    scored.sort(key=lambda x: (-x[0], x[1]))
    return [rel for _, rel in scored[:top_k]]


# ---------------------------------------------------------------------------
# J.O.S.H.U.A. `aim search` (LanceDB Hybrid & Lexical-Only)
# ---------------------------------------------------------------------------

def index_code_corpus_into_lancedb(
    repo_root: Path,
    rel_files: list[str],
    db_dir: Path,
    *,
    lexical_only: bool = False,
    embed_fn=None,
) -> int:
    """Chunk and index all `rel_files` into an isolated LanceDB table."""
    resolve_vec = embed_fn or get_embedding
    active_model = "lexical:bm25" if lexical_only else get_active_embed_model_id()
    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    fragments: list[dict] = []
    fid = 0

    for rel in rel_files:
        text = (repo_root / rel).read_text(encoding="utf-8", errors="replace")
        if not text.strip():
            continue
        # Prefix each chunk with module path header so module provenance participates in embeddings & FTS
        chunks = chunk_text(text)
        for c_idx, body in enumerate(chunks):
            fid += 1
            enriched = f"# Module: {rel}\n{body}"
            if lexical_only:
                vec = [0.0] * 768
            else:
                vec = resolve_vec(enriched)
                if not vec or len(vec) != 768 or not any(float(v) != 0.0 for v in vec):
                    raise RuntimeError(
                        f"Embedding failed for {rel} chunk {c_idx}. Start your embedding provider or pass --lexical-only."
                    )
            fragments.append(
                {
                    "fragment_id": fid,
                    "session_id": f"code-{rel}",
                    "type": "expert_knowledge",
                    "content": enriched,
                    "timestamp": now_iso,
                    "metadata": json.dumps(
                        {
                            "source": rel,
                            "chunk": c_idx,
                            "total": len(chunks),
                            "embed_model": active_model,
                            "embed_dim": 768,
                        }
                    ),
                    "parent_id": None,
                    "source_db": rel,
                    "vector": [float(x) for x in vec],
                }
            )

    vb = VectorBackend(path=str(db_dir))
    vb.upsert_fragments(fragments, compact_immediate=False)
    invalidate_vector_backend_cache(str(db_dir))
    return len(fragments)


def search_aim_lancedb(query: str, db_dir: Path, *, lexical_only: bool, top_k: int = 10) -> list[str]:
    """Query `perform_search_internal` and deduplicate chunk hits into top-K unique file paths."""
    # Fetch 3x chunks so multi-chunk hits in one large file don't crowd out distinct top-10 files
    hits = perform_search_internal(
        query,
        top_k=max(top_k * 3, 30),
        db_path=str(db_dir),
        include_sessions=False,
        lexical_only=lexical_only,
    )
    ranked_files: list[str] = []
    seen: set[str] = set()
    for h in hits:
        rel = str(h.get("filename") or "").strip().replace("\\", "/")
        if not rel:
            try:
                meta = json.loads(str(h.get("metadata") or "{}"))
                rel = str(meta.get("source") or "")
            except Exception:
                rel = ""
        if rel and rel not in seen:
            seen.add(rel)
            ranked_files.append(rel)
            if len(ranked_files) >= top_k:
                break
    return ranked_files


# ---------------------------------------------------------------------------
# Scoring & Benchmark Runner
# ---------------------------------------------------------------------------

def score_system_rankings(
    queries: list[dict],
    search_fn,
    *,
    top_k: int = 10,
) -> dict:
    total = len(queries)
    r1 = 0
    r5 = 0
    r10 = 0
    rr_sum = 0.0
    latencies_ms: list[float] = []
    by_cat: dict[str, dict] = {}
    failures: list[dict] = []

    for item in queries:
        qid = str(item["id"])
        cat = str(item["category"])
        qtext = str(item["query"])
        expected = {p.replace("\\", "/") for p in item["expected_files"]}

        t0 = time.perf_counter()
        ranked = search_fn(qtext)[:top_k]
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        first_rank: int | None = None
        for idx, cand in enumerate(ranked, 1):
            if cand.replace("\\", "/") in expected:
                first_rank = idx
                break

        hit_1 = first_rank == 1
        hit_5 = first_rank is not None and first_rank <= 5
        hit_10 = first_rank is not None and first_rank <= 10
        rr = (1.0 / first_rank) if first_rank is not None else 0.0

        r1 += int(hit_1)
        r5 += int(hit_5)
        r10 += int(hit_10)
        rr_sum += rr

        b = by_cat.setdefault(cat, {"count": 0, "r1": 0, "r5": 0, "r10": 0, "rr_sum": 0.0})
        b["count"] += 1
        b["r1"] += int(hit_1)
        b["r5"] += int(hit_5)
        b["r10"] += int(hit_10)
        b["rr_sum"] += rr

        if not hit_10:
            failures.append(
                {
                    "id": qid,
                    "category": cat,
                    "query": qtext,
                    "expected_files": sorted(expected),
                    "top_3_returned": ranked[:3],
                }
            )

    denom = max(1, total)
    cat_summary = {}
    for cname, b in sorted(by_cat.items()):
        cd = max(1, b["count"])
        cat_summary[cname] = {
            "queries": b["count"],
            "recall_at_1": round(b["r1"] / cd, 4),
            "recall_at_5": round(b["r5"] / cd, 4),
            "recall_at_10": round(b["r10"] / cd, 4),
            "mrr_at_10": round(b["rr_sum"] / cd, 4),
        }

    return {
        "queries": total,
        "recall_at_1": round(r1 / denom, 4),
        "recall_at_5": round(r5 / denom, 4),
        "recall_at_10": round(r10 / denom, 4),
        "mrr_at_10": round(rr_sum / denom, 4),
        "hits_at_10": r10,
        "median_latency_ms": round(statistics.median(latencies_ms), 2) if latencies_ms else 0.0,
        "by_category": cat_summary,
        "misses_at_10": failures,
    }


def run_code_retrieval_benchmark(
    *,
    repo_root: Path = REPO_ROOT,
    queries_path: Path = DEFAULT_QUERIES_PATH,
    lexical_only: bool = False,
    embed_fn=None,
) -> dict:
    """Execute the 50-query code-retrieval benchmark across all systems in an isolated temp LanceDB."""
    os.environ["AIM_NO_TELEMETRY"] = "1"
    queries = json.loads(Path(queries_path).read_text(encoding="utf-8"))
    rel_files = list_corpus_python_files(repo_root)
    corpus_set = set(rel_files)

    for item in queries:
        missing = [f for f in item["expected_files"] if f not in corpus_set]
        if missing:
            raise ValueError(f"Query {item['id']} references files outside corpus: {missing}")

    grep_corpus = build_grep_corpus(repo_root, rel_files)
    serena_index = build_serena_ast_index(repo_root, rel_files)
    external_serena_detected = bool(shutil.which("serena"))

    version_file = repo_root / "VERSION"
    engine_version = version_file.read_text(encoding="utf-8").strip() if version_file.is_file() else "unknown"

    tmp_dir = Path(tempfile.mkdtemp(prefix="aim-code-bench-"))
    db_dir = tmp_dir / "memory_lance"
    try:
        t0 = time.perf_counter()
        fragment_count = index_code_corpus_into_lancedb(
            repo_root,
            rel_files,
            db_dir,
            lexical_only=lexical_only,
            embed_fn=embed_fn,
        )
        index_sec = round(time.perf_counter() - t0, 2)

        systems: dict[str, dict] = {}
        if not lexical_only:
            systems["aim_search_hybrid"] = score_system_rankings(
                queries,
                lambda q: search_aim_lancedb(q, db_dir, lexical_only=False, top_k=10),
            )
        systems["aim_search_lexical"] = score_system_rankings(
            queries,
            lambda q: search_aim_lancedb(q, db_dir, lexical_only=True, top_k=10),
        )
        systems["grep_baseline"] = score_system_rankings(
            queries,
            lambda q: search_grep_baseline(q, grep_corpus, top_k=10),
        )
        systems["serena_ast_symbol"] = score_system_rankings(
            queries,
            lambda q: search_serena_ast_baseline(q, serena_index, top_k=10),
        )

        return {
            "benchmark": "J.O.S.H.U.A. 50-Query Code Retrieval Benchmark (#169)",
            "engine": f"aim-joshua {engine_version}",
            "embed_model": "lexical:bm25" if lexical_only else get_active_embed_model_id(),
            "serena_driver": "python_ast_lsp_symbol_graph" + (" (serena CLI present)" if external_serena_detected else " (offline deterministic AST)"),
            "corpus_files": len(rel_files),
            "indexed_chunks": fragment_count,
            "query_count": len(queries),
            "index_seconds": index_sec,
            "systems": systems,
        }
    finally:
        invalidate_vector_backend_cache(str(db_dir))
        gc.collect()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run 50-query code retrieval Recall@10 benchmark (#169)")
    parser.add_argument("--queries", default=str(DEFAULT_QUERIES_PATH), help="Path to queries.json")
    parser.add_argument("--lexical-only", action="store_true", help="Skip 768-dim hybrid vector run")
    parser.add_argument("--out", default=None, help="Write sanitized JSON benchmark results to path")
    args = parser.parse_args(argv)

    report = run_code_retrieval_benchmark(
        queries_path=Path(args.queries),
        lexical_only=bool(args.lexical_only),
    )

    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(
        f"=== Code Retrieval Benchmark ({report['engine']}, files={report['corpus_files']}, "
        f"chunks={report['indexed_chunks']}, queries={report['query_count']}) ==="
    )
    for sys_name, m in report["systems"].items():
        print(
            f"  [{sys_name:18s}] Recall@1={m['recall_at_1']*100:5.1f}% | "
            f"Recall@5={m['recall_at_5']*100:5.1f}% | "
            f"Recall@10={m['recall_at_10']*100:5.1f}% ({m['hits_at_10']}/{m['queries']}) | "
            f"MRR@10={m['mrr_at_10']:.4f} | Median={m['median_latency_ms']}ms"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
