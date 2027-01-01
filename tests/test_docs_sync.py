import glob
import os
import re

AIM_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_DIR = os.path.join(AIM_ROOT, "joshua_os", ".aim_core")
DOCS_DIR = os.path.join(AIM_ROOT, "joshua_os", "joshua_os_docs")


def _version():
    with open(os.path.join(AIM_ROOT, "VERSION"), encoding="utf-8") as fh:
        return fh.read().strip()


def _manual_text():
    parts = []
    for path in glob.glob(os.path.join(DOCS_DIR, "**", "*.md"), recursive=True):
        with open(path, encoding="utf-8", errors="ignore") as fh:
            parts.append(fh.read())
    return "\n".join(parts)


def test_manual_version_stamps_match_version_file():
    version = _version()
    assert f"(`{version}`)" in _manual_text() or f"({version})" in _manual_text()
    with open(os.path.join(DOCS_DIR, "SCRIPT_MAP.md"), encoding="utf-8") as fh:
        assert version in fh.readline(), "SCRIPT_MAP title must show the current version"


def test_no_stale_pre_v1_8_version_stamps_in_manuals():
    text = _manual_text()
    for stale in ("v1.1.3", "v1.1.4", "v1.2.1"):
        assert stale not in text, f"stale version {stale} remains in joshua_os_docs"


def test_script_map_lists_every_core_module():
    with open(os.path.join(DOCS_DIR, "SCRIPT_MAP.md"), encoding="utf-8") as fh:
        script_map = fh.read()
    modules = [
        os.path.basename(path)[:-3]
        for path in glob.glob(os.path.join(CORE_DIR, "*.py"))
        if os.path.basename(path) != "__init__.py"
    ]
    missing = [m for m in modules if m not in script_map]
    assert not missing, f"modules missing from SCRIPT_MAP: {missing}"


def test_cli_reference_covers_every_command():
    with open(os.path.join(CORE_DIR, "aim_cli.py"), encoding="utf-8") as fh:
        cli = fh.read()
    block = cli.split("COMMAND_HANDLERS = {", 1)[1].split("}", 1)[0]
    commands = set(re.findall(r'"([a-z0-9-]+)"\s*:', block))

    doc_paths = [os.path.join(AIM_ROOT, "README.md"), os.path.join(AIM_ROOT, "AGENTS.md")]
    doc_paths += glob.glob(os.path.join(DOCS_DIR, "**", "*.md"), recursive=True)
    documented = set()
    pattern = re.compile(r"(?:\./aim|aim\.ps1|aim\.cmd|aim)\s+`?([a-z][a-z0-9-]+)")
    for path in doc_paths:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            documented.update(pattern.findall(fh.read()))

    aliases = {"tui": "config", "pulse": "handoff", "project": "projects"}
    missing = sorted(c for c in commands if c not in documented and aliases.get(c) not in documented)
    assert not missing, f"CLI commands missing from docs: {missing}"

    # Issue #200: TOOLS.md external registry must also cover all primary CLI commands
    with open(os.path.join(AIM_ROOT, "TOOLS.md"), encoding="utf-8") as fh:
        tools_text = fh.read()
    tools_documented = set(pattern.findall(tools_text))
    missing_in_tools = sorted(
        c for c in commands if c not in tools_documented and aliases.get(c) not in tools_documented
    )
    assert not missing_in_tools, f"CLI commands missing from TOOLS.md: {missing_in_tools}"


