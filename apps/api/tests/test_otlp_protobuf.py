"""The API's reader of OTLP's binary Protobuf encoding, against the official bindings."""

import contextlib
import math
import random

import pytest
from google.rpc import status_pb2  # type: ignore[import-untyped]  # no type information
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceResponse
from opentelemetry.proto.logs.v1.logs_pb2 import LogRecord as OfficialLogRecord
from opentelemetry.proto.logs.v1.logs_pb2 import SeverityNumber
from otlp_testing import (
    OBSERVED_TIME_UNIX_NANO,
    SPAN_ID,
    TIME_UNIX_NANO,
    TRACE_ID,
    WARN,
    log_record,
    logs_request,
    protobuf_body,
)

from debuglens_api.otlp.model import (
    MAX_DEPTH,
    MAX_LOG_RECORDS,
    ArrayValue,
    Budget,
    KeyValue,
    KeyValueList,
    LogRecord,
    OtlpDecodeError,
    OtlpLimitError,
)
from debuglens_api.otlp.protobuf import decode_logs_request, encode_export_response, encode_status


def _varint(value: int) -> bytes:
    encoded = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if not value:
            return bytes(encoded + bytes([byte]))
        encoded.append(byte | 0x80)


def _field(number: int, content: bytes) -> bytes:
    """A length-delimited field."""
    return _varint(number << 3 | 2) + _varint(len(content)) + content


def _request_with_record(record: bytes) -> bytes:
    """An ExportLogsServiceRequest with one hand-encoded log record."""
    return _field(1, _field(2, _field(2, record)))


def test_every_field_of_an_official_encoding_is_read() -> None:
    request = logs_request(
        log_record(
            event_name="app.mqtt.connection_lost",
            attributes={
                "broker.port": 8883,
                "retry.attempt": -3,
                "ratio": 0.25,
                "tls": True,
                "blob": b"\x00\x01",
                "list": ["a", 1, [False]],
                "map": {"k": "v", "nested": {"deep": 2.5}},
            },
        ),
        resource={"service.name": "telemetry-uplink", "host.arch": "arm64"},
        scope_name="app.mqtt",
        scope_version="2.4.1",
    )
    request.resource_logs[0].resource.dropped_attributes_count = 4
    request.resource_logs[0].scope_logs[0].scope.dropped_attributes_count = 5
    request.resource_logs[0].scope_logs[0].scope.attributes.add(
        key="scope.kind"
    ).value.string_value = "logging"
    official = request.resource_logs[0].scope_logs[0].log_records[0]
    official.dropped_attributes_count = 2
    official.flags = 0x01

    decoded = decode_logs_request(protobuf_body(request))

    [resource] = decoded.resource_logs
    assert resource.attributes == (
        KeyValue(key="service.name", value="telemetry-uplink"),
        KeyValue(key="host.arch", value="arm64"),
    )
    assert resource.dropped_attributes_count == 4
    [scope] = resource.scope_logs
    assert (scope.scope_name, scope.scope_version) == ("app.mqtt", "2.4.1")
    assert scope.scope_attributes == (KeyValue(key="scope.kind", value="logging"),)
    assert scope.scope_dropped_attributes_count == 5
    assert scope.log_records == (
        LogRecord(
            time_unix_nano=TIME_UNIX_NANO,
            observed_time_unix_nano=OBSERVED_TIME_UNIX_NANO,
            severity_number=13,
            severity_text="WARN",
            body="MQTT connection lost; reconnecting in 5 s",
            attributes=(
                KeyValue(key="broker.port", value=8883),
                KeyValue(key="retry.attempt", value=-3),
                KeyValue(key="ratio", value=0.25),
                KeyValue(key="tls", value=True),
                KeyValue(key="blob", value=b"\x00\x01"),
                KeyValue(
                    key="list", value=ArrayValue(values=("a", 1, ArrayValue(values=(False,))))
                ),
                KeyValue(
                    key="map",
                    value=KeyValueList(
                        values=(
                            KeyValue(key="k", value="v"),
                            KeyValue(
                                key="nested",
                                value=KeyValueList(values=(KeyValue(key="deep", value=2.5),)),
                            ),
                        )
                    ),
                ),
            ),
            dropped_attributes_count=2,
            flags=1,
            trace_id=bytes.fromhex(TRACE_ID),
            span_id=bytes.fromhex(SPAN_ID),
            event_name="app.mqtt.connection_lost",
        ),
    )
    assert decoded.record_count == 1


