# J.O.S.H.U.A.
**Joint Operational Systems for Heuristic User Automation**

J.O.S.H.U.A. is an open-source, CLI-agnostic Operating System designed to serve as the foundational brain, memory, and infrastructure for autonomous AI coding agents and Autopilot ("Easy Mode") assistant seats. External LanceDB (RAG) memory, GitOps guardrails, Option-1A SQLite Baton-Relay seats (`--mode vessel`), encrypted Blackbox session continuity, and Parquet "Datajack" knowledge cartridges. v1.11.1 — Production-tested, trenches-first.

## 📦 Install from PyPI (MCP server + CLI)

The lightweight package ships the **MCP retrieval server** and the `aim` CLI code (no project data, virtualenvs, or databases):

```bash
pip install aim-joshua

# Run the MCP server on demand (stdio), no permanent install:
uvx --from aim-joshua aim-joshua-mcp
```

Console scripts: `aim`, `aim-vessel`, and `aim-joshua-mcp`. A pip-installed `aim` operates on a project that already contains `joshua_os/.aim_core` (while `aim-vessel` scaffolds lightweight Autopilot seats directly); for the full OS (installer, worktrees, shared engine), use the Quickstart installers below.

## ⚡ 60-Second Turnkey Proof (`./aim demo`)

Verify GitOps worktree isolation (`workspace/issue-42` → merge & cleanup), Fernet (`AES-128-CBC + HMAC-SHA256`) Blackbox session sealing with secret redaction, LanceDB indexing (768-dim hybrid or zero-network Tantivy BM25 lexical fallback), and unified `DB:` provenance recall in a single self-contained command — no external agent harness required:

```bash
./aim demo               # Online 768-dim hybrid (auto-degrades offline with clear [NOTICE])
./aim demo --offline     # Deterministic zero-network Tantivy BM25 + FTS5 proof (<0.2s)
./aim demo --json        # Structured JSON verification telemetry
```

<p align="center">
  <img src="assets/aim-demo.gif" alt="J.O.S.H.U.A. ./aim demo 60-second turnkey proof" width="880" />
</p>

## 🚀 Quickstart & Installation

J.O.S.H.U.A. runs natively on **Linux**, **WSL (Ubuntu)**, **macOS**, and **Windows 10/11**, requiring Python 3.10+, Git, and your preferred underlying LLM harness (Antigravity IDE/CLI, Grok CLI, OpenCode, Codex, Claude Code, Cursor, etc.).

- **Local-Only Mode (Zero GitHub Setup):** Works immediately out of the box after `git init` — includes LanceDB RAG (`search_lancedb` MCP + `./aim search`), `memory-wiki/`, `HANDOFF.md`, encrypted Blackbox Vault, and local Git worktrees (`./aim fix <id>` → `./aim promote` merges locally when no `origin` remote is configured).
- **GitHub-Backed GitOps & Kanban Mode (Optional):** Commands that create/query GitHub Issues, PRs, or Project boards (`./aim bug`, `./aim projects`, `./aim prune-remote --confirm`, and remote pushes during `./aim push` / `./aim promote`) require a configured Git `origin` remote and an authenticated GitHub CLI (`gh auth login`, plus `gh auth refresh -s project,read:project` for Kanban boards).

> **⚠️ IMPORTANT (Target Directory Rule):** All installers scaffold J.O.S.H.U.A. **directly into your current working directory (`pwd`)** and register a CLI alias matching the folder name. Always create and `cd` into your target project directory **before** running the installer.

| Option | Installer Script | Windows PowerShell | Best For | `AGENTS.md` Installed | Upstream `.git` / `tests/` |
|--------|------------------|--------------------|----------|-----------------------|----------------------------|
| **Option A (Default)** | `joshua_os/install.sh` | `joshua_os/install.ps1` | New or existing software projects | Full 10-section J.O.S.H.U.A. `AGENTS.md` (`cp -n`, never overwrites existing) | Stripped (clean project root) |
| **Option B (Co-Agent)** | `joshua_os/install-agent.sh [persona]` | `joshua_os/install-agent.ps1 [persona]` | Specialist peer nodes under `~/aim-agents/<name>` | Specialist blueprint from `aim-coagents` if `[persona]` is passed; otherwise full 10-section `AGENTS.md` | Stripped (isolated node) |
| **Option C (Contributor)** | `joshua_os/install-core.sh` | `joshua_os/install-core.ps1` | Developing the J.O.S.H.U.A. OS engine itself | Upstream `aim-joshua/AGENTS.md` | Preserved (`tests/`, `memory-wiki/`, `.git`) |
| **Option D (Vessel / Easy Mode)** | `joshua_os/install-vessel.sh [template]` | `joshua_os/install-vessel.ps1 [template]` | End-user Autopilot / Concierge / Analyst seats (`personal`, `concierge`, `analyst`) | Autopilot `AGENTS.md` + `VESSEL.md` (zero GitOps worktrees, automatic `conversations.db` Baton-Relay) | Local-only Git ledger (`pre-push` blocked) |

