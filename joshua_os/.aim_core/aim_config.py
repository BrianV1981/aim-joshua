#!/usr/bin/env python3
import copy
import json
import os
import subprocess
import sys
import time
from rich import print as rprint
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
import questionary

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from config_utils import (
    CONFIG_PATH,
    OS_ROOT,
    PROJECT_ROOT,
    load_config as _load_validated_config,
    resolve_venv_python,
    save_config_atomic,
)
from reasoning_utils import generate_reasoning
from aim_vault import get_key, set_key

AIM_ROOT = OS_ROOT
console = Console()


def _clear_screen():
    """Clear terminal via Rich Console without shelling out via os.system (#152, #199)."""
    console.clear()


def load_config(config_path=None):
    """Load CONFIG.json with validated defaults so missing/partial files never KeyError (#199)."""
    cfg = _load_validated_config(config_path=config_path or CONFIG_PATH)
    if not isinstance(cfg, dict):
        cfg = {}
    if not isinstance(cfg.get("models"), dict):
        cfg["models"] = {}
    if not isinstance(cfg.get("settings"), dict):
        cfg["settings"] = {}
    return cfg


CONFIG = load_config()

tui_style = questionary.Style([
    ('qmark', 'fg:#FF9D00 bold'),
    ('question', 'bold'),
    ('answer', 'fg:#5F819D bold'),
    ('pointer', 'fg:#FF9D00 bold'),
    ('highlighted', 'fg:#FF9D00 bold'),
    ('selected', 'fg:#5F819D'),
    ('separator', 'fg:#6C6C6C'),
    ('instruction', ''),
    ('text', ''),
    ('disabled', 'fg:#858585 italic')
])


def test_provider(provider, model, endpoint, brain_type="default_reasoning", auth_type="API Key"):
    """Validates the provider configuration with a simple prompt without mutating live CONFIG (#199)."""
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

            # Pass temp_config to generate_reasoning. Use a 60s timeout so health checks for flagship models pass.
            resp = generate_reasoning("Respond with 'OK'", brain_type=brain_type, config=temp_config, timeout=60)
            if "Error" in resp or "Exception" in resp:
                return False, resp
            if "ok" in resp.lower():
                return True, resp
            return False, f"Unexpected response shape: {resp}"
        except Exception as e:
            return False, str(e)


def setup_secrets_menu():
    while True:
        _clear_screen()
        rprint(Panel("[bold cyan]A.I.M. SECRET VAULT[/bold cyan]\nSovereign Credential Management"))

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
        ).ask()

        if not choice or choice == "Back":
            break

        provider = choice.split()[1].lower()
        key_name = next(kn for p, kn in common_keys if p == provider)
        set_key("aim-system", key_name)


