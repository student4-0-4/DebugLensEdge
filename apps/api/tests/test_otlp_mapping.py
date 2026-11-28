"""OTLP log records as DebugLens log events (ADR-018)."""

import hashlib
import json
import uuid
from datetime import UTC, datetime

import pytest
from otlp_testing import SPAN_ID, TRACE_ID, log_record, logs_request, protobuf_body

from debuglens import REDACTED, Event, EventKind, Severity
from debuglens_api.otlp import protobuf
from debuglens_api.otlp.mapping import (
    DEFAULT_EVENT_NAME,
    DROPPED_ATTRIBUTES,
    EMPTY_BODY,
    MAX_ATTRIBUTE_STRING_LENGTH,
    MAX_ATTRIBUTES,
    MAX_MESSAGE_LENGTH,
    RejectedRecord,
    derive_event_id,
    map_request,
    severity_of,
    summarize_rejections,
)
from debuglens_api.otlp.model import (
    AnyValue,
    ArrayValue,
    KeyValue,
    KeyValueList,
    LogRecord,
    LogsRequest,
    ResourceLogs,
    ScopeLogs,
)

DEVICE = "greenhouse-node-07"
RECEIVED = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
DIGEST = hashlib.sha256(b"request").digest()


def _request(
    *records: LogRecord,
    resource: tuple[KeyValue, ...] = (),
    scope_name: str = "",
    scope_version: str = "",
    scope_attributes: tuple[KeyValue, ...] = (),
) -> LogsRequest:
    return LogsRequest(
        resource_logs=(
            ResourceLogs(
                attributes=resource,
                scope_logs=(
                    ScopeLogs(
                        scope_name=scope_name,
                        scope_version=scope_version,
                        scope_attributes=scope_attributes,
                        log_records=records,
                    ),
                ),
            ),
        )
    )


def _map(request: LogsRequest) -> list[Event | RejectedRecord]:
    return map_request(request, device_id=DEVICE, request_digest=DIGEST, received_at=RECEIVED)


def _event(
    record: LogRecord,
    *,
    resource: tuple[KeyValue, ...] = (),
    scope_name: str = "",
    scope_version: str = "",
    scope_attributes: tuple[KeyValue, ...] = (),
) -> Event:
    request = _request(
        record,
        resource=resource,
        scope_name=scope_name,
        scope_version=scope_version,
        scope_attributes=scope_attributes,
    )
    [mapped] = _map(request)
    assert isinstance(mapped, Event), mapped
    return mapped


def _attributes(**values: AnyValue) -> tuple[KeyValue, ...]:
    return tuple(KeyValue(key=key, value=value) for key, value in values.items())


def test_an_official_record_becomes_a_log_event() -> None:
    request = logs_request(
        log_record(
            event_name="app.mqtt.connection_lost",
            attributes={"broker.port": 8883, "exception.type": "TimeoutError"},
        ),
        resource={
            "service.name": "telemetry-uplink",
            "telemetry.sdk.name": "opentelemetry",
            "telemetry.sdk.language": "python",
            "telemetry.sdk.version": "1.45.2",
        },
        scope_name="app.mqtt",
    )
    body = protobuf_body(request)

    [event] = map_request(
        protobuf.decode_logs_request(body),
        device_id=DEVICE,
        request_digest=hashlib.sha256(body).digest(),
        received_at=RECEIVED,
    )

    assert isinstance(event, Event)
    document = event.to_dict()
    assert document["kind"] == EventKind.LOG
    assert document["name"] == "app.mqtt.connection_lost"
    assert document["severity"] == "warning"
    assert document["occurred_at"] == "2026-11-24T10:16:02.004123Z"
    assert document["observed_at"] == "2026-11-24T10:16:02.104123Z"
    assert document["source"] == {
        "device_id": DEVICE,
        "component": "telemetry-uplink",
        "sdk": {"name": "opentelemetry-python", "version": "1.45.2"},
    }
    assert document["correlation"] == {"trace_id": TRACE_ID, "span_id": SPAN_ID}
    assert document["payload"] == {
        "message": "MQTT connection lost; reconnecting in 5 s",
        "logger": "app.mqtt",
        "exception": {"type": "TimeoutError"},
    }
    assert document["attributes"] == {
        "otel.severity_number": 13,
        "otel.severity_text": "WARN",
        "broker.port": 8883,
        "service.name": "telemetry-uplink",
        "telemetry.sdk.name": "opentelemetry",
        "telemetry.sdk.language": "python",
        "telemetry.sdk.version": "1.45.2",
    }
    # The event is valid, so the API stores it like any other event.
    assert Event.from_json(event.to_json()) == event


