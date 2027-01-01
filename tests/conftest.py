import os
import sys

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_OS_DIR = os.path.join(_REPO_ROOT, "joshua_os")
_CORE_DIR = os.path.join(_OS_DIR, ".aim_core")


@pytest.fixture(autouse=True)
def _isolate_shared_engine(tmp_path_factory, monkeypatch):
    """Never let tests pollute ~/.aim/engine, telemetry, logs, GUI keychains, or global sys.path (#141, #148, #164, #177, #200)."""
    orig_sys_path = list(sys.path)
    for canonical in (_OS_DIR, _CORE_DIR):
        if canonical in sys.path:
            sys.path.remove(canonical)
        sys.path.insert(0, canonical)

    engine_root = tmp_path_factory.mktemp("shared-engine")
    telemetry_path = tmp_path_factory.mktemp("telemetry") / "mcp_calls.jsonl"
    log_path = tmp_path_factory.mktemp("logs") / "aim.log"
    monkeypatch.setenv("AIM_ENGINE_ROOT", str(engine_root))
    monkeypatch.setenv("AIM_TELEMETRY_PATH", str(telemetry_path))
    monkeypatch.setenv("AIM_LOG_PATH", str(log_path))
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")
    try:
        yield str(engine_root)
    finally:
        sys.path[:] = orig_sys_path
        for canonical in (_OS_DIR, _CORE_DIR):
            if canonical not in sys.path:
                sys.path.insert(0, canonical)
