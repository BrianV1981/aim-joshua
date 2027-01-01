#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
import sys
import time
import traceback


_CORE_DIR = os.path.dirname(os.path.abspath(__file__))
if _CORE_DIR not in sys.path:
    sys.path.insert(0, _CORE_DIR)

from config_utils import CONFIG, find_os_root, load_models_config_for_db


def find_aim_root():
    return find_os_root()


AIM_ROOT = find_aim_root()
if AIM_ROOT not in sys.path:
    sys.path.append(AIM_ROOT)
src_dir = os.path.join(AIM_ROOT, ".aim_core")
if os.path.isdir(src_dir) and src_dir not in sys.path:
    sys.path.append(src_dir)


def get_active_aim_root(db_path=None):
    """Return the active joshua_os root from explicit `db_path` (preferred) or `lance_backend.LANCE_DB_PATH`."""
    if db_path:
        return os.path.dirname(os.path.abspath(db_path))
    try:
        import lance_backend

        configured_path = getattr(lance_backend, "LANCE_DB_PATH", None)
        if configured_path:
            return os.path.dirname(os.path.abspath(configured_path))
    except Exception as exc:
        from aim_logging import log_swallowed

        log_swallowed("retriever.get_active_aim_root", exc)
    return AIM_ROOT


from plugins.datajack.forensic_utils import get_embedding, has_in_process_provider_override


def _resolve_query_models_config(db_path=None):
    """
    Resolve active project's `<os_root>/.aim_core/CONFIG.json` `models` block from `db_path` (#195).
    When `db_path` targets a specific project without its own `CONFIG.json`, isolate it to clean
    defaults rather than leaking another project's startup `CONFIG` (unless module globals were
    explicitly monkeypatched in-process).
    """
    target_db = db_path or os.path.join(get_active_aim_root(), "memory_lance")
    cfg = load_models_config_for_db(target_db, fallback_to_defaults=False)
    if cfg is not None:
        return cfg
    if db_path and not has_in_process_provider_override():
        return load_models_config_for_db(target_db, fallback_to_defaults=True)
    return None


def get_fragment_hash(res):
    content = res.get("content", "")
    f_type = res.get("type", "")
    session = res.get("session_id") or res.get("sessionId") or "Global"
    return hashlib.md5(f"{f_type}:{session}:{content[:500]}".encode()).hexdigest()


def get_aggregated_knowledge_map(db_path=None):
    k_map = {
        "foundation_knowledge": [],
        "expert_knowledge": [],
        "session_history": [],
    }

    from lance_backend import get_cached_vector_backend

    # 1. Query RAM (memory_lance) via projected PyArrow columns (never loading 768-dim vectors)
    categories = ("foundation_knowledge", "expert_knowledge", "session_history")
    try:
        backend = get_cached_vector_backend(db_path)
        table = backend.get_table()
        rows = backend._projected_rows(table, ("type", "session_id", "source_db"))
        grouped: dict[str, dict[str, dict]] = {c: {} for c in categories}
        for row in rows:
            cat = row.get("type")
            if cat not in grouped:
                continue
            sess_id = str(row.get("session_id") or "")
            entry = grouped[cat].get(sess_id)
            if entry is None:
                grouped[cat][sess_id] = {
                    "id": sess_id,
                    "filename": row.get("source_db") or "live_session",
                    "fragments": 1,
                }
            else:
                entry["fragments"] += 1
        for cat in categories:
            for sess_id in sorted(grouped[cat]):
                k_map[cat].append(grouped[cat][sess_id])
    except Exception as exc:
        from aim_logging import log_swallowed

        log_swallowed("retriever.get_index_map.live_lance", exc)

    # 2. Query ROM (Parquet Cartridges) via projected PyArrow columns
    cartridges_dir = os.path.join(get_active_aim_root(db_path=db_path), "archive", "cartridges")
    if os.path.exists(cartridges_dir):
        import glob
        import pyarrow.dataset as ds

        for parquet_file in glob.glob(os.path.join(cartridges_dir, "*.parquet")):
            try:
                dataset = ds.dataset(parquet_file)
                avail_cols = [c for c in ("type", "session_id") if c in dataset.schema.names]
                if "type" not in avail_cols or "session_id" not in avail_cols:
                    continue
                rom_rows = dataset.to_table(columns=["type", "session_id"]).to_pylist()
                rom_grouped: dict[str, dict[str, int]] = {c: {} for c in categories}
                for row in rom_rows:
                    cat = row.get("type")
                    if cat not in rom_grouped:
                        continue
                    sess_id = str(row.get("session_id") or "")
                    rom_grouped[cat][sess_id] = rom_grouped[cat].get(sess_id, 0) + 1
                fname = os.path.basename(parquet_file)
                for cat in categories:
                    for sess_id in sorted(rom_grouped[cat]):
                        k_map[cat].append({
                            "id": sess_id,
                            "filename": fname,
                            "fragments": rom_grouped[cat][sess_id],
                        })
            except Exception as exc:
                from aim_logging import log_swallowed

                log_swallowed("retriever.get_index_map.cartridge", exc)

    return k_map