@pytest.mark.parametrize(
    ("number", "text", "severity"),
    [
        (1, "", Severity.DEBUG),
        (5, "DEBUG", Severity.DEBUG),
        (8, "", Severity.DEBUG),
        (9, "INFO", Severity.INFO),
        (10, "", Severity.NOTICE),
        (12, "", Severity.NOTICE),
        (13, "WARNING", Severity.WARNING),
        (16, "", Severity.WARNING),
        (17, "ERROR", Severity.ERROR),
        (20, "", Severity.ERROR),
        (21, "FATAL", Severity.CRITICAL),
        (24, "", Severity.CRITICAL),
        # The number decides; the text counts only when the number is unspecified.
        (9, "error", Severity.INFO),
        (0, "Warning", Severity.WARNING),
        (0, " err ", Severity.ERROR),
        (0, "WARN2", Severity.WARNING),
        (0, "notice", Severity.NOTICE),
        (0, "emerg", Severity.CRITICAL),
        (0, "trace", Severity.DEBUG),
        (0, "verbose", Severity.INFO),
        (0, "", Severity.INFO),
        (25, "error", Severity.ERROR),
        (-1, "", Severity.INFO),
    ],
)
def test_severity_follows_the_number_then_the_text(
    number: int, text: str, severity: Severity
) -> None:
    assert severity_of(number, text) == severity


def test_times_are_kept_to_the_microsecond() -> None:
    event = _event(
        LogRecord(time_unix_nano=1_000_000_001_999, observed_time_unix_nano=2_000_000_000_000)
    )

    assert event.occurred_at == datetime(1970, 1, 1, 0, 16, 40, 1, tzinfo=UTC)
    assert event.observed_at == datetime(1970, 1, 1, 0, 33, 20, tzinfo=UTC)


def test_a_record_without_its_time_uses_the_observed_time_then_the_receipt() -> None:
    observed_only = _event(LogRecord(observed_time_unix_nano=1_795_515_362_000_000_000))
    no_time = _event(LogRecord())

    assert observed_only.occurred_at == datetime(2026, 11, 24, 10, 16, 2, tzinfo=UTC)
    assert observed_only.observed_at is None
    assert no_time.occurred_at == RECEIVED
    assert no_time.observed_at is None


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("plain text", "plain text"),
        (42, "42"),
        (-1.5, "-1.5"),
        (float("nan"), "NaN"),
        (True, "true"),
        (b"\x00\xff", "AP8="),
        (ArrayValue(values=("a", 1, None, float("inf"))), '["a",1,null,"Infinity"]'),
        (
            KeyValueList(values=(KeyValue(key="state", value="lost"), KeyValue(key="n", value=2))),
            '{"state":"lost","n":2}',
        ),
        ("ünïcode ✓", "ünïcode ✓"),
        (None, EMPTY_BODY),
        ("", EMPTY_BODY),
    ],
)
def test_the_body_becomes_the_message(body: AnyValue, message: str) -> None:
    payload = _event(LogRecord(body=body)).to_dict()["payload"]

    assert isinstance(payload, dict)
    assert payload["message"] == message


def test_text_is_cleaned_and_truncated_to_the_contract() -> None:
    lone_surrogate = chr(0xD800)
    event = _event(
        LogRecord(
            body="x" * (MAX_MESSAGE_LENGTH + 10),
            attributes=_attributes(nul="a\x00b", surrogate=f"c{lone_surrogate}d", long="y" * 5000),
        )
    )
    payload = event.to_dict()["payload"]

    assert isinstance(payload, dict)
    assert payload["message"] == "x" * MAX_MESSAGE_LENGTH
    replacement = chr(0xFFFD)
    assert event.attributes["nul"] == f"a{replacement}b"
    assert event.attributes["surrogate"] == f"c{replacement}d"
    assert event.attributes["long"] == "y" * MAX_ATTRIBUTE_STRING_LENGTH


def test_attribute_values_of_every_kind_are_kept() -> None:
    event = _event(
        LogRecord(
            attributes=_attributes(
                text="on",
                flag=False,
                count=-7,
                big=2**63 - 1,
                ratio=0.5,
                nan=float("nan"),
                blob=b"\x01",
                list=ArrayValue(values=(1, "two")),
                map=KeyValueList(values=(KeyValue(key="a", value=b"\x02"),)),
                empty=None,
            )
        )
    )

    assert dict(event.attributes) == {
        "text": "on",
        "flag": False,
        "count": -7,
        "big": 2**63 - 1,
        "ratio": 0.5,
        "nan": "NaN",
        "blob": "AQ==",
        "list": '[1,"two"]',
        "map": '{"a":"Ag=="}',
    }


