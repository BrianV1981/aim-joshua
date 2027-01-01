#!/usr/bin/env python3
"""LanceDB MCP server with strict per-project isolation (Issue #141).

The server *code* may live in one shared, versioned engine
(``~/.aim/engine``), but the *database* is always resolved from the active
workspace and the call fails closed when that project has no index. It never
borrows another project's memory.
"""
import glob
import traceback
import subprocess
import sys
import os
import re
import time
import urllib.parse

# --- VENV SELF-BOOTSTRAP ---
_current_dir = os.path.dirname(os.path.abspath(__file__))
_os_root = os.path.dirname(_current_dir)
_venv_py = (
    os.path.join(_os_root, "venv", "Scripts", "python.exe")
    if os.name == "nt"
    else os.path.join(_os_root, "venv", "bin", "python3")
)
if (
    __name__ == "__main__"
    and os.path.isfile(_venv_py)
    and os.path.abspath(sys.executable) != os.path.abspath(_venv_py)
):
    if os.name == "nt":
        sys.exit(subprocess.call([_venv_py] + sys.argv))
    else:
        os.execv(_venv_py, [_venv_py] + sys.argv)

from fastmcp import FastMCP, Context

# Create the MCP server
mcp = FastMCP("LanceDB Search Server")
_SERVER_TRANSPORT = "stdio"
ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def validate_loopback_host(host: str) -> str:
    """Enforce localhost-only binding for the optional shared HTTP MCP daemon (#188)."""
    cleaned = (host or "").strip().lower()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if cleaned not in ALLOWED_LOOPBACK_HOSTS:
        raise ValueError(
            f"Refusing non-loopback host '{host}': shared MCP HTTP daemon binds strictly to loopback "
            "(127.0.0.1, localhost, or ::1)."
        )
    return cleaned


def _uri_to_local_path(uri: str) -> str:
    """Convert a file:// URI (including Windows drive letters and %20 escapes) into a local filesystem path."""
    if not uri:
        return ""
    if not uri.startswith("file://"):
        return uri
    parsed = urllib.parse.urlparse(uri)
    path = urllib.parse.unquote(parsed.path or "")
    if parsed.netloc and parsed.netloc.lower() != "localhost":
        path = f"//{parsed.netloc}{path}"
    if re.match(r"^/[A-Za-z]:(/|$)", path):
        path = path[1:]
    return path


def _is_home_or_fs_root(path_str: str) -> bool:
    """Return True if path_str resolves to the user's HOME directory or a filesystem/drive root."""
    if not path_str:
        return True
    norm = os.path.abspath(os.path.expanduser(path_str)).rstrip("/\\")
    if not norm or re.match(r"^[A-Za-z]:$", norm):
        return True
    home_norm = os.path.abspath(os.path.expanduser("~")).rstrip("/\\")
    if (norm.lower() == home_norm.lower()) if os.name == "nt" else (norm == home_norm):
        return True
    abs_raw = os.path.abspath(path_str)
    return os.path.dirname(abs_raw) == abs_raw


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _extract_http_workspace() -> tuple[bool, str | None]:
    """Inspect active FastMCP HTTP request headers/query params when running over Streamable-HTTP/SSE (#188)."""
    is_http = _SERVER_TRANSPORT != "stdio"
    headers: dict = {}
    req = None
    try:
        from fastmcp.server.dependencies import get_http_headers, get_http_request

        try:
            headers = get_http_headers() or {}
        except Exception as exc:
            from aim_logging import log_swallowed

            log_swallowed("mcp_lancedb._extract_http_workspace.headers", exc)
        try:
            req = get_http_request()
        except RuntimeError:
            req = None
        except Exception as exc:
            from aim_logging import log_swallowed

            log_swallowed("mcp_lancedb._extract_http_workspace.request", exc)
    except Exception as exc:
        from aim_logging import log_swallowed

        log_swallowed("mcp_lancedb._extract_http_workspace.import", exc)

    if req is not None or headers:
        is_http = True

    norm_headers = {str(k).lower(): str(v).strip() for k, v in headers.items() if v}
    for h_key in ("x-aim-workspace", "x-workspace-root", "x-mcp-workspace"):
        val = norm_headers.get(h_key)
        if val:
            return is_http, _uri_to_local_path(val)

    raw_folders = norm_headers.get("x-workspace-folders")
    if raw_folders:
        if raw_folders.startswith("["):
            try:
                import json

                parsed = json.loads(raw_folders)
                if isinstance(parsed, list) and parsed:
                    first = parsed[0]
                    uri = first.get("uri", "") if isinstance(first, dict) else str(first)
                    if uri:
                        return is_http, _uri_to_local_path(uri)
            except Exception as exc:
                from aim_logging import log_swallowed

                log_swallowed("mcp_lancedb._extract_http_workspace.folders_json", exc)
        else:
            return is_http, _uri_to_local_path(raw_folders)

    if req is not None:
        try:
            q_ws = req.query_params.get("workspace", "").strip()
            if q_ws:
                return is_http, _uri_to_local_path(q_ws)
        except Exception as exc:
            from aim_logging import log_swallowed

            log_swallowed("mcp_lancedb._extract_http_workspace.query_param", exc)

    return is_http, None