def print_knowledge_map(db_path=None):
    k_map = get_aggregated_knowledge_map(db_path=db_path)

    print("\n--- A.I.M. KNOWLEDGE MAP (Index of Keys) ---")

    def print_category(title, items):
        if not items:
            return
        print(f"\n## {title}")
        for item in items:
            print(f"  - {item['filename']} [{item['fragments']} fragments] (ID: {item['id']})")

    print_category("FOUNDATION KNOWLEDGE (Mandates)", k_map["foundation_knowledge"])
    print_category("EXPERT KNOWLEDGE (Synapse)", k_map["expert_knowledge"])

    if k_map["session_history"]:
        print("\n## SESSION HISTORY")
        print(f"  - {len(k_map['session_history'])} historical sessions indexed.")
        print("    (Use './aim search' with --session to narrow down specific events)")

    print("\nUse './aim search \"<filename>\" --full' to surgically recall specific keys.")


def _parse_chunk_index(metadata_raw) -> int | None:
    if not metadata_raw:
        return None
    if isinstance(metadata_raw, dict):
        val = metadata_raw.get("chunk")
        return int(val) if isinstance(val, int) and not isinstance(val, bool) else None
    try:
        parsed = json.loads(str(metadata_raw))
        if isinstance(parsed, dict):
            val = parsed.get("chunk")
            if isinstance(val, int) and not isinstance(val, bool):
                return int(val)
    except Exception:
        return None
    return None


def _row_primary_id(row: dict) -> int | None:
    fid = row.get("fragment_id")
    if fid is None:
        fid = row.get("sqlite_id")
    if fid is None:
        return None
    try:
        return int(fid)
    except (TypeError, ValueError):
        return None


