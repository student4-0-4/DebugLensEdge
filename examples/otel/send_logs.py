"""Send log records to a running DebugLens API with the OpenTelemetry SDK (OTLP/HTTP).

An application that already logs through OpenTelemetry needs no DebugLens SDK:
its OTLP/HTTP log exporter sends the records to the API, which stores each one
as a log event of the device that the token belongs to (ADR-018).

Register the device on the API host first; the command prints its token once:

    uv run debuglens-api devices add greenhouse-node-07

Then run this example from the repository root with the token in
DEBUGLENS_TOKEN (and the API running, ``uv run debuglens-api``):

    DEBUGLENS_TOKEN=<token> uv run python examples/otel/send_logs.py          # POSIX shells
    $env:DEBUGLENS_TOKEN = '<token>'; uv run python examples/otel/send_logs.py  # PowerShell

Optional: DEBUGLENS_API_URL (default http://127.0.0.1:8000), and
``--errors N`` to log N application errors (default 1). Ten errors within ten
minutes trigger the ``health.error-burst`` rule of examples/rules.

The OpenTelemetry packages are development dependencies of this repository
(``uv sync`` installs them). In an application of your own, install
``opentelemetry-sdk`` and ``opentelemetry-exporter-otlp-proto-http``.
Applications that log with Python's ``logging`` module can attach the handler
of ``opentelemetry-instrumentation-logging`` instead of emitting records
directly as this example does.
"""

import argparse
import os
import sys
from collections.abc import Sequence

from opentelemetry._logs import SeverityNumber
from opentelemetry.exporter.otlp.proto.http import Compression
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.sdk._logs import LoggerProvider, ReadableLogRecord
from opentelemetry.sdk._logs.export import (
    LogRecordExporter,
    LogRecordExportResult,
    SimpleLogRecordProcessor,
)
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider


class ReportingExporter(LogRecordExporter):
    """Passes records to another exporter and counts the delivered and failed ones."""

    def __init__(self, exporter: LogRecordExporter) -> None:
        self._exporter = exporter
        self.exported = 0
        self.failed = 0

    def export(self, batch: Sequence[ReadableLogRecord]) -> LogRecordExportResult:
        """Export a batch through the wrapped exporter and count the result."""
        result = self._exporter.export(batch)
        if result is LogRecordExportResult.SUCCESS:
            self.exported += len(batch)
        else:
            self.failed += len(batch)
        return result

    def shutdown(self) -> None:
        """Shut the wrapped exporter down."""
        self._exporter.shutdown()  # type: ignore[no-untyped-call]  # unannotated in the SDK

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        """Flush the wrapped exporter."""
        return self._exporter.force_flush(timeout_millis)


def ping_broker() -> None:
    """Stands in for an MQTT keep-alive that times out."""
    raise TimeoutError("no PINGRESP from the broker within 10 s")


def main(arguments: Sequence[str] | None = None) -> int:
    """Log a short MQTT outage through OpenTelemetry; report what was delivered."""
    parser = argparse.ArgumentParser(description="Send OpenTelemetry log records to DebugLens.")
    parser.add_argument("--errors", type=int, default=1, help="application errors to log")
    options = parser.parse_args(arguments)
    token = os.environ.get("DEBUGLENS_TOKEN", "")
    if not token:
        print(
            "Set DEBUGLENS_TOKEN to the token printed by "
            "'uv run debuglens-api devices add greenhouse-node-07'.",
            file=sys.stderr,
        )
        return 2
    base_url = os.environ.get("DEBUGLENS_API_URL", "http://127.0.0.1:8000").rstrip("/")

    # The resource describes the software that logs. The token decides the
    # device; a device.id attribute, if set, must name the same device.
    resource = Resource.create({"service.name": "telemetry-uplink", "service.version": "2.4.1"})
    exporter = ReportingExporter(
        OTLPLogExporter(
            endpoint=f"{base_url}/api/v1/otlp/v1/logs",
            headers={"Authorization": f"Bearer {token}"},
            compression=Compression.Gzip,
            timeout=10,
        )
    )
    # A simple processor exports each record at once, which suits a short
    # example; long-running applications use BatchLogRecordProcessor.
    provider = LoggerProvider(resource=resource)
    provider.add_log_record_processor(SimpleLogRecordProcessor(exporter))
    log = provider.get_logger("app.mqtt", "2.4.1")

    # Records emitted inside a span carry its trace and span ids, which become
    # the events' correlation. The spans themselves are not exported anywhere.
    tracer = TracerProvider(resource=resource).get_tracer("app.mqtt")
    with tracer.start_as_current_span("mqtt.reconnect"):
        log.emit(
            severity_number=SeverityNumber.WARN,
            severity_text="WARN",
            body="MQTT connection lost; reconnecting in 5 s",
            attributes={"broker.port": 8883, "retry.attempt": 3},
            event_name="app.mqtt.connection_lost",
        )
        for attempt in range(options.errors):
            try:
                ping_broker()
            except TimeoutError as error:
                log.emit(
                    severity_number=SeverityNumber.ERROR,
                    severity_text="ERROR",
                    body="MQTT keep-alive failed",
                    attributes={"retry.attempt": attempt + 1},
                    exception=error,  # becomes the event's exception
                )
        log.emit(
            severity_number=SeverityNumber.INFO,
            severity_text="INFO",
            body="MQTT connection restored",
            attributes={"broker.port": 8883},
        )
    provider.shutdown()

    if exporter.failed:
        print(
            f"Exported {exporter.exported} log records; {exporter.failed} could not be "
            "delivered (the exporter logged why).",
            file=sys.stderr,
        )
        return 1
    print(f"Exported {exporter.exported} log records to {base_url}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
