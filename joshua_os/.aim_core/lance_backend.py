import atexit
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
import time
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


def _acquire_windows_file_lock(
    msvcrt_mod,
    fd: int,
    *,
    timeout_sec: float = 60.0,
    sleep_fn=time.sleep,
    clock_fn=time.monotonic,
) -> None:
    """Acquire a 1-byte Windows advisory lock via non-blocking LK_NBLCK with a 60s backoff (#196)."""
    deadline = clock_fn() + max(0.05, float(timeout_sec))
    delay = 0.02
    while True:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt_mod.locking(fd, msvcrt_mod.LK_NBLCK, 1)
            return
        except OSError:
            if clock_fn() >= deadline:
                raise
            sleep_fn(delay)
            delay = min(delay * 1.5, 0.25)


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
            _acquire_windows_file_lock(msvcrt, fh.fileno(), timeout_sec=60.0)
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


@contextmanager
def _lance_try_write_lock(db_path: str):
    """Non-blocking advisory file lock yielding `True` when acquired or `False` when another writer holds `.lance.lock` (#188)."""
    os.makedirs(db_path, exist_ok=True)
    lock_key = os.path.realpath(db_path)
    held = getattr(_LANCE_LOCK_STATE, "held", None)
    if held is None:
        held = set()
        _LANCE_LOCK_STATE.held = held
    if lock_key in held:
        yield True
        return

    lock_file = os.path.join(db_path, ".lance.lock")
    fh = open(lock_file, "a+b")
    locked = False
    try:
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0, os.SEEK_END)
                if fh.tell() == 0:
                    fh.write(b"\x00")
                    fh.flush()
                os.lseek(fh.fileno(), 0, os.SEEK_SET)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                locked = True
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
        except OSError:
            locked = False

        if not locked:
            yield False
            return

        held.add(lock_key)
        yield True
    finally:
        if locked:
            held.discard(lock_key)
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

                log_swallowed("lance_backend._lance_try_write_lock.unlock", exc)
        fh.close()


DEFAULT_LANCE_WARN_FILES = 150
DEFAULT_LANCE_WARN_MB = 50.0
DEFAULT_LANCE_AUTO_COMPACT_FILES = 200


def inspect_lance_bloat(
    db_path: str | None = None,
    *,
    file_warn_threshold: int = DEFAULT_LANCE_WARN_FILES,
    mb_warn_threshold: float = DEFAULT_LANCE_WARN_MB,
) -> dict:
    """Inspect `memory_lance` fragment file count and byte size (<1ms, ignoring `.lance.lock`/`.tmp`) (#188)."""
    target = db_path or LANCE_DB_PATH
    if not target or not os.path.isdir(target):
        return {
            "exists": False,
            "file_count": 0,
            "total_bytes": 0,
            "size_mb": 0.0,
            "file_threshold": int(file_warn_threshold),
            "mb_threshold": float(mb_warn_threshold),
            "bloated": False,
        }

    file_count = 0
    total_bytes = 0
    for dirpath, _, filenames in os.walk(target):
        for fname in filenames:
            if fname == ".lance.lock" or fname.endswith(".tmp"):
                continue
            fp = os.path.join(dirpath, fname)
            if os.path.islink(fp):
                continue
            try:
                total_bytes += os.path.getsize(fp)
                file_count += 1
            except OSError as exc:
                from aim_logging import log_swallowed

                log_swallowed("lance_backend.inspect_lance_bloat.stat", exc)

    raw_mb = total_bytes / (1024.0 * 1024.0)
    bloated = bool(
        (file_warn_threshold > 0 and file_count >= file_warn_threshold)
        or (mb_warn_threshold > 0 and raw_mb >= mb_warn_threshold)
    )
    return {
        "exists": True,
        "file_count": file_count,
        "total_bytes": total_bytes,
        "size_mb": round(raw_mb, 2),
        "file_threshold": int(file_warn_threshold),
        "mb_threshold": float(mb_warn_threshold),
        "bloated": bloated,
    }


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


_BACKEND_CACHE_LOCK = threading.RLock()
_BACKEND_CACHE: dict[str, "VectorBackend"] = {}