def _resolve_workspace(ctx: Context = None, explicit_workspace: str | None = None) -> str:
    """Resolve the active project workspace from explicit arg, MCP payload, HTTP headers, or stdio env/cwd."""
    if explicit_workspace and explicit_workspace.strip():
        return _uri_to_local_path(explicit_workspace.strip())

    workspace_path = None

    if ctx and hasattr(ctx, "request_context"):
        session = getattr(ctx.request_context, "session", None)
        client_params = getattr(session, "client_params", None) if session else None
        if client_params:
            extra = getattr(client_params, "model_extra", None) or {}
            if isinstance(extra, dict):
                folders = extra.get("workspaceFolders") or []
                if folders and len(folders) > 0:
                    first = folders[0]
                    uri = first.get("uri", "") if isinstance(first, dict) else getattr(first, "uri", "")
                    if uri:
                        workspace_path = _uri_to_local_path(uri)
                if not workspace_path and extra.get("rootUri"):
                    workspace_path = _uri_to_local_path(str(extra["rootUri"]))

    is_http, http_ws = _extract_http_workspace()
    if not workspace_path and http_ws:
        workspace_path = http_ws

    if not workspace_path:
        # Shared HTTP daemon mode MUST NEVER fall back to daemon startup cwd or AIM_WORKSPACE_ROOT (#188, #141).
        if is_http:
            return ""
        env_ws = os.environ.get("AIM_WORKSPACE_ROOT", "").strip()
        if env_ws:
            workspace_path = _uri_to_local_path(env_ws)
        else:
            workspace_path = os.getcwd()

    return workspace_path


def _discover_subfolder_dbs(workspace_path: str) -> list[tuple[str, str]]:
    subfolder_dbs: list[tuple[str, str]] = []
    if not workspace_path or not os.path.isdir(workspace_path):
        return subfolder_dbs
    for entry in sorted(os.listdir(workspace_path)):
        sub_db = os.path.join(workspace_path, entry, "joshua_os", "memory_lance")
        if os.path.isdir(sub_db):
            subfolder_dbs.append((entry, sub_db))
    return subfolder_dbs


