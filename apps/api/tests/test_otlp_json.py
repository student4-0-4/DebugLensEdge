"""The API's reader of OTLP/JSON, against the official bindings' JSON mapping."""

import json

import pytest
from otlp_testing import SPAN_ID, TRACE_ID, json_body, log_record, logs_request, protobuf_body

from debuglens_api.otlp import json_format, protobuf
from debuglens_api.otlp.model import (
    MAX_DEPTH,
    ArrayValue,
    Budget,
    KeyValue,
    KeyValueList,
    LogRecord,
    OtlpDecodeError,
    OtlpLimitError,
)

_FULL_RECORD = log_record(
    event_name="app.mqtt.connection_lost",
    attributes={
        "broker.port": 8883,
        "retry.attempt": -3,
        "ratio": 0.25,
        "tls": True,
        "blob": b"\x00\x01\xfb\xff",
        "list": ["a", 1, [False]],
        "map": {"k": "v"},
    },
)


@pytest.mark.parametrize(
    ("enum_names", "proto_names"),
    [(False, False), (True, False), (False, True), (True, True)],
    ids=["camel-case", "enum-names", "proto-names", "both"],
)
def test_json_reads_like_the_protobuf_encoding(enum_names: bool, proto_names: bool) -> None:
    request = logs_request(_FULL_RECORD, resource={"service.name": "uplink", "count": 2})
    request.resource_logs[0].resource.dropped_attributes_count = 1

    from_json = json_format.decode_logs_request(
        json_body(request, enum_names=enum_names, proto_names=proto_names)
    )

    assert from_json == protobuf.decode_logs_request(protobuf_body(request))


def _request(record: dict[str, object]) -> bytes:
    return json.dumps({"resourceLogs": [{"scopeLogs": [{"logRecords": [record]}]}]}).encode()


def _read(record: dict[str, object]) -> LogRecord:
    [read] = (
        json_format.decode_logs_request(_request(record)).resource_logs[0].scope_logs[0].log_records
    )
    return read


def test_64_bit_numbers_may_be_numbers_or_strings() -> None:
    as_text = _read({"timeUnixNano": "1795515362004123456", "flags": "1"})
    as_number = _read({"timeUnixNano": 1795515362004123456, "flags": 1.0})

    assert as_text == as_number


def test_ids_are_hexadecimal_in_either_case_and_empty_ids_are_unset() -> None:
    read = _read({"traceId": TRACE_ID.upper(), "spanId": SPAN_ID})
    empty = _read({"traceId": "", "spanId": None})

    assert read.trace_id == bytes.fromhex(TRACE_ID)
    assert (empty.trace_id, empty.span_id) == (b"", b"")


def test_values_of_every_kind_are_read() -> None:
    attributes = [
        {"key": "s", "value": {"stringValue": "text"}},
        {"key": "b", "value": {"boolValue": False}},
        {"key": "i", "value": {"intValue": "-9223372036854775808"}},
        {"key": "d", "value": {"doubleValue": "Infinity"}},
        {"key": "e", "value": {"doubleValue": "1.5e3"}},
        {"key": "y", "value": {"bytesValue": "-_8"}},  # URL-safe base64, unpadded
        {"key": "a", "value": {"arrayValue": {"values": [{"intValue": 1}, {}]}}},
        {"key": "k", "value": {"kvlistValue": {"values": [{"key": "x"}]}}},
        {"key": "n", "value": {}},
        {"key": "m"},
    ]

    read = _read({"attributes": attributes})

    assert read.attributes == (
        KeyValue(key="s", value="text"),
        KeyValue(key="b", value=False),
        KeyValue(key="i", value=-(2**63)),
        KeyValue(key="d", value=float("inf")),
        KeyValue(key="e", value=1500.0),
        KeyValue(key="y", value=b"\xfb\xff"),
        KeyValue(key="a", value=ArrayValue(values=(1, None))),
        KeyValue(key="k", value=KeyValueList(values=(KeyValue(key="x", value=None),))),
        KeyValue(key="n", value=None),
        KeyValue(key="m", value=None),
    )


