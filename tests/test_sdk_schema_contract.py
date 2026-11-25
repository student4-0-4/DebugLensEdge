"""The SDK and the JSON Schema define the same contract (event v1.0).

``schemas/event-v1.schema.json`` is normative; the SDK is its reference
implementation. These tests fail as soon as the two drift apart: limits,
enumerations, the example events, documents produced by the SDK, and a corpus
of invalid documents that both must reject.
"""

import copy
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from debuglens import (
    MAX_EVENT_BYTES,
    SCHEMA_VERSION,
    Correlation,
    Event,
    EventKind,
    EventValidationError,
    ExceptionInfo,
    LogPayload,
    SdkInfo,
    SecurityCategory,
    SecurityOutcome,
    SecurityPayload,
    Severity,
    Source,
    TelemetryPayload,
)
from debuglens import _limits as limits

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
SCHEMA: dict[str, Any] = json.loads(
    (REPOSITORY_ROOT / "schemas" / "event-v1.schema.json").read_text(encoding="utf-8")
)
VALIDATOR = Draft202012Validator(SCHEMA, format_checker=FormatChecker())
EXAMPLE_PATHS = sorted((REPOSITORY_ROOT / "examples" / "events" / "v1").glob("*.json"))


def resolve(pointer: str) -> Any:
    node: Any = SCHEMA
    for token in pointer.split("/")[1:]:
        node = node[token.replace("~1", "/").replace("~0", "~")]
    return node


def schema_accepts(document: object) -> bool:
    return VALIDATOR.is_valid(document)


def sdk_accepts(document: object) -> bool:
    try:
        Event.from_dict(document)
    except EventValidationError:
        return False
    return True


def load(path: Path) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return document


# ---------------------------------------------------------------------------
# Limits and enumerations
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pointer", "keyword", "expected"),
    [
        ("/properties/schema_version", "const", SCHEMA_VERSION),
        ("/$defs/dottedName", "maxLength", limits.MAX_NAME_LENGTH),
        ("/$defs/identifier", "maxLength", limits.MAX_IDENTIFIER_LENGTH),
        ("/$defs/timestamp", "maxLength", limits.MAX_TIMESTAMP_LENGTH),
        (
            "/$defs/source/properties/sdk/properties/version",
            "maxLength",
            limits.MAX_SDK_VERSION_LENGTH,
        ),
        ("/$defs/attributes", "maxProperties", limits.MAX_ATTRIBUTES),
        (
            "/$defs/attributes/additionalProperties",
            "maxLength",
            limits.MAX_ATTRIBUTE_STRING_LENGTH,
        ),
        ("/$defs/telemetryPayload/properties/unit", "maxLength", limits.MAX_UNIT_LENGTH),
        ("/$defs/logPayload/properties/message", "maxLength", limits.MAX_MESSAGE_LENGTH),
        (
            "/$defs/logPayload/properties/exception/properties/type",
            "maxLength",
            limits.MAX_EXCEPTION_TYPE_LENGTH,
        ),
        (
            "/$defs/logPayload/properties/exception/properties/message",
            "maxLength",
            limits.MAX_EXCEPTION_MESSAGE_LENGTH,
        ),
        (
            "/$defs/logPayload/properties/exception/properties/stacktrace",
            "maxLength",
            limits.MAX_STACKTRACE_LENGTH,
        ),
        ("/$defs/correlation/properties/trace_id/not", "const", limits.INVALID_TRACE_ID),
        ("/$defs/correlation/properties/span_id/not", "const", limits.INVALID_SPAN_ID),
    ],
)
def test_sdk_limits_match_the_schema(pointer: str, keyword: str, expected: object) -> None:
    assert resolve(pointer)[keyword] == expected


@pytest.mark.parametrize(
    ("pointer", "enum_type"),
    [
        ("/properties/kind", EventKind),
        ("/properties/severity", Severity),
        ("/$defs/securityPayload/properties/category", SecurityCategory),
        ("/$defs/securityPayload/properties/outcome", SecurityOutcome),
    ],
)
def test_sdk_enumerations_match_the_schema(pointer: str, enum_type: type[Any]) -> None:
    assert [member.value for member in enum_type] == resolve(pointer)["enum"]