_CARTRIDGE_LOCK = threading.RLock()
_CARTRIDGE_MEM_DB = None
_CARTRIDGE_CACHE: dict[str, tuple[int, int, str, object]] = {}
_CARTRIDGE_SEQ = 0


def get_cached_vector_backend(path: str | None = None) -> "VectorBackend":
    """Return a process-cached `VectorBackend` keyed by normalized path (#196)."""
    target = path or LANCE_DB_PATH
    norm_key = os.path.normcase(os.path.abspath(target))
    with _BACKEND_CACHE_LOCK:
        cached = _BACKEND_CACHE.get(norm_key)
        if cached is not None and os.path.isdir(cached.path):
            return cached
        inst = VectorBackend(path=target)
        _BACKEND_CACHE[norm_key] = inst
        return inst


def invalidate_vector_backend_cache(path: str | None = None) -> None:
    """Invalidate cached `VectorBackend` instance(s) and release underlying table/db refs."""
    with _BACKEND_CACHE_LOCK:
        if path is None:
            for inst in list(_BACKEND_CACHE.values()):
                inst._cached_table = None
                inst.db = None
            _BACKEND_CACHE.clear()
        else:
            popped = _BACKEND_CACHE.pop(os.path.normcase(os.path.abspath(path)), None)
            if popped is not None:
                popped._cached_table = None
                popped.db = None


def _cleanup_lance_caches_at_exit() -> None:
    """Release PyO3 LanceDB/Tantivy handles during atexit before C-extension module teardown."""
    global _CARTRIDGE_MEM_DB
    try:
        for backend in list(_BACKEND_CACHE.values()):
            backend._cached_table = None
            backend.db = None
        _BACKEND_CACHE.clear()
        _CARTRIDGE_CACHE.clear()
        _CARTRIDGE_MEM_DB = None
        import gc

        gc.collect()
    except Exception as exc:
        from aim_logging import log_swallowed

        log_swallowed("lance_backend._cleanup_lance_caches_at_exit", exc)


atexit.register(_cleanup_lance_caches_at_exit)


def _drop_mem_table_safe(mem_db, table_name: str) -> None:
    if mem_db is None or not table_name:
        return
    try:
        if hasattr(mem_db, "drop_table"):
            mem_db.drop_table(table_name)
    except Exception as exc:
        from aim_logging import log_swallowed

        log_swallowed("lance_backend._drop_mem_table_safe", exc)


def invalidate_cartridge_cache(parquet_path: str | None = None) -> None:
    """Invalidate cached in-memory Parquet cartridge table(s) (#155, #196)."""
    global _CARTRIDGE_MEM_DB
    with _CARTRIDGE_LOCK:
        if parquet_path is None:
            for _, _, tbl_name, _ in list(_CARTRIDGE_CACHE.values()):
                _drop_mem_table_safe(_CARTRIDGE_MEM_DB, tbl_name)
            _CARTRIDGE_CACHE.clear()
            return
        norm_key = os.path.normcase(os.path.abspath(parquet_path))
        entry = _CARTRIDGE_CACHE.pop(norm_key, None)
        if entry is not None:
            _drop_mem_table_safe(_CARTRIDGE_MEM_DB, entry[2])


def _prune_missing_cartridges_in_dir(cartridges_dir: str) -> None:
    norm_dir = os.path.normcase(os.path.abspath(cartridges_dir)).rstrip("/\\") + os.sep
    with _CARTRIDGE_LOCK:
        stale_keys = [
            key
            for key in list(_CARTRIDGE_CACHE.keys())
            if key.startswith(norm_dir) and not os.path.isfile(key)
        ]
        for key in stale_keys:
            entry = _CARTRIDGE_CACHE.pop(key, None)
            if entry is not None:
                _drop_mem_table_safe(_CARTRIDGE_MEM_DB, entry[2])


