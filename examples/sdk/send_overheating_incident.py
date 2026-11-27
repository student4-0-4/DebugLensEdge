"""Send a short overheating story as events of one trace, to try correlation.

A cooling fan stalls (a warning that no example rule matches), the device
overheats (a finding of ``health.overheating``), and the application then
fails ten times (a finding of ``health.error-burst``). All events share one W3C
trace id. With the example rules loaded (``DEBUGLENS_API_RULES_DIR=examples/rules``),
a few seconds later both findings form one incident with two hypotheses:

1. the declared relation ``health.heat-causes-errors`` (overheating may cause
   application errors), and
2. the trace order: the stalled fan was the first warning in the trace.

Register the device on the API host first; the command prints its token once:

    uv run debuglens-api devices add gateway-01

Then run this example from the repository root with the token in
DEBUGLENS_TOKEN (and the API running):

    DEBUGLENS_TOKEN=<token> uv run python examples/sdk/send_overheating_incident.py          # POSIX
    $env:DEBUGLENS_TOKEN = '<token>'; uv run python examples/sdk/send_overheating_incident.py  # PS

Optional: DEBUGLENS_API_URL (default http://127.0.0.1:8000) and
DEBUGLENS_DEVICE_ID (default gateway-01, the registered device).
"""

import os
import secrets
import sys
from datetime import UTC, datetime, timedelta

from debuglens import (
    Correlation,
    Event,
    EventSender,
    HttpTransport,
    LogPayload,
    Severity,
    Source,
    TelemetryPayload,
)

ERRORS = 10  # the example rule health.error-burst needs ten errors within ten minutes


def main() -> int:
    """Send the events; report what the API did with them."""
    token = os.environ.get("DEBUGLENS_TOKEN", "")
    if not token:
        print(
            "Set DEBUGLENS_TOKEN to the token printed by "
            "'uv run debuglens-api devices add gateway-01'.",
            file=sys.stderr,
        )
        return 2
    base_url = os.environ.get("DEBUGLENS_API_URL", "http://127.0.0.1:8000")
    device_id = os.environ.get("DEBUGLENS_DEVICE_ID", "gateway-01")
    # One W3C trace id (32 lowercase hex digits) links the events of the story.
    trace = Correlation(trace_id=secrets.token_hex(16))
    start = datetime.now(UTC) - timedelta(minutes=5)

    events = [
        Event(
            name="fan.stalled",
            source=Source(device_id=device_id, component="cooling"),
            severity=Severity.WARNING,
            occurred_at=start,
            payload=LogPayload(message="Cooling fan stopped turning", logger="cooling"),
            correlation=trace,
        ),
        Event(
            name="sensor.temperature",
            source=Source(device_id=device_id, component="cooling"),
            severity=Severity.WARNING,
            occurred_at=start + timedelta(minutes=1),
            payload=TelemetryPayload(metric="temperature", value=91.5, unit="Cel"),
            correlation=trace,
        ),
    ]
    events.extend(
        Event(
            name="storage.write_failed",
            source=Source(device_id=device_id, component="recorder"),
            severity=Severity.ERROR,
            occurred_at=start + timedelta(minutes=2, seconds=10 * index),
            payload=LogPayload(message="Writing a recording failed", logger="recorder"),
            correlation=trace,
        )
        for index in range(ERRORS)
    )

    try:
        transport = HttpTransport(base_url, token)
    except ValueError as error:
        print(f"Cannot send events: {error}", file=sys.stderr)
        return 2
    sender = EventSender(transport)
    for event in events:
        sender.submit(event)

    report = sender.close()
    print(f"Delivered: {report.delivered}, not accepted: {len(report.dropped)}")
    print(f"Trace id: {trace.trace_id}")
    for result in report.dropped:
        print(f"  {result.event_id}: {result.status}")
        for issue in result.issues:
            print(f"    {issue.path} {issue.message}")
    if report.error is not None:
        print(f"Delivery failed, {report.remaining} events kept: {report.error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
