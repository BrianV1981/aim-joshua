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


def perform_search_internal(
    query,
    top_k=10,
    session_filter=None,
    db_path=None,
    *,
    include_sessions=True,
    lexical_only=False,
):
    from lance_backend import generate_tantivy_query, get_cached_vector_backend

    query_vec = None
    if not lexical_only:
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

    fts_query, proper_nouns = generate_tantivy_query(query)
    results = _normalize_lance_results(
        results,
        query_vec=query_vec,
        has_fts_query=bool(fts_query),
    )
    results = expand_sandwich_context(results, db_path=db_path, max_results=top_k)

    if include_sessions:
        session_hits = _search_session_history(
            query,
            top_k=top_k,
            session_filter=session_filter,
            db_path=db_path,
            proper_nouns=proper_nouns,
        )
        if session_hits:
            seen_hashes = {get_fragment_hash(r) for r in results}
            for sh in session_hits:
                fh = get_fragment_hash(sh)
                if fh not in seen_hashes:
                    seen_hashes.add(fh)
                    results.append(sh)

    results.sort(key=lambda x: float(x.get("score", 0.0) or 0.0), reverse=True)
    return results[:top_k]


_FTS5_CONVERSATIONAL_STOPWORDS = frozenset(
    {
        "a", "about", "an", "and", "any", "are", "as", "at", "be", "been", "being",
        "by", "can", "could", "did", "do", "does", "doing", "for", "from", "had",
        "happen", "happened", "has", "have", "having", "how", "i", "if", "in", "into",
        "is", "it", "its", "me", "my", "of", "on", "or", "our", "should", "so", "tell",
        "that", "the", "their", "them", "then", "there", "these", "they", "this",
        "those", "to", "us", "was", "we", "were", "what", "when", "where", "which",
        "while", "who", "whom", "why", "will", "with", "would", "you", "your",
    }
)


def _normalize_lance_results(
    results: list[dict],
    *,
    query_vec,
    has_fts_query: bool,
) -> list[dict]:
    """Calibrate LanceDB scores onto `[0.0, 1.0]` while preserving relative rank order (#186)."""
    if not results:
        return []
    raw_scores = [float(r.get("score", 0.0) or 0.0) for r in results]
    max_raw = max(raw_scores, default=0.0)
    is_hybrid_rrf = query_vec is not None and has_fts_query and max_raw <= 0.08

    normalized: list[dict] = []
    for item in results:
        row = dict(item)
        raw = max(0.0, float(row.get("score", 0.0) or 0.0))
        if raw <= 0.0:
            cal = 0.0
        elif is_hybrid_rrf:
            cal = min(0.98, 1.22 * raw / (raw + 0.013))
        elif query_vec is None:
            cal = min(0.98, raw / (raw + 2.2))
        else:
            cal = raw if raw <= 1.0 else min(0.98, raw / (raw + 0.35))
        row["score"] = round(cal, 4)
        src_name = str(row.get("filename") or "")
        if not src_name or src_name == "live_session":
            row["filename"] = "[Wiki/Docs]"
            row["source_type"] = "wiki_docs"
        elif src_name.endswith(".parquet"):
            row["source_type"] = "cartridge"
        else:
            row["source_type"] = "wiki_docs"
        normalized.append(row)
    return normalized


def _resolve_history_db_path(db_path: str | None = None) -> str | None:
    """Resolve `<project_os_dir>/archive/history.db` strictly from `db_path` without touching globals (#186)."""
    active_root = get_active_aim_root(db_path=db_path)
    if not active_root:
        return None
    if db_path is not None:
        norm_db = os.path.normpath(os.path.abspath(db_path))
        if os.path.basename(norm_db) != "memory_lance" and not os.path.isdir(
            os.path.join(active_root, ".aim_core")
        ):
            return None
    cand = os.path.join(active_root, "archive", "history.db")
    return cand if os.path.isfile(cand) else None


def _build_fts5_broad_or_query(raw_query: str) -> str:
    """Build a recall-friendly OR query across substantive tokens for natural-language questions (#186)."""
    import re

    text = (raw_query or "").strip()
    if not text:
        return ""
    tokens = text.split()
    # Respect explicit boolean operators or balanced multi-word quoted phrases
    if any(t in ("AND", "NOT") for t in tokens) or text.count('"') >= 2:
        return ""
    kept: list[str] = []
    for tok in tokens:
        cleaned = tok.strip("\"'?!.,:;()[]{}")
        if not re.search(r"\w", cleaned):
            continue
        if cleaned.lower() in _FTS5_CONVERSATIONAL_STOPWORDS:
            continue
        kept.append('"' + cleaned.replace('"', '""') + '"')
    if len(kept) < 1:
        return ""
    return " OR ".join(dict.fromkeys(kept))


