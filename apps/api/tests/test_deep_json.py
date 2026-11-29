"""Deeply nested JSON gets the same answer on every Python version.

Python 3.14 parses JSON nested far deeper than 3.13 can (where the parser
raises RecursionError). Untrusted documents must therefore be bounded by
DebugLens itself: event batches (by the SDK), OTLP/JSON, pagination cursors,
and the answers of AI providers.
"""

import base64
import json
from collections.abc import Callable, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from debuglens_api.ai.answer import MAX_ANSWER_CHARS, AnswerError, check_answer
from debuglens_api.ai.ollama import _reply
from debuglens_api.ai.provider import ProviderError
from debuglens_api.api.v1 import audit_log, events, findings
from debuglens_api.api.v1.dependencies import MAX_CURSOR_CHARS
from debuglens_api.app import create_app
from debuglens_api.config import Settings
from debuglens_api.operators import register_operator
from debuglens_api.otlp import json_format
from debuglens_api.otlp.model import MAX_DEPTH, OtlpDecodeError
from debuglens_api.storage.base import Role
from debuglens_api.storage.sqlite import SqliteStore


def nested(levels: int) -> str:
    """Arrays nested ``levels`` deep: beyond Python 3.13's recursion limit at 5,000."""
    return "[" * levels + "]" * levels


def cursor(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


@pytest.mark.parametrize(
    "decode", [events.decode_cursor, audit_log.decode_cursor, findings.decode_cursor]
)
@pytest.mark.parametrize(
    "value",
    [
        cursor(nested(90)),  # short enough to decode, but not a cursor of ours
        cursor(nested(5_000)),  # too long to decode
        "A" * (MAX_CURSOR_CHARS + 1),
    ],
)
def test_cursors_that_are_too_deep_or_too_long_are_not_ours(
    decode: Callable[[str], object], value: str
) -> None:
    assert decode(value) is None


@pytest.fixture
def app() -> FastAPI:
    return create_app(Settings())


@pytest.fixture
def api(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize("path", ["/api/v1/events", "/api/v1/findings", "/api/v1/audit-log"])
def test_a_deep_cursor_is_refused_with_422_not_500(
    api: TestClient, store: SqliteStore, path: str
) -> None:
    token = register_operator(store, "alice", role=Role.ADMIN)

    response = api.get(
        path,
        params={"cursor": cursor(nested(5_000))},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 422


def test_otlp_json_nesting_is_limited_before_parsing() -> None:
    with pytest.raises(OtlpDecodeError, match="nested too deeply"):
        json_format.decode_logs_request(nested(json_format.MAX_JSON_DEPTH + 1).encode())


def kvlist(depth: int) -> dict[str, object]:
    """A value nested ``depth`` levels as key-value lists, the deepest JSON per level."""
    value: dict[str, object] = {"stringValue": "leaf"}
    for _ in range(depth - 1):
        value = {"kvlistValue": {"values": [{"key": "k", "value": value}]}}
    return value


def test_the_json_limit_leaves_room_for_the_value_limit() -> None:
    def request(depth: int) -> bytes:
        record = {"attributes": [{"key": "a", "value": kvlist(depth)}]}
        return json.dumps({"resourceLogs": [{"scopeLogs": [{"logRecords": [record]}]}]}).encode()

    json_format.decode_logs_request(request(MAX_DEPTH))
    with pytest.raises(OtlpDecodeError, match=f"nested more than {MAX_DEPTH} levels deep"):
        json_format.decode_logs_request(request(MAX_DEPTH + 1))


def test_deep_ai_answers_are_not_answers() -> None:
    deep = nested(5_000)
    assert len(deep) < MAX_ANSWER_CHARS  # reaches the JSON parser, not the length check

    # Before 3.14: "not JSON" (the parser gives up); from 3.14: "not a JSON object".
    with pytest.raises(AnswerError, match=r"not (a )?JSON"):
        check_answer(deep, {})
    with pytest.raises(ProviderError, match=r"not (a )?JSON"):
        _reply(deep.encode())