def test_documented_aim_commands_exist_in_parser_and_bootstrap_release_sync():
    """#167 & #200: Every `./aim <cmd>` invocation in README/TOOLS/CONTRIBUTING/manuals exists in build_parser()."""
    import sys

    if CORE_DIR not in sys.path:
        sys.path.insert(0, CORE_DIR)
    import aim_cli

    parser = aim_cli.build_parser()
    valid_commands = set(aim_cli.COMMAND_HANDLERS.keys())
    for action in parser._actions:
        choices = getattr(action, "choices", None)
        if isinstance(choices, dict):
            valid_commands.update(choices.keys())

    # Match explicit launcher invocations (`./aim <subcmd>`, `.\aim.ps1 <subcmd>`, `aim.cmd <subcmd>`)
    invocation_re = re.compile(r"(?:\./aim|\.\\aim\.ps1|aim\.cmd)\s+([a-z][a-z0-9-]*)\b")
    scan_files = [
        os.path.join(AIM_ROOT, "README.md"),
        os.path.join(AIM_ROOT, "TOOLS.md"),
        os.path.join(AIM_ROOT, "CONTRIBUTING.md"),
        os.path.join(AIM_ROOT, "RELEASE.md"),
    ] + sorted(glob.glob(os.path.join(DOCS_DIR, "**", "*.md"), recursive=True))

    unknown: list[str] = []
    for fpath in scan_files:
        rel = os.path.relpath(fpath, AIM_ROOT)
        with open(fpath, encoding="utf-8", errors="ignore") as fh:
            for lineno, line in enumerate(fh, 1):
                for match in invocation_re.finditer(line):
                    subcmd = match.group(1)
                    if subcmd not in valid_commands:
                        unknown.append(f"{rel}:{lineno}: unknown command '{subcmd}'")
    assert not unknown, "Documented launcher commands missing from build_parser():\n" + "\n".join(unknown)

    # BOOTSTRAP.md == templates/BOOTSTRAP.md parity + §8c A-Mail
    with open(os.path.join(AIM_ROOT, "joshua_os", "BOOTSTRAP.md"), encoding="utf-8") as fh:
        boot_os = fh.read()
    with open(os.path.join(CORE_DIR, "templates", "BOOTSTRAP.md"), encoding="utf-8") as fh:
        boot_tpl = fh.read()
    assert boot_os == boot_tpl, "joshua_os/BOOTSTRAP.md and templates/BOOTSTRAP.md drifted"
    assert "## 8c. THE A-MAIL PROTOCOL" in boot_os

    # RELEASE.md documents all 5 version-stamped locations + default_lance
    with open(os.path.join(AIM_ROOT, "RELEASE.md"), encoding="utf-8") as fh:
        release_doc = fh.read()
    for required_ref in ("VERSION", "joshua_os/VERSION", "pyproject.toml", "SCRIPT_MAP.md", "CHANGELOG.md", "default_lance"):
        assert required_ref in release_doc, f"RELEASE.md missing {required_ref}"


def test_default_lance_seed_synced_with_agents_and_manuals():
    """#196: Pre-baked joshua_os/assets/default_lance must carry current AGENTS.md + all manuals with zero stale pre-1.8 stamps."""
    import sys

    if CORE_DIR not in sys.path:
        sys.path.insert(0, CORE_DIR)
    from lance_backend import VectorBackend

    default_lance = os.path.join(AIM_ROOT, "joshua_os", "assets", "default_lance")
    assert os.path.isdir(default_lance), "joshua_os/assets/default_lance directory is missing"
    assert not os.path.exists(os.path.join(default_lance, ".lance.lock")), "default_lance must not ship .lance.lock"

    vb = VectorBackend(path=default_lance)
    rows = vb.get_table().to_arrow().to_pylist()
    assert len(rows) > 0

    indexed_sids = {str(r.get("session_id") or "") for r in rows}
    assert "foundation-AGENTS.md" in indexed_sids

    for doc_path in glob.glob(os.path.join(DOCS_DIR, "**", "*.md"), recursive=True):
        if os.path.getsize(doc_path) == 0:
            continue
        rel = os.path.relpath(doc_path, AIM_ROOT).replace("\\", "/")
        assert f"foundation-{rel}" in indexed_sids, f"{rel} missing from pre-baked default_lance"

    joined = "\n".join(str(r.get("content") or "") for r in rows)
    for stale in ("v1.1.3", "v1.1.4", "v1.2.1"):
        assert stale not in joined, f"Stale version {stale} still baked into default_lance"
    assert _version() in joined, "Current VERSION stamp missing from default_lance"
    assert "THE A-MAIL PROTOCOL" in joined, "Current AGENTS.md §8c missing from default_lance"
