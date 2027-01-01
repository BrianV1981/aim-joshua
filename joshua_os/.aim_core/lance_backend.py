from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import os
import re
from pathlib import Path
import sqlite3
import struct
import sys
import threading
import traceback

import lancedb
from lancedb.rerankers import Reranker
import pyarrow as pa

_CORE_DIR = os.path.dirname(os.path.abspath(__file__))
if _CORE_DIR not in sys.path:
    sys.path.insert(0, _CORE_DIR)
try:
    from config_utils import OS_ROOT as AIM_ROOT
except Exception as exc:
    from aim_logging import log_swallowed

    log_swallowed("lance_backend.import_config_utils", exc)
    AIM_ROOT = os.path.dirname(_CORE_DIR)

# Issue #10 / #193: Localize LanceDB to explicit 'sandboxes' directory segment only
_cwd = os.getcwd()
if "sandboxes" in Path(_cwd).parts:
    LANCE_DB_PATH = os.path.join(_cwd, "memory_lance")
else:
    LANCE_DB_PATH = os.path.join(AIM_ROOT, "memory_lance")


def sql_quote(value: str) -> str:
    """Safely quote a string literal for LanceDB / DataFusion SQL filter expressions."""
    return "'" + str(value).replace("'", "''") + "'"


_LANCE_LOCK_STATE = threading.local()


@contextmanager
def _lance_write_lock(db_path: str):
    """Cross-platform re-entrant advisory file lock serializing LanceDB table mutations and compactions."""
    os.makedirs(db_path, exist_ok=True)
    lock_key = os.path.realpath(db_path)
    held = getattr(_LANCE_LOCK_STATE, "held", None)
    if held is None:
        held = set()
        _LANCE_LOCK_STATE.held = held
    if lock_key in held:
        yield
        return

    lock_file = os.path.join(db_path, ".lance.lock")
    fh = open(lock_file, "a+b")
    locked = False
    try:
        if os.name == "nt":
            import msvcrt

            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write(b"\x00")
                fh.flush()
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
            locked = True
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            locked = True
        held.add(lock_key)
        yield
    finally:
        held.discard(lock_key)
        if locked:
            try:
                if os.name == "nt":
                    import msvcrt

                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except Exception as exc:
                from aim_logging import log_swallowed

                log_swallowed("lance_backend._lance_write_lock.unlock", exc)
        fh.close()


def blob_to_vec(blob):
    if not blob:
        return None
    n = len(blob) // 4
    return list(struct.unpack(f"{n}f", blob))


def generate_tantivy_query(query):
    stopwords = {
        "a", "about", "above", "after", "again", "against", "all", "am", "an", "and",
        "any", "are", "as", "at", "be", "because", "been", "before", "being", "below",
        "between", "both", "but", "by", "can", "could", "did", "do", "does", "doing",
        "down", "during", "each", "few", "for", "from", "further", "had", "has", "have",
        "having", "he", "her", "here", "hers", "herself", "him", "himself", "his", "how",
        "i", "if", "in", "into", "is", "it", "its", "itself", "just", "me", "more",
        "most", "my", "myself", "no", "nor", "not", "of", "off", "on", "once", "only",
        "or", "other", "our", "ours", "ourselves", "out", "over", "own", "s", "same",
        "she", "should", "so", "some", "such", "t", "than", "that", "the", "their",
        "theirs", "them", "themselves", "then", "there", "these", "they", "this", "those",
        "through", "to", "too", "under", "until", "up", "very", "was", "we", "were",
        "what", "when", "where", "which", "while", "who", "whom", "why", "will", "with",
        "would", "you", "your", "yours", "yourself", "yourselves",
    }

    tokens = re.findall(r"[A-Za-z0-9]+|\(|\)", query)
    word_tokens = [
        t for t in tokens if t not in ("(", ")") and t.upper() not in ("AND", "OR")
    ]
    multi_word = len(word_tokens) > 1
    processed = []
    proper_nouns = []
    seen_word_idx = 0

    for t in tokens:
        if t in ("(", ")"):
            processed.append(t)
            continue
        if t.upper() in ("AND", "OR"):
            processed.append(t.upper())
            continue
        idx = seen_word_idx
        seen_word_idx += 1
        if t.lower() in stopwords or len(t) <= 1:
            continue

        # Detect proper nouns / technical identifiers for 1.5x EntityIntersectionReranker boost
        # without forcing mandatory '+' inclusion (which drops valid BM25 matches on sentence-initial verbs).
        has_internal_upper_or_digit = any(ch.isupper() or ch.isdigit() for ch in t[1:])
        if t[0].isupper() and (not multi_word or idx > 0 or has_internal_upper_or_digit):
            proper_nouns.append(t)

        if t.isdigit():
            processed.append(t)
        else:
            processed.append(t.lower() + "*")

    fts_query = " ".join(processed)

    # Cleanup dangling operators
    fts_query = re.sub(r"\(\s*(AND|OR)\b", "(", fts_query)
    fts_query = re.sub(r"\b(AND|OR)\s*\)", ")", fts_query)
    fts_query = re.sub(r"\b(AND|OR)\s+(AND|OR)\b", r"\1", fts_query)
    fts_query = re.sub(r"^\s*(AND|OR)\b", "", fts_query)
    fts_query = re.sub(r"\b(AND|OR)\s*$", "", fts_query)

    return fts_query.strip(), proper_nouns


