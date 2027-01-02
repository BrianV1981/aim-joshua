#!/usr/bin/env python3
"""J.O.S.H.U.A. Sovereign Cockpit TUI (`./aim config` / `./aim tui`, Issue #215).

Interactive Rich + Questionary control center and `--status` / `--json` headless snapshot for:
- Workspace Operating Mode Switcher (Developer GitOps Mode <-> Auto Memory / Vessel Mode)
- Memory, Context Budgets (`context_budget.py`), LanceDB / Baton-Relay Health & Seat Backups
- Shared MCP Engine (`~/.aim/engine`) Sync, Rollback & Multi-Harness Registration
- Prompt-Submit Auto-Recall Hook (`./aim hooks install-recall`)
- RAG & Cognitive Model Matrix (Embeddings + Reasoning) and Secret Vault
"""
from __future__ import annotations

import argparse
import copy
import glob
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Tuple


def _ensure_utf8_stdio() -> None:
    """Reconfigure Windows cp1252 stdout/stderr to UTF-8 before Rich Console binds streams (#183, #215)."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


_ensure_utf8_stdio()

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
import questionary

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from aim_vault import get_key, set_key
from config_utils import (
    CONFIG_PATH,
    OS_ROOT,
    PROJECT_ROOT,
    get_package_version,
    load_config as _load_validated_config,
    resolve_venv_python,
    save_config_atomic,
)
from process_utils import run_cmd
from reasoning_utils import generate_reasoning

AIM_ROOT = OS_ROOT
console = Console()
rprint = console.print


def _clear_screen() -> None:
    """Clear terminal via Rich Console without shelling out (#152, #199)."""
    console.clear()


def _pause_continue() -> None:
    try:
        input("\nPress Enter to continue...")
    except (EOFError, KeyboardInterrupt):
        return


def load_config(config_path: Optional[str] = None) -> Dict[str, Any]:
    """Load CONFIG.json with validated defaults so missing/partial files never KeyError (#199)."""
    cfg = _load_validated_config(config_path=config_path or CONFIG_PATH)
    if not isinstance(cfg, dict):
        cfg = {}
    if not isinstance(cfg.get("models"), dict):
        cfg["models"] = {}
    if not isinstance(cfg.get("settings"), dict):
        cfg["settings"] = {}
    return cfg


def save_config(config: Dict[str, Any]) -> None:
    save_config_atomic(config, config_path=CONFIG_PATH)


CONFIG = load_config()

tui_style = questionary.Style([
    ("qmark", "fg:#FF9D00 bold"),
    ("question", "bold"),
    ("answer", "fg:#5F819D bold"),
    ("pointer", "fg:#FF9D00 bold"),
    ("highlighted", "fg:#FF9D00 bold"),
    ("selected", "fg:#5F819D"),
    ("separator", "fg:#6C6C6C"),
    ("instruction", ""),
    ("text", ""),
    ("disabled", "fg:#858585 italic"),
])


def build_cockpit_snapshot(workspace_dir: Optional[str] = None) -> Dict[str, Any]:
    """Gather a fast (<30ms, zero-network) local OS health & configuration snapshot for `workspace_dir`."""
    ws_root = Path(workspace_dir or PROJECT_ROOT).resolve()
    os_root = ws_root / "joshua_os"
    cfg_path = os_root / ".aim_core" / "CONFIG.json"
    cfg = load_config(str(cfg_path)) if cfg_path.is_file() else copy.deepcopy(CONFIG)
    version = get_package_version(str(os_root), str(ws_root))

    # 1. Mode status
    mode_info: Dict[str, Any] = {
        "mode": "developer",
        "auto_memory": False,
        "mode_label": "Developer GitOps Mode",
        "template": None,
        "vessel_name": None,
        "is_upstream_kernel": False,
    }
    try:
        from mode_switcher import get_workspace_mode_status

        mode_info = get_workspace_mode_status(ws_root)
    except Exception:
        if (ws_root / "config" / "vessel.json").is_file():
            mode_info["mode"] = "vessel"
            mode_info["auto_memory"] = True
            mode_info["mode_label"] = "Auto Memory Mode"

    # 2. Memory & context budgets
    wiki_pages = sorted((ws_root / "memory-wiki" / "pages").glob("*.md")) if (ws_root / "memory-wiki" / "pages").is_dir() else []
    lance_dir = os_root / "memory_lance"
    lance_present = lance_dir.is_dir() and any(p.name.endswith(".lance") for p in lance_dir.iterdir())
    cartridges = sorted(glob.glob(str(os_root / "archive" / "cartridges" / "*.parquet")))

    budget_info: Dict[str, Any] = {"within_budget": True, "total_prompt_bytes": 0, "over_budget_files": []}
    try:
        from context_budget import inspect_context_budgets

        budget_info = inspect_context_budgets(ws_root)
    except Exception:
        pass

    baton_info: Optional[Dict[str, Any]] = None
    if (ws_root / "conversations.db").is_file() and not (ws_root / "conversations.db").is_symlink():
        try:
            from aim_vessel import BatonRelayStore, VesselConfig

            vcfg = VesselConfig.load(ws_root / "config" / "vessel.json")
            baton = BatonRelayStore(
                ws_root / "conversations.db",
                handoff_path=ws_root / "HANDOFF.md",
                context_window=vcfg.model_context_window,
                warn_tokens=vcfg.handoff_warn_tokens,
                cliff_tokens=vcfg.handoff_cliff_tokens,
                max_handoff_bytes=vcfg.max_handoff_bytes,
                preserve_group_acl=vcfg.preserve_group_acl,
            )
            baton_info = baton.get_handoff_state().__dict__
        except Exception:
            baton_info = None

    # 3. Shared MCP engine (`~/.aim/engine`)
    engine_info: Dict[str, Any] = {
        "installed": False,
        "root": None,
        "version": None,
        "rollback_available": False,
        "registered_harnesses": [],
    }
    try:
        import aim_engine

        eroot = aim_engine.engine_root()
        engine_info["root"] = eroot
        engine_info["installed"] = bool(aim_engine.is_installed(eroot))
        engine_info["rollback_available"] = os.path.isdir(f"{eroot}.prev")
        ver_file = os.path.join(eroot, "VERSION")
        if os.path.isfile(ver_file):
            engine_info["version"] = Path(ver_file).read_text(encoding="utf-8").strip()
        reg_file = os.path.join(eroot, "registration.json")
        if os.path.isfile(reg_file):
            reg_data = json.loads(Path(reg_file).read_text(encoding="utf-8"))
            if isinstance(reg_data, dict) and isinstance(reg_data.get("harnesses"), list):
                engine_info["registered_harnesses"] = list(reg_data["harnesses"])
    except Exception:
        pass

    # 4. Prompt-submit auto-recall hooks
    installed_hooks: List[str] = []
    try:
        from recall_hook import inspect_recall_hooks_status

        for item in inspect_recall_hooks_status():
            if item.get("installed"):
                installed_hooks.append(str(item.get("harness")))
    except Exception:
        pass

    # 5. Model matrix
    models_cfg = cfg.get("models") if isinstance(cfg.get("models"), dict) else {}
    reasoning = models_cfg.get("default_reasoning") if isinstance(models_cfg.get("default_reasoning"), dict) else {}

    return {
        "version": version,
        "workspace_dir": str(ws_root),
        "mode": mode_info,
        "memory": {
            "wiki_page_count": len(wiki_pages),
            "lancedb_ready": lance_present,
            "cartridge_count": len(cartridges),
            "context_budget": budget_info,
            "baton_relay": baton_info,
        },
        "engine": engine_info,
        "recall_hooks": installed_hooks,
        "models": {
            "embedding_provider": models_cfg.get("embedding_provider", "local"),
            "embedding_model": models_cfg.get("embedding", "nomic-embed-text"),
            "reasoning_provider": reasoning.get("provider", "NOT SET"),
            "reasoning_model": reasoning.get("model", "N/A"),
        },
        "archive_retention_days": (cfg.get("settings") or {}).get("archive_retention_days", 0),
    }


def render_cockpit_dashboard(
    snapshot: Dict[str, Any],
    *,
    health_cache: Optional[Dict[str, Tuple[str, str]]] = None,
) -> None:
    """Render the Sovereign Cockpit top-level overview panel and status table."""
    mode = snapshot["mode"]
    is_auto = bool(mode.get("auto_memory"))
    if mode.get("is_upstream_kernel"):
        mode_badge = "[bold magenta]UPSTREAM OS KERNEL (Developer GitOps — Mode Locked)[/bold magenta]"
    elif is_auto:
        tpl = mode.get("template") or "personal"
        vname = mode.get("vessel_name") or "J.O.S.H.U.A. Vessel"
        mode_badge = (
            f"[bold cyan]AUTO MEMORY MODE: ON[/bold cyan] "
            f"[dim]({vname} · template={tpl} · self-managing SQLite Baton-Relay + Memory Wiki)[/dim]"
        )
    else:
        mode_badge = (
            "[bold green]DEVELOPER GITOPS MODE[/bold green] "
            "[dim](Worktree Isolation + Kanban + Direct-to-Main Memory — Auto Memory OFF)[/dim]"
        )

    rprint(
        Panel(
            f"[bold green]J.O.S.H.U.A. SOVEREIGN COCKPIT ({snapshot['version']})[/bold green]\n"
            f"Workspace: [yellow]{snapshot['workspace_dir']}[/yellow]\n"
            f"Mode:      {mode_badge}",
            border_style="green" if not is_auto else "cyan",
        )
    )

    table = Table(title="Live OS & Memory Telemetry", expand=False)
    table.add_column("Subsystem", style="cyan")
    table.add_column("Active Configuration", style="yellow")
    table.add_column("Status / Health", style="green")

    mem = snapshot["memory"]
    budget = mem["context_budget"]
    kb = (int(budget.get("total_prompt_bytes") or 0)) / 1024.0
    budget_ok = bool(budget.get("within_budget", True))
    lance_tag = "LanceDB READY" if mem["lancedb_ready"] else "LanceDB UNINDEXED"
    mem_summary = f"{mem['wiki_page_count']} wiki pages · {lance_tag} · {mem['cartridge_count']} cartridges"
    if mem.get("baton_relay"):
        br = mem["baton_relay"]
        mem_summary += f" · GEN #{br['generation_number']} ({br['total_tokens']:,} tok)"
    budget_status = (
        f"[bold green]OK ({kb:.1f} KB)[/bold green]"
        if budget_ok
        else f"[bold yellow]OVER BUDGET ({', '.join(budget.get('over_budget_files') or [])})[/bold yellow]"
    )
    table.add_row("Memory & Budgets", mem_summary, budget_status)

    eng = snapshot["engine"]
    harnesses = ", ".join(eng.get("registered_harnesses") or []) or "none recorded"
    eng_cfg = f"{eng.get('version') or 'uninstalled'} ({harnesses})"
    eng_status = (
        "[bold green]SHARED ENGINE READY[/bold green]"
        if eng.get("installed")
        else "[yellow]PROJECT FALLBACK (run sync)[/yellow]"
    )
    table.add_row("Shared MCP Engine", eng_cfg, eng_status)

    hooks = snapshot.get("recall_hooks") or []
    hook_cfg = ", ".join(hooks) if hooks else "Opt-in (<50ms lexical prompt auto-recall)"
    hook_status = "[bold green]ENABLED[/bold green]" if hooks else "[dim]DISABLED[/dim]"
    table.add_row("Prompt Recall Hook", hook_cfg, hook_status)

    m_info = snapshot["models"]
    table.add_row(
        "Embedding Vector Engine",
        f"{m_info['embedding_provider']} / {m_info['embedding_model']}",
        "[green]768-dim Hybrid RRF[/green]",
    )

    h_ind, h_msg = (health_cache or {}).get("default_reasoning", ("[white]○[/white]", "Untested"))
    table.add_row(
        "Primary Reasoning Brain",
        f"{m_info['reasoning_provider']} / {m_info['reasoning_model']}",
        f"{h_ind} {h_msg}".strip(),
    )

    rprint(table)


def test_provider(
    provider: str,
    model: str,
    endpoint: str,
    brain_type: str = "default_reasoning",
    auth_type: str = "API Key",
) -> Tuple[bool, str]:
    """Validate the provider configuration with a simple prompt without mutating live CONFIG (#199)."""
    with console.status(f"[bold blue]Testing {provider} ({model})...[/bold blue]"):
        try:
            temp_config = copy.deepcopy(CONFIG if isinstance(CONFIG, dict) else {})
            models_block = temp_config.setdefault("models", {})
            tiers_block = models_block.setdefault("tiers", {})
            tiers_block[brain_type] = {
                "provider": provider,
                "model": model,
                "endpoint": endpoint,
                "auth_type": auth_type,
            }

            resp = generate_reasoning("Respond with 'OK'", brain_type=brain_type, config=temp_config, timeout=60)
            if "Error" in resp or "Exception" in resp:
                return False, resp
            if "ok" in resp.lower():
                return True, resp
            return False, f"Unexpected response shape: {resp}"
        except Exception as e:
            return False, str(e)


def workspace_mode_menu() -> None:
    """Interactive menu to switch losslessly between Auto Memory Mode (Vessel) and Developer GitOps Mode."""
    global CONFIG
    while True:
        _clear_screen()
        snap = build_cockpit_snapshot()
        mode = snap["mode"]
        is_auto = bool(mode.get("auto_memory"))

        rprint(
            Panel(
                "[bold cyan]WORKSPACE OPERATING MODE SWITCHER[/bold cyan]\n"
                "• [bold]Auto Memory Mode (Vessel)[/bold]: Self-managing SQLite Baton-Relay (300k/500k rollover) + "
                "profile.md + Memory Wiki — zero manual GitOps or branch worktrees.\n"
                "• [bold]Developer GitOps Mode[/bold]: Isolated './aim fix' worktrees, './aim promote', "
                "GitHub Projects Kanban, and '/aim-handoff' direct-to-main continuity.\n"
                "[dim]Switching is 100% lossless: memory-wiki/, conversations.db, profile.md, and custom AGENTS.md "
                "snapshots are preserved across round-trips.[/dim]"
            )
        )

        if mode.get("is_upstream_kernel"):
            rprint(
                "[yellow]This workspace is the upstream aim-joshua kernel repository and stays locked in "
                "Developer GitOps Mode.[/yellow]"
            )
            _pause_continue()
            return

        current_str = (
            f"Auto Memory Mode ON (template={mode.get('template') or 'personal'}, "
            f"name={mode.get('vessel_name') or 'J.O.S.H.U.A. Vessel'})"
            if is_auto
            else "Developer GitOps Mode (Auto Memory OFF)"
        )
        rprint(f"Current Mode: [bold yellow]{current_str}[/bold yellow]\n")

        if is_auto:
            choices = [
                "1. Switch to Developer GitOps Mode (Disable Auto Memory Mode)",
                "2. Update Auto Memory Template / Assistant Name",
                "3. Back",
            ]
        else:
            choices = [
                "1. Enable Auto Memory Mode (Quick Switch — Personal Assistant Defaults)",
                "2. Enable Auto Memory Mode (Choose Template & Assistant Persona...)",
                "3. Back",
            ]

        choice = questionary.select("Mode Actions:", choices=choices, style=tui_style).ask()
        if not choice or choice.startswith("3."):
            return

        try:
            from mode_switcher import switch_workspace_mode
        except ImportError as exc:
            rprint(f"[red]Mode switcher unavailable: {exc}[/red]")
            _pause_continue()
            return

        try:
            if is_auto and choice.startswith("1."):
                res = switch_workspace_mode(PROJECT_ROOT, "developer")
                CONFIG = load_config()
                rprint(f"[bold green]Switched workspace to {res['mode_label']}![/bold green]")
                _pause_continue()
            elif (not is_auto) and choice.startswith("1."):
                res = switch_workspace_mode(PROJECT_ROOT, "vessel")
                CONFIG = load_config()
                rprint(
                    f"[bold green]Enabled {res['mode_label']} "
                    f"(template={res.get('template')}, assistant={res.get('vessel_name')})![/bold green]"
                )
                _pause_continue()
            else:
                tpl = questionary.select(
                    "Select Auto Memory Seat Template:",
                    choices=[
                        "personal — Everyday personal assistant & research memory",
                        "concierge — Client/customer operations & scheduling seat",
                        "analyst — Deep domain research & executive synthesis seat",
                    ],
                    style=tui_style,
                ).ask()
                if not tpl:
                    continue
                tpl_key = tpl.split(" — ", 1)[0].strip()
                default_name = mode.get("vessel_name") or "J.O.S.H.U.A. Vessel"
                vname = questionary.text("Assistant Display Name:", default=default_name).ask()
                if vname is None:
                    continue
                op_name = questionary.text("Operator Name (optional):", default="").ask()
                if op_name is None:
                    continue
                res = switch_workspace_mode(
                    PROJECT_ROOT,
                    "vessel",
                    template=tpl_key,
                    vessel_name=vname.strip() or default_name,
                    operator_name=op_name.strip() or None,
                )
                CONFIG = load_config()
                rprint(
                    f"[bold green]Configured {res['mode_label']} "
                    f"(template={res.get('template')}, assistant={res.get('vessel_name')})![/bold green]"
                )
                _pause_continue()
        except Exception as exc:
            rprint(f"[red]Mode switch failed: {exc}[/red]")
            _pause_continue()


def memory_and_backups_menu() -> None:
    """Manage context budgets, LanceDB indexing, prompt-submit recall hooks, seat backups, and retention."""
    while True:
        _clear_screen()
        snap = build_cockpit_snapshot()
        mem = snap["memory"]
        budget = mem["context_budget"]
        hooks = snap.get("recall_hooks") or []

        rprint(
            Panel(
                "[bold green]MEMORY, CONTEXT BUDGETS & BACKUPS[/bold green]\n"
                f"Wiki Pages: [cyan]{mem['wiki_page_count']}[/cyan] · "
                f"LanceDB: [cyan]{'READY' if mem['lancedb_ready'] else 'UNINDEXED'}[/cyan] · "
                f"Cartridges: [cyan]{mem['cartridge_count']}[/cyan] · "
                f"Prompt Budget: [cyan]{(int(budget.get('total_prompt_bytes') or 0)) / 1024.0:.1f} KB[/cyan]\n"
                f"Auto-Recall Hook: [yellow]{', '.join(hooks) if hooks else 'Disabled'}[/yellow] · "
                f"Archive Retention: [yellow]{snap['archive_retention_days']} days (0 = keep all)[/yellow]"
            )
        )

        choice = questionary.select(
            "Memory & Continuity Actions:",
            choices=[
                "1. Compact Handoff & Prompt Context Budgets (SHA-256 Vaulted)",
                "2. Re-Index Workspace Memory into LanceDB",
                "3. Toggle Prompt-Submit Auto-Recall Hook (<50ms Lexical Recall)",
                "4. Create Encrypted-Ready Local Seat Backup Snapshot (.tar.gz)",
                "5. Set Archive Retention Days",
                "6. Back",
            ],
            style=tui_style,
        ).ask()

        if not choice or choice.startswith("6."):
            return

        if choice.startswith("1."):
            try:
                from context_budget import (
                    compact_vessel_seat_files,
                    compact_workspace_handoff,
                    detect_workspace_mode,
                )

                if detect_workspace_mode(PROJECT_ROOT) == "vessel":
                    rep = compact_vessel_seat_files(PROJECT_ROOT)
                    if not rep.get("actions"):
                        rprint("[green]All Auto Memory seat files are already within budget.[/green]")
                    else:
                        for act in rep["actions"]:
                            rprint(
                                f"[green]Compacted {act['file']}: "
                                f"{act['before_bytes']:,} -> {act['after_bytes']:,} bytes[/green]"
                            )
                else:
                    handoff_p = os.path.join(PROJECT_ROOT, "HANDOFF.md")
                    if not os.path.isfile(handoff_p):
                        rprint("[yellow]No HANDOFF.md present in workspace root.[/yellow]")
                    else:
                        rep = compact_workspace_handoff(PROJECT_ROOT)
                        if rep.get("changed"):
                            rprint(
                                f"[green]Compacted HANDOFF.md: "
                                f"{rep['before_bytes']:,} -> {rep['after_bytes']:,} bytes[/green]"
                            )
                        else:
                            rprint("[green]HANDOFF.md is already within its 16 KB context budget.[/green]")
            except Exception as exc:
                rprint(f"[red]Compaction failed: {exc}[/red]")
            _pause_continue()
        elif choice.startswith("2."):
            venv_py = resolve_venv_python(AIM_ROOT)
            script = os.path.join(AIM_ROOT, ".aim_core", "bootstrap_brain.py")
            allow_lex = questionary.confirm(
                "Allow lexical-only FTS fallback if embedding server is offline?",
                default=True,
            ).ask()
            if allow_lex is None:
                continue
            cmd = [venv_py, script] + (["--allow-lexical-only"] if allow_lex else [])
            try:
                res = run_cmd(cmd, cwd=PROJECT_ROOT, timeout=300, check=False)
                if res.returncode == 0:
                    rprint("[bold green]Workspace LanceDB index refreshed![/bold green]")
                else:
                    rprint(f"[red]Indexing exited with code {res.returncode}.[/red]")
            except Exception as exc:
                rprint(f"[red]Indexing failed: {exc}[/red]")
            _pause_continue()
        elif choice.startswith("3."):
            try:
                from recall_hook import run_hooks_cli

                if hooks:
                    if questionary.confirm(f"Disable auto-recall hook on {', '.join(hooks)}?", default=False).ask():
                        run_hooks_cli(["install-recall", "--harness", "all", "--uninstall"])
                        rprint("[green]Uninstalled prompt-submit auto-recall hooks.[/green]")
                else:
                    run_hooks_cli(["install-recall", "--harness", "auto"])
                    rprint("[bold green]Installed prompt-submit auto-recall hook across detected harnesses![/bold green]")
            except Exception as exc:
                rprint(f"[red]Recall-hook toggle failed: {exc}[/red]")
            _pause_continue()
        elif choice.startswith("4."):
            try:
                from vessel_backup import create_seat_snapshot

                snap_res = create_seat_snapshot(Path(PROJECT_ROOT))
                rprint(
                    f"[bold green]Snapshot created:[/bold green] {snap_res['archive_path']}\n"
                    f"[dim]SHA-256: {snap_res['sha256']}[/dim]"
                )
            except Exception as exc:
                rprint(f"[red]Seat snapshot failed: {exc}[/red]")
            _pause_continue()
        elif choice.startswith("5."):
            settings_cfg = CONFIG.setdefault("settings", {})
            rprint("[cyan]Set retention days for raw logs and proposals (0 disables automatic purge).[/cyan]")
            days = questionary.text(
                "Retention Days:",
                default=str(settings_cfg.get("archive_retention_days", 0)),
            ).ask()
            if days is not None and days.isdigit():
                settings_cfg["archive_retention_days"] = int(days)
                save_config(CONFIG)
                rprint(f"[green]Archive retention updated to {days} days.[/green]")
                _pause_continue()


def setup_secrets_menu() -> None:
    while True:
        _clear_screen()
        rprint(Panel("[bold cyan]A.I.M. SECRET VAULT[/bold cyan]\nSovereign OS Keyring Credential Management"))

        common_keys = [
            ("google", "google-api-key"),
            ("openrouter", "openrouter-api-key"),
            ("openai", "openai-api-key"),
            ("anthropic", "anthropic-api-key"),
        ]

        table = Table()
        table.add_column("Provider", style="cyan")
        table.add_column("Status", style="green")

        for provider, key_name in common_keys:
            val = get_key("aim-system", key_name)
            status = "[bold green]SET[/bold green]" if val else "[red]NOT SET[/red]"
            table.add_row(provider.capitalize(), status)

        rprint(table)

        choice = questionary.select(
            "Manage Secrets:",
            choices=[f"Set {k.capitalize()} Key" for k, _ in common_keys] + ["Back"],
            style=tui_style,
        ).ask()

        if not choice or choice == "Back":
            break

        provider = choice.split()[1].lower()
        key_name = next(kn for p, kn in common_keys if p == provider)
        set_key("aim-system", key_name)


def setup_cognitive_tier(tier_name: str) -> None:
    CONFIG.setdefault("models", {})
    CONFIG.setdefault("settings", {})
    rprint(Panel(f"[bold blue]Tier Configuration: {tier_name.upper()}[/bold blue]"))

    provider = questionary.select(
        "Select Provider:",
        choices=["google", "openrouter", "anthropic", "codex-cli", "local (ollama)", "openai-compat"],
        style=tui_style,
    ).ask()
    if not provider:
        return

    auth_type = "api_key"
    if provider in ["google", "codex-cli"]:
        auth_type = questionary.select(
            "Authentication Method:",
            choices=["API Key", "OAuth (System Default / CLI)"],
            style=tui_style,
        ).ask()
        if not auth_type:
            return

    model: Optional[str] = ""
    endpoint: Optional[str] = ""
    key_name: Optional[str] = None

    if provider == "google":
        selection_mode = questionary.select(
            "Select Mode:",
            choices=["Recommended Flagship Models", "Other (Manual)"],
            style=tui_style,
        ).ask()
        if not selection_mode:
            return

        if selection_mode == "Recommended Flagship Models":
            model_choices = [
                "gemini-2.5-pro",
                "gemini-2.5-flash",
                "gemini-2.5-flash-lite",
                "agy-3.1-pro-preview",
                "agy-3-flash-preview",
            ]
            model = questionary.select("Select Google Model:", choices=model_choices, style=tui_style).ask()
        else:
            model = questionary.text("Enter Google Model ID (e.g., gemini-2.5-pro):").ask()
        if not model:
            return
        endpoint = "https://generativelanguage.googleapis.com"
        if "API Key" in auth_type:
            key_name = "google-api-key"
        else:
            # REGRESSION GUARD (Issue #24): Never invoke `agy login` inside TUI (traps TTY in interactive chat).
            rprint("[cyan]Delegating authentication natively to the Antigravity CLI...[/cyan]")
            rprint("[yellow]Ensure you are authenticated by running 'agy login' in a separate terminal.[/yellow]")
            key_name = None
    elif provider == "codex-cli":
        model_choices = ["gpt-5.4", "gpt-5.4-mini", "gpt-5.3-codex", "gpt-5.3-codex-spark", "Other (Manual)"]
        model = questionary.select("Select Codex Model:", choices=model_choices, style=tui_style).ask()
        if model == "Other (Manual)":
            model = questionary.text("Enter Codex Model ID (e.g., gpt-5.4):").ask()
        if not model:
            return
        if "OAuth" in auth_type:
            rprint("[cyan]Triggering Codex CLI Login...[/cyan]")
            try:
                run_cmd(["codex", "login"], timeout=120, check=True)
            except Exception as exc:
                rprint(f"[red]Failed to trigger 'codex login' ({exc}). Is it installed?[/red]")
        else:
            key_name = "openai-api-key"
    elif provider == "openrouter":
        model_choices = [
            "anthropic/claude-sonnet-4.5",
            "google/gemini-2.5-pro",
            "openai/gpt-5.4",
            "deepseek/deepseek-r1",
            "meta-llama/llama-3.3-70b-instruct",
            "Other (Manual)",
        ]
        model = questionary.select("Select OpenRouter Model:", choices=model_choices, style=tui_style).ask()
        if model == "Other (Manual)":
            model = questionary.text("Enter OpenRouter Model ID (e.g., provider/model):").ask()
        if not model:
            return
        endpoint = "https://openrouter.ai/api/v1"
        key_name = "openrouter-api-key"
    elif provider == "anthropic":
        model_choices = [
            "claude-sonnet-4-5",
            "claude-opus-4-5",
            "claude-haiku-4-5",
            "Other (Manual)",
        ]
        model = questionary.select("Select Anthropic Model:", choices=model_choices, style=tui_style).ask()
        if model == "Other (Manual)":
            model = questionary.text("Enter Anthropic Model ID:").ask()
        if not model:
            return
        endpoint = "https://api.anthropic.com/v1/messages"
        key_name = "anthropic-api-key"
    elif provider == "local (ollama)":
        model = questionary.text("Ollama Model (e.g., gemma4:e4b):", default="gemma4:e4b").ask()
        if model is None:
            return
        if not model.strip():
            model = "gemma4:e4b"
        endpoint = questionary.text("Ollama Endpoint:", default="http://127.0.0.1:11434/api/generate").ask()
        if endpoint is None:
            return
        if not endpoint.strip():
            endpoint = "http://127.0.0.1:11434/api/generate"

        ctx_val = questionary.text(
            "Ollama Context Window (e.g. 262144 for 256k):",
            default=str(CONFIG.get("settings", {}).get("ollama_num_ctx", 32768)),
        ).ask()
        if ctx_val is None:
            return
        if ctx_val.isdigit():
            CONFIG.setdefault("settings", {})["ollama_num_ctx"] = int(ctx_val)
            save_config(CONFIG)

        key_name = None
    else:  # openai-compat
        model = questionary.text("Model Name:").ask()
        if not model:
            return
        endpoint = questionary.text("Endpoint URL:").ask()
        if not endpoint:
            return
        key_name = "openai-api-key"

    if key_name and not get_key("aim-system", key_name):
        rprint(f"[yellow]Warning: {key_name} is not set in the vault.[/yellow]")
        if questionary.confirm("Set it now?").ask():
            set_key("aim-system", key_name)

    clean_provider = provider.replace(" (ollama)", "")
    success, msg = test_provider(clean_provider, model, endpoint or "", tier_name, auth_type)
    if success:
        rprint(f"[green]Test Success: {msg}[/green]")
        CONFIG.setdefault("models", {})[tier_name] = {
            "provider": clean_provider,
            "model": model,
            "endpoint": endpoint or "",
            "auth_type": auth_type,
        }
        save_config(CONFIG)
    else:
        rprint(f"[red]Test Failed: {msg}[/red]")
        if questionary.confirm("Save anyway?").ask():
            CONFIG.setdefault("models", {})[tier_name] = {
                "provider": clean_provider,
                "model": model,
                "endpoint": endpoint or "",
                "auth_type": auth_type,
            }
            save_config(CONFIG)


def mcp_server_menu() -> None:
    while True:
        _clear_screen()
        venv_py = resolve_venv_python(AIM_ROOT)
        mcp_script = os.path.join(AIM_ROOT, ".aim_core", "mcp_lancedb.py")
        engine_root: Optional[str] = None
        engine_ver = "uninstalled"
        rollback_avail = False
        harnesses: List[str] = []
        try:
            import aim_engine

            candidate = aim_engine.engine_root()
            rollback_avail = os.path.isdir(f"{candidate}.prev")
            if aim_engine.is_installed(candidate):
                engine_root = candidate
                venv_py, mcp_script = aim_engine.engine_paths(candidate)
                vf = os.path.join(candidate, "VERSION")
                if os.path.isfile(vf):
                    engine_ver = Path(vf).read_text(encoding="utf-8").strip()
                rf = os.path.join(candidate, "registration.json")
                if os.path.isfile(rf):
                    rdata = json.loads(Path(rf).read_text(encoding="utf-8"))
                    if isinstance(rdata, dict) and isinstance(rdata.get("harnesses"), list):
                        harnesses = list(rdata["harnesses"])
        except Exception:
            engine_root = None

        status = "[bold green]READY (stdio + HTTP daemon capable)[/bold green]" if os.path.isfile(mcp_script) else "[bold red]MISSING[/bold red]"
        rprint(
            Panel(
                "[bold green]SHARED MCP ENGINE & HARNESS CONTROL[/bold green]\n"
                f"Engine Root:  [cyan]{engine_root or '(project fallback)'}[/cyan] ({engine_ver})\n"
                f"Server State: {status} · Rollback (.prev): [yellow]{'YES' if rollback_avail else 'NO'}[/yellow]\n"
                f"Harnesses:    [yellow]{', '.join(harnesses) if harnesses else '(not recorded yet)'}[/yellow]\n"
                f"Command:      [dim]{venv_py} {mcp_script}[/dim]"
            )
        )

        choice = questionary.select(
            "MCP Engine Actions:",
            choices=[
                "1. Sync Shared Engine (~/.aim/engine) & Register All Detected Harnesses",
                "2. Re-Register search_lancedb Across Detected Harnesses Only",
                "3. Rollback Shared Engine to Previous Version (engine.prev)",
                "4. View Manual MCP Client JSON & Loopback HTTP Daemon Commands",
                "5. Back",
            ],
            style=tui_style,
        ).ask()

        if not choice or choice.startswith("5.") or choice == "3. Back":
            break

        if choice.startswith("1."):
            try:
                import aim_engine
                import register_mcp

                target_root = aim_engine.engine_root()
                skip_build = aim_engine.is_installed(target_root)
                info = aim_engine.install_engine(AIM_ROOT, root=target_root, force=True, build=not skip_build)
                touched = register_mcp.register_all_harnesses(
                    project_root=PROJECT_ROOT, force=True, engine_root=info["root"]
                )
                rprint(
                    f"[bold green]Synced shared engine {info['version']} -> {info['root']}[/bold green]\n"
                    f"Registered harnesses: {', '.join(touched) or '(none detected)'}"
                )
            except Exception as exc:
                rprint(f"[red]Engine sync failed: {exc}[/red]")
            _pause_continue()
        elif choice.startswith("2."):
            try:
                import register_mcp

                touched = register_mcp.register_all_harnesses(
                    project_root=PROJECT_ROOT, force=True, engine_root=engine_root
                )
                target = f"shared engine ({engine_root})" if engine_root else "project engine"
                rprint(f"[green]Registered search_lancedb for {target}: {', '.join(touched) or '(none detected)'}[/green]")
            except Exception as exc:
                rprint(f"[red]Harness registration failed: {exc}[/red]")
            _pause_continue()
        elif choice.startswith("3."):
            try:
                import aim_engine
                import register_mcp

                info = aim_engine.rollback(aim_engine.engine_root())
                touched = register_mcp.register_all_harnesses(
                    project_root=PROJECT_ROOT, force=True, engine_root=info["root"]
                )
                rprint(
                    f"[bold green]Rolled back shared engine to {info['version']}![/bold green]\n"
                    f"Re-registered: {', '.join(touched) or '(none detected)'}"
                )
            except Exception as exc:
                rprint(f"[red]Rollback unavailable: {exc}[/red]")
            _pause_continue()
        elif choice.startswith("4."):
            config_example = {
                "mcpServers": {
                    "search_lancedb": {
                        "command": venv_py,
                        "args": [mcp_script],
                    }
                }
            }
            rprint("[cyan]Standard stdio MCP JSON Snippet:[/cyan]")
            rprint(f"[yellow]{json.dumps(config_example, indent=2)}[/yellow]\n")
            rprint("[cyan]Optional Multi-Pane Loopback HTTP Daemon (#188):[/cyan]")
            rprint("[yellow]  ./aim engine serve --host 127.0.0.1 --port 8765[/yellow]")
            _pause_continue()


def rag_model_matrix_menu() -> None:
    while True:
        _clear_screen()
        rprint(
            Panel(
                "[bold green]RAG & COGNITIVE MODEL MATRIX[/bold green]\n"
                "Assign 768-dim hybrid vector embedding and generative synthesis models."
            )
        )

        matrix_table = Table(title="Active Model Assignments")
        matrix_table.add_column("Pipeline", style="cyan")
        matrix_table.add_column("Provider", style="magenta")
        matrix_table.add_column("Model", style="yellow")

        models_config = CONFIG.setdefault("models", {})
        matrix_table.add_row(
            "1. Embedding (768-dim Vector Math)",
            models_config.get("embedding_provider", "local"),
            models_config.get("embedding", "nomic-embed-text"),
        )
        gen = models_config.get("default_reasoning") if isinstance(models_config.get("default_reasoning"), dict) else {}
        matrix_table.add_row(
            "2. Generative Reasoning (`aim recall` / `aim audit`)",
            gen.get("provider", "NOT SET"),
            gen.get("model", "N/A"),
        )
        rprint(matrix_table)

        choice = questionary.select(
            "Select a pipeline to configure:",
            choices=["1. Embedding Engine", "2. Generative Reasoning Brain", "3. Back"],
            style=tui_style,
        ).ask()

        if not choice or choice.startswith("3."):
            break

        if choice.startswith("1."):
            provider = questionary.select(
                "Embedding Provider:",
                choices=["local", "google", "openai-compat"],
                style=tui_style,
            ).ask()
            if not provider:
                continue
            default_embed_model = (
                "gemini-embedding-001"
                if provider == "google"
                else models_config.get("embedding", "nomic-embed-text")
            )
            model = questionary.text(
                "Embedding Model Name (768-dim):",
                default=default_embed_model,
            ).ask()
            if model is None:
                continue
            default_ep = (
                "https://generativelanguage.googleapis.com"
                if provider == "google"
                else models_config.get("embedding_endpoint", "http://127.0.0.1:11434/api/embeddings")
            )
            endpoint = questionary.text("Endpoint URL:", default=default_ep).ask()
            if endpoint is None:
                continue
            models_config["embedding_provider"] = provider
            models_config["embedding"] = model
            models_config["embedding_endpoint"] = endpoint
            save_config(CONFIG)
            rprint("[green]Saved embedding configuration. Run './aim index --reembed' when switching vector spaces.[/green]")
            _pause_continue()
        elif choice.startswith("2."):
            setup_cognitive_tier("default_reasoning")


def main_menu() -> None:
    health_cache: Dict[str, Tuple[str, str]] = {}

    while True:
        _clear_screen()
        snap = build_cockpit_snapshot()
        render_cockpit_dashboard(snap, health_cache=health_cache)

        mode_action_label = (
            "1. Switch Operating Mode (Currently: Auto Memory Mode ON)"
            if snap["mode"].get("auto_memory")
            else "1. Switch Operating Mode (Currently: Developer GitOps Mode)"
        )
        choice = questionary.select(
            "Cockpit Controls:",
            choices=[
                mode_action_label,
                "2. Memory, Context Budgets & Seat Backups",
                "3. Shared MCP Engine & Harness Registration (~/.aim/engine)",
                "4. RAG & Cognitive Model Matrix (Embeddings + Reasoning)",
                "5. Manage Secret Vault (API Keys)",
                "6. Run Live Cognitive Health Check",
                "7. Exit",
            ],
            style=tui_style,
        ).ask()

        if not choice or choice.startswith("7."):
            break

        if choice.startswith("1."):
            workspace_mode_menu()
        elif choice.startswith("2."):
            memory_and_backups_menu()
        elif choice.startswith("3."):
            mcp_server_menu()
        elif choice.startswith("4."):
            rag_model_matrix_menu()
        elif choice.startswith("5."):
            setup_secrets_menu()
        elif choice.startswith("6."):
            models_config = CONFIG.setdefault("models", {})
            details = models_config.get("default_reasoning")
            if not isinstance(details, dict) or details.get("provider") in (None, "", "NOT SET"):
                health_cache["default_reasoning"] = ("[red]●[/red]", "NOT SET")
            else:
                success, msg = test_provider(
                    details["provider"],
                    details.get("model", ""),
                    details.get("endpoint", ""),
                    "default_reasoning",
                    details.get("auth_type", "API Key"),
                )
                if success:
                    health_cache["default_reasoning"] = ("[bold green]●[/bold green]", "OK")
                elif "[ERROR: CAPACITY_LOCKOUT]" in str(msg):
                    health_cache["default_reasoning"] = (
                        "[bold yellow]⚠[/bold yellow]",
                        "Server Capacity Exhausted. Try again later.",
                    )
                else:
                    health_cache["default_reasoning"] = ("[bold red]●[/bold red]", str(msg)[:60])


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="J.O.S.H.U.A. Sovereign Cockpit TUI & Status Inspector")
    parser.add_argument(
        "--status",
        action="store_true",
        help="Print a non-interactive Cockpit dashboard snapshot and exit",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit the Cockpit telemetry snapshot as JSON and exit",
    )
    args = parser.parse_args(argv)

    if args.as_json:
        print(json.dumps(build_cockpit_snapshot(), indent=2))
        return 0
    if args.status:
        render_cockpit_dashboard(build_cockpit_snapshot())
        return 0

    main_menu()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        sys.exit(0)
