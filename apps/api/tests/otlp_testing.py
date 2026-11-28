"""OTLP export requests built with OpenTelemetry's official Protobuf bindings.

The OTLP tests compare the API's standard-library decoders against these
encodings, so that the API reads exactly what OpenTelemetry SDKs and
Collectors send.
"""

import base64
import json
from typing import TypeAlias

from google.protobuf import json_format
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.common.v1.common_pb2 import (
    AnyValue,
    ArrayValue,
    InstrumentationScope,
    KeyValue,
    KeyValueList,
)
from opentelemetry.proto.logs.v1.logs_pb2 import (
    LogRecord,
    ResourceLogs,
    ScopeLogs,
    SeverityNumber,
)
from opentelemetry.proto.resource.v1.resource_pb2 import Resource

TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
SPAN_ID = "00f067aa0ba902b7"
TIME_UNIX_NANO = 1_795_515_362_004_123_456
"""2026-11-24T10:16:02.004123456Z."""
OBSERVED_TIME_UNIX_NANO = TIME_UNIX_NANO + 100_000_000
WARN = SeverityNumber.SEVERITY_NUMBER_WARN
ERROR = SeverityNumber.SEVERITY_NUMBER_ERROR

Value: TypeAlias = str | bool | int | float | bytes | list["Value"] | dict[str, "Value"]


def any_value(value: Value) -> AnyValue:
    """An official ``AnyValue`` holding ``value``."""
    match value:
        case bool():
            made = AnyValue(bool_value=value)
        case int():
            made = AnyValue(int_value=value)
        case float():
            made = AnyValue(double_value=value)
        case str():
            made = AnyValue(string_value=value)
        case bytes():
            made = AnyValue(bytes_value=value)
        case list():
            made = AnyValue(array_value=ArrayValue(values=[any_value(item) for item in value]))
        case _:
            made = AnyValue(kvlist_value=KeyValueList(values=key_values(value)))
    return made


def key_values(values: dict[str, Value]) -> list[KeyValue]:
    """Official ``KeyValue`` attributes, in order."""
    return [KeyValue(key=key, value=any_value(value)) for key, value in values.items()]


def log_record(  # noqa: PLR0913 - every field of a record, with test defaults
    body: Value | None = "MQTT connection lost; reconnecting in 5 s",
    *,
    severity: SeverityNumber.ValueType = WARN,
    severity_text: str = "WARN",
    time_unix_nano: int = TIME_UNIX_NANO,
    observed_time_unix_nano: int = OBSERVED_TIME_UNIX_NANO,
    trace_id: str = TRACE_ID,
    span_id: str = SPAN_ID,
    event_name: str = "",
    attributes: dict[str, Value] | None = None,
) -> LogRecord:
    """An official ``LogRecord``; ``None`` leaves the body unset."""
    record = LogRecord(
        time_unix_nano=time_unix_nano,
        observed_time_unix_nano=observed_time_unix_nano,
        severity_number=severity,
        severity_text=severity_text,
        attributes=key_values(attributes or {}),
        trace_id=bytes.fromhex(trace_id),
        span_id=bytes.fromhex(span_id),
        event_name=event_name,
    )
    if body is not None:
        record.body.CopyFrom(any_value(body))
    return record


def logs_request(
    *records: LogRecord,
    resource: dict[str, Value] | None = None,
    scope_name: str = "app.mqtt",
    scope_version: str = "",
) -> ExportLogsServiceRequest:
    """An official ``ExportLogsServiceRequest`` with one resource and one scope."""
    attributes: dict[str, Value] = (
        {"service.name": "telemetry-uplink"} if resource is None else resource
    )
    return ExportLogsServiceRequest(
        resource_logs=[
            ResourceLogs(
                resource=Resource(attributes=key_values(attributes)),
                scope_logs=[
                    ScopeLogs(
                        scope=InstrumentationScope(name=scope_name, version=scope_version),
                        log_records=list(records),
                    )
                ],
            )
        ]
    )


def protobuf_body(request: ExportLogsServiceRequest) -> bytes:
    """The request in the binary Protobuf encoding, as exporters send it."""
    return bytes(request.SerializeToString())


def json_body(
    request: ExportLogsServiceRequest, *, enum_names: bool = False, proto_names: bool = False
) -> bytes:
    """The request in OTLP/JSON: the Protobuf JSON mapping with hexadecimal ids.

    Args:
        request: The request.
        enum_names: Send enumerations by name instead of by number.
        proto_names: Name members as in the ``.proto`` files instead of in
            lowerCamelCase.
    """
    document = json_format.MessageToDict(
        request,
        use_integers_for_enums=not enum_names,
        preserving_proto_field_name=proto_names,
    )
    _hex_ids(document)
    return json.dumps(document).encode("utf-8")


def _hex_ids(value: object) -> None:
    """Replace the base64 trace and span ids of the Protobuf JSON mapping with hex."""
    if isinstance(value, dict):
        for key in ("traceId", "spanId", "trace_id", "span_id"):
            if isinstance(value.get(key), str):
                value[key] = base64.b64decode(value[key]).hex()
        for item in value.values():
            _hex_ids(item)
    elif isinstance(value, list):
        for item in value:
            _hex_ids(item)
