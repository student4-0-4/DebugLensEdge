"""Constructing events: defaults, derived kind, immutability, and validation."""

import pickle
from collections.abc import Callable
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import pytest

import debuglens
from debuglens import (
    Correlation,
    Event,
    EventKind,
    EventValidationError,
    ExceptionInfo,
    LogPayload,
    Payload,
    SdkInfo,
    SecurityCategory,
    SecurityOutcome,
    SecurityPayload,
    Severity,
    Source,
    TelemetryPayload,
)

SOURCE = Source(device_id="greenhouse-node-07", component="sensor-reader")
TELEMETRY = TelemetryPayload(metric="temperature", value=21.7, unit="Cel")


def make_event(**overrides: Any) -> Event:
    fields: dict[str, Any] = {"name": "sensor.temperature", "source": SOURCE, "payload": TELEMETRY}
    fields.update(overrides)
    return Event(**fields)


def issue_paths(build: Callable[[], object]) -> set[str]:
    with pytest.raises(EventValidationError) as excinfo:
        build()
    return {issue.path for issue in excinfo.value.issues}


def test_defaults_describe_a_fresh_event_from_this_sdk() -> None:
    before = datetime.now(UTC)
    event = make_event()
    after = datetime.now(UTC)

    assert event.kind is EventKind.TELEMETRY
    assert event.severity is Severity.INFO
    assert before <= event.occurred_at <= after
    assert event.occurred_at.utcoffset() == timedelta(0)
    assert event.observed_at is None
    assert dict(event.attributes) == {}
    assert event.correlation is None
    assert isinstance(event.event_id, UUID)
    assert event.event_id.version == 7
    assert SOURCE.sdk == SdkInfo(name="debuglens-python", version=debuglens.__version__)


@pytest.mark.parametrize(
    ("payload", "kind"),
    [
        (TELEMETRY, EventKind.TELEMETRY),
        (LogPayload(message="MQTT connection lost"), EventKind.LOG),
        (
            SecurityPayload(
                category=SecurityCategory.AUTHENTICATION,
                action="login",
                outcome=SecurityOutcome.FAILURE,
            ),
            EventKind.SECURITY,
        ),
    ],
)
def test_kind_follows_from_the_payload_type(payload: Payload, kind: EventKind) -> None:
    assert make_event(payload=payload).kind is kind


def test_enum_fields_accept_their_string_values() -> None:
    payload = SecurityPayload(
        category="authentication",  # type: ignore[arg-type]
        action="login",
        outcome="failure",  # type: ignore[arg-type]
    )
    event = make_event(payload=payload, severity="warning")

    assert event.severity is Severity.WARNING
    assert payload.category is SecurityCategory.AUTHENTICATION
    assert payload.outcome is SecurityOutcome.FAILURE


def test_events_are_immutable() -> None:
    event = make_event(attributes={"zone": "north"})

    with pytest.raises(FrozenInstanceError):
        event.name = "sensor.humidity"  # type: ignore[misc]
    with pytest.raises(TypeError):
        event.attributes["zone"] = "south"  # type: ignore[index]


def test_attributes_are_copied_on_construction() -> None:
    attributes: dict[str, debuglens.AttributeValue] = {"zone": "north"}
    event = make_event(attributes=attributes)

    attributes["zone"] = "south"

    assert event.attributes["zone"] == "north"


def test_sdk_provenance_can_be_omitted() -> None:
    assert Source(device_id="gateway-01", sdk=None).sdk is None


@pytest.mark.parametrize(
    ("overrides", "path"),
    [
        ({"name": "Sensor.Temperature"}, "/name"),
        ({"name": "sensor..temperature"}, "/name"),
        ({"name": ""}, "/name"),
        ({"name": "s" * 129}, "/name"),
        ({"severity": "fatal"}, "/severity"),
        ({"occurred_at": datetime(2026, 1, 1)}, "/occurred_at"),  # noqa: DTZ001 - naive on purpose
        (
            {"occurred_at": datetime(2026, 1, 1, tzinfo=timezone(timedelta(seconds=30)))},
            "/occurred_at",
        ),
        ({"observed_at": "2026-01-01T00:00:00Z"}, "/observed_at"),
        ({"attributes": {f"key_{index}": index for index in range(65)}}, "/attributes"),
        ({"attributes": {"Zone": "north"}}, "/attributes/Zone"),
        ({"attributes": {"zone": {"name": "north"}}}, "/attributes/zone"),
        ({"attributes": {"zone": None}}, "/attributes/zone"),
        ({"attributes": {"ratio": float("nan")}}, "/attributes/ratio"),
        ({"attributes": {"ratio": float("inf")}}, "/attributes/ratio"),
        ({"attributes": {"note": "a\x00b"}}, "/attributes/note"),
        ({"attributes": {"note": "x" * 1025}}, "/attributes/note"),
        ({"source": {"device_id": "greenhouse-node-07"}}, "/source"),
        ({"payload": {"metric": "temperature", "value": 1}}, "/payload"),
        ({"correlation": {"trace_id": "4bf92f3577b34da6a3ce929d0e0e4736"}}, "/correlation"),
        ({"event_id": "0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11"}, "/event_id"),
    ],
)
def test_invalid_event_fields_are_rejected(overrides: dict[str, Any], path: str) -> None:
    assert path in issue_paths(lambda: make_event(**overrides))