class EntityIntersectionReranker(Reranker):
    def __init__(self, proper_nouns=None):
        super().__init__()
        self.proper_nouns = [str(pn).lower() for pn in (proper_nouns or []) if pn]

    def rerank_hybrid(self, query: str, vector_results: pa.Table, fts_results: pa.Table) -> pa.Table:
        vec_rows = vector_results.to_pylist() if vector_results.num_rows > 0 else []
        fts_rows = fts_results.to_pylist() if fts_results.num_rows > 0 else []

        if not vec_rows and not fts_rows:
            return vector_results

        scores: dict[str, float] = {}
        k = 60

        for rank, row in enumerate(fts_rows):
            idx = f"{row['fragment_id']}_{row['session_id']}"
            scores[idx] = scores.get(idx, 0.0) + 1.0 / (k + rank + 1)

        for rank, row in enumerate(vec_rows):
            idx = f"{row['fragment_id']}_{row['session_id']}"
            scores[idx] = scores.get(idx, 0.0) + 1.0 / (k + rank + 1)

        all_keys: list[str] = []
        schema_map: dict[str, pa.Field] = {}
        for tbl in (vector_results, fts_results):
            for fld in tbl.schema:
                if fld.name not in schema_map:
                    schema_map[fld.name] = fld
                    all_keys.append(fld.name)

        combined: list[dict] = []
        seen_uids: set[str] = set()
        for row in (*vec_rows, *fts_rows):
            uid = f"{row['fragment_id']}_{row['session_id']}"
            if uid in seen_uids or uid not in scores:
                continue
            seen_uids.add(uid)
            rel = float(scores[uid])
            if self.proper_nouns:
                content_low = str(row.get("content", "")).lower()
                if any(pn in content_low for pn in self.proper_nouns):
                    rel *= 1.5
            merged = {col: row.get(col, None) for col in all_keys}
            merged["_uid"] = uid
            merged["_relevance_score"] = rel
            merged["score"] = rel
            combined.append(merged)

        combined.sort(key=lambda r: r["_relevance_score"], reverse=True)
        if not combined:
            return vector_results

        out_fields = [
            schema_map[col].with_nullable(True)
            for col in all_keys
            if col not in ("_uid", "_relevance_score", "score")
        ]
        out_fields.extend(
            [
                pa.field("_uid", pa.string()),
                pa.field("_relevance_score", pa.float64()),
                pa.field("score", pa.float64()),
            ]
        )
        return pa.Table.from_pylist(combined, schema=pa.schema(out_fields))


def list_lance_tables(db):
    """Forward/backward-compatible LanceDB table listing (supports ListTablesResponse.tables, iterables, and legacy table_names())."""
    if hasattr(db, "list_tables"):
        res = db.list_tables()
        if hasattr(res, "tables"):
            return list(res.tables)
        return list(res)
    return list(db.table_names())


def rebuild_fts_index(table, column="content"):
    """Forward/backward-compatible LanceDB FTS index builder (avoids create_fts_index DeprecationWarning on LanceDB 0.25+)."""
    try:
        from lancedb.index import FTS

        table.create_index(column, config=FTS(with_position=True), replace=True)
        return
    except (ImportError, TypeError, AttributeError) as exc:
        from aim_logging import log_swallowed

        log_swallowed("lance_backend.rebuild_fts_index.tantivy_fallback", exc)
    table.create_fts_index(column, replace=True)