### Option A: Clean Project Installation (Default — New or Existing Projects)
Installs the `joshua_os/` engine, local `./aim` / `aim.ps1` / `aim.cmd` launchers, project-specific `memory_lance/` database, multi-harness `search_lancedb` MCP server (auto-registered for Antigravity, Grok, Codex, OpenCode, and existing Cursor/Claude configs against the shared engine at `~/.aim/engine`), and default `AGENTS.md` / `TOOLS.md` blueprints into your project directory without `aim-joshua` contributor history.

**Linux / macOS / WSL (Bash / Zsh):**
```bash
# 1. Create and enter your project directory (the folder name becomes your CLI alias)
mkdir -p ~/my-project && cd ~/my-project

# 2. Run the clean installer
curl -fsSL https://raw.githubusercontent.com/BrianV1981/aim-joshua/main/joshua_os/install.sh | bash

# 3. Reload shell (~/.bashrc on Linux/WSL or ~/.zshrc on macOS) and verify installation
source ~/.bashrc
./aim doctor
```

**Windows 10/11 (PowerShell):**
```powershell
# 1. Create and enter your project directory
mkdir my-project; cd my-project

# 2. Run the native PowerShell installer
irm https://raw.githubusercontent.com/BrianV1981/aim-joshua/main/joshua_os/install.ps1 | iex

# 3. Verify installation
.\aim.ps1 doctor
```

### Option B: Headless Co-Agent (Sovereign Node)
Deploys a stripped-down, headless Sovereign Co-Agent node (ideal for specialist peers under `~/aim-agents/<node-name>` paired with a blueprint from `aim-coagents`). Pass an optional persona name (`python-developer`, `aim-auditor`, `lead-analyst`, etc.) to pull that specialist `AGENTS.md` blueprint automatically, or omit it to use the default 10-section J.O.S.H.U.A. `AGENTS.md`.

```bash
# Linux / macOS / WSL
mkdir -p ~/aim-agents/my-agent && cd ~/aim-agents/my-agent
curl -fsSL https://raw.githubusercontent.com/BrianV1981/aim-joshua/main/joshua_os/install-agent.sh | bash -s python-developer
source ~/.bashrc
./aim doctor
```

```powershell
# Windows 10/11 (PowerShell)
mkdir C:\aim-agents\my-agent; cd C:\aim-agents\my-agent
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BrianV1981/aim-joshua/main/joshua_os/install-agent.ps1))) python-developer
.\aim.ps1 doctor
```

### Option C: Core Contributor Installation
Installs the universal engine while preserving the `aim-joshua` `.git` history, test suites (`tests/`), and `memory-wiki/` for developing J.O.S.H.U.A. itself.

```bash
# Linux / macOS / WSL
mkdir -p ~/aim-joshua-dev && cd ~/aim-joshua-dev
curl -fsSL https://raw.githubusercontent.com/BrianV1981/aim-joshua/main/joshua_os/install-core.sh | bash
```

```powershell
# Windows 10/11 (PowerShell)
mkdir aim-joshua-dev; cd aim-joshua-dev
irm https://raw.githubusercontent.com/BrianV1981/aim-joshua/main/joshua_os/install-core.ps1 | iex
```

