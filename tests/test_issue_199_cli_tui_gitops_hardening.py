"""TDD regression suite for Issue #199 (and #152 / #153): CLI, TUI, shell alias, and GitOps hardening."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import MagicMock, patch

import pytest


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CORE_DIR = os.path.join(REPO_ROOT, "joshua_os", ".aim_core")

if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)


def _git_init_identity(repo_dir: Path) -> None:
    subprocess.run(["git", "config", "user.name", "Test Agent"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.email", "agent@example.com"], cwd=str(repo_dir), check=True)


def test_aim_init_uninstall_routes_safely_and_dead_guardrails_removed(tmp_path, monkeypatch):
    """#199 (H7): `aim init --uninstall` must uninstall instead of scaffolding/spawning agy; no undefined T_EXPLICIT_GUARDRAILS."""
    import aim_cli
    import aim_init
    import bootstrap_install

    init_src = Path(CORE_DIR, "aim_init.py").read_text(encoding="utf-8")
    assert "T_EXPLICIT_GUARDRAILS" not in init_src
    assert "load_existing_identity_defaults" not in init_src

    # Upstream aim-joshua .gitignore must NOT be polluted by aim_init
    upstream_sim = tmp_path / "aim-joshua"
    (upstream_sim / "joshua_os" / ".aim_core").mkdir(parents=True)
    (upstream_sim / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    monkeypatch.setattr(aim_init, "BASE_DIR", str(upstream_sim))
    monkeypatch.setattr(aim_init, "OS_DIR", str(upstream_sim / "joshua_os"))
    with patch.object(aim_init, "register_hooks"):
        aim_init.init_workspace(["aim_init.py", "--headless"])
    assert "joshua_os/" not in (upstream_sim / ".gitignore").read_text(encoding="utf-8")

    # Consumer install + `aim init --uninstall --headless` removes joshua_os/ without spawning tmux
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    consumer = tmp_path / "consumer-app"
    consumer.mkdir()
    bootstrap_install.install_project(
        target_dir=str(consumer),
        mode="clean",
        source_dir=REPO_ROOT,
        skip_deps=True,
        home_dir=str(fake_home),
        skip_shell_rc=True,
    )
    assert (consumer / "joshua_os").is_dir()

    env = os.environ.copy()
    env["HOME"] = str(fake_home)
    env["USERPROFILE"] = str(fake_home)
    env["AIM_ENGINE_ROOT"] = str(fake_home / ".aim" / "engine")
    res = subprocess.run(
        [sys.executable, str(consumer / "joshua_os" / ".aim_core" / "aim_cli.py"), "init", "--uninstall", "--headless"],
        cwd=str(consumer),
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert not (consumer / "joshua_os").exists()

    # Also verify aim_cli.cmd_init delegates --uninstall directly to cmd_uninstall
    with patch.object(aim_cli, "cmd_uninstall") as mock_uninst:
        aim_cli.cmd_init(
            argparse.Namespace(
                uninstall=True,
                reinstall=False,
                light=False,
                headless=True,
                persona=None,
                clean=False,
            )
        )
        mock_uninst.assert_called_once()


def test_aim_config_no_os_system_deepcopy_missing_config_and_ctrl_c_safety(tmp_path, monkeypatch):
    """#199 & #152 (H8): zero os.system in joshua_os/, missing CONFIG.json safe, deepcopy in test_provider, Ctrl+C None safe."""
    import aim_config

    for py_file in Path(REPO_ROOT, "joshua_os").rglob("*.py"):
        if "venv" in py_file.parts or "archive" in py_file.parts:
            continue
        src = py_file.read_text(encoding="utf-8")
        assert "os.system(" not in src, f"os.system() still present in {py_file}"

    # 1. Missing CONFIG.json returns dict with 'models' and 'settings'
    loaded = aim_config.load_config(config_path=str(tmp_path / "nonexistent_CONFIG.json"))
    assert isinstance(loaded.get("models"), dict)
    assert isinstance(loaded.get("settings"), dict)

    # 2. test_provider does NOT mutate live CONFIG['models'] in place
    fresh_cfg = {"models": {"embedding": "nomic-embed-text"}, "settings": {}}
    monkeypatch.setattr(aim_config, "CONFIG", fresh_cfg)
    with patch.object(aim_config, "generate_reasoning", return_value="OK"):
        ok, resp = aim_config.test_provider("google", "agy-3-flash-preview", "https://generativelanguage.googleapis.com")
    assert ok is True and resp == "OK"
    assert "tiers" not in fresh_cfg["models"], "Shallow copy mutated live CONFIG['models']!"

    # 3. Retired phantom menus removed
    cfg_src = Path(CORE_DIR, "aim_config.py").read_text(encoding="utf-8")
    for retired in ("vision_engine", "coreference_engine", "subconscious_daemon"):
        assert retired not in cfg_src, f"Retired phantom tier {retired!r} still in aim_config.py"

    # 4. Ctrl+C (questionary returning None) exits every menu cleanly without TypeError/AttributeError
    null_prompt = MagicMock()
    null_prompt.ask.return_value = None
    with patch.object(aim_config, "_clear_screen"), \
         patch.object(aim_config.questionary, "select", return_value=null_prompt), \
         patch.object(aim_config.questionary, "text", return_value=null_prompt), \
         patch.object(aim_config.questionary, "confirm", return_value=null_prompt):
        aim_config.setup_secrets_menu()
        aim_config.setup_cognitive_tier("default_reasoning")
        aim_config.rag_model_matrix_menu()
        aim_config.main_menu()


def test_shell_alias_sanitization_escaping_and_shell_precedence(tmp_path):
    """#199 (H9): link_cli_alias.sh & bootstrap_install.py sanitize names, escape single quotes, and honor $SHELL."""
    import bootstrap_install

    assert bootstrap_install.sanitize_cli_alias_name("my-app") == "my-app"
    assert bootstrap_install.sanitize_cli_alias_name("My Cool App") == "My-Cool-App"
    assert bootstrap_install.sanitize_cli_alias_name("123-service") == "aim-123-service"
    for reserved in ("aim", "test", "cd", "exit", "bash", "git", "python3", "pwsh", "sudo"):
        assert bootstrap_install.sanitize_cli_alias_name(reserved) is None

    # PowerShell profile uses single-quoted path with doubled '' (zero $() interpolation)
    fake_home = tmp_path / "win_home"
    (fake_home / "Documents").mkdir(parents=True)
    tricky_win_target = tmp_path / "O'Brien $(calc) App"
    tricky_win_target.mkdir()
    (tricky_win_target / "aim.ps1").write_text("# stub\n", encoding="utf-8")
    bootstrap_install._register_windows_powershell_alias(tricky_win_target, tricky_win_target.name, fake_home)
    ps_profile = fake_home / "Documents" / "WindowsPowerShell" / "Microsoft.PowerShell_profile.ps1"
    ps_text = ps_profile.read_text(encoding="utf-8")
    assert "function O-Brien-calc-App { & '" in ps_text
    assert "O''Brien $(calc) App" in ps_text
    assert '& "' not in ps_text

    # Reserved name writes nothing to PowerShell profile
    reserved_home = tmp_path / "win_reserved_home"
    (reserved_home / "Documents").mkdir(parents=True)
    bootstrap_install._register_windows_powershell_alias(tricky_win_target, "test", reserved_home)
    reserved_profile = reserved_home / "Documents" / "WindowsPowerShell" / "Microsoft.PowerShell_profile.ps1"
    assert not reserved_profile.exists()

    if os.name != "nt" and shutil.which("bash"):
        posix_home = tmp_path / "posix_home"
        posix_home.mkdir()
        # Pre-create ~/.zshrc to verify SHELL=/bin/bash STILL writes to ~/.bashrc (#199)
        (posix_home / ".zshrc").write_text("# existing zshrc\n", encoding="utf-8")
        pwn_marker = tmp_path / "pwned_marker"
        proj_dir = tmp_path / f"king's $(touch {pwn_marker}) app"
        (proj_dir / "joshua_os" / ".aim_core").mkdir(parents=True)
        (proj_dir / "joshua_os" / ".aim_core" / "aim_cli.py").write_text("print('CLI_OK')\n", encoding="utf-8")
        shutil.copy2(Path(REPO_ROOT, "joshua_os", "link_cli_alias.sh"), proj_dir / "joshua_os" / "link_cli_alias.sh")

        env = os.environ.copy()
        env["HOME"] = str(posix_home)
        env["SHELL"] = "/bin/bash"
        res = subprocess.run(
            ["bash", str(proj_dir / "joshua_os" / "link_cli_alias.sh"), str(proj_dir), f"bad'name; touch {pwn_marker}"],
            env=env,
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, res.stdout + res.stderr
        assert (posix_home / ".bashrc").is_file()
        assert "alias " not in (posix_home / ".zshrc").read_text(encoding="utf-8")
        # Source ~/.bashrc in real bash to prove zero command injection or syntax errors
        src_chk = subprocess.run(
            ["bash", "-c", f'source "{posix_home / ".bashrc"}" && alias'],
            env=env,
            capture_output=True,
            text=True,
        )
        assert src_chk.returncode == 0, src_chk.stderr
        assert not pwn_marker.exists(), "Shell injection executed while registering or sourcing alias!"


def test_cmd_push_preserves_202_versions_supports_scoped_commits_and_syncs_stamps(tmp_path, monkeypatch):
    """#199 & #153: cmd_push preserves v1.202.0, parses feat(scope):/fix(scope):/feat!:, and syncs pyproject.toml + docs."""
    import aim_cli

    assert aim_cli._parse_current_semver("v1.202.0") == (1, 202, 0)
    assert aim_cli._parse_current_semver("v2.0.202") == (2, 0, 202)
    assert aim_cli._parse_current_semver("2026.05.01") == (1, 0, 0)

    assert aim_cli._classify_semantic_bump("feat(cli): add flag") == "minor"
    assert aim_cli._classify_semantic_bump("fix(vault): seal bytes") == "patch"
    assert aim_cli._classify_semantic_bump("security(update): verify sha256") == "patch"
    assert aim_cli._classify_semantic_bump("feat(api)!: breaking schema") == "major"
    assert aim_cli._classify_semantic_bump("chore: tidy\n\nBREAKING CHANGE: drop old route") == "major"
    assert aim_cli._classify_semantic_bump("docs: update readme") == "none"

    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", str(origin)], check=True, capture_output=True)
    repo = tmp_path / "aim-joshua"
    subprocess.run(["git", "clone", str(origin), str(repo)], check=True, capture_output=True)
    _git_init_identity(repo)

    (repo / "VERSION").write_text("v1.202.0\n", encoding="utf-8")
    (repo / "pyproject.toml").write_text('[project]\nname = "aim-joshua"\nversion = "1.202.0"\n', encoding="utf-8")
    (repo / "CHANGELOG.md").write_text("# Changelog\n\n## [v1.202.0] - 2027-01-01\n- Baseline\n", encoding="utf-8")
    docs_dir = repo / "joshua_os" / "joshua_os_docs"
    docs_dir.mkdir(parents=True)
    (repo / "joshua_os" / "VERSION").write_text("v1.202.0\n", encoding="utf-8")
    (docs_dir / "SCRIPT_MAP.md").write_text("# J.O.S.H.U.A. Script Map (`v1.202.0`)\n", encoding="utf-8")

    subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "branch", "-M", "main"], cwd=str(repo), check=True)
    subprocess.run(["git", "push", "-u", "origin", "main"], cwd=str(repo), check=True, capture_output=True)

    monkeypatch.setattr(aim_cli, "BASE_DIR", str(repo))
    monkeypatch.setattr(aim_cli, "OS_DIR", str(repo / "joshua_os"))
    aim_cli.cmd_push(argparse.Namespace(message="feat(cli): scoped minor bump", include_untracked=False))

    assert (repo / "VERSION").read_text(encoding="utf-8").strip() == "v1.203.0"
    assert (repo / "joshua_os" / "VERSION").read_text(encoding="utf-8").strip() == "v1.203.0"
    assert 'version = "1.203.0"' in (repo / "pyproject.toml").read_text(encoding="utf-8")
    assert "v1.203.0" in (docs_dir / "SCRIPT_MAP.md").read_text(encoding="utf-8")


def test_cmd_fix_validation_and_cmd_promote_master_subdir_and_archive_safety(tmp_path, monkeypatch):
    """#199: cmd_fix rejects traversal IDs; cmd_promote handles master + 'domain' branch, nested subdir cwd, and clean worktree removal."""
    import aim_cli

    for bad_id in ("", "../escape", "foo/bar", "foo\\bar", "-bad", "..", "a..b"):
        with pytest.raises(ValueError):
            aim_cli._validate_fix_id(bad_id)

    origin = tmp_path / "master_origin.git"
    subprocess.run(["git", "init", "--bare", str(origin)], check=True, capture_output=True)
    repo = tmp_path / "master_repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
    _git_init_identity(repo)
    subprocess.run(["git", "checkout", "-b", "master"], cwd=str(repo), check=True, capture_output=True)
    (repo / ".gitignore").write_text("workspace/\n", encoding="utf-8")
    (repo / "app.txt").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "add", ".gitignore", "app.txt"], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-m", "init master"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", str(origin)], cwd=str(repo), check=True)
    subprocess.run(["git", "push", "-u", "origin", "master"], cwd=str(repo), check=True, capture_output=True)

    # Create a branch containing substring 'main' ('fix/domain-model') to prove exact ref matching!
    subprocess.run(["git", "branch", "fix/domain-model"], cwd=str(repo), check=True)
    assert aim_cli._detect_default_branch(str(repo)) == "master"

    monkeypatch.setattr(aim_cli, "BASE_DIR", str(repo))
    monkeypatch.setattr(aim_cli, "PROJECT_ROOT", str(repo))
    aim_cli.cmd_fix(argparse.Namespace(id="77"))

    wt_root = repo / "workspace" / "issue-77"
    nested_dir = wt_root / "src" / "nested"
    nested_dir.mkdir(parents=True)
    (nested_dir / "feature.py").write_text("X = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "src/nested/feature.py"], cwd=str(wt_root), check=True)
    subprocess.run(["git", "commit", "-m", "feat: add nested file"], cwd=str(wt_root), check=True, capture_output=True)

    orig_cwd = os.getcwd()
    try:
        os.chdir(str(nested_dir))
        aim_cli.cmd_promote(argparse.Namespace(yes=True))
    finally:
        os.chdir(orig_cwd)

    assert not wt_root.exists(), "Worktree root must be removed even when promote runs from a nested subdir"
    cur_branch = subprocess.run(
        ["git", "branch", "--show-current"], cwd=str(repo), capture_output=True, text=True, check=True
    ).stdout.strip()
    assert cur_branch == "master"
    assert (repo / "src" / "nested" / "feature.py").is_file()


def test_cmd_prune_remote_limit_1000_and_batch_merge_conflict_nonzero_exit(tmp_path, monkeypatch):
    """#199: cmd_prune_remote passes --limit 1000 and fetches --prune; aim_batch_merge exits 1 on conflict."""
    import aim_cli

    recorded_cmds: list[list[str]] = []

    def fake_run_cmd(cmd, **kwargs):
        recorded_cmds.append(list(cmd))
        if cmd[:3] == ["git", "remote", "get-url"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="https://example.com/repo.git\n", stderr="")
        if cmd[:3] == ["git", "fetch", "--prune"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:3] == ["git", "branch", "-r"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="  origin/fix/issue-999\n", stderr="")
        if cmd[:3] == ["gh", "pr", "list"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps([{"headRefName": "fix/issue-999"}]), stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(aim_cli, "run_cmd", fake_run_cmd)
    aim_cli.cmd_prune_remote(argparse.Namespace(confirm=False, include_local=False))
    assert any(c[:4] == ["git", "fetch", "--prune", "origin"] for c in recorded_cmds)
    gh_calls = [c for c in recorded_cmds if c[:3] == ["gh", "pr", "list"]]
    assert len(gh_calls) == 1 and "--limit" in gh_calls[0] and "1000" in gh_calls[0]

    # Unmocked conflict test for aim_batch_merge.py -> must exit 1
    origin = tmp_path / "bm_origin.git"
    subprocess.run(["git", "init", "--bare", str(origin)], check=True, capture_output=True)
    repo = tmp_path / "bm_repo"
    subprocess.run(["git", "clone", str(origin), str(repo)], check=True, capture_output=True)
    _git_init_identity(repo)
    (repo / "shared.txt").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "add", "shared.txt"], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "branch", "-M", "main"], cwd=str(repo), check=True)
    subprocess.run(["git", "push", "-u", "origin", "main"], cwd=str(repo), check=True, capture_output=True)

    subprocess.run(["git", "checkout", "-b", "fix/issue-501"], cwd=str(repo), check=True, capture_output=True)
    (repo / "shared.txt").write_text("branch-change\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-am", "branch edit"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "push", "-u", "origin", "fix/issue-501"], cwd=str(repo), check=True, capture_output=True)

    subprocess.run(["git", "checkout", "main"], cwd=str(repo), check=True, capture_output=True)
    (repo / "shared.txt").write_text("main-conflicting-change\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-am", "main edit"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "push", "origin", "main"], cwd=str(repo), check=True, capture_output=True)

    bm_res = subprocess.run(
        [sys.executable, os.path.join(CORE_DIR, "aim_batch_merge.py")],
        cwd=str(repo),
        capture_output=True,
        text=True,
    )
    assert bm_res.returncode == 1, f"Expected exit 1 on merge conflict, got {bm_res.returncode}: {bm_res.stdout}"
    assert "Conflict detected" in bm_res.stdout


