"""Serializing events to JSON and parsing untrusted JSON back into events."""

import json
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import pytest

from debuglens import (
    MAX_EVENT_BYTES,
    Correlation,
    Event,
    EventValidationError,
    ExceptionInfo,
    LogPayload,
    Severity,
    Source,
    TelemetryPayload,
    decode_batch,
)
from debuglens._events import MAX_JSON_DEPTH, is_nested_too_deeply

EVENT_ID = UUID("0193f0c2-7d10-7c3e-8a55-6b7c8d9e0f12")
OCCURRED_AT = datetime(2026, 11, 24, 10, 16, 2, 4000, tzinfo=timezone(timedelta(hours=1)))


def full_event() -> Event:
    return Event(
        name="app.mqtt.connection_lost",
        source=Source(device_id="greenhouse-node-07", component="telemetry-uplink"),
        payload=LogPayload(
            message="MQTT connection lost; reconnecting in 5 s",
            logger="app.mqtt",
            exception=ExceptionInfo(type="ConnectionResetError", message="peer reset"),
        ),
        severity=Severity.WARNING,
        occurred_at=OCCURRED_AT,
        observed_at=datetime(2026, 11, 24, 9, 16, 2, 9000, tzinfo=UTC),
        attributes={"broker.port": 8883, "retry.attempt": 3, "tls": True, "site": "Zürich"},
        correlation=Correlation(
            trace_id="4bf92f3577b34da6a3ce929d0e0e4736", span_id="00f067aa0ba902b7"
        ),
        event_id=EVENT_ID,
    )


def minimal_document() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "event_id": "0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11",
        "kind": "telemetry",
        "name": "sensor.temperature",
        "occurred_at": "2026-11-24T10:15:30.120Z",
        "severity": "info",
        "source": {"device_id": "greenhouse-node-07"},
        "payload": {"metric": "temperature", "value": 21.7, "unit": "Cel"},
    }


def issue_paths_for(document: object) -> set[str]:
    with pytest.raises(EventValidationError) as excinfo:
        Event.from_dict(document)
    return {issue.path for issue in excinfo.value.issues}


def test_members_follow_the_contract_order() -> None:
    assert list(full_event().to_dict()) == [
        "schema_version",
        "event_id",
        "kind",
        "name",
        "occurred_at",
        "observed_at",
        "severity",
        "source",
        "attributes",
        "correlation",
        "payload",
    ]


def test_unset_optional_members_are_omitted() -> None:
    event = Event(
        name="sensor.temperature",
        source=Source(device_id="node-1", sdk=None),
        payload=TelemetryPayload(metric="temperature", value=20),
    )

    data = event.to_dict()

    assert set(data) == {
        "schema_version",
        "event_id",
        "kind",
        "name",
        "occurred_at",
        "severity",
        "source",
        "payload",
    }
    assert data["source"] == {"device_id": "node-1"}
    assert data["payload"] == {"metric": "temperature", "value": 20}


def test_json_is_compact_utf8_text() -> None:
    event = full_event()

    text = event.to_json()

    assert text == json.dumps(event.to_dict(), ensure_ascii=False, separators=(",", ":"))
    assert "Zürich" in text
    assert '"occurred_at":"2026-11-24T10:16:02.004+01:00"' in text
    assert '"observed_at":"2026-11-24T09:16:02.009Z"' in text


def test_events_round_trip_through_json() -> None:
    event = full_event()

    parsed = Event.from_json(event.to_json())

    assert parsed == event
    assert parsed.occurred_at.utcoffset() == timedelta(hours=1)


def test_documents_round_trip_unchanged() -> None:
    document = minimal_document()

    assert Event.from_dict(document).to_dict() == document


def test_bytes_and_text_input_are_both_accepted() -> None:
    text = json.dumps(minimal_document())

    assert Event.from_json(text) == Event.from_json(text.encode("utf-8"))


def test_nanosecond_timestamps_are_truncated_to_microseconds() -> None:
    document = minimal_document() | {"occurred_at": "2026-11-24T10:15:30.123456789Z"}

    event = Event.from_dict(document)

    assert event.to_dict()["occurred_at"] == "2026-11-24T10:15:30.123456Z"


def test_every_problem_in_a_document_is_reported_with_its_location() -> None:
    document = minimal_document()
    document["name"] = "Sensor Temperature"
    document["source"] = {"component": "sensor-reader"}
    document["payload"] = {"metric": "temperature", "value": "21.7"}
    document["attributes"] = {"zone": None}

    assert issue_paths_for(document) == {
        "/name",
        "/source/device_id",
        "/payload/value",
        "/attributes/zone",
    }


