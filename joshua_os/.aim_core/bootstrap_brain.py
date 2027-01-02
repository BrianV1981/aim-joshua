#!/usr/bin/env python3
from datetime import datetime, timezone
import glob
import hashlib
import json
import os
import shutil
import sys

current_dir = os.path.dirname(os.path.abspath(__file__))
aim_root = os.path.dirname(current_dir)
if current_dir not in sys.path:
    sys.path.append(current_dir)
if aim_root not in sys.path:
    sys.path.append(aim_root)

from config_utils import AIM_ROOT, CONFIG, PROJECT_ROOT, load_models_config_for_db
from lance_backend import (
    DEFAULT_LANCE_AUTO_COMPACT_FILES,
    VectorBackend,
    inspect_lance_bloat,
    list_lance_tables,
)
from plugins.datajack.forensic_utils import (
    chunk_text,
    get_active_embed_model_id,
    get_embedding,
    has_in_process_provider_override,
)


def _call_get_embedding(text: str, models_config: dict | None = None):
    if models_config is not None:
        try:
            return get_embedding(text, models_config=models_config)
        except TypeError:
            return get_embedding(text)
    return get_embedding(text)


def verify_embedding_engine(models_config: dict | None = None):
    test_text = "Establishing foundation knowledge."
    try:
        vec = _call_get_embedding(test_text, models_config=models_config)
        if vec:
            return True
    except Exception as e:
        print(f"\n[DEBUG] Embedding test failed: {e}", file=sys.stderr)
    print("\n[NOTICE] Semantic Engine Offline (Ollama/Nomic not found).")
    return False


def _is_nonzero_vector(vec) -> bool:
    if not vec or len(vec) != 768:
        return False
    return any(float(v) != 0.0 for v in vec)


def _inspect_existing_vectors(backend) -> tuple[dict, set[str]]:
    """
    Build a lookup of existing non-zero 768-dim vectors keyed strictly by
    `(session_id, sha256, embed_model)` and `(session_id, content, embed_model)`
    plus the set of distinct `embed_model` identifiers present in LanceDB (#130, #157, #195).
    """
    cache: dict = {}
    models_seen: set[str] = set()
    try:
        db = getattr(backend, "db", None)
        table_name = getattr(backend, "table_name", "fragments")
        if db is None or table_name not in list_lance_tables(db):
            return cache, models_seen
        rows = db.open_table(table_name).to_arrow().to_pylist()
    except Exception:
        return cache, models_seen

    for row in rows:
        vec = row.get("vector")
        if not _is_nonzero_vector(vec):
            continue
        sid = str(row.get("session_id") or "")
        content = str(row.get("content") or "")
        row_model = ""
        meta = {}
        try:
            parsed = json.loads(row.get("metadata") or "{}")
            if isinstance(parsed, dict):
                meta = parsed
                row_model = str(meta.get("embed_model") or "").strip()
        except Exception as exc:
            from aim_logging import log_swallowed

            log_swallowed("bootstrap_brain._load_existing_vector_cache", exc)

        if not row_model or row_model.startswith("lexical:"):
            continue

        models_seen.add(row_model)
        vec_f = [float(x) for x in vec]
        if sid and content:
            chunk_sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
            cache[(sid, chunk_sha, row_model)] = vec_f
            cache[(sid, content, row_model)] = vec_f
        if meta.get("sha256") and sid:
            cache[(sid, str(meta["sha256"]), row_model)] = vec_f
    return cache, models_seen


def _load_existing_vector_map(backend) -> dict:
    """Return existing non-zero vectors keyed by `(session_id, sha256, embed_model)` (#195)."""
    cache, _ = _inspect_existing_vectors(backend)
    return cache


