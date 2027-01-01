import copy
import glob
import importlib.metadata
import json
import os
import re
import sys
import tempfile
from pathlib import Path

_VALID_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def is_valid_session_id(session_id: str | None) -> bool:
    """Return True when session_id is a safe single-segment identifier without traversal or globs (#197)."""
    if not session_id or not isinstance(session_id, str):
        return False
    s = session_id.strip()
    if not s or ".." in s or "/" in s or "\\" in s:
        return False
    return bool(_VALID_SESSION_ID_RE.match(s))


def _is_installed_package_dir(path: Path) -> bool:
    """Return True when module path lives inside a Python site-packages or dist-packages directory (#193)."""
    return any(part in ("site-packages", "dist-packages") for part in path.resolve().parts)


def get_package_version(os_root: str | None = None, project_root: str | None = None) -> str:
    """Resolve J.O.S.H.U.A. version from VERSION files or installed wheel metadata (#193)."""
    candidates = []
    if os_root:
        candidates.append(os.path.join(os_root, "VERSION"))
    if project_root:
        candidates.append(os.path.join(project_root, "VERSION"))
    for cand in candidates:
        if os.path.isfile(cand):
            try:
                val = Path(cand).read_text(encoding="utf-8").strip()
                if val:
                    return val if val.startswith("v") else f"v{val}"
            except OSError:
                pass
    try:
        dist_ver = importlib.metadata.version("aim-joshua").strip()
        if dist_ver:
            return dist_ver if dist_ver.startswith("v") else f"v{dist_ver}"
    except Exception:
        pass
    return "v0.0.0"


def _merge_defaults(target, defaults):
    changed = False
    for key, value in defaults.items():
        if key not in target:
            target[key] = copy.deepcopy(value)
            changed = True
        elif isinstance(value, dict) and isinstance(target.get(key), dict):
            if _merge_defaults(target[key], value):
                changed = True
    return changed


def find_project_root(start_dir=None):
    """
    Dynamically discovers the J.O.S.H.U.A. project root directory across POSIX and Windows.
    Checks `start_dir` (default `os.getcwd()`) and its parents first to support isolated
    workspaces/worktrees, then falls back to `start` when installed as a site-packages wheel
    or to the physical repository path in full OS checkouts.
    """
    start = Path(start_dir or os.getcwd()).resolve()
    for candidate in (start, *start.parents):
        if (candidate / "joshua_os" / ".aim_core").is_dir():
            return str(candidate)
    here = Path(__file__).resolve()
    if _is_installed_package_dir(here):
        return str(start)
    return str(here.parent.parent.parent)


def find_os_root(start_dir=None):
    """
    Discover the `joshua_os` engine directory from `start_dir` (or physical module location).
    Supports nested `<project>/joshua_os/.aim_core`, flat `<root>/.aim_core`, and wheel installs.
    """
    start = Path(start_dir or os.getcwd()).resolve()
    for candidate in (start, *start.parents):
        if (candidate / "joshua_os" / ".aim_core").is_dir():
            return str(candidate / "joshua_os")
        if (candidate / ".aim_core").is_dir() and (candidate / "setup.sh").is_file():
            return str(candidate)
    here = Path(__file__).resolve()
    if _is_installed_package_dir(here):
        return str(start / "joshua_os")
    return str(here.parent.parent)


PROJECT_ROOT = find_project_root()
OS_ROOT = os.path.join(PROJECT_ROOT, "joshua_os")
AIM_ROOT = OS_ROOT
CONFIG_PATH = os.path.join(OS_ROOT, ".aim_core", "CONFIG.json")


def get_agy_roots(home_dir=None):
    """Return ordered Antigravity root directories: AGY 2.0 (~/.gemini/antigravity) first, legacy CLI (~/.gemini/antigravity-cli) second."""
    home = os.path.expanduser(home_dir) if home_dir else os.path.expanduser("~")
    return [
        os.path.join(home, ".gemini", "antigravity"),
        os.path.join(home, ".gemini", "antigravity-cli"),
    ]