def get_cached_cartridge_table(parquet_path: str, *, build_fts: bool = True):
    """
    Mount and cache a `.parquet` cartridge in process-shared `memory://` LanceDB
    keyed by `(normalized_path, st_mtime_ns, st_size)` so repeated queries avoid
    re-reading Parquet and rebuilding Tantivy FTS indexes (#155, #196).
    """
    global _CARTRIDGE_MEM_DB, _CARTRIDGE_SEQ
    import pyarrow.dataset as ds

    if not parquet_path or not os.path.isfile(parquet_path):
        if parquet_path:
            invalidate_cartridge_cache(parquet_path)
        return None

    try:
        st = os.stat(parquet_path)
    except OSError:
        invalidate_cartridge_cache(parquet_path)
        return None

    norm_key = os.path.normcase(os.path.abspath(parquet_path))
    with _CARTRIDGE_LOCK:
        cached = _CARTRIDGE_CACHE.get(norm_key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[3]

        if cached is not None:
            _drop_mem_table_safe(_CARTRIDGE_MEM_DB, cached[2])
            _CARTRIDGE_CACHE.pop(norm_key, None)

        if _CARTRIDGE_MEM_DB is None:
            _CARTRIDGE_MEM_DB = lancedb.connect("memory://")

        _CARTRIDGE_SEQ += 1
        digest = hashlib.sha1(norm_key.encode("utf-8")).hexdigest()[:10]
        mem_table_name = f"rom_{_CARTRIDGE_SEQ}_{digest}"
        dataset = ds.dataset(parquet_path)
        tbl = _CARTRIDGE_MEM_DB.create_table(mem_table_name, data=dataset)
        if build_fts and "content" in tbl.schema.names:
            try:
                rebuild_fts_index(tbl, "content")
            except Exception as exc:
                from aim_logging import log_swallowed

                log_swallowed("lance_backend.search_cartridge.rebuild_fts", exc)
        _CARTRIDGE_CACHE[norm_key] = (st.st_mtime_ns, st.st_size, mem_table_name, tbl)
        return tbl


def _extract_row_score(
    row: dict,
    *,
    proper_nouns: list[str] | None = None,
    apply_noun_boost: bool = False,
) -> float:
    """Normalize LanceDB score across hybrid (`score`/`_relevance_score`), FTS (`_score`), and vector (`_distance`) (#196)."""
    if row.get("score") is not None:
        val = float(row["score"])
    elif row.get("_relevance_score") is not None:
        val = float(row["_relevance_score"])
    elif row.get("_score") is not None:
        val = float(row["_score"])
    elif row.get("_distance") is not None:
        val = 1.0 / (1.0 + max(0.0, float(row["_distance"])))
    else:
        val = 0.0

    if apply_noun_boost and proper_nouns and val > 0.0:
        content_low = str(row.get("content", "")).lower()
        if any(pn.lower() in content_low for pn in proper_nouns if pn):
            val *= 1.5
    return val


class VectorBackend:
    def __init__(self, path=None):
        self.path = path or LANCE_DB_PATH
        self.db = lancedb.connect(self.path)
        self.table_name = "fragments"
        self._cached_table = None
        self._cached_versions_sig: tuple[int, int] | None = None

    def _invalidate_table_cache(self) -> None:
        self._cached_table = None
        self._cached_versions_sig = None

    def _versions_signature(self) -> tuple[int, int] | None:
        versions_dir = os.path.join(self.path, f"{self.table_name}.lance", "_versions")
        try:
            st = os.stat(versions_dir)
            return (st.st_mtime_ns, len(os.listdir(versions_dir)))
        except OSError:
            return None

    def ensure_table(self):
        if self._versions_signature() is not None:
            return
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
                    self._invalidate_table_cache()

    def get_table(self):
        sig = self._versions_signature()
        if self._cached_table is not None and sig is not None and sig == self._cached_versions_sig:
            return self._cached_table
        self.ensure_table()
        tbl = self.db.open_table(self.table_name)
        self._cached_table = tbl
        self._cached_versions_sig = self._versions_signature()
        return tbl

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
            self._invalidate_table_cache()
            table = self.get_table()
            current_id = table.count_rows() + 1
            records = self._normalize_fragments(fragments, start_id=current_id)

            if records:
                table.add(records)
                if rebuild_fts:
                    rebuild_fts_index(table, "content")
                self._invalidate_table_cache()
                print(
                    f"[SUCCESS] Added {len(records)} fragments to LanceDB RAM"
                    + (" and rebuilt FTS index." if rebuild_fts else "."),
                    file=sys.stderr,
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
            self._invalidate_table_cache()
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

            if compact_immediate:
                try:
                    table.optimize(cleanup_older_than=timedelta(seconds=0))
                except Exception as exc:
                    from aim_logging import log_swallowed

                    log_swallowed("lance_backend.upsert_fragments.compact_immediate", exc)

            self._invalidate_table_cache()
            total = table.count_rows()
            print(
                f"[SUCCESS] Upserted {len(records)} fragments ({total} total) and rebuilt FTS index once.",
                file=sys.stderr,
            )
            return len(records)

    def compact(self, *, immediate=False):
        """Compact LanceDB manifests under the advisory write lock."""
        with _lance_write_lock(self.path):
            self._invalidate_table_cache()
            tbl = self.get_table()
            retention = timedelta(seconds=0) if immediate else timedelta(minutes=5)
            tbl.optimize(cleanup_older_than=retention)
            self._invalidate_table_cache()
            return True

    def try_compact(self, *, immediate: bool = False) -> tuple[bool, str]:
        """Attempt reader-safe compaction without blocking if another writer holds `.lance.lock` (#188)."""
        with _lance_try_write_lock(self.path) as acquired:
            if not acquired:
                return False, "locked"
            ok = bool(self.compact(immediate=immediate))
            return ok, ("compacted" if ok else "failed")

    def search(self, query_vec, original_query, top_k=10, session_filter=None, session_id=None):
        table = self.get_table()
        effective_session = session_filter if session_filter is not None else session_id

        fts_query, proper_nouns = generate_tantivy_query(original_query)
        reranker = EntityIntersectionReranker(proper_nouns=proper_nouns)
        candidate_limit = max(int(top_k) * 2, min(int(top_k) + 10, 30), 1)

        def execute_query(t):
            boost_needed = False
            if query_vec is not None:
                if fts_query:
                    q = t.search(query_type="hybrid").rerank(reranker)
                    q = q.vector(query_vec).text(fts_query)
                else:
                    # Stopword/symbol/Unicode-only queries produce an empty fts_query;
                    # fall back to pure vector search instead of crashing hybrid search (#196).
                    q = t.search(query_vec, query_type="vector")
                    boost_needed = True
            else:
                if not fts_query:
                    return []
                q = t.search(fts_query, query_type="fts")
                boost_needed = True
            if effective_session:
                q = q.where(f"session_id = {sql_quote(effective_session)}")
            raw_rows = q.limit(candidate_limit).to_list()
            for row in raw_rows:
                row["score"] = _extract_row_score(
                    row,
                    proper_nouns=proper_nouns,
                    apply_noun_boost=boost_needed,
                )
            return raw_rows

        results = execute_query(table)

        # Federated Querying against cached Parquet ROMs (#155, #196)
        active_root = os.path.dirname(os.path.abspath(self.path)) if self.path else AIM_ROOT
        cartridges_dir = os.path.join(active_root, "archive", "cartridges")
        if os.path.isdir(cartridges_dir):
            import glob

            _prune_missing_cartridges_in_dir(cartridges_dir)
            for parquet_file in sorted(glob.glob(os.path.join(cartridges_dir, "*.parquet"))):
                try:
                    t = get_cached_cartridge_table(parquet_file, build_fts=True)
                    if t is None:
                        continue
                    rom_results = execute_query(t)
                    for rr in rom_results:
                        if not rr.get("source_db"):
                            rr["source_db"] = os.path.basename(parquet_file)
                    results.extend(rom_results)
                except Exception as e:
                    traceback.print_exc(file=sys.stderr)
                    print(f"[WARNING] Failed to search ROM {parquet_file}: {e}", file=sys.stderr)

        results.sort(key=lambda x: float(x.get("score", 0.0) or 0.0), reverse=True)
        results = results[:candidate_limit]

        formatted_results = []
        for r in results:
            formatted_results.append({
                "id": r.get("fragment_id", 0),
                "session_id": r.get("session_id", ""),
                "type": r.get("type", ""),
                "content": r.get("content", ""),
                "timestamp": r.get("timestamp", ""),
                "metadata": r.get("metadata", "{}"),
                "parent_id": r.get("parent_id", None),
                "score": float(r.get("score", 0.0) or 0.0),
                "filename": r.get("source_db", ""),
            })
        return formatted_results