def _resolve_db_path(workspace_path: str) -> tuple[str | None, list[tuple[str, str]], str | None]:
    """Return ``(db_path, subfolder_dbs, error)`` with strict project isolation."""
    explicit = os.environ.get("AIM_MEMORY_DB", "").strip()
    if explicit:
        db_path = os.path.normpath(os.path.abspath(os.path.expanduser(explicit)))
        if os.path.isdir(db_path):
            return db_path, [], None
        return None, [], f"AIM_MEMORY_DB points to a missing directory: {db_path}"

    if not workspace_path or _is_home_or_fs_root(workspace_path):
        return (
            None,
            [],
            f"No project workspace detected (resolved to '{workspace_path}', which is $HOME or a filesystem root).",
        )

    local_db = os.path.normpath(os.path.join(workspace_path, "joshua_os", "memory_lance"))
    if os.path.isdir(local_db):
        return local_db, [], None

    if _env_flag("AIM_UMBRELLA_SCAN"):
        subfolder_dbs = _discover_subfolder_dbs(workspace_path)
        if subfolder_dbs:
            return None, subfolder_dbs, None

    return None, [], f"No project memory DB found at {local_db}"


def _fail_closed(workspace_path: str | None, reason: str) -> str:
    expected = (
        os.path.join(workspace_path, "joshua_os", "memory_lance")
        if workspace_path
        else "<project>/joshua_os/memory_lance"
    )
    return (
        "[NO PROJECT MEMORY DB]\n"
        f"Reason:    {reason}\n"
        f"Workspace: {workspace_path or '(none)'}\n"
        f"Expected:  {expected}\n"
        "This server never borrows another project's database.\n"
        "Fix: cd into the project and run `./aim init` or `./aim index`, "
        "or set AIM_MEMORY_DB=/absolute/path/to/joshua_os/memory_lance."
    )


def _format_relative_age(mtime: float, now: float | None = None) -> str:
    """Format a filesystem mtime as a compact human-readable relative age."""
    ref = time.time() if now is None else now
    delta = max(0, int(ref - mtime))
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{delta // 60}m ago"
    if delta < 86400:
        return f"{delta // 3600}h ago"
    return f"{delta // 86400}d ago"


def _latest_mtime_under(
    path: str,
    *,
    suffixes: tuple[str, ...] | None = None,
    ignore_names: tuple[str, ...] = (".lance.lock",),
) -> float | None:
    if not path or not os.path.exists(path):
        return None
    if os.path.isfile(path):
        if os.path.basename(path) in ignore_names:
            return None
        try:
            return os.path.getmtime(path)
        except OSError:
            return None
    newest: float | None = None
    ignored_set = set(ignore_names or ())
    has_only_ignored = False
    try:
        for root, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d not in (".git", "venv", "node_modules", "__pycache__")]
            for fname in files:
                if fname in ignored_set or fname.endswith(".tmp"):
                    has_only_ignored = True
                    continue
                if suffixes and not fname.lower().endswith(suffixes):
                    continue
                fp = os.path.join(root, fname)
                try:
                    mt = os.path.getmtime(fp)
                    if newest is None or mt > newest:
                        newest = mt
                except OSError as exc:
                    from aim_logging import log_swallowed

                    log_swallowed("mcp_lancedb._newest_mtime_in_paths.file", exc)
    except OSError:
        return None
    if newest is None and not has_only_ignored and not suffixes:
        try:
            newest = os.path.getmtime(path)
        except OSError:
            return None
    return newest


def _count_lance_rows(db_path: str) -> int | None:
    """Return indexed chunk count when a real LanceDB table exists; None for empty/mock dirs (#187, #196)."""
    if not db_path or not os.path.isdir(db_path):
        return None
    try:
        has_table = any(name.endswith(".lance") for name in os.listdir(db_path))
    except OSError:
        return None
    if not has_table:
        return None
    try:
        if _current_dir not in sys.path:
            sys.path.insert(0, _current_dir)
        from lance_backend import get_cached_vector_backend, list_lance_tables

        backend = get_cached_vector_backend(db_path)
        if backend.table_name in list_lance_tables(backend.db):
            return int(backend.get_table().count_rows())
    except Exception:
        return None
    return None


