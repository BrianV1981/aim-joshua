import importlib.util
import os
import sys

import pytest

AIM_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_DIR = os.path.join(AIM_ROOT, "joshua_os", ".aim_core")

try:
    import tomllib
except ImportError:  # pragma: no cover - Python 3.10 fallback
    tomllib = pytest.importorskip("tomli", reason="pyproject parsing needs tomllib or tomli")


def _pyproject():
    with open(os.path.join(AIM_ROOT, "pyproject.toml"), "rb") as fh:
        return tomllib.load(fh)


def test_entry_points_and_metadata():
    project = _pyproject()["project"]
    assert project["name"] == "aim-joshua"
    assert project["scripts"]["aim"] == "aim_cli:main"
    assert project["scripts"]["aim-joshua-mcp"] == "mcp_lancedb:main"

    with open(os.path.join(AIM_ROOT, "VERSION"), encoding="utf-8") as fh:
        version = fh.read().strip().lstrip("v")
    assert project["version"] == version, "pyproject version must track VERSION"


def test_wheel_targets_core_and_excludes_heavy_dirs():
    setuptools = _pyproject()["tool"]["setuptools"]
    assert setuptools["package-dir"][""] == "joshua_os/.aim_core"
    blob = repr(setuptools)
    for excluded in ("venv", "assets", "memory_lance", "archive"):
        assert excluded not in blob, f"{excluded} must not be packaged"


def test_listed_modules_and_packages_exist():
    setuptools = _pyproject()["tool"]["setuptools"]
    for module in setuptools.get("py-modules", []):
        assert os.path.isfile(os.path.join(CORE_DIR, module + ".py")), f"missing {module}.py"
    for package in setuptools.get("packages", []):
        pkg_dir = os.path.join(CORE_DIR, *package.split("."))
        assert os.path.isdir(pkg_dir), f"missing package dir {package}"
        assert os.path.isfile(os.path.join(pkg_dir, "__init__.py")), f"{package} needs __init__.py"


def test_entry_point_modules_are_importable():
    if CORE_DIR not in sys.path:
        sys.path.insert(0, CORE_DIR)
    for name in ("aim_cli", "mcp_lancedb"):
        spec = importlib.util.find_spec(name)
        assert spec is not None, f"{name} must be importable"
    import mcp_lancedb

    assert callable(mcp_lancedb.main)


def test_release_workflow_is_tag_driven_and_uses_trusted_publishing():
    path = os.path.join(AIM_ROOT, ".github", "workflows", "release.yml")
    assert os.path.isfile(path)
    with open(path, encoding="utf-8") as fh:
        workflow = fh.read()
    assert "'v*'" in workflow or '"v*"' in workflow
    assert "pypa/gh-action-pypi-publish" in workflow
    assert "id-token: write" in workflow


def test_release_runbook_documents_single_source_of_truth():
    path = os.path.join(AIM_ROOT, "RELEASE.md")
    assert os.path.isfile(path)
    with open(path, encoding="utf-8") as fh:
        runbook = fh.read()
    assert "VERSION" in runbook and "pyproject.toml" in runbook
    assert "Trusted Publisher" in runbook or "Trusted Publishing" in runbook


def test_apache2_license_and_notice_metadata():
    project = _pyproject()["project"]
    assert project["license"] == "Apache-2.0"
    assert project.get("license-files") == ["LICENSE", "NOTICE"]
    for clf in project.get("classifiers", []):
        assert not clf.startswith("License ::"), "PEP 639 license string must not duplicate License :: classifier"

    lic_path = os.path.join(AIM_ROOT, "LICENSE")
    notice_path = os.path.join(AIM_ROOT, "NOTICE")
    assert os.path.isfile(lic_path) and "Apache License" in open(lic_path, encoding="utf-8").read()
    assert os.path.isfile(notice_path) and "A.I.M. Ecosystem" in open(notice_path, encoding="utf-8").read()

    with open(os.path.join(AIM_ROOT, ".github", "workflows", "release.yml"), encoding="utf-8") as fh:
        workflow = fh.read()
    assert "SHA256SUMS.txt" in workflow


def test_release_workflow_generates_install_and_sha256_release_notes():
    """#202: release.yml must render structured PyPI install, SHA256SUMS verification, and quickstart release notes."""
    with open(os.path.join(AIM_ROOT, ".github", "workflows", "release.yml"), encoding="utf-8") as fh:
        workflow = fh.read()
    assert "RELEASE_NOTES.md" in workflow
    assert "pip install --upgrade aim-joshua==" in workflow
    assert "sha256sum -c SHA256SUMS.txt" in workflow
    assert "aim doctor" in workflow
    assert "https://github.com/BrianV1981/aim-ecosystem" in workflow
    assert "--notes-file RELEASE_NOTES.md" in workflow
    assert "--generate-notes" not in workflow
    assert "ln -sfn /tmp/release-verify-venv joshua_os/venv" in workflow
