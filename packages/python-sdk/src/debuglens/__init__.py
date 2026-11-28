"""DebugLens Edge Python SDK.

The SDK is the standalone core of DebugLens Edge and the reference
implementation of the event contract v1.0. It has no runtime dependencies,
needs no network access, and never imports the API service.

Build an event, then serialize it::

    from debuglens import Event, Source, TelemetryPayload

    event = Event(
        name="sensor.temperature",
        source=Source(device_id="greenhouse-node-07"),
        payload=TelemetryPayload(metric="temperature", value=21.7, unit="Cel"),
    )
    print(event.to_json())

Every object validates itself on construction and raises
:class:`EventValidationError` listing each problem. :meth:`Event.from_json`
parses untrusted input defensively, and :class:`Redactor` removes secrets and
personal data before events leave the process.

:class:`EventSender` with an :class:`HttpTransport` delivers events to a
DebugLens API: buffered, batched, retried with backoff, and redacted by
default. Nothing is sent unless you create a sender and flush it. Events wait
in memory unless you pass a :class:`FileBuffer`, which keeps them in a file so
that they survive restarts of the process.
"""

import logging
from typing import Final

from debuglens._batch import MAX_BATCH_BYTES, MAX_BATCH_EVENTS, decode_batch, encode_batch
from debuglens._buffer import FileBuffer, FileBufferError, MemoryBuffer
from debuglens._errors import EventValidationError, ValidationIssue
from debuglens._events import (
    Correlation,
    Event,
    EventKind,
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
from debuglens._ids import new_event_id
from debuglens._limits import MAX_EVENT_BYTES, SCHEMA_VERSION
from debuglens._redaction import (
    DEFAULT_REDACTION_RULES,
    DEFAULT_SENSITIVE_KEYS,
    IPV4_ADDRESS_RULE,
    REDACTED,
    RedactionRule,
    Redactor,
)
from debuglens._sender import EventSender, FlushReport, Transport
from debuglens._transport import (
    DeliveryError,
    DeliveryErrorKind,
    DeliveryResult,
    DeliveryStatus,
    HttpTransport,
)
from debuglens._validation import AttributeValue
from debuglens._version import __version__

# Library logging convention: the application decides where records go.
logging.getLogger("debuglens").addHandler(logging.NullHandler())

version: Final[str] = __version__
"""The SDK version as a PEP 440 string. Alias of ``debuglens.__version__``."""

__all__ = [
    "DEFAULT_REDACTION_RULES",
    "DEFAULT_SENSITIVE_KEYS",
    "IPV4_ADDRESS_RULE",
    "MAX_BATCH_BYTES",
    "MAX_BATCH_EVENTS",
    "MAX_EVENT_BYTES",
    "REDACTED",
    "SCHEMA_VERSION",
    "AttributeValue",
    "Correlation",
    "DeliveryError",
    "DeliveryErrorKind",
    "DeliveryResult",
    "DeliveryStatus",
    "Event",
    "EventKind",
    "EventSender",
    "EventValidationError",
    "ExceptionInfo",
    "FileBuffer",
    "FileBufferError",
    "FlushReport",
    "HttpTransport",
    "LogPayload",
    "MemoryBuffer",
    "Payload",
    "RedactionRule",
    "Redactor",
    "SdkInfo",
    "SecurityCategory",
    "SecurityOutcome",
    "SecurityPayload",
    "Severity",
    "Source",
    "TelemetryPayload",
    "Transport",
    "ValidationIssue",
    "__version__",
    "decode_batch",
    "encode_batch",
    "new_event_id",
    "version",
]
