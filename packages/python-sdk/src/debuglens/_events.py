"""The event model: reference implementation of the event contract v1.0.

Every class in this module validates itself on construction. An existing
:class:`Event` therefore always conforms to ``schemas/event-v1.schema.json``
and to the additional rules in ``docs/api/contracts.md``. Parsing
(:meth:`Event.from_json`, :meth:`Event.from_dict`) treats input as untrusted
and reports every problem it finds, not only the first.

Field rules live in one ``_check_*`` function per type, shared by
construction (``__post_init__``) and parsing (``_parse_*``).
"""

import json
import re
import traceback
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import ClassVar, Final, NoReturn, Self, TypeAlias, cast
from uuid import UUID

from debuglens import _limits
from debuglens._errors import EventValidationError, ValidationIssue
from debuglens._ids import new_event_id
from debuglens._time import format_timestamp, parse_timestamp, utc_now
from debuglens._validation import (
    AttributeValue,
    IssueCollector,
    check_dotted_name,
    check_identifier,
    check_number,
    check_string,
    check_timestamp,
    check_uuid,
    child,
    coerce_enum,
    freeze_attributes,
)
from debuglens._version import __version__

JsonValue: TypeAlias = "str | int | float | bool | list[JsonValue] | dict[str, JsonValue] | None"
JsonObject: TypeAlias = dict[str, JsonValue]

SDK_NAME: Final = "debuglens-python"
"""Name this SDK records in ``source.sdk.name``."""


class EventKind(StrEnum):
    """Evidence category of an event, determined by its payload type."""

    TELEMETRY = "telemetry"
    LOG = "log"
    SECURITY = "security"


class Severity(StrEnum):
    """Severity at the source, using RFC 5424 style levels."""

    DEBUG = "debug"
    INFO = "info"
    NOTICE = "notice"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class SecurityCategory(StrEnum):
    """Category of a security-relevant observation."""

    AUTHENTICATION = "authentication"
    AUTHORIZATION = "authorization"
    NETWORK = "network"
    INTEGRITY = "integrity"
    CONFIGURATION = "configuration"
    MALWARE = "malware"
    OTHER = "other"


class SecurityOutcome(StrEnum):
    """Outcome of the action described by a security event."""

    SUCCESS = "success"
    FAILURE = "failure"
    UNKNOWN = "unknown"


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

_MISSING: Final = object()
"""Marks a member that is absent, or null and therefore already reported."""


def _given(value: object) -> bool:
    """Whether an optional value was provided."""
    return value is not None and value is not _MISSING


def _fit(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit]


def _clean_text(text: str) -> str:
    """Replace characters that event text cannot contain."""
    text = text.replace("\x00", "�")
    return text.encode("utf-8", "replace").decode("utf-8")


def _check_hex_id(
    issues: IssueCollector, path: str, value: object, *, pattern: re.Pattern[str], all_zero: str
) -> None:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        issues.add(path, f"must be {len(all_zero)} lowercase hexadecimal characters")
    elif value == all_zero:
        issues.add(path, "must not be all zeros (invalid in W3C Trace Context)")


def _check_instance(
    issues: IssueCollector, path: str, value: object, expected: type | tuple[type, ...], name: str
) -> None:
    """Defensive runtime type check for nested objects passed by callers."""
    if not isinstance(value, expected):
        issues.add(path, f"must be {name}")


def _read_object(
    issues: IssueCollector,
    path: str,
    value: object,
    *,
    required: Sequence[str],
    optional: Sequence[str] = (),
) -> Mapping[str, object] | None:
    """Check that ``value`` is a JSON object with only the allowed members."""
    if not isinstance(value, Mapping):
        issues.add(path, "must be a JSON object")
        return None
    allowed = {*required, *optional}
    for key, item in value.items():
        if not isinstance(key, str):
            issues.add(path, "member names must be strings")
        elif key not in allowed:
            issues.add(child(path, key), "is not defined by event contract v1.0")
        elif item is None:
            issues.add(child(path, key), "must not be null (omit optional members instead)")
    for key in required:
        if key not in value:
            issues.add(child(path, key), "is required")
    return value


