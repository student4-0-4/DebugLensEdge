"""The parts of an OTLP logs export request that DebugLens uses.

The decoders in :mod:`debuglens_api.otlp.protobuf` and
:mod:`debuglens_api.otlp.json_format` produce these objects; the mapping in
:mod:`debuglens_api.otlp.mapping` turns them into events. Field names follow
the OTLP Protobuf definitions (``opentelemetry/proto/logs/v1/logs.proto``).
"""

from dataclasses import dataclass
from typing import Final, TypeAlias

MAX_BODY_BYTES: Final = 4 * 1024 * 1024
"""Largest export request, before and after decompression."""

MAX_LOG_RECORDS: Final = 1000
"""Most log records in one export request."""

MAX_VALUES: Final = 300_000
"""Most attributes and values (counted together) in one export request."""

MAX_DEPTH: Final = 32
"""Deepest nesting of array and key-value list values."""

TRACE_ID_BYTES: Final = 16
SPAN_ID_BYTES: Final = 8


class OtlpDecodeError(ValueError):
    """The request body is not a valid OTLP logs export request.

    The message names the problem without repeating any of the content.
    """


class OtlpLimitError(OtlpDecodeError):
    """The request exceeds one of the limits of this module."""


@dataclass(frozen=True, slots=True)
class ArrayValue:
    """An OTLP ``ArrayValue``: an ordered list of values."""

    values: tuple["AnyValue", ...] = ()


@dataclass(frozen=True, slots=True)
class KeyValueList:
    """An OTLP ``KeyValueList``: an ordered list of named values."""

    values: tuple["KeyValue", ...] = ()


AnyValue: TypeAlias = str | bool | int | float | bytes | ArrayValue | KeyValueList | None
"""An OTLP ``AnyValue``; ``None`` when no value is set."""


@dataclass(frozen=True, slots=True)
class KeyValue:
    """An OTLP ``KeyValue``: an attribute."""

    key: str
    value: AnyValue = None


@dataclass(frozen=True, slots=True)
class LogRecord:
    """An OTLP ``LogRecord``."""

    time_unix_nano: int = 0
    observed_time_unix_nano: int = 0
    severity_number: int = 0
    severity_text: str = ""
    body: AnyValue = None
    attributes: tuple[KeyValue, ...] = ()
    dropped_attributes_count: int = 0
    flags: int = 0
    trace_id: bytes = b""
    span_id: bytes = b""
    event_name: str = ""


@dataclass(frozen=True, slots=True)
class ScopeLogs:
    """An OTLP ``ScopeLogs`` with its ``InstrumentationScope``."""

    scope_name: str = ""
    scope_version: str = ""
    scope_attributes: tuple[KeyValue, ...] = ()
    scope_dropped_attributes_count: int = 0
    log_records: tuple[LogRecord, ...] = ()


@dataclass(frozen=True, slots=True)
class ResourceLogs:
    """An OTLP ``ResourceLogs`` with its ``Resource``."""

    attributes: tuple[KeyValue, ...] = ()
    dropped_attributes_count: int = 0
    scope_logs: tuple[ScopeLogs, ...] = ()


@dataclass(frozen=True, slots=True)
class LogsRequest:
    """An OTLP ``ExportLogsServiceRequest``."""

    resource_logs: tuple[ResourceLogs, ...] = ()

    @property
    def record_count(self) -> int:
        """The number of log records in the request."""
        return sum(
            len(scope.log_records)
            for resource in self.resource_logs
            for scope in resource.scope_logs
        )


@dataclass(slots=True)
class Budget:
    """Counts what a decoder has read, and stops it at the module's limits."""

    records: int = 0
    values: int = 0
    max_records: int = MAX_LOG_RECORDS
    max_values: int = MAX_VALUES
    max_depth: int = MAX_DEPTH

    def add_record(self) -> None:
        """Count one log record."""
        self.records += 1
        if self.records > self.max_records:
            raise OtlpLimitError(
                f"the request holds more than {self.max_records} log records; send smaller batches"
            )

    def add_value(self) -> None:
        """Count one attribute or value."""
        self.values += 1
        if self.values > self.max_values:
            raise OtlpLimitError(
                f"the request holds more than {self.max_values} attributes and values"
            )

    def check_depth(self, depth: int) -> None:
        """Refuse values nested deeper than the limit."""
        if depth > self.max_depth:
            raise OtlpDecodeError(f"a value is nested more than {self.max_depth} levels deep")