def _count_history_sessions(db_path: str | None) -> int | None:
    """Return archived session count from `<os_dir>/archive/history.db` read-only (#186)."""
    if not db_path:
        return None
    norm = os.path.normpath(os.path.abspath(db_path))
    os_dir = os.path.dirname(norm)
    if os.path.basename(norm) != "memory_lance" and not os.path.isdir(os.path.join(os_dir, ".aim_core")):
        return None
    hist_db = os.path.join(os_dir, "archive", "history.db")
    if not os.path.isfile(hist_db):
        return None
    conn = None
    try:
        if _current_dir not in sys.path:
            sys.path.insert(0, _current_dir)
        from blackbox_vault import connect_history_db

        conn = connect_history_db(hist_db, readonly=True)
        row = conn.execute("SELECT COUNT(*) FROM history").fetchone()
        return int(row[0]) if row is not None else 0
    except Exception:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception as exc:
                from aim_logging import log_swallowed

                log_swallowed("mcp_lancedb._count_history_sessions.close", exc)


def _get_db_freshness(
    db_path: str | None,
    workspace_path: str | None = None,
    *,
    stale_grace_seconds: int = 300,
) -> dict:
    """Collect lightweight (<5ms) freshness, session count & bloat metadata against indexed docs (#187, #196, #186, #188)."""
    meta = {
        "chunks": None,
        "sessions": None,
        "indexed_age": None,
        "stale": False,
        "files": None,
        "size_mb": None,
        "bloated": False,
    }
    if not db_path or not os.path.isdir(db_path):
        return meta

    db_mtime = _latest_mtime_under(db_path, ignore_names=(".lance.lock",))
    if db_mtime is not None:
        meta["indexed_age"] = _format_relative_age(db_mtime)

    meta["chunks"] = _count_lance_rows(db_path)
    meta["sessions"] = _count_history_sessions(db_path)
    try:
        if _current_dir not in sys.path:
            sys.path.insert(0, _current_dir)
        from lance_backend import inspect_lance_bloat

        bloat = inspect_lance_bloat(db_path)
        meta["files"] = bloat["file_count"]
        meta["size_mb"] = bloat["size_mb"]
        meta["bloated"] = bloat["bloated"]
    except Exception as exc:
        from aim_logging import log_swallowed

        log_swallowed("mcp_lancedb._get_db_freshness.bloat", exc)

    ws = workspace_path
    if not ws:
        norm = os.path.normpath(db_path)
        if os.path.basename(norm) == "memory_lance" and os.path.basename(os.path.dirname(norm)) == "joshua_os":
            ws = os.path.dirname(os.path.dirname(norm))

    if ws and db_mtime is not None:
        doc_mtimes: list[float] = []
        agents_md = os.path.join(ws, "AGENTS.md")
        mt_agents = _latest_mtime_under(agents_md)
        if mt_agents is not None:
            doc_mtimes.append(mt_agents)

        for audit_doc in glob.glob(os.path.join(ws, "artifacts", "AUDIT_*.md")):
            mt_audit = _latest_mtime_under(audit_doc)
            if mt_audit is not None:
                doc_mtimes.append(mt_audit)

        for md_dir in (
            os.path.join(ws, "memory-wiki"),
            os.path.join(ws, "joshua_os", "joshua_os_docs"),
            os.path.join(ws, "joshua_os", "memory-wiki"),
        ):
            mt_dir = _latest_mtime_under(md_dir, suffixes=(".md",))
            if mt_dir is not None:
                doc_mtimes.append(mt_dir)

        foundry_dir = os.path.join(ws, "joshua_os", "foundry")
        mt_foundry = _latest_mtime_under(
            foundry_dir,
            suffixes=(".md", ".markdown", ".txt", ".py", ".rs", ".js", ".ts", ".rst"),
        )
        if mt_foundry is not None:
            doc_mtimes.append(mt_foundry)

        if doc_mtimes and max(doc_mtimes) > (db_mtime + stale_grace_seconds):
            meta["stale"] = True

    return meta


