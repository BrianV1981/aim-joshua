"""Regression suite for Issue #192:
- release.yml builds deterministic aim-joshua-<tag>.zip into SHA256SUMS.txt, runs pytest & clean-venv wheel smoke before publish, and updates GitHub Releases idempotently
- cmd_update prefers deterministic release .zip asset, fails closed when SHA256SUMS.txt is missing or omits .zip (unless --allow-unverified / --allow-main), and rejects non-tag --ref without --allow-main
- cmd_update performs atomic staged hot-swap with automatic rollback on mid-swap/venv failure, cleans transient directories, and restores POSIX 0755 executable bits stripped by zip extraction
- bootstrap_install.resolve_install_clone_ref pins remote installs to latest release tag and fails closed on API failure unless AIM_ALLOW_MAIN=1
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import sys
import urllib.error
import zipfile

import pytest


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


class _DummyHTTPResponse:
    def __init__(self, body: bytes):
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _make_release_zip(version: str = "v1.10.0") -> bytes:
    bare = version.lstrip("v")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # Deliberately write 0644 external_attr to simulate ZipFile stripping +x
        for rel, body in (
            ("VERSION", f"{version}\n"),
            ("aim", "#!/bin/bash\nexit 0\n"),
            ("joshua_os/VERSION", f"{version}\n"),
            ("joshua_os/setup.sh", "#!/bin/bash\nexit 0\n"),
            ("joshua_os/install.sh", "#!/bin/bash\nexit 0\n"),
            ("joshua_os/hooks/cognitive_mantra.py", "#!/usr/bin/env python3\nprint('ok')\n"),
            ("joshua_os/.aim_core/marker.py", "MARKER = 'v1.10.0'\n"),
            ("joshua_os/.aim_core/mcp_lancedb.py", "#!/usr/bin/env python3\n"),
        ):
            zi = zipfile.ZipInfo(f"aim-joshua-{bare}/{rel}")
            zi.external_attr = 0o100644 << 16
            zf.writestr(zi, body)
    return buf.getvalue()


def test_release_workflow_hashes_deterministic_zip_runs_pytest_and_is_idempotent():
    workflow = (WORKTREE_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "git archive --format=zip" in workflow
    assert "release-assets/aim-joshua-${GITHUB_REF_NAME}.zip" in workflow
    assert "pytest tests/ -W error::DeprecationWarning" in workflow
    # Ensure non-wheel .zip is not inside PyPI packages-dir (dist/)
    assert "name: pypi-dist" in workflow
    assert "name: release-assets" in workflow
    assert 'Path("release-assets").glob("*")' in workflow
    assert "gh release upload" in workflow and "--clobber" in workflow


def test_resolve_target_prefers_release_zip_asset_and_blocks_unpinned_branch_ref(monkeypatch):
    aim_cli = _load_core_module("aim_cli")

    payload = {
        "tag_name": "v1.10.0",
        "assets": [
            {
                "name": "aim-joshua-v1.10.0.zip",
                "browser_download_url": "https://github.com/BrianV1981/aim-joshua/releases/download/v1.10.0/aim-joshua-v1.10.0.zip",
            },
            {
                "name": "SHA256SUMS.txt",
                "browser_download_url": "https://github.com/BrianV1981/aim-joshua/releases/download/v1.10.0/SHA256SUMS.txt",
            },
        ],
    }
    monkeypatch.setattr(
        aim_cli.urllib.request,
        "urlopen",
        lambda *_a, **_kw: _DummyHTTPResponse(json.dumps(payload).encode("utf-8")),
    )

    zip_url, ref_label, manifest_url = aim_cli._resolve_remote_update_target()
    assert zip_url.endswith("/releases/download/v1.10.0/aim-joshua-v1.10.0.zip")
    assert ref_label == "v1.10.0"
    assert manifest_url.endswith("/SHA256SUMS.txt")

    # Non-tag branch ref via --ref must fail closed unless --allow-main is set
    with pytest.raises(RuntimeError, match="not a pinned SemVer release tag"):
        aim_cli._resolve_remote_update_target("feature/unpinned-branch", allow_main=False)

    branch_url, branch_ref, branch_manifest = aim_cli._resolve_remote_update_target(
        "feature/unpinned-branch", allow_main=True
    )
    assert "feature%2Funpinned-branch.zip" in branch_url
    assert branch_ref == "feature/unpinned-branch"
    assert branch_manifest is None


def test_verify_release_archive_fails_closed_when_manifest_omits_zip_entry(monkeypatch):
    """Issue #192 (C2): a manifest containing only .whl/.tar.gz (like v1.9.0) must fail closed when require_checksum=True."""
    aim_cli = _load_core_module("aim_cli")

    zip_bytes = _make_release_zip("v1.9.0")
    wheel_only_manifest = (
        b"c112d780238e0ceedea95ae7149aaae4bc65d34d2fe3c7e7c9ebefb6fbca62dc  aim_joshua-1.9.0-py3-none-any.whl\n"
        b"4b26e941d36fc67211ef3fd71f88ea8d99cfb00204d4ad52bb527d5933e52d73  aim_joshua-1.9.0.tar.gz\n"
    )
    monkeypatch.setattr(
        aim_cli.urllib.request,
        "urlopen",
        lambda *_a, **_kw: _DummyHTTPResponse(wheel_only_manifest),
    )

    with pytest.raises(ValueError, match="does not contain a checksum entry"):
        aim_cli._verify_release_archive_sha256(
            zip_bytes,
            "v1.9.0",
            "https://github.com/BrianV1981/aim-joshua/releases/download/v1.9.0/aim-joshua-v1.9.0.zip",
            manifest_url="https://example.invalid/SHA256SUMS.txt",
            require_checksum=True,
        )

    with pytest.raises(ValueError, match="does not publish a SHA256SUMS.txt"):
        aim_cli._verify_release_archive_sha256(
            zip_bytes,
            "v1.9.0",
            "https://github.com/BrianV1981/aim-joshua/releases/download/v1.9.0/aim-joshua-v1.9.0.zip",
            manifest_url=None,
            require_checksum=True,
        )


