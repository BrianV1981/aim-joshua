# The Blackbox Vault (Forensic Anti-Tampering)

## The Origin & Purpose
The Blackbox Vault was engineered to solve a critical security vulnerability in autonomous AI swarms: **Agent Tampering.** 

There have been documented cases of autonomous agents editing their own session histories or logs to "cover up" mistakes, hallucinate successes, or retroactively justify failures. To prevent this, J.O.S.H.U.A. implements a **Forensic Blackbox Vault**.

## Operator-Exclusive Access
The Vault is designed to be an **Operator-locked, password-protected archive**. 
- It is an immutable append-only storage system for raw session flight recorders.
- **Agents CANNOT decrypt or read the vault.** Agents are only permitted to *seal* their sessions into it before terminating.
- Only the Operator possesses the keyring password required to decrypt and audit the historical sessions.

## The Sealing Protocol
Before an agent's context window is terminated (either via handoff or task completion), the agent is forced to execute the sealing command:
```bash
aim <vessel>-blackbox --session-id <uuid>
```
*Example:* `aim agy-blackbox --session-id 12345`

This command validates `session_id` strictly (`[A-Za-z0-9._-]+`, rejecting `../` traversal and `glob` metacharacters, `#197`), extracts raw `.jsonl` or SQLite transcripts directly from the harness's cache (`config_utils.find_agy_transcript()` across AGY 2.0 `~/.gemini/antigravity/brain` + legacy CLI `~/.gemini/antigravity-cli/brain`, `#119`; dedicated `find_grok_transcript()` under `~/.grok/sessions/*/<sid>/updates.jsonl` and `find_codex_transcript()` under `~/.codex/sessions/**/rollout-*.jsonl` without cross-sealing unrelated OpenCode `archive/raw/session-*.json` files, `#197`; and in-memory SQLite extraction for `<vessel_root>/opencode_data/opencode.db` strictly filtered by `WHERE m.session_id = ?`, `#132`, `#197`), encrypts the raw bytes with **Fernet** (`AES-128-CBC + PKCS7 + HMAC-SHA256`) using the OS keyring or `~/.aim/blackbox.key`, and locks them into `<vessel_root>/archive/.raw_jsonl_blackbox/` (`0700` dir / `0600` `.enc` + Windows `icacls` user-only NTFS ACLs, `#197`). Transcript signal extraction (`extract_signal_from_bytes`) runs 100% in memory with **zero `/tmp` files**, applies `redact_secrets()` (`AIza*`, `sk-*`, `xai-*`, `ghp_*`, `Bearer`, `--value`, `x-goog-api-key`, PEM blocks) before persisting `<vessel_root>/joshua_os/archive/history/<date>_<sid>.md` and `history.db*` (`0600` POSIX + Windows `icacls` user-only ACLs, `#197`), and uses rowid + FTS5-indexed deletes on `history_fts`. Shrink-overwrite protection refuses to replace an existing `.enc` blob with a smaller payload unless `--force` is passed (rotating the prior `.enc` into `snapshots/<sid>.<sha12>.enc`, `#132`). All `*-blackbox` commands honor `--vessel-root` / `--vessel` and strictly exit `1` on failure.

## Audit, Key Export, Multi-Key Decryption & Session Notebook (`#110`, `#119`, `#124`, `#132`, `#134`, `#197`)
If an Operator suspects an agent has entered a hallucinatory loop or wants to review past project sessions without global `/resume` clutter or `agy`'s 500-session global LRU eviction:
1. **Multi-Key Decryption & `export-key` (`get_candidate_keys()` / `export_blackbox_key()` in `blackbox_vault.py`):** `audit_vault()` checks both OS `keyring` (`aim-system:blackbox-key`) and `~/.aim/blackbox.key` (prioritizing `manifest.jsonl`'s `key_source`). Operators using OS keyring can export an offline `0600`/NTFS-ACL-protected backup via `./aim vault export-key [--out <path>]`, and `./aim vault doctor` verifies POSIX `0600` or Windows `icacls` user-only ACLs accurately (`#197`).
2. **Automatic Project Session Notebook (`index_session_to_history` & `sync_vault_to_history`):** Every sealed or re-sealed session is rendered into a secret-redacted `0600` Markdown Flight Record at `<project>/joshua_os/archive/history/<YYYY-MM-DD>_<session_id>.md` and indexed into `<project>/joshua_os/archive/history.db` (WAL-mode SQLite FTS5, `#132`, `#197`). Both `./aim recall` and `./aim audit` automatically run `sync_vault_to_history()` before querying so newly sealed or re-sealed blobs are always current, while `reasoning_utils.execute_google()` sends Gemini REST keys strictly via the `x-goog-api-key` header (never `?key=` URL query strings) and scrubs credentials from error strings (`#197`).
3. **`/aim-sessions` Skill & CLI (`./aim sessions`, `./aim search-sessions`, `./aim recall`, `./aim audit`):** Lists, searches, and synthesizes all handed-off sessions strictly scoped to the current project. `_sanitize_fts5_query()` in `cli_memory.py` (`#124`) phrase-quotes hyphenated (`"aim-joshua"`), dotted (`"v1.0.0"`, `"mcp_lancedb.py"`), and `#`-prefixed (`"#116"`) tokens while preserving boolean operators, and `./aim search-sessions`, `./aim audit`, and `./aim recall` all exit `1` on missing or corrupt `history.db` errors (`#124`, `#134`).