def test_records_of_several_resources_and_scopes_keep_their_order() -> None:
    first = logs_request(log_record("one"), log_record("two"), scope_name="first")
    second = logs_request(log_record("three"), scope_name="second")
    first.resource_logs[0].scope_logs.add().CopyFrom(second.resource_logs[0].scope_logs[0])
    first.resource_logs.add().CopyFrom(second.resource_logs[0])

    decoded = decode_logs_request(protobuf_body(first))

    bodies = [
        [record.body for record in scope.log_records]
        for resource in decoded.resource_logs
        for scope in resource.scope_logs
    ]
    assert bodies == [["one", "two"], ["three"], ["three"]]
    assert decoded.record_count == 4


def test_an_empty_request_and_unset_fields_read_as_defaults() -> None:
    assert decode_logs_request(b"").resource_logs == ()
    decoded = decode_logs_request(protobuf_body(logs_request(OfficialLogRecord())))
    assert decoded.resource_logs[0].scope_logs[0].log_records == (LogRecord(),)


def test_extreme_numbers_survive_the_round_trip() -> None:
    record = log_record(
        severity=WARN,
        time_unix_nano=2**64 - 1,
        observed_time_unix_nano=0,
        attributes={"min": -(2**63), "max": 2**63 - 1, "nan": float("nan"), "inf": float("-inf")},
    )

    decoded = decode_logs_request(protobuf_body(logs_request(record)))

    [read] = decoded.resource_logs[0].scope_logs[0].log_records
    assert read.time_unix_nano == 2**64 - 1
    values = {item.key: item.value for item in read.attributes}
    assert (values["min"], values["max"], values["inf"]) == (-(2**63), 2**63 - 1, float("-inf"))
    nan = values["nan"]
    assert isinstance(nan, float)
    assert math.isnan(nan)


def test_a_negative_severity_number_is_read_as_a_signed_number() -> None:
    record = OfficialLogRecord()
    record.severity_number = SeverityNumber.ValueType(-1)  # an unknown enum value

    [read] = (
        decode_logs_request(protobuf_body(logs_request(record)))
        .resource_logs[0]
        .scope_logs[0]
        .log_records
    )

    assert read.severity_number == -1


def test_unknown_fields_are_skipped() -> None:
    unknown = (
        _varint(99 << 3 | 0)  # a varint
        + _varint(7)
        + _varint(98 << 3 | 1)  # a fixed64
        + bytes(8)
        + _field(97, b"anything")  # a length-delimited field
        + _varint(96 << 3 | 5)  # a fixed32
        + bytes(4)
    )
    request = unknown + protobuf_body(logs_request(log_record("first")))
    record = _request_with_record(bytes(log_record("second").SerializeToString()) + unknown)

    [first] = decode_logs_request(request).resource_logs[0].scope_logs[0].log_records
    [second] = decode_logs_request(record).resource_logs[0].scope_logs[0].log_records

    assert (first.body, second.body) == ("first", "second")


