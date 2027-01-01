#!/usr/bin/env python3
import keyring
import getpass
import sys
import argparse
from rich.console import Console
from rich.table import Table

console = Console()

def set_key(service, key_name, value=None):
    if not value:
        value = getpass.getpass(f"Enter value for {service}:{key_name}: ")
    if not value:
        console.print("[red]Error: Value cannot be empty.[/red]")
        return False
    try:
        keyring.set_password(service, key_name, value)
    except Exception as exc:
        console.print(f"[red]Error: Keyring backend unavailable ({exc}).[/red]")
        return False
    console.print(f"[green]Success: {service}:{key_name} stored in vault.[/green]")
    return True


def get_key(service, key_name):
    try:
        return keyring.get_password(service, key_name)
    except Exception:
        return None

def list_keys():
    # Keyring doesn't easily list keys, so we track common A.I.M. keys
    common_keys = [
        ("aim-system", "google-api-key"),
        ("aim-system", "openrouter-api-key"),
        ("aim-system", "openai-api-key"),
        ("aim-system", "anthropic-api-key"),
        ("aim-system", "reasoning-api-key")
    ]
    
    table = Table(title="A.I.M. Secret Vault")
    table.add_column("Service", style="cyan")
    table.add_column("Key Name", style="magenta")
    table.add_column("Status", style="green")
    
    for svc, name in common_keys:
        val = get_key(svc, name)
        status = "[bold green]SET[/bold green]" if val else "[red]NOT SET[/red]"
        table.add_row(svc, name, status)
    
    console.print(table)

def check_key_file_permissions(bb_key, *, os_name: str | None = None, runner=None) -> tuple[bool, str]:
    """Verify 0600 permissions on POSIX or user-only NTFS ACLs via icacls on Windows (#197)."""
    import os
    from pathlib import Path
    import subprocess

    key_path = Path(bb_key)
    effective_os = os_name or os.name
    run_fn = runner or subprocess.run

    if effective_os == "nt":
        try:
            res = run_fn(
                ["icacls", str(key_path)],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            out = (res.stdout or "")
            broad_principals = ("Everyone:", "BUILTIN\\Users:", "NT AUTHORITY\\Authenticated Users:")
            if res.returncode == 0 and not any(bp.lower() in out.lower() for bp in broad_principals):
                return True, f"{key_path} (NTFS user-only ACL)"
            return False, f"{key_path} (broad NTFS ACL detected; run './aim vault export-key' to restrict)"
        except Exception as exc:
            return False, f"{key_path} (ACL check error: {exc})"

    st = key_path.stat()
    mode = oct(st.st_mode & 0o777)[-3:].zfill(3)
    if mode == "600":
        return True, f"{key_path} (mode 0600)"
    return False, f"{key_path} (mode {mode}, should be 0600)"


def vault_doctor():
    import os
    from pathlib import Path

    table = Table(title="A.I.M. Vault Diagnostics")
    table.add_column("Component", style="cyan")
    table.add_column("Status", style="magenta")
    table.add_column("Details", style="green")

    keyring_ok = False
    keyring_has_bb_key = False
    # 1. Check OS Keyring
    try:
        keyring.set_password("aim-system", "vault-doctor-test", "test")
        val = keyring.get_password("aim-system", "vault-doctor-test")
        if val == "test":
            keyring_ok = True
            table.add_row("OS Keyring", "[green]OK[/green]", "Working properly")
            try:
                keyring.delete_password("aim-system", "vault-doctor-test")
            except Exception:
                pass
            try:
                keyring_has_bb_key = bool(keyring.get_password("aim-system", "blackbox-key"))
            except Exception:
                keyring_has_bb_key = False
        else:
            table.add_row("OS Keyring", "[red]FAIL[/red]", "Could not retrieve test value")
    except Exception as e:
        table.add_row("OS Keyring", "[red]FAIL[/red]", str(e))

    # 2. Check Blackbox Key File / Source
    bb_key = Path.home() / ".aim" / "blackbox.key"
    has_file_key = bb_key.is_file()
    if has_file_key:
        perm_ok, perm_detail = check_key_file_permissions(bb_key)
        if perm_ok:
            table.add_row("Blackbox Key File", "[green]OK[/green]", perm_detail)
        else:
            table.add_row("Blackbox Key File", "[yellow]WARN[/yellow]", perm_detail)
    elif keyring_has_bb_key:
        table.add_row(
            "Blackbox Key File",
            "[cyan]KEYRING-ONLY[/cyan]",
            f"Active key stored in OS Keyring (no file backup at {bb_key})",
        )
    else:
        table.add_row("Blackbox Key File", "[yellow]MISSING[/yellow]", f"Not found at {bb_key}")

    console.print(table)
    console.print("\n[bold]Recovery Information:[/bold]")
    if keyring_has_bb_key and not has_file_key:
        console.print(
            "Your Blackbox key currently lives ONLY in your OS Keyring (no fallback file exists yet)."
        )
        console.print(
            f"Run [bold cyan]./aim vault export-key[/bold cyan] to export a protected backup at "
            f"[bold cyan]{bb_key}[/bold cyan], then store a copy offline."
        )
    elif has_file_key:
        source_note = "OS Keyring + file backup" if keyring_has_bb_key else "local file key"
        console.print(f"Active Blackbox key source: [bold]{source_note}[/bold] ([bold cyan]{bb_key}[/bold cyan]).")
        console.print("Back up this file to a secure offline location to ensure you can always recover encrypted sessions.")
    else:
        console.print(
            "No Blackbox key has been initialized yet. One will be generated automatically on your first session seal "
            "(or run [bold cyan]./aim vault export-key[/bold cyan] to initialize and export it now)."
        )

def main():
    parser = argparse.ArgumentParser(description="A.I.M. Secret Vault Manager")
    subparsers = parser.add_subparsers(dest="command")
    
    set_parser = subparsers.add_parser("set", help="Store a secret")
    set_parser.add_argument("service", help="Service name (e.g., aim-system)")
    set_parser.add_argument("name", help="Key name (e.g., agy-api-key)")
    set_parser.add_argument("--value", help="Value (optional, will prompt if omitted)")
    
    get_parser = subparsers.add_parser("get", help="Retrieve a secret (for testing)")
    get_parser.add_argument("service")
    get_parser.add_argument("name")
    
    subparsers.add_parser("list", help="List status of common keys")
    
    doctor_parser = subparsers.add_parser("doctor", help="Run vault diagnostics and key recovery info")
    export_parser = subparsers.add_parser("export-key", help="Export active Blackbox key to a protected 0600/ACL file")
    export_parser.add_argument("--out", default=None, help="Destination file path (default: ~/.aim/blackbox.key)")

    args = parser.parse_args()

    if args.command == "set":
        set_key(args.service, args.name, args.value)
    elif args.command == "get":
        val = get_key(args.service, args.name)
        if val: console.print(f"Value: {val}")
        else: console.print("[red]Not found.[/red]")
    elif args.command == "list":
        list_keys()
    elif args.command == "doctor":
        vault_doctor()
    elif args.command == "export-key":
        from blackbox_vault import export_blackbox_key

        target, src = export_blackbox_key(args.out)
        console.print(f"[green]Exported Blackbox key ({src.split(':')[0]}) to {target}[/green]")
    else:
        parser.print_help()

if __name__ == "__main__":
    main()
