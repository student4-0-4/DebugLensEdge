"""The JSON encoding of OTLP logs export requests (OTLP/HTTP with JSON).

OTLP/JSON is the Protobuf JSON mapping of the same messages, with the
exceptions that the OTLP specification makes: trace and span ids are
hexadecimal strings, not base64, and enumerations are sent as numbers.
Following the Protobuf JSON mapping, members may be named in lowerCamelCase
(``timeUnixNano``) or as in the ``.proto`` files (``time_unix_nano``), 64-bit
numbers may be strings, and unknown members are ignored. Anything else that
does not fit the messages fails the whole request; error messages name the
member, never its content.
"""

import base64
import binascii
import json
import math
import re
from collections.abc import Callable, Mapping
from typing import Final, NoReturn, TypeVar

from debuglens_api.otlp.model import (
    MAX_DEPTH,
    SPAN_ID_BYTES,
    TRACE_ID_BYTES,
    AnyValue,
    ArrayValue,
    Budget,
    KeyValue,
    KeyValueList,
    LogRecord,
    LogsRequest,
    OtlpDecodeError,
    ResourceLogs,
    ScopeLogs,
)

MEDIA_TYPE: Final = "application/json"

MAX_JSON_DEPTH: Final = 4 * MAX_DEPTH + 16
"""Deepest nesting of JSON arrays and objects that is parsed at all.

A value nests up to four JSON levels per value level (a key-value list) inside
at most nine levels of the request's own structure, so values nested a little
deeper than ``MAX_DEPTH`` still reach the decoder, which names them precisely.
Checking before parsing makes the outcome independent of how deep Python's JSON
parser can recurse, which differs between Python versions.
"""

# JSON strings (skipped whole) and brackets, as in the SDK's event decoding. The
# quantifiers are possessive, so an unterminated string cannot make it backtrack.
_JSON_STRUCTURE: Final = re.compile(r'"(?:[^"\\]++|\\.)*+"|[\[\]{}]', re.DOTALL)

_UINT32_MAX: Final = 0xFFFF_FFFF
_UINT64_MAX: Final = 0xFFFF_FFFF_FFFF_FFFF
_INT64_MIN: Final = -(1 << 63)
_INT64_MAX: Final = (1 << 63) - 1

_INTEGER_TEXT: Final = re.compile(r"-?(?:0|[1-9][0-9]{0,19})")
_DECIMAL_TEXT: Final = re.compile(
    r"-?(?:0|[1-9][0-9]{0,308})(?:\.[0-9]{1,400})?(?:[eE][+-]?[0-9]{1,4})?"
)
_SPECIAL_DOUBLES: Final = {"NaN": math.nan, "Infinity": math.inf, "-Infinity": -math.inf}
_HEX_TEXT: Final = re.compile(r"[0-9a-fA-F]*")

_SEVERITY_LEVELS: Final = ("TRACE", "DEBUG", "INFO", "WARN", "ERROR", "FATAL")
_SEVERITY_NAMES: Final = {
    "SEVERITY_NUMBER_UNSPECIFIED": 0,
    **{
        f"SEVERITY_NUMBER_{level}{suffix}": 4 * index + offset + 1
        for index, level in enumerate(_SEVERITY_LEVELS)
        for offset, suffix in enumerate(("", "2", "3", "4"))
    },
}

_VALUE_MEMBERS: Final = (
    ("stringValue", "string_value"),
    ("boolValue", "bool_value"),
    ("intValue", "int_value"),
    ("doubleValue", "double_value"),
    ("arrayValue", "array_value"),
    ("kvlistValue", "kvlist_value"),
    ("bytesValue", "bytes_value"),
)

_T = TypeVar("_T")

JsonObject = Mapping[str, object]