def get_primary_agy_root(home_dir=None):
    """Return the first existing Antigravity root directory, defaulting to ~/.gemini/antigravity."""
    roots = get_agy_roots(home_dir=home_dir)
    for r in roots:
        if os.path.isdir(r):
            return r
    return roots[0]


def get_agy_brain_dirs(home_dir=None, existing_only=False):
    """Return ordered Antigravity brain directories across AGY 2.0 and legacy CLI."""
    dirs = [os.path.join(r, "brain") for r in get_agy_roots(home_dir=home_dir)]
    if existing_only:
        return [d for d in dirs if os.path.isdir(d)]
    return dirs


def find_agy_transcript(session_id, home_dir=None):
    """Locate transcript.jsonl for session_id across AGY 2.0 and legacy CLI roots. Returns (found_path_or_None, probed_paths)."""
    if not is_valid_session_id(session_id):
        return None, []
    sid = session_id.strip()
    probed = []
    for brain_dir in get_agy_brain_dirs(home_dir=home_dir):
        cand = os.path.join(brain_dir, sid, ".system_generated", "logs", "transcript.jsonl")
        probed.append(cand)
        if os.path.isfile(cand):
            return cand, probed
    return None, probed


def find_grok_transcript(session_id, home_dir=None):
    """Locate Grok session transcript (`updates.jsonl` or `chat_history.jsonl`) under `~/.grok/sessions` (#197)."""
    if not is_valid_session_id(session_id):
        return None, []
    sid = session_id.strip()
    env_dir = os.environ.get("AIM_GROK_SESSIONS_DIR", "").strip()
    home = os.path.expanduser(home_dir) if home_dir else os.path.expanduser("~")
    grok_root = os.path.abspath(os.path.expanduser(env_dir)) if env_dir else os.path.join(home, ".grok", "sessions")

    probed = [
        os.path.join(grok_root, sid, "updates.jsonl"),
        os.path.join(grok_root, "*", sid, "updates.jsonl"),
    ]
    if not os.path.isdir(grok_root):
        return None, probed

    escaped = glob.escape(sid)
    candidates: list[str] = []
    for fname in ("updates.jsonl", "chat_history.jsonl"):
        direct = os.path.join(grok_root, sid, fname)
        if os.path.isfile(direct):
            candidates.append(direct)
        for hit in glob.glob(os.path.join(grok_root, "*", escaped, fname)):
            if os.path.isfile(hit):
                candidates.append(hit)

    if not candidates:
        return None, probed
    candidates.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return candidates[0], probed


def find_codex_transcript(session_id, home_dir=None):
    """Locate Codex CLI rollout JSONL transcript for `session_id` under `~/.codex/sessions` (#197)."""
    if not is_valid_session_id(session_id):
        return None, []
    sid = session_id.strip()
    env_dir = os.environ.get("AIM_CODEX_SESSIONS_DIR", "").strip()
    home = os.path.expanduser(home_dir) if home_dir else os.path.expanduser("~")
    codex_root = os.path.abspath(os.path.expanduser(env_dir)) if env_dir else os.path.join(home, ".codex", "sessions")

    probed = [os.path.join(codex_root, "**", f"*{sid}*.jsonl")]
    if not os.path.isdir(codex_root):
        return None, probed

    matches: list[str] = []
    for root, _, files in os.walk(codex_root):
        for fname in files:
            if not fname.endswith(".jsonl"):
                continue
            stem = fname[:-6]
            if stem == sid or stem.endswith(f"-{sid}") or (stem.startswith("rollout-") and sid in stem):
                full = os.path.join(root, fname)
                if os.path.isfile(full):
                    matches.append(full)

    if not matches:
        return None, probed
    matches.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return matches[0], probed


def get_agy_settings_paths(home_dir=None, existing_only=False):
    """Return ordered Antigravity settings.json paths across AGY 2.0 and legacy CLI."""
    paths = [os.path.join(r, "settings.json") for r in get_agy_roots(home_dir=home_dir)]
    if existing_only:
        return [p for p in paths if os.path.isfile(p)]
    return paths


