import pytest


@pytest.fixture(autouse=True)
def _isolate_shared_engine(tmp_path_factory, monkeypatch):
    """Never let the test suite read or write the developer's real ~/.aim/engine or telemetry (#141, #177)."""
    engine_root = tmp_path_factory.mktemp("shared-engine")
    telemetry_path = tmp_path_factory.mktemp("telemetry") / "mcp_calls.jsonl"
    monkeypatch.setenv("AIM_ENGINE_ROOT", str(engine_root))
    monkeypatch.setenv("AIM_TELEMETRY_PATH", str(telemetry_path))
    yield str(engine_root)
