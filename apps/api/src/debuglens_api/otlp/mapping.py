"""OTLP log records as DebugLens log events (ADR-018).

Every log record of an export request becomes one event of kind ``log`` from
the authenticated device:

- ``body`` becomes the message (other value types as compact JSON), the
  instrumentation scope's name the logger, and the semantic-convention
  attributes ``exception.type``, ``exception.message``, and
  ``exception.stacktrace`` the exception;
- ``severity_number`` sets the severity (``severity_text`` when the number is
  unspecified), ``time_unix_nano`` the time of occurrence and
  ``observed_time_unix_nano`` the time of observation;
- ``trace_id`` and ``span_id`` become the event's correlation;
- the record's attributes, then its scope's, then its resource's become the
  event's attributes, with names lowercased and made dotted names;
  ``service.name`` also becomes the source's component and the
  ``telemetry.sdk.*`` attributes its SDK;
- the event id is derived from the request's content and the record's
  position in it, so that a retried request is stored once.

Values longer than the event contract allows are truncated, as the SDK does,
and the SDK's default redaction removes secrets and e-mail addresses before
the event is stored. A record whose resource names another device in
``device.id`` is rejected, as is one that does not fit into an event.
"""

import base64
import hashlib
import json
import math
import re
import struct
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final
from uuid import UUID

from debuglens import (
    AttributeValue,
    Correlation,
    Event,
    EventValidationError,
    ExceptionInfo,
    LogPayload,
    Redactor,
    SdkInfo,
    Severity,
    Source,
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

DEFAULT_EVENT_NAME: Final = "otel.log"
"""The name of events whose record has no usable ``event_name``."""

EMPTY_BODY: Final = "(no log body)"
"""The message of events whose record has an empty body."""

# Limits of the event contract (schemas/event-v1.schema.json), used to
# truncate values before the SDK validates the event.
# tests/test_otlp_contract.py fails if they differ from the schema.
MAX_NAME_LENGTH: Final = 128
MAX_IDENTIFIER_LENGTH: Final = 128
MAX_SDK_VERSION_LENGTH: Final = 64
MAX_ATTRIBUTES: Final = 64
MAX_ATTRIBUTE_STRING_LENGTH: Final = 1024
MAX_MESSAGE_LENGTH: Final = 8192
MAX_EXCEPTION_TYPE_LENGTH: Final = 256
MAX_EXCEPTION_MESSAGE_LENGTH: Final = 2048
MAX_STACKTRACE_LENGTH: Final = 16384

DROPPED_ATTRIBUTES: Final = "otel.dropped_attributes_count"
"""Attributes of the record, its scope, or its resource that the event lacks."""

_DEVICE_ID: Final = "device.id"
_SERVICE_NAME: Final = "service.name"
_UNKNOWN_SERVICE: Final = "unknown_service"
_EXCEPTION_TYPE: Final = "exception.type"
_EXCEPTION_MESSAGE: Final = "exception.message"
_EXCEPTION_STACKTRACE: Final = "exception.stacktrace"
_EXCEPTION_KEYS: Final = frozenset({_EXCEPTION_TYPE, _EXCEPTION_MESSAGE, _EXCEPTION_STACKTRACE})

_DOTTED_NAME: Final = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*")
_NOT_NAME_CHARACTER: Final = re.compile(r"[^a-z0-9_.]")
_IDENTIFIER: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/-]*")
_NOT_IDENTIFIER_CHARACTER: Final = re.compile(r"[^A-Za-z0-9._:@/-]")
_IDENTIFIER_PUNCTUATION: Final = "._:@/-"
_REPLACEMENT: Final = chr(0xFFFD)
_SURROGATES: Final = re.compile(f"[{chr(0xD800)}-{chr(0xDFFF)}]")

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_NANOSECONDS_PER_MICROSECOND: Final = 1000
_ID_DOMAIN: Final = b"debuglens-otlp-logs-v1\x00"

