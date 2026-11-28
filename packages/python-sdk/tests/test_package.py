"""Packaging contract of the SDK: explicit public API and typing metadata."""

import importlib.metadata
import importlib.resources

import debuglens


def test_public_api_is_explicit() -> None:
    # Growing the public API is a deliberate, reviewed change (docs/api/contracts.md).
    assert sorted(debuglens.__all__) == sorted(
        [
            "AttributeValue",
            "Correlation",
            "DEFAULT_REDACTION_RULES",
            "DEFAULT_SENSITIVE_KEYS",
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
            "IPV4_ADDRESS_RULE",
            "LogPayload",
            "MAX_BATCH_BYTES",
            "MAX_BATCH_EVENTS",
            "MAX_EVENT_BYTES",
            "MemoryBuffer",
            "Payload",
            "REDACTED",
            "RedactionRule",
            "Redactor",
            "SCHEMA_VERSION",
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
    )
    for name in debuglens.__all__:
        assert hasattr(debuglens, name)


def test_contract_version_and_size_limit() -> None:
    assert debuglens.SCHEMA_VERSION == "1.0"
    assert debuglens.MAX_EVENT_BYTES == 65_536


def test_package_ships_py_typed_marker() -> None:
    marker = importlib.resources.files("debuglens").joinpath("py.typed")
    assert marker.is_file()


def test_distribution_declares_no_runtime_dependencies() -> None:
    assert not importlib.metadata.requires("debuglens")