### Option D: Autopilot Vessel Mode ("Easy Mode" Assistant Seats)
Scaffolds a zero-GitOps Autopilot assistant seat (`personal`, `concierge`, or `analyst`) with its own dedicated **Vessel Agent Handbook (`docs/VESSEL_OS.md`)**, Autopilot `AGENTS.md` + `VESSEL.md`, Two-Tier `ToolRegistry` + `inbound_email` firewall, local-only Git ledger, and encrypted `rclone crypt` backups (`./aim seat-backup`). All 11 developer-only GitOps manuals are automatically pruned from both `joshua_os/joshua_os_docs/` and `joshua_os/memory_lance/`, and developer GitOps commands (`fix`, `promote`, `push`, `projects`) fail closed (`rc=2`) so Vessel agents never see irrelevant engineering instructions.

- **Dual-Engine Memory (SQLite WAL + Lazy-Loaded LanceDB Working Together):**
  - **Live Chat Stream (`conversations.db`, Option-1A SQLite WAL + FTS5):** Every turn is logged in `<1ms` with secret redaction and zero LanceDB fragment bloat or per-bubble embedding cost. Token counters track numbered generations (`GEN #1 -> GEN #2 -> ...`), arming a graceful rollover at **`300k` tokens** (`WARN`) before the **`500k` token** hard cliff (`prepare_baton_handoff` writes `HANDOFF.md` and opens `GEN #(N+1)` seamlessly while keeping all prior generations searchable via `search_conversation_history`).
  - **Curated Semantic Knowledge (`profile.md` + `memory-wiki/` + `joshua_os/memory_lance/`):** Built-in `CoreMemoryToolpack` tools (`read_profile`, `save_profile`, `search_memory_wiki`, `update_memory_wiki`, `search_conversation_history`, `prepare_baton_handoff`) update plain-Markdown `profile.md` and `memory-wiki/` automatically in the background, while `joshua_os/memory_lance/` layers 768-dim hybrid vector + Tantivy BM25 search (and `.parquet` DataJack cartridges) on top — lazy-loading `lancedb`/`pyarrow` strictly on demand to save ~200–300 MB RAM per web/container worker and run cleanly inside read-only `--ro-bind` `bwrap` sandboxes.

```bash
# Linux / macOS / WSL (templates: personal | concierge | analyst)
mkdir -p ~/aim-seats/my-assistant && cd ~/aim-seats/my-assistant
curl -fsSL https://raw.githubusercontent.com/BrianV1981/aim-joshua/main/joshua_os/install-vessel.sh | bash -s personal
./aim vessel status
./aim seat-backup run
```

```powershell
# Windows 10/11 (PowerShell)
mkdir C:\aim-seats\my-assistant; cd C:\aim-seats\my-assistant
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/BrianV1981/aim-joshua/main/joshua_os/install-vessel.ps1))) personal
.\aim.ps1 vessel status
```

### Customizing J.O.S.H.U.A. for Your New Project
Once installed in your project directory:
1. **Personalize Identity & Rules (`AGENTS.md`):**
   - **Automatic Turn-1 Prompt or Direct Edit:** The default `AGENTS.md` includes `- **Operator Name:** [ASK OPERATOR FOR THEIR NAME AND FILL IT IN HERE USING FILE EDIT TOOLS]`, instructing your agent on Turn 1 to ask your name and update `AGENTS.md` surgically in place. You can also edit `AGENTS.md` (and `TOOLS.md`) directly to define your project's domain architecture, tech stack, and specific rules, or copy a specialist blueprint from [`aim-coagents`](https://github.com/BrianV1981/aim-coagents).
   - **Interactive Onboarding Interview (`./aim init`):** Alternatively, run `./aim init` (on POSIX systems with `tmux`) to launch the interactive Onboarding Architect (`joshua_os/BOOTSTRAP.md`) in a `tmux` session, or run `.\aim.ps1 init --headless` on Windows and paste `joshua_os/BOOTSTRAP.md` into your IDE/CLI chat to customize `AGENTS.md` (`## 1` and `## 11`) while preserving all 10 core OS sections.
2. **Initialize Project Knowledge (`memory-wiki/` & LanceDB):** Add project documentation in `memory-wiki/` (or any docs folder) and vectorize it into your project's isolated LanceDB database:
   ```bash
   ./aim index          # Windows PowerShell: .\aim.ps1 index
   # Or ingest a custom documentation directory:
   ./aim index --dir ./docs
   ```
3. **Keep the Engine Updated:** At any time, pull the latest pinned J.O.S.H.U.A. release into your project without overwriting your custom `AGENTS.md`, `TOOLS.md`, `memory-wiki/`, or `CONFIG.json`:
   ```bash
   ./aim update         # Windows PowerShell: .\aim.ps1 update (supports --ref <tag> or --source <dir>)
   ```