_SEVERITY_BY_NUMBER: Final[tuple[Severity, ...]] = (
    *(Severity.DEBUG,) * 8,  # 1-8: TRACE, DEBUG
    Severity.INFO,  # 9: INFO
    *(Severity.NOTICE,) * 3,  # 10-12: INFO2-INFO4 (syslog's notice is INFO2)
    *(Severity.WARNING,) * 4,  # 13-16: WARN
    *(Severity.ERROR,) * 4,  # 17-20: ERROR
    *(Severity.CRITICAL,) * 4,  # 21-24: FATAL
)
_SEVERITY_BY_TEXT: Final = {
    "trace": Severity.DEBUG,
    "debug": Severity.DEBUG,
    "dbg": Severity.DEBUG,
    "info": Severity.INFO,
    "information": Severity.INFO,
    "informational": Severity.INFO,
    "notice": Severity.NOTICE,
    "warn": Severity.WARNING,
    "warning": Severity.WARNING,
    "err": Severity.ERROR,
    "error": Severity.ERROR,
    "crit": Severity.CRITICAL,
    "critical": Severity.CRITICAL,
    "alert": Severity.CRITICAL,
    "emerg": Severity.CRITICAL,
    "emergency": Severity.CRITICAL,
    "fatal": Severity.CRITICAL,
}

_MAX_REASONS: Final = 5


@dataclass(frozen=True, slots=True)
class RejectedRecord:
    """A log record that cannot be stored, and why (never its content)."""

    reason: str


MappedRecord = Event | RejectedRecord


def map_request(
    request: LogsRequest,
    *,
    device_id: str,
    request_digest: bytes,
    received_at: datetime,
    redactor: Redactor | None = None,
) -> list[MappedRecord]:
    """Turn every log record of a request into an event, in request order.

    Args:
        request: The decoded export request.
        device_id: The authenticated device, the source of every event.
        request_digest: SHA-256 of the decompressed request body, from which
            the event ids are derived.
        received_at: When the request arrived; the time of records that have
            no timestamp at all.
        redactor: Redaction applied to every event; the SDK's defaults when
            omitted.

    Returns:
        One event, or the reason it was rejected, per log record.
    """
    redactor = Redactor() if redactor is None else redactor
    mapped: list[MappedRecord] = []
    for resource_index, resource in enumerate(request.resource_logs):
        claimed = _string_attribute(resource.attributes, _DEVICE_ID)
        foreign = claimed is not None and claimed != device_id
        source = None if foreign else _source(device_id, resource)
        for scope_index, scope in enumerate(resource.scope_logs):
            for record_index, record in enumerate(scope.log_records):
                if source is None:
                    mapped.append(
                        RejectedRecord(
                            "the resource's device.id attribute names another device than the "
                            "token's"
                        )
                    )
                    continue
                event_id = derive_event_id(
                    device_id, request_digest, (resource_index, scope_index, record_index)
                )
                mapped.append(
                    _map_record(record, scope, resource, source, event_id, received_at, redactor)
                )
    return mapped


def derive_event_id(device_id: str, request_digest: bytes, position: tuple[int, int, int]) -> UUID:
    """The id of the event made from the log record at ``position``.

    A UUIDv8 (RFC 9562) made of SHA-256 over the device, the request's
    digest, and the record's position, so that resending a request yields
    the same ids and the API stores its records once.
    """
    digest = hashlib.sha256(
        _ID_DOMAIN
        + device_id.encode("utf-8")
        + b"\x00"
        + request_digest
        + struct.pack(">III", *position)
    ).digest()
    raw = bytearray(digest[:16])
    raw[6] = (raw[6] & 0x0F) | 0x80  # version 8
    raw[8] = (raw[8] & 0x3F) | 0x80  # the RFC 9562 variant
    return UUID(bytes=bytes(raw))


def summarize_rejections(reasons: Iterable[str]) -> str:
    """One human-readable line for OTLP's ``error_message``; empty if none."""
    counts = Counter(reasons)
    total = sum(counts.values())
    if not total:
        return ""
    noun = "log record was" if total == 1 else "log records were"
    listed = [f"{reason} ({count})" for reason, count in counts.most_common(_MAX_REASONS)]
    if len(counts) > _MAX_REASONS:
        listed.append(f"and {len(counts) - _MAX_REASONS} more reasons")
    return f"{total} {noun} rejected: " + "; ".join(listed)


def severity_of(severity_number: int, severity_text: str) -> Severity:
    """The DebugLens severity of a record's ``severity_number`` and ``severity_text``."""
    if 1 <= severity_number <= len(_SEVERITY_BY_NUMBER):
        return _SEVERITY_BY_NUMBER[severity_number - 1]
    word = severity_text.strip().lower().rstrip("0123456789")
    return _SEVERITY_BY_TEXT.get(word, Severity.INFO)


# -- one record ---------------------------------------------------------------