def compute_doc_session_id(file_path, frag_type, *, base_dir=None, project_root=None):
    """Build a collision-free, host-path-free session_id and rel_key from repo-relative path."""
    fp_abs = os.path.abspath(file_path)
    proj_abs = os.path.abspath(project_root or PROJECT_ROOT)
    rel_key = None

    try:
        if os.path.commonpath([fp_abs, proj_abs]) == proj_abs:
            rel_key = os.path.relpath(fp_abs, proj_abs).replace("\\", "/")
    except ValueError:
        rel_key = None

    if not rel_key and base_dir:
        base_abs = os.path.abspath(base_dir)
        try:
            if os.path.commonpath([fp_abs, base_abs]) == base_abs:
                sub_rel = os.path.relpath(fp_abs, base_abs).replace("\\", "/")
                root_label = os.path.basename(base_abs.rstrip("/\\")) or "docs"
                rel_key = f"{root_label}/{sub_rel}" if sub_rel != "." else os.path.basename(fp_abs)
        except ValueError:
            rel_key = None

    if not rel_key:
        rel_key = os.path.basename(fp_abs)

    prefix = "foundation" if frag_type == "foundation_knowledge" else "expert"
    return f"{prefix}-{rel_key}", rel_key


def _resolve_auto_compact_threshold(db_path: str | None = None) -> int:
    """Resolve `settings.lance_auto_compact_threshold` (default 200; 0 disables) for `db_path` (#188)."""
    candidate_os_dirs: list[str] = []
    if db_path:
        candidate_os_dirs.append(os.path.dirname(os.path.abspath(db_path)))
    if AIM_ROOT:
        candidate_os_dirs.append(os.path.abspath(AIM_ROOT))
    for os_dir in candidate_os_dirs:
        cfg_file = os.path.join(os_dir, ".aim_core", "CONFIG.json")
        if os.path.isfile(cfg_file):
            try:
                with open(cfg_file, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                settings = (data.get("settings") or {}) if isinstance(data, dict) else {}
                if "lance_auto_compact_threshold" in settings:
                    return max(0, int(settings["lance_auto_compact_threshold"]))
            except Exception as exc:
                from aim_logging import log_swallowed

                log_swallowed("bootstrap_brain._resolve_auto_compact_threshold", exc)
    mem_settings = CONFIG.get("settings", {}) if isinstance(CONFIG, dict) else {}
    if isinstance(mem_settings, dict) and "lance_auto_compact_threshold" in mem_settings:
        try:
            return max(0, int(mem_settings["lance_auto_compact_threshold"]))
        except (TypeError, ValueError) as exc:
            from aim_logging import log_swallowed

            log_swallowed("bootstrap_brain._resolve_auto_compact_threshold.mem", exc)
    return DEFAULT_LANCE_AUTO_COMPACT_FILES


def _maybe_auto_compact_after_index(backend: VectorBackend) -> None:
    """Run reader-safe (5-minute retention) compaction only when fragment count exceeds threshold (#188)."""
    threshold = _resolve_auto_compact_threshold(backend.path)
    if threshold <= 0:
        return
    bloat = inspect_lance_bloat(backend.path, file_warn_threshold=threshold, mb_warn_threshold=0.0)
    if bloat["file_count"] < threshold:
        return
    try:
        compacted, status = backend.try_compact(immediate=False)
        if compacted:
            after = inspect_lance_bloat(backend.path, file_warn_threshold=threshold, mb_warn_threshold=0.0)
            print(
                f"[AUTO-COMPACT] Compacted LanceDB fragments ({bloat['file_count']} -> {after['file_count']} files; "
                "5-minute live-reader manifest retention preserved).",
                file=sys.stderr,
            )
        elif status == "locked":
            print(
                f"[NOTICE] LanceDB has {bloat['file_count']} files (threshold {threshold}), "
                "skipped auto-compaction because another writer holds .lance.lock. Run './aim clean' when idle.",
                file=sys.stderr,
            )
    except Exception as exc:
        from aim_logging import log_swallowed

        log_swallowed("bootstrap_brain._maybe_auto_compact_after_index", exc)
def _abort_before_mutation_on_missing_vectors(zero_stats: dict, *, lexical_only: bool) -> None:
    """Abort immediately BEFORE `upsert_fragments()` if any chunk lacked a non-zero embedding (#195)."""
    if zero_stats.get("zero_skipped") and not lexical_only:
        print(
            f"\n[ERROR] Aborting before mutating LanceDB: refused to write "
            f"{zero_stats['zero_skipped']} zero-vector fragment(s) while "
            "the embedding provider is offline or returned an error.",
            file=sys.stderr,
        )
        print(
            "        Existing LanceDB rows were left untouched. "
            "Start your embedding provider and re-run './aim index', "
            "or pass --allow-lexical-only for FTS-only indexing.",
            file=sys.stderr,
        )
        sys.exit(1)


def bootstrap_foundation(
    target_dir=None,
    *,
    db_path=None,
    seed_default_lance=False,
    allow_lexical_only=False,
    reembed=False,
):
    models_cfg = None
    if not seed_default_lance and db_path and not has_in_process_provider_override():
        models_cfg = load_models_config_for_db(db_path, fallback_to_defaults=False)

    if seed_default_lance:
        embeddings_active = False
    elif models_cfg is not None:
        try:
            embeddings_active = verify_embedding_engine(models_cfg)
        except TypeError:
            embeddings_active = verify_embedding_engine()
    else:
        embeddings_active = verify_embedding_engine()

    # Issue #156 / #195: never write zero-vector fragments or purge edited chunks during an offline run.
    # Seed assets (default_lance) are the only intentional lexical-only build.
    lexical_only = allow_lexical_only or seed_default_lance
    active_embed_model = "lexical:seed" if seed_default_lance else get_active_embed_model_id(models_cfg)
    zero_stats = {"zero_skipped": 0}
    print("\n--- A.I.M. BRAIN BOOTSTRAP ---")
    if not embeddings_active and not lexical_only:
        print(
            "[WARNING] Embedding engine offline — refusing to write zero-vector fragments. "
            "Start your embedding provider, or pass --allow-lexical-only for FTS-only indexing.",
            file=sys.stderr,
        )
        if reembed:
            print(
                "[ERROR] Cannot run '--reembed' while the embedding provider is offline. "
                "Existing LanceDB rows were left untouched.",
                file=sys.stderr,
            )
            sys.exit(1)

    if seed_default_lance:
        default_dir = db_path or os.path.join(AIM_ROOT, "assets", "default_lance")
        if os.path.exists(default_dir):
            shutil.rmtree(default_dir)
        os.makedirs(default_dir, exist_ok=True)
        backend = VectorBackend(path=default_dir)
        existing_vectors = {}
    else:
        backend = VectorBackend(path=db_path) if db_path else VectorBackend()
        cached_vectors, existing_models = _inspect_existing_vectors(backend)
        if not lexical_only and not reembed and existing_models:
            mismatched = sorted(m for m in existing_models if m != active_embed_model)
            if mismatched:
                print(
                    f"\n[ERROR] Embedding model changed from {', '.join(mismatched)} to {active_embed_model}. "
                    "Refusing to mix incompatible 768-dim vector spaces.",
                    file=sys.stderr,
                )
                print(
                    "        Re-run './aim index --reembed' to rebuild all vectors cleanly.",
                    file=sys.stderr,
                )
                sys.exit(1)
        existing_vectors = {} if reembed else cached_vectors

    pending_fragments = []
    new_fragments = 0

    if target_dir:
        print(f"[1/1] Syncing Custom Target Directory: {target_dir}...")
        pattern = os.path.join(target_dir, "**", "*.md")
        seen_custom = set()
        for file_path in sorted(glob.glob(pattern, recursive=True)):
            abs_fp = os.path.abspath(file_path)
            if abs_fp in seen_custom or "memory/archive" in file_path:
                continue
            seen_custom.add(abs_fp)
            new_fragments += index_file(
                backend,
                file_path,
                "expert_knowledge",
                ingest_only=False,
                use_embeddings=embeddings_active,
                collector=pending_fragments,
                base_dir=target_dir,
                existing_vectors=existing_vectors,
                allow_lexical_only=lexical_only,
                stats=zero_stats,
                embed_model=active_embed_model,
                models_config=models_cfg,
            )

        _abort_before_mutation_on_missing_vectors(zero_stats, lexical_only=lexical_only)
        if pending_fragments and (embeddings_active or lexical_only):
            backend.upsert_fragments(
                pending_fragments,
                purge_predicate=lambda row, incoming: row.get("session_id") in incoming,
                compact_immediate=seed_default_lance,
            )
    else:
        if seed_default_lance:
            foundation_targets = [
                os.path.join(PROJECT_ROOT, "AGENTS.md"),
                os.path.join(AIM_ROOT, "joshua_os_docs", "**", "*.md"),
            ]
        else:
            foundation_targets = [
                os.path.join(PROJECT_ROOT, "AGENTS.md"),
                os.path.join(PROJECT_ROOT, "VESSEL.md"),
                os.path.join(PROJECT_ROOT, "artifacts", "AUDIT_*.md"),
                os.path.join(PROJECT_ROOT, "memory-wiki", "**", "*.md"),
                os.path.join(AIM_ROOT, "joshua_os_docs", "**", "*.md"),
                os.path.join(AIM_ROOT, "memory-wiki", "**", "*.md"),
            ]

        foundry_dir = os.path.join(AIM_ROOT, "foundry")

        print("[1/2] Syncing Foundation Knowledge...")
        seen_files = set()
        for pattern in foundation_targets:
            for file_path in sorted(glob.glob(pattern, recursive=True)):
                abs_fp = os.path.abspath(file_path)
                if abs_fp in seen_files or "memory/archive" in file_path:
                    continue
                seen_files.add(abs_fp)
                new_fragments += index_file(
                    backend,
                    file_path,
                    "foundation_knowledge",
                    ingest_only=False,
                    use_embeddings=embeddings_active,
                    collector=pending_fragments,
                    existing_vectors=existing_vectors,
                    allow_lexical_only=lexical_only,
                    stats=zero_stats,
                    embed_model=active_embed_model,
                    models_config=models_cfg,
                )

        print("[2/2] Melting down Foundry materials into Engrams...")
        if os.path.exists(foundry_dir):
            for root, _, files in sorted(os.walk(foundry_dir)):
                for file in sorted(files):
                    if file.endswith((".md", ".markdown", ".txt", ".py", ".rs", ".js", ".ts", ".rst")):
                        file_path = os.path.join(root, file)
                        new_fragments += index_file(
                            backend,
                            file_path,
                            "expert_knowledge",
                            ingest_only=True,
                            use_embeddings=embeddings_active,
                            collector=pending_fragments,
                            existing_vectors=existing_vectors,
                            allow_lexical_only=lexical_only,
                            stats=zero_stats,
                            embed_model=active_embed_model,
                            models_config=models_cfg,
                        )

        def _full_refresh_purge(row, incoming):
            if row.get("type") == "foundation_knowledge":
                return True
            sid = str(row.get("session_id") or "")
            if sid in incoming:
                return True
            if sid.startswith("expert-joshua_os/foundry/") or sid.startswith("expert-foundry/"):
                return True
            if sid == "expert-README.md" and row.get("source_db") == "live_session":
                return True
            return False

        _abort_before_mutation_on_missing_vectors(zero_stats, lexical_only=lexical_only)
        if pending_fragments and (embeddings_active or lexical_only):
            backend.upsert_fragments(
                pending_fragments,
                purge_predicate=_full_refresh_purge,
                compact_immediate=seed_default_lance,
            )

    try:
        table = backend.get_table()
        total_in_db = table.count_rows()
    except Exception:
        total_in_db = 0

    if seed_default_lance:
        lock_path = os.path.join(backend.path, ".lance.lock")
        if os.path.exists(lock_path):
            try:
                os.unlink(lock_path)
            except OSError as exc:
                from aim_logging import log_swallowed

                log_swallowed("bootstrap_brain.unlock_cleanup", exc)
    else:
        _maybe_auto_compact_after_index(backend)

    print("\n[SUCCESS] Bootstrap complete.")
    print(f"      -> New Fragments:   {new_fragments}")
    print(f"      -> Total Brain Size: {total_in_db} fragments")


def index_file(
    backend,
    file_path,
    frag_type,
    ingest_only=False,
    use_embeddings=True,
    collector=None,
    base_dir=None,
    existing_vectors=None,
    allow_lexical_only=False,
    stats=None,
    embed_model=None,
    models_config=None,
):
    filename = os.path.basename(file_path)
    try:
        fsize = os.path.getsize(file_path)
    except Exception:
        return 0

    if fsize == 0:
        if not ingest_only:
            print(f"  [SKIP] {filename} (Empty file)")
        return 0

    session_id, rel_key = compute_doc_session_id(file_path, frag_type, base_dir=base_dir)
    print(f"  -> {rel_key} ({fsize / 1024:.1f} KB)")
    if existing_vectors is None:
        existing_vectors = _load_existing_vector_map(backend)
    active_model = embed_model or get_active_embed_model_id(models_config)

    try:
        with open(file_path, "r", errors="ignore", encoding="utf-8") as f:
            content = f.read()

        chunks = chunk_text(content)
        now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        fragments = []
        file_zero_skipped = 0
        for i, chunk in enumerate(chunks):
            chunk_sha = hashlib.sha256(chunk.encode("utf-8")).hexdigest()
            cached_vec = existing_vectors.get((session_id, chunk_sha, active_model)) or existing_vectors.get(
                (session_id, chunk, active_model)
            )
            if _is_nonzero_vector(cached_vec):
                vec = cached_vec
            elif use_embeddings:
                vec = _call_get_embedding(chunk, models_config=models_config)
            else:
                vec = None

            # Issue #156 / #195: never persist zero-vector fragments or partially overwrite files.
            if not _is_nonzero_vector(vec):
                if allow_lexical_only:
                    vec = [0.0] * 768
                else:
                    file_zero_skipped += 1
                    if stats is not None:
                        stats["zero_skipped"] = stats.get("zero_skipped", 0) + 1
                    continue

            recorded_model = active_model if _is_nonzero_vector(vec) else "lexical:zero"
            fragments.append({
                "session_id": session_id,
                "type": frag_type,
                "content": chunk,
                "timestamp": now_iso,
                "metadata": json.dumps(
                    {
                        "source": rel_key,
                        "filename": filename,
                        "chunk": i,
                        "total": len(chunks),
                        "sha256": chunk_sha,
                        "embed_model": recorded_model,
                        "embed_dim": 768,
                    }
                ),
                "source_db": rel_key,
                "vector": [float(x) for x in vec],
            })

        if file_zero_skipped > 0 and not allow_lexical_only:
            return 0

        if fragments:
            if collector is not None:
                collector.extend(fragments)
            else:
                backend.upsert_fragments(
                    fragments,
                    purge_predicate=lambda row, incoming: row.get("session_id") in incoming,
                )
        return len(fragments)
    except Exception as e:
        print(f"    [SKIP] {rel_key}: {e}")
        return 0


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="A.I.M. Brain Bootstrap")
    parser.add_argument("--dir", type=str, help="Target directory to ingest into the brain")
    parser.add_argument(
        "--seed-default-lance",
        action="store_true",
        help="Rebuild joshua_os/assets/default_lance from universal OS docs",
    )
    parser.add_argument(
        "--allow-lexical-only",
        action="store_true",
        help="Allow FTS-only indexing with zero-vector fragments when embeddings are offline",
    )
    parser.add_argument(
        "--reembed",
        "--rebuild",
        dest="reembed",
        action="store_true",
        help="Force re-embedding all chunks and allow switching embedding models (#195, #157)",
    )
    args = parser.parse_args()
    bootstrap_foundation(
        target_dir=args.dir,
        seed_default_lance=args.seed_default_lance,
        allow_lexical_only=args.allow_lexical_only,
        reembed=args.reembed,
    )