FRAGMENT_SCHEMA = pa.schema([
    pa.field("fragment_id", pa.int64()),
    pa.field("session_id", pa.string()),
    pa.field("type", pa.string()),
    pa.field("content", pa.string()),
    pa.field("timestamp", pa.string()),
    pa.field("metadata", pa.string()),
    pa.field("parent_id", pa.int64()),
    pa.field("source_db", pa.string()),
    pa.field("vector", pa.list_(pa.float32(), 768)),
])


class VectorBackend:
    def __init__(self, path=None):
        self.path = path or LANCE_DB_PATH
        self.db = lancedb.connect(self.path)
        self.table_name = "fragments"

    def ensure_table(self):
        if self.table_name not in list_lance_tables(self.db):
            with _lance_write_lock(self.path):
                if self.table_name not in list_lance_tables(self.db):
                    self.db.create_table(self.table_name, schema=FRAGMENT_SCHEMA)
                    try:
                        t = self.db.open_table(self.table_name)
                        rebuild_fts_index(t, "content")
                    except Exception as exc:
                        from aim_logging import log_swallowed

                        log_swallowed("lance_backend.ensure_table.rebuild_fts", exc)

    def get_table(self):
        self.ensure_table()
        return self.db.open_table(self.table_name)

    def _normalize_fragments(self, fragments, start_id=1):
        now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        current_id = start_id
        records = []
        for frag in fragments:
            if "vector" not in frag or not frag["vector"] or len(frag["vector"]) != 768:
                continue
            records.append({
                "fragment_id": int(frag.get("fragment_id", current_id)),
                "session_id": str(frag.get("session_id", "")),
                "type": str(frag.get("type", "session_history")),
                "content": str(frag.get("content", "")),
                "timestamp": str(frag.get("timestamp") or now_iso),
                "metadata": str(frag.get("metadata", "{}")),
                "parent_id": frag.get("parent_id", None),
                "source_db": str(frag.get("source_db", "live_session")),
                "vector": [float(x) for x in frag["vector"]],
            })
            current_id += 1
        return records

    def add_fragments(self, fragments, rebuild_fts=True):
        with _lance_write_lock(self.path):
            table = self.get_table()
            current_id = table.count_rows() + 1
            records = self._normalize_fragments(fragments, start_id=current_id)

            if records:
                table.add(records)
                if rebuild_fts:
                    rebuild_fts_index(table, "content")
                print(
                    f"[SUCCESS] Added {len(records)} fragments to LanceDB RAM"
                    + (" and rebuilt FTS index." if rebuild_fts else ".")
                )

    def _projected_rows(self, table, columns):
        """Read only the requested columns (never the 768-dim vectors) as list-of-dicts."""
        try:
            return table.search().select(list(columns)).to_arrow().to_pylist()
        except Exception:
            rows = table.to_arrow().to_pylist()
            return [{column: row.get(column) for column in columns} for row in rows]

    def upsert_fragments(self, fragments, *, purge_predicate=None, compact_immediate=False):
        """
        Incrementally replace matching fragments under an exclusive advisory file lock
        (Issue #154): delete only the incoming ``session_id``s plus any rows matched by
        ``purge_predicate``, reuse stable ``fragment_id``s for unchanged chunks, append
        only the new fragments, and rebuild FTS once. Table compaction is intentionally
        not performed here — ``aim clean`` owns ``optimize()``.
        """
        with _lance_write_lock(self.path):
            self.ensure_table()
            table = self.db.open_table(self.table_name)

            incoming_sids = {str(f.get("session_id", "")) for f in fragments if f.get("session_id")}
            rows = self._projected_rows(
                table, ("fragment_id", "session_id", "type", "source_db", "content")
            )
            global_max = max(
                (int(r["fragment_id"]) for r in rows if r.get("fragment_id") is not None),
                default=0,
            )

            reuse_by_sha = {}
            reuse_by_content = {}
            for row in rows:
                sid = str(row.get("session_id") or "")
                if sid not in incoming_sids:
                    continue
                fid = row.get("fragment_id")
                content = row.get("content")
                if fid is None or not content:
                    continue
                fid = int(fid)
                content = str(content)
                reuse_by_content[(sid, content)] = fid
                reuse_by_sha[(sid, hashlib.sha256(content.encode("utf-8")).hexdigest())] = fid

            sid_list = sorted(incoming_sids)
            for start in range(0, len(sid_list), 500):
                chunk = sid_list[start : start + 500]
                quoted = ", ".join(sql_quote(sid) for sid in chunk)
                table.delete(f"session_id IN ({quoted})")

            extra_delete_ids = set()
            if purge_predicate is not None:
                for row in rows:
                    sid = str(row.get("session_id") or "")
                    if sid in incoming_sids:
                        continue
                    if row.get("fragment_id") is not None and purge_predicate(row, incoming_sids):
                        extra_delete_ids.add(int(row["fragment_id"]))
            extra_ids = sorted(extra_delete_ids)
            for start in range(0, len(extra_ids), 500):
                chunk = extra_ids[start : start + 500]
                table.delete("fragment_id IN (" + ", ".join(str(i) for i in chunk) + ")")

            provisional = self._normalize_fragments(fragments, start_id=global_max + 1)
            used_ids = set()
            records = []
            for record in provisional:
                sid = str(record.get("session_id") or "")
                content = str(record.get("content") or "")
                reused = None
                if content:
                    reused = reuse_by_sha.get((sid, hashlib.sha256(content.encode("utf-8")).hexdigest()))
                    if reused is None:
                        reused = reuse_by_content.get((sid, content))
                if reused is not None and reused not in used_ids:
                    record["fragment_id"] = reused
                used_ids.add(record["fragment_id"])
                records.append(record)

            if records:
                table.add(records)

            try:
                rebuild_fts_index(table, "content")
            except Exception as exc:
                from aim_logging import log_swallowed

                log_swallowed("lance_backend.upsert_fragments.rebuild_fts", exc)

            total = table.count_rows()
            print(f"[SUCCESS] Upserted {len(records)} fragments ({total} total) and rebuilt FTS index once.")
            return len(records)

    def compact(self, *, immediate=False):
        """Compact LanceDB manifests under the advisory write lock."""
        with _lance_write_lock(self.path):
            tbl = self.get_table()
            retention = timedelta(seconds=0) if immediate else timedelta(minutes=5)
            tbl.optimize(cleanup_older_than=retention)
            return True

    def search(self, query_vec, original_query, top_k=10, session_filter=None, session_id=None):
        table = self.get_table()
        effective_session = session_filter if session_filter is not None else session_id

        fts_query, proper_nouns = generate_tantivy_query(original_query)
        reranker = EntityIntersectionReranker(proper_nouns=proper_nouns)

        def execute_query(t):
            if query_vec is not None:
                q = t.search(query_type="hybrid").rerank(reranker)
                q = q.vector(query_vec)
                if fts_query:
                    q = q.text(fts_query)
            else:
                if not fts_query:
                    return []
                q = t.search(fts_query, query_type="fts")
            if effective_session:
                q = q.where(f"session_id = {sql_quote(effective_session)}")
            return q.limit(max(100, top_k * 2)).to_list()

        results = execute_query(table)

        # Federated Querying against Parquet ROMs
        active_root = os.path.dirname(os.path.abspath(self.path)) if self.path else AIM_ROOT
        cartridges_dir = os.path.join(active_root, "archive", "cartridges")
        if os.path.exists(cartridges_dir):
            import glob
            import pyarrow.dataset as ds

            mem_db = lancedb.connect("memory://")
            for parquet_file in glob.glob(os.path.join(cartridges_dir, "*.parquet")):
                try:
                    table_name = os.path.basename(parquet_file)
                    if table_name not in list_lance_tables(mem_db):
                        dataset = ds.dataset(parquet_file)
                        t = mem_db.create_table(table_name, data=dataset)
                        try:
                            rebuild_fts_index(t, "content")
                        except Exception as exc:
                            from aim_logging import log_swallowed

                            log_swallowed("lance_backend.search_cartridge.rebuild_fts", exc)
                    else:
                        t = mem_db.open_table(table_name)

                    rom_results = execute_query(t)
                    results.extend(rom_results)
                except Exception as e:
                    traceback.print_exc()
                    print(f"[WARNING] Failed to search ROM {parquet_file}: {e}")

        results.sort(key=lambda x: x.get("score", 0), reverse=True)
        results = results[: max(100, top_k * 2)]

        formatted_results = []
        for r in results:
            formatted_results.append({
                "id": r["fragment_id"],
                "session_id": r["session_id"],
                "type": r["type"],
                "content": r["content"],
                "timestamp": r["timestamp"],
                "metadata": r["metadata"],
                "parent_id": r["parent_id"],
                "score": r.get("score", 0),
                "filename": r.get("source_db", ""),
            })
        return formatted_results
