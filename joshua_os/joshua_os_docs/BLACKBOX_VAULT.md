# The Blackbox Vault (Encrypted At-Rest Session Archival)

## Purpose & Threat Model
The Blackbox Vault (`<project_root>/archive/.raw_jsonl_blackbox/`) provides portable, encrypted-at-rest archival and cryptographic SHA-256 manifest verification for raw coding-agent session transcripts across harnesses (`agy`, `grok`, `opencode`, `codex`).

- **Cipher & Key Management:** Raw transcript payloads are encrypted with `cryptography.fernet.Fernet` (**`AES-128-CBC + HMAC-SHA256`** authenticated encryption). Keys are stored in the host OS keyring (`aim-system:blackbox-key`) with fallback to a `0600` POSIX / Windows `icacls` user-only host file (`~/.aim/blackbox.key`, or `settings.blackbox_key_path` in `CONFIG.json`; exportable via `./aim vault export-key`, `#197`).
- **In-Memory Parsing, Secret Redaction & Honest Same-UID Threat Model (`#197`):** Encryption protects archived `.enc` blobs at rest (for example when backing up `archive/.raw_jsonl_blackbox/` to cloud storage, NAS, or Git) and detects accidental truncation or post-hoc file edits via `manifest.jsonl` SHA-256 digests. Transcript extraction (`extract_signal_from_bytes`) runs purely in memory without writing temporary `/tmp` files, scrubs API tokens/Bearer credentials/PEM private keys via `redact_secrets()` prior to writing local gitignored `joshua_os/archive/history/*.md` and SQLite WAL `joshua_os/archive/history.db*`, and enforces `0700`/`0600` POSIX modes + Windows `icacls /inheritance:r` user-only NTFS ACLs (`harden_sensitive_path`). Because local CLI agents execute under the Operator's OS user account (UID), the Blackbox Vault is **not** a kernel-enforced privilege boundary against a rogue same-UID local process.
- **Shrink-Overwrite Protection:** If `<session_id>.enc` already exists in the vault and a subsequent seal attempt supplies fewer plaintext bytes than previously recorded in `manifest.jsonl`, `vault_session()` refuses to overwrite the larger archive unless `--force` is explicitly passed. When a session grows (e.g., re-sealed later in the same conversation), the previous `.enc` snapshot is preserved under `archive/.raw_jsonl_blackbox/snapshots/` before atomically replacing `<session_id>.enc`.

## Sealing Commands
To archive a raw coding-harness session transcript into the encrypted vault (standard during Developer Mode session closeouts; Autopilot `--mode vessel` seats instead persist live turns automatically in `conversations.db` and snapshot seats via `./aim seat-backup`), run the harness-specific sealer (strictly validated against `session_id` path traversal and glob metacharacters, with dedicated resolvers for Antigravity, `~/.grok/sessions`, OpenCode SQLite, and `~/.codex/sessions`, `#197`):
```bash
./aim agy-blackbox --session-id <uuid>
./aim grok-blackbox --session-id <id>
./aim opencode-blackbox --session-id <id>
./aim codex-blackbox --session-id <id>
# Or seal any raw JSONL transcript path directly:
./aim vault seal --path /path/to/transcript.jsonl --session-id <id>
```

## Operator Audit, Key Backup & Verification
```bash
./aim vault verify <session_id>    # Verify SHA-256 digest against live file or decrypted blob
./aim vault audit <session_id>     # Decrypt session plaintext to stdout
./aim vault export-key             # Export active key to 0600 / NTFS user-only ~/.aim/blackbox.key
./aim vault doctor                 # Inspect OS keyring and ~/.aim/blackbox.key permissions (POSIX & Windows icacls)
```