def save_config_atomic(config, config_path=None):
    """Atomically write CONFIG.json via temporary file + os.replace to prevent concurrent truncation."""
    target = config_path or CONFIG_PATH
    parent = os.path.dirname(os.path.abspath(target))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=parent, prefix=".config_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(config, fh, indent=2)
            fh.write("\n")
        os.replace(tmp_path, target)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def build_default_config(project_root=None, os_root=None, home_dir=None):
    proj = project_root or PROJECT_ROOT
    os_dir = os_root or OS_ROOT
    home = os.path.expanduser(home_dir) if home_dir else os.path.expanduser("~")
    primary_agy_brain = os.path.join(get_primary_agy_root(home_dir=home), "brain")
    return {
        "paths": {
            "project_root": proj,
            "os_root": os_dir,
            "aim_root": os_dir,
            "core_dir": os.path.join(os_dir, "core"),
            "docs_dir": os.path.join(os_dir, "docs"),
            "hooks_dir": os.path.join(os_dir, "hooks"),
            "archive_dir": os.path.join(os_dir, "archive"),
            "archive_raw_dir": os.path.join(os_dir, "archive", "raw"),
            "memory_dir": os.path.join(os_dir, "memory_lance"),
            "continuity_dir": os.path.join(os_dir, "continuity"),
            "src_dir": os.path.join(os_dir, ".aim_core"),
            "wiki_dir": os.path.join(proj, "memory-wiki"),
            "tmp_chats_dir": primary_agy_brain,
        },
        "models": {
            "embedding_provider": "local",
            "embedding": "nomic-embed-text",
            "embedding_endpoint": "http://127.0.0.1:11434/api/embeddings",
            "default_reasoning": {
                "provider": "google",
                "model": "agy-flash-latest",
                "endpoint": "https://generativelanguage.googleapis.com",
                "auth_type": "API Key",
            },
        },
        "settings": {
            "allowed_root": home,
            "semantic_pruning_threshold": 0.85,
            "scrivener_interval_minutes": 30,
            "archive_retention_days": 30,
            "sentinel_mode": "full",
            "obsidian_vault_path": "",
            "auto_distill_tier": "T4",
            "auto_rebirth": False,
            "github_projects": {
                "owner": "",
                "number": 0,
                "status_field": "Status",
            },
        },
    }


def _remap_paths(paths_dict, project_root, os_root, primary_agy_brain):
    paths_dict["project_root"] = project_root
    paths_dict["os_root"] = os_root
    paths_dict["aim_root"] = os_root
    paths_dict["core_dir"] = os.path.join(os_root, "core")
    paths_dict["docs_dir"] = os.path.join(os_root, "docs")
    paths_dict["hooks_dir"] = os.path.join(os_root, "hooks")
    paths_dict["archive_dir"] = os.path.join(os_root, "archive")
    paths_dict["archive_raw_dir"] = os.path.join(os_root, "archive", "raw")
    paths_dict["memory_dir"] = os.path.join(os_root, "memory_lance")
    paths_dict["continuity_dir"] = os.path.join(os_root, "continuity")
    paths_dict["src_dir"] = os.path.join(os_root, ".aim_core")
    paths_dict["wiki_dir"] = os.path.join(project_root, "memory-wiki")
    paths_dict["tmp_chats_dir"] = primary_agy_brain


