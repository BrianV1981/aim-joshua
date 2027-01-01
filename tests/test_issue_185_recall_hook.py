"""TDD test suite for Issue #185: Fast opt-in prompt-submit `./aim recall-hook` and non-destructive hook installer."""
from __future__ import annotations

import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = REPO_ROOT / "joshua_os" / ".aim_core"
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

AIM_BIN = str(REPO_ROOT / ("aim.cmd" if os.name == "nt" else "aim"))


def _seed_200_chunk_project(project_root: Path) -> Path:
    import lance_backend

    os_dir = project_root / "joshua_os"
    (os_dir / ".aim_core").mkdir(parents=True, exist_ok=True)
    db_dir = os_dir / "memory_lance"
    vb = lance_backend.VectorBackend(path=str(db_dir))

    frags = []
    for idx in range(200):
        vec = [0.01] * 768
        vec[idx % 768] = 0.75
        if idx == 0:
            rel = "memory-wiki/pages/architecture.md"
            text = (
                "Architecture Mandate: HyperionVault enforces zero-trust worktree isolation, "
                "atomic os.replace swaps, and strict per-project memory_lance boundaries."
            )
        elif idx == 1:
            rel = "memory-wiki/pages/operations.md"
            text = (
                "Operations SOP: HyperionVault deployments require green 4-leg matrix CI "
                "and SHA256SUMS.txt verification before promotion."
            )
        else:
            rel = f"docs/note_{idx:03d}.md"
            text = f"Background engineering note {idx} covering routine CLI helpers and markdown formatting."
        frags.append(
            {
                "session_id": f"foundation-{rel}",
                "type": "foundation_knowledge",
                "content": text,
                "timestamp": "2027-01-01T00:00:00Z",
                "metadata": json.dumps({"source": rel, "chunk": 0, "total": 1}),
                "parent_id": None,
                "source_db": rel,
                "vector": vec,
            }
        )
    vb.upsert_fragments(frags)
    lance_backend.invalidate_vector_backend_cache(str(db_dir))
    return db_dir


def test_recall_hook_lexical_first_zero_network_under_100ms_and_max_chars(tmp_path, monkeypatch, capsys):
    """#185: Lexical-first recall-hook makes 0 embedding/network calls, finishes <100ms warm on 200 chunks, and enforces --max-chars."""
    import mcp_telemetry
    import recall_hook
    import retriever

    proj = tmp_path / "hyperion-app"
    _seed_200_chunk_project(proj)

    telemetry_file = tmp_path / "hook_telemetry.jsonl"
    monkeypatch.setenv("AIM_TELEMETRY_PATH", str(telemetry_file))
    monkeypatch.delenv("AIM_NO_TELEMETRY", raising=False)
    monkeypatch.delenv("AIM_NO_AUTO_RECALL", raising=False)

    # Guard: lexical-first mode MUST NEVER call get_embedding()
    def _forbid_embedding(*_a, **_k):
        raise AssertionError("Lexical-first recall-hook must not call get_embedding()")

    monkeypatch.setattr(retriever, "get_embedding", _forbid_embedding)
    capsys.readouterr()

    # Warmup call
    rc0 = recall_hook.run_recall_hook(
        ["--prompt", "How does HyperionVault enforce worktree isolation and atomic swaps?", "--top-k", "2"],
        cwd=str(proj),
    )
    assert rc0 == 0
    out0 = capsys.readouterr().out
    assert '<aim-auto-recall db="hyperion-app/joshua_os/memory_lance"' in out0
    assert 'mode="lexical"' in out0
    assert "memory-wiki/pages/architecture.md" in out0
    assert "</aim-auto-recall>" in out0

    # 5 warm runs on 200-chunk DB must complete well under <100ms (<50ms target)
    latencies_ms = []
    for _ in range(5):
        t0 = time.perf_counter()
        rc = recall_hook.run_recall_hook(
            ["--prompt", "Explain HyperionVault worktree isolation and SHA256SUMS verification", "--top-k", "3"],
            cwd=str(proj),
        )
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        assert rc == 0
        out = capsys.readouterr().out
        assert "HyperionVault" in out

    assert statistics.median(latencies_ms) < 100.0, f"Warm recall-hook too slow: {latencies_ms}"

    # Strict --max-chars cap (including closing tag!)
    rc_cap = recall_hook.run_recall_hook(
        [
            "--prompt",
            "Explain HyperionVault worktree isolation and SHA256SUMS verification",
            "--top-k",
            "3",
            "--max-chars",
            "260",
        ],
        cwd=str(proj),
    )
    assert rc_cap == 0
    capped_out = capsys.readouterr().out
    assert len(capped_out.strip()) <= 260
    assert capped_out.strip().endswith("</aim-auto-recall>")

    # Telemetry logged via="hook" without raw prompt text
    recs = mcp_telemetry.load_records(path=telemetry_file)
    assert len(recs) >= 6
    assert all(r["via"] == "hook" and r["mode"] == "lexical" for r in recs)
    assert all("HyperionVault" not in json.dumps(r) for r in recs)


