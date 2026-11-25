"""Build, validate, serialize, parse, and redact events with the DebugLens SDK.

Run from the repository root (no network access, nothing is sent anywhere):

    uv run python examples/sdk/create_events.py
"""

import json

from debuglens import (
    Correlation,
    Event,
    EventValidationError,
    ExceptionInfo,
    LogPayload,
    Redactor,
    SecurityCategory,
    SecurityOutcome,
    SecurityPayload,
    Severity,
    Source,
    TelemetryPayload,
)

source = Source(device_id="greenhouse-node-07", component="sensor-reader")

# 1. A telemetry measurement.
temperature = Event(
    name="sensor.temperature",
    source=source,
    payload=TelemetryPayload(metric="temperature", value=21.7, unit="Cel"),
    attributes={"zone": "north", "firmware.version": "1.4.2"},
)
print("Telemetry event:")
print(json.dumps(temperature.to_dict(), indent=2))


def read_sensor() -> float:
    """Stand-in for hardware access that fails."""
    raise TimeoutError("sensor did not answer within 2 s")


# 2. A log entry describing a failure, linked to the measurement.
try:
    read_sensor()
except TimeoutError as error:
    failure = Event(
        name="sensor.read_failed",
        source=source,
        severity=Severity.ERROR,
        payload=LogPayload(
            message="Reading failed; retrying with password=hunter2 on the bus",
            logger="app.sensors",
            exception=ExceptionInfo.from_exception(error, include_stacktrace=False),
        ),
        correlation=Correlation(parent_event_id=temperature.event_id),
    )
else:
    raise SystemExit("The stand-in sensor was expected to fail.")

# 3. A security observation.
login = Event(
    name="auth.login_failed",
    source=Source(device_id="gateway-01", component="sshd"),
    severity=Severity.WARNING,
    payload=SecurityPayload(
        category=SecurityCategory.AUTHENTICATION,
        action="login",
        outcome=SecurityOutcome.FAILURE,
        actor="principal:7f3a9c",
        target="ssh",
    ),
)
print(f"\nSecurity event kind: {login.kind}, id: {login.event_id}")

# 4. Redact secrets before an event leaves the process.
redacted = Redactor().redact(failure)
if isinstance(redacted.payload, LogPayload):
    print(f"\nRedacted log message: {redacted.payload.message}")

# 5. Parse untrusted JSON; every problem is reported with its location.
untrusted = '{"schema_version": "1.0", "kind": "log", "name": "Bad Name", "payload": {}}'
try:
    Event.from_json(untrusted)
except EventValidationError as error:
    print("\nRejected untrusted event:")
    for issue in error.issues:
        print(f"  {issue.path or '/'}: {issue.message}")

# 6. Round trip: what the SDK writes, it reads back unchanged.
if Event.from_json(temperature.to_json()) != temperature:
    raise SystemExit("The JSON round trip changed the event.")
print("\nRound trip through JSON: OK")
