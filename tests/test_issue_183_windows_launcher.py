import os
from pathlib import Path
import subprocess
import sys

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_windows_launchers_configure_utf8_and_preserve_self_delete_unwind():
    """#183: aim.cmd and aim.ps1 must enable UTF-8 while keeping (goto) 2>nul & self-delete safety."""
    aim_cmd = Path(REPO_ROOT, "aim.cmd").read_text(encoding="utf-8")
    aim_ps1 = Path(REPO_ROOT, "aim.ps1").read_text(encoding="utf-8")

    assert "chcp 65001 >nul" in aim_cmd
    assert 'set "PYTHONUTF8=1"' in aim_cmd
    assert 'set "PYTHONIOENCODING=utf-8"' in aim_cmd
    assert 'set "NODE_OPTIONS=%NODE_OPTIONS%"' in aim_cmd
    assert "(goto) 2>nul &" in aim_cmd

    # Env assignments must happen AFTER (goto) 2>nul & so implicit endlocal does not drop them
    exec_line = aim_cmd.strip().splitlines()[-1]
    goto_idx = exec_line.index("(goto) 2>nul &")
    assert exec_line.index('set "PYTHONUTF8=1"') > goto_idx
    assert exec_line.index('set "PYTHONIOENCODING=utf-8"') > goto_idx
    assert exec_line.index('set "NODE_OPTIONS=%NODE_OPTIONS%"') > goto_idx

    assert '$env:PYTHONUTF8 = "1"' in aim_ps1
    assert '$env:PYTHONIOENCODING = "utf-8"' in aim_ps1


def test_retriever_and_cli_unicode_output_under_cp1252():
    """#183: _ensure_utf8_stdio() prevents UnicodeEncodeError on cp1252 consoles/pipes."""
    core_dir = os.path.join(REPO_ROOT, "joshua_os", ".aim_core")
    probe = (
        f"import sys, io; sys.path.insert(0, {core_dir!r}); "
        "import retriever; "
        "buf = io.BytesIO(); "
        "sys.stdout = io.TextIOWrapper(buf, encoding='cp1252', errors='strict'); "
        "retriever._ensure_utf8_stdio(); "
        "print('arrow \\u2192 ok \\u2705 audio \\U0001f50a'); "
        "sys.stdout.flush(); "
        "assert '→' in buf.getvalue().decode('utf-8')"
    )
    res = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
    assert res.returncode == 0, f"stderr={res.stderr}"

    probe_cli = (
        f"import sys, io; sys.path.insert(0, {core_dir!r}); "
        "import aim_cli; "
        "buf = io.BytesIO(); "
        "sys.stdout = io.TextIOWrapper(buf, encoding='cp1252', errors='strict'); "
        "aim_cli._ensure_utf8_stdio(); "
        "print('arrow \\u2192 ok \\u2705'); "
        "sys.stdout.flush(); "
        "assert '→' in buf.getvalue().decode('utf-8')"
    )
    res_cli = subprocess.run([sys.executable, "-c", probe_cli], capture_output=True, text=True)
    assert res_cli.returncode == 0, f"stderr={res_cli.stderr}"


@pytest.mark.skipif(os.name != "nt", reason="Windows cmd.exe launcher execution test")
def test_aim_cmd_preserves_utf8_env_on_windows(tmp_path):
    """#183 (Windows E2E): aim.cmd must pass PYTHONUTF8=1 and PYTHONIOENCODING=utf-8 to child Python."""
    probe_dir = tmp_path / "proj"
    core = probe_dir / "joshua_os" / ".aim_core"
    core.mkdir(parents=True)
    (probe_dir / "aim.cmd").write_bytes(Path(REPO_ROOT, "aim.cmd").read_bytes())
    (core / "aim_cli.py").write_text(
        "import os\n"
        "assert os.environ.get('PYTHONUTF8') == '1', os.environ.get('PYTHONUTF8')\n"
        "assert os.environ.get('PYTHONIOENCODING', '').lower() == 'utf-8', os.environ.get('PYTHONIOENCODING')\n"
        "assert os.environ.get('NODE_OPTIONS'), 'NODE_OPTIONS missing'\n"
        "print('unicode \\u2192 \\u2705 ok')\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    env.pop("PYTHONUTF8", None)
    env.pop("PYTHONIOENCODING", None)
    env.pop("NODE_OPTIONS", None)
    res = subprocess.run(
        [str(probe_dir / "aim.cmd")],
        cwd=str(probe_dir),
        env=env,
        capture_output=True,
    )
    assert res.returncode == 0, res.stderr.decode("utf-8", errors="replace")
    assert "→" in res.stdout.decode("utf-8", errors="replace")