@pytest.mark.parametrize(
    ("pointer", "samples"),
    [
        (
            "/$defs/dottedName",
            ["a", "sensor.temperature", "a_1.b_2", "A", "1a", "a..b", "a.", "a-b", "a b", "é"],
        ),
        (
            "/$defs/identifier",
            ["node-7", "a.b_c:d@e/f-g", "7", "-a", "a b", "a\tb", "a#b", "", "ü"],
        ),
        (
            "/$defs/timestamp",
            [
                "2026-11-24T10:15:30Z",
                "2026-11-24T10:15:30.123456789+01:00",
                "2026-11-24T24:00:00Z",
                "2026-11-24T10:60:00Z",
                "2026-11-24T10:15:30+24:00",
                "2026-11-24T10:15:30",
                "٢٠٢٦-11-24T10:15:30Z",
            ],
        ),
        (
            "/$defs/uuid",
            ["0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11", "0193F0C2-6C4E-7A1B-9B2F-2D4C6E8F0A11"],
        ),
    ],
)
def test_sdk_patterns_behave_like_the_schema_patterns(pointer: str, samples: list[str]) -> None:
    sdk_patterns = {
        "/$defs/dottedName": limits.DOTTED_NAME,
        "/$defs/identifier": limits.IDENTIFIER,
        "/$defs/timestamp": limits.TIMESTAMP,
        "/$defs/uuid": limits.UUID_TEXT,
    }
    schema_validator = Draft202012Validator(
        {"type": "string", "pattern": resolve(pointer)["pattern"]}
    )

    for sample in samples:
        sdk_match = sdk_patterns[pointer].fullmatch(sample) is not None
        assert schema_validator.is_valid(sample) is sdk_match, sample


# ---------------------------------------------------------------------------
# Valid documents
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", EXAMPLE_PATHS, ids=lambda path: path.name)
def test_example_events_round_trip_through_the_sdk(path: Path) -> None:
    document = load(path)

    event = Event.from_dict(document)

    assert event.to_dict() == document
    assert Event.from_json(path.read_bytes()) == event


def _sdk_corpus() -> list[Event]:
    source = Source(device_id="n" * 128, component="c" * 128, sdk=SdkInfo.current())
    plus_two = timezone(timedelta(hours=2))
    return [
        Event(
            name="sensor.temperature",
            source=Source(device_id="node-1", sdk=None),
            payload=TelemetryPayload(metric="temperature", value=-40),
        ),
        Event(
            name="s" * 128,
            source=source,
            payload=TelemetryPayload(metric="m" * 128, value=1.5e-9, unit="u" * 32),
            severity=Severity.DEBUG,
            occurred_at=datetime(2026, 1, 1, 0, 0, 0, 1, tzinfo=plus_two),
            observed_at=datetime(2026, 1, 1, 0, 0, 1, tzinfo=UTC),
            attributes={f"attr_{index:02}": "v" * 1024 for index in range(50)},
            correlation=Correlation(trace_id="f" * 32, span_id="1" * 16),
        ),
        Event(
            name="app.crash",
            source=source,
            payload=LogPayload(
                message="ü" * 8192,
                logger="app.main",
                exception=ExceptionInfo(type="t" * 256, message="", stacktrace="s" * 16384),
            ),
            severity=Severity.CRITICAL,
            attributes={"flag": False, "count": 0, "ratio": 0.25, "emoji": "\U0001f525"},
            correlation=Correlation(parent_event_id=UUID("0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11")),
        ),
        Event(
            name="auth.login_failed",
            source=source,
            payload=SecurityPayload(
                category=SecurityCategory.AUTHENTICATION,
                action="login",
                outcome=SecurityOutcome.FAILURE,
                actor="principal:7f3a9c",
                target="ssh",
            ),
            severity=Severity.WARNING,
        ),
        *(
            Event(
                name="security.observation",
                source=source,
                payload=SecurityPayload(category=category, action="observe", outcome=outcome),
            )
            for category in SecurityCategory
            for outcome in SecurityOutcome
        ),
    ]


@pytest.mark.parametrize(
    "event", _sdk_corpus(), ids=lambda event: f"{event.kind}-{event.name[:20]}"
)
def test_events_built_with_the_sdk_conform_to_the_schema(event: Event) -> None:
    document = event.to_dict()

    errors = [error.message for error in VALIDATOR.iter_errors(document)]

    assert errors == []
    assert json.loads(event.to_json()) == document
    assert len(event.to_json().encode("utf-8")) <= MAX_EVENT_BYTES


VALID_EDGE_CASES: dict[str, Callable[[dict[str, Any]], None]] = {
    "64 attributes": lambda d: d.update(attributes={f"a{index}": index for index in range(64)}),
    "UTC written as +00:00": lambda d: d.update(occurred_at="2026-11-24T10:15:30+00:00"),
    "nine fraction digits": lambda d: d.update(occurred_at="2026-11-24T10:15:30.123456789Z"),
    "empty exception message": lambda d: d.update(
        kind="log", payload={"message": "m", "exception": {"type": "E", "message": ""}}
    ),
    "correlation with parent only": lambda d: d.update(
        correlation={"parent_event_id": "0193f0c2-7d10-7c3e-8a55-6b7c8d9e0f12"}
    ),
    "integer and negative values": lambda d: d.update(
        payload={"metric": "rssi", "value": -71, "unit": "dB"}
    ),
}