def load_config(config_path=None):
    """Loads, validates, and repairs CONFIG.json paths only when the workspace actually moves."""
    home = os.path.expanduser("~")
    primary_agy_brain = os.path.join(get_primary_agy_root(home_dir=home), "brain")
    default_config = build_default_config(PROJECT_ROOT, OS_ROOT, home_dir=home)
    cfg_file = config_path or CONFIG_PATH

    if not os.path.exists(cfg_file):
        return default_config

    try:
        with open(cfg_file, "r", encoding="utf-8") as f:
            disk_config = json.load(f)
        if not isinstance(disk_config, dict):
            return default_config

        saved_paths = disk_config.get("paths")
        norm_os = os.path.normcase(os.path.abspath(OS_ROOT))
        norm_proj = os.path.normcase(os.path.abspath(PROJECT_ROOT))
        disk_dirty = False

        if isinstance(saved_paths, dict):
            saved_os = saved_paths.get("os_root")
            saved_aim = saved_paths.get("aim_root")
            norm_saved_os = os.path.normcase(os.path.abspath(saved_os)) if saved_os else None
            norm_saved_aim = os.path.normcase(os.path.abspath(saved_aim)) if saved_aim else None

            relocated = False
            if norm_saved_os and norm_saved_os != norm_os:
                relocated = True
            elif not norm_saved_os and norm_saved_aim and norm_saved_aim not in (norm_os, norm_proj):
                relocated = True

            if relocated:
                sys.stderr.write("[PORTABILITY] System shift detected. Re-mapping paths for this machine...\n")
                _remap_paths(saved_paths, PROJECT_ROOT, OS_ROOT, primary_agy_brain)
                settings_block = disk_config.setdefault("settings", {})
                old_vault = settings_block.get("obsidian_vault_path", "")
                if isinstance(old_vault, str) and old_vault.startswith("/home/"):
                    parts = old_vault.split("/")
                    if len(parts) > 3:
                        settings_block["obsidian_vault_path"] = os.path.join(home, *parts[3:])
                disk_dirty = True
            elif (
                norm_saved_aim == norm_proj
                or saved_paths.get("archive_raw_dir") == os.path.join(OS_ROOT, "archive_raw")
            ):
                # One-time silent repair for legacy v1.1.1 split-root entries on the same host
                _remap_paths(saved_paths, PROJECT_ROOT, OS_ROOT, primary_agy_brain)
                disk_dirty = True

        if disk_dirty:
            save_config_atomic(disk_config, config_path=cfg_file)

        merged = copy.deepcopy(disk_config)
        _merge_defaults(merged, default_config)
        return merged
    except Exception:
        return default_config


CONFIG = load_config()

_PROJECT_MODELS_CACHE: dict[str, tuple[int, dict]] = {}


def _is_boundary_dir(path_obj: Path) -> bool:
    """Return True if path_obj is filesystem root, $HOME, or the shared MCP engine root."""
    if path_obj.parent == path_obj:
        return True
    norm_cand = os.path.normcase(os.path.abspath(str(path_obj))).rstrip("/\\")
    home_norm = os.path.normcase(os.path.abspath(os.path.expanduser("~"))).rstrip("/\\")
    if norm_cand == home_norm:
        return True
    engine_env = os.environ.get("AIM_ENGINE_ROOT", "").strip()
    engine_root = (
        os.path.abspath(os.path.expanduser(engine_env))
        if engine_env
        else os.path.join(os.path.abspath(os.path.expanduser("~")), ".aim", "engine")
    )
    engine_norm = os.path.normcase(engine_root).rstrip("/\\")
    if norm_cand == engine_norm or norm_cand.startswith(engine_norm + os.sep):
        return True
    return False


def resolve_project_config_path_for_db(db_path: str | None) -> str | None:
    """Locate `<project>/joshua_os/.aim_core/CONFIG.json` (or flat `.aim_core/CONFIG.json`) for `db_path` (#195)."""
    if not db_path:
        return None
    try:
        resolved = Path(os.path.abspath(os.path.expanduser(str(db_path)))).resolve()
    except OSError:
        return None

    for cand in (resolved, *resolved.parents):
        if _is_boundary_dir(cand):
            break
        direct_cfg = cand / ".aim_core" / "CONFIG.json"
        if direct_cfg.is_file():
            return str(direct_cfg)
        nested_cfg = cand / "joshua_os" / ".aim_core" / "CONFIG.json"
        if nested_cfg.is_file():
            return str(nested_cfg)
    return None