def expand_sandwich_context(results, db_path=None, *, max_results: int | None = None):
    """
    Batched Sandwich Context Expansion (#196):
    1. Pre-slices top candidates and stops once `max_results` expanded hits are assembled.
    2. Batches all session lookups into ONE projected query per source (never loading 768-dim vectors)
       using cached `VectorBackend` and cached Parquet `memory://` tables (#155).
    3. Uses contiguous document chunk order (`metadata.chunk`) when available so `#154` incremental
       `global_max + k` fragment IDs never stitch out-of-order neighbors.
    4. Never overwrites `res["content"]` with `""` on lookup misses.
    """
    if not results:
        return []

    from lance_backend import get_cached_cartridge_table, get_cached_vector_backend, sql_quote

    expandable_types = ("session_history", "expert_knowledge", "foundation_knowledge", "factory_export")
    candidates = (
        results[: max(int(max_results) * 3, int(max_results) + 6)]
        if max_results is not None and max_results > 0
        else list(results)
    )

    active_aim_root = get_active_aim_root(db_path=db_path)

    def _source_key_for(res_item: dict) -> str:
        src = str(res_item.get("filename") or res_item.get("source") or "")
        return os.path.basename(src) if src.endswith(".parquet") else "__ram__"

    sessions_by_source: dict[str, set[str]] = {}
    for res in candidates:
        if res.get("type") not in expandable_types:
            continue
        sid = str(res.get("session_id") or "")
        if not sid:
            continue
        sessions_by_source.setdefault(_source_key_for(res), set()).add(sid)

    # Indexed lookup per (source_key, session_id)
    by_id_map: dict[tuple[str, str], dict[int, dict]] = {}
    by_parent_chunk_map: dict[tuple[str, str], dict[tuple[object, int], dict]] = {}
    by_parent_id_map: dict[tuple[str, str], dict[tuple[object, int], dict]] = {}

    def _ingest_source_rows(source_key: str, tbl, sids: set[str]) -> None:
        if tbl is None or not sids:
            return
        sid_list = sorted(sids)
        avail_cols = [
            c
            for c in ("fragment_id", "sqlite_id", "session_id", "content", "metadata", "parent_id")
            if c in tbl.schema.names
        ]
        for start in range(0, len(sid_list), 200):
            batch = sid_list[start : start + 200]
            cond = "session_id IN (" + ", ".join(sql_quote(s) for s in batch) + ")"
            try:
                q = tbl.search().where(cond)
                if avail_cols:
                    q = q.select(avail_cols)
                rows = q.to_arrow().to_pylist()
            except Exception:
                continue
            for row in rows:
                sid = str(row.get("session_id") or "")
                key = (source_key, sid)
                rid = _row_primary_id(row)
                pid = row.get("parent_id")
                cidx = _parse_chunk_index(row.get("metadata"))
                if rid is not None:
                    by_id_map.setdefault(key, {})[rid] = row
                    by_parent_id_map.setdefault(key, {})[(pid, rid)] = row
                if cidx is not None:
                    by_parent_chunk_map.setdefault(key, {})[(pid, cidx)] = row

    for source_key, sids in sessions_by_source.items():
        if source_key == "__ram__":
            try:
                ram_table = get_cached_vector_backend(db_path).get_table()
            except Exception:
                ram_table = None
            _ingest_source_rows(source_key, ram_table, sids)
        else:
            parquet_path = os.path.join(active_aim_root, "archive", "cartridges", source_key)
            rom_table = get_cached_cartridge_table(parquet_path, build_fts=False)
            _ingest_source_rows(source_key, rom_table, sids)

    expanded_results = []
    seen_ids: set[str] = set()

    for res in candidates:
        if max_results is not None and len(expanded_results) >= max_results:
            break

        raw_id = res.get("id")
        try:
            frag_id = int(raw_id) if raw_id is not None else 0
        except (TypeError, ValueError):
            frag_id = 0
        session_id = str(res.get("session_id") or "")
        parent_id = res.get("parent_id")
        source_key = _source_key_for(res)
        orig_content = res.get("content", "")

        id_uid = f"{source_key}:{session_id}:id:{frag_id}"
        res_chunk = _parse_chunk_index(res.get("metadata"))
        if res_chunk is None:
            stored_self = by_id_map.get((source_key, session_id), {}).get(frag_id)
            if stored_self is not None:
                res_chunk = _parse_chunk_index(stored_self.get("metadata"))
        chunk_uid = (
            f"{source_key}:{session_id}:p:{parent_id}:chunk:{res_chunk}"
            if res_chunk is not None
            else None
        )

        if id_uid in seen_ids or (chunk_uid is not None and chunk_uid in seen_ids):
            continue

        if res.get("type") not in expandable_types or not session_id:
            expanded_results.append(res)
            seen_ids.add(id_uid)
            if chunk_uid is not None:
                seen_ids.add(chunk_uid)
            continue

        lookup_key = (source_key, session_id)
        id_bucket = by_id_map.get(lookup_key, {})
        pchunk_bucket = by_parent_chunk_map.get(lookup_key, {})
        pid_bucket = by_parent_id_map.get(lookup_key, {})

        parent_norm = int(parent_id) if parent_id is not None else None
        parent_content = ""
        if parent_norm is not None:
            parent_row = id_bucket.get(parent_norm)
            if parent_row and parent_row.get("content"):
                parent_content = str(parent_row["content"])

        adjacent: list[dict] = []
        if res_chunk is not None and pchunk_bucket:
            for neighbor_c in (res_chunk - 1, res_chunk, res_chunk + 1):
                nrow = pchunk_bucket.get((parent_norm, neighbor_c))
                if nrow is None and parent_norm is None:
                    nrow = pchunk_bucket.get((None, neighbor_c))
                if nrow is not None:
                    adjacent.append(nrow)

        if not adjacent and pid_bucket:
            for neighbor_id in (frag_id - 1, frag_id, frag_id + 1):
                nrow = pid_bucket.get((parent_norm, neighbor_id))
                if nrow is not None:
                    adjacent.append(nrow)

        combined: list[str] = []
        if parent_content:
            combined.append(f"[OVERARCHING PARENT SUMMARY]\n{parent_content}")

        for r in adjacent:
            r_content = r.get("content")
            if r_content:
                combined.append(str(r_content))
            rid = _row_primary_id(r)
            if rid is not None:
                seen_ids.add(f"{source_key}:{session_id}:id:{rid}")
            rcidx = _parse_chunk_index(r.get("metadata"))
            if rcidx is not None:
                seen_ids.add(f"{source_key}:{session_id}:p:{parent_norm}:chunk:{rcidx}")

        seen_ids.add(id_uid)
        if chunk_uid is not None:
            seen_ids.add(chunk_uid)

        # Never blank res["content"] to "" when lookup misses (e.g. mocked rows or single-row stubs) (#196)
        if combined:
            res_copy = dict(res)
            res_copy["content"] = "\n\n---\n\n".join(combined)
            expanded_results.append(res_copy)
        else:
            res_copy = dict(res)
            res_copy["content"] = orig_content
            expanded_results.append(res_copy)

    return expanded_results