def _record_mcp_telemetry(
    *,
    query: str,
    hits: int,
    latency_ms: int,
    db_path: str | None,
    workspace_path: str | None,
    top_k: int,
    top_score: float = 0.0,
    fail_closed: bool = False,
) -> None:
    try:
        if _current_dir not in sys.path:
            sys.path.insert(0, _current_dir)
        from mcp_telemetry import record_query

        record_query(
            via="mcp",
            query=query,
            hits=hits,
            latency_ms=latency_ms,
            db_path=db_path,
            project=workspace_path if workspace_path and not _is_home_or_fs_root(workspace_path) else None,
            top_k=top_k,
            top_score=top_score,
            mode="hybrid",
            fail_closed=fail_closed,
        )
    except Exception as exc:
        from aim_logging import log_swallowed

        log_swallowed("mcp_lancedb.search_lancedb.telemetry", exc)


def _execute_memory_search(
    query: str,
    top_k: int = 10,
    include_sessions: bool = True,
    workspace_path: str | None = None,
    ctx: Context = None,
) -> str:
    t0 = time.perf_counter()
    resolved_ws = _resolve_workspace(ctx, explicit_workspace=workspace_path)
    db_path, subfolder_dbs, error = _resolve_db_path(resolved_ws)
    if error:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        _record_mcp_telemetry(
            query=query,
            hits=0,
            latency_ms=elapsed_ms,
            db_path=None,
            workspace_path=resolved_ws,
            top_k=top_k,
            fail_closed=True,
        )
        return _fail_closed(resolved_ws, error)

    # One shared engine: always import the code that is actually running this server.
    if _current_dir not in sys.path:
        sys.path.insert(0, _current_dir)

    try:
        from retriever import perform_search

        extra_kw = {} if include_sessions else {"include_sessions": False}
        if subfolder_dbs:
            results = []
            for sub_name, sub_db in subfolder_dbs:
                sub_hits = perform_search(query, top_k=top_k, db_path=sub_db, **extra_kw) or []
                for hit in sub_hits:
                    hit_copy = dict(hit)
                    orig_src = hit_copy.get("filename") or hit_copy.get("source_db") or hit_copy.get("session_id") or "Unknown"
                    hit_copy["filename"] = f"[{sub_name}] {orig_src}"
                    results.append(hit_copy)
            results.sort(key=lambda r: r.get("score", 0.0), reverse=True)
            results = results[:top_k]
            db_label = "[umbrella] " + ", ".join(name for name, _ in subfolder_dbs)
            freshness = {"chunks": None, "sessions": None, "indexed_age": None, "stale": False, "bloated": False}
        else:
            results = perform_search(query, top_k=top_k, db_path=db_path, **extra_kw)
            db_label = db_path
            freshness = _get_db_freshness(db_path, workspace_path=resolved_ws)

        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        top_score = max((float(r.get("score", 0.0) or 0.0) for r in (results or [])), default=0.0)
        _record_mcp_telemetry(
            query=query,
            hits=len(results or []),
            latency_ms=elapsed_ms,
            db_path=db_path or db_label,
            workspace_path=resolved_ws,
            top_k=top_k,
            top_score=top_score,
            fail_closed=False,
        )

        meta_parts = [f"DB: {db_label}"]
        if freshness.get("chunks") is not None:
            meta_parts.append(f"Chunks: {freshness['chunks']}")
        if include_sessions and freshness.get("sessions") is not None:
            meta_parts.append(f"Sessions: {freshness['sessions']}")
        if freshness.get("indexed_age"):
            meta_parts.append(f"Indexed: {freshness['indexed_age']}")
        provenance_line = " | ".join(meta_parts)
        stale_note = (
            "[NOTE] Project docs updated after last index — run './aim index' to refresh.\n"
            if freshness.get("stale")
            else ""
        )
        bloat_note = (
            f"[NOTE] LanceDB fragment bloat detected ({freshness.get('files')} files, "
            f"{float(freshness.get('size_mb') or 0.0):.2f} MB) — run './aim clean' for reader-safe compaction.\n"
            if freshness.get("bloated")
            else ""
        )
        notes_block = f"{stale_note}{bloat_note}"

        if not results:
            return f"No fragments found for query: '{query}' ({provenance_line})\n{notes_block}".rstrip()

        output = f"--- LanceDB Search Results for: '{query}' ---\n{provenance_line}\n{notes_block}\n"
        for i, res in enumerate(results, 1):
            source = res.get('filename') or res.get('source_db') or res.get('session_id') or 'Unknown'
            content = res.get('content', '')
            score = res.get('score', 0.0)
            output += f"[{i}] Score: {score:.4f} | Source: {source}\n{content}\n"
            output += "-" * 45 + "\n"

        return output
    except Exception as e:
        traceback.print_exc(file=sys.stderr)
        return f"Retrieval Error: {str(e)}"