def test_known_fields_with_another_wire_type_are_skipped() -> None:
    # severity_text (3) as a varint and time_unix_nano (1) as length-delimited.
    record = _varint(3 << 3 | 0) + _varint(5) + _field(1, b"\x01\x02") + _field(5, _field(1, b"x"))

    [read] = (
        decode_logs_request(_request_with_record(record)).resource_logs[0].scope_logs[0].log_records
    )

    assert (read.severity_text, read.time_unix_nano, read.body) == ("", 0, "x")


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        (b"\x0a", "ends in the middle of a field"),
        (b"\x0a\x05abc", "ends in the middle of a field"),
        (b"\x09\x00\x00", "ends in the middle of a field"),
        (b"\x08" + b"\xff" * 10 + b"\x01", "a number is too long"),
        (b"\x00\x00", "a field number is invalid"),
        (b"\x0b", "a wire type is unsupported"),  # field 1, start group
        (b"\x0e", "a wire type is unsupported"),  # wire type 6
        (_request_with_record(_field(3, b"\xff\xfe")), "a text field is not valid UTF-8"),
        (_request_with_record(_field(3, b"\xed\xa0\x80")), "a text field is not valid UTF-8"),
        (_request_with_record(_field(9, bytes(15))), "a trace_id is not 16 bytes long"),
        (_request_with_record(_field(10, bytes(9))), "a span_id is not 8 bytes long"),
    ],
)
def test_malformed_bodies_are_refused(body: bytes, problem: str) -> None:
    with pytest.raises(OtlpDecodeError, match=problem):
        decode_logs_request(body)


def test_every_truncation_and_corruption_fails_cleanly() -> None:
    request = logs_request(
        log_record(attributes={"list": [1, "two", {"three": 3.0}], "bytes": b"\xff"}),
        log_record("second", event_name="app.event"),
    )
    body = protobuf_body(request)
    generator = random.Random(18)

    candidates = [body[:length] for length in range(len(body))]
    for _ in range(2000):
        corrupted = bytearray(body)
        for _ in range(generator.randint(1, 4)):
            corrupted[generator.randrange(len(corrupted))] = generator.randrange(256)
        candidates.append(bytes(corrupted))

    for candidate in candidates:
        # Anything but OtlpDecodeError, such as an IndexError, fails the test.
        with contextlib.suppress(OtlpDecodeError):
            decode_logs_request(candidate)


def _nested_arrays(depth: int) -> bytes:
    """An AnyValue holding ``depth`` levels of values: arrays around a string."""
    value = _field(1, b"leaf")
    for _ in range(depth - 1):
        value = _field(5, _field(1, value))
    return value


def test_values_nested_too_deeply_are_refused() -> None:
    def request(depth: int) -> bytes:
        return _request_with_record(_field(5, _nested_arrays(depth)))

    decode_logs_request(request(MAX_DEPTH))
    with pytest.raises(OtlpDecodeError, match=f"nested more than {MAX_DEPTH} levels deep"):
        decode_logs_request(request(MAX_DEPTH + 1))


def test_requests_with_too_many_records_are_refused() -> None:
    allowed = logs_request(*[OfficialLogRecord() for _ in range(MAX_LOG_RECORDS)])
    decode_logs_request(protobuf_body(allowed))
    allowed.resource_logs[0].scope_logs[0].log_records.add()

    with pytest.raises(OtlpLimitError, match=f"more than {MAX_LOG_RECORDS} log records"):
        decode_logs_request(protobuf_body(allowed))


def test_requests_with_too_many_values_are_refused() -> None:
    body = protobuf_body(logs_request(log_record(attributes={"a": [1, 2, 3]})))
    # Resource attribute (2 values: KeyValue and AnyValue), body (1), and the
    # attribute: its KeyValue, the array, and three elements (5).
    decode_logs_request(body, Budget(max_values=8))

    with pytest.raises(OtlpLimitError, match="more than 7 attributes and values"):
        decode_logs_request(body, Budget(max_values=7))


def test_the_export_response_is_read_by_the_official_bindings() -> None:
    assert encode_export_response(0, "") == b""

    response = ExportLogsServiceResponse.FromString(
        encode_export_response(3, "3 log records were rejected: ünïcode")
    )

    assert response.partial_success.rejected_log_records == 3
    assert response.partial_success.error_message == "3 log records were rejected: ünïcode"
    assert response.HasField("partial_success")


def test_the_error_status_is_read_by_the_official_bindings() -> None:
    status = status_pb2.Status.FromString(encode_status(16, "Send the device token."))

    assert (status.code, status.message) == (16, "Send the device token.")
    assert encode_status(0, "") == b""
