"""POST /api/v1/otlp/v1/logs: OpenTelemetry log ingestion over OTLP/HTTP (ADR-018)."""

import gzip
import json
import logging
import zlib
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.rpc import status_pb2  # type: ignore[import-untyped]  # no type information
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceResponse
from opentelemetry.proto.logs.v1.logs_pb2 import LogRecord as OfficialLogRecord
from otlp_testing import ERROR, json_body, log_record, logs_request, protobuf_body

from debuglens import Event, EventKind, LogPayload
from debuglens_api.app import create_app
from debuglens_api.config import Settings
from debuglens_api.devices import register_device, revoke_device
from debuglens_api.logging_config import JsonFormatter
from debuglens_api.operators import register_operator
from debuglens_api.otlp.model import MAX_BODY_BYTES, MAX_LOG_RECORDS
from debuglens_api.rules.engine import evaluate_pending_events
from debuglens_api.rules.loader import load_rules
from debuglens_api.storage.base import Device, EventQuery, StoreError, StoreOutcome
from debuglens_api.storage.sqlite import SqliteStore

LOGS_PATH = "/api/v1/otlp/v1/logs"
PROTOBUF = "application/x-protobuf"
EXAMPLE_RULES = Path(__file__).resolve().parents[3] / "examples" / "rules"


@pytest.fixture
def app() -> FastAPI:
    return create_app(Settings())