def test_recall_hook_noise_suppression_fail_closed_and_timeout_silence(tmp_path, monkeypatch, capsys):
    """#185: Trivial prompts, slash commands, low scores, missing DB, AIM_NO_AUTO_RECALL=1, and timeouts emit 0 bytes + exit 0."""
    import recall_hook
    import retriever

    proj = tmp_path / "quiet-proj"
    _seed_200_chunk_project(proj)
    monkeypatch.setenv("AIM_NO_TELEMETRY", "1")
    capsys.readouterr()

    # 1. Trivial / short / confirmation / slash prompts -> 0 bytes stdout, rc=0
    for noisy in ("", "hi", "yes", "ok", "proceed", "ship it", "continue", "/aim-handoff", "/compact now"):
        rc = recall_hook.run_recall_hook(["--prompt", noisy], cwd=str(proj))
        captured = capsys.readouterr()
        assert rc == 0
        assert captured.out == "", f"Expected silence on {noisy!r}, got: {captured.out!r}"

    # 2. Unrelated / low-confidence query below --min-score -> 0 bytes stdout, rc=0
    rc_low = recall_hook.run_recall_hook(
        ["--prompt", "Where do pineapples grow in tropical climates?", "--min-score", "0.55"],
        cwd=str(proj),
    )
    assert rc_low == 0
    assert capsys.readouterr().out == ""

    # 3. Missing project DB (strict #141 fail-closed: never borrows another project's DB, emits 0 bytes)
    no_db_dir = tmp_path / "plain-non-joshua-folder"
    no_db_dir.mkdir()
    rc_nodb = recall_hook.run_recall_hook(
        ["--prompt", "How does HyperionVault enforce worktree isolation?"],
        cwd=str(no_db_dir),
    )
    assert rc_nodb == 0
    assert capsys.readouterr().out == ""

    # 4. AIM_NO_AUTO_RECALL=1 -> 0 bytes stdout, rc=0
    monkeypatch.setenv("AIM_NO_AUTO_RECALL", "1")
    rc_disabled = recall_hook.run_recall_hook(
        ["--prompt", "How does HyperionVault enforce worktree isolation?"],
        cwd=str(proj),
    )
    assert rc_disabled == 0
    assert capsys.readouterr().out == ""
    monkeypatch.delenv("AIM_NO_AUTO_RECALL", raising=False)

    # 5. Slow / hung search exceeding --timeout-ms -> 0 bytes stdout, rc=0 without blocking prompt
    def _slow_search(*_a, **_k):
        time.sleep(0.4)
        return [{"filename": "AGENTS.md", "content": "Too late", "score": 0.99}]

    monkeypatch.setattr(retriever, "perform_search_internal", _slow_search)
    t0 = time.perf_counter()
    rc_to = recall_hook.run_recall_hook(
        ["--prompt", "How does HyperionVault enforce worktree isolation?", "--timeout-ms", "40"],
        cwd=str(proj),
    )
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert rc_to == 0
    assert capsys.readouterr().out == ""
    assert dt_ms < 250.0


