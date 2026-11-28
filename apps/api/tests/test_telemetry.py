"""The API emits no telemetry: FastAPI's native OpenTelemetry support stays off.

The development environment contains OpenTelemetry's SDK and OTLP/HTTP
exporter, for the OTLP ingestion tests and ``examples/otel`` (ADR-018). These
tests show that the API still exports nothing: it depends on neither package,
and even with both installed, environment variables cannot switch FastAPI's
exporters on.
"""

import http.server
import importlib.metadata
import re
import threading
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from opentelemetry import _logs, metrics, trace
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.trace import TracerProvider

from debuglens_api.app import create_app
from debuglens_api.config import Settings

_TELEMETRY_PACKAGES = re.compile(r"opentelemetry-(sdk|exporter-.*)")
_REQUIREMENT = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[([^\]]*)\])?")


def test_native_request_instrumentation_is_disabled() -> None:
    app = create_app(Settings())

    # Relies on FastAPI internals on purpose: if FastAPI changes how native
    # telemetry is switched on, this test must fail and be revisited.
    assert app._native_telemetry.enabled() is False


class _Collector(http.server.ThreadingHTTPServer):
    """A local stand-in for an OTLP collector that records every request."""

    def __init__(self) -> None:
        self.paths: list[str] = []
        collector = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                collector.paths.append(self.path)
                self.send_response(200)
                self.end_headers()

            def log_message(self, *_: object) -> None:
                pass

        super().__init__(("127.0.0.1", 0), Handler)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"


@pytest.fixture
def collector() -> Iterator[_Collector]:
    server = _Collector()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def test_environment_variables_cannot_enable_telemetry_export(
    monkeypatch: pytest.MonkeyPatch, collector: _Collector
) -> None:
    # With auto-configuration active, FastAPI would install SDK providers with
    # OTLP exporters at startup; the exporter package is installed here, so it
    # would succeed and send spans, metrics, and logs to the collector.
    monkeypatch.setenv("FASTAPI_OTEL_AUTO_CONFIGURE", "true")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", collector.url)
    monkeypatch.setenv("OTEL_METRIC_EXPORT_INTERVAL", "100")
    monkeypatch.setenv("OTEL_BSP_SCHEDULE_DELAY", "100")

    with TestClient(create_app(Settings())) as client:
        assert client.get("/api/v1/health/live").status_code == 200
        assert client.get("/api/v1/health/ready").status_code == 200

    assert not isinstance(trace.get_tracer_provider(), TracerProvider)
    assert not isinstance(metrics.get_meter_provider(), MeterProvider)
    assert not isinstance(_logs.get_logger_provider(), LoggerProvider)
    assert collector.paths == []


def _requirements(distribution: str) -> list[tuple[str, set[str], str]]:
    """Each requirement of an installed distribution: name, extras, and marker."""
    parsed: list[tuple[str, set[str], str]] = []
    for requirement in importlib.metadata.requires(distribution) or []:
        match = _REQUIREMENT.match(requirement)
        assert match is not None, requirement
        name = match.group(1).lower().replace("_", "-").replace(".", "-")
        extras = {extra.strip() for extra in (match.group(2) or "").split(",") if extra.strip()}
        marker = requirement.split(";", 1)[1] if ";" in requirement else ""
        parsed.append((name, extras, marker))
    return parsed


def test_the_api_depends_on_no_telemetry_sdk_or_exporter() -> None:
    # Neither directly, nor in an optional extra, nor through FastAPI's
    # "standard" or "opentelemetry" extras, which pull in the SDK and exporter.
    requirements = _requirements("debuglens-api")

    assert [name for name, _, _ in requirements if _TELEMETRY_PACKAGES.fullmatch(name)] == []
    [(_, fastapi_extras, _)] = [r for r in requirements if r[0] == "fastapi"]
    assert fastapi_extras == set()


def test_fastapi_itself_needs_only_the_no_op_telemetry_api() -> None:
    # A FastAPI release that required the SDK or an exporter would be a
    # dependency change needing review.
    required = [
        name
        for name, _, marker in _requirements("fastapi")
        if "extra ==" not in marker and _TELEMETRY_PACKAGES.fullmatch(name)
    ]

    assert required == []
