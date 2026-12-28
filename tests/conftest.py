import pytest


@pytest.fixture(autouse=True)
def _isolate_shared_engine(tmp_path_factory, monkeypatch):
    """Never let the test suite read or write the developer's real ~/.aim/engine, telemetry, or logs (#141, #177, #148)."""
    engine_root = tmp_path_factory.mktemp("shared-engine")
    telemetry_path = tmp_path_factory.mktemp("telemetry") / "mcp_calls.jsonl"
    log_path = tmp_path_factory.mktemp("logs") / "aim.log"
    monkeypatch.setenv("AIM_ENGINE_ROOT", str(engine_root))
    monkeypatch.setenv("AIM_TELEMETRY_PATH", str(telemetry_path))
    monkeypatch.setenv("AIM_LOG_PATH", str(log_path))
    yield str(engine_root)