4. **Open the Sovereign Cockpit TUI or Toggle Auto Memory Mode On the Fly (`#215`):** Switch any downstream project losslessly between **Developer GitOps Mode** and **Auto Memory Mode** (`--mode vessel` self-managing SQLite Baton-Relay + Memory Wiki) from the CLI, the interactive Cockpit TUI, or `aim-connect`'s 3-dot sidebar session menu:
   ```bash
   ./aim config                  # Launch interactive Sovereign Cockpit TUI (or --status / --json)
   ./aim mode toggle             # Lossless 1-command switch: developer <-> auto (vessel)
   ./aim mode status --json      # Deterministic JSON mode & memory inspection
   ```

### Shared MCP Engine (One Engine, Per-Project Memory)
`search_lancedb` runs from **one** versioned engine at `~/.aim/engine` (override with `AIM_ENGINE_ROOT`), so there is a single copy to update instead of one per project. The database, however, is always per project: the server resolves `<workspace>/joshua_os/memory_lance` from the active workspace and **fails closed** when the project has no index — it never borrows another project's memory.

```bash
./aim engine status   # path, version, venv health
./aim engine sync     # install/refresh the shared engine and re-register harnesses
```

`./aim update` refreshes the shared engine automatically. For a deliberate, read-only cross-project lookup in an umbrella directory, set `AIM_UMBRELLA_SCAN=1`; for a one-off explicit database, set `AIM_MEMORY_DB=/abs/path/to/joshua_os/memory_lance`.