def test_doctor_fix_strict_order_keyring_probe_trust_argparse_editor_and_projects(tmp_path, monkeypatch):
    """#199 (M3/L1): doctor --fix --strict applies fixes first; keyring probe; agy_workspace_trust --help; shlex $EDITOR; projects aliases."""
    import agy_workspace_trust
    import aim_cli
    import aim_doctor
    import aim_projects

    # 1. aim_doctor --fix --strict repairs missing mailbox & stale shebang BEFORE counting warnings -> rc=0
    fake_os = tmp_path / "joshua_os"
    (fake_os / "memory_lance").mkdir(parents=True)
    if os.name != "nt":
        vbin = fake_os / "venv" / "bin"
        vbin.mkdir(parents=True)
        real_py = vbin / "python3"
        real_py.write_text("#!/bin/sh\n", encoding="utf-8")
        real_py.chmod(0o755)
        stale_script = vbin / "pytest"
        stale_script.write_text("#!/nonexistent/moved/venv/bin/python3\nprint('hi')\n", encoding="utf-8")
        stale_script.chmod(0o755)

    mailbox_target = tmp_path / "missing_mailbox"
    monkeypatch.setenv("AIM_MAILBOX_DIR", str(mailbox_target))
    with patch.object(aim_doctor, "_resolve_active_os_dir", return_value=str(fake_os)), \
         patch.object(aim_doctor.shutil, "which", return_value="/usr/bin/aim-mail"), \
         patch.object(
             aim_doctor,
             "probe_embedding_provider",
             return_value={"status": "ok", "provider": "local", "model": "nomic", "dim": 768, "latency_ms": 2.0, "detail": ""},
         ):
        rc = aim_doctor.run_doctor(["--fix", "--strict"])
    assert rc == 0
    assert mailbox_target.is_dir()

    # 2. probe_embedding_provider checks keyring for openai-compat when env vars are unset
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("AIM_EMBEDDING_API_KEY", raising=False)
    captured_headers: dict[str, str] = {}

    class _FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"data": [{"embedding": [0.25] * 768}]}

    def _fake_post(url, json=None, headers=None, timeout=None):  # noqa: A002, ARG001
        captured_headers.update(headers or {})
        return _FakeResp()

    class _FakeKeyring:
        @staticmethod
        def get_password(service, name):
            if (service, name) == ("aim-system", "embedding-api-key"):
                return "kr-embed-token"
            return None

    with patch.object(
        aim_doctor,
        "_load_models_config",
        return_value={
            "embedding_provider": "openai-compat",
            "embedding": "text-embedding-3-small",
            "embedding_endpoint": "https://api.example.com/v1/embeddings",
        },
    ), patch.object(aim_doctor.requests, "post", side_effect=_fake_post), patch.dict(
        sys.modules, {"keyring": _FakeKeyring}
    ):
        probe_info = aim_doctor.probe_embedding_provider()
    assert probe_info["status"] == "ok"
    assert captured_headers.get("Authorization") == "Bearer kr-embed-token"

    # 3. agy_workspace_trust.py --help exits 0 and NEVER creates a ./--help directory
    trust_cwd = tmp_path / "trust_cwd"
    trust_cwd.mkdir()
    help_res = subprocess.run(
        [sys.executable, os.path.join(CORE_DIR, "agy_workspace_trust.py"), "--help"],
        cwd=str(trust_cwd),
        capture_output=True,
        text=True,
    )
    assert help_res.returncode == 0
    assert not (trust_cwd / "--help").exists()

    # 4. cmd_core_memory splits $EDITOR flags with shlex.split
    monkeypatch.setattr(aim_cli, "OS_DIR", str(fake_os))
    monkeypatch.setenv("EDITOR", "code --wait --reuse-window")
    with patch.object(aim_cli.subprocess, "call", return_value=0) as mock_call:
        aim_cli.cmd_core_memory(argparse.Namespace())
        called_argv = mock_call.call_args[0][0]
        assert called_argv[:3] == ["code", "--wait", "--reuse-window"]
        assert called_argv[3].endswith("CORE_MEMORY.md")

    # 5. aim_projects custom status_field & STATUS_ALIASES resolution
    custom_item = {
        "id": "PVTI_stage_1",
        "Workflow Stage": {"name": "Doing"},
        "content": {"type": "Issue", "number": 88, "title": "Custom Stage Item"},
    }
    norm = aim_projects.normalize_item(custom_item, status_field="Workflow Stage")
    assert norm["status"] == "Doing"

    cfg = {"owner": "AcmeOrg", "number": 7, "status_field": "Workflow Stage", "repo": "AcmeOrg/app"}
    fake_fields = {
        "fields": [
            {
                "id": "F1",
                "name": "Workflow Stage",
                "options": [{"id": "O1", "name": "Doing"}, {"id": "O2", "name": "Completed"}],
            }
        ]
    }
    with patch.object(
        aim_projects,
        "_run_gh",
        return_value=subprocess.CompletedProcess([], 0, stdout=json.dumps(fake_fields), stderr=""),
    ):
        resolved_field, resolved_opt = aim_projects._resolve_board_status_filter(cfg, "in-progress")
    assert resolved_field == "Workflow Stage"
    assert resolved_opt == "Doing"