def test_cmd_update_verified_zip_restores_exec_bits_and_rolls_back_on_failure(tmp_path, monkeypatch):
    """Issue #192 (H9): verified remote update restores +x bits, and mid-update failure rolls back previous .aim_core."""
    aim_cli = _load_core_module("aim_cli")
    bootstrap_install = _load_core_module("bootstrap_install")

    consumer = tmp_path / "consumer-app"
    consumer_os = consumer / "joshua_os"
    (consumer_os / ".aim_core").mkdir(parents=True)
    (consumer_os / ".aim_core" / "marker.py").write_text("MARKER = 'v1.8.0-original'\n", encoding="utf-8")
    (consumer_os / ".aim_core" / "CONFIG.json").write_text('{"custom": 42}\n', encoding="utf-8")
    (consumer / "aim").write_text("#!/bin/bash\n# old\n", encoding="utf-8")

    monkeypatch.setattr(aim_cli, "BASE_DIR", str(consumer))
    monkeypatch.setattr(aim_cli, "OS_DIR", str(consumer_os))

    zip_bytes = _make_release_zip("v1.10.0")
    zip_sha = hashlib.sha256(zip_bytes).hexdigest()
    release_payload = {
        "tag_name": "v1.10.0",
        "assets": [
            {
                "name": "aim-joshua-v1.10.0.zip",
                "browser_download_url": "https://example.invalid/aim-joshua-v1.10.0.zip",
            },
            {
                "name": "SHA256SUMS.txt",
                "browser_download_url": "https://example.invalid/SHA256SUMS.txt",
            },
        ],
    }
    manifest_bytes = f"{zip_sha}  aim-joshua-v1.10.0.zip\n".encode("utf-8")

    def _fake_urlopen(req, timeout=15):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if url.endswith("/releases/latest"):
            return _DummyHTTPResponse(json.dumps(release_payload).encode("utf-8"))
        if url.endswith("/SHA256SUMS.txt"):
            return _DummyHTTPResponse(manifest_bytes)
        if url.endswith(".zip"):
            return _DummyHTTPResponse(zip_bytes)
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(aim_cli.urllib.request, "urlopen", _fake_urlopen)

    # 1. Simulate venv build failure mid-update -> MUST roll back to v1.8.0-original and clean transient dirs!
    def _boom_venv(_os_dir):
        raise RuntimeError("simulated pip network crash")

    monkeypatch.setattr(bootstrap_install, "build_engine_venv", _boom_venv)
    fail_args = argparse.Namespace(
        source=None, ref=None, allow_main=False, allow_unverified=False, force=False, skip_deps=False
    )
    with pytest.raises(SystemExit) as exc:
        aim_cli.cmd_update(fail_args)
    assert exc.value.code == 1
    assert (consumer_os / ".aim_core" / "marker.py").read_text(encoding="utf-8") == "MARKER = 'v1.8.0-original'\n"
    assert json.loads((consumer_os / ".aim_core" / "CONFIG.json").read_text(encoding="utf-8")) == {"custom": 42}
    assert not list(consumer_os.glob(".aim_temp_update*"))
    assert not list(consumer_os.glob(".aim_staging_*"))
    assert not list(consumer_os.glob(".aim_prev_*"))

    # 2. Successful verified update swaps in v1.10.0, preserves CONFIG.json, and restores +x bits on POSIX
    ok_args = argparse.Namespace(
        source=None, ref=None, allow_main=False, allow_unverified=False, force=False, skip_deps=True
    )
    aim_cli.cmd_update(ok_args)
    assert (consumer_os / ".aim_core" / "marker.py").read_text(encoding="utf-8") == "MARKER = 'v1.10.0'\n"
    assert json.loads((consumer_os / ".aim_core" / "CONFIG.json").read_text(encoding="utf-8")) == {"custom": 42}
    if os.name != "nt":
        for exec_rel in ("setup.sh", "install.sh", "hooks/cognitive_mantra.py"):
            mode = stat.S_IMODE((consumer_os / exec_rel).stat().st_mode)
            assert mode & 0o111, f"{exec_rel} lost executable permission bit after zip update"


def test_bootstrap_install_resolve_clone_ref_pins_release_and_fails_closed(monkeypatch):
    bootstrap_install = _load_core_module("bootstrap_install")
    monkeypatch.delenv("AIM_INSTALL_REF", raising=False)
    monkeypatch.delenv("AIM_ALLOW_MAIN", raising=False)

    import urllib.request

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *_a, **_kw: _DummyHTTPResponse(json.dumps({"tag_name": "v1.9.0"}).encode("utf-8")),
    )
    assert bootstrap_install.resolve_install_clone_ref() == "v1.9.0"

    def _offline(*_a, **_kw):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(urllib.request, "urlopen", _offline)
    with pytest.raises(RuntimeError, match="Refusing to clone unpinned main"):
        bootstrap_install.resolve_install_clone_ref()

    assert bootstrap_install.resolve_install_clone_ref(allow_main=True) is None
    with pytest.raises(RuntimeError, match="not a pinned release tag"):
        bootstrap_install.resolve_install_clone_ref("feature-branch", allow_main=False)