def perform_search_internal(query, top_k=10, session_filter=None, db_path=None):
    from lance_backend import get_cached_vector_backend

    models_cfg = _resolve_query_models_config(db_path=db_path)
    try:
        if models_cfg is not None:
            try:
                query_vec = get_embedding(query, task_type="RETRIEVAL_QUERY", models_config=models_cfg)
            except TypeError:
                query_vec = get_embedding(query, task_type="RETRIEVAL_QUERY")
        else:
            query_vec = get_embedding(query, task_type="RETRIEVAL_QUERY")
    except Exception:
        query_vec = None

    if not query_vec:
        print(
            "[NOTICE] Semantic Engine Offline: Falling back to exact-keyword (Lexical) search.",
            file=sys.stderr,
        )
        print(
            "         Run './aim config' to configure local embeddings for deep semantic recall.",
            file=sys.stderr,
        )

    try:
        backend = get_cached_vector_backend(db_path)
        results = backend.search(query_vec, query, top_k=top_k, session_filter=session_filter)
    except Exception as e:
        traceback.print_exc(file=sys.stderr)
        print(f"\n[!] LanceDB Search Error: {e}", file=sys.stderr)
        results = []

    results = expand_sandwich_context(results, db_path=db_path, max_results=top_k)
    results.sort(key=lambda x: x.get("score", 0), reverse=True)
    return results[:top_k]


def perform_search(query, top_k=10, show_context=False, db_path=None):
    return perform_search_internal(query, top_k=top_k, db_path=db_path)


def _ensure_utf8_stdio() -> None:
    """Prevent UnicodeEncodeError on Windows cp1252 consoles and pipes."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception as exc:
                from aim_logging import log_swallowed

                log_swallowed("retriever._ensure_utf8_stdio", exc)


def main():
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="A.I.M. Autonomous Knowledge Retriever (Native LanceDB/Parquet)")
    parser.add_argument("query", nargs="*", help="The search query")
    parser.add_argument("--full", action="store_true", help="Retrieve full fragments")
    parser.add_argument("--session", help="Filter by specific session ID")
    parser.add_argument("--map", action="store_true", help="Print the knowledge map")
    parser.add_argument("--top-k", type=int, default=10, help="Number of results to retrieve")
    parser.add_argument("--json", action="store_true", help="Output raw JSON array")

    args = parser.parse_args()

    if args.map:
        print_knowledge_map()
        sys.exit(0)

    query = " ".join(args.query)
    if not query:
        print("[ERROR] No query provided.", file=sys.stderr)
        sys.exit(1)

    t0 = time.perf_counter()
    results = perform_search_internal(query, top_k=args.top_k, session_filter=args.session)
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    try:
        from mcp_telemetry import record_query

        active_root = get_active_aim_root()
        top_score = max((float(r.get("score", 0.0) or 0.0) for r in (results or [])), default=0.0)
        record_query(
            via="cli",
            query=query,
            hits=len(results or []),
            latency_ms=elapsed_ms,
            db_path=os.path.join(active_root, "memory_lance") if active_root else None,
            top_k=args.top_k,
            top_score=top_score,
            mode="hybrid",
            fail_closed=False,
        )
    except Exception as exc:
        from aim_logging import log_swallowed

        log_swallowed("retriever.perform_search.telemetry", exc)

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print(f"\n--- SEARCH RESULTS: {' '.join(args.query)} ---\n")
        if not results:
            print("No matches found.")
        for i, r in enumerate(results):
            score = r.get("score", 0)
            score_str = f"{score:.4f}" if isinstance(score, float) else str(score)
            source = r.get("filename") or r.get("source_db") or r.get("session_id")
            print(f"[{i+1}] Source: {source} | Score: {score_str}")
            print(f"{r.get('content', '').strip()}\n")
            print("-" * 40 + "\n")


if __name__ == "__main__":
    main()
