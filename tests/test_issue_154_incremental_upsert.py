import os
import sys

import pytest

AIM_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AIM_CORE_DIR = os.path.join(AIM_ROOT, "joshua_os", ".aim_core")
if AIM_CORE_DIR not in sys.path:
    sys.path.insert(0, AIM_CORE_DIR)

from lance_backend import VectorBackend


def _fragment(session_id, content, frag_type="foundation_knowledge", source_db=None):
    vector = [0.0] * 768
    vector[0] = 1.0
    return {
        "session_id": session_id,
        "type": frag_type,
        "content": content,
        "source_db": source_db or session_id,
        "metadata": "{}",
        "vector": vector,
    }


def _rows(backend):
    return backend.get_table().to_arrow().to_pylist()


def _by_session(rows):
    grouped = {}
    for row in rows:
        grouped.setdefault(row["session_id"], []).append(row)
    return grouped


def test_upsert_replaces_only_incoming_sessions(tmp_path):
    backend = VectorBackend(path=str(tmp_path / "db"))
    backend.upsert_fragments([_fragment("sess-a", "a1"), _fragment("sess-a", "a2")])
    backend.upsert_fragments([_fragment("sess-b", "b1"), _fragment("sess-b", "b2")])

    before = _by_session(_rows(backend))
    b_ids = {row["fragment_id"] for row in before["sess-b"]}

    backend.upsert_fragments([_fragment("sess-a", "a1-updated"), _fragment("sess-a", "a3")])

    after = _by_session(_rows(backend))
    assert set(after) == {"sess-a", "sess-b"}
    assert {row["fragment_id"] for row in after["sess-b"]} == b_ids, "untouched session ids must be stable"
    assert sorted(row["content"] for row in after["sess-a"]) == ["a1-updated", "a3"]
    ids = [row["fragment_id"] for row in _rows(backend)]
    assert len(ids) == len(set(ids)), "fragment ids must stay unique"


def test_upsert_reuses_stable_ids_for_unchanged_chunks(tmp_path):
    backend = VectorBackend(path=str(tmp_path / "db"))
    backend.upsert_fragments([_fragment("sess", "chunk-1"), _fragment("sess", "chunk-2")])
    original = {row["content"]: row["fragment_id"] for row in _rows(backend)}

    backend.upsert_fragments(
        [_fragment("sess", "chunk-1"), _fragment("sess", "chunk-2"), _fragment("sess", "chunk-3")]
    )

    after = {row["content"]: row["fragment_id"] for row in _rows(backend)}
    assert after["chunk-1"] == original["chunk-1"]
    assert after["chunk-2"] == original["chunk-2"]
    assert len(after) == 3
    assert len(set(after.values())) == 3


def test_purge_predicate_removes_extra_rows(tmp_path):
    backend = VectorBackend(path=str(tmp_path / "db"))
    backend.upsert_fragments(
        [
            _fragment("expert-foundry/walkthrough", "foundry", frag_type="expert_knowledge"),
            _fragment("sess-keep", "keep"),
        ]
    )

    def purge(row, incoming):
        return str(row.get("session_id", "")).startswith("expert-foundry/")

    backend.upsert_fragments([_fragment("sess-keep", "keep")], purge_predicate=purge)

    sessions = {row["session_id"] for row in _rows(backend)}
    assert sessions == {"sess-keep"}


def test_upsert_does_not_optimize_in_hot_path(tmp_path, monkeypatch):
    from lancedb.table import LanceTable

    def _boom(*args, **kwargs):
        raise AssertionError("optimize() must not run during upsert")

    monkeypatch.setattr(LanceTable, "optimize", _boom)

    backend = VectorBackend(path=str(tmp_path / "db"))
    backend.upsert_fragments([_fragment("sess", "hot-path")])
    backend.upsert_fragments([_fragment("sess", "hot-path-2")])
    assert {row["content"] for row in _rows(backend)} == {"hot-path-2"}


def test_upsert_empty_purge_leaves_other_rows(tmp_path):
    backend = VectorBackend(path=str(tmp_path / "db"))
    backend.upsert_fragments([_fragment("sess", "keep")])
    backend.upsert_fragments([], purge_predicate=lambda row, incoming: False)
    assert {row["content"] for row in _rows(backend)} == {"keep"}