def setup_cognitive_tier(tier_name):
    CONFIG.setdefault("models", {})
    CONFIG.setdefault("settings", {})
    rprint(Panel(f"[bold blue]Tier Configuration: {tier_name.upper()}[/bold blue]"))

    provider = questionary.select(
        "Select Provider:",
        choices=["google", "openrouter", "anthropic", "codex-cli", "local (ollama)", "openai-compat"],
    ).ask()
    if not provider:
        return

    auth_type = "api_key"
    if provider in ["google", "codex-cli"]:
        auth_type = questionary.select(
            "Authentication Method:",
            choices=["API Key", "OAuth (System Default / CLI)"],
        ).ask()
        if not auth_type:
            return

    model = ""
    endpoint = ""
    key_name = None

    if provider == "google":
        selection_mode = questionary.select(
            "Select Mode:",
            choices=["All Models (Full List)", "Other (Manual)"],
        ).ask()
        if not selection_mode:
            return

        if selection_mode == "All Models (Full List)":
            model_choices = [
                "agy-3.1-pro-preview",
                "agy-3-flash-preview",
                "agy-2.5-pro",
                "agy-2.5-flash",
                "agy-2.5-flash-lite",
            ]
            model = questionary.select("Select Google Model:", choices=model_choices).ask()
        else:
            model = questionary.text("Enter Google Model ID (e.g., agy-3.1-pro-preview):").ask()
        if not model:
            return
        endpoint = "https://generativelanguage.googleapis.com"
        if "API Key" in auth_type:
            key_name = "google-api-key"
        else:
            # REGRESSION GUARD: Do NOT trigger `subprocess.run(["agy", "login"])` here.
            # The Antigravity CLI intercepts it and traps the user in an interactive chat session,
            # requiring a double Ctrl+C to escape back to the TUI. (See Issue #24)
            rprint("[cyan]Delegating authentication natively to the Antigravity CLI...[/cyan]")
            rprint("[yellow]Please ensure you are authenticated by running 'agy login' in a separate terminal.[/yellow]")
            key_name = None
    elif provider == "codex-cli":
        model_choices = ["gpt-5.4", "gpt-5.4-mini", "gpt-5.3-codex", "gpt-5.3-codex-spark", "Other (Manual)"]
        model = questionary.select("Select Codex Model:", choices=model_choices).ask()
        if model == "Other (Manual)":
            model = questionary.text("Enter Codex Model ID (e.g., gpt-5.4):").ask()
        if not model:
            return
        if "OAuth" in auth_type:
            rprint("[cyan]Triggering Codex CLI Login...[/cyan]")
            try:
                subprocess.run(["codex", "login"], check=True)
            except Exception as exc:
                rprint(f"[red]Failed to trigger 'codex login' ({exc}). Is it installed?[/red]")
        else:
            key_name = "openai-api-key"
    elif provider == "openrouter":
        model_choices = [
            "anthropic/claude-3.5-sonnet",
            "google/agy-2.0-flash-001",
            "deepseek/deepseek-r1",
            "openai/gpt-4o",
            "meta-llama/llama-3.3-70b-instruct",
            "Other (Manual)",
        ]
        model = questionary.select("Select OpenRouter Model:", choices=model_choices).ask()
        if model == "Other (Manual)":
            model = questionary.text("Enter OpenRouter Model ID (e.g., provider/model):").ask()
        if not model:
            return
        endpoint = "https://openrouter.ai/api/v1"
        key_name = "openrouter-api-key"
    elif provider == "anthropic":
        model_choices = [
            "claude-3-5-sonnet-20241022",
            "claude-3-5-haiku-20241022",
            "claude-3-opus-20240229",
            "Other (Manual)",
        ]
        model = questionary.select("Select Anthropic Model:", choices=model_choices).ask()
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

    # Verify key exists
    if key_name and not get_key("aim-system", key_name):
        rprint(f"[yellow]Warning: {key_name} is not set in the vault.[/yellow]")
        if questionary.confirm("Set it now?").ask():
            set_key("aim-system", key_name)

    # Test
    clean_provider = provider.replace(" (ollama)", "")
    success, msg = test_provider(clean_provider, model, endpoint, tier_name, auth_type)
    if success:
        rprint(f"[green]Test Success: {msg}[/green]")
        CONFIG.setdefault("models", {})[tier_name] = {
            "provider": clean_provider,
            "model": model,
            "endpoint": endpoint,
            "auth_type": auth_type,
        }
        save_config(CONFIG)
    else:
        rprint(f"[red]Test Failed: {msg}[/red]")
        if questionary.confirm("Save anyway?").ask():
            CONFIG.setdefault("models", {})[tier_name] = {
                "provider": clean_provider,
                "model": model,
                "endpoint": endpoint,
                "auth_type": auth_type,
            }
            save_config(CONFIG)

def mcp_server_menu():
    venv_py = resolve_venv_python(AIM_ROOT)
    mcp_script = os.path.join(AIM_ROOT, ".aim_core", "mcp_lancedb.py")
    engine_root = None
    try:
        import aim_engine

        candidate = aim_engine.engine_root()
        if aim_engine.is_installed(candidate):
            engine_root = candidate
            venv_py, mcp_script = aim_engine.engine_paths(candidate)
    except Exception:
        engine_root = None
    while True:
        _clear_screen()
        rprint(Panel("[bold green]A.I.M. MCP SERVER CONTROL[/bold green]\nModel Context Protocol Integration (search_lancedb)"))
        status = "[bold green]READY (stdio)[/bold green]" if os.path.isfile(mcp_script) else "[bold red]MISSING[/bold red]"
        rprint(f"Server Script: {status}\n")
        rprint("[cyan]Connection Command for IDEs & CLIs:[/cyan]")
        rprint(f"[yellow]{venv_py} {mcp_script}[/yellow]\n")

        choice = questionary.select(
            "MCP Actions:",
            choices=[
                "1. Auto-Register search_lancedb Across Detected Harnesses",
                "2. View Manual MCP Client JSON Snippet",
                "3. Back",
            ],
        ).ask()

        if not choice or choice == "3. Back":
            break

        if "1." in choice:
            import register_mcp

            touched = register_mcp.register_all_harnesses(
                project_root=PROJECT_ROOT, force=True, engine_root=engine_root
            )
            target = f"shared engine ({engine_root})" if engine_root else "project engine"
            rprint(f"[green]Registered search_lancedb for {target}: {', '.join(touched)}[/green]")
            input("\nPress Enter to continue...")
        elif "2." in choice:
            config_example = {
                "mcpServers": {
                    "search_lancedb": {
                        "command": venv_py,
                        "args": [mcp_script],
                    }
                }
            }
            rprint(f"[yellow]{json.dumps(config_example, indent=2)}[/yellow]")
            input("\nPress Enter to continue...")


def save_config(config):
    save_config_atomic(config, config_path=CONFIG_PATH)



