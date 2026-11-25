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
"""

from typing import Final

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
from debuglens._validation import AttributeValue
from debuglens._version import __version__

version: Final[str] = __version__
"""The SDK version as a PEP 440 string. Alias of ``debuglens.__version__``."""

__all__ = [
    "DEFAULT_REDACTION_RULES",
    "DEFAULT_SENSITIVE_KEYS",
    "IPV4_ADDRESS_RULE",
    "MAX_EVENT_BYTES",
    "REDACTED",
    "SCHEMA_VERSION",
    "AttributeValue",
    "Correlation",
    "Event",
    "EventKind",
    "EventValidationError",
    "ExceptionInfo",
    "LogPayload",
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
    "ValidationIssue",
    "__version__",
    "new_event_id",
    "version",
]
