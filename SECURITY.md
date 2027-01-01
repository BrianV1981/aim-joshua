# Security Policy & Threat Model (`SECURITY.md`)

This document defines the security architecture, trust boundaries, cryptographic controls, key lifecycle, supply-chain verification, and private vulnerability disclosure process for **J.O.S.H.U.A.** (`aim-joshua`).

---

## 1. Supported Versions

Security patches are published to PyPI (`aim-joshua`) and GitHub Releases on the active minor release track:

| Version Series | Supported | Distribution & Verification |
|---|:---:|---|
| **`1.10.x` / `1.9.x` (Current GA)** | ✅ Yes | PyPI Trusted Publishing (OIDC) + GitHub Releases (`SHA256SUMS.txt` verified) |
| **`1.8.x`** | ⚠️ Security fixes via upgrade to `1.10.x` | Upgrade via `pip install -U aim-joshua` or `./aim update` |
| **`< 1.8.0` (Pre-PyPI)** | ❌ No | Legacy pre-PyPI era; migrate to current GA release |

---

## 2. Private Vulnerability Reporting

**Do not report undisclosed security vulnerabilities, exploit proofs-of-concept, or live credentials in public GitHub Issues or Pull Requests.**

- **Preferred Channel (GitHub Private Vulnerability Reporting):** Submit a private advisory directly at:
  `https://github.com/BrianV1981/aim-joshua/security/advisories/new`
- **Direct Maintainer Email:** `brianv1981@gmail.com` (`@BrianV1981`) with subject `[SECURITY] aim-joshua: <short summary>`.
- **Include:** Affected version/commit, operating system, reproduction steps, and impact assessment.
- **Response SLA:** Initial acknowledgment within **48 hours**; triage verdict and remediation timeline within **5 business days**; coordinated disclosure and credit in release notes once a patched release is live.

---

## 3. Protected Assets & Data Classification

| Asset | Location | Sensitivity | Protection Mechanism |
|---|---|---|---|
| **Blackbox Raw Transcripts** | `<workspace>/archive/.raw_jsonl_blackbox/*.enc` (`snapshots/*.enc`) | **Critical** (may contain raw shell output, prompts, or unredacted session state) | Encrypted at rest via **Fernet (`AES-128-CBC + HMAC-SHA256`)**; directory `0700` / files `0600` POSIX + Windows user-only NTFS ACLs; gitignored by default |
| **Blackbox Master Key** | OS Keyring (`aim-joshua-blackbox` / `default`) or `~/.aim/blackbox.key` | **Critical** (decrypts all `.enc` blobs sealed under that key) | OS Keychain / Credential Manager primary; headless file fallback `0600` POSIX + `icacls /inheritance:r` user-only NTFS ACL; never stored inside project repos |
| **Session History Notebook** | `<workspace>/joshua_os/archive/history.db` (`history/*.md`) | **High** (searchable FTS5 flight records) | Pre-write & read-time `redact_secrets()` scrubbing (`AIza*`, `sk-*`, `ghp_*`, `Bearer`, `--value`, PEM keys); SQLite WAL mode; `0600`/NTFS hardened; gitignored |
| **Project Vector Memory** | `<workspace>/joshua_os/memory_lance/` & `archive/cartridges/*.parquet` | **Medium–High** (project architecture & wiki embeddings) | Strict per-project directory isolation; fail-closed MCP resolution; `.lance.lock` advisory write lock; gitignored in consumer repos |
| **Shared MCP Engine** | `~/.aim/engine/` (`engine.prev/`) | **High** (code executed by local AI harnesses) | Version-guarded (`Refusing to downgrade`), staged temp-dir `os.replace` swaps, post-sync import verification, locked dependencies (`requirements.lock`) |
| **Harness Configurations** | `~/.claude.json`, `~/.codex/config.toml`, `~/.gemini/config/mcp_config.json`, `~/.config/opencode/opencode.json` | **High** (user CLI/IDE settings & env tokens) | Non-clobbering surgical key merges (`#151`, `#194`), JSONC/corrupt-file preservation, `0600` mode & dotfile symlink preservation |
| **Retrieval Telemetry** | `~/.aim/mcp_calls.jsonl` (`.prev`) | **Low** (operational metrics) | Raw query strings are **never** logged by default (12-char SHA-256 hash prefix only); `5 MB` rotation; `AIM_NO_TELEMETRY=1` opt-out (`#177`) |

---

## 4. Trust Boundaries & Threat Model

