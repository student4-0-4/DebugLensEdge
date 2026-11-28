"""The binary Protobuf encoding of OTLP logs export requests (OTLP/HTTP).

A small reader of the Protobuf wire format for the messages of
``opentelemetry/proto/collector/logs/v1/logs_service.proto`` and the messages
they contain, written with the standard library only. As Protobuf requires,
unknown fields are skipped so that newer senders keep working, and so is a
known field that arrives with an unexpected wire type. A body that is not valid
Protobuf, an identifier of the wrong length, or text that is not valid UTF-8
fails the whole request, as it does in OpenTelemetry's own receivers.

The module also writes the two messages that the API answers with:
``ExportLogsServiceResponse`` and ``google.rpc.Status``.
"""

import struct
from collections.abc import Iterator
from enum import IntEnum
from typing import Final

from debuglens_api.otlp.model import (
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

MEDIA_TYPE: Final = "application/x-protobuf"


class _Wire(IntEnum):
    """Protobuf wire types (groups, long deprecated, are not supported)."""

    VARINT = 0
    FIXED64 = 1
    LENGTH_DELIMITED = 2
    FIXED32 = 5


_MAX_FIELD_NUMBER: Final = (1 << 29) - 1
_MAX_VARINT_SHIFT: Final = 63
_CONTINUATION: Final = 0x80
_PAYLOAD_BITS: Final = 0x7F
_UINT32_MASK: Final = 0xFFFF_FFFF
_UINT64_MASK: Final = 0xFFFF_FFFF_FFFF_FFFF
_INT64_SIGN: Final = 1 << 63
_UINT64_RANGE: Final = 1 << 64

_TRUNCATED: Final = "the body is not valid Protobuf (it ends in the middle of a field)"


def decode_logs_request(data: bytes, budget: Budget | None = None) -> LogsRequest:
    """Read an ``ExportLogsServiceRequest`` in the binary Protobuf encoding.

    Args:
        data: The request body, decompressed.
        budget: Limits on what is read; the module's defaults when omitted.

    Returns:
        The parts of the request that DebugLens uses.

    Raises:
        OtlpDecodeError: If the body is not a valid request.
        OtlpLimitError: If it holds too many records or values.
    """
    budget = Budget() if budget is None else budget
    resources = [
        _resource_logs(data, start, stop, budget)
        for number, wire, start, stop in _fields(data, 0, len(data))
        if number == 1 and wire == _Wire.LENGTH_DELIMITED
    ]
    return LogsRequest(resource_logs=tuple(resources))


def encode_export_response(rejected: int, error_message: str) -> bytes:
    """Write an ``ExportLogsServiceResponse``; empty when everything was accepted."""
    if not rejected and not error_message:
        return b""
    partial = b""
    if rejected:
        partial += _tag(1, _Wire.VARINT) + _varint(rejected)
    if error_message:
        partial += _length_delimited(2, error_message.encode("utf-8"))
    return _length_delimited(1, partial)


def encode_status(code: int, message: str) -> bytes:
    """Write a ``google.rpc.Status``, the body of OTLP/HTTP error responses."""
    status = b""
    if code:
        status += _tag(1, _Wire.VARINT) + _varint(code)
    if message:
        status += _length_delimited(2, message.encode("utf-8"))
    return status


# -- reading ------------------------------------------------------------------


def _fields(data: bytes, start: int, end: int) -> Iterator[tuple[int, int, int, int]]:
    """Yield ``(field number, wire type, a, b)`` for each field of one message.

    For length-delimited fields, ``data[a:b]`` holds the content; for the
    other wire types, ``a`` is the value and ``b`` is 0.
    """
    position = start
    while position < end:
        key, position = _read_varint(data, position, end)
        number = key >> 3
        wire = key & 7
        if not 0 < number <= _MAX_FIELD_NUMBER:
            raise OtlpDecodeError("the body is not valid Protobuf (a field number is invalid)")
        match wire:
            case _Wire.VARINT:
                value, position = _read_varint(data, position, end)
                yield number, wire, value, 0
            case _Wire.LENGTH_DELIMITED:
                length, position = _read_varint(data, position, end)
                stop = position + length
                if stop > end:
                    raise OtlpDecodeError(_TRUNCATED)
                yield number, wire, position, stop
                position = stop
            case _Wire.FIXED64 | _Wire.FIXED32:
                stop = position + (8 if wire == _Wire.FIXED64 else 4)
                if stop > end:
                    raise OtlpDecodeError(_TRUNCATED)
                yield number, wire, int.from_bytes(data[position:stop], "little"), 0
                position = stop
            case _:
                raise OtlpDecodeError("the body is not valid Protobuf (a wire type is unsupported)")


def _read_varint(data: bytes, position: int, end: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        if position >= end:
            raise OtlpDecodeError(_TRUNCATED)
        byte = data[position]
        position += 1
        result |= (byte & _PAYLOAD_BITS) << shift
        if not byte & _CONTINUATION:
            return result & _UINT64_MASK, position
        shift += 7
        if shift > _MAX_VARINT_SHIFT:
            raise OtlpDecodeError("the body is not valid Protobuf (a number is too long)")


def _text(data: bytes, start: int, stop: int) -> str:
    try:
        return data[start:stop].decode("utf-8")
    except UnicodeDecodeError:
        raise OtlpDecodeError("a text field is not valid UTF-8") from None


def _int64(value: int) -> int:
    return value - _UINT64_RANGE if value >= _INT64_SIGN else value


def _double(value: int) -> float:
    (number,) = struct.unpack("<d", value.to_bytes(8, "little"))
    return float(number)


def _resource_logs(data: bytes, start: int, end: int, budget: Budget) -> ResourceLogs:
    attributes: list[KeyValue] = []
    dropped = 0
    scopes: list[ScopeLogs] = []
    for number, wire, a, b in _fields(data, start, end):
        match number, wire:
            case 1, _Wire.LENGTH_DELIMITED:  # resource
                attributes, dropped = _resource(data, a, b, budget)
            case 2, _Wire.LENGTH_DELIMITED:  # scope_logs
                scopes.append(_scope_logs(data, a, b, budget))
            case _:  # schema_url, and fields this module does not know
                pass
    return ResourceLogs(
        attributes=tuple(attributes), dropped_attributes_count=dropped, scope_logs=tuple(scopes)
    )


def _resource(data: bytes, start: int, end: int, budget: Budget) -> tuple[list[KeyValue], int]:
    attributes: list[KeyValue] = []
    dropped = 0
    for number, wire, a, b in _fields(data, start, end):
        match number, wire:
            case 1, _Wire.LENGTH_DELIMITED:  # attributes
                attributes.append(_key_value(data, a, b, budget, 1))
            case 2, _Wire.VARINT:  # dropped_attributes_count
                dropped = a & _UINT32_MASK
            case _:  # entity_refs, and fields this module does not know
                pass
    return attributes, dropped


def _scope_logs(data: bytes, start: int, end: int, budget: Budget) -> ScopeLogs:
    name = version = ""
    attributes: list[KeyValue] = []
    dropped = 0
    records: list[LogRecord] = []
    for number, wire, a, b in _fields(data, start, end):
        match number, wire:
            case 1, _Wire.LENGTH_DELIMITED:  # scope
                name, version, attributes, dropped = _scope(data, a, b, budget)
            case 2, _Wire.LENGTH_DELIMITED:  # log_records
                budget.add_record()
                records.append(_log_record(data, a, b, budget))
            case _:  # schema_url, and fields this module does not know
                pass
    return ScopeLogs(
        scope_name=name,
        scope_version=version,
        scope_attributes=tuple(attributes),
        scope_dropped_attributes_count=dropped,
        log_records=tuple(records),
    )


def _scope(
    data: bytes, start: int, end: int, budget: Budget
) -> tuple[str, str, list[KeyValue], int]:
    name = version = ""
    attributes: list[KeyValue] = []
    dropped = 0
    for number, wire, a, b in _fields(data, start, end):
        match number, wire:
            case 1, _Wire.LENGTH_DELIMITED:
                name = _text(data, a, b)
            case 2, _Wire.LENGTH_DELIMITED:
                version = _text(data, a, b)
            case 3, _Wire.LENGTH_DELIMITED:
                attributes.append(_key_value(data, a, b, budget, 1))
            case 4, _Wire.VARINT:
                dropped = a & _UINT32_MASK
            case _:
                pass
    return name, version, attributes, dropped


def _log_record(data: bytes, start: int, end: int, budget: Budget) -> LogRecord:  # noqa: PLR0912
    time_unix_nano = observed_time_unix_nano = severity_number = dropped = flags = 0
    severity_text = event_name = ""
    body: AnyValue = None
    attributes: list[KeyValue] = []
    trace_id = span_id = b""
    for number, wire, a, b in _fields(data, start, end):
        match number, wire:
            case 1, _Wire.FIXED64:
                time_unix_nano = a
            case 2, _Wire.VARINT:  # an enum, sent as a 64-bit two's complement number
                severity_number = _int64(a)
            case 3, _Wire.LENGTH_DELIMITED:
                severity_text = _text(data, a, b)
            case 5, _Wire.LENGTH_DELIMITED:
                body = _any_value(data, a, b, budget, 1)
            case 6, _Wire.LENGTH_DELIMITED:
                attributes.append(_key_value(data, a, b, budget, 1))
            case 7, _Wire.VARINT:
                dropped = a & _UINT32_MASK
            case 8, _Wire.FIXED32:
                flags = a
            case 9, _Wire.LENGTH_DELIMITED:
                trace_id = data[a:b]
            case 10, _Wire.LENGTH_DELIMITED:
                span_id = data[a:b]
            case 11, _Wire.FIXED64:
                observed_time_unix_nano = a
            case 12, _Wire.LENGTH_DELIMITED:
                event_name = _text(data, a, b)
            case _:
                pass
    if trace_id and len(trace_id) != TRACE_ID_BYTES:
        raise OtlpDecodeError(f"a trace_id is not {TRACE_ID_BYTES} bytes long")
    if span_id and len(span_id) != SPAN_ID_BYTES:
        raise OtlpDecodeError(f"a span_id is not {SPAN_ID_BYTES} bytes long")
    return LogRecord(
        time_unix_nano=time_unix_nano,
        observed_time_unix_nano=observed_time_unix_nano,
        severity_number=severity_number,
        severity_text=severity_text,
        body=body,
        attributes=tuple(attributes),
        dropped_attributes_count=dropped,
        flags=flags,
        trace_id=trace_id,
        span_id=span_id,
        event_name=event_name,
    )


def _key_value(data: bytes, start: int, end: int, budget: Budget, depth: int) -> KeyValue:
    budget.add_value()
    key = ""
    value: AnyValue = None
    for number, wire, a, b in _fields(data, start, end):
        match number, wire:
            case 1, _Wire.LENGTH_DELIMITED:
                key = _text(data, a, b)
            case 2, _Wire.LENGTH_DELIMITED:
                value = _any_value(data, a, b, budget, depth)
            case _:
                pass
    return KeyValue(key=key, value=value)


def _any_value(data: bytes, start: int, end: int, budget: Budget, depth: int) -> AnyValue:
    budget.check_depth(depth)
    budget.add_value()
    value: AnyValue = None
    for number, wire, a, b in _fields(data, start, end):
        match number, wire:
            case 1, _Wire.LENGTH_DELIMITED:
                value = _text(data, a, b)
            case 2, _Wire.VARINT:
                value = a != 0
            case 3, _Wire.VARINT:
                value = _int64(a)
            case 4, _Wire.FIXED64:
                value = _double(a)
            case 5, _Wire.LENGTH_DELIMITED:
                value = ArrayValue(
                    values=tuple(
                        _any_value(data, x, y, budget, depth + 1)
                        for field, kind, x, y in _fields(data, a, b)
                        if field == 1 and kind == _Wire.LENGTH_DELIMITED
                    )
                )
            case 6, _Wire.LENGTH_DELIMITED:
                value = KeyValueList(
                    values=tuple(
                        _key_value(data, x, y, budget, depth + 1)
                        for field, kind, x, y in _fields(data, a, b)
                        if field == 1 and kind == _Wire.LENGTH_DELIMITED
                    )
                )
            case 7, _Wire.LENGTH_DELIMITED:
                value = data[a:b]
            case _:
                pass
    return value


# -- writing ------------------------------------------------------------------


def _varint(value: int) -> bytes:
    value &= _UINT64_MASK
    encoded = bytearray()
    while True:
        byte = value & _PAYLOAD_BITS
        value >>= 7
        if not value:
            encoded.append(byte)
            return bytes(encoded)
        encoded.append(byte | _CONTINUATION)


def _tag(number: int, wire: _Wire) -> bytes:
    return _varint(number << 3 | wire)


def _length_delimited(number: int, content: bytes) -> bytes:
    return _tag(number, _Wire.LENGTH_DELIMITED) + _varint(len(content)) + content