@pytest.mark.parametrize("change", VALID_EDGE_CASES.values(), ids=VALID_EDGE_CASES.keys())
def test_both_accept_valid_edge_cases(change: Callable[[dict[str, Any]], None]) -> None:
    document = _telemetry()
    change(document)

    assert schema_accepts(document)
    assert sdk_accepts(document)


# ---------------------------------------------------------------------------
# Invalid documents
# ---------------------------------------------------------------------------


def _telemetry() -> dict[str, Any]:
    return load(REPOSITORY_ROOT / "examples" / "events" / "v1" / "telemetry-temperature.json")


INVALID: dict[str, Callable[[dict[str, Any]], None]] = {
    "missing name": lambda d: d.pop("name"),
    "missing payload": lambda d: d.pop("payload"),
    "unknown top-level member": lambda d: d.update(command="reboot"),
    "unknown source member": lambda d: d["source"].update(ip="10.0.0.1"),
    "unknown payload member": lambda d: d["payload"].update(extra=1),
    "schema version 1.1": lambda d: d.update(schema_version="1.1"),
    "uppercase event id": lambda d: d.update(event_id=d["event_id"].upper()),
    "unknown kind": lambda d: d.update(kind="metric"),
    "kind and payload disagree": lambda d: d.update(kind="log"),
    "uppercase name": lambda d: d.update(name="Sensor.Temperature"),
    "name too long": lambda d: d.update(name="s" * 129),
    "timestamp without offset": lambda d: d.update(occurred_at="2026-11-24T10:15:30"),
    "leap second": lambda d: d.update(occurred_at="2026-12-31T23:59:60Z"),
    "hour 24": lambda d: d.update(occurred_at="2026-11-24T24:00:00Z"),
    "unknown severity": lambda d: d.update(severity="fatal"),
    "device id with space": lambda d: d["source"].update(device_id="node 7"),
    "sdk without version": lambda d: d["source"]["sdk"].pop("version"),
    "null attribute": lambda d: d["attributes"].update(zone=None),
    "nested attribute": lambda d: d["attributes"].update(zone={"name": "north"}),
    "attribute name with capital": lambda d: d["attributes"].update(Zone="north"),
    "65 attributes": lambda d: d.update(attributes={f"a{index}": index for index in range(65)}),
    "attribute string too long": lambda d: d["attributes"].update(zone="z" * 1025),
    "NUL in attribute": lambda d: d["attributes"].update(zone="a\x00b"),
    "boolean telemetry value": lambda d: d["payload"].update(value=True),
    "string telemetry value": lambda d: d["payload"].update(value="21.7"),
    "empty unit": lambda d: d["payload"].update(unit=""),
    "empty correlation": lambda d: d.update(correlation={}),
    "all-zero trace id": lambda d: d.update(correlation={"trace_id": "0" * 32}),
    "all-zero span id": lambda d: d.update(correlation={"span_id": "0" * 16}),
    "short span id": lambda d: d.update(correlation={"span_id": "00f067aa"}),
    "empty log message": lambda d: d.update(kind="log", payload={"message": ""}),
    "NUL in log message": lambda d: d.update(kind="log", payload={"message": "a\x00b"}),
    "log message too long": lambda d: d.update(kind="log", payload={"message": "m" * 8193}),
    "unknown security category": lambda d: d.update(
        kind="security", payload={"category": "physical", "action": "open", "outcome": "success"}
    ),
    "unknown security outcome": lambda d: d.update(
        kind="security", payload={"category": "network", "action": "connect", "outcome": "maybe"}
    ),
    "actor with space": lambda d: d.update(
        kind="security",
        payload={"category": "network", "action": "connect", "outcome": "success", "actor": "a b"},
    ),
}


@pytest.mark.parametrize("change", INVALID.values(), ids=INVALID.keys())
def test_both_reject_invalid_documents(change: Callable[[dict[str, Any]], None]) -> None:
    document = copy.deepcopy(_telemetry())
    change(document)

    assert not schema_accepts(document)
    assert not sdk_accepts(document)


# ---------------------------------------------------------------------------
# Normative rules that JSON Schema cannot express (enforced by the SDK)
# ---------------------------------------------------------------------------


def test_calendar_validity_goes_beyond_the_timestamp_pattern() -> None:
    document = _telemetry()
    document["occurred_at"] = "2026-02-30T00:00:00Z"

    assert resolve("/$defs/timestamp")["format"] == "date-time"
    assert not sdk_accepts(document)


@pytest.mark.parametrize(
    ("raw", "rule"),
    [
        ('{"name": "a", "name": "b"}', "duplicate member names"),
        ('{"value": NaN}', "NaN and Infinity"),
        ("x" * (MAX_EVENT_BYTES + 1), f"must not exceed {MAX_EVENT_BYTES} bytes"),
    ],
)
def test_rules_outside_json_schema_are_enforced(raw: str, rule: str) -> None:
    with pytest.raises(EventValidationError, match=rule):
        Event.from_json(raw)
