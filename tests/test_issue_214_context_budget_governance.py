"""TDD regression suite for Issue #214: Deterministic prompt & handoff context-budget governance across Vessel seats and Developer workspaces."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

WORKTREE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_DIR = os.path.join(WORKTREE_ROOT, "joshua_os", ".aim_core")
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)


def test_vessel_prepare_baton_handoff_save_profile_and_wiki_log_auto_enforce_budgets(tmp_path):
    """Vessel seats automatically cap HANDOFF.md (<=12 KB) + vault prior snapshot, cap profile.md (<=4 KB), and rotate memory-wiki/log.md -> log_archive.md."""
    from aim_vessel import BatonRelayStore, VesselMemory, scaffold_seat

    seat = tmp_path / "budget-vessel"
    scaffold_seat(seat, vessel_name="LeanBot", template="personal", operator_name="Alex", local_git_ledger=False)

    # 1. BatonRelayStore.prepare_baton_handoff caps oversized inputs <= 12 KB and archives prior HANDOFF.md verbatim
    prior_handoff_text = "# Initial Custom HandoffMarker123\n- Keep me archived before rollover.\n"
    (seat / "HANDOFF.md").write_text(prior_handoff_text, encoding="utf-8")

    baton = BatonRelayStore(seat / "conversations.db", handoff_path=seat / "HANDOFF.md")
    baton.record_message("user", "Run deep territory analysis", token_count=310_000)

    huge_blob = ("Important finding line with context details that would bloat prompt.\n" * 600)  # ~41 KB
    roll = baton.prepare_baton_handoff(
        active_objectives=huge_blob,
        key_facts=huge_blob,
        insights_and_traps=huge_blob,
        next_steps=huge_blob,
        verbatim_last_reply=huge_blob,
    )
    assert roll["active_generation"] == 2
    handoff_bytes = (seat / "HANDOFF.md").stat().st_size
    assert handoff_bytes <= 12_288, f"Vessel HANDOFF.md exceeded 12 KB cap: {handoff_bytes} bytes"

    archives = sorted((seat / "data" / "handoff_archives").glob("HANDOFF_*.md"))
    assert len(archives) >= 1
    assert "HandoffMarker123" in archives[0].read_text(encoding="utf-8")
    assert (seat / "data" / "handoff_archives" / "manifest.jsonl").is_file()

    # 2. VesselMemory.save_profile enforces <= 4 KB cap
    mem = VesselMemory(seat)
    mem.save_profile(
        operator_name="Alex",
        operator_email="alex@example.com",
        focus="Focus text " * 400,
        preferences="Preference detail " * 400,
        exclusions="Exclusion rule " * 400,
    )
    prof_bytes = (seat / "profile.md").stat().st_size
    assert prof_bytes <= 4_096, f"Vessel profile.md exceeded 4 KB cap: {prof_bytes} bytes"

    # 3. VesselMemory.update_memory_wiki rotates log.md past max_wiki_log_entries into log_archive.md without losing history
    mem_small_log = VesselMemory(seat, max_wiki_log_entries=5)
    for idx in range(1, 9):
        mem_small_log.update_memory_wiki(
            page_slug=f"topic-{idx}",
            title=f"Topic {idx}",
            content=f"Durable knowledge content for topic {idx}.",
            summary=f"Logged milestone #{idx}",
        )
    active_log = (seat / "memory-wiki" / "log.md").read_text(encoding="utf-8")
    archive_log_path = seat / "memory-wiki" / "log_archive.md"
    assert archive_log_path.is_file(), "Expected older wiki log entries to rotate into memory-wiki/log_archive.md"
    archive_log = archive_log_path.read_text(encoding="utf-8")

    active_entries = [ln for ln in active_log.splitlines() if ln.startswith("- **")]
    assert len(active_entries) == 5
    assert "Logged milestone #8" in active_log
    assert "Logged milestone #1" not in active_log
    assert "Logged milestone #1" in archive_log


def test_developer_compact_handoff_vaults_sha256_snapshot_compacts_section0_and_preserves_traps(tmp_path):
    """`./aim compact-handoff` vaults a byte-exact SHA-256 snapshot, condenses older §0 rows under budget, and preserves §1-§9 traps byte-for-byte."""
    import bootstrap_install
    import hashlib

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    proj = tmp_path / "dev-proj"
    bootstrap_install.install_project(
        str(proj),
        mode="clean",
        source_dir=WORKTREE_ROOT,
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )

    # Build a bloated 45 KB 0-9 Developer HANDOFF.md with 30 verbose §0 rows + critical §5 traps
    rows = []
    for i in range(30, 0, -1):
        detail = f"Shipped sprint #{i} with extensive verification details and CI runs. " * 22
        rows.append(f"| sess-{i:02d} | {detail} | ✅ SHIPPED |")
    rows.append("| `v0.8.x` Era | Legacy era summary pointer (#98-#114) | 📚 ARCHIVED (`#136`) |")

    sec5_traps = (
        "## 5. THE CRITICAL TRAPS & WARNINGS\n"
        "> **⚠️ EPISTEMIC / OPERATIONAL WARNINGS**\n"
        "- **Trap Alpha:** Never code directly on `main`; always spawn a worktree.\n"
        "- **Trap Beta:** Never run `--immediate` compaction while stdio MCP readers are live.\n"
        "- **Trap Gamma:** Keep `default_AGENTS.md` byte-identical to root `AGENTS.md`.\n"
    )

    bloated_handoff = (
        "# Demo Project — Engineering Handoff\n\n"
        "> **Updated:** 2027-01-02T00:00:00Z\n"
        "> **Priority Mission:** Ship next milestone cleanly.\n\n---\n\n"
        "## 0. COMPLETED WORK (DO NOT REVISIT)\n"
        "| Session | Work | Status |\n"
        "|---------|------|--------|\n"
        + "\n".join(rows)
        + "\n\n---\n\n"
        "## 1. PROJECT IDENTITY\nCore OS repo.\n\n---\n\n"
        "## 2. YOUR MISSION: NEXT SPRINT\nExecute #214.\n\n---\n\n"
        "## 3. DETAILED ANALYSIS / BREAKDOWN\n- Clean modular architecture.\n\n---\n\n"
        "## 4. IMPLEMENTATION STRATEGY\n1. TDD first.\n\n---\n\n"
        + sec5_traps
        + "\n---\n\n"
        "## 6. KEY PATHS\n- `~/demo`\n\n---\n\n"
        "## 7. THE FULL PICTURE / WHAT COMES AFTER\nRoadmap clean.\n\n---\n\n"
        "## 8. OPERATOR PREFERENCES\n- Concise output.\n\n---\n\n"
        "## 9. IMMEDIATE NEXT STEPS\n1. Run doctor.\n"
    )
    handoff_file = proj / "HANDOFF.md"
    handoff_file.write_text(bloated_handoff, encoding="utf-8")
    orig_bytes = handoff_file.read_bytes()
    orig_sha = hashlib.sha256(orig_bytes).hexdigest()
    assert len(orig_bytes) > 40_000

    cli_script = str(proj / "joshua_os" / ".aim_core" / "aim_cli.py")
    env = {
        **os.environ,
        "HOME": str(fake_home),
        "USERPROFILE": str(fake_home),
        "AIM_ENGINE_ROOT": str(fake_home / ".aim" / "engine"),
    }

    # 1. `--check` fails with rc=1 when HANDOFF.md exceeds the 16 KB budget
    r_chk_fail = subprocess.run(
        [sys.executable, cli_script, "compact-handoff", "--check", "--json"],
        cwd=str(proj),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert r_chk_fail.returncode == 1
    chk_payload = json.loads(r_chk_fail.stdout)
    assert chk_payload["within_budget"] is False
    assert "HANDOFF.md" in chk_payload["over_budget_files"]

    # 2. `aim doctor --strict` also flags the oversized HANDOFF.md warning (rc=1)
    r_doc_warn = subprocess.run(
        [sys.executable, str(proj / "joshua_os" / ".aim_core" / "aim_doctor.py"), "--strict", "--timeout", "0.5"],
        cwd=str(proj),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert "HANDOFF.md" in r_doc_warn.stdout and "compact-handoff" in r_doc_warn.stdout

    # 3. `--dry-run` computes compaction without mutating HANDOFF.md
    r_dry = subprocess.run(
        [sys.executable, cli_script, "compact-handoff", "--dry-run", "--keep-recent", "3", "--max-kb", "16", "--json"],
        cwd=str(proj),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert r_dry.returncode == 0, r_dry.stderr
    assert handoff_file.read_bytes() == orig_bytes

    # 4. Live compaction vaults verbatim SHA-256 snapshot and shrinks HANDOFF.md <= 16 KB while keeping §5 traps intact
    r_cmp = subprocess.run(
        [sys.executable, cli_script, "compact-handoff", "--keep-recent", "3", "--max-kb", "16", "--json"],
        cwd=str(proj),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert r_cmp.returncode == 0, f"stdout:\n{r_cmp.stdout}\nstderr:\n{r_cmp.stderr}"
    cmp_payload = json.loads(r_cmp.stdout)
    assert cmp_payload["compacted"] is True
    assert cmp_payload["after_bytes"] <= 16 * 1024
    snap_path = Path(cmp_payload["snapshot_path"])
    assert snap_path.is_file()
    assert hashlib.sha256(snap_path.read_bytes()).hexdigest() == orig_sha

    compacted_text = handoff_file.read_text(encoding="utf-8")
    assert sec5_traps in compacted_text, "§5 Critical Traps must be preserved verbatim!"
    assert "sess-30" in compacted_text and "sess-29" in compacted_text and "sess-28" in compacted_text
    assert "`v0.8.x` Era" in compacted_text
    assert "## 9. IMMEDIATE NEXT STEPS" in compacted_text

    # 5. `--check` now passes with rc=0!
    r_chk_ok = subprocess.run(
        [sys.executable, cli_script, "compact-handoff", "--check", "--json"],
        cwd=str(proj),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert r_chk_ok.returncode == 0, r_chk_ok.stderr
    assert json.loads(r_chk_ok.stdout)["within_budget"] is True


def test_unmocked_vessel_status_doctor_and_compact_cli_enforce_seat_budgets(tmp_path):
    """`./aim vessel status|doctor|compact` reports live context_budget telemetry and trims oversized Vessel seat files safely."""
    import bootstrap_install

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    seat = tmp_path / "cli-budget-seat"
    bootstrap_install.install_project(
        str(seat),
        mode="vessel",
        source_dir=WORKTREE_ROOT,
        vessel_template="concierge",
        vessel_name="TrimBot",
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )
    cli_script = str(seat / "joshua_os" / ".aim_core" / "aim_cli.py")
    env = {
        **os.environ,
        "HOME": str(fake_home),
        "USERPROFILE": str(fake_home),
        "AIM_ENGINE_ROOT": str(fake_home / ".aim" / "engine"),
    }

    # Fresh seat is 100% within budget
    r_st = subprocess.run(
        [sys.executable, cli_script, "vessel", "status", "--json"],
        cwd=str(seat),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert r_st.returncode == 0, r_st.stderr
    st_json = json.loads(r_st.stdout)
    assert st_json["context_budget"]["within_budget"] is True

    # Artificially bloat HANDOFF.md to 25 KB (over the 12 KB Vessel cap)
    (seat / "HANDOFF.md").write_text(
        "# Baton Handoff — GEN #1 -> GEN #2\n\n## Active Objectives\n" + ("Verbose line item.\n" * 1400),
        encoding="utf-8",
    )
    r_doc = subprocess.run(
        [sys.executable, cli_script, "vessel", "doctor", "--json"],
        cwd=str(seat),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    doc_json = json.loads(r_doc.stdout)
    assert doc_json["context_budget"]["within_budget"] is False
    assert "HANDOFF.md" in doc_json["context_budget"]["over_budget_files"]

    # `./aim vessel compact --json` vaults verbatim snapshot and trims HANDOFF.md <= 12 KB
    r_vcmp = subprocess.run(
        [sys.executable, cli_script, "vessel", "compact", "--json"],
        cwd=str(seat),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert r_vcmp.returncode == 0, f"stdout:\n{r_vcmp.stdout}\nstderr:\n{r_vcmp.stderr}"
    vcmp_json = json.loads(r_vcmp.stdout)
    assert vcmp_json["within_budget"] is True
    assert (seat / "HANDOFF.md").stat().st_size <= 12_288
