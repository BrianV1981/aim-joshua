# J.O.S.H.U.A. Headless Bootstrap Protocol (`v1.11.1`)

This document outlines the standard procedure for provisioning fresh, isolated J.O.S.H.U.A. developer workspaces, Co-Agent nodes, and Autopilot Vessel seats (`--mode vessel`) non-interactively across Linux, macOS, WSL, and Windows 10/11.

## Prerequisites
- Python 3.10+ (`python3` on POSIX; `py -3` or `python` on Windows 10/11)
- Git (`git`)

## 1. Developer & Co-Agent Workspaces (`--mode clean` / `--mode agent`)
The recommended zero-touch entry point for software repositories, Co-Agent peers, and CI pipelines is `joshua_os/.aim_core/bootstrap_install.py`:

```bash
# Linux / macOS / WSL — Clean Consumer Project
mkdir -p ~/my-project && cd ~/my-project
curl -fsSL https://raw.githubusercontent.com/BrianV1981/aim-joshua/main/joshua_os/install.sh | bash

# Or from an existing local aim-joshua checkout (zero network clone):
python3 /path/to/aim-joshua/joshua_os/.aim_core/bootstrap_install.py \
  --mode clean \
  --target /path/to/my-project \
  --source /path/to/aim-joshua
```

```powershell
# Windows 10/11 (PowerShell)
mkdir C:\Projects\my-project; cd C:\Projects\my-project
irm https://raw.githubusercontent.com/BrianV1981/aim-joshua/main/joshua_os/install.ps1 | iex
```

For Sovereign Co-Agent nodes, use `--mode agent [--persona <blueprint-name>]` (or `install-agent.sh` / `install-agent.ps1`). `bootstrap_install.py` checks `sudo -n true` non-interactively on Linux so headless agents never block on `sudo` password prompts.

## 2. Autopilot Vessel Mode Seats (`--mode vessel` / `install-vessel.*` / `aim-vessel`)
For personal assistants, business concierges, and multi-tenant analyst seats that want automatic `300k/500k` SQLite WAL Baton-Relay (`conversations.db`), automatic `profile.md` & `memory-wiki/` tools (`CoreMemoryToolpack`), lazy-loaded `memory_lance` Hybrid RAG, and zero developer GitOps commands:

```bash
# Linux / macOS / WSL (templates: personal | concierge | analyst)
mkdir -p ~/aim-seats/my-assistant && cd ~/aim-seats/my-assistant
curl -fsSL https://raw.githubusercontent.com/BrianV1981/aim-joshua/main/joshua_os/install-vessel.sh | bash -s personal

# Or offline from a local aim-joshua checkout:
python3 /path/to/aim-joshua/joshua_os/.aim_core/bootstrap_install.py \
  --mode vessel \
  --template concierge \
  --target /path/to/aim-seats/my-assistant \
  --source /path/to/aim-joshua
```

```powershell
# Windows 10/11 (PowerShell)
mkdir C:\aim-seats\my-assistant; cd C:\aim-seats\my-assistant
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BrianV1981/aim-joshua/main/joshua_os/install-vessel.ps1))) personal
```

Vessel provisioning automatically writes the seat's Autopilot `AGENTS.md`, `VESSEL.md`, and `docs/VESSEL_OS.md` handbook, prunes all 11 developer-only GitOps manuals from both `joshua_os/joshua_os_docs/` and `joshua_os/memory_lance/`, installs a local-only `.git/hooks/pre-push` guard, and disables developer GitOps CLI subcommands (`rc=2`). Lightweight seats without full `joshua_os/` can also be scaffolded via `aim-vessel init <dir> --template personal`.

## 3. Re-Initializing or Converting an Installed Workspace (`aim init`)
Inside an already-scaffolded workspace, run headless initialization or convert an untouched project into a Vessel seat:

```bash
# Linux / macOS / WSL — Developer Mode headless init
./aim init --headless

# Convert or re-initialize as an Autopilot Vessel seat
./aim init --mode vessel --template personal --headless

# Windows 10/11 (PowerShell)
.\aim.ps1 init --headless
.\aim.ps1 init --mode vessel --template personal --headless
```

## 4. Verification
Verify the provisioned workspace artifacts and dependencies:
- **Developer / Co-Agent Workspace:** `joshua_os/.aim_core/CONFIG.json`, `joshua_os/memory_lance/`, `memory-wiki/`, and `./aim doctor` (`.\aim.ps1 doctor` on Windows) exiting `0`.
- **Autopilot Vessel Seat:** `docs/VESSEL_OS.md`, `VESSEL.md`, `profile.md`, `conversations.db`, `./aim vessel doctor --json` (`"ok": true`), `./aim doctor` exiting `0`, and `./aim seat-backup run`.