def decode_logs_request(data: bytes, budget: Budget | None = None) -> LogsRequest:
    """Read an ``ExportLogsServiceRequest`` in the OTLP/JSON encoding.

    Args:
        data: The request body, decompressed, as UTF-8 encoded JSON.
        budget: Limits on what is read; the module's defaults when omitted.

    Returns:
        The parts of the request that DebugLens uses.

    Raises:
        OtlpDecodeError: If the body is not a valid request.
        OtlpLimitError: If it holds too many records or values.
    """
    budget = Budget() if budget is None else budget
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise OtlpDecodeError("the body is not valid UTF-8") from None
    if _nested_too_deeply(text):
        raise OtlpDecodeError("the body is not valid JSON, or is nested too deeply")
    try:
        document = json.loads(text, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        raise OtlpDecodeError("the body is not valid JSON, or is nested too deeply") from None
    request = _object(document, "the body")
    resources = _list(request, "resourceLogs", "resource_logs", "the body")
    return LogsRequest(
        resource_logs=tuple(
            _resource_logs(_object(item, path), path, budget)
            for path, item in _items(resources, "resourceLogs")
        )
    )


def encode_export_response(rejected: int, error_message: str) -> bytes:
    """Write an ``ExportLogsServiceResponse``; ``{}`` when everything was accepted."""
    if not rejected and not error_message:
        return b"{}"
    partial: dict[str, str] = {}
    if rejected:
        partial["rejectedLogRecords"] = str(rejected)  # int64 is a string in JSON
    if error_message:
        partial["errorMessage"] = error_message
    return json.dumps({"partialSuccess": partial}, ensure_ascii=False).encode("utf-8")


def encode_status(code: int, message: str) -> bytes:
    """Write a ``google.rpc.Status``, the body of OTLP/HTTP error responses."""
    return json.dumps({"code": code, "message": message}, ensure_ascii=False).encode("utf-8")


# -- messages -----------------------------------------------------------------


def _resource_logs(item: JsonObject, path: str, budget: Budget) -> ResourceLogs:
    attributes: tuple[KeyValue, ...] = ()
    dropped = 0
    resource = _member(item, "resource", "resource")
    if resource is not None:
        resource_path = f"{path}.resource"
        fields = _object(resource, resource_path)
        attributes = _attributes(fields, resource_path, budget)
        dropped = _dropped(fields, resource_path)
    scopes = _list(item, "scopeLogs", "scope_logs", path)
    return ResourceLogs(
        attributes=attributes,
        dropped_attributes_count=dropped,
        scope_logs=tuple(
            _scope_logs(_object(scope, scope_path), scope_path, budget)
            for scope_path, scope in _items(scopes, f"{path}.scopeLogs")
        ),
    )


def _scope_logs(item: JsonObject, path: str, budget: Budget) -> ScopeLogs:
    name = version = ""
    attributes: tuple[KeyValue, ...] = ()
    dropped = 0
    scope = _member(item, "scope", "scope")
    if scope is not None:
        scope_path = f"{path}.scope"
        fields = _object(scope, scope_path)
        name = _string(fields, "name", "name", scope_path)
        version = _string(fields, "version", "version", scope_path)
        attributes = _attributes(fields, scope_path, budget)
        dropped = _dropped(fields, scope_path)
    records = _list(item, "logRecords", "log_records", path)
    log_records: list[LogRecord] = []
    for record_path, record in _items(records, f"{path}.logRecords"):
        budget.add_record()
        log_records.append(_log_record(_object(record, record_path), record_path, budget))
    return ScopeLogs(
        scope_name=name,
        scope_version=version,
        scope_attributes=attributes,
        scope_dropped_attributes_count=dropped,
        log_records=tuple(log_records),
    )


def _log_record(item: JsonObject, path: str, budget: Budget) -> LogRecord:
    body = _member(item, "body", "body")
    return LogRecord(
        time_unix_nano=_unsigned(item, "timeUnixNano", "time_unix_nano", path, _UINT64_MAX),
        observed_time_unix_nano=_unsigned(
            item, "observedTimeUnixNano", "observed_time_unix_nano", path, _UINT64_MAX
        ),
        severity_number=_severity_number(item, path),
        severity_text=_string(item, "severityText", "severity_text", path),
        body=None if body is None else _any_value(body, f"{path}.body", budget, 1),
        attributes=_attributes(item, path, budget),
        dropped_attributes_count=_dropped(item, path),
        flags=_unsigned(item, "flags", "flags", path, _UINT32_MAX),
        trace_id=_identifier(item, "traceId", "trace_id", path, TRACE_ID_BYTES),
        span_id=_identifier(item, "spanId", "span_id", path, SPAN_ID_BYTES),
        event_name=_string(item, "eventName", "event_name", path),
    )


def _attributes(item: JsonObject, path: str, budget: Budget) -> tuple[KeyValue, ...]:
    values = _list(item, "attributes", "attributes", path)
    return tuple(
        _key_value(_object(value, value_path), value_path, budget, 1)
        for value_path, value in _items(values, f"{path}.attributes")
    )


def _key_value(item: JsonObject, path: str, budget: Budget, depth: int) -> KeyValue:
    budget.add_value()
    value = _member(item, "value", "value")
    return KeyValue(
        key=_string(item, "key", "key", path),
        value=None if value is None else _any_value(value, f"{path}.value", budget, depth),
    )


def _any_value(value: object, path: str, budget: Budget, depth: int) -> AnyValue:
    budget.check_depth(depth)
    budget.add_value()
    item = _object(value, path)
    present = [
        (camel, member)
        for camel, snake in _VALUE_MEMBERS
        if (member := _member(item, camel, snake)) is not None
    ]
    if not present:
        return None
    if len(present) > 1:
        raise OtlpDecodeError(f"{path} sets more than one kind of value")
    [(kind, member)] = present
    member_path = f"{path}.{kind}"
    read_scalar = _SCALAR_READERS.get(kind)
    if read_scalar is not None:
        return read_scalar(member, member_path)
    elements = _items(
        _list(_object(member, member_path), "values", "values", member_path),
        f"{member_path}.values",
    )
    if kind == "arrayValue":
        return ArrayValue(
            values=tuple(
                _any_value(element, element_path, budget, depth + 1)
                for element_path, element in elements
            )
        )
    return KeyValueList(  # kvlistValue
        values=tuple(
            _key_value(_object(element, element_path), element_path, budget, depth + 1)
            for element_path, element in elements
        )
    )


# -- scalars ------------------------------------------------------------------


def _member(item: JsonObject, camel: str, snake: str) -> object:
    """The member under either name; ``None`` if absent or null (the default)."""
    value = item.get(camel)
    return item.get(snake) if value is None else value


def _object(value: object, path: str) -> JsonObject:
    if not isinstance(value, dict):
        raise OtlpDecodeError(f"{path} must be a JSON object")
    return value


def _list(item: JsonObject, camel: str, snake: str, path: str) -> list[object]:
    value = _member(item, camel, snake)
    if value is None:
        return []
    if not isinstance(value, list):
        raise OtlpDecodeError(f"{path}.{camel} must be an array")
    return value


def _items(values: list[object], path: str) -> list[tuple[str, object]]:
    return [(f"{path}[{index}]", value) for index, value in enumerate(values)]


def _string(item: JsonObject, camel: str, snake: str, path: str) -> str:
    value = _member(item, camel, snake)
    if value is None:
        return ""
    return _expect(value, str, f"{path}.{camel}", "a string")


def _expect(value: object, expected: type[_T], path: str, description: str) -> _T:
    if not isinstance(value, expected):
        raise OtlpDecodeError(f"{path} must be {description}")
    return value


def _integer(value: object, path: str) -> int:
    """A Protobuf JSON integer: a number without a fraction, or a decimal string."""
    if isinstance(value, bool):
        raise OtlpDecodeError(f"{path} must be an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and _INTEGER_TEXT.fullmatch(value):
        return int(value)
    raise OtlpDecodeError(f"{path} must be an integer")


def _unsigned(item: JsonObject, camel: str, snake: str, path: str, maximum: int) -> int:
    value = _member(item, camel, snake)
    if value is None:
        return 0
    member_path = f"{path}.{camel}"
    number = _integer(value, member_path)
    if not 0 <= number <= maximum:
        raise OtlpDecodeError(f"{member_path} is out of range")
    return number


def _dropped(item: JsonObject, path: str) -> int:
    return _unsigned(item, "droppedAttributesCount", "dropped_attributes_count", path, _UINT32_MAX)


def _int64(value: object, path: str) -> int:
    number = _integer(value, path)
    if not _INT64_MIN <= number <= _INT64_MAX:
        raise OtlpDecodeError(f"{path} is out of range")
    return number


def _double(value: object, path: str) -> float:
    if isinstance(value, bool):
        raise OtlpDecodeError(f"{path} must be a number")
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        if value in _SPECIAL_DOUBLES:
            return _SPECIAL_DOUBLES[value]
        if _DECIMAL_TEXT.fullmatch(value):
            return float(value)
    raise OtlpDecodeError(f"{path} must be a number")


def _bytes(value: object, path: str) -> bytes:
    text = _expect(value, str, path, "a base64 string")
    standard = text.replace("-", "+").replace("_", "/")
    standard += "=" * (-len(standard) % 4)
    try:
        return base64.b64decode(standard, validate=True)
    except (binascii.Error, ValueError):
        raise OtlpDecodeError(f"{path} must be a base64 string") from None


def _severity_number(item: JsonObject, path: str) -> int:
    value = _member(item, "severityNumber", "severity_number")
    if value is None:
        return 0
    if isinstance(value, str) and not _INTEGER_TEXT.fullmatch(value):
        return _SEVERITY_NAMES.get(value, 0)  # an unknown name reads as unspecified
    return _int64(value, f"{path}.severityNumber")


def _identifier(item: JsonObject, camel: str, snake: str, path: str, size: int) -> bytes:
    value = _member(item, camel, snake)
    if value is None or value == "":
        return b""
    member_path = f"{path}.{camel}"
    text = _expect(value, str, member_path, "a hexadecimal string")
    if len(text) != 2 * size or not _HEX_TEXT.fullmatch(text):
        raise OtlpDecodeError(f"{member_path} must be {2 * size} hexadecimal digits")
    return bytes.fromhex(text)


def _reject_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not valid JSON")


def _nested_too_deeply(text: str) -> bool:
    """Whether arrays and objects nest deeper than :data:`MAX_JSON_DEPTH`."""
    depth = 0
    for match in _JSON_STRUCTURE.finditer(text):
        token = match.group()
        if token in {"[", "{"}:
            depth += 1
            if depth > MAX_JSON_DEPTH:
                return True
        elif token in {"]", "}"}:
            depth -= 1
    return False


def _string_value(value: object, path: str) -> AnyValue:
    return _expect(value, str, path, "a string")


def _bool_value(value: object, path: str) -> AnyValue:
    return _expect(value, bool, path, "true or false")


_SCALAR_READERS: Final[dict[str, Callable[[object, str], AnyValue]]] = {
    "stringValue": _string_value,
    "boolValue": _bool_value,
    "intValue": _int64,
    "doubleValue": _double,
    "bytesValue": _bytes,
}