def _member(fields: Mapping[str, object], key: str) -> object:
    """A member's value, or ``_MISSING`` if it is absent or null (already reported)."""
    value = fields.get(key)
    return _MISSING if value is None else value


def _parse_uuid(issues: IssueCollector, path: str, value: object) -> UUID | None:
    if not isinstance(value, str) or _limits.UUID_TEXT.fullmatch(value) is None:
        issues.add(path, "must be a UUID in canonical lowercase form")
        return None
    return UUID(value)


def _parse_time(issues: IssueCollector, path: str, value: object) -> datetime | None:
    if not isinstance(value, str):
        issues.add(path, "must be a string")
        return None
    try:
        return parse_timestamp(value)
    except ValueError as error:
        issues.add(path, str(error))
        return None


# ---------------------------------------------------------------------------
# Envelope parts
# ---------------------------------------------------------------------------


def _check_sdk_info(issues: IssueCollector, path: str, *, name: object, version: object) -> None:
    if name is not _MISSING:
        check_identifier(issues, child(path, "name"), name)
    if version is not _MISSING:
        check_string(
            issues, child(path, "version"), version, max_length=_limits.MAX_SDK_VERSION_LENGTH
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class SdkInfo:
    """The DebugLens SDK that produced an event.

    Attributes:
        name: SDK identifier, for example ``debuglens-python``.
        version: SDK version.
    """

    name: str
    version: str

    def __post_init__(self) -> None:
        issues = IssueCollector()
        _check_sdk_info(issues, "", name=self.name, version=self.version)
        issues.raise_if_any()

    @classmethod
    def current(cls) -> Self:
        """Describe this SDK (``debuglens-python`` and its version)."""
        return cls(name=SDK_NAME, version=__version__)

    def to_dict(self) -> JsonObject:
        """Return the JSON object representation."""
        return {"name": self.name, "version": self.version}


def _parse_sdk_info(issues: IssueCollector, path: str, value: object) -> SdkInfo | None:
    start = len(issues)
    fields = _read_object(issues, path, value, required=("name", "version"))
    if fields is None:
        return None
    _check_sdk_info(issues, path, name=_member(fields, "name"), version=_member(fields, "version"))
    if len(issues) > start:
        return None
    return SdkInfo(name=cast("str", fields["name"]), version=cast("str", fields["version"]))


def _check_source(
    issues: IssueCollector, path: str, *, device_id: object, component: object
) -> None:
    if device_id is not _MISSING:
        check_identifier(issues, child(path, "device_id"), device_id)
    if _given(component):
        check_identifier(issues, child(path, "component"), component)


@dataclass(frozen=True, kw_only=True, slots=True)
class Source:
    """Where an event originated.

    Attributes:
        device_id: Stable, operator-assigned device identifier. Never a
            personal name or other personal data.
        component: Software component on the device, for example ``firmware``.
        sdk: The SDK that produced the event. Defaults to this SDK; pass
            ``None`` to omit it.
    """

    device_id: str
    component: str | None = None
    sdk: SdkInfo | None = field(default_factory=SdkInfo.current)

    def __post_init__(self) -> None:
        issues = IssueCollector()
        _check_source(issues, "", device_id=self.device_id, component=self.component)
        sdk: object = self.sdk
        if sdk is not None:
            _check_instance(issues, "/sdk", sdk, SdkInfo, "an SdkInfo or None")
        issues.raise_if_any()

    def to_dict(self) -> JsonObject:
        """Return the JSON object representation."""
        data: JsonObject = {"device_id": self.device_id}
        if self.component is not None:
            data["component"] = self.component
        if self.sdk is not None:
            data["sdk"] = self.sdk.to_dict()
        return data


def _parse_source(issues: IssueCollector, path: str, value: object) -> Source | None:
    start = len(issues)
    fields = _read_object(
        issues, path, value, required=("device_id",), optional=("component", "sdk")
    )
    if fields is None:
        return None
    sdk_value = _member(fields, "sdk")
    sdk = _parse_sdk_info(issues, child(path, "sdk"), sdk_value) if _given(sdk_value) else None
    _check_source(
        issues, path, device_id=_member(fields, "device_id"), component=_member(fields, "component")
    )
    if len(issues) > start:
        return None
    return Source(
        device_id=cast("str", fields["device_id"]),
        component=cast("str | None", fields.get("component")),
        sdk=sdk,
    )


def _check_correlation(
    issues: IssueCollector, path: str, *, trace_id: object, span_id: object
) -> None:
    if _given(trace_id):
        _check_hex_id(
            issues,
            child(path, "trace_id"),
            trace_id,
            pattern=_limits.TRACE_ID,
            all_zero=_limits.INVALID_TRACE_ID,
        )
    if _given(span_id):
        _check_hex_id(
            issues,
            child(path, "span_id"),
            span_id,
            pattern=_limits.SPAN_ID,
            all_zero=_limits.INVALID_SPAN_ID,
        )


_EMPTY_CORRELATION: Final = "must set at least one of trace_id, span_id, or parent_event_id"


@dataclass(frozen=True, kw_only=True, slots=True)
class Correlation:
    """Identifiers that link an event to related evidence (at least one is required).

    Attributes:
        trace_id: W3C Trace Context trace id: 32 lowercase hex characters.
        span_id: W3C Trace Context span id: 16 lowercase hex characters.
        parent_event_id: Event that caused or preceded this one.
    """

    trace_id: str | None = None
    span_id: str | None = None
    parent_event_id: UUID | None = None

    def __post_init__(self) -> None:
        issues = IssueCollector()
        _check_correlation(issues, "", trace_id=self.trace_id, span_id=self.span_id)
        if self.parent_event_id is not None:
            check_uuid(issues, "/parent_event_id", self.parent_event_id)
        if self.trace_id is None and self.span_id is None and self.parent_event_id is None:
            issues.add("", _EMPTY_CORRELATION)
        issues.raise_if_any()

    def to_dict(self) -> JsonObject:
        """Return the JSON object representation."""
        data: JsonObject = {}
        if self.trace_id is not None:
            data["trace_id"] = self.trace_id
        if self.span_id is not None:
            data["span_id"] = self.span_id
        if self.parent_event_id is not None:
            data["parent_event_id"] = str(self.parent_event_id)
        return data


def _parse_correlation(issues: IssueCollector, path: str, value: object) -> Correlation | None:
    start = len(issues)
    fields = _read_object(
        issues, path, value, required=(), optional=("trace_id", "span_id", "parent_event_id")
    )
    if fields is None:
        return None
    if not fields:
        issues.add(path, _EMPTY_CORRELATION)
    parent_value = _member(fields, "parent_event_id")
    parent = (
        _parse_uuid(issues, child(path, "parent_event_id"), parent_value)
        if _given(parent_value)
        else None
    )
    _check_correlation(
        issues, path, trace_id=_member(fields, "trace_id"), span_id=_member(fields, "span_id")
    )
    if len(issues) > start:
        return None
    return Correlation(
        trace_id=cast("str | None", fields.get("trace_id")),
        span_id=cast("str | None", fields.get("span_id")),
        parent_event_id=parent,
    )


# ---------------------------------------------------------------------------
# Payloads
# ---------------------------------------------------------------------------


def _check_telemetry(
    issues: IssueCollector, path: str, *, metric: object, value: object, unit: object
) -> None:
    if metric is not _MISSING:
        check_dotted_name(issues, child(path, "metric"), metric)
    if value is not _MISSING:
        check_number(issues, child(path, "value"), value)
    if _given(unit):
        check_string(issues, child(path, "unit"), unit, max_length=_limits.MAX_UNIT_LENGTH)


@dataclass(frozen=True, kw_only=True, slots=True)
class TelemetryPayload:
    """A single numeric measurement (event kind ``telemetry``).

    Attributes:
        metric: Dotted lowercase metric name, for example ``temperature``.
        value: The measured value; must be finite.
        unit: Unit of measure; UCUM codes are recommended (``Cel``, ``%``, ``ms``).
    """

    KIND: ClassVar[EventKind] = EventKind.TELEMETRY

    metric: str
    value: int | float
    unit: str | None = None

    def __post_init__(self) -> None:
        issues = IssueCollector()
        _check_telemetry(issues, "", metric=self.metric, value=self.value, unit=self.unit)
        issues.raise_if_any()

    def to_dict(self) -> JsonObject:
        """Return the JSON object representation."""
        data: JsonObject = {"metric": self.metric, "value": self.value}
        if self.unit is not None:
            data["unit"] = self.unit
        return data


def _parse_telemetry(issues: IssueCollector, path: str, value: object) -> TelemetryPayload | None:
    start = len(issues)
    fields = _read_object(issues, path, value, required=("metric", "value"), optional=("unit",))
    if fields is None:
        return None
    _check_telemetry(
        issues,
        path,
        metric=_member(fields, "metric"),
        value=_member(fields, "value"),
        unit=_member(fields, "unit"),
    )
    if len(issues) > start:
        return None
    return TelemetryPayload(
        metric=cast("str", fields["metric"]),
        value=cast("int | float", fields["value"]),
        unit=cast("str | None", fields.get("unit")),
    )


def _check_exception(
    issues: IssueCollector, path: str, *, type_: object, message: object, stacktrace: object
) -> None:
    if type_ is not _MISSING:
        check_string(
            issues, child(path, "type"), type_, max_length=_limits.MAX_EXCEPTION_TYPE_LENGTH
        )
    if _given(message):
        check_string(
            issues,
            child(path, "message"),
            message,
            min_length=0,
            max_length=_limits.MAX_EXCEPTION_MESSAGE_LENGTH,
        )
    if _given(stacktrace):
        check_string(
            issues,
            child(path, "stacktrace"),
            stacktrace,
            min_length=0,
            max_length=_limits.MAX_STACKTRACE_LENGTH,
        )


@dataclass(frozen=True, kw_only=True, slots=True)
class ExceptionInfo:
    """An exception attached to a log entry.

    Attributes:
        type: Exception type, for example ``TimeoutError`` or ``app.errors.SensorError``.
        message: Exception message (may be empty).
        stacktrace: Formatted stack trace.
    """

    type: str
    message: str | None = None
    stacktrace: str | None = None

    def __post_init__(self) -> None:
        issues = IssueCollector()
        _check_exception(
            issues, "", type_=self.type, message=self.message, stacktrace=self.stacktrace
        )
        issues.raise_if_any()

    @classmethod
    def from_exception(cls, error: BaseException, *, include_stacktrace: bool = True) -> Self:
        """Describe a caught exception, truncated to the contract's limits.

        Long stack traces keep their end, where the failure is. Characters
        that event text cannot contain (NUL, unpaired surrogates) are
        replaced. Exception messages may contain secrets: pass the resulting
        event through a :class:`~debuglens.Redactor` before it leaves the
        process.
        """
        error_type = type(error)
        module = error_type.__module__
        qualified = (
            error_type.__qualname__
            if module == "builtins"
            else f"{module}.{error_type.__qualname__}"
        )
        stacktrace = None
        if include_stacktrace:
            text = _clean_text("".join(traceback.format_exception(error)))
            stacktrace = text[-_limits.MAX_STACKTRACE_LENGTH :]
        return cls(
            type=_fit(_clean_text(qualified), _limits.MAX_EXCEPTION_TYPE_LENGTH),
            message=_fit(_clean_text(str(error)), _limits.MAX_EXCEPTION_MESSAGE_LENGTH),
            stacktrace=stacktrace,
        )

    def to_dict(self) -> JsonObject:
        """Return the JSON object representation."""
        data: JsonObject = {"type": self.type}
        if self.message is not None:
            data["message"] = self.message
        if self.stacktrace is not None:
            data["stacktrace"] = self.stacktrace
        return data


def _parse_exception(issues: IssueCollector, path: str, value: object) -> ExceptionInfo | None:
    start = len(issues)
    fields = _read_object(
        issues, path, value, required=("type",), optional=("message", "stacktrace")
    )
    if fields is None:
        return None
    _check_exception(
        issues,
        path,
        type_=_member(fields, "type"),
        message=_member(fields, "message"),
        stacktrace=_member(fields, "stacktrace"),
    )
    if len(issues) > start:
        return None
    return ExceptionInfo(
        type=cast("str", fields["type"]),
        message=cast("str | None", fields.get("message")),
        stacktrace=cast("str | None", fields.get("stacktrace")),
    )


def _check_log(issues: IssueCollector, path: str, *, message: object, logger: object) -> None:
    if message is not _MISSING:
        check_string(issues, child(path, "message"), message, max_length=_limits.MAX_MESSAGE_LENGTH)
    if _given(logger):
        check_identifier(issues, child(path, "logger"), logger)


@dataclass(frozen=True, kw_only=True, slots=True)
class LogPayload:
    """A single application log entry (event kind ``log``).

    Attributes:
        message: The log message (1 to 8192 characters).
        logger: Name of the logger that produced it.
        exception: Exception details, if the entry describes a failure.
    """

    KIND: ClassVar[EventKind] = EventKind.LOG

    message: str
    logger: str | None = None
    exception: ExceptionInfo | None = None

    def __post_init__(self) -> None:
        issues = IssueCollector()
        _check_log(issues, "", message=self.message, logger=self.logger)
        exception: object = self.exception
        if exception is not None:
            _check_instance(
                issues, "/exception", exception, ExceptionInfo, "an ExceptionInfo or None"
            )
        issues.raise_if_any()

    def to_dict(self) -> JsonObject:
        """Return the JSON object representation."""
        data: JsonObject = {"message": self.message}
        if self.logger is not None:
            data["logger"] = self.logger
        if self.exception is not None:
            data["exception"] = self.exception.to_dict()
        return data


def _parse_log(issues: IssueCollector, path: str, value: object) -> LogPayload | None:
    start = len(issues)
    fields = _read_object(
        issues, path, value, required=("message",), optional=("logger", "exception")
    )
    if fields is None:
        return None
    exception_value = _member(fields, "exception")
    exception = (
        _parse_exception(issues, child(path, "exception"), exception_value)
        if _given(exception_value)
        else None
    )
    _check_log(issues, path, message=_member(fields, "message"), logger=_member(fields, "logger"))
    if len(issues) > start:
        return None
    return LogPayload(
        message=cast("str", fields["message"]),
        logger=cast("str | None", fields.get("logger")),
        exception=exception,
    )


def _check_security(
    issues: IssueCollector,
    path: str,
    *,
    category: object,
    action: object,
    outcome: object,
    actor: object,
    target: object,
) -> tuple[SecurityCategory | None, SecurityOutcome | None]:
    coerced_category = (
        coerce_enum(issues, child(path, "category"), category, SecurityCategory)
        if category is not _MISSING
        else None
    )
    if action is not _MISSING:
        check_dotted_name(issues, child(path, "action"), action)
    coerced_outcome = (
        coerce_enum(issues, child(path, "outcome"), outcome, SecurityOutcome)
        if outcome is not _MISSING
        else None
    )
    if _given(actor):
        check_identifier(issues, child(path, "actor"), actor)
    if _given(target):
        check_identifier(issues, child(path, "target"), target)
    return coerced_category, coerced_outcome


@dataclass(frozen=True, kw_only=True, slots=True)
class SecurityPayload:
    """A security-relevant observation (event kind ``security``).

    It describes what happened and is never an instruction to act.

    Attributes:
        category: Area of the observation, for example ``authentication``.
            Strings are accepted and converted.
        action: What was attempted, as a dotted lowercase name (``login``).
        outcome: ``success``, ``failure``, or ``unknown``. Strings are
            accepted and converted.
        actor: Pseudonymous identifier of the acting principal. Never a raw
            username, e-mail address, or IP address.
        target: Resource or service that was acted upon.
    """

    KIND: ClassVar[EventKind] = EventKind.SECURITY

    category: SecurityCategory
    action: str
    outcome: SecurityOutcome
    actor: str | None = None
    target: str | None = None

    def __post_init__(self) -> None:
        issues = IssueCollector()
        category, outcome = _check_security(
            issues,
            "",
            category=self.category,
            action=self.action,
            outcome=self.outcome,
            actor=self.actor,
            target=self.target,
        )
        issues.raise_if_any()
        object.__setattr__(self, "category", category)
        object.__setattr__(self, "outcome", outcome)

    def to_dict(self) -> JsonObject:
        """Return the JSON object representation."""
        data: JsonObject = {
            "category": self.category.value,
            "action": self.action,
            "outcome": self.outcome.value,
        }
        if self.actor is not None:
            data["actor"] = self.actor
        if self.target is not None:
            data["target"] = self.target
        return data


def _parse_security(issues: IssueCollector, path: str, value: object) -> SecurityPayload | None:
    start = len(issues)
    fields = _read_object(
        issues,
        path,
        value,
        required=("category", "action", "outcome"),
        optional=("actor", "target"),
    )
    if fields is None:
        return None
    category, outcome = _check_security(
        issues,
        path,
        category=_member(fields, "category"),
        action=_member(fields, "action"),
        outcome=_member(fields, "outcome"),
        actor=_member(fields, "actor"),
        target=_member(fields, "target"),
    )
    if len(issues) > start or category is None or outcome is None:
        return None
    return SecurityPayload(
        category=category,
        action=cast("str", fields["action"]),
        outcome=outcome,
        actor=cast("str | None", fields.get("actor")),
        target=cast("str | None", fields.get("target")),
    )


Payload: TypeAlias = TelemetryPayload | LogPayload | SecurityPayload
"""Kind-specific content of an event."""

_PAYLOAD_TYPES: Final = (TelemetryPayload, LogPayload, SecurityPayload)

_PayloadParser: TypeAlias = Callable[[IssueCollector, str, object], Payload | None]

_PAYLOAD_PARSERS: Final[dict[EventKind, _PayloadParser]] = {
    EventKind.TELEMETRY: _parse_telemetry,
    EventKind.LOG: _parse_log,
    EventKind.SECURITY: _parse_security,
}


# ---------------------------------------------------------------------------
# Event
# ---------------------------------------------------------------------------

_REQUIRED_MEMBERS: Final = (
    "schema_version",
    "event_id",
    "kind",
    "name",
    "occurred_at",
    "severity",
    "source",
    "payload",
)
_OPTIONAL_MEMBERS: Final = ("observed_at", "attributes", "correlation")


def _check_event(
    issues: IssueCollector,
    *,
    name: object,
    severity: object,
    occurred_at: object,
    observed_at: object,
) -> Severity | None:
    if name is not _MISSING:
        check_dotted_name(issues, "/name", name)
    coerced = (
        coerce_enum(issues, "/severity", severity, Severity) if severity is not _MISSING else None
    )
    if occurred_at is not _MISSING:
        check_timestamp(issues, "/occurred_at", occurred_at)
    if _given(observed_at):
        check_timestamp(issues, "/observed_at", observed_at)
    return coerced


@dataclass(frozen=True, kw_only=True, slots=True)
class Event:
    """One piece of evidence: a telemetry measurement, log entry, or security event.

    Events are immutable and validated on construction. The event kind follows
    from the payload type, so kind and payload can never disagree.

    Attributes:
        name: Dotted lowercase event type, for example ``sensor.temperature``.
        source: Where the event originated.
        payload: Kind-specific content.
        severity: Severity at the source. Strings such as ``"warning"`` are
            accepted and converted.
        occurred_at: When it happened (timezone-aware). Defaults to now (UTC).
        observed_at: When it was observed, if later than ``occurred_at``.
        attributes: Flat context: up to 64 dotted lowercase names mapped to
            strings, finite numbers, or booleans. Stored read-only.
        correlation: Links to related evidence.
        event_id: Unique identifier; a new UUIDv7 by default. Reuse it when
            retrying delivery so that the event is not stored twice.

    Example:
        >>> from debuglens import Event, Source, TelemetryPayload
        >>> event = Event(
        ...     name="sensor.temperature",
        ...     source=Source(device_id="node-7"),
        ...     payload=TelemetryPayload(metric="temperature", value=21.5, unit="Cel"),
        ... )
        >>> event.kind
        <EventKind.TELEMETRY: 'telemetry'>
    """

    name: str
    source: Source
    payload: Payload
    severity: Severity = Severity.INFO
    occurred_at: datetime = field(default_factory=utc_now)
    observed_at: datetime | None = None
    attributes: Mapping[str, AttributeValue] = field(default_factory=dict)
    correlation: Correlation | None = None
    event_id: UUID = field(default_factory=new_event_id)

    def __post_init__(self) -> None:
        issues = IssueCollector()
        severity = _check_event(
            issues,
            name=self.name,
            severity=self.severity,
            occurred_at=self.occurred_at,
            observed_at=self.observed_at,
        )
        attributes = freeze_attributes(issues, "/attributes", self.attributes)
        _check_instance(issues, "/source", self.source, Source, "a Source")
        _check_instance(
            issues,
            "/payload",
            self.payload,
            _PAYLOAD_TYPES,
            "a TelemetryPayload, LogPayload, or SecurityPayload",
        )
        correlation: object = self.correlation
        if correlation is not None:
            _check_instance(
                issues, "/correlation", correlation, Correlation, "a Correlation or None"
            )
        check_uuid(issues, "/event_id", self.event_id)
        issues.raise_if_any()
        object.__setattr__(self, "severity", severity)
        object.__setattr__(self, "attributes", attributes)
        size = len(self.to_json().encode("utf-8"))
        if size > _limits.MAX_EVENT_BYTES:
            raise _invalid(
                f"serialized event is {size} bytes; the limit is {_limits.MAX_EVENT_BYTES} bytes"
            )

    @property
    def kind(self) -> EventKind:
        """Evidence category, determined by the payload type."""
        return self.payload.KIND

    def to_dict(self) -> JsonObject:
        """Return the event as a JSON-compatible dict, in contract member order."""
        data: JsonObject = {
            "schema_version": _limits.SCHEMA_VERSION,
            "event_id": str(self.event_id),
            "kind": self.kind.value,
            "name": self.name,
            "occurred_at": format_timestamp(self.occurred_at),
        }
        if self.observed_at is not None:
            data["observed_at"] = format_timestamp(self.observed_at)
        data["severity"] = self.severity.value
        data["source"] = self.source.to_dict()
        if self.attributes:
            attributes: JsonObject = dict(self.attributes.items())
            data["attributes"] = attributes
        if self.correlation is not None:
            data["correlation"] = self.correlation.to_dict()
        data["payload"] = self.payload.to_dict()
        return data

    def to_json(self) -> str:
        """Serialize the event as compact JSON text (no insignificant whitespace)."""
        return json.dumps(
            self.to_dict(), ensure_ascii=False, allow_nan=False, separators=(",", ":")
        )

    @classmethod
    def from_dict(cls, data: object) -> Self:
        """Build an event from a decoded JSON object, validating it completely.

        Raises:
            EventValidationError: With every problem found.
        """
        issues = IssueCollector()
        fields = _read_object(
            issues, "", data, required=_REQUIRED_MEMBERS, optional=_OPTIONAL_MEMBERS
        )
        if fields is None:
            raise _invalid("an event must be a JSON object")

        version = _member(fields, "schema_version")
        if _given(version) and version != _limits.SCHEMA_VERSION:
            issues.add(
                "/schema_version",
                f"must be '{_limits.SCHEMA_VERSION}', the contract version this SDK implements",
            )

        def parse(key: str, parser: Callable[[IssueCollector, str, object], object]) -> object:
            value = _member(fields, key)
            return parser(issues, f"/{key}", value) if _given(value) else None

        event_id = parse("event_id", _parse_uuid)
        occurred_at = parse("occurred_at", _parse_time)
        observed_at = parse("observed_at", _parse_time)
        source = parse("source", _parse_source)
        correlation = parse("correlation", _parse_correlation)
        attributes_value = _member(fields, "attributes")
        attributes = (
            freeze_attributes(issues, "/attributes", attributes_value)
            if _given(attributes_value)
            else {}
        )

        kind_value = _member(fields, "kind")
        kind = coerce_enum(issues, "/kind", kind_value, EventKind) if _given(kind_value) else None
        payload_value = _member(fields, "payload")
        payload: Payload | None = None
        if _given(payload_value):
            if kind is not None:
                payload = _PAYLOAD_PARSERS[kind](issues, "/payload", payload_value)
            elif not isinstance(payload_value, Mapping):
                issues.add("/payload", "must be a JSON object")

        severity = _check_event(
            issues,
            name=_member(fields, "name"),
            severity=_member(fields, "severity"),
            occurred_at=_MISSING,
            observed_at=_MISSING,
        )
        issues.raise_if_any()
        return cls(
            name=cast("str", fields["name"]),
            source=cast("Source", source),
            payload=cast("Payload", payload),
            severity=cast("Severity", severity),
            occurred_at=cast("datetime", occurred_at),
            observed_at=cast("datetime | None", observed_at),
            attributes=attributes,
            correlation=cast("Correlation | None", correlation),
            event_id=cast("UUID", event_id),
        )

    @classmethod
    def from_json(cls, data: str | bytes | bytearray) -> Self:
        """Parse and validate one event from JSON text.

        Input is treated as untrusted: it is rejected before parsing if it
        exceeds :data:`~debuglens.MAX_EVENT_BYTES`, and duplicate member
        names, ``NaN`` or ``Infinity``, and excessive nesting are rejected.

        Raises:
            EventValidationError: With every problem found.
        """
        return cls.from_dict(decode_untrusted_json(data, limit=_limits.MAX_EVENT_BYTES))


# ---------------------------------------------------------------------------
# JSON decoding
# ---------------------------------------------------------------------------


class _JsonRuleError(ValueError):
    """Raised while decoding JSON that is well-formed but not allowed."""


def _unique_members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    members: dict[str, object] = {}
    for key, value in pairs:
        if key in members:
            raise _JsonRuleError("JSON objects must not contain duplicate member names")
        members[key] = value
    return members


def _reject_constant(_name: str) -> NoReturn:
    raise _JsonRuleError("NaN and Infinity are not valid JSON numbers")


def _invalid(message: str) -> EventValidationError:
    return EventValidationError([ValidationIssue("", message)])


MAX_JSON_DEPTH: Final = 64
"""Arrays and objects nested deeper than this are refused before parsing.

A valid event nests three levels below its root, and a batch adds two. The
check does not rely on Python's JSON parser running out of recursion depth,
which happens at different depths in different Python versions (3.14 parses
far deeper documents than 3.13).
"""

# JSON strings (skipped whole) and brackets. The quantifiers are possessive, so
# an unterminated string cannot make the scan backtrack.
_JSON_STRUCTURE: Final = re.compile(r'"(?:[^"\\]++|\\.)*+"|[\[\]{}]', re.DOTALL)


def is_nested_too_deeply(text: str, max_depth: int = MAX_JSON_DEPTH) -> bool:
    """Whether arrays and objects in ``text`` nest deeper than ``max_depth``.

    Brackets inside JSON strings do not count. The scan is linear in the
    length of ``text`` and works on any text, valid JSON or not.
    """
    depth = 0
    for match in _JSON_STRUCTURE.finditer(text):
        token = match.group()
        if token in {"[", "{"}:
            depth += 1
            if depth > max_depth:
                return True
        elif token in {"]", "}"}:
            depth -= 1
    return False


def decode_untrusted_json(data: str | bytes | bytearray, *, limit: int) -> object:
    """Decode untrusted JSON text of at most ``limit`` bytes (shared with batches).

    Raises:
        EventValidationError: If the input is too large, not UTF-8, not JSON,
            or uses constructs the contract forbids.
    """
    if isinstance(data, str):
        try:
            raw = data.encode("utf-8")
        except UnicodeEncodeError:
            raise _invalid("must be valid Unicode text") from None
    else:
        raw = bytes(data)
    if len(raw) > limit:
        raise _invalid(f"must not exceed {limit} bytes of UTF-8 encoded JSON")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise _invalid("must be UTF-8 encoded") from None
    if is_nested_too_deeply(text):
        raise _invalid("is not valid JSON, or is nested too deeply")
    try:
        document: object = json.loads(
            text, object_pairs_hook=_unique_members, parse_constant=_reject_constant
        )
    except _JsonRuleError as error:
        raise _invalid(str(error)) from None
    except json.JSONDecodeError as error:
        raise _invalid(
            f"is not valid JSON ({error.msg} at line {error.lineno}, column {error.colno})"
        ) from None
    except (ValueError, RecursionError):
        raise _invalid("is not valid JSON, or is nested too deeply") from None
    return document
