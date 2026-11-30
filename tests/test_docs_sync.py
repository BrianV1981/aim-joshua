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

    aliases = {"tui": "config"}
    missing = sorted(c for c in commands if c not in documented and aliases.get(c) not in documented)
    assert not missing, f"CLI commands missing from docs: {missing}"
