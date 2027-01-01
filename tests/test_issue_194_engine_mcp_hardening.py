"""Regression tests for Issue #194 & #151:
- Windows TOML backslash escape preservation across repeated MCP syncs
- aim_engine source/requirements.txt SHA-256 rebuild detection
- Non-clobbering MCP key merge (env, timeout, custom TOML keys)
- 0600 file mode & dotfile symlink preservation across register_mcp, aim_init, and agy_workspace_trust
- --home isolation in register_mcp CLI
"""
from __future__ import annotations

import importlib.util
import json
import os
import stat
import sys
from pathlib import Path

import pytest

try:
    import tomllib
except ImportError:  # pragma: no cover
    import tomli as tomllib  # type: ignore


WORKTREE_ROOT = Path(__file__).resolve().parent.parent
CORE_DIR = WORKTREE_ROOT / "joshua_os" / ".aim_core"


def _load_core_module(name: str):
    if str(CORE_DIR) not in sys.path:
        sys.path.insert(0, str(CORE_DIR))
    spec = importlib.util.spec_from_file_location(name, CORE_DIR / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_windows_toml_backslash_paths_survive_repeated_force_syncs(tmp_path):
    """Issue #194 (C3): _TOML_SECTION_RE.sub must not collapse '\\\\' into '\\' on repeated syncs."""
    register_mcp = _load_core_module("register_mcp")

    win_py = r"C:\Users\alice\.aim\engine\joshua_os\venv\Scripts\python.exe"
    win_script = r"C:\Users\alice\.aim\engine\joshua_os\.aim_core\mcp_lancedb.py"
    codex_cfg = tmp_path / "codex_config.toml"
    grok_cfg = tmp_path / "grok_config.toml"

    codex_cfg.write_text('model = "gpt-5"\n', encoding="utf-8")

    # Sync #1 (initial section append), Sync #2 (regex replacement), Sync #3 (idempotent re-sync)
    for _ in range(3):
        assert register_mcp._upsert_toml_mcp_section(codex_cfg, win_py, win_script, include_enabled=False, force=True)
        assert register_mcp._upsert_toml_mcp_section(grok_cfg, win_py, win_script, include_enabled=True, force=True)

        parsed_codex = tomllib.loads(codex_cfg.read_text(encoding="utf-8"))
        assert parsed_codex["model"] == "gpt-5"
        assert parsed_codex["mcp_servers"]["search_lancedb"]["command"] == win_py
        assert parsed_codex["mcp_servers"]["search_lancedb"]["args"] == [win_script]

        parsed_grok = tomllib.loads(grok_cfg.read_text(encoding="utf-8"))
        assert parsed_grok["mcp_servers"]["search_lancedb"]["command"] == win_py
        assert parsed_grok["mcp_servers"]["search_lancedb"]["args"] == [win_script]
        assert parsed_grok["mcp_servers"]["search_lancedb"]["enabled"] is True


def test_aim_engine_hashes_source_requirements_not_old_destination(tmp_path, monkeypatch):
    """Issue #194 (C4): install_engine must hash source/requirements.txt so dep upgrades trigger venv rebuilds."""
    aim_engine = _load_core_module("aim_engine")
    bootstrap_install = _load_core_module("bootstrap_install")

    build_calls: list[str] = []

    def _fake_build_venv(dest_os: str, python_exe: str | None = None):
        build_calls.append(Path(dest_os, "requirements.txt").read_text(encoding="utf-8"))
        venv_bin = Path(dest_os) / "venv" / ("Scripts" if os.name == "nt" else "bin")
        venv_bin.mkdir(parents=True, exist_ok=True)
        py = venv_bin / ("python.exe" if os.name == "nt" else "python3")
        py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        if os.name != "nt":
            py.chmod(0o755)
        return str(py)

    monkeypatch.setattr(bootstrap_install, "build_engine_venv", _fake_build_venv)
    monkeypatch.setattr(aim_engine, "verify_imports", lambda _root=None: (True, ""))

    def _make_src(label: str, version: str, reqs: str) -> Path:
        src = tmp_path / label / "joshua_os"
        core = src / ".aim_core"
        core.mkdir(parents=True)
        (core / "mcp_lancedb.py").write_text("# mcp\n", encoding="utf-8")
        (src / "VERSION").write_text(f"{version}\n", encoding="utf-8")
        (src / "requirements.txt").write_text(reqs, encoding="utf-8")
        return src

    engine_dir = tmp_path / "shared_engine"
    s1 = _make_src("s1", "v1.9.0", "fastmcp>=3.1.1\nlancedb>=0.4.0\n")
    s2 = _make_src("s2", "v1.9.1", "fastmcp>=3.1.1\nlancedb>=0.4.0\n")
    s3 = _make_src("s3", "v1.10.0", "fastmcp>=3.1.1\nlancedb>=0.4.0\npyarrow>=14.0.0\n")

    # Install #1: fresh engine -> builds once and stamps non-empty hash of s1/requirements.txt
    info1 = aim_engine.install_engine(str(s1), root=str(engine_dir), build=True)
    assert info1["built"] is True
    assert len(build_calls) == 1
    stamp1 = (engine_dir / "requirements.sha256").read_text(encoding="utf-8").strip()
    assert len(stamp1) == 64

    # Sync #2: code version bump with identical requirements.txt -> MUST NOT rebuild venv
    info2 = aim_engine.install_engine(str(s2), root=str(engine_dir), build=True)
    assert info2["built"] is False
    assert len(build_calls) == 1

    # Sync #3: source/requirements.txt adds pyarrow -> MUST detect hash change and rebuild venv
    info3 = aim_engine.install_engine(str(s3), root=str(engine_dir), build=True)
    assert info3["built"] is True
    assert len(build_calls) == 2
    assert "pyarrow>=14.0.0" in build_calls[-1]


def test_mcp_registration_merges_user_keys_and_skips_corrupt_toml(tmp_path):
    """Issues #151 & #194: preserve user env/timeout/enabled/subtables across JSON, OpenCode, and TOML; preserve corrupt TOML."""
    register_mcp = _load_core_module("register_mcp")

    home = tmp_path / "home"
    (home / ".gemini" / "config").mkdir(parents=True)
    (home / ".config" / "opencode").mkdir(parents=True)
    (home / ".codex").mkdir(parents=True)
    (home / ".grok").mkdir(parents=True)

    # Seed custom user keys across JSON, OpenCode, and Codex TOML, plus corrupt Grok TOML
    (home / ".gemini" / "config" / "mcp_config.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "search_lancedb": {
                        "command": "/old/python",
                        "args": ["/old/mcp.py"],
                        "env": {"AIM_UMBRELLA_SCAN": "1"},
                        "timeout": 45000,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (home / ".config" / "opencode" / "opencode.json").write_text(
        json.dumps(
            {
                "mcp": {
                    "search_lancedb": {
                        "type": "local",
                        "command": ["/old/python", "/old/mcp.py"],
                        "enabled": False,
                        "environment": {"AIM_NO_TELEMETRY": "1"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (home / ".codex" / "config.toml").write_text(
        '[mcp_servers.search_lancedb]\n'
        'command = "/old/python"\n'
        'args = [\n  "/old/mcp.py",\n]\n'
        'startup_timeout_sec = 30\n\n'
        '[mcp_servers.search_lancedb.env]\n'
        'AIM_UMBRELLA_SCAN = "1"\n',
        encoding="utf-8",
    )
    corrupt_grok = "[mcp_servers.search_lancedb\nbroken_toml = \n"
    (home / ".grok" / "config.toml").write_text(corrupt_grok, encoding="utf-8")

    engine = tmp_path / "engine"
    venv_bin = engine / "joshua_os" / "venv" / ("Scripts" if os.name == "nt" else "bin")
    venv_bin.mkdir(parents=True)
    py_exe = venv_bin / ("python.exe" if os.name == "nt" else "python3")
    py_exe.write_text("#!/bin/sh\n", encoding="utf-8")
    mcp_py = engine / "joshua_os" / ".aim_core" / "mcp_lancedb.py"
    mcp_py.parent.mkdir(parents=True)
    mcp_py.write_text("# mcp\n", encoding="utf-8")
    (engine / "joshua_os" / "VERSION").write_text("v1.9.0\n", encoding="utf-8")

    touched = register_mcp.register_all_harnesses(
        engine_root=str(engine),
        home_dir=str(home),
        harnesses=["agy", "opencode", "codex", "grok"],
        force=True,
        detect_path_binaries=False,
    )
    # Corrupt grok config must be skipped and excluded from touched list
    assert touched == ["agy", "opencode", "codex"]
    assert (home / ".grok" / "config.toml").read_text(encoding="utf-8") == corrupt_grok

    agy_entry = json.loads((home / ".gemini" / "config" / "mcp_config.json").read_text(encoding="utf-8"))["mcpServers"][
        "search_lancedb"
    ]
    assert agy_entry["command"] == str(py_exe)
    assert agy_entry["args"] == [str(mcp_py)]
    assert agy_entry["env"] == {"AIM_UMBRELLA_SCAN": "1"}
    assert agy_entry["timeout"] == 45000

    oc_entry = json.loads((home / ".config" / "opencode" / "opencode.json").read_text(encoding="utf-8"))["mcp"][
        "search_lancedb"
    ]
    assert oc_entry["command"] == [str(py_exe), str(mcp_py)]
    assert oc_entry["enabled"] is False
    assert oc_entry["environment"] == {"AIM_NO_TELEMETRY": "1"}

    codex_parsed = tomllib.loads((home / ".codex" / "config.toml").read_text(encoding="utf-8"))
    assert codex_parsed["mcp_servers"]["search_lancedb"]["command"] == str(py_exe)
    assert codex_parsed["mcp_servers"]["search_lancedb"]["args"] == [str(mcp_py)]
    assert codex_parsed["mcp_servers"]["search_lancedb"]["startup_timeout_sec"] == 30
    assert codex_parsed["mcp_servers"]["search_lancedb"]["env"] == {"AIM_UMBRELLA_SCAN": "1"}


@pytest.mark.skipif(os.name == "nt", reason="POSIX 0600 mode bits and symlinks")
def test_dotfile_permissions_symlinks_context_merge_and_home_isolation(tmp_path, monkeypatch):
    """Issue #194 (H6): preserve 0600 modes, dotfile symlinks, non-destructive context.fileName, and --home isolation."""
    register_mcp = _load_core_module("register_mcp")
    aim_init = _load_core_module("aim_init")
    agy_workspace_trust = _load_core_module("agy_workspace_trust")

    dotfiles_repo = tmp_path / "dotfiles"
    dotfiles_repo.mkdir()
    real_claude = dotfiles_repo / "claude.json"
    real_claude.write_text(json.dumps({"oauthToken": "secret"}), encoding="utf-8")
    real_claude.chmod(0o600)

    real_agy_settings = dotfiles_repo / "agy_settings.json"
    real_agy_settings.write_text(
        json.dumps({"context": {"fileName": ["GEMINI.md"]}, "trustedWorkspaces": []}),
        encoding="utf-8",
    )
    real_agy_settings.chmod(0o600)

    fake_home = tmp_path / "home"
    (fake_home / ".gemini" / "antigravity").mkdir(parents=True)
    claude_link = fake_home / ".claude.json"
    claude_link.symlink_to(real_claude)
    agy_link = fake_home / ".gemini" / "antigravity" / "settings.json"
    agy_link.symlink_to(real_agy_settings)

    # Create a project under fake_home (with NO shared engine under fake_home/.aim/engine)
    proj = tmp_path / "proj"
    (proj / "joshua_os" / "venv" / "bin").mkdir(parents=True)
    (proj / "joshua_os" / ".aim_core").mkdir(parents=True)
    (proj / "joshua_os" / "venv" / "bin" / "python3").write_text("#!/bin/sh\n", encoding="utf-8")
    (proj / "joshua_os" / ".aim_core" / "mcp_lancedb.py").write_text("# mcp\n", encoding="utf-8")

    # Even if AIM_ENGINE_ROOT is unset and host ~/.aim/engine exists, --home must isolate to fake_home!
    monkeypatch.delenv("AIM_ENGINE_ROOT", raising=False)
    rc = register_mcp.main(["--project-root", str(proj), "--home", str(fake_home), "--harnesses", "claude,agy"])
    assert rc == 0

    assert claude_link.is_symlink(), "register_mcp must preserve dotfile symlinks"
    assert stat.S_IMODE(real_claude.stat().st_mode) == 0o600, "0600 permissions must be preserved"
    claude_data = json.loads(real_claude.read_text(encoding="utf-8"))
    assert claude_data["oauthToken"] == "secret"
    assert claude_data["mcpServers"]["search_lancedb"]["command"] == str(proj / "joshua_os" / "venv" / "bin" / "python3")

    # Newly created mcp_config.json must also default to 0600
    new_agy_mcp = fake_home / ".gemini" / "config" / "mcp_config.json"
    assert stat.S_IMODE(new_agy_mcp.stat().st_mode) == 0o600

    # aim_init.register_hooks & agy_workspace_trust preserve symlink, 0600 mode, and existing GEMINI.md context
    monkeypatch.setenv("HOME", str(fake_home))
    aim_init.register_hooks(is_light_mode=False)
    agy_workspace_trust.ensure_workspace_trusted(str(proj), quiet=True)

    assert agy_link.is_symlink(), "aim_init and agy_workspace_trust must preserve settings.json symlink"
    assert stat.S_IMODE(real_agy_settings.stat().st_mode) == 0o600
    agy_data = json.loads(real_agy_settings.read_text(encoding="utf-8"))
    assert agy_data["context"]["fileName"] == ["AGENTS.md", "GEMINI.md"]