### In-Scope Threats & Mitigations
1. **Cross-Project Context Bleed on Multi-Repo Workstations:**
   - *Threat:* A global MCP server accidentally serves Project A's proprietary design docs or session history while an agent operates in Project B or `$HOME`.
   - *Mitigation:* Strict per-project database resolution (`#141`, `#186`, `#188`) that **fails closed** (`[NO PROJECT MEMORY DB]`) whenever `<workspace>/joshua_os/memory_lance` is absent or when invoked from `$HOME` or a filesystem root (`/` or `C:\`).
2. **Accidental Cloud / Git Exposure of Session Archives:**
   - *Threat:* An operator backs up `archive/.raw_jsonl_blackbox/*.enc` to cloud storage or a remote Git repository.
   - *Mitigation:* Ciphertext blobs are authenticated and encrypted with Fernet (`AES-128-CBC + HMAC-SHA256`) using a host-bound key kept strictly outside the repository (OS Keyring or `~/.aim/blackbox.key`).
3. **Plaintext `/tmp` Leakage or Credential Indexing During Session Sealing:**
   - *Threat:* Multi-user hosts or FTS5 queries expose API keys pasted during a debugging session.
   - *Mitigation:* Transcript extraction and sealing execute purely in memory (`extract_signal_from_bytes()` / `raw_bytes=`, zero `/tmp` intermediate files), and `redact_secrets()` scrubs credentials both prior to `history.db` insertion and again at query read time (`#186`, `#197`).
4. **LAN Exposure of Local Agent Memory Services:**
   - *Threat:* An HTTP MCP server binds to `0.0.0.0`, exposing workspace memory to local-network peers or browser SSRF probes.
   - *Mitigation:* Default transport is zero-port `stdio`. The optional shared daemon (`./aim engine serve`) enforces `validate_loopback_host()`, rejecting any host outside `{"127.0.0.1", "localhost", "::1"}` and requiring explicit per-request workspace identification (`#188`).
5. **Unverified Self-Updates & Archive Extraction Attacks:**
   - *Threat:* Transient API errors downgrade `aim update` to unpinned branch code, or a tampered `.zip` archive traverses paths (`../../`) or plants symlinks.
   - *Mitigation:* `cmd_update` fails closed on missing release tags (`#144`), verifies release `.zip` digests against published `SHA256SUMS.txt` manifests using `hmac.compare_digest()` (`#192`), validates every `ZipInfo` member against path traversal and symlinks before extracting (`safe_extract_zip()`, `#135`), and swaps `joshua_os/` atomically with `.prev` rollback.
6. **Prompt-Driven Memory Poisoning:**
   - *Threat:* Prompt injection coerces an LLM into rewriting long-term vector memory with poisoned instructions.
   - *Mitigation:* J.O.S.H.U.A. has no autonomous LLM memory-write path. `bootstrap_brain.py` chunks and hashes explicit repository files deterministically in Python, quotes all DataFusion SQL filter literals via `sql_quote()` (`#130`), and sanitizes `session_id` inputs against path traversal and glob metacharacters (`#197`).

### Out-of-Scope Threats
- **Same-UID Local Malware / Root Compromise:** Processes running under the same OS user account (or `root` / `SYSTEM`) have equivalent OS privileges to read working trees, unlocked OS keyrings, or `~/.aim/blackbox.key`. For untrusted code execution on Linux/WSL, isolate workloads inside a Tier 2 `bubblewrap` (`bwrap`) sandbox.
- **Compromised Upstream LLM / Embedding API Endpoints:** When an operator configures external cloud LLM or embedding APIs (`google`, `openai-compat`), query/chunk text sent to those endpoints is governed by that provider's TLS transport and data policy (API keys are transmitted via headers such as `x-goog-api-key` or `Authorization: Bearer` and scrubbed from error logs, `#197`; use local `Ollama` + `--offline` / `--allow-lexical-only` for air-gapped operation).

---

## 5. Blackbox Vault Cryptography & Key Lifecycle

### At-Rest Encryption Specification
- **Primitive:** `cryptography.fernet.Fernet` (URL-safe base64-encoded 256-bit key split into a 128-bit `AES-128-CBC` encryption key and a 128-bit `HMAC-SHA256` signing key, CSPRNG 128-bit IV, big-endian 64-bit timestamp, Encrypt-then-MAC verification prior to decryption).
- **Tamper & Truncation Guards:** Every sealed `.enc` blob records its plaintext `sha256_plaintext` and byte length in `manifest.jsonl` (`0600`). Re-sealing a session with a *smaller* transcript is rejected unless `--force` is passed, and forced replacements rotate the prior `.enc` blob into `archive/.raw_jsonl_blackbox/snapshots/<sid>.<sha12>.enc` (`#132`).

### Key Precedence Order
On seal (`get_or_create_key()`):
1. **OS Keyring (Primary):** `keyring.get_password("aim-joshua-blackbox", "default")` (macOS Keychain, Windows Credential Manager, or Linux SecretService/KWallet). If writable and empty, a fresh 256-bit Fernet key is generated and stored in the OS keyring.
2. **Project Config Override:** `settings.blackbox_key_path` in `<workspace>/joshua_os/.aim_core/CONFIG.json` (used primarily for isolated sandboxes and automated tests).
3. **Host File Fallback (Headless / WSL / SSH):** `~/.aim/blackbox.key`, created atomically via `os.open(..., O_WRONLY | O_CREAT | O_TRUNC, 0o600)` and hardened via `harden_sensitive_path()` (`chmod 0600` on POSIX; `icacls <path> /inheritance:r /grant:r "*<UserSID>:(F)"` on Windows).

On decrypt (`get_candidate_keys()`):
- All available candidate keys (preferred `manifest.jsonl` `key_source` first, followed by OS Keyring and file fallback key) are attempted in sequence so sessions sealed across interactive desktop terminals and headless SSH/cron environments remain seamlessly decryptable.

### Key Diagnostics, Backup & Rotation Runbook
```bash
# 1. Inspect active key sources and file/directory permission posture
./aim vault doctor

# 2. Export active keyring/vault key to an encrypted offline backup target (0600 / NTFS user-only)
./aim vault export-key --out ~/.aim/blackbox.key

# 3. Verify sealed session integrity against manifest SHA-256
./aim vault verify <session_id>
```

**Key Rotation Procedure:**
1. Decrypt and archive any historical `.enc` sessions requiring re-keying (or preserve the retiring key offline; `get_candidate_keys()` allows keeping a retiring file key at `~/.aim/blackbox.key` while rotating the primary OS keyring key, or archiving prior `.enc` blobs before rotation).
2. Remove or archive the active key from the OS keyring (`aim-joshua-blackbox` / `default`) and move `~/.aim/blackbox.key` to dated offline cold storage (`~/.aim/blackbox.key.retired-<YYYYMMDD>`, `chmod 0400`).
3. Run `./aim vault doctor` or seal a new session — J.O.S.H.U.A. automatically generates a fresh CSPRNG 256-bit Fernet key, hardens its ACLs, and records key provenance in `manifest.jsonl`.

---

## 6. MCP Server Trust Model & Fail-Closed Database Rule

- **Single Shared Engine, Zero Shared Memory (`#141`, `#150`):** All harnesses (`agy`, `claude`, `codex`, `cursor`, `grok`, `opencode`) point to `~/.aim/engine/joshua_os/.aim_core/mcp_lancedb.py` running inside `~/.aim/engine/joshua_os/venv`. The shared engine directory holds **code only** — never a database or `CONFIG.json`.
- **Workspace Resolution Precedence (`stdio`):**
  1. Explicit `AIM_MEMORY_DB=/abs/path/to/memory_lance` override (when set by the operator).
  2. MCP client `workspaceFolders` root URI.
  3. `AIM_WORKSPACE_ROOT` environment variable.
  4. Process `os.getcwd()`.
- **Fail-Closed Rule:**
  - If the resolved workspace is `$HOME` or a filesystem/drive root (`/` or `C:\`), `search_lancedb` and `recall_memory` **immediately refuse** and return `[NO PROJECT MEMORY DB]` (even if `AIM_UMBRELLA_SCAN=1` is set).
  - If `<workspace>/joshua_os/memory_lance` does not exist, the server fails closed with `[NO PROJECT MEMORY DB]` — it never walks upward into parent folders or falls back to `~/.aim/engine`.
  - Cross-project umbrella reads over immediate child `*/joshua_os/memory_lance` directories require explicit opt-in `AIM_UMBRELLA_SCAN=1` and execute strictly read-only (including RFC 8089 `file:...?mode=ro` SQLite connections for `history.db`, `#186`).
- **Optional HTTP Daemon Hardening (`#188`):** When running `mcp_lancedb.py --transport streamable-http` (`./aim engine serve`), the server binds exclusively to loopback (`127.0.0.1` / `localhost` / `::1`) and **never** falls back to the daemon's own startup `cwd`; every HTTP request must supply an explicit workspace via `X-AIM-Workspace`, `workspaceFolders`, `?workspace=`, or `workspace_path`.

---

## 7. Supply-Chain, Dependency Locking & CI Controls

- **Reproducible Dependency Lock (`#147`):** Runtime dependencies are range-declared in `joshua_os/requirements.txt` / `pyproject.toml` (for library consumers) and exact-pinned across Python `3.10+` and Linux/macOS/Windows in `joshua_os/requirements.lock` (installed by `build_engine_venv()`, `joshua_os/setup.sh`, and CI; refreshed via `make lock`).
- **Automated Vulnerability & Secret Scanning (`#146`, `#147`):**
  - `pip-audit` scans both `joshua_os/requirements.txt` and `joshua_os/requirements.lock` on every push/PR and uploads JSON audit artifacts.
  - `gitleaks` scans commits on `main`, `fix/**`, `feature/**`, PRs, and weekly scheduled full-history runs.
  - GitHub **Dependabot** (`.github/dependabot.yml`) monitors `pip` dependencies and GitHub Actions workflows weekly.
- **Trusted Release Pipeline (`#191`, `#192`, `#202`):** Releases build in GitHub Actions (`.github/workflows/release.yml`), pass a clean-virtualenv wheel install and full `pytest` gate prior to publish, authenticate to PyPI via **OIDC Trusted Publishing** (zero long-lived PyPI API tokens), and publish `SHA256SUMS.txt` covering the wheel, sdist, and deterministic `git archive` `.zip` asset.
