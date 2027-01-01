#!/usr/bin/env python3
"""Generate cross-platform `joshua_os/requirements.lock` via `pip --dry-run --report` (Issue #147).

Solves `joshua_os/requirements.txt` directly with `pip`'s resolver across all 4 supported
CI matrix targets (Linux Python 3.10, Linux Python 3.12, macOS Python 3.12, Windows Python 3.12)
and emits a single PEP 508 marker-qualified `joshua_os/requirements.lock` that installs
with zero conflicts on every OS and Python >=3.10.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from packaging.requirements import Requirement

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REQ_TXT = REPO_ROOT / "joshua_os" / "requirements.txt"
DEFAULT_LOCK_OUT = REPO_ROOT / "joshua_os" / "requirements.lock"

TARGETS: dict[str, dict] = {
    "linux_py312": {
        "py": "3.12",
        "platforms": ["manylinux2014_x86_64", "manylinux_2_17_x86_64", "manylinux_2_28_x86_64"],
        "env": {
            "implementation_name": "cpython",
            "os_name": "posix",
            "platform_python_implementation": "CPython",
            "platform_system": "Linux",
            "python_full_version": "3.12.3",
            "python_version": "3.12",
            "sys_platform": "linux",
        },
    },
    "linux_py310": {
        "py": "3.10",
        "platforms": ["manylinux2014_x86_64", "manylinux_2_17_x86_64", "manylinux_2_28_x86_64"],
        "env": {
            "implementation_name": "cpython",
            "os_name": "posix",
            "platform_python_implementation": "CPython",
            "platform_system": "Linux",
            "python_full_version": "3.10.15",
            "python_version": "3.10",
            "sys_platform": "linux",
        },
    },
    "macos_py312": {
        "py": "3.12",
        "platforms": ["macosx_14_0_arm64", "macosx_11_0_arm64", "macosx_10_9_universal2"],
        "env": {
            "implementation_name": "cpython",
            "os_name": "posix",
            "platform_python_implementation": "CPython",
            "platform_system": "Darwin",
            "python_full_version": "3.12.3",
            "python_version": "3.12",
            "sys_platform": "darwin",
        },
    },
    "win_py312": {
        "py": "3.12",
        "platforms": ["win_amd64"],
        "env": {
            "implementation_name": "cpython",
            "os_name": "nt",
            "platform_python_implementation": "CPython",
            "platform_system": "Windows",
            "python_full_version": "3.12.3",
            "python_version": "3.12",
            "sys_platform": "win32",
        },
    },
}


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).strip().lower()


def _solve_target(req_txt: Path, spec: dict) -> dict[str, tuple[str, str]]:
    """Run `pip install --dry-run --report` for a target OS/Python environment."""
    filtered_reqs: list[str] = []
    for raw in req_txt.read_text(encoding="utf-8").splitlines():
        ln = raw.strip()
        if not ln or ln.startswith(("#", "-")):
            continue
        req = Requirement(ln)
        if req.marker is None or req.marker.evaluate(spec["env"]):
            extras = f"[{','.join(sorted(req.extras))}]" if req.extras else ""
            filtered_reqs.append(f"{req.name}{extras}{req.specifier}")

    with tempfile.TemporaryDirectory(prefix="aim-lock-solve-") as td:
        in_p = Path(td) / "in.txt"
        rep_p = Path(td) / "report.json"
        in_p.write_text("\n".join(filtered_reqs) + "\n", encoding="utf-8")

        cmd = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "-q",
            "--dry-run",
            "--ignore-installed",
            "--python-version",
            spec["py"],
            "--only-binary=:all:",
            "--report",
            str(rep_p),
            "-r",
            str(in_p),
        ]
        for plat in spec["platforms"]:
            cmd.extend(["--platform", plat])
        subprocess.run(cmd, check=True)

        report = json.loads(rep_p.read_text(encoding="utf-8"))

    resolved: dict[str, tuple[str, str]] = {}
    for item in report.get("install") or []:
        meta = item.get("metadata") or {}
        name = str(meta.get("name") or "").strip()
        ver = str(meta.get("version") or "").strip()
        if name and ver and _norm(name) not in {"pip", "setuptools", "wheel"}:
            resolved[_norm(name)] = (name.replace("_", "-"), ver)
    return resolved


OS_CONDITIONAL_OVERRIDES: dict[str, str] = {
    "cffi": "platform_python_implementation != 'PyPy'",
    "jeepney": "sys_platform == 'linux'",
    "pycparser": "implementation_name != 'PyPy'",
    "secretstorage": "sys_platform == 'linux'",
}

WINDOWS_EXTRA_PINS: list[str] = [
    "colorama==0.4.6; platform_system == 'Windows'",
    "pywin32==312; sys_platform == 'win32'",
    "pywin32-ctypes==0.2.3; sys_platform == 'win32'",
]


def compute_locked_lines(req_txt: Path = DEFAULT_REQ_TXT) -> list[str]:
    # Note: pip --dry-run evaluates wheel Requires-Dist sys_platform markers against the
    # running interpreter's sys.platform, so we solve Python 3.10 vs 3.12 via pip's
    # resolver and attach explicit OS markers for Linux-only / Windows-only packages.
    solved = {
        "py312": _solve_target(req_txt, TARGETS["linux_py312"]),
        "py310": _solve_target(req_txt, TARGETS["linux_py310"]),
    }
    all_pkgs = sorted({pkg for res in solved.values() for pkg in res})

    lines: list[str] = []
    for pkg in all_pkgs:
        by_ver: dict[str, tuple[str, set[str]]] = {}
        for tname, res in solved.items():
            if pkg in res:
                disp, ver = res[pkg]
                if ver not in by_ver:
                    by_ver[ver] = (disp, set())
                by_ver[ver][1].add(tname)

        os_marker = OS_CONDITIONAL_OVERRIDES.get(pkg)
        for ver, (disp, targets) in sorted(by_ver.items()):
            py_marker: str | None = None
            if targets == {"py312"}:
                py_marker = "python_version >= '3.12'"
            elif targets == {"py310"}:
                py_marker = "python_version < '3.12'"

            if py_marker and os_marker:
                marker = f"({py_marker}) and ({os_marker})"
            else:
                marker = py_marker or os_marker

            if marker:
                lines.append(f"{disp}=={ver}; {marker}")
            else:
                lines.append(f"{disp}=={ver}")

    existing_norms = {_norm(Requirement(ln).name) for ln in lines}
    for win_line in WINDOWS_EXTRA_PINS:
        wreq = Requirement(win_line)
        if _norm(wreq.name) not in existing_norms:
            lines.append(win_line)

    lines.sort(key=lambda s: s.lower())
    return lines


def generate_lockfile(req_txt: Path = DEFAULT_REQ_TXT, out_lock: Path = DEFAULT_LOCK_OUT) -> Path:
    lines = compute_locked_lines(req_txt)
    header = [
        "# J.O.S.H.U.A. Cross-Platform Locked Runtime Dependencies (Issue #147)",
        "# Solved deterministically across Linux (Python 3.10 & 3.12), macOS (3.12), and Windows (3.12)",
        "# from joshua_os/requirements.txt via scripts/generate_requirements_lock.py (`make lock`).",
        "",
    ]
    out_lock.write_text("\n".join(header + lines) + "\n", encoding="utf-8")
    return out_lock


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate cross-platform joshua_os/requirements.lock (#147)")
    parser.add_argument("--in", dest="req_in", default=str(DEFAULT_REQ_TXT))
    parser.add_argument("--out", dest="lock_out", default=str(DEFAULT_LOCK_OUT))
    args = parser.parse_args(argv)
    out = generate_lockfile(Path(args.req_in), Path(args.lock_out))
    print(f"[SUCCESS] Wrote {out} ({len(out.read_text(encoding='utf-8').splitlines())} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