def rag_model_matrix_menu():
    while True:
        _clear_screen()
        rprint(Panel("[bold green]RAG Model Matrix[/bold green]\nAssign embedding and reasoning models for active RAG pipelines."))

        matrix_table = Table(title="RAG Model Assignments")
        matrix_table.add_column("Task", style="cyan")
        matrix_table.add_column("Provider", style="magenta")
        matrix_table.add_column("Model", style="yellow")

        models_config = CONFIG.setdefault("models", {})

        # 1. Embedding
        matrix_table.add_row(
            "1. Embedding (Vector Math)",
            models_config.get("embedding_provider", "local"),
            models_config.get("embedding", "nomic-embed-text"),
        )
        # 2. Generative Reasoning
        gen = models_config.get("default_reasoning") if isinstance(models_config.get("default_reasoning"), dict) else {}
        matrix_table.add_row(
            "2. Generative Reasoning",
            gen.get("provider", "NOT SET"),
            gen.get("model", "N/A"),
        )

        rprint(matrix_table)

        choice = questionary.select(
            "Select a pipeline to configure:",
            choices=["1. Embedding", "2. Generative Reasoning", "3. Back"],
        ).ask()

        if not choice or choice.startswith("3."):
            break

        if choice.startswith("1."):
            provider = questionary.select("Provider:", choices=["local", "google", "openai-compat"]).ask()
            if not provider:
                continue
            model = questionary.text(
                "Model Name (e.g. nomic-embed-text):",
                default=models_config.get("embedding", "nomic-embed-text"),
            ).ask()
            if model is None:
                continue
            endpoint = questionary.text(
                "Endpoint URL (if local/compat):",
                default=models_config.get("embedding_endpoint", "http://127.0.0.1:11434/api/embeddings"),
            ).ask()
            if endpoint is None:
                continue
            models_config["embedding_provider"] = provider
            models_config["embedding"] = model
            models_config["embedding_endpoint"] = endpoint
            save_config(CONFIG)
        elif choice.startswith("2."):
            setup_cognitive_tier("default_reasoning")


def main_menu():
    health_cache = {}

    while True:
        _clear_screen()
        rprint(Panel("[bold green]A.I.M. SOVEREIGN COCKPIT v2.0[/bold green]\nCognitive Orchestration Layer"))

        table = Table(title="Cognitive Status & Health")
        table.add_column("Tier", style="cyan")
        table.add_column("Provider", style="magenta")
        table.add_column("Model", style="yellow")
        table.add_column("Health", justify="center")
        table.add_column("Diagnostics", style="dim")

        models_config = CONFIG.setdefault("models", {})
        settings_config = CONFIG.setdefault("settings", {})
        tiers = ["default_reasoning"]
        tier_labels = {
            "default_reasoning": "Primary Brain",
        }
        for t in tiers:
            raw_details = models_config.get(t)
            details = raw_details if isinstance(raw_details, dict) else {"provider": "NOT SET", "model": "N/A"}
            status_indicator, diag_msg = health_cache.get(t, ("[white]○[/white]", ""))
            table.add_row(
                tier_labels.get(t, t),
                details.get("provider", "NOT SET"),
                details.get("model", "N/A"),
                status_indicator,
                diag_msg,
            )
        rprint(table)

        choice = questionary.select(
            "Main Settings:",
            choices=[
                "1. Run Cognitive Health Check",
                "2. Manage Secret Vault",
                "3. Configure Primary Brain",
                "4. Manage MCP Server",
                "5. Archive Retention",
                "6. RAG Model Matrix (Dynamic Config)",
                "7. Exit",
            ],
            style=tui_style,
        ).ask()

        if not choice or choice.startswith("7. Exit"):
            break

        if choice.startswith("1."):
            for i, t in enumerate(tiers):
                details = models_config.get(t)
                if not isinstance(details, dict) or details.get("provider") in (None, "", "NOT SET"):
                    health_cache[t] = ("[red]●[/red]", "NOT SET")
                    continue
                success, msg = test_provider(
                    details["provider"],
                    details.get("model", ""),
                    details.get("endpoint", ""),
                    t,
                    details.get("auth_type", "API Key"),
                )
                if success:
                    health_cache[t] = ("[bold green]●[/bold green]", "OK")
                elif "[ERROR: CAPACITY_LOCKOUT]" in str(msg):
                    health_cache[t] = ("[bold yellow]⚠[/bold yellow]", "Server Capacity Exhausted (Google-side). Try again later.")
                else:
                    health_cache[t] = ("[bold red]●[/bold red]", str(msg)[:60])

                if i < len(tiers) - 1:
                    time.sleep(2)
        elif choice.startswith("2."):
            setup_secrets_menu()
        elif choice.startswith("3."):
            setup_cognitive_tier("default_reasoning")
        elif choice.startswith("4."):
            mcp_server_menu()
        elif choice.startswith("5."):
            rprint("[cyan]Set retention days for raw logs and proposals.[/cyan]")
            rprint("[yellow]Enter '0' to deactivate automatic purge.[/yellow]")
            days = questionary.text(
                "Retention Days:",
                default=str(settings_config.get("archive_retention_days", 0)),
            ).ask()
            if days and days.isdigit():
                settings_config["archive_retention_days"] = int(days)
                save_config(CONFIG)
        elif choice.startswith("6."):
            rag_model_matrix_menu()

if __name__ == "__main__":
    try: main_menu()
    except KeyboardInterrupt: sys.exit(0)