@pytest.mark.parametrize(
    ("build", "path"),
    [
        (lambda: Source(device_id=""), "/device_id"),
        (lambda: Source(device_id="has space"), "/device_id"),
        (lambda: Source(device_id="-leading-dash"), "/device_id"),
        (lambda: Source(device_id="node-1", component="bad component"), "/component"),
        (lambda: SdkInfo(name="debuglens-python", version=""), "/version"),
        (lambda: TelemetryPayload(metric="temperature", value=True), "/value"),
        (lambda: TelemetryPayload(metric="temperature", value="21.5"), "/value"),  # type: ignore[arg-type]
        (lambda: TelemetryPayload(metric="temperature", value=float("nan")), "/value"),
        (lambda: TelemetryPayload(metric="Temperature", value=1), "/metric"),
        (lambda: TelemetryPayload(metric="temperature", value=1, unit=""), "/unit"),
        (lambda: TelemetryPayload(metric="temperature", value=1, unit="u" * 33), "/unit"),
        (lambda: LogPayload(message=""), "/message"),
        (lambda: LogPayload(message="m" * 8193), "/message"),
        (lambda: LogPayload(message="null\x00byte"), "/message"),
        (lambda: LogPayload(message="lone \ud800 surrogate"), "/message"),
        (lambda: LogPayload(message="ok", logger="bad logger"), "/logger"),
        (lambda: ExceptionInfo(type=""), "/type"),
        (lambda: ExceptionInfo(type="E", stacktrace="s" * 16385), "/stacktrace"),
        (
            lambda: SecurityPayload(category="bogus", action="login", outcome="failure"),  # type: ignore[arg-type]
            "/category",
        ),
        (
            lambda: SecurityPayload(
                category=SecurityCategory.NETWORK, action="Login", outcome=SecurityOutcome.UNKNOWN
            ),
            "/action",
        ),
        (
            lambda: SecurityPayload(
                category=SecurityCategory.NETWORK,
                action="connect",
                outcome=SecurityOutcome.FAILURE,
                actor="user name",
            ),
            "/actor",
        ),
        (Correlation, ""),
        (lambda: Correlation(trace_id="0" * 32), "/trace_id"),
        (lambda: Correlation(trace_id="4BF92F3577B34DA6A3CE929D0E0E4736"), "/trace_id"),
        (lambda: Correlation(span_id="00f067aa0ba902"), "/span_id"),
        (lambda: Correlation(span_id="0" * 16), "/span_id"),
    ],
)
def test_invalid_parts_are_rejected(build: Callable[[], object], path: str) -> None:
    assert path in issue_paths(build)


def test_every_problem_is_reported_together() -> None:
    paths = issue_paths(
        lambda: make_event(name="Bad Name", severity="fatal", attributes={"Bad": 1})
    )

    assert paths == {"/name", "/severity", "/attributes/Bad"}


def test_issue_messages_never_repeat_the_offending_value() -> None:
    canary = "Canary-Value-42"

    with pytest.raises(EventValidationError) as excinfo:
        make_event(name=canary, attributes={"note": canary + "\x00"})

    assert canary not in str(excinfo.value)
    assert all(canary not in issue.message for issue in excinfo.value.issues)


def test_events_over_the_size_limit_are_rejected() -> None:
    attributes = {f"key_{index:02}": "x" * 1024 for index in range(64)}

    with pytest.raises(EventValidationError, match="the limit is 65536 bytes"):
        make_event(attributes=attributes)


def test_validation_errors_survive_pickling() -> None:
    with pytest.raises(EventValidationError) as excinfo:
        make_event(name="Bad")

    restored = pickle.loads(pickle.dumps(excinfo.value))  # noqa: S301 - trusted, created above
    assert restored.issues == excinfo.value.issues


def test_exception_info_describes_a_caught_exception() -> None:
    try:
        raise TimeoutError("sensor did not answer")  # noqa: TRY301
    except TimeoutError as error:
        info = ExceptionInfo.from_exception(error)

    assert info.type == "TimeoutError"
    assert info.message == "sensor did not answer"
    assert info.stacktrace is not None
    assert "TimeoutError: sensor did not answer" in info.stacktrace


def test_exception_info_respects_the_contract_limits() -> None:
    class SensorError(Exception):
        pass

    info = ExceptionInfo.from_exception(SensorError("\x00" + "x" * 5000), include_stacktrace=False)

    assert info.type.endswith("SensorError")
    assert info.message is not None
    assert len(info.message) == 2048
    assert info.message.startswith("�")  # NUL replaced, not dropped
    assert info.stacktrace is None