def test_attribute_names_become_dotted_lowercase_names() -> None:
    event = _event(
        LogRecord(
            attributes=(
                KeyValue(key="HTTP.Request.Method", value="GET"),
                KeyValue(key="http.request.header.content-type", value="json"),
                KeyValue(key="http.request.method", value="POST"),  # same name: the first wins
                KeyValue(key="1st.attempt", value=1),  # cannot become a dotted name
                KeyValue(key="_private", value=2),
                KeyValue(key="", value=3),
                KeyValue(key="a" * 129, value=4),
            ),
            dropped_attributes_count=3,
        )
    )

    assert dict(event.attributes) == {
        "http.request.method": "GET",
        "http.request.header.content_type": "json",
        DROPPED_ATTRIBUTES: 7,  # 3 dropped by the sender, 4 here
    }


def test_record_attributes_win_over_scope_and_resource_attributes() -> None:
    event = _event(
        LogRecord(attributes=_attributes(zone="record")),
        scope_attributes=_attributes(zone="scope", origin="scope"),
        resource=_attributes(zone="resource", origin="resource", site="resource"),
    )

    assert dict(event.attributes) == {"zone": "record", "origin": "scope", "site": "resource"}


def test_attributes_beyond_the_contract_limit_are_counted() -> None:
    many = tuple(KeyValue(key=f"a{index:03}", value=index) for index in range(100))
    event = _event(LogRecord(attributes=many))

    assert len(event.attributes) == MAX_ATTRIBUTES
    assert list(event.attributes)[: MAX_ATTRIBUTES - 1] == [
        f"a{index:03}" for index in range(MAX_ATTRIBUTES - 1)
    ]
    assert event.attributes[DROPPED_ATTRIBUTES] == 100 - (MAX_ATTRIBUTES - 1)


def test_exactly_the_contract_limit_needs_no_count() -> None:
    exact = tuple(KeyValue(key=f"a{index:03}", value=index) for index in range(MAX_ATTRIBUTES))
    event = _event(LogRecord(attributes=exact))

    assert len(event.attributes) == MAX_ATTRIBUTES
    assert DROPPED_ATTRIBUTES not in event.attributes


def test_a_sender_cannot_set_the_dropped_count() -> None:
    event = _event(LogRecord(attributes=_attributes(**{DROPPED_ATTRIBUTES: 99})))

    assert DROPPED_ATTRIBUTES not in event.attributes


def test_exceptions_become_the_payload_exception() -> None:
    values: dict[str, AnyValue] = {
        "exception.type": "TimeoutError",
        "exception.message": "no PINGRESP within 10 s",
        "exception.stacktrace": "Traceback (most recent call last): ...",
        "exception.escaped": True,
    }
    event = _event(LogRecord(attributes=_attributes(**values)))

    payload = event.to_dict()["payload"]
    assert isinstance(payload, dict)
    assert payload["exception"] == {
        "type": "TimeoutError",
        "message": "no PINGRESP within 10 s",
        "stacktrace": "Traceback (most recent call last): ...",
    }
    assert dict(event.attributes) == {"exception.escaped": True}


def test_exception_details_without_a_type_stay_attributes() -> None:
    event = _event(LogRecord(attributes=_attributes(**{"exception.message": "lost"})))

    payload = event.to_dict()["payload"]
    assert isinstance(payload, dict)
    assert "exception" not in payload
    assert dict(event.attributes) == {"exception.message": "lost"}


@pytest.mark.parametrize(
    ("event_name", "name", "original"),
    [
        ("device.restart", "device.restart", None),
        ("Device.Restart", "device.restart", "Device.Restart"),
        ("browser-click", "browser_click", "browser-click"),
        ("9lives", DEFAULT_EVENT_NAME, "9lives"),
        ("", DEFAULT_EVENT_NAME, None),
    ],
)
def test_the_event_name_comes_from_the_record(
    event_name: str, name: str, original: str | None
) -> None:
    event = _event(LogRecord(event_name=event_name))

    assert event.name == name
    assert event.attributes.get("otel.event_name") == original


def test_the_older_event_name_attribute_is_used_too() -> None:
    event = _event(LogRecord(attributes=_attributes(**{"event.name": "app.started"})))

    assert event.name == "app.started"


@pytest.mark.parametrize(
    ("scope_name", "logger", "kept"),
    [
        ("app.mqtt", "app.mqtt", None),
        ("__main__", "main__", "__main__"),
        ("my logger", "my_logger", "my logger"),
        ("", None, None),
        ("!!!", None, "!!!"),
    ],
)
def test_the_scope_name_becomes_the_logger(
    scope_name: str, logger: str | None, kept: str | None
) -> None:
    event = _event(LogRecord(body="x"), scope_name=scope_name, scope_version="2.0")

    payload = event.to_dict()["payload"]
    assert isinstance(payload, dict)
    assert payload.get("logger") == logger
    assert event.attributes.get("otel.scope.name") == kept
    assert event.attributes["otel.scope.version"] == "2.0"