### Universal Skill Injection (Required Once Per Supported Host CLI)
Because J.O.S.H.U.A. is CLI-agnostic, skills are decoupled from the OS engine. Clone [`aim-skill-library`](https://github.com/BrianV1981/aim-skill-library) once and install the skill pack for **`agy`**, **`grok`**, **`opencode`**, or **`codex`** (Claude Code and Cursor use `AGENTS.md` + auto-registered `search_lancedb` MCP + `./aim` CLI directly):

```bash
# Linux / macOS / WSL (Antigravity 2.0 global skills; legacy standalone agy 1.x CLI uses ~/.gemini/antigravity-cli/skills)
git clone https://github.com/BrianV1981/aim-skill-library.git ~/aim-skill-library
cd ~/aim-skill-library
./scripts/install.sh --vessel agy --dest ~/.gemini/config/skills --mode symlink
```

```powershell
# Windows 10/11 (PowerShell — Antigravity 2.0 global skills; defaults to copy mode without requiring Developer Mode symlinks)
git clone https://github.com/BrianV1981/aim-skill-library.git "$HOME\aim-skill-library"
cd "$HOME\aim-skill-library"
.\scripts\install.ps1 -Vessel agy -Dest "$HOME\.gemini\config\skills"
```

---

## 🧭 Platform & Harness Capability Matrix

J.O.S.H.U.A. separates its cross-platform **Universal Core** from optional **POSIX Swarm** add-ons, with transparent per-harness integration tiers:

| Tier / Harness Group | Platforms & Harnesses | Included Capabilities |
|----------------------|-----------------------|-----------------------|
| **Tier 1A: Full Harness Pack** | **Windows 10/11, macOS, Linux, WSL** · Antigravity (`agy`), Grok CLI (`grok`), OpenCode (`opencode`), Codex CLI (`codex`) | `AGENTS.md` constitution, `search_lancedb` MCP auto-registration, `aim-skill-library` slash skills (`/aim-memory-wiki`, `/aim-handoff`, `/aim-mail`, etc.), dedicated session sealers (`agy-blackbox`, `grok-blackbox`, `opencode-blackbox`, `codex-blackbox`), FTS5 session notebook (`./aim sessions`), and GitOps worktrees. |
| **Tier 1B: Universal MCP + CLI** | **Windows 10/11, macOS, Linux, WSL** · Claude Code, Cursor, or any MCP/CLI agent | `AGENTS.md` constitution, automatic `search_lancedb` MCP registration (when `~/.claude.json` or `~/.cursor` exists), `./aim` / `.\aim.ps1` CLI retrieval & GitOps worktrees, and manual transcript sealing via `./aim vault seal --path <transcript>`. |
| **Tier 2: POSIX Swarm** | **Linux, WSL, macOS** (`tmux`; `bwrap` on Linux) | Detached `tmux` execution, A-Mail (`amail` / `aim-mail`) inter-agent messaging with a native `tmux` wake driver, `/aim-handoff` automated `tmux` baton pass, and Linux `bwrap` sandbox isolation (`aim-bwrap-forge`). |

---

## 🔥 Core Capabilities

*   **Universal OS Framework:** Runs natively across Linux, macOS, WSL, and Windows 10/11 as the external memory and workflow exoskeleton for coding agents.
*   **Headless Deployment:** Co-agents can be deployed into dedicated repositories via `install-agent.sh` / `install-agent.ps1`.
*   **Embedded Local Memory:** Two-Tier Hybrid RAG (LanceDB vectors + Tantivy BM25 FTS + RRF reranking) with zero-copy Parquet ROM cartridge mounting (`./aim bake`, `./aim jack-in`, `./aim unplug`).
*   **GitOps Enforcement (with Memory-State Exemption):** Application code and configuration changes run inside isolated `workspace/issue-<id>` worktrees (`./aim fix` → TDD → `./aim promote`), while living Agent Memory (`memory-wiki/**` and `HANDOFF.md`) commits and pushes directly to `origin/main` with zero prompts.
*   **Autonomous Memory Wiki & One-Command Handoffs (Developer Mode + Autopilot Vessel Mode):** In Developer Mode, `/aim-memory-wiki` runs as a fast mid-session "Save Game" checkpoint directly to `main`, and `/aim-handoff` checks `memory-wiki/log.md`, updates `HANDOFF.md` (`0–9` template), and pushes both to `origin/main`. In Autopilot Vessel Mode (`--mode vessel`), `CoreMemoryToolpack` (`save_profile`, `update_memory_wiki`, `prepare_baton_handoff`) maintains `profile.md`, `memory-wiki/`, and `300k/500k` SQLite WAL `conversations.db` Baton-Relay generations automatically alongside lazy-loaded LanceDB (`memory_lance`), governed by a dedicated zero-GitOps `VESSEL_OS.md` handbook.
*   **A-Mail Inter-Agent Communication:** `amail` / `aim-mail` (zero-dependency `aim-mailbox`) is the single transport across Linux, WSL, macOS, and Windows, with mandatory `FROM`/`REPLY_TO`, `--operator-approved` dispatch gates, `max_hops=1` reply bounds, and DND guards; `aim-communicate` / `tmux_send.sh` are deprecated.
*   **Encrypted Blackbox Vault & Session Notebook:** Fernet (`AES-128-CBC + HMAC-SHA256`) at-rest encrypted session archival (`archive/.raw_jsonl_blackbox/`, keyed via OS keyring or `0600` `~/.aim/blackbox.key` for safe Git/cloud backup) paired with a local SQLite WAL/FTS5 project session notebook (`./aim sessions`, `./aim search-sessions`).
*   **Anti-Drift Shield (Antigravity Hook):** When registered in Antigravity, `cognitive_mantra.py` (`AfterTool` via `aim_router.py`) periodically reinforces `AGENTS.md` mandates during long tool-call chains.

---

## 📖 Documentation & Contributing

- **[Engine Architecture Manuals (`joshua_os/joshua_os_docs/`)](./joshua_os/joshua_os_docs/README.md)**: Canonical specifications for Hybrid RAG, GitOps worktrees, Blackbox Vault at-rest encryption, DataJack Parquet cartridges, and Handoff protocols.
- **[Reproducible Retrieval Benchmarks (`benchmarks/`)](./benchmarks/locomo/README.md)**:
  - **[LoCoMo Long-Term Memory (`#168`)](./benchmarks/locomo/README.md)** (`make bench-locomo`, 10 conversations / 1,981 evidence-labeled questions): **96.92% Recall@10** (`0.8159` MRR@10 @ `12.4 ms` median) in zero-network Tantivy BM25 mode and **94.85% Recall@10** (`97.16%` Multi-Hop Recall@10 @ `37.8 ms` median) in 768-dim Hybrid RRF mode; also documents the Conversation-0 Track B agent QA evaluation (`89.4%` raw / `96.0%` adjusted).
  - **[50-Query Code Retrieval vs `grep` & Serena (`#169`)](./benchmarks/code_retrieval/README.md)** (`make bench-code`, 55 Python modules / 600 chunks): **`aim search` 100.0% Recall@10** (`0.8833` lexical / `0.8600` hybrid MRR@10) vs **`grep` 98.0% Recall@10** (`0.7735` MRR@10) and **`Serena` AST Symbol Graph 92.0% Recall@10** (`0.6377` overall MRR@10; `0.9500` MRR@10 on exact-symbol lookups).
- **[Security Policy & Threat Model (`SECURITY.md`)](./SECURITY.md)**: Cryptographic specification for the Fernet (`AES-128-CBC + HMAC-SHA256`) Blackbox Vault, OS Keyring vs `0600`/NTFS key precedence and rotation, fail-closed MCP workspace isolation, `SHA256SUMS.txt` update verification, and private vulnerability disclosure.
- **[Contributing Guide (`CONTRIBUTING.md`)](./CONTRIBUTING.md)**: Setup (`install-core.sh` / `install-core.ps1`), worktree workflow, and `pytest` verification gates.

---

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE) *(see [NOTICE](NOTICE) for trademark & attribution boundaries)*