def _search_session_history(
    query: str,
    *,
    top_k: int = 10,
    session_filter: str | None = None,
    db_path: str | None = None,
    proper_nouns: list[str] | None = None,
) -> list[dict]:
    """Query `<project_os_dir>/archive/history.db` read-only via sanitized FTS5 and normalize scores (#186)."""
    import re
    import sqlite3

    history_db_path = _resolve_history_db_path(db_path=db_path)
    if not history_db_path:
        return []

    from blackbox_vault import connect_history_db, redact_secrets, sanitize_fts5_query

    fts_exact = sanitize_fts5_query(query)
    fts_broad = _build_fts5_broad_or_query(query)
    if not fts_exact and not fts_broad:
        return []

    limit = max(int(top_k) * 2, 10)
    conn = None
    try:
        conn = connect_history_db(history_db_path, readonly=True)
        cur = conn.cursor()
        has_fts = cur.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_fts'"
        ).fetchone()
        if not has_fts:
            return []

        has_history_tbl = cur.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='history'"
        ).fetchone()
        has_title_col = False
        if has_history_tbl:
            hist_cols = {r[1] for r in cur.execute("PRAGMA table_info(history)").fetchall()}
            has_title_col = "title" in hist_cols

        where_extra = " AND f.session_id = ?" if session_filter else ""
        if has_title_col:
            sql = (
                "SELECT f.session_id, f.timestamp, "
                "snippet(history_fts, 2, '', '', ' … ', 48) AS snip, "
                "bm25(history_fts) AS raw_bm25, "
                "COALESCE(h.title, '') AS title "
                "FROM history_fts AS f "
                "LEFT JOIN history AS h ON h.session_id = f.session_id "
                f"WHERE history_fts MATCH ?{where_extra} "
                "ORDER BY raw_bm25 ASC LIMIT ?"
            )
        else:
            sql = (
                "SELECT f.session_id, f.timestamp, "
                "snippet(history_fts, 2, '', '', ' … ', 48) AS snip, "
                "bm25(history_fts) AS raw_bm25, "
                "'' AS title "
                "FROM history_fts AS f "
                f"WHERE history_fts MATCH ?{where_extra} "
                "ORDER BY raw_bm25 ASC LIMIT ?"
            )

        def _exec_match(expr: str) -> list[tuple]:
            if not expr:
                return []
            params = (expr, session_filter, limit) if session_filter else (expr, limit)
            try:
                return cur.execute(sql, params).fetchall()
            except sqlite3.OperationalError as op_err:
                if "fts5: syntax error" in str(op_err).lower():
                    fallback = " ".join(f'"{w}"' for w in re.findall(r"\w+", query))
                    if not fallback:
                        return []
                    fb_params = (fallback, session_filter, limit) if session_filter else (fallback, limit)
                    return cur.execute(sql, fb_params).fetchall()
                raise

        collected: list[tuple[tuple, bool]] = []
        seen_sids: set[str] = set()
        if fts_exact:
            for row in _exec_match(fts_exact):
                sid_val = str(row[0] or "")
                if sid_val and sid_val not in seen_sids:
                    seen_sids.add(sid_val)
                    collected.append((row, False))

        if len(collected) < top_k and fts_broad and fts_broad != fts_exact:
            for row in _exec_match(fts_broad):
                sid_val = str(row[0] or "")
                if sid_val and sid_val not in seen_sids:
                    seen_sids.add(sid_val)
                    collected.append((row, True))

        nouns_low = [pn.lower() for pn in (proper_nouns or []) if pn]
        hits: list[dict] = []
        for (sid_raw, ts_raw, snip_raw, bm25_raw, title_raw), is_broad in collected:
            sid = str(sid_raw or "").strip()
            if not sid:
                continue
            ts = str(ts_raw or "").strip()
            clean_snip = redact_secrets(str(snip_raw or "")).strip()
            clean_title = " ".join(redact_secrets(str(title_raw or "")).split())[:72]

            bm25_mag = abs(float(bm25_raw or 0.0))
            score = (bm25_mag / (bm25_mag + 2.5)) if bm25_mag > 0.0 else 0.25
            if nouns_low:
                haystack = f"{clean_title} {clean_snip}".lower()
                if any(pn in haystack for pn in nouns_low):
                    score = min(0.98, score * 1.15)
            if is_broad:
                score *= 0.85
            score = round(min(0.98, max(0.01, score)), 4)

            date_str = ts[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", ts) else "unknown-date"
            short_id = sid[:8]
            prov = (
                f"[Session: {date_str} {short_id} — {clean_title}]"
                if clean_title
                else f"[Session: {date_str} {short_id}]"
            )
            hits.append(
                {
                    "id": f"session:{sid}",
                    "session_id": sid,
                    "type": "archived_session",
                    "source_type": "session_history",
                    "title": clean_title,
                    "content": clean_snip,
                    "timestamp": ts,
                    "metadata": json.dumps(
                        {"source": "history.db", "session_id": sid, "title": clean_title}
                    ),
                    "parent_id": None,
                    "score": score,
                    "filename": prov,
                }
            )
        return hits
    except Exception as exc:
        from aim_logging import log_swallowed

        log_swallowed("retriever._search_session_history", exc)
        print(
            f"[WARNING] Session history DB unreadable ({history_db_path}): {exc}",
            file=sys.stderr,
        )
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception as exc:
                from aim_logging import log_swallowed

                log_swallowed("retriever._search_session_history.close", exc)


def perform_search(
    query,
    top_k=10,
    show_context=False,
    db_path=None,
    *,
    include_sessions=True,
    lexical_only=False,
):
    return perform_search_internal(
        query,
        top_k=top_k,
        db_path=db_path,
        include_sessions=include_sessions,
        lexical_only=lexical_only,
    )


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
    parser.add_argument(
        "--no-sessions",
        action="store_true",
        help="Exclude archived session history.db from unified search results (#186)",
    )

    args = parser.parse_args()

    if args.map:
        print_knowledge_map()
        sys.exit(0)

    query = " ".join(args.query)
    if not query:
        print("[ERROR] No query provided.", file=sys.stderr)
        sys.exit(1)

    t0 = time.perf_counter()
    results = perform_search_internal(
        query,
        top_k=args.top_k,
        session_filter=args.session,
        include_sessions=not args.no_sessions,
    )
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