def _map_record(
    record: LogRecord,
    scope: ScopeLogs,
    resource: ResourceLogs,
    source: Source,
    event_id: UUID,
    received_at: datetime,
    redactor: Redactor,
) -> MappedRecord:
    name, original_name = _event_name(record)
    logger = _identifier(scope.scope_name)
    occurred_at = _time(record.time_unix_nano)
    observed_at = _time(record.observed_time_unix_nano)
    if occurred_at is None:
        occurred_at, observed_at = observed_at or received_at, None
    meta: list[tuple[str, AttributeValue]] = []
    if record.severity_number:
        meta.append(("otel.severity_number", record.severity_number))
    if record.severity_text:
        meta.append(("otel.severity_text", _text(record.severity_text)))
    if original_name is not None:
        meta.append(("otel.event_name", _text(original_name)))
    if scope.scope_name and scope.scope_name != logger:
        meta.append(("otel.scope.name", _text(scope.scope_name)))
    if scope.scope_version:
        meta.append(("otel.scope.version", _text(scope.scope_version)))
    try:
        exception = _exception(record.attributes)
        skipped = _EXCEPTION_KEYS if exception is not None else frozenset()
        event = Event(
            name=name,
            source=source,
            payload=LogPayload(message=_message(record.body), logger=logger, exception=exception),
            severity=severity_of(record.severity_number, record.severity_text),
            occurred_at=occurred_at,
            observed_at=observed_at,
            attributes=_attributes(meta, record, scope, resource, skipped),
            correlation=_correlation(record),
            event_id=event_id,
        )
        return redactor.redact(event)
    except EventValidationError as error:
        problems = "; ".join(
            f"{issue.path} {issue.message}" if issue.path else issue.message
            for issue in error.issues
        )
        return RejectedRecord(f"the log record does not fit into an event ({problems})")


def _event_name(record: LogRecord) -> tuple[str, str | None]:
    """The event's name, and the record's own event name when it differs."""
    original = record.event_name or _string_attribute(record.attributes, "event.name") or ""
    if not original:
        return DEFAULT_EVENT_NAME, None
    name = _dotted_name(original)
    if name is None:
        return DEFAULT_EVENT_NAME, original
    return name, None if name == original else original


def _message(body: AnyValue) -> str:
    text = "" if body is None else _text_of(body)
    return _fit(_clean(text), MAX_MESSAGE_LENGTH) or EMPTY_BODY


def _exception(attributes: Sequence[KeyValue]) -> ExceptionInfo | None:
    values = {
        item.key: item.value
        for item in attributes
        if item.key in _EXCEPTION_KEYS and item.value is not None
    }
    exception_type = values.get(_EXCEPTION_TYPE)
    if exception_type is None:
        return None
    type_text = _fit(_clean(_text_of(exception_type)), MAX_EXCEPTION_TYPE_LENGTH)
    if not type_text:
        return None
    message = values.get(_EXCEPTION_MESSAGE)
    stacktrace = values.get(_EXCEPTION_STACKTRACE)
    return ExceptionInfo(
        type=type_text,
        message=None
        if message is None
        else _fit(_clean(_text_of(message)), MAX_EXCEPTION_MESSAGE_LENGTH),
        stacktrace=None
        if stacktrace is None
        else _fit(_clean(_text_of(stacktrace)), MAX_STACKTRACE_LENGTH),
    )


def _attributes(
    meta: Sequence[tuple[str, AttributeValue]],
    record: LogRecord,
    scope: ScopeLogs,
    resource: ResourceLogs,
    skipped: frozenset[str],
) -> dict[str, AttributeValue]:
    """Meta attributes, then the record's, the scope's, and the resource's attributes.

    The first value of a name wins. Attributes whose names cannot become
    dotted names, and those beyond the contract's limit, are counted in
    :data:`DROPPED_ATTRIBUTES` together with those the sender dropped.
    """
    dropped = (
        record.dropped_attributes_count
        + scope.scope_dropped_attributes_count
        + resource.dropped_attributes_count
    )
    collected: dict[str, AttributeValue] = dict(meta)
    sources = (
        (item for item in record.attributes if item.key not in skipped),
        scope.scope_attributes,
        resource.attributes,
    )
    for items in sources:
        for item in items:
            value = _attribute_value(item.value)
            if value is None:
                continue
            name = _dotted_name(item.key)
            if name is None:
                dropped += 1
            elif name not in collected:
                collected[name] = value
    collected.pop(DROPPED_ATTRIBUTES, None)
    if len(collected) > MAX_ATTRIBUTES or (dropped and len(collected) == MAX_ATTRIBUTES):
        kept = MAX_ATTRIBUTES - 1
        dropped += len(collected) - kept
        collected = dict(list(collected.items())[:kept])
    if dropped:
        collected[DROPPED_ATTRIBUTES] = dropped
    return collected


