"""TDD regression suite for Issue #197:
1. Dedicated `~/.grok/sessions` & `~/.codex/sessions` resolvers in `cli_vault.py` + `else:` fix in
   `_resolve_reincarnate_transcripts()` (never cross-sealing unrelated OpenCode `session-*.json` files),
   verified with unmocked subprocess CLI tests for `grok-blackbox` and `codex-blackbox`.
2. Strict `session_id` path-traversal & glob validation (`[A-Za-z0-9._-]+`), in-memory transcript
   parsing without `/tmp` files, secret redaction (`AIza*`, `sk-*`, `ghp_*`, `Bearer`, `--value`, PEM)
   before indexing into `history.db` & Flight Record Markdown, and `0700`/`0600` POSIX modes + Windows
   `icacls` user-only ACLs on `blackbox.key`, `history.db*`, and `archive/history/`.
3. Gemini REST API key passed via `x-goog-api-key` header (never in URL) + credential-scrubbed errors.
4. Windows `vault_doctor()` ACL check & `aim vault export-key`, `history.db` sync on re-seals and
   before `recall`/`audit`, and rowid/MATCH-indexed `history_fts` deletes.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import quote

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "joshua_os" / ".aim_core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))


def _fake_secret_samples() -> dict[str, str]:
    # Build synthetic tokens dynamically so static secret scanners never flag test source files.
    return {
        "google": "AIza" + "SyFakeTestKey0123456789abcdefXYZ",
        "openai": "sk-proj-" + "FakeOpenAiToken0123456789abcdef",
        "github": "ghp_" + "FakeGithubPersonalToken0123456789",
        "bearer": "Bearer " + "eyJhbGciOiJIUzI1NiJ9.FakePayloadToken123456",
        "cli_val": "--value " + "SuperSecretCliVaultPassword99!",
        "pem": "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIBOgIBAAJBAFakeKeyBody\n-----END " + "RSA PRIVATE KEY-----",
    }


def test_secret_redaction_in_memory_parsing_and_0600_modes(tmp_path, monkeypatch):
    """H5: Encrypted .enc keeps exact raw bytes, while history.db & flight Markdown redact secrets at 0600 without /tmp."""
    import blackbox_vault

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setattr(blackbox_vault, "DEFAULT_HOST_KEY", fake_home / ".aim" / "blackbox.key")
    monkeypatch.setattr(blackbox_vault, "keyring", None)

    vessel = tmp_path / "vessel"
    (vessel / "joshua_os" / ".aim_core").mkdir(parents=True)
    (vessel / "joshua_os" / "setup.sh").write_text("# marker\n", encoding="utf-8")

    secrets = _fake_secret_samples()
    transcript = tmp_path / "raw_transcript.jsonl"
    raw_lines = [
        json.dumps(
            {
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "created_at": "2027-01-01T00:00:00Z",
                "content": (
                    f"Configure keys: {secrets['google']} and {secrets['openai']} and {secrets['github']} "
                    f"with header Authorization: {secrets['bearer']} and {secrets['cli_val']}\n{secrets['pem']}"
                ),
            }
        ),
        json.dumps(
            {
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "created_at": "2027-01-01T00:00:05Z",
                "content": f"Stored key {secrets['google']} safely. SafeMarkerAlpha.",
            }
        ),
    ]
    transcript.write_text("\n".join(raw_lines) + "\n", encoding="utf-8")

    # Forbid any /tmp/aim_bb_* file creation during index_session_to_history!
    orig_mkstemp = tempfile.mkstemp

    def _guarded_mkstemp(*args, **kwargs):
        prefix = kwargs.get("prefix", "") or (args[1] if len(args) > 1 else "")
        assert not str(prefix).startswith("aim_bb_"), "Transcript parsing must run in-memory without /tmp files!"
        return orig_mkstemp(*args, **kwargs)

    monkeypatch.setattr(tempfile, "mkstemp", _guarded_mkstemp)

    sid = "sess-redact-001"
    ok = blackbox_vault.vault_session(str(transcript), session_id=sid, vessel_root=str(vessel))
    assert ok is True

    # 1. Encrypted forensic blob still decrypts to exact unredacted plaintext bytes (SHA-256 verified)
    assert blackbox_vault.verify_manifest(sid, vessel_root=str(vessel)) is True
    decrypted = blackbox_vault.audit_vault(sid, vessel_root=str(vessel), to_stdout=False)
    assert decrypted == transcript.read_bytes()

    # 2. Cleartext Flight Record Markdown and history.db have ZERO raw secrets
    hist_dir = vessel / "joshua_os" / "archive" / "history"
    md_files = list(hist_dir.glob(f"*_{sid}.md"))
    assert len(md_files) == 1
    md_text = md_files[0].read_text(encoding="utf-8")
    assert "SafeMarkerAlpha" in md_text

    db_path = vessel / "joshua_os" / "archive" / "history.db"
    conn = sqlite3.connect(str(db_path))
    row = conn.execute("SELECT content, title FROM history WHERE session_id = ?", (sid,)).fetchone()
    fts_row = conn.execute("SELECT content FROM history_fts WHERE history_fts MATCH 'SafeMarkerAlpha'").fetchone()
    conn.close()
    assert row is not None and fts_row is not None

    for raw_secret_label, raw_val in secrets.items():
        token_core = raw_val.splitlines()[1] if raw_secret_label == "pem" else raw_val.split()[-1]
        assert token_core not in md_text, f"Secret '{raw_secret_label}' leaked into Flight Record Markdown!"
        assert token_core not in row[0], f"Secret '{raw_secret_label}' leaked into history.db content!"
        assert token_core not in row[1], f"Secret '{raw_secret_label}' leaked into history.db title!"
        assert token_core not in fts_row[0], f"Secret '{raw_secret_label}' leaked into history_fts!"

    # 3. Verify POSIX 0700 / 0600 modes on box, key, history dir, markdown, and history.db
    if os.name != "nt":
        key_file = fake_home / ".aim" / "blackbox.key"
        assert (key_file.stat().st_mode & 0o777) == 0o600
        assert (hist_dir.stat().st_mode & 0o777) == 0o700
        assert (md_files[0].stat().st_mode & 0o777) == 0o600
        assert (db_path.stat().st_mode & 0o777) == 0o600
        box_dir = vessel / "archive" / ".raw_jsonl_blackbox"
        assert (box_dir.stat().st_mode & 0o777) == 0o700
        assert ((box_dir / f"{sid}.enc").stat().st_mode & 0o777) == 0o600


def test_session_id_traversal_and_glob_injection_rejected(tmp_path):
    """AIM-SEC-01: Path traversal (`../`) and glob metacharacters (`*`, `[a-z]`) must be rejected."""
    import blackbox_vault

    src = tmp_path / "sample.jsonl"
    src.write_text('{"role": "user", "content": "hi"}\n', encoding="utf-8")

    for hostile_sid in ("../escape", "..\\escape", "foo/bar", "sess-*", "sess-[0-9]", ".hidden", "-flag", ""):
        with pytest.raises(ValueError):
            blackbox_vault.validate_session_id(hostile_sid)
        assert (
            blackbox_vault.vault_session(str(src), session_id=hostile_sid, vessel_root=str(tmp_path))
            is False
        )
        assert blackbox_vault.audit_vault(hostile_sid, vessel_root=str(tmp_path), to_stdout=False) is None
        assert blackbox_vault.verify_manifest(hostile_sid, vessel_root=str(tmp_path)) is False


def test_unmocked_grok_and_codex_blackbox_subprocesses_without_opencode_cross_seal(tmp_path):
    """H4 / BUG-02: Unmocked CLI subprocess tests for grok-blackbox & codex-blackbox + missing-session refusal."""
    fake_home = tmp_path / "home"
    vessel = tmp_path / "proj"
    (vessel / "joshua_os" / ".aim_core").mkdir(parents=True)
    (vessel / "joshua_os" / "setup.sh").write_text("# marker\n", encoding="utf-8")

    # Plant a decoy OpenCode `archive/raw/session-decoy.json` that previously got cross-sealed on missing Codex/Grok IDs!
    raw_oc = vessel / "joshua_os" / "archive" / "raw"
    raw_oc.mkdir(parents=True)
    (raw_oc / "session-decoy.json").write_text(
        json.dumps({"sessionId": "decoy", "messages": [{"role": "user", "content": "DECOY_OPENCODE_LEAK"}]}),
        encoding="utf-8",
    )

    # 1. Seed a real Grok session under ~/.grok/sessions/<url-encoded-cwd>/<grok_sid>/updates.jsonl
    grok_sid = "grok-sess-4242"
    enc_cwd = quote(str(vessel.resolve()), safe="")
    grok_file = fake_home / ".grok" / "sessions" / enc_cwd / grok_sid / "updates.jsonl"
    grok_file.parent.mkdir(parents=True)
    grok_file.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "method": "session/update",
                        "timestamp": "2027-01-01T01:00:00Z",
                        "params": {
                            "update": {
                                "sessionUpdate": "user_message_chunk",
                                "content": {"type": "text", "text": "GrokPromptUniqueToken"},
                            }
                        },
                    }
                ),
                json.dumps(
                    {
                        "method": "session/update",
                        "timestamp": "2027-01-01T01:00:02Z",
                        "params": {
                            "update": {
                                "sessionUpdate": "agent_message_chunk",
                                "content": {"type": "text", "text": "GrokReplyUniqueToken"},
                            }
                        },
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # 2. Seed a real Codex rollout under ~/.codex/sessions/2027/01/rollout-2027-01-01-codex-uuid-777.jsonl
    codex_sid = "codex-uuid-777"
    codex_file = fake_home / ".codex" / "sessions" / "2027" / "01" / f"rollout-2027-01-01-{codex_sid}.jsonl"
    codex_file.parent.mkdir(parents=True)
    codex_file.write_text(
        "\n".join(
            [
                json.dumps({"timestamp": "2027-01-01T02:00:00Z", "type": "session_meta", "payload": {}}),
                json.dumps(
                    {
                        "timestamp": "2027-01-01T02:00:01Z",
                        "type": "event_msg",
                        "payload": {"type": "user_message", "message": "CodexPromptUniqueToken"},
                    }
                ),
                json.dumps(
                    {
                        "timestamp": "2027-01-01T02:00:03Z",
                        "type": "event_msg",
                        "payload": {"type": "agent_message", "message": "CodexReplyUniqueToken"},
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["HOME"] = str(fake_home)
    env["USERPROFILE"] = str(fake_home)
    env["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"

    # Missing Codex ID must exit 1 and MUST NOT cross-seal `session-decoy.json`!
    miss_res = subprocess.run(
        [
            sys.executable,
            str(CORE_DIR / "aim_cli.py"),
            "codex-blackbox",
            "--session-id",
            "nonexistent-codex-999",
            "--vessel-root",
            str(vessel),
        ],
        cwd=str(vessel),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert miss_res.returncode == 1
    assert not (vessel / "archive" / ".raw_jsonl_blackbox" / "nonexistent-codex-999.enc").exists()

    # Seal real Grok session via unmocked subprocess
    grok_res = subprocess.run(
        [
            sys.executable,
            str(CORE_DIR / "aim_cli.py"),
            "grok-blackbox",
            "--session-id",
            grok_sid,
            "--vessel-root",
            str(vessel),
        ],
        cwd=str(vessel),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert grok_res.returncode == 0, grok_res.stderr
    assert (vessel / "archive" / ".raw_jsonl_blackbox" / f"{grok_sid}.enc").is_file()

    # Seal real Codex session via unmocked subprocess
    codex_res = subprocess.run(
        [
            sys.executable,
            str(CORE_DIR / "aim_cli.py"),
            "codex-blackbox",
            "--session-id",
            codex_sid,
            "--vessel-root",
            str(vessel),
        ],
        cwd=str(vessel),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert codex_res.returncode == 0, codex_res.stderr
    assert (vessel / "archive" / ".raw_jsonl_blackbox" / f"{codex_sid}.enc").is_file()

    # Verify history.db contains both Grok and Codex transcripts and zero OpenCode decoy content
    conn = sqlite3.connect(str(vessel / "joshua_os" / "archive" / "history.db"))
    rows = dict(conn.execute("SELECT session_id, content FROM history").fetchall())
    conn.close()
    assert "GrokPromptUniqueToken" in rows[grok_sid]
    assert "CodexPromptUniqueToken" in rows[codex_sid]
    assert all("DECOY_OPENCODE_LEAK" not in body for body in rows.values())


def test_gemini_rest_header_and_redacted_exception_messages():
    """AIM-SEC-03: execute_google passes key in x-goog-api-key header (never URL) and scrubs exceptions."""
    import reasoning_utils
    import requests

    secret_key = "AIza" + "SyHeaderOnlySecretKey0123456789"
    captured: dict = {}

    def _failing_post(url, **kwargs):
        captured["url"] = url
        captured["headers"] = kwargs.get("headers", {})
        raise requests.exceptions.ConnectionError(f"Failed connecting with key={secret_key} to {url}")

    with patch.object(reasoning_utils.keyring, "get_password", return_value=secret_key), patch.object(
        reasoning_utils.requests, "post", side_effect=_failing_post
    ):
        err_out = reasoning_utils.execute_google("Hello", "Sys", "gemini-2.5-flash", auth_type="API Key")

    assert "?key=" not in captured["url"]
    assert secret_key not in captured["url"]
    assert captured["headers"].get("x-goog-api-key") == secret_key
    assert secret_key not in err_out
    assert "Google API Error:" in err_out


def test_windows_acl_helpers_export_key_and_reseal_history_sync(tmp_path, monkeypatch):
    """AIM-SEC-04 & M5: Windows icacls ACL helper/doctor check, export-key, and re-seal sync before recall/audit."""
    import aim_vault
    import audit_tools
    import blackbox_vault
    import reasoning_utils
    import recall_tools

    # 1. Verify _apply_windows_user_acl and check_key_file_permissions Windows icacls contract
    key_file = tmp_path / "blackbox.key"
    key_file.write_bytes(b"fake-key")
    icacls_calls = []

    def _fake_runner(cmd, **_kw):
        icacls_calls.append(cmd)
        if "/inheritance:r" in cmd:
            return SimpleNamespace(returncode=0, stdout="processed")
        return SimpleNamespace(
            returncode=0,
            stdout=f"{key_file} NT AUTHORITY\\SYSTEM:(F)\nBUILTIN\\Administrators:(F)\nHOST\\Operator:(F)\n",
        )

    monkeypatch.setenv("USERDOMAIN", "HOST")
    monkeypatch.setenv("USERNAME", "Operator")
    assert blackbox_vault._apply_windows_user_acl(key_file, is_dir=False, runner=_fake_runner) is True
    assert "/inheritance:r" in icacls_calls[0]
    ok_perm, detail = aim_vault.check_key_file_permissions(key_file, os_name="nt", runner=_fake_runner)
    assert ok_perm is True and "NTFS user-only ACL" in detail

    def _broad_runner(_cmd, **_kw):
        return SimpleNamespace(returncode=0, stdout=f"{key_file} BUILTIN\\Users:(R)\n")

    bad_perm, _ = aim_vault.check_key_file_permissions(key_file, os_name="nt", runner=_broad_runner)
    assert bad_perm is False

    # 2. Verify export_blackbox_key + sync_vault_to_history re-seal refresh before recall/audit
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    vessel = tmp_path / "sync-proj"
    os_dir = vessel / "joshua_os"
    (os_dir / ".aim_core").mkdir(parents=True)
    (os_dir / "setup.sh").write_text("# marker\n", encoding="utf-8")

    monkeypatch.setattr(blackbox_vault, "DEFAULT_HOST_KEY", fake_home / ".aim" / "blackbox.key")
    monkeypatch.setattr(blackbox_vault, "keyring", None)

    exported_path, _ = blackbox_vault.export_blackbox_key(tmp_path / "exported_bb.key", vessel_root=vessel)
    assert exported_path.is_file()
    if os.name != "nt":
        assert (exported_path.stat().st_mode & 0o777) == 0o600

    tfile = tmp_path / "growing_session.jsonl"
    tfile.write_text('{"role": "user", "content": "TurnOneBaselineToken"}\n', encoding="utf-8")
    assert blackbox_vault.vault_session(str(tfile), session_id="grow-1", vessel_root=str(vessel)) is True

    # Simulate an out-of-band / cron seal that updated the .enc + manifest after history.db already existed
    tfile.write_text(
        '{"role": "user", "content": "TurnOneBaselineToken"}\n'
        '{"role": "assistant", "content": "TurnTwoAppendedRecallToken"}\n',
        encoding="utf-8",
    )
    assert blackbox_vault.vault_session(str(tfile), session_id="grow-1", vessel_root=str(vessel)) is True

    # Rewind history.db row to old timestamp/content to prove recall_tools & audit_tools auto-run sync_vault_to_history!
    db_path = os_dir / "archive" / "history.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "UPDATE history SET timestamp = '2020-01-01T00:00:00+00:00', content = 'stale' WHERE session_id = 'grow-1'"
    )
    conn.execute("DELETE FROM history_fts")
    conn.commit()
    conn.close()

    monkeypatch.setattr(recall_tools, "OS_ROOT", str(os_dir))
    monkeypatch.setattr(recall_tools, "PROJECT_ROOT", str(vessel))
    monkeypatch.setattr(audit_tools, "OS_ROOT", str(os_dir))
    monkeypatch.setattr(audit_tools, "PROJECT_ROOT", str(vessel))
    monkeypatch.setattr(recall_tools, "generate_reasoning", lambda prompt, **kw: "SYNTH_OK" if "TurnTwoAppendedRecallToken" in prompt else "Error: missing new turn")
    monkeypatch.setattr(audit_tools, "generate_reasoning", lambda prompt, **kw: "# Sitrep\n" if "TurnTwoAppendedRecallToken" in prompt else "Error: missing new turn")

    assert recall_tools.run_recall("TurnTwoAppendedRecallToken") == "SYNTH_OK"
    assert audit_tools.run_audit(5) is True