@pytest.mark.parametrize(
    ("service", "component"),
    [
        ("telemetry-uplink", "telemetry-uplink"),
        ("Greenhouse Controller", "Greenhouse_Controller"),
        ("unknown_service", None),
        ("unknown_service:python", None),
        ("---", None),
    ],
)
def test_the_service_name_becomes_the_component(service: str, component: str | None) -> None:
    event = _event(LogRecord(), resource=_attributes(**{"service.name": service}))

    assert event.source.component == component
    assert event.attributes["service.name"] == service


def test_the_sdk_needs_a_name_and_a_version() -> None:
    no_version = _event(LogRecord(), resource=_attributes(**{"telemetry.sdk.name": "otel-cpp"}))
    named = _event(
        LogRecord(),
        resource=_attributes(**{"telemetry.sdk.name": "otel-cpp", "telemetry.sdk.version": "1.2"}),
    )

    assert no_version.source.sdk is None
    assert named.source.sdk is not None
    assert (named.source.sdk.name, named.source.sdk.version) == ("otel-cpp", "1.2")


def test_all_zero_ids_are_no_correlation() -> None:
    zero = _event(LogRecord(trace_id=bytes(16), span_id=bytes(8)))
    span_only = _event(LogRecord(span_id=bytes.fromhex(SPAN_ID)))

    assert zero.correlation is None
    assert span_only.correlation is not None
    assert (span_only.correlation.trace_id, span_only.correlation.span_id) == (None, SPAN_ID)


def test_a_resource_naming_another_device_is_rejected() -> None:
    other = _request(
        LogRecord(body="spoofed"), LogRecord(), resource=_attributes(**{"device.id": "node-9"})
    )
    same = _request(LogRecord(body="own"), resource=_attributes(**{"device.id": DEVICE}))

    rejected = _map(other)
    [accepted] = _map(same)

    assert (
        rejected
        == [
            RejectedRecord(
                "the resource's device.id attribute names another device than the token's"
            )
        ]
        * 2
    )
    assert isinstance(accepted, Event)
    assert accepted.attributes["device.id"] == DEVICE


def test_event_ids_follow_the_request_and_the_position() -> None:
    first = derive_event_id(DEVICE, DIGEST, (0, 0, 0))

    assert first == derive_event_id(DEVICE, DIGEST, (0, 0, 0))
    assert first.version == 8
    assert first.variant == uuid.RFC_4122
    assert first != derive_event_id(DEVICE, DIGEST, (0, 0, 1))
    assert first != derive_event_id(DEVICE, DIGEST, (0, 1, 0))
    assert first != derive_event_id(DEVICE, DIGEST, (1, 0, 0))
    assert first != derive_event_id("node-9", DIGEST, (0, 0, 0))
    assert first != derive_event_id(DEVICE, hashlib.sha256(b"other").digest(), (0, 0, 0))


def test_identical_records_in_one_request_get_their_own_ids() -> None:
    events = _map(_request(LogRecord(body="tick"), LogRecord(body="tick")))

    ids = {event.event_id for event in events if isinstance(event, Event)}
    assert len(ids) == 2
    assert all(isinstance(event_id, uuid.UUID) for event_id in ids)


def test_secrets_are_redacted_before_storage() -> None:
    event = _event(
        LogRecord(
            body="login with password=hunter2 for ops@example.com",
            attributes=_attributes(
                authorization="Bearer abcdefghijklmnopqrstuvwxyz", wifi_password="x"
            ),
        )
    )

    payload = event.to_dict()["payload"]
    assert isinstance(payload, dict)
    assert payload["message"] == f"login with password={REDACTED} for {REDACTED}"
    assert event.attributes["authorization"] == REDACTED
    assert event.attributes["wifi_password"] == REDACTED


def test_a_record_too_large_for_an_event_is_rejected() -> None:
    huge = tuple(
        KeyValue(key=f"field{index}", value="\x01" * MAX_ATTRIBUTE_STRING_LENGTH)
        for index in range(20)
    )
    [rejected] = _map(_request(LogRecord(attributes=huge)))

    assert isinstance(rejected, RejectedRecord)
    assert rejected.reason.startswith("the log record does not fit into an event (")
    assert "65536 bytes" in rejected.reason
    assert "\x01" not in rejected.reason


def test_rejections_are_summarized_without_content() -> None:
    assert summarize_rejections([]) == ""
    assert summarize_rejections(["a reason"]) == "1 log record was rejected: a reason (1)"
    summary = summarize_rejections(["x", "y", "x"] + [f"other {index}" for index in range(6)])
    assert summary.startswith("9 log records were rejected: x (2); y (1); other 0 (1)")
    assert summary.endswith("and 3 more reasons")


def test_events_are_json_serializable_for_storage() -> None:
    event = _event(LogRecord(body=KeyValueList(values=(KeyValue(key="k", value=b"\xff"),))))

    assert json.loads(event.to_json())["payload"]["message"] == '{"k":"/w=="}'
