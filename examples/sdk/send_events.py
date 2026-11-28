"""Send events to a running DebugLens API with the SDK's EventSender.

Register the device on the API host first; the command prints its token once:

    uv run debuglens-api devices add greenhouse-node-07

Then run this example from the repository root with the token in
DEBUGLENS_TOKEN (and the API running, ``uv run debuglens-api``):

    DEBUGLENS_TOKEN=<token> uv run python examples/sdk/send_events.py          # POSIX shells
    $env:DEBUGLENS_TOKEN = '<token>'; uv run python examples/sdk/send_events.py  # PowerShell

Optional: DEBUGLENS_API_URL (default http://127.0.0.1:8000),
DEBUGLENS_DEVICE_ID (default greenhouse-node-07, the registered device), and
DEBUGLENS_BUFFER_FILE: a file in which events wait until they are delivered.
With it, events that cannot be delivered (for example while the API is not
running) are sent the next time the example runs (ADR-017).
"""

import os
import sys

from debuglens import (
    Event,
    EventSender,
    FileBuffer,
    FileBufferError,
    HttpTransport,
    LogPayload,
    Severity,
    Source,
    TelemetryPayload,
)


def main() -> int:
    """Send three readings and a log entry; report what the API did with them."""
    token = os.environ.get("DEBUGLENS_TOKEN", "")
    if not token:
        print(
            "Set DEBUGLENS_TOKEN to the token printed by "
            "'uv run debuglens-api devices add greenhouse-node-07'.",
            file=sys.stderr,
        )
        return 2
    base_url = os.environ.get("DEBUGLENS_API_URL", "http://127.0.0.1:8000")
    device_id = os.environ.get("DEBUGLENS_DEVICE_ID", "greenhouse-node-07")
    source = Source(device_id=device_id, component="sensor-reader")

    # Plain HTTP is accepted only for loopback addresses; use https:// for a
    # remote API. Redirects are never followed, so the token stays here.
    try:
        transport = HttpTransport(base_url, token)
    except ValueError as error:
        print(f"Cannot send events: {error}", file=sys.stderr)
        return 2
    # Without a buffer file, events wait in memory and are lost when the
    # process ends; with one, they wait in the file until they are delivered.
    buffer_file = os.environ.get("DEBUGLENS_BUFFER_FILE", "")
    try:
        buffer = FileBuffer(buffer_file) if buffer_file else None
    except FileBufferError as error:
        print(f"Cannot keep events in a file: {error}", file=sys.stderr)
        return 2
    sender = EventSender(transport, buffer=buffer)
    if sender.buffered:
        print(f"{sender.buffered} events from an earlier run are waiting in {buffer_file}")
    for value in (21.4, 21.7, 22.1):
        sender.submit(
            Event(
                name="sensor.temperature",
                source=source,
                payload=TelemetryPayload(metric="temperature", value=value, unit="Cel"),
            )
        )
    # The sender redacts events by default: the stored message reads
    # "... password=[REDACTED]".
    sender.submit(
        Event(
            name="app.config_reloaded",
            source=source,
            severity=Severity.NOTICE,
            payload=LogPayload(
                message="Reloaded the uplink configuration with password=example-only",
                logger="app.config",
            ),
        )
    )

    # close() makes a final delivery attempt (call flush() periodically or
    # start() a background thread in long-running programs).
    report = sender.close()
    print(f"Delivered: {report.delivered}, not accepted: {len(report.dropped)}")
    for result in report.dropped:
        print(f"  {result.event_id}: {result.status}")
        for issue in result.issues:
            print(f"    {issue.path} {issue.message}")
    if report.error is not None:
        kept = f"kept in {buffer_file} for the next run" if buffer_file else "lost on exit"
        print(f"Delivery failed, {report.remaining} events {kept}: {report.error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
