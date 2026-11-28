"""The OTLP mapping fits log records into the event contract v1.0 (ADR-018).

``debuglens_api.otlp.mapping`` truncates values to the contract's limits and
makes names and identifiers by its rules before the SDK validates each event.
The SDK's limits are checked against ``schemas/event-v1.schema.json`` by
``test_sdk_schema_contract.py``; these tests check the mapping against the SDK,
so that the three cannot drift apart.
"""

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from debuglens import Event
from debuglens import _limits as limits
from debuglens_api.otlp import json_format, mapping
from debuglens_api.otlp.mapping import map_request


def test_the_mapping_truncates_to_the_contract_limits() -> None:
    assert {
        "name": mapping.MAX_NAME_LENGTH,
        "identifier": mapping.MAX_IDENTIFIER_LENGTH,
        "sdk version": mapping.MAX_SDK_VERSION_LENGTH,
        "attributes": mapping.MAX_ATTRIBUTES,
        "attribute string": mapping.MAX_ATTRIBUTE_STRING_LENGTH,
        "message": mapping.MAX_MESSAGE_LENGTH,
        "exception type": mapping.MAX_EXCEPTION_TYPE_LENGTH,
        "exception message": mapping.MAX_EXCEPTION_MESSAGE_LENGTH,
        "stack trace": mapping.MAX_STACKTRACE_LENGTH,
    } == {
        "name": limits.MAX_NAME_LENGTH,
        "identifier": limits.MAX_IDENTIFIER_LENGTH,
        "sdk version": limits.MAX_SDK_VERSION_LENGTH,
        "attributes": limits.MAX_ATTRIBUTES,
        "attribute string": limits.MAX_ATTRIBUTE_STRING_LENGTH,
        "message": limits.MAX_MESSAGE_LENGTH,
        "exception type": limits.MAX_EXCEPTION_TYPE_LENGTH,
        "exception message": limits.MAX_EXCEPTION_MESSAGE_LENGTH,
        "stack trace": limits.MAX_STACKTRACE_LENGTH,
    }


def test_the_mapping_makes_names_and_identifiers_by_the_contract_rules() -> None:
    assert mapping._DOTTED_NAME.pattern == limits.DOTTED_NAME.pattern
    assert mapping._IDENTIFIER.pattern == limits.IDENTIFIER.pattern
    assert mapping._dotted_name(mapping.DEFAULT_EVENT_NAME) == mapping.DEFAULT_EVENT_NAME


def test_the_sample_otlp_request_becomes_one_valid_event() -> None:
    sample = (
        Path(__file__).resolve().parent.parent / "examples" / "otel" / "export-logs-request.json"
    )
    body = sample.read_bytes()

    mapped = map_request(
        json_format.decode_logs_request(body),
        device_id="greenhouse-node-07",
        request_digest=hashlib.sha256(body).digest(),
        received_at=datetime.now(UTC),
    )

    [event] = mapped
    assert isinstance(event, Event)
    assert event.name == "app.mqtt.connection_lost"
    assert event.to_dict()["payload"] == {
        "message": "MQTT connection lost; reconnecting in 5 s",
        "logger": "app.mqtt",
    }
    assert Event.from_json(event.to_json()) == event