@pytest.mark.parametrize(
    ("changes", "path"),
    [
        ({"schema_version": "1.1"}, "/schema_version"),
        ({"event_id": "0193F0C2-6C4E-7A1B-9B2F-2D4C6E8F0A11"}, "/event_id"),
        ({"event_id": "not-a-uuid"}, "/event_id"),
        ({"kind": "metric"}, "/kind"),
        ({"occurred_at": "2026-02-30T00:00:00Z"}, "/occurred_at"),
        ({"occurred_at": "2026-11-24T10:15:30"}, "/occurred_at"),
        ({"observed_at": None}, "/observed_at"),
        ({"severity": "fatal"}, "/severity"),
        ({"command": "reboot"}, "/command"),
        ({"source": {"device_id": "node-1", "ip": "10.0.0.1"}}, "/source/ip"),
        ({"source": "node-1"}, "/source"),
        ({"payload": {"metric": "temperature", "value": True}}, "/payload/value"),
        ({"payload": {"metric": "temperature", "value": 1, "extra": 1}}, "/payload/extra"),
        ({"payload": {"message": "a log payload on a telemetry event"}}, "/payload/metric"),
        ({"correlation": {}}, "/correlation"),
        ({"correlation": {"trace_id": "0" * 32}}, "/correlation/trace_id"),
        ({"attributes": {"zone": ["north"]}}, "/attributes/zone"),
        ({"attributes": []}, "/attributes"),
    ],
)
def test_invalid_documents_are_rejected(changes: dict[str, Any], path: str) -> None:
    assert path in issue_paths_for(minimal_document() | changes)


@pytest.mark.parametrize(
    "missing", ["event_id", "kind", "name", "occurred_at", "source", "payload"]
)
def test_required_members_are_reported_by_name(missing: str) -> None:
    document = minimal_document()
    del document[missing]

    assert f"/{missing}" in issue_paths_for(document)


@pytest.mark.parametrize("document", [[], "event", 42, None])
def test_non_object_documents_are_rejected(document: object) -> None:
    assert issue_paths_for(document) == {""}


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("not json", "is not valid JSON"),
        ('{"name": "a", "name": "b"}', "duplicate member names"),
        ('{"value": NaN}', "NaN and Infinity"),
        ('{"value": -Infinity}', "NaN and Infinity"),
        ("[" * 30_000 + "]" * 30_000, "nested too deeply"),
        ("﻿{}", "is not valid JSON"),
        ('{"value": 1' + "0" * 5_000 + "}", "is not valid JSON"),
        ("x" * (MAX_EVENT_BYTES + 1), f"must not exceed {MAX_EVENT_BYTES} bytes"),
        (b"\xff\xfe{}", "must be UTF-8 encoded"),
    ],
)
def test_hostile_input_is_rejected_before_validation(raw: str | bytes, message: str) -> None:
    with pytest.raises(EventValidationError, match=message):
        Event.from_json(raw)


def test_nesting_is_limited_the_same_on_every_python_version() -> None:
    # Python 3.14 parses documents nested far deeper than 3.13 can; the limit
    # is checked before parsing, so the outcome does not depend on the version.
    at_limit = "[" * MAX_JSON_DEPTH + "]" * MAX_JSON_DEPTH
    beyond = "[" * (MAX_JSON_DEPTH + 1) + "]" * (MAX_JSON_DEPTH + 1)

    with pytest.raises(EventValidationError) as at_limit_error:
        Event.from_json(at_limit)
    with pytest.raises(EventValidationError, match="nested too deeply"):
        Event.from_json(beyond)
    with pytest.raises(EventValidationError, match="nested too deeply"):
        decode_batch('{"events": ' + beyond + "}")

    assert "nested too deeply" not in str(at_limit_error.value)  # parsed, then not an event


def test_brackets_in_strings_do_not_count_as_nesting() -> None:
    event = Event(
        name="app.message",
        source=Source(device_id="node-1"),
        payload=LogPayload(message="[" * 1_000 + "{" * 1_000),
    )

    assert Event.from_json(event.to_json()) == event
    # The object and nine arrays: ten levels, whatever the string holds.
    assert not is_nested_too_deeply('{"a": "\\"[[[[", "b": ' + "[" * 9 + "]" * 9 + "}", 10)
    assert is_nested_too_deeply('{"a": "\\"[[[[", "b": ' + "[" * 10 + "]" * 10 + "}", 10)
    assert is_nested_too_deeply('"unterminated ' + "[" * 11, 10)  # not JSON anyway
