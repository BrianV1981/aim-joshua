"""Tests for Issue #144: fail-closed remote updater, --allow-main opt-in, and SHA-256 verification."""

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import urllib.error
import zipfile

import pytest


class _DummyResponse:
    def __init__(self, body: bytes):
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _make_fake_release_zip(version: str = "v1.9.0") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"aim-joshua-{version.lstrip('v')}/VERSION", f"{version}\n")
        zf.writestr(f"aim-joshua-{version.lstrip('v')}/joshua_os/.aim_core/marker.txt", "ok\n")
    return buf.getvalue()


def test_resolve_remote_update_fails_closed_on_api_error(monkeypatch):
    import aim_cli

    def _boom(*_args, **_kwargs):
        raise urllib.error.URLError("GitHub API unreachable")

    monkeypatch.setattr(aim_cli.urllib.request, "urlopen", _boom)

    with pytest.raises(RuntimeError, match="Refusing to fall back to unpinned main.zip"):
        aim_cli._resolve_remote_update_zip_url()


def test_resolve_remote_update_fails_closed_on_empty_tag(monkeypatch):
    import aim_cli

    monkeypatch.setattr(
        aim_cli.urllib.request,
        "urlopen",
        lambda *_a, **_kw: _DummyResponse(json.dumps({"tag_name": ""}).encode("utf-8")),
    )

    with pytest.raises(RuntimeError, match="did not include a tag_name"):
        aim_cli._resolve_remote_update_zip_url()


def test_resolve_remote_update_allow_main_escape_hatch(monkeypatch, capsys):
    import aim_cli

    def _boom(*_args, **_kwargs):
        raise urllib.error.URLError("rate limited")

    monkeypatch.setattr(aim_cli.urllib.request, "urlopen", _boom)

    url, ref = aim_cli._resolve_remote_update_zip_url(allow_main=True)
    assert url.endswith("/refs/heads/main.zip")
    assert ref == "main"
    assert "--allow-main" in capsys.readouterr().err


def test_cmd_update_exits_nonzero_on_api_failure(monkeypatch, capsys):
    import aim_cli

    def _boom(*_args, **_kwargs):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(aim_cli.urllib.request, "urlopen", _boom)
    args = argparse.Namespace(source=None, ref=None, allow_main=False, skip_deps=True)

    with pytest.raises(SystemExit) as excinfo:
        aim_cli.cmd_update(args)

    assert excinfo.value.code == 1
    assert "Refusing to fall back to unpinned main.zip" in capsys.readouterr().err


def test_verify_release_archive_sha256_passes_and_rejects_mismatch(monkeypatch):
    import aim_cli

    zip_bytes = _make_fake_release_zip("v1.9.0")
    good_digest = hashlib.sha256(zip_bytes).hexdigest()
    manifest = f"{good_digest}  v1.9.0.zip\n".encode("utf-8")

    monkeypatch.setattr(
        aim_cli.urllib.request,
        "urlopen",
        lambda *_a, **_kw: _DummyResponse(manifest),
    )

    verified = aim_cli._verify_release_archive_sha256(
        zip_bytes,
        "v1.9.0",
        "https://github.com/BrianV1981/aim-joshua/archive/refs/tags/v1.9.0.zip",
        manifest_url="https://example.invalid/SHA256SUMS.txt",
    )
    assert verified is True

    with pytest.raises(ValueError, match="SHA-256 checksum mismatch"):
        aim_cli._verify_release_archive_sha256(
            zip_bytes + b"tampered",
            "v1.9.0",
            "https://github.com/BrianV1981/aim-joshua/archive/refs/tags/v1.9.0.zip",
            manifest_url="https://example.invalid/SHA256SUMS.txt",
        )


def test_update_parser_and_cli_help_expose_allow_main():
    import aim_cli

    parsed = aim_cli.build_parser().parse_args(["update", "--allow-main"])
    assert parsed.command == "update"
    assert parsed.allow_main is True

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cli_path = os.path.join(repo_root, "joshua_os", ".aim_core", "aim_cli.py")
    proc = subprocess.run(
        [sys.executable, cli_path, "update", "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0
    assert "--allow-main" in proc.stdout