def test_recall_hook_stdin_json_subprocess_and_utf8_safety(tmp_path):
    """#185 (Unmocked CLI E2E): `./aim recall-hook` accepts UserPromptSubmit JSON on stdin and handles UTF-8 cleanly."""
    proj = tmp_path / "cli-hook-proj"
    _seed_200_chunk_project(proj)

    env = os.environ.copy()
    env["AIM_NO_TELEMETRY"] = "1"
    env.pop("AIM_NO_AUTO_RECALL", None)

    payload = json.dumps(
        {
            "hook_event_name": "UserPromptSubmit",
            "cwd": str(proj),
            "prompt": "Explain HyperionVault worktree isolation — résumé & 🔊 UTF-8 check",
        },
        ensure_ascii=False,
    )
    res = subprocess.run(
        [AIM_BIN, "recall-hook"],
        input=payload,
        cwd=str(proj),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert res.returncode == 0, res.stderr
    assert "<aim-auto-recall" in res.stdout
    assert "HyperionVault" in res.stdout
    assert "</aim-auto-recall>" in res.stdout

    # Short prompt on stdin JSON -> 0 bytes stdout, rc=0
    res_quiet = subprocess.run(
        [AIM_BIN, "recall-hook"],
        input=json.dumps({"prompt": "ok"}),
        cwd=str(proj),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert res_quiet.returncode == 0
    assert res_quiet.stdout == ""


def test_hooks_install_recall_dry_run_non_destructive_merge_and_uninstall(tmp_path):
    """#185: `./aim hooks install-recall` supports --dry-run, preserves existing third-party hooks, and uninstalls cleanly."""
    fake_home = tmp_path / "fake_home"
    claude_dir = fake_home / ".claude"
    agy_dir = fake_home / ".gemini"
    codex_dir = fake_home / ".codex"
    opencode_dir = fake_home / ".config" / "opencode"
    for d in (claude_dir, agy_dir, codex_dir, opencode_dir):
        d.mkdir(parents=True)

    # Pre-populate existing third-party hooks and custom settings that MUST be preserved
    claude_settings = claude_dir / "settings.json"
    claude_settings.write_text(
        json.dumps(
            {
                "theme": "dark",
                "hooks": {
                    "UserPromptSubmit": [
                        {"hooks": [{"name": "amail-inject", "type": "command", "command": "aim-mail check --inject"}]}
                    ],
                    "Stop": [
                        {"hooks": [{"name": "custom-stop", "type": "command", "command": "echo done"}]}
                    ],
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    agy_settings = agy_dir / "settings.json"
    agy_settings.write_text(
        json.dumps(
            {
                "hooks": {
                    "AfterTool": [
                        {"hooks": [{"name": "cognitive-mantra", "type": "command", "command": "python3 aim_router.py cognitive_mantra.py"}]}
                    ]
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    before_claude = claude_settings.read_text(encoding="utf-8")

    # 1. --dry-run mutates zero files
    dry_res = subprocess.run(
        [AIM_BIN, "hooks", "install-recall", "--harness", "all", "--home", str(fake_home), "--dry-run"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert dry_res.returncode == 0, dry_res.stderr
    assert claude_settings.read_text(encoding="utf-8") == before_claude
    assert not (codex_dir / "hooks.json").exists()

    # 2. Install across all 4 harnesses -> preserves third-party hooks & theme, idempotent across re-runs
    for _ in range(2):
        inst_res = subprocess.run(
            [AIM_BIN, "hooks", "install-recall", "--harness", "all", "--home", str(fake_home)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert inst_res.returncode == 0, inst_res.stderr

    claude_after = json.loads(claude_settings.read_text(encoding="utf-8"))
    assert claude_after["theme"] == "dark"
    ups_groups = claude_after["hooks"]["UserPromptSubmit"]
    cmds = [h.get("command", "") for g in ups_groups for h in g.get("hooks", [])]
    assert "aim-mail check --inject" in cmds
    assert sum(1 for c in cmds if "recall-hook" in c) == 1
    assert claude_after["hooks"]["Stop"][0]["hooks"][0]["name"] == "custom-stop"

    agy_after = json.loads(agy_settings.read_text(encoding="utf-8"))
    assert agy_after["hooks"]["AfterTool"][0]["hooks"][0]["name"] == "cognitive-mantra"
    agy_ba = [h.get("command", "") for g in agy_after["hooks"]["BeforeAgent"] for h in g.get("hooks", [])]
    assert sum(1 for c in agy_ba if "recall-hook" in c) == 1

    assert (codex_dir / "hooks.json").is_file()
    assert (opencode_dir / "hooks.json").is_file()

    # 3. --uninstall removes ONLY aim-recall-hook while keeping amail-inject, custom-stop, and cognitive-mantra intact
    uninst_res = subprocess.run(
        [AIM_BIN, "hooks", "install-recall", "--harness", "all", "--home", str(fake_home), "--uninstall"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert uninst_res.returncode == 0, uninst_res.stderr

    claude_clean = json.loads(claude_settings.read_text(encoding="utf-8"))
    clean_cmds = [h.get("command", "") for g in claude_clean["hooks"].get("UserPromptSubmit", []) for h in g.get("hooks", [])]
    assert "aim-mail check --inject" in clean_cmds
    assert all("recall-hook" not in c for c in clean_cmds)
    assert claude_clean["hooks"]["Stop"][0]["hooks"][0]["name"] == "custom-stop"

    agy_clean = json.loads(agy_settings.read_text(encoding="utf-8"))
    assert agy_clean["hooks"]["AfterTool"][0]["hooks"][0]["name"] == "cognitive-mantra"
    assert "BeforeAgent" not in agy_clean["hooks"]
