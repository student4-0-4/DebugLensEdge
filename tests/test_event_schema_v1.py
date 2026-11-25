"""Contract tests for the event schema v1.0 (schemas/event-v1.schema.json).

Agreement between the schema and the SDK is tested in test_sdk_schema_contract.py.
"""

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = REPOSITORY_ROOT / "schemas" / "event-v1.schema.json"
EXAMPLES_DIR = REPOSITORY_ROOT / "examples" / "events" / "v1"
EXAMPLE_PATHS = sorted(EXAMPLES_DIR.glob("*.json"))


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def validator() -> Draft202012Validator:
    return Draft202012Validator(_load(SCHEMA_PATH), format_checker=FormatChecker())


@pytest.fixture
def valid_event() -> dict[str, Any]:
    event: dict[str, Any] = _load(EXAMPLES_DIR / "telemetry-temperature.json")
    return copy.deepcopy(event)


def test_schema_is_a_valid_draft_2020_12_schema() -> None:
    Draft202012Validator.check_schema(_load(SCHEMA_PATH))


def test_examples_cover_every_event_kind() -> None:
    kinds = {_load(path)["kind"] for path in EXAMPLE_PATHS}

    assert kinds == {"telemetry", "log", "security"}


@pytest.mark.parametrize("path", EXAMPLE_PATHS, ids=lambda path: path.name)
def test_examples_conform_to_the_schema(validator: Draft202012Validator, path: Path) -> None:
    errors = [error.message for error in validator.iter_errors(_load(path))]

    assert errors == []


@pytest.mark.parametrize(
    "field", ["schema_version", "event_id", "kind", "name", "occurred_at", "severity", "source"]
)
def test_required_fields_are_enforced(
    validator: Draft202012Validator, valid_event: dict[str, Any], field: str
) -> None:
    del valid_event[field]

    assert not validator.is_valid(valid_event)


def test_unknown_top_level_fields_are_rejected(
    validator: Draft202012Validator, valid_event: dict[str, Any]
) -> None:
    valid_event["command"] = "reboot"

    assert not validator.is_valid(valid_event)


def test_payload_must_match_the_event_kind(
    validator: Draft202012Validator, valid_event: dict[str, Any]
) -> None:
    valid_event["payload"] = {"message": "a log payload on a telemetry event"}

    assert not validator.is_valid(valid_event)


@pytest.mark.parametrize(
    "timestamp",
    ["2026-11-24T10:15:30", "2026-11-24 10:15:30Z", "yesterday", "2026-11-24T10:15:30.1234567890Z"],
)
def test_timestamps_require_rfc3339_with_an_offset(
    validator: Draft202012Validator, valid_event: dict[str, Any], timestamp: str
) -> None:
    valid_event["occurred_at"] = timestamp

    assert not validator.is_valid(valid_event)


def test_attributes_are_flat_and_bounded(
    validator: Draft202012Validator, valid_event: dict[str, Any]
) -> None:
    nested = copy.deepcopy(valid_event)
    nested["attributes"] = {"zone": {"name": "north"}}
    oversized = copy.deepcopy(valid_event)
    oversized["attributes"] = {f"key_{index}": index for index in range(65)}

    assert not validator.is_valid(nested)
    assert not validator.is_valid(oversized)


def test_event_ids_must_be_canonical_uuids(
    validator: Draft202012Validator, valid_event: dict[str, Any]
) -> None:
    valid_event["event_id"] = "not-a-uuid"

    assert not validator.is_valid(valid_event)
