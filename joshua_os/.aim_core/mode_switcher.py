#!/usr/bin/env python3
"""Lossless on-the-fly workspace mode switcher between Developer GitOps Mode and Auto Memory (Vessel) Mode (#215).

Backs `./aim mode [status|toggle|auto|developer] [--json]`, `./aim init --mode developer|vessel`,
the Sovereign Cockpit TUI (`./aim config`), and downstream session managers (e.g. `aim-connect`).
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Dict, List, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from aim_vessel import (
    DEVELOPER_ONLY_MANUALS,
    LOCAL_ONLY_PRE_PUSH_HOOK,
    VALID_TEMPLATES,
    VesselConfig,
    _chunk_markdown_for_seed,
    is_vessel_workspace,
    prune_developer_docs_for_vessel_seat,
    scaffold_seat,
    sync_vessel_seat_lance_index,
)
from blackbox_vault import harden_sensitive_path
from config_utils import get_package_version

AUTO_MODE_ALIASES = frozenset({"auto", "vessel", "easy", "autopilot", "on"})
DEV_MODE_ALIASES = frozenset({"developer", "dev", "standard", "gitops", "off"})

_OPERATOR_NAME_LINE_RE = re.compile(r"^(\s*-\s*\*\*Operator Name:\*\*\s*)(.+?)\s*$", re.MULTILINE)


def _is_vessel_pre_push_hook(hook_body: str) -> bool:
    clean = (hook_body or "").strip()
    return clean == LOCAL_ONLY_PRE_PUSH_HOOK.strip() or "Vessel seat is configured as LOCAL-ONLY" in clean


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_compact_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _atomic_write_utf8(
    path: Path | str,
    content: str,
    *,
    harden: bool = True,
    executable_on_posix: bool = False,
) -> Path:
    dest = Path(path)
    if dest.is_symlink():
        raise PermissionError(f"Refusing to write through symlink: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_raw = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        if executable_on_posix and os.name != "nt":
            os.chmod(tmp_raw, 0o755)
        os.replace(tmp_raw, dest)
        if harden:
            harden_sensitive_path(dest, is_dir=False)
    finally:
        if os.path.exists(tmp_raw):
            try:
                os.unlink(tmp_raw)
            except OSError:
                pass
    return dest


def _assert_not_symlink(path: Path) -> None:
    if path.is_symlink():
        raise PermissionError(f"Refusing to operate on symlinked path: {path}")


def is_upstream_kernel_repo(workspace_dir: Path | str) -> bool:
    """Return True when `workspace_dir` is the upstream `aim-joshua` OS kernel source repository."""
    root = Path(workspace_dir).resolve()
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file() or pyproject.is_symlink():
        return False
    if not (root / "tests").is_dir() or not (root / "joshua_os" / ".aim_core" / "aim_cli.py").is_file():
        return False
    try:
        txt = pyproject.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    return 'name = "aim-joshua"' in txt


def normalize_mode_action(raw_action: Optional[str]) -> str:
    """Normalize a CLI mode token to `'status'`, `'toggle'`, `'vessel'`, or `'developer'`."""
    token = (raw_action or "status").strip().lower()
    if token in ("status", "show", "get"):
        return "status"
    if token == "toggle":
        return "toggle"
    if token in AUTO_MODE_ALIASES:
        return "vessel"
    if token in DEV_MODE_ALIASES:
        return "developer"
    raise ValueError(
        f"Unsupported mode action '{raw_action}'. Choose from: status, toggle, auto (vessel), or developer."
    )


def _snapshots_dir(os_dir: Path) -> Path:
    return os_dir / "archive" / "mode_snapshots"


def stash_developer_docs_vault(os_dir: Path | str) -> Path:
    """Non-destructively archive developer-only OS manuals into `<os_dir>/archive/mode_snapshots/developer_docs_vault.json`."""
    os_root = Path(os_dir).resolve()
    snap_dir = _snapshots_dir(os_root)
    vault_path = snap_dir / "developer_docs_vault.json"
    vault: Dict[str, Any] = {"docs": {}, "bootstrap_md": None}
    if vault_path.is_file() and not vault_path.is_symlink():
        try:
            loaded = json.loads(vault_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                if isinstance(loaded.get("docs"), dict):
                    vault["docs"] = dict(loaded["docs"])
                if isinstance(loaded.get("bootstrap_md"), str):
                    vault["bootstrap_md"] = loaded["bootstrap_md"]
        except Exception:
            pass

    docs_dir = os_root / "joshua_os_docs"
    if docs_dir.is_dir() and not docs_dir.is_symlink():
        for fname in (*DEVELOPER_ONLY_MANUALS, "README.md"):
            fpath = docs_dir / fname
            if not fpath.is_file() or fpath.is_symlink():
                continue
            try:
                text = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if fname == "README.md" and "Vessel Mode Manuals" in text:
                continue
            if text.strip():
                vault["docs"][fname] = text

    boot_path = os_root / "BOOTSTRAP.md"
    if boot_path.is_file() and not boot_path.is_symlink():
        try:
            boot_txt = boot_path.read_text(encoding="utf-8", errors="ignore")
            if boot_txt.strip() and "Vessel Seat Personalization Guide" not in boot_txt:
                vault["bootstrap_md"] = boot_txt
        except OSError:
            pass

    vault["updated_at"] = _utc_now_iso()
    _atomic_write_utf8(vault_path, json.dumps(vault, indent=2) + "\n", harden=False)
    return vault_path


def _extract_operator_name_from_agents_md(text: str) -> str:
    match = _OPERATOR_NAME_LINE_RE.search(text or "")
    if not match:
        return ""
    raw = match.group(2).strip()
    if not raw or raw.startswith("[ASK OPERATOR") or raw.startswith("{{"):
        return ""
    return raw


def _personalize_developer_agents_md(template_text: str, operator_name: str) -> str:
    clean_name = (operator_name or "").strip()
    if not clean_name or clean_name.startswith("[ASK OPERATOR"):
        return template_text
    placeholder = "[ASK OPERATOR FOR THEIR NAME AND FILL IT IN HERE USING FILE EDIT TOOLS]"
    if placeholder in template_text:
        return template_text.replace(placeholder, clean_name, 1)
    return template_text


def _ensure_vessel_runtime_gitignores(root: Path) -> None:
    if is_upstream_kernel_repo(root):
        return
    gitignore = root / ".gitignore"
    if not gitignore.is_file() or gitignore.is_symlink():
        return
    try:
        existing_raw = gitignore.read_text(encoding="utf-8")
    except OSError:
        return
    existing_lines = {ln.strip() for ln in existing_raw.splitlines()}
    needed = [
        "config/vessel.json",
        "profile.md",
        "conversations.db",
        "conversations.db-wal",
        "conversations.db-shm",
        ".pending_baton_handoff.json",
    ]
    missing = [item for item in needed if item not in existing_lines]
    if not missing:
        return
    sep = "" if (not existing_raw or existing_raw.endswith("\n")) else "\n"
    updated = existing_raw + sep + "\n".join(missing) + "\n"
    _atomic_write_utf8(gitignore, updated, harden=False)


def _purge_extra_developer_sids_from_vessel_lance(os_dir: Path) -> None:
    """Purge developer root session_ids (`TOOLS.md`, developer `HANDOFF.md`, `BOOTSTRAP.md`) when entering Auto Memory Mode."""
    lance_dir = os_dir / "memory_lance"
    if not lance_dir.is_dir() or importlib.util.find_spec("lancedb") is None:
        return
    stale_sids = frozenset(
        {
            "foundation-TOOLS.md",
            "expert-TOOLS.md",
            "foundation-HANDOFF.md",
            "expert-HANDOFF.md",
            "foundation-joshua_os/BOOTSTRAP.md",
            "expert-joshua_os/BOOTSTRAP.md",
        }
    )
    try:
        from lance_backend import VectorBackend, sql_quote

        vb = VectorBackend(path=str(lance_dir))
        table = vb.get_table()
        existing_rows = vb._projected_rows(table, ("session_id",))
        present = {str(r.get("session_id") or "") for r in existing_rows} & stale_sids
        if present:
            in_clause = ", ".join(sql_quote(s) for s in sorted(present))
            table.delete(f"session_id IN ({in_clause})")
        lock_file = lance_dir / ".lance.lock"
        if lock_file.is_file():
            try:
                lock_file.unlink()
            except OSError:
                pass
    except Exception:
        pass


def _restore_developer_docs_to_disk(os_dir: Path) -> List[str]:
    """Restore the 11 developer manuals, `joshua_os_docs/README.md`, and `joshua_os/BOOTSTRAP.md` offline."""
    restored: List[str] = []
    snap_dir = _snapshots_dir(os_dir)
    vault_path = snap_dir / "developer_docs_vault.json"
    vault_docs: Dict[str, str] = {}
    vault_bootstrap: Optional[str] = None
    if vault_path.is_file() and not vault_path.is_symlink():
        try:
            data = json.loads(vault_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                if isinstance(data.get("docs"), dict):
                    vault_docs = {str(k): str(v) for k, v in data["docs"].items() if isinstance(v, str)}
                if isinstance(data.get("bootstrap_md"), str):
                    vault_bootstrap = data["bootstrap_md"]
        except Exception:
            pass

    engine_os_dir: Optional[Path] = None
    try:
        import aim_engine

        eng = Path(aim_engine.engine_root())
        if (eng / "joshua_os" / "joshua_os_docs").is_dir():
            engine_os_dir = eng / "joshua_os"
    except Exception:
        engine_os_dir = None

    docs_dir = os_dir / "joshua_os_docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    vessel_os_doc = docs_dir / "VESSEL_OS.md"
    if vessel_os_doc.is_file() and not vessel_os_doc.is_symlink():
        try:
            vessel_os_doc.unlink()
        except OSError:
            pass

    for fname in (*DEVELOPER_ONLY_MANUALS, "README.md"):
        content = vault_docs.get(fname)
        if not content and engine_os_dir is not None:
            cand = engine_os_dir / "joshua_os_docs" / fname
            if cand.is_file() and not cand.is_symlink():
                try:
                    txt = cand.read_text(encoding="utf-8", errors="ignore")
                    if not (fname == "README.md" and "Vessel Mode Manuals" in txt):
                        content = txt
                except OSError:
                    content = None
        if content:
            _atomic_write_utf8(docs_dir / fname, content, harden=False)
            restored.append(fname)

    boot_content = vault_bootstrap
    if not boot_content:
        tpl_boot = Path(_HERE) / "templates" / "BOOTSTRAP.md"
        if tpl_boot.is_file():
            boot_content = tpl_boot.read_text(encoding="utf-8", errors="ignore")
        elif engine_os_dir is not None and (engine_os_dir / "BOOTSTRAP.md").is_file():
            boot_content = (engine_os_dir / "BOOTSTRAP.md").read_text(encoding="utf-8", errors="ignore")
    if boot_content:
        _atomic_write_utf8(os_dir / "BOOTSTRAP.md", boot_content, harden=False)

    return restored


def _sync_developer_lance_index(root: Path, os_dir: Path) -> Dict[str, Any]:
    """Purge Vessel-only foundation rows and restore developer foundation manuals + AGENTS.md offline."""
    lance_dir = os_dir / "memory_lance"
    if not lance_dir.is_dir() or importlib.util.find_spec("lancedb") is None:
        return {"synced": False, "reason": "no_lancedb"}

    vessel_only_sids = frozenset(
        {
            "foundation-VESSEL.md",
            "foundation-joshua_os/joshua_os_docs/VESSEL_OS.md",
        }
    )
    try:
        from lance_backend import VectorBackend

        vb = VectorBackend(path=str(lance_dir))
        fragments: List[Dict[str, Any]] = []
        incoming_sids: set[str] = set()

        # 1. Reuse pre-baked 768-dim foundation fragments from `<os_dir>/assets/default_lance` when available
        default_lance = os_dir / "assets" / "default_lance"
        default_agents_tpl = Path(_HERE) / "templates" / "default_AGENTS.md"
        agents_is_default = False
        if (root / "AGENTS.md").is_file() and default_agents_tpl.is_file():
            try:
                agents_is_default = (
                    (root / "AGENTS.md").read_text(encoding="utf-8", errors="ignore").strip()
                    == default_agents_tpl.read_text(encoding="utf-8", errors="ignore").strip()
                )
            except OSError:
                agents_is_default = False

        if default_lance.is_dir():
            try:
                seed_vb = VectorBackend(path=str(default_lance))
                seed_rows = seed_vb.get_table().to_arrow().to_pylist()
                for row in seed_rows:
                    sid = str(row.get("session_id") or "")
                    if not sid.startswith("foundation-"):
                        continue
                    if sid == "foundation-AGENTS.md" and not agents_is_default:
                        continue
                    incoming_sids.add(sid)
                    fragments.append(
                        {
                            "session_id": sid,
                            "type": str(row.get("type") or "foundation_knowledge"),
                            "content": str(row.get("content") or ""),
                            "timestamp": str(row.get("timestamp") or _utc_now_iso()),
                            "metadata": str(row.get("metadata") or "{}"),
                            "source_db": str(row.get("source_db") or "foundation_docs"),
                            "vector": [float(x) for x in (row.get("vector") or ([0.0] * 768))],
                        }
                    )
            except Exception:
                pass

        # 2. Lexically seed customized `AGENTS.md` (and any restored manuals not covered by `default_lance`)
        now_iso = _utc_now_iso()
        fallback_targets: List[tuple[str, str, Path]] = [
            ("foundation-AGENTS.md", "AGENTS.md", root / "AGENTS.md"),
            (
                "foundation-joshua_os/joshua_os_docs/README.md",
                "joshua_os/joshua_os_docs/README.md",
                os_dir / "joshua_os_docs" / "README.md",
            ),
            *(
                (
                    f"foundation-joshua_os/joshua_os_docs/{m}",
                    f"joshua_os/joshua_os_docs/{m}",
                    os_dir / "joshua_os_docs" / m,
                )
                for m in DEVELOPER_ONLY_MANUALS
            ),
        ]
        for sid, rel_label, fpath in fallback_targets:
            if sid in incoming_sids or not fpath.is_file() or fpath.is_symlink():
                continue
            raw_text = fpath.read_text(encoding="utf-8", errors="ignore")
            chunks = _chunk_markdown_for_seed(raw_text)
            if not chunks:
                continue
            incoming_sids.add(sid)
            total = len(chunks)
            for idx, chunk in enumerate(chunks, 1):
                sha = hashlib.sha256(chunk.encode("utf-8")).hexdigest()
                meta = {
                    "source": rel_label,
                    "chunk": idx,
                    "total_chunks": total,
                    "sha256": sha,
                    "lexical_only": True,
                    "embed_model": "lexical:seed",
                    "embed_dim": 768,
                }
                fragments.append(
                    {
                        "session_id": sid,
                        "type": "foundation_knowledge",
                        "content": f"[Source: {rel_label} | Part {idx}/{total}]\n{chunk}",
                        "timestamp": now_iso,
                        "metadata": json.dumps(meta),
                        "source_db": "foundation_docs",
                        "vector": [0.0] * 768,
                    }
                )

        vb.upsert_fragments(
            fragments,
            purge_predicate=lambda row, _inc: (
                str(row.get("session_id") or "") in vessel_only_sids
                or str(row.get("session_id") or "") in incoming_sids
            ),
            compact_immediate=False,
        )
        lock_file = lance_dir / ".lance.lock"
        if lock_file.is_file():
            try:
                lock_file.unlink()
            except OSError:
                pass
        return {"synced": True, "upserted": len(fragments)}
    except Exception as exc:
        return {"synced": False, "error": str(exc)}


def get_workspace_mode_status(workspace_dir: Path | str) -> Dict[str, Any]:
    """Return deterministic status metadata for `workspace_dir` without mutating disk."""
    raw = Path(workspace_dir)
    _assert_not_symlink(raw)
    root = raw.resolve()
    os_dir = root / "joshua_os"
    snap_dir = _snapshots_dir(os_dir)
    active_vessel = is_vessel_workspace(root)
    mode = "vessel" if active_vessel else "developer"
    vcfg = VesselConfig.load(root / "config" / "vessel.json") if active_vessel else None
    return {
        "ok": True,
        "changed": False,
        "previous_mode": mode,
        "mode": mode,
        "auto_memory": active_vessel,
        "mode_label": "Auto Memory Mode" if active_vessel else "Developer GitOps Mode",
        "template": vcfg.template if vcfg else None,
        "vessel_name": vcfg.vessel_name if vcfg else None,
        "workspace_dir": str(root),
        "is_upstream_kernel": is_upstream_kernel_repo(root),
        "has_developer_snapshot": (snap_dir / "developer_snapshot.json").is_file(),
        "has_vessel_snapshot": (snap_dir / "vessel_snapshot.json").is_file(),
        "has_conversations_db": (root / "conversations.db").is_file(),
        "has_memory_wiki": (root / "memory-wiki" / "index.md").is_file(),
    }


def switch_workspace_mode(
    workspace_dir: Path | str,
    target_mode: str,
    *,
    template: Optional[str] = None,
    vessel_name: Optional[str] = None,
    operator_name: Optional[str] = None,
    operator_email: Optional[str] = None,
    force_upstream: bool = False,
) -> Dict[str, Any]:
    """Losslessly switch `workspace_dir` between `'developer'` and `'vessel'` (Auto Memory Mode)."""
    raw = Path(workspace_dir)
    _assert_not_symlink(raw)
    root = raw.resolve()
    os_dir = root / "joshua_os"
    if not (os_dir / ".aim_core").is_dir():
        raise FileNotFoundError(
            f"No J.O.S.H.U.A. installation found at {root} (missing joshua_os/.aim_core)."
        )

    if is_upstream_kernel_repo(root) and not force_upstream:
        raise RuntimeError(
            "Refusing to switch operating mode on the upstream aim-joshua kernel repository. "
            "Run './aim mode' inside a downstream project or seat workspace."
        )

    action = normalize_mode_action(target_mode)
    current_vessel = is_vessel_workspace(root)
    previous_mode = "vessel" if current_vessel else "developer"

    if action == "status":
        return get_workspace_mode_status(root)
    if action == "toggle":
        desired_mode = "developer" if current_vessel else "vessel"
    else:
        desired_mode = action

    if template is not None and template not in VALID_TEMPLATES:
        raise ValueError(f"Unsupported Vessel template '{template}'. Choose from: {', '.join(VALID_TEMPLATES)}")

    for guard_rel in (
        "AGENTS.md",
        "TOOLS.md",
        "VESSEL.md",
        "HANDOFF.md",
        os.path.join("config", "vessel.json"),
        os.path.join("docs", "VESSEL_OS.md"),
        os.path.join("joshua_os", ".aim_core", "CONFIG.json"),
    ):
        _assert_not_symlink(root / guard_rel)

    snap_dir = _snapshots_dir(os_dir)
    dev_snap_path = snap_dir / "developer_snapshot.json"
    vessel_snap_path = snap_dir / "vessel_snapshot.json"
    cfg_file = os_dir / ".aim_core" / "CONFIG.json"
    engine_ver = get_package_version(str(os_dir), str(root)).lstrip("v") or "1.11.1"

    # ------------------------------------------------------------------
    # Transition A: -> Auto Memory Mode (`vessel`)
    # ------------------------------------------------------------------
    if desired_mode == "vessel":
        if current_vessel and not any(x is not None for x in (template, vessel_name, operator_name, operator_email)):
            status = get_workspace_mode_status(root)
            status["previous_mode"] = previous_mode
            status["changed"] = False
            return status

        prior_vessel_snap: Dict[str, Any] = {}
        if vessel_snap_path.is_file() and not vessel_snap_path.is_symlink():
            try:
                loaded_vs = json.loads(vessel_snap_path.read_text(encoding="utf-8"))
                if isinstance(loaded_vs, dict):
                    prior_vessel_snap = loaded_vs
            except Exception:
                prior_vessel_snap = {}

        extracted_op_name = ""
        if not current_vessel:
            stash_developer_docs_vault(os_dir)
            agents_txt = (
                (root / "AGENTS.md").read_text(encoding="utf-8", errors="ignore")
                if (root / "AGENTS.md").is_file()
                else None
            )
            if agents_txt:
                extracted_op_name = _extract_operator_name_from_agents_md(agents_txt)
            tools_txt = (
                (root / "TOOLS.md").read_text(encoding="utf-8", errors="ignore")
                if (root / "TOOLS.md").is_file()
                else None
            )
            handoff_txt = (
                (root / "HANDOFF.md").read_text(encoding="utf-8", errors="ignore")
                if (root / "HANDOFF.md").is_file()
                else None
            )
            if handoff_txt and handoff_txt.strip():
                handoff_arch_dir = os_dir / "archive" / "handoff_snapshots"
                _atomic_write_utf8(
                    handoff_arch_dir / f"HANDOFF_pre_auto_memory_{_utc_compact_stamp()}.md",
                    handoff_txt,
                )

            cfg_txt = cfg_file.read_text(encoding="utf-8", errors="ignore") if cfg_file.is_file() else None
            pre_push_path = root / ".git" / "hooks" / "pre-push"
            had_custom_pre_push = False
            custom_pre_push_txt: Optional[str] = None
            if pre_push_path.is_file() and not pre_push_path.is_symlink():
                hook_body = pre_push_path.read_text(encoding="utf-8", errors="ignore")
                if not _is_vessel_pre_push_hook(hook_body):
                    had_custom_pre_push = True
                    custom_pre_push_txt = hook_body

            dev_payload = {
                "saved_at": _utc_now_iso(),
                "agents_md": agents_txt,
                "tools_md": tools_txt,
                "handoff_md": handoff_txt,
                "config_json": cfg_txt,
                "had_custom_pre_push": had_custom_pre_push,
                "pre_push_hook": custom_pre_push_txt,
                "extracted_operator_name": extracted_op_name,
            }
            _atomic_write_utf8(dev_snap_path, json.dumps(dev_payload, indent=2) + "\n", harden=True)

            # Remove developer root blueprints before Vessel scaffolding
            for rel_rm in ("TOOLS.md", "AGENTS.md", "HANDOFF.md"):
                p_rm = root / rel_rm
                if p_rm.is_file():
                    p_rm.unlink()

        existing_vcfg = (
            VesselConfig.load(root / "config" / "vessel.json")
            if (root / "config" / "vessel.json").is_file()
            else VesselConfig(**(
                {
                    k: v
                    for k, v in (prior_vessel_snap.get("vessel_cfg") or {}).items()
                    if k in VesselConfig.__dataclass_fields__
                }
                if isinstance(prior_vessel_snap.get("vessel_cfg"), dict)
                else {}
            ))
        )

        resolved_template = template or existing_vcfg.template or "personal"
        resolved_name = vessel_name or existing_vcfg.vessel_name or "J.O.S.H.U.A. Vessel"
        resolved_op_name = (
            operator_name
            if operator_name is not None
            else (existing_vcfg.operator_name or extracted_op_name or "")
        )
        resolved_op_email = operator_email if operator_email is not None else (existing_vcfg.operator_email or "")

        if not current_vessel and prior_vessel_snap:
            same_persona = (
                template is None or template == (prior_vessel_snap.get("vessel_cfg") or {}).get("template")
            ) and (
                vessel_name is None or vessel_name == (prior_vessel_snap.get("vessel_cfg") or {}).get("vessel_name")
            )
            if same_persona and isinstance(prior_vessel_snap.get("agents_md"), str):
                _atomic_write_utf8(root / "AGENTS.md", prior_vessel_snap["agents_md"], harden=False)
            if same_persona and isinstance(prior_vessel_snap.get("vessel_md"), str):
                _atomic_write_utf8(root / "VESSEL.md", prior_vessel_snap["vessel_md"], harden=False)
            if isinstance(prior_vessel_snap.get("handoff_md"), str):
                _atomic_write_utf8(root / "HANDOFF.md", prior_vessel_snap["handoff_md"], harden=True)

        # Persist updated VesselConfig explicitly when overrides or prior config exist
        existing_vcfg.mode = "vessel"
        existing_vcfg.template = resolved_template
        existing_vcfg.vessel_name = resolved_name
        existing_vcfg.operator_name = resolved_op_name
        existing_vcfg.operator_email = resolved_op_email
        if resolved_op_email and resolved_op_email not in existing_vcfg.allowed_command_senders:
            existing_vcfg.allowed_command_senders.append(resolved_op_email)
        existing_vcfg.save(root / "config" / "vessel.json")

        prune_developer_docs_for_vessel_seat(os_dir, seat_dir=root)
        scaffold_seat(
            root,
            vessel_name=resolved_name,
            template=resolved_template,
            operator_name=resolved_op_name,
            operator_email=resolved_op_email,
            local_git_ledger=not (root / ".git").exists(),
            preserve_group_acl=existing_vcfg.preserve_group_acl,
        )

        # Install local-only pre-push guard if .git directory exists and no custom user hook is present
        git_hooks_dir = root / ".git" / "hooks"
        if git_hooks_dir.is_dir() and not git_hooks_dir.is_symlink():
            pre_push = git_hooks_dir / "pre-push"
            _assert_not_symlink(pre_push)
            if not pre_push.exists():
                _atomic_write_utf8(pre_push, LOCAL_ONLY_PRE_PUSH_HOOK, harden=False, executable_on_posix=True)

        # Merge CONFIG.json preserving user `models` & custom settings
        existing_cfg: Dict[str, Any] = {}
        if cfg_file.is_file():
            try:
                loaded_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
                if isinstance(loaded_cfg, dict):
                    existing_cfg = loaded_cfg
            except Exception:
                existing_cfg = {}

        merged_settings = dict(existing_cfg.get("settings") or {}) if isinstance(existing_cfg.get("settings"), dict) else {}
        merged_settings.update(
            {
                "mode": "vessel",
                "vessel_template": resolved_template,
                "obsidian_vault_path": str(root / "memory-wiki"),
                "allowed_root": str(root),
            }
        )
        new_cfg: Dict[str, Any] = {
            **existing_cfg,
            "mode": "vessel",
            "agent_identity": {
                "name": resolved_name,
                "role": f"J.O.S.H.U.A. Vessel Seat ({resolved_template})",
                "version": engine_ver,
            },
            "paths": {
                "project_root": str(root),
                "os_root": str(os_dir),
                "aim_root": str(os_dir),
                "core_dir": str(os_dir / "core"),
                "docs_dir": str(root / "docs"),
                "hooks_dir": str(os_dir / "hooks"),
                "archive_dir": str(os_dir / "archive"),
                "archive_raw_dir": str(os_dir / "archive" / "raw"),
                "memory_dir": str(os_dir / "memory_lance"),
                "continuity_dir": str(os_dir / "continuity"),
                "src_dir": str(os_dir / ".aim_core"),
                "wiki_dir": str(root / "memory-wiki"),
            },
            "settings": merged_settings,
        }
        _atomic_write_utf8(cfg_file, json.dumps(new_cfg, indent=2) + "\n", harden=True)

        _ensure_vessel_runtime_gitignores(root)
        sync_vessel_seat_lance_index(root, os_dir, replace_seed=True)
        _purge_extra_developer_sids_from_vessel_lance(os_dir)

        status = get_workspace_mode_status(root)
        status["previous_mode"] = previous_mode
        status["changed"] = True
        return status

    # ------------------------------------------------------------------
    # Transition B: -> Developer GitOps Mode (`developer`)
    # ------------------------------------------------------------------
    if not current_vessel:
        status = get_workspace_mode_status(root)
        status["previous_mode"] = previous_mode
        status["changed"] = False
        return status

    vcfg_current = VesselConfig.load(root / "config" / "vessel.json")
    vessel_snap_payload = {
        "saved_at": _utc_now_iso(),
        "vessel_cfg": json.loads((root / "config" / "vessel.json").read_text(encoding="utf-8"))
        if (root / "config" / "vessel.json").is_file()
        else None,
        "agents_md": (root / "AGENTS.md").read_text(encoding="utf-8", errors="ignore")
        if (root / "AGENTS.md").is_file()
        else None,
        "vessel_md": (root / "VESSEL.md").read_text(encoding="utf-8", errors="ignore")
        if (root / "VESSEL.md").is_file()
        else None,
        "handoff_md": (root / "HANDOFF.md").read_text(encoding="utf-8", errors="ignore")
        if (root / "HANDOFF.md").is_file()
        else None,
    }
    _atomic_write_utf8(vessel_snap_path, json.dumps(vessel_snap_payload, indent=2) + "\n", harden=True)

    dev_snap: Dict[str, Any] = {}
    if dev_snap_path.is_file() and not dev_snap_path.is_symlink():
        try:
            loaded_ds = json.loads(dev_snap_path.read_text(encoding="utf-8"))
            if isinstance(loaded_ds, dict):
                dev_snap = loaded_ds
        except Exception:
            dev_snap = {}

    # Remove active Vessel markers & Vessel-only root handbooks (leaving conversations.db, profile.md, memory-wiki/ intact)
    for rel_rm in (
        os.path.join("config", "vessel.json"),
        "VESSEL.md",
        os.path.join("docs", "VESSEL_OS.md"),
    ):
        target_rm = root / rel_rm
        if target_rm.is_file():
            target_rm.unlink()
    for maybe_empty_dir in (root / "config", root / "docs"):
        if maybe_empty_dir.is_dir() and not maybe_empty_dir.is_symlink():
            try:
                if not any(maybe_empty_dir.iterdir()):
                    maybe_empty_dir.rmdir()
            except OSError:
                pass

    # Restore or remove Vessel pre-push hook
    pre_push_path = root / ".git" / "hooks" / "pre-push"
    if pre_push_path.exists():
        _assert_not_symlink(pre_push_path)
    if dev_snap.get("had_custom_pre_push") and isinstance(dev_snap.get("pre_push_hook"), str):
        _atomic_write_utf8(pre_push_path, dev_snap["pre_push_hook"], harden=False, executable_on_posix=True)
    elif pre_push_path.is_file():
        try:
            hook_txt = pre_push_path.read_text(encoding="utf-8", errors="ignore")
            if _is_vessel_pre_push_hook(hook_txt):
                pre_push_path.unlink()
        except OSError:
            pass

    # Restore Developer AGENTS.md, TOOLS.md, and HANDOFF.md
    if isinstance(dev_snap.get("agents_md"), str) and dev_snap["agents_md"].strip():
        _atomic_write_utf8(root / "AGENTS.md", dev_snap["agents_md"], harden=False)
    else:
        tpl_agents = Path(_HERE) / "templates" / "default_AGENTS.md"
        base_agents = (
            tpl_agents.read_text(encoding="utf-8")
            if tpl_agents.is_file()
            else "# 🤖 J.O.S.H.U.A. - Universal Operating System\n"
        )
        carried_op = operator_name or vcfg_current.operator_name or ""
        _atomic_write_utf8(
            root / "AGENTS.md",
            _personalize_developer_agents_md(base_agents, carried_op),
            harden=False,
        )

    if isinstance(dev_snap.get("tools_md"), str) and dev_snap["tools_md"].strip():
        _atomic_write_utf8(root / "TOOLS.md", dev_snap["tools_md"], harden=False)

    if isinstance(dev_snap.get("handoff_md"), str) and dev_snap["handoff_md"].strip():
        _atomic_write_utf8(root / "HANDOFF.md", dev_snap["handoff_md"], harden=False)
    elif (root / "HANDOFF.md").is_file():
        (root / "HANDOFF.md").unlink()

    _restore_developer_docs_to_disk(os_dir)

    # Update CONFIG.json preserving active `models` configuration
    current_cfg: Dict[str, Any] = {}
    if cfg_file.is_file():
        try:
            loaded_cur = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(loaded_cur, dict):
                current_cfg = loaded_cur
        except Exception:
            current_cfg = {}

    snap_cfg: Dict[str, Any] = {}
    if isinstance(dev_snap.get("config_json"), str):
        try:
            parsed_sc = json.loads(dev_snap["config_json"])
            if isinstance(parsed_sc, dict):
                snap_cfg = parsed_sc
        except Exception:
            snap_cfg = {}

    base_dev_cfg = dict(snap_cfg) if snap_cfg else dict(current_cfg)
    if isinstance(current_cfg.get("models"), dict) and current_cfg["models"]:
        base_dev_cfg["models"] = current_cfg["models"]

    dev_settings = (
        dict(base_dev_cfg.get("settings") or {})
        if isinstance(base_dev_cfg.get("settings"), dict)
        else {}
    )
    dev_settings["mode"] = "developer"
    dev_settings.pop("vessel_template", None)
    dev_settings["obsidian_vault_path"] = str(root / "memory-wiki")
    dev_settings["allowed_root"] = str(root)

    dev_identity = (
        dict(snap_cfg.get("agent_identity"))
        if isinstance(snap_cfg.get("agent_identity"), dict)
        else {
            "name": "J.O.S.H.U.A.",
            "role": "Universal Operating Agent and Systems Orchestrator.",
            "version": engine_ver,
        }
    )
    dev_identity["version"] = engine_ver

    restored_cfg: Dict[str, Any] = {
        **base_dev_cfg,
        "mode": "developer",
        "agent_identity": dev_identity,
        "paths": {
            "project_root": str(root),
            "os_root": str(os_dir),
            "aim_root": str(os_dir),
            "core_dir": str(os_dir / "core"),
            "docs_dir": str(os_dir / "docs"),
            "hooks_dir": str(os_dir / "hooks"),
            "archive_dir": str(os_dir / "archive"),
            "archive_raw_dir": str(os_dir / "archive" / "raw"),
            "memory_dir": str(os_dir / "memory_lance"),
            "continuity_dir": str(os_dir / "continuity"),
            "src_dir": str(os_dir / ".aim_core"),
            "wiki_dir": str(root / "memory-wiki"),
        },
        "settings": dev_settings,
    }
    _atomic_write_utf8(cfg_file, json.dumps(restored_cfg, indent=2) + "\n", harden=True)

    _sync_developer_lance_index(root, os_dir)

    status = get_workspace_mode_status(root)
    status["previous_mode"] = previous_mode
    status["changed"] = True
    return status


def configure_mode_parser(parser: argparse.ArgumentParser) -> None:
    """Configure CLI arguments for `./aim mode`."""
    parser.add_argument(
        "action",
        nargs="?",
        default="status",
        help="Action: status (default), toggle, auto (vessel/easy/on), or developer (dev/standard/off)",
    )
    parser.add_argument(
        "--path",
        default=None,
        help="Optional target J.O.S.H.U.A. workspace directory (defaults to current project root)",
    )
    parser.add_argument(
        "--template",
        choices=VALID_TEMPLATES,
        default=None,
        help="Seat template when enabling Auto Memory Mode (personal, concierge, analyst)",
    )
    parser.add_argument("--name", default=None, help="Friendly assistant persona name for Auto Memory Mode")
    parser.add_argument("--operator-name", default=None, help="Operator display name")
    parser.add_argument("--operator-email", default=None, help="Operator email")
    parser.add_argument(
        "--force-upstream",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit deterministic JSON payload")


def execute_mode_args(args: argparse.Namespace, *, default_workspace: str) -> int:
    """Execute parsed `./aim mode` arguments and print human or `--json` output."""
    target_ws = getattr(args, "path", None) or default_workspace
    as_json = bool(getattr(args, "as_json", False))
    raw_action = getattr(args, "action", None) or "status"

    try:
        norm_action = normalize_mode_action(raw_action)
        if norm_action == "status":
            result = get_workspace_mode_status(target_ws)
        else:
            result = switch_workspace_mode(
                target_ws,
                norm_action,
                template=getattr(args, "template", None),
                vessel_name=getattr(args, "name", None),
                operator_name=getattr(args, "operator_name", None),
                operator_email=getattr(args, "operator_email", None),
                force_upstream=bool(getattr(args, "force_upstream", False)),
            )
    except ValueError as exc:
        if as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        if as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"[ERROR] Mode command failed: {exc}", file=sys.stderr)
        return 1

    if as_json:
        print(json.dumps(result, indent=2))
    else:
        badge = "ON (Vessel / Baton-Relay)" if result["auto_memory"] else "OFF (Developer GitOps)"
        if result["changed"]:
            print(
                f"[SUCCESS] Switched workspace mode: {result['previous_mode']} -> {result['mode']} "
                f"({result['mode_label']})"
            )
        else:
            print(f"Workspace Mode: {result['mode_label']} ({result['mode']})")
        print(f"  Workspace:    {result['workspace_dir']}")
        print(f"  Auto Memory:  {badge}")
        if result.get("template"):
            print(f"  Template:     {result['template']} ({result.get('vessel_name')})")
        print(
            f"  Memory State: memory-wiki={'YES' if result['has_memory_wiki'] else 'NO'} | "
            f"conversations.db={'YES' if result['has_conversations_db'] else 'NO'}"
        )
    return 0