@pytest.fixture
def api(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client


@pytest.fixture
def token(store: SqliteStore) -> str:
    return register_device(store, "node-1")


def post(
    client: TestClient,
    body: bytes,
    token: str | None,
    content_type: str = PROTOBUF,
    **headers: str,
) -> httpx2.Response:
    sent = {"Content-Type": content_type, **headers}
    if token is not None:
        sent["Authorization"] = f"Bearer {token}"
    return client.post(LOGS_PATH, content=body, headers=sent)


def stored_events(store: SqliteStore, device_id: str = "node-1") -> list[Event]:
    page = store.query_events(EventQuery(limit=100, device_id=device_id))
    return [Event.from_json(item.document) for item in page.events]


def message_of(event: Event) -> str:
    assert isinstance(event.payload, LogPayload)
    return event.payload.message


def status_of(response: httpx2.Response) -> tuple[int, str]:
    """The google.rpc.Status of an error response, in either encoding."""
    if response.headers["content-type"] == PROTOBUF:
        status = status_pb2.Status.FromString(response.content)
        return status.code, status.message
    document = response.json()
    return document["code"], document["message"]


# -- storing records ----------------------------------------------------------


def test_protobuf_records_are_stored_as_log_events(
    api: TestClient, store: SqliteStore, token: str
) -> None:
    request = logs_request(
        log_record("first"), log_record("second", severity=ERROR, severity_text="ERROR")
    )

    response = post(api, protobuf_body(request), token)

    assert response.status_code == 200
    assert response.headers["content-type"] == PROTOBUF
    assert response.content == b""  # every record was stored: no partial success
    events = sorted(stored_events(store), key=message_of)
    assert [(event.kind, event.severity.value) for event in events] == [
        (EventKind.LOG, "warning"),
        (EventKind.LOG, "error"),
    ]
    assert {event.source.device_id for event in events} == {"node-1"}
    assert {event.source.component for event in events} == {"telemetry-uplink"}


def test_json_records_are_stored_and_answered_in_json(
    api: TestClient, store: SqliteStore, token: str
) -> None:
    response = post(api, json_body(logs_request(log_record("hello"))), token, "application/json")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {}
    [event] = stored_events(store)
    assert event.payload == LogPayload(message="hello", logger="app.mqtt")


@pytest.mark.parametrize("encoding", ["gzip", "deflate", "identity"])
def test_compressed_requests_are_accepted(
    api: TestClient, store: SqliteStore, token: str, encoding: str
) -> None:
    body = protobuf_body(logs_request(log_record("compressed")))
    compressors: dict[str, Callable[[bytes], bytes]] = {
        "gzip": gzip.compress,
        "deflate": zlib.compress,
        "identity": bytes,
    }
    compressed = compressors[encoding](body)

    response = post(api, compressed, token, **{"Content-Encoding": encoding})

    assert response.status_code == 200
    assert len(stored_events(store)) == 1


def test_a_retried_request_is_stored_once(api: TestClient, store: SqliteStore, token: str) -> None:
    body = protobuf_body(logs_request(log_record("once"), log_record("once")))

    first = post(api, body, token)
    retry = post(api, gzip.compress(body), token, **{"Content-Encoding": "gzip"})

    assert (first.status_code, retry.status_code) == (200, 200)
    assert retry.content == b""  # duplicates are accepted, not rejected
    assert len(stored_events(store)) == 2


def test_an_empty_request_is_accepted(api: TestClient, token: str) -> None:
    response = post(api, b"", token)

    assert (response.status_code, response.content) == (200, b"")


def test_records_naming_another_device_are_a_partial_success(
    api: TestClient, store: SqliteStore, token: str
) -> None:
    spoofed = logs_request(log_record("spoofed"), resource={"device.id": "node-9"})
    own = logs_request(log_record("own"), resource={"device.id": "node-1"})
    spoofed.resource_logs.add().CopyFrom(own.resource_logs[0])

    response = post(api, protobuf_body(spoofed), token)

    assert response.status_code == 200
    partial = ExportLogsServiceResponse.FromString(response.content).partial_success
    assert partial.rejected_log_records == 1
    assert partial.error_message == (
        "1 log record was rejected: the resource's device.id attribute names another device "
        "than the token's (1)"
    )
    [event] = stored_events(store)
    assert message_of(event) == "own"
    assert stored_events(store, "node-9") == []


def test_a_partial_success_in_json(api: TestClient, token: str) -> None:
    body = json_body(logs_request(log_record("x"), resource={"device.id": "node-9"}))

    response = post(api, body, token, "application/json")

    assert response.json()["partialSuccess"]["rejectedLogRecords"] == "1"


def test_stored_records_go_through_the_example_rules(
    api: TestClient, store: SqliteStore, token: str
) -> None:
    # examples/rules/device-health.toml: ten errors within ten minutes.
    errors = [log_record(f"error {index}", severity=ERROR) for index in range(10)]
    post(api, protobuf_body(logs_request(log_record("warning"), *errors)), token)
    rules = load_rules(EXAMPLE_RULES)

    report = evaluate_pending_events(store, rules.active, datetime.now(UTC))

    assert (report.evaluated, report.matches) == (11, 10)
    [created] = report.created
    assert (created.rule_id, created.device_id, created.event_count) == (
        "health.error-burst",
        "node-1",
        10,
    )


# -- refusals -----------------------------------------------------------------


@pytest.mark.parametrize("content_type", [PROTOBUF, "application/json", "text/plain"])
def test_requests_without_a_token_are_challenged(api: TestClient, content_type: str) -> None:
    response = post(api, b"", None, content_type)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Bearer realm="debuglens"'
    code, message = status_of(response)
    assert code == 16  # UNAUTHENTICATED
    assert message == "Send the device token as 'Authorization: Bearer <token>'."


def test_revoked_unknown_and_operator_tokens_are_refused(
    api: TestClient, store: SqliteStore, token: str
) -> None:
    operator = register_operator(store, "alice")
    revoked = register_device(store, "node-2")
    revoke_device(store, "node-2")

    for presented in (operator, revoked, "dlt_" + "A" * 43):
        response = post(api, b"", presented)
        assert response.status_code == 401
        assert 'error="invalid_token"' in response.headers["www-authenticate"]
    assert post(api, b"", token).status_code == 200


def test_authentication_comes_before_any_look_at_the_body(api: TestClient) -> None:
    response = post(api, b"\xff not protobuf", "dlt_" + "A" * 43, "image/png")

    assert response.status_code == 401


def test_requests_over_the_rate_limit_are_told_when_to_retry(store: SqliteStore) -> None:
    token = register_device(store, "node-1")
    with TestClient(create_app(Settings(ingest_rate_limit_per_minute=6))) as api:
        first = post(api, b"", token)
        limited = post(api, b"", token)
        # OTLP and POST /api/v1/events share each device's limit.
        events = api.post(
            "/api/v1/events",
            content=b'{"events": []}',
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )

    assert first.status_code == 200
    assert limited.status_code == 429
    assert limited.headers["retry-after"] == "10"
    assert status_of(limited) == (8, "This device sent too many requests. Retry in 10 seconds.")
    assert events.status_code == 429


@pytest.mark.parametrize("content_type", ["text/plain", "application/octet-stream", ""])
def test_other_media_types_are_refused(api: TestClient, token: str, content_type: str) -> None:
    response = post(api, b"{}", token, content_type)

    assert response.status_code == 415
    assert response.headers["content-type"] == "application/json"
    assert status_of(response)[1] == "Send OTLP as application/x-protobuf or application/json."


@pytest.mark.parametrize("encoding", ["br", "zstd", "gzip, br"])
def test_other_content_encodings_are_refused(api: TestClient, token: str, encoding: str) -> None:
    response = post(api, b"", token, **{"Content-Encoding": encoding})

    assert response.status_code == 415
    assert status_of(response) == (
        3,
        "Compress OTLP requests with gzip or deflate, or not at all.",
    )


@pytest.mark.parametrize(
    ("body", "content_type", "problem"),
    [
        (b"\x0a\x05abc", PROTOBUF, "it ends in the middle of a field"),
        (b"{", "application/json", "not valid JSON"),
        (b'{"resourceLogs": 7}', "application/json", "resourceLogs must be an array"),
    ],
)
def test_malformed_bodies_are_refused_as_a_whole(
    api: TestClient, store: SqliteStore, token: str, body: bytes, content_type: str, problem: str
) -> None:
    response = post(api, body, token, content_type)

    assert response.status_code == 400
    code, message = status_of(response)
    assert code == 3  # INVALID_ARGUMENT
    assert message.startswith("The body is not a valid OTLP logs request: ")
    assert problem in message
    assert stored_events(store) == []


@pytest.mark.parametrize(
    "body",
    [b"not gzip", gzip.compress(b"x" * 100)[:-9], gzip.compress(b"") + b"trailing"],
    ids=["not-gzip", "truncated", "trailing-data"],
)
def test_broken_compression_is_refused(api: TestClient, token: str, body: bytes) -> None:
    response = post(api, body, token, **{"Content-Encoding": "gzip"})

    assert response.status_code == 400


def test_bodies_over_the_size_limit_are_refused(api: TestClient, token: str) -> None:
    response = post(api, b"\x00" * (MAX_BODY_BYTES + 1), token)

    assert response.status_code == 413
    assert status_of(response)[0] == 8


def test_compressed_bodies_that_expand_beyond_the_limit_are_refused(
    api: TestClient, token: str
) -> None:
    bomb = gzip.compress(b"\x00" * (MAX_BODY_BYTES * 4))

    response = post(api, bomb, token, **{"Content-Encoding": "gzip"})

    assert len(bomb) < MAX_BODY_BYTES // 100
    assert response.status_code == 413
    assert status_of(response)[1].startswith("An OTLP request must not exceed")


def test_requests_with_too_many_records_are_refused(
    api: TestClient, store: SqliteStore, token: str
) -> None:
    body = protobuf_body(logs_request(*[OfficialLogRecord() for _ in range(MAX_LOG_RECORDS + 1)]))

    response = post(api, body, token)

    assert response.status_code == 413
    assert f"more than {MAX_LOG_RECORDS} log records" in status_of(response)[1]
    assert stored_events(store) == []


class FailingWrites:
    """Authenticates devices with a real store but fails every write."""

    def __init__(self, store: SqliteStore) -> None:
        self._store = store

    def find_active_device(self, token_hash: str) -> Device | None:
        return self._store.find_active_device(token_hash)

    def store_events(
        self, _device_id: str, _events: Sequence[Event], _received_at: datetime
    ) -> list[StoreOutcome]:
        raise StoreError("database error: disk I/O error")


def test_an_unavailable_store_answers_503(
    app: FastAPI, api: TestClient, store: SqliteStore, token: str
) -> None:
    app.state.store = FailingWrites(store)

    response = post(api, protobuf_body(logs_request(log_record())), token)

    assert response.status_code == 503
    assert status_of(response) == (14, "The event store is unavailable. Retry later.")
    assert "disk I/O" not in response.text


def test_the_receiver_can_be_switched_off(store: SqliteStore) -> None:
    token = register_device(store, "node-1")
    with TestClient(create_app(Settings(otlp_enabled=False))) as api:
        response = post(api, protobuf_body(logs_request(log_record())), token)
        document = api.get("/api/openapi.json").json()

    assert response.status_code == 404
    assert LOGS_PATH not in document["paths"]


def test_browsers_cannot_send_records_cross_origin(api: TestClient) -> None:
    response = api.options(
        LOGS_PATH,
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert response.status_code == 400
    assert "POST" not in response.headers.get("access-control-allow-methods", "")


# -- logging and documentation ----------------------------------------------


def test_logs_hold_counts_but_never_record_content_or_tokens(
    api: TestClient, token: str, caplog: pytest.LogCaptureFixture
) -> None:
    canary = log_record("canary-body-value", attributes={"note": "canary-attribute-value"})
    with caplog.at_level(logging.INFO):
        post(
            api, protobuf_body(logs_request(canary, resource={"device.id": "canary-device"})), token
        )
        post(api, protobuf_body(logs_request(canary)), token)
        post(api, b'{"canary-json": [', token, "application/json")

    records = [r for r in caplog.records if r.name.startswith("debuglens_api")]
    rendered = "\n".join(JsonFormatter().format(record) for record in records)
    assert "canary" not in rendered
    assert token not in rendered
    ingested = [vars(r) for r in records if r.getMessage() == "otlp logs ingested"]
    assert [(r["records"], r["stored"], r["rejected"]) for r in ingested] == [(1, 0, 1), (1, 1, 0)]
    assert {r["encoding"] for r in ingested} == {"protobuf"}
    [refused] = [r for r in records if r.getMessage() == "otlp export refused"]
    assert vars(refused)["status"] == 400


def test_the_receiver_is_documented(api: TestClient) -> None:
    document = api.get("/api/openapi.json").json()
    operation = document["paths"][LOGS_PATH]["post"]

    assert operation["security"] == [{"DeviceToken": []}]
    assert {"200", "400", "401", "413", "415", "429", "503"} <= set(operation["responses"])
    assert set(operation["requestBody"]["content"]) == {PROTOBUF, "application/json"}
    example = operation["requestBody"]["content"]["application/json"]["example"]
    assert json.dumps(example)  # a complete OTLP/JSON request
