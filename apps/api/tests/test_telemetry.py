"""The API emits no telemetry: FastAPI's native OpenTelemetry support stays off."""

import importlib.util

import pytest
from fastapi.testclient import TestClient

from debuglens_api.app import create_app
from debuglens_api.config import Settings


def test_native_request_instrumentation_is_disabled() -> None:
    app = create_app(Settings())

    # Relies on FastAPI internals on purpose: if FastAPI changes how native
    # telemetry is switched on, this test must fail and be revisited.
    assert app._native_telemetry.enabled() is False


def test_environment_variables_cannot_enable_telemetry_export(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # With auto-configuration active, FastAPI would try to attach OTLP exporters
    # at startup (and fail loudly, because no exporter package is installed).
    monkeypatch.setenv("FASTAPI_OTEL_AUTO_CONFIGURE", "true")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:4318")

    with TestClient(create_app(Settings())) as client:
        assert client.get("/api/v1/health/live").status_code == 200


@pytest.mark.parametrize("module", ["opentelemetry.sdk", "opentelemetry.exporter.otlp.proto.http"])
def test_no_telemetry_sdk_or_exporter_is_installed(module: str) -> None:
    # FastAPI depends on the no-op ``opentelemetry-api`` package only. An SDK or
    # exporter in the environment would be a dependency change needing review.
    try:
        spec = importlib.util.find_spec(module)
    except ModuleNotFoundError:
        spec = None
    assert spec is None