def normalize_models_config(raw_models: dict | None) -> dict:
    """Normalize a `models` config block with provider-aware defaults without touching disk (#195)."""
    defaults = build_default_config()["models"]
    merged = copy.deepcopy(defaults)
    src = raw_models if isinstance(raw_models, dict) else {}
    for key, val in src.items():
        merged[key] = copy.deepcopy(val)

    ptype = str(merged.get("embedding_provider") or "local").strip().lower()
    if ptype == "ollama":
        ptype = "local"
    merged["embedding_provider"] = ptype

    raw_model = str(src.get("embedding") or "").strip()
    if not raw_model:
        if ptype == "google":
            merged["embedding"] = "gemini-embedding-001"
        elif ptype == "openai-compat":
            merged["embedding"] = "text-embedding-3-small"
        else:
            merged["embedding"] = defaults["embedding"]

    raw_ep = str(src.get("embedding_endpoint") or "").strip()
    if not raw_ep:
        if ptype == "openai-compat":
            merged["embedding_endpoint"] = "https://api.openai.com/v1/embeddings"
        else:
            merged["embedding_endpoint"] = defaults["embedding_endpoint"]

    return merged


def load_models_config_for_db(db_path: str | None, *, fallback_to_defaults: bool = False) -> dict | None:
    """
    Read-only per-project `models` config loader for `db_path` (#195, #176).
    Never mutates global `CONFIG` and never rewrites the target project's `CONFIG.json`.
    Cached by `(config_path, mtime_ns)`.
    """
    cfg_path = resolve_project_config_path_for_db(db_path)
    if not cfg_path:
        return normalize_models_config(None) if fallback_to_defaults else None

    cache_key = os.path.normcase(os.path.abspath(cfg_path))
    try:
        mtime_ns = os.stat(cfg_path).st_mtime_ns
    except OSError:
        return normalize_models_config(None) if fallback_to_defaults else None

    cached = _PROJECT_MODELS_CACHE.get(cache_key)
    if cached is not None and cached[0] == mtime_ns:
        return copy.deepcopy(cached[1])

    try:
        with open(cfg_path, "r", encoding="utf-8") as fh:
            disk_cfg = json.load(fh)
        if not isinstance(disk_cfg, dict):
            return normalize_models_config(None) if fallback_to_defaults else None
        models_cfg = normalize_models_config(disk_cfg.get("models"))
        _PROJECT_MODELS_CACHE[cache_key] = (mtime_ns, models_cfg)
        return copy.deepcopy(models_cfg)
    except Exception:
        return normalize_models_config(None) if fallback_to_defaults else None


def resolve_venv_python(os_root=None):
    """Cross-platform venv Python resolver (supports Linux/macOS venv/bin and Windows venv/Scripts + worktree fallbacks)."""
    root = os_root or OS_ROOT
    candidates = (
        (
            os.path.join("venv", "Scripts", "python.exe"),
            os.path.join("..", "..", "venv", "Scripts", "python.exe"),
            os.path.join("..", "..", "..", "joshua_os", "venv", "Scripts", "python.exe"),
            os.path.join("venv", "bin", "python3"),
            os.path.join("..", "..", "venv", "bin", "python3"),
            os.path.join("..", "..", "..", "joshua_os", "venv", "bin", "python3"),
        )
        if os.name == "nt"
        else (
            os.path.join("venv", "bin", "python3"),
            os.path.join("..", "..", "venv", "bin", "python3"),
            os.path.join("..", "..", "..", "joshua_os", "venv", "bin", "python3"),
            os.path.join("venv", "Scripts", "python.exe"),
            os.path.join("..", "..", "venv", "Scripts", "python.exe"),
            os.path.join("..", "..", "..", "joshua_os", "venv", "Scripts", "python.exe"),
        )
    )
    for rel in candidates:
        cand = os.path.abspath(os.path.join(root, rel))
        if os.path.exists(cand):
            return cand
    return sys.executable
