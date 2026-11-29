#!/usr/bin/env python3
"""Issue #154 benchmark: full-table overwrite vs incremental delete+add upsert.

Not collected by pytest (filename does not start with ``test_``). Run manually:

    python3 artifacts/bench_issue_154.py 1000 10000 50000
"""

import os
import sys
import tempfile
import time

import numpy as np
import pyarrow as pa

AIM_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AIM_CORE_DIR = os.path.join(AIM_ROOT, "joshua_os", ".aim_core")
if AIM_CORE_DIR not in sys.path:
    sys.path.insert(0, AIM_CORE_DIR)

from lance_backend import FRAGMENT_SCHEMA, VectorBackend, rebuild_fts_index  # noqa: E402


def _seed_counts(total, sessions=10):
    base, remainder = divmod(total, sessions)
    return [base + (1 if i < remainder else 0) for i in range(sessions)]


def _seed(backend, total, sessions=10):
    counts = _seed_counts(total, sessions)
    session_ids, types, contents, source_dbs = [], [], [], []
    for sidx, count in enumerate(counts):
        sid = f"session-{sidx:02d}"
        for i in range(count):
            session_ids.append(sid)
            types.append("foundation_knowledge")
            contents.append(f"chunk {sidx}-{i}")
            source_dbs.append(sid)
    n = len(session_ids)
    vectors = np.ones((n, 768), dtype=np.float32)
    now = "2026-01-01T00:00:00Z"
    table = pa.table(
        {
            "fragment_id": pa.array(range(1, n + 1), type=pa.int64()),
            "session_id": pa.array(session_ids),
            "type": pa.array(types),
            "content": pa.array(contents),
            "timestamp": pa.array([now] * n),
            "metadata": pa.array(["{}"] * n),
            "parent_id": pa.array([None] * n, type=pa.int64()),
            "source_db": pa.array(source_dbs),
            "vector": pa.FixedSizeListArray.from_arrays(pa.array(vectors.ravel()), 768),
        },
        schema=FRAGMENT_SCHEMA,
    )
    backend.db.create_table(backend.table_name, data=table, schema=FRAGMENT_SCHEMA, mode="overwrite")
    return counts


def _incoming(count):
    vector = [1.0] * 768
    return [
        {
            "session_id": "session-00",
            "type": "foundation_knowledge",
            "content": f"chunk 0-{i}",
            "source_db": "session-00",
            "metadata": "{}",
            "vector": vector,
        }
        for i in range(count[0])
    ]


def _old_upsert(backend, fragments):
    existing = backend.get_table().to_arrow().to_pylist()
    incoming = {f["session_id"] for f in fragments}
    surviving = [r for r in existing if r.get("session_id") not in incoming]
    start = max((int(r["fragment_id"]) for r in surviving), default=0) + 1
    now = "2026-01-01T00:00:00Z"
    new = []
    for idx, frag in enumerate(fragments):
        new.append(
            {
                "fragment_id": start + idx,
                "session_id": frag["session_id"],
                "type": frag["type"],
                "content": frag["content"],
                "timestamp": now,
                "metadata": frag["metadata"],
                "parent_id": None,
                "source_db": frag["source_db"],
                "vector": [float(x) for x in frag["vector"]],
            }
        )
    backend.db.create_table(
        backend.table_name, data=surviving + new, schema=FRAGMENT_SCHEMA, mode="overwrite"
    )
    rebuild_fts_index(backend.get_table(), "content")


def run(total, run_old=True):
    with tempfile.TemporaryDirectory() as tmp:
        backend = VectorBackend(path=os.path.join(tmp, "db"))
        counts = _seed(backend, total)
        incoming = _incoming(counts)

        if run_old:
            start = time.perf_counter()
            _old_upsert(backend, incoming)
            old_s = time.perf_counter() - start
        else:
            old_s = None

        start = time.perf_counter()
        backend.upsert_fragments(incoming)
        new_s = time.perf_counter() - start
        rows = backend.get_table().count_rows()

    old_txt = f"{old_s:.3f}s" if old_s is not None else "skipped"
    print(f"{total:>6} rows | old(full overwrite): {old_txt:>9} | new(incremental): {new_s:.3f}s | rows after: {rows}")


if __name__ == "__main__":
    sizes = [int(arg) for arg in sys.argv[1:]] or [1000, 10000]
    print("Issue #154 upsert benchmark (one session re-indexed)")
    for size in sizes:
        run(size, run_old=size <= 10000)