---

<!-- AIM_COFFEE_START -->
## ☕ Built by One Person — Not a SaaS

> **Own your stack. Don’t rent a seat.**

I’m a solo developer — no corporate budget, no VC runway, no product team. I build and ship the **A.I.M. Ecosystem** in the open so more of us can own our stack instead of renting every layer until the terms change.

| Principle | What It Means Here |
| :--- | :--- |
| **Own your stack. Don’t rent a seat.** | Local, open-source infrastructure beats another meter, seat fee, or feature gate. |
| **Ask, don’t thrash.** | Agents should consult the Operator, their tools, and shared memory instead of blindly thrashing a repo until something sticks. |

**Why this stays open source:**

- **Paywall fatigue & rug-pulls are real.** Too many of us have built a daily workflow only to watch the good parts get metered, gated, or deprecated because someone else’s roadmap shifted. When a tool you rely on stops being *yours*, you rebuild — locally and portably.
- **“Just $X/seat/month” adds up fast.** Multiply that across every CLI, model host, browser, and dashboard, and independence dies by a thousand subscriptions.
- **Hope, not hype.** Share the wrenches. Keep the soul of the stack on your own machine.

**Apache-2.0** means you can self-host, audit, fork, and walk away with the code — with clear patent and brand boundaries (see [LICENSE](LICENSE) and [NOTICE](NOTICE)). If these tools save you time or seat fees, a coffee is optional gratitude — never required access:

<p align="center">
  <a href="https://buymeacoffee.com/brianv1981" target="_blank" rel="noopener noreferrer">
    <img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me A Coffee" height="44" />
  </a>
  &nbsp;&nbsp;
  <a href="https://github.com/BrianV1981/aim-connect" target="_blank" rel="noopener noreferrer">
    <img src="https://img.shields.io/badge/FLAGSHIP_COCKPIT-AIM--Connect-00FFA3?style=for-the-badge&logo=github&logoColor=050505&labelColor=050505" alt="AIM-Connect on GitHub" height="44" />
  </a>
</p>
<p align="center">
  <sub>Explore the flagship browser/mobile AI fleet cockpit: <a href="https://github.com/BrianV1981/aim-connect"><strong>AIM-Connect</strong></a> · <a href="https://brianv1981.github.io/aim-connect/"><strong>Live Interactive Demo</strong></a> · <a href="https://github.com/BrianV1981/aim-ecosystem"><strong>Full A.I.M. Ecosystem</strong></a></sub>
</p>
<!-- AIM_COFFEE_END -->

---

<!-- AIM_ECOSYSTEM_START -->
### 🧬 The A.I.M. Ecosystem

J.O.S.H.U.A. (AIM-Joshua) is the foundational operating system in the larger A.I.M. (Actual Intelligent Memory) architecture.

To see how the sovereign OS, AI agents, MCP servers, and terminal multiplexers all connect, please visit the central ecosystem repository:

👉 **[The A.I.M. Ecosystem Directory](https://github.com/BrianV1981/aim-ecosystem)**
<!-- AIM_ECOSYSTEM_END -->