def _correlation(record: LogRecord) -> Correlation | None:
    trace_id = record.trace_id.hex() if any(record.trace_id) else None
    span_id = record.span_id.hex() if any(record.span_id) else None
    if trace_id is None and span_id is None:
        return None
    return Correlation(trace_id=trace_id, span_id=span_id)


def _source(device_id: str, resource: ResourceLogs) -> Source:
    service = _string_attribute(resource.attributes, _SERVICE_NAME)
    component = None
    if service is not None and not service.startswith(_UNKNOWN_SERVICE):
        component = _identifier(service)
    return Source(device_id=device_id, component=component, sdk=_sdk(resource.attributes))


def _sdk(attributes: Sequence[KeyValue]) -> SdkInfo | None:
    name = _string_attribute(attributes, "telemetry.sdk.name")
    version = _string_attribute(attributes, "telemetry.sdk.version")
    if not name or not version:
        return None
    language = _string_attribute(attributes, "telemetry.sdk.language")
    identifier = _identifier(f"{name}-{language}" if language else name)
    version = _fit(_clean(version), MAX_SDK_VERSION_LENGTH)
    if identifier is None:
        return None
    return SdkInfo(name=identifier, version=version)


# -- values -------------------------------------------------------------------


def _string_attribute(attributes: Sequence[KeyValue], key: str) -> str | None:
    """The first string value of ``key``; other values as text."""
    for item in attributes:
        if item.key == key and item.value is not None:
            return _text_of(item.value)
    return None


def _attribute_value(value: AnyValue) -> AttributeValue | None:
    match value:
        case None:
            return None
        case bool() | int():
            return value
        case float():
            return value if math.isfinite(value) else _float_text(value)
        case str():
            return _text(value)
        case _:
            return _text(_text_of(value))


def _text_of(value: AnyValue) -> str:
    """A value as text: strings as they are, everything else as compact JSON."""
    match value:
        case str():
            return value
        case float():
            return _float_text(value)
        case bytes():
            return base64.b64encode(value).decode("ascii")
        case _:
            return json.dumps(_plain(value), ensure_ascii=False, separators=(",", ":"))


def _plain(value: AnyValue) -> object:
    """A value as JSON-compatible data (bytes as base64, non-finite numbers as text)."""
    match value:
        case float() if not math.isfinite(value):
            return _float_text(value)
        case bytes():
            return base64.b64encode(value).decode("ascii")
        case ArrayValue():
            return [_plain(item) for item in value.values]
        case KeyValueList():
            return {item.key: _plain(item.value) for item in value.values}
        case _:
            return value


def _float_text(value: float) -> str:
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    return json.dumps(value)


def _text(value: str) -> str:
    """Attribute text: cleaned and truncated to the contract's limit."""
    return _fit(_clean(value), MAX_ATTRIBUTE_STRING_LENGTH)


def _clean(text: str) -> str:
    """Replace the characters that event text cannot contain."""
    return _SURROGATES.sub(_REPLACEMENT, text.replace("\x00", _REPLACEMENT))


def _fit(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit]


def _dotted_name(text: str) -> str | None:
    """``text`` as a dotted lowercase name, or None if it cannot be one."""
    name = _NOT_NAME_CHARACTER.sub("_", text.lower())
    if len(name) > MAX_NAME_LENGTH or _DOTTED_NAME.fullmatch(name) is None:
        return None
    return name


def _identifier(text: str) -> str | None:
    """``text`` as an identifier (letters, digits, and ``._:@/-``), or None."""
    cleaned = _NOT_IDENTIFIER_CHARACTER.sub("_", text).lstrip(_IDENTIFIER_PUNCTUATION + "_")
    cleaned = cleaned[:MAX_IDENTIFIER_LENGTH]
    return cleaned if _IDENTIFIER.fullmatch(cleaned) else None


def _time(nanoseconds: int) -> datetime | None:
    """A Unix time in nanoseconds as a datetime (microsecond precision); 0 is unknown."""
    if nanoseconds <= 0:
        return None
    return _EPOCH + timedelta(microseconds=nanoseconds // _NANOSECONDS_PER_MICROSECOND)