@mcp.tool()
def search_lancedb(
    query: str,
    top_k: int = 10,
    include_sessions: bool = True,
    workspace_path: str | None = None,
    ctx: Context = None,
) -> str:
    """Recall this project's institutional memory (wiki pages, architectural decisions, operational mandates, indexed docs, and sealed session history) using hybrid semantic + BM25 search.

    Prefer this tool FIRST before grepping files whenever answering 'why did we...',
    'what happened with issue #X', or cross-file architectural/protocol questions.

    Args:
        query: Natural-language question or keywords to search across project memory.
        top_k: Maximum ranked memory fragments to return (default 10).
        include_sessions: Also search sealed session Flight Records in joshua_os/archive/history.db (default True).
        workspace_path: Optional explicit workspace root (required for HTTP daemon clients lacking workspace headers).
    """
    return _execute_memory_search(
        query=query,
        top_k=top_k,
        include_sessions=include_sessions,
        workspace_path=workspace_path,
        ctx=ctx,
    )


@mcp.tool()
def recall_memory(
    query: str,
    top_k: int = 10,
    include_sessions: bool = True,
    workspace_path: str | None = None,
    ctx: Context = None,
) -> str:
    """Alias for search_lancedb: recall this project's architectural decisions, wiki lore, operational mandates, and sealed session history via hybrid semantic + BM25 search.

    Args:
        query: Natural-language question or keywords to recall from project memory.
        top_k: Maximum ranked memory fragments to return (default 10).
        include_sessions: Also search sealed session Flight Records in joshua_os/archive/history.db (default True).
        workspace_path: Optional explicit workspace root (required for HTTP daemon clients lacking workspace headers).
    """
    return _execute_memory_search(
        query=query,
        top_k=top_k,
        include_sessions=include_sessions,
        workspace_path=workspace_path,
        ctx=ctx,
    )


def main(argv: list[str] | None = None):
    """Console-script entry point for the MCP server (`stdio` default or optional localhost `streamable-http`, #188)."""
    global _SERVER_TRANSPORT
    import argparse

    parser = argparse.ArgumentParser(description="J.O.S.H.U.A. LanceDB MCP Server")
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http", "sse"),
        default="stdio",
        help="MCP transport ('stdio' default; 'streamable-http' for shared localhost daemon)",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Loopback bind host for HTTP transports (strictly 127.0.0.1, localhost, or ::1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="TCP port for HTTP transports (default: 8765)",
    )
    args = parser.parse_args(argv)

    if args.transport == "stdio":
        _SERVER_TRANSPORT = "stdio"
        mcp.run(transport="stdio", show_banner=False)
        return 0

    try:
        bind_host = validate_loopback_host(args.host)
    except ValueError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(2)
    if not (1 <= int(args.port) <= 65535):
        print(f"[ERROR] Invalid port {args.port}: expected 1..65535", file=sys.stderr)
        sys.exit(2)

    _SERVER_TRANSPORT = args.transport
    mcp.run(
        transport=args.transport,
        host=bind_host,
        port=int(args.port),
        show_banner=False,
    )
    return 0


if __name__ == "__main__":
    main()
