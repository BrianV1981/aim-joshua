import os
import sys

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_OS_DIR = os.path.join(_REPO_ROOT, "joshua_os")
_CORE_DIR = os.path.join(_OS_DIR, ".aim_core")


def _evict_non_canonical_core_modules() -> None:
    """Evict temp-consumer `.aim_core` imports left in `sys.modules` (e.g. after `test_issue_127` uninstalls)."""
    canon_core_prefix = os.path.abspath(_CORE_DIR) + os.sep
    core_marker = os.sep + ".aim_core" + os.sep
    for mod_name, mod_obj in list(sys.modules.items()):
        mod_file = getattr(mod_obj, "__file__", None)
        if not mod_file:
            continue
        abs_file = os.path.abspath(mod_file)
        if core_marker in abs_file and not abs_file.startswith(canon_core_prefix):
            sys.modules.pop(mod_name, None)


@pytest.fixture(autouse=True)
def _isolate_shared_engine(tmp_path_factory, monkeypatch):
    """Never let tests pollute ~/.aim/engine, telemetry, logs, GUI keychains, or global sys.path (#141, #148, #164, #177, #200)."""
    _evict_non_canonical_core_modules()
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
        _evict_non_canonical_core_modules()
        sys.path[:] = orig_sys_path
        for canonical in (_OS_DIR, _CORE_DIR):
            if canonical not in sys.path:
                sys.path.insert(0, canonical)