def test_unknown_members_and_severity_names_are_tolerated() -> None:
    read = _read({"severityNumber": "SEVERITY_NUMBER_FROM_THE_FUTURE", "futureField": [1, 2]})

    assert read.severity_number == 0


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        (b"\xff", "the body is not valid UTF-8"),
        (b"{", "not valid JSON"),
        (b'{"resourceLogs": NaN}', "not valid JSON"),
        (b"[" * 100_000 + b"]" * 100_000, "not valid JSON, or is nested too deeply"),
        (b"[]", "the body must be a JSON object"),
        (b'{"resourceLogs": {}}', "the body.resourceLogs must be an array"),
        (b'{"resourceLogs": [1]}', r"resourceLogs\[0\] must be a JSON object"),
        (
            b'{"resourceLogs": [{"resource": {"attributes": [{"key": 1}]}}]}',
            r"resourceLogs\[0\]\.resource\.attributes\[0\]\.key must be a string",
        ),
    ],
)
def test_malformed_documents_are_refused(body: bytes, problem: str) -> None:
    with pytest.raises(OtlpDecodeError, match=problem):
        json_format.decode_logs_request(body)


@pytest.mark.parametrize(
    ("record", "problem"),
    [
        ({"timeUnixNano": -1}, r"timeUnixNano is out of range"),
        ({"timeUnixNano": str(2**64)}, r"timeUnixNano is out of range"),
        ({"timeUnixNano": "1e9"}, r"timeUnixNano must be an integer"),
        ({"timeUnixNano": 1.5}, r"timeUnixNano must be an integer"),
        ({"timeUnixNano": True}, r"timeUnixNano must be an integer"),
        ({"flags": 2**32}, r"flags is out of range"),
        ({"severityText": 3}, r"severityText must be a string"),
        ({"traceId": "abc"}, r"traceId must be 32 hexadecimal digits"),
        ({"spanId": "zz" * 8}, r"spanId must be 16 hexadecimal digits"),
        ({"body": "text"}, r"body must be a JSON object"),
        ({"body": {"stringValue": 1}}, r"body\.stringValue must be a string"),
        ({"body": {"boolValue": "true"}}, r"body\.boolValue must be true or false"),
        ({"body": {"intValue": str(2**63)}}, r"body\.intValue is out of range"),
        ({"body": {"doubleValue": "fast"}}, r"body\.doubleValue must be a number"),
        ({"body": {"doubleValue": False}}, r"body\.doubleValue must be a number"),
        ({"body": {"bytesValue": "not base64!"}}, r"body\.bytesValue must be a base64 string"),
        (
            {"body": {"stringValue": "a", "intValue": 1}},
            r"body sets more than one kind of value",
        ),
        ({"body": {"arrayValue": {"values": {}}}}, r"body\.arrayValue\.values must be an array"),
        ({"attributes": [{"key": "k", "value": []}]}, r"attributes\[0\]\.value must be"),
    ],
)
def test_malformed_records_are_refused_with_the_member_named(
    record: dict[str, object], problem: str
) -> None:
    with pytest.raises(OtlpDecodeError, match=r"logRecords\[0\]\." + problem):
        json_format.decode_logs_request(_request(record))


def test_messages_never_repeat_the_content() -> None:
    with pytest.raises(OtlpDecodeError) as raised:
        json_format.decode_logs_request(_request({"traceId": "secret-canary-value"}))

    assert "secret-canary-value" not in str(raised.value)


def test_values_nested_too_deeply_are_refused() -> None:
    def nested(depth: int) -> dict[str, object]:
        value: dict[str, object] = {"stringValue": "leaf"}
        for _ in range(depth - 1):
            value = {"arrayValue": {"values": [value]}}
        return value

    _read({"body": nested(MAX_DEPTH)})
    with pytest.raises(OtlpDecodeError, match=f"nested more than {MAX_DEPTH} levels deep"):
        _read({"body": nested(MAX_DEPTH + 1)})


def test_limits_apply_as_in_the_protobuf_encoding() -> None:
    body = _request({"attributes": [{"key": "a", "value": {"intValue": 1}}]})
    json_format.decode_logs_request(body, Budget(max_values=2))

    with pytest.raises(OtlpLimitError, match="more than 1 attributes and values"):
        json_format.decode_logs_request(body, Budget(max_values=1))
    with pytest.raises(OtlpLimitError, match="more than 0 log records"):
        json_format.decode_logs_request(body, Budget(max_records=0))


def test_answers_follow_the_protobuf_json_mapping() -> None:
    assert json.loads(json_format.encode_export_response(0, "")) == {}
    assert json.loads(json_format.encode_export_response(2, "2 log records were rejected")) == {
        "partialSuccess": {
            "rejectedLogRecords": "2",
            "errorMessage": "2 log records were rejected",
        }
    }
    assert json.loads(json_format.encode_status(3, "bad")) == {"code": 3, "message": "bad"}
