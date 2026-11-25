"""POST /api/v1/events: authenticated, rate-limited, idempotent event ingestion."""

import dataclasses
import json
import logging
from collections.abc import Iterator, Sequence
from datetime import datetime
from http import HTTPStatus
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from debuglens import (
    MAX_BATCH_BYTES,
    MAX_BATCH_EVENTS,
    Event,
    Severity,
    Source,
    TelemetryPayload,
    encode_batch,
)
from debuglens_api.app import create_app
from debuglens_api.config import Settings
from debuglens_api.devices import register_device, revoke_device, rotate_device_token
from debuglens_api.logging_config import JsonFormatter
from debuglens_api.problems import PROBLEM_MEDIA_TYPE
from debuglens_api.storage.base import Device, StoreError, StoreOutcome
from debuglens_api.storage.sqlite import SqliteStore

INGEST_PATH = "/api/v1/events"


def make_event(device_id: str = "node-1", **attributes: str) -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id=device_id),
        payload=TelemetryPayload(metric="temperature", value=21.5, unit="Cel"),
        attributes=attributes,
    )


def batch(*items: Event | dict[str, Any]) -> bytes:
    return json.dumps(
        {"events": [item.to_dict() if isinstance(item, Event) else item for item in items]}
    ).encode()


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


def post(client: TestClient, body: bytes, token: str | None, **headers: str) -> httpx2.Response:
    sent = {"Content-Type": "application/json", **headers}
    if token is not None:
        sent["Authorization"] = f"Bearer {token}"
    return client.post(INGEST_PATH, content=body, headers=sent)


def stored(result: Event) -> dict[str, object]:
    return {"event_id": str(result.event_id), "status": "stored", "issues": []}


# -- storing events ---------------------------------------------------------


def test_a_valid_batch_is_stored(api: TestClient, store: SqliteStore, token: str) -> None:
    events = [make_event(), make_event(zone="north")]

    response = post(api, encode_batch(events), token)

    assert response.status_code == 200
    assert response.json() == {
        "stored": 2,
        "duplicate": 0,
        "rejected": 0,
        "conflict": 0,
        "results": [stored(event) for event in events],
    }
    assert store.count_events("node-1") == 2


def test_resending_a_batch_stores_nothing_twice(
    api: TestClient, store: SqliteStore, token: str
) -> None:
    body = encode_batch([make_event(), make_event()])
    post(api, body, token)

    response = post(api, body, token)

    assert response.status_code == 200
    report = response.json()
    assert (report["stored"], report["duplicate"]) == (0, 2)
    assert [result["status"] for result in report["results"]] == ["duplicate", "duplicate"]
    assert store.count_events() == 2


def test_invalid_events_are_rejected_one_by_one(
    api: TestClient, store: SqliteStore, token: str
) -> None:
    valid = make_event()
    invalid = make_event().to_dict()
    invalid["name"] = "Not A Dotted Name"

    response = post(api, batch(valid, invalid), token)

    assert response.status_code == 200
    report = response.json()
    assert (report["stored"], report["rejected"]) == (1, 1)
    assert report["results"][0] == stored(valid)
    rejected = report["results"][1]
    assert rejected["status"] == "rejected"
    assert rejected["event_id"] is None
    assert [issue["path"] for issue in rejected["issues"]] == ["/events/1/name"]
    assert "Not A Dotted Name" not in response.text
    assert store.count_events() == 1


def test_an_oversized_event_inside_a_batch_is_rejected_on_its_own(
    api: TestClient, store: SqliteStore, token: str
) -> None:
    oversized = make_event().to_dict()
    oversized["attributes"] = {f"note.n{number:02d}": "x" * 1024 for number in range(64)}

    response = post(api, batch(make_event(), oversized), token)

    assert response.status_code == 200
    report = response.json()
    assert [result["status"] for result in report["results"]] == ["stored", "rejected"]
    assert report["results"][1]["issues"][0]["path"] == "/events/1"
    assert store.count_events() == 1


def test_events_of_another_device_are_rejected(
    api: TestClient, store: SqliteStore, token: str
) -> None:
    register_device(store, "node-2")
    foreign = make_event("node-2")

    response = post(api, encode_batch([make_event(), foreign]), token)

    assert response.status_code == 200
    rejected = response.json()["results"][1]
    assert rejected == {
        "event_id": str(foreign.event_id),
        "status": "rejected",
        "issues": [
            {
                "path": "/events/1/source/device_id",
                "message": "must be the device that the token was issued to",
            }
        ],
    }
    assert store.count_events("node-1") == 1
    assert store.count_events("node-2") == 0


def test_a_reused_event_id_with_different_content_is_a_conflict(
    api: TestClient, store: SqliteStore, token: str
) -> None:
    original = make_event()
    post(api, encode_batch([original]), token)
    changed = dataclasses.replace(original, severity=Severity.CRITICAL)

    response = post(api, encode_batch([changed]), token)

    assert response.status_code == 200
    assert response.json()["results"] == [
        {
            "event_id": str(original.event_id),
            "status": "conflict",
            "issues": [
                {"path": "/events/0/event_id", "message": "is already used by a different event"}
            ],
        }
    ]
    assert response.json()["conflict"] == 1
    assert store.count_events() == 1


def test_a_repeated_event_within_one_batch_is_stored_once(
    api: TestClient, store: SqliteStore, token: str
) -> None:
    event = make_event()

    response = post(api, encode_batch([event, event]), token)

    statuses = [result["status"] for result in response.json()["results"]]
    assert statuses == ["stored", "duplicate"]
    assert store.count_events() == 1


def test_a_batch_without_valid_events_is_answered_without_storing(
    api: TestClient, store: SqliteStore, token: str
) -> None:
    response = post(api, batch({"name": "sensor.temperature"}), token)

    assert response.status_code == 200
    assert response.json()["rejected"] == 1
    assert store.count_events() == 0


def test_the_largest_allowed_batch_is_accepted(
    api: TestClient, store: SqliteStore, token: str
) -> None:
    events = [make_event() for _ in range(MAX_BATCH_EVENTS)]

    response = post(api, encode_batch(events), token)

    assert response.status_code == 200
    assert response.json()["stored"] == MAX_BATCH_EVENTS
    assert store.count_events() == MAX_BATCH_EVENTS


# -- authentication ---------------------------------------------------------


def test_requests_without_a_token_are_challenged(api: TestClient, store: SqliteStore) -> None:
    response = post(api, encode_batch([make_event()]), None)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Bearer realm="debuglens"'
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    assert response.json()["title"] == HTTPStatus(401).phrase
    assert store.count_events() == 0


@pytest.mark.usefixtures("token")
@pytest.mark.parametrize("authorization", ["Basic bm9kZS0xOnNlY3JldA==", "Bearer", "Token abc"])
def test_other_authentication_schemes_are_challenged(api: TestClient, authorization: str) -> None:
    response = post(api, encode_batch([make_event()]), None, Authorization=authorization)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Bearer realm="debuglens"'


@pytest.mark.usefixtures("token")
@pytest.mark.parametrize("presented", ["not-a-token", "dlt_" + "A" * 43, "dlt_äö"])
def test_unknown_tokens_are_refused(api: TestClient, store: SqliteStore, presented: str) -> None:
    response = api.post(
        INGEST_PATH,
        content=encode_batch([make_event()]),
        headers=[
            (b"Content-Type", b"application/json"),
            (b"Authorization", b"Bearer " + presented.encode()),  # raw UTF-8 bytes
        ],
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == (
        'Bearer realm="debuglens", error="invalid_token"'
    )
    assert presented not in response.text
    assert store.count_events() == 0


def test_revoked_and_rotated_tokens_stop_working_immediately(
    api: TestClient, store: SqliteStore, token: str
) -> None:
    body = encode_batch([make_event()])
    revoke_device(store, "node-1")
    assert post(api, body, token).status_code == 401

    new_token = rotate_device_token(store, "node-1")

    assert post(api, body, token).status_code == 401
    assert post(api, body, new_token).status_code == 200


def test_authentication_comes_before_any_look_at_the_body(api: TestClient) -> None:
    oversized = post(api, b" " * (MAX_BATCH_BYTES + 1), None)
    not_json = post(api, b"hello", None, **{"Content-Type": "text/plain"})

    assert oversized.status_code == 401
    assert not_json.status_code == 401


# -- rate limiting ----------------------------------------------------------


def test_requests_over_the_rate_limit_are_told_when_to_retry(store: SqliteStore) -> None:
    token = register_device(store, "node-1")
    other = register_device(store, "node-2")
    with TestClient(create_app(Settings(ingest_rate_limit_per_minute=6))) as client:
        first = post(client, encode_batch([make_event()]), token)
        limited = post(client, encode_batch([make_event()]), token)
        unaffected = post(client, encode_batch([make_event("node-2")]), other)

    assert first.status_code == 200
    assert limited.status_code == 429
    assert limited.headers["retry-after"] == "10"
    assert limited.headers["content-type"] == PROBLEM_MEDIA_TYPE
    assert limited.json()["detail"] == "This device sent too many requests. Retry in 10 seconds."
    assert unaffected.status_code == 200
    assert store.count_events() == 2


# -- unusable requests ------------------------------------------------------


@pytest.mark.parametrize("content_type", ["text/plain", "application/x-ndjson", ""])
def test_non_json_bodies_are_refused(api: TestClient, token: str, content_type: str) -> None:
    response = post(api, encode_batch([make_event()]), token, **{"Content-Type": content_type})

    assert response.status_code == 415
    assert response.json()["detail"] == "Send the batch as application/json."


def test_bodies_over_the_batch_size_limit_are_refused(api: TestClient, token: str) -> None:
    response = post(api, b" " * (MAX_BATCH_BYTES + 1), token)

    assert response.status_code == 413
    assert response.json()["detail"] == f"A batch must not exceed {MAX_BATCH_BYTES} bytes."


@pytest.mark.parametrize(
    ("body", "path", "message"),
    [
        (b"not json", "", "is not valid JSON (Expecting value at line 1, column 1)"),
        (
            b'{"events": [' + b"[" * 100_000 + b"]" * 100_000 + b"]}",
            "",
            "is not valid JSON, or is nested too deeply",
        ),
        (
            b'{"events": [], "events": []}',
            "",
            "JSON objects must not contain duplicate member names",
        ),
        (b"[]", "", "a batch must be a JSON object"),
        (b"{}", "/events", "is required"),
        (b'{"events": {}}', "/events", "must be an array of events"),
        (b'{"events": []}', "/events", f"must contain between 1 and {MAX_BATCH_EVENTS} events"),
        (b'{"events": [{}], "device": "x"}', "/device", "is not defined by the batch format"),
    ],
)
def test_bodies_that_are_not_batches_are_refused_as_a_whole(
    api: TestClient, store: SqliteStore, token: str, body: bytes, path: str, message: str
) -> None:
    response = post(api, body, token)

    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    problem = response.json()
    assert problem["detail"] == "The request body is not a valid event batch."
    assert problem["errors"] == [{"path": path, "message": message}]
    assert store.count_events() == 0


def test_too_many_events_are_refused_as_a_whole(api: TestClient, token: str) -> None:
    events = [make_event().to_dict() for _ in range(MAX_BATCH_EVENTS + 1)]

    response = post(api, json.dumps({"events": events}).encode(), token)

    assert response.status_code == 422
    assert response.json()["errors"] == [
        {"path": "/events", "message": f"must contain between 1 and {MAX_BATCH_EVENTS} events"}
    ]


def test_other_methods_are_not_allowed(api: TestClient) -> None:
    response = api.put(INGEST_PATH)

    assert response.status_code == 405
    # Starlette names the methods of the first route on the path only (POST);
    # GET is served by a separate route (the operator query, test_query.py).
    assert "POST" in response.headers["allow"]


# -- failures ---------------------------------------------------------------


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
    app: FastAPI, api: TestClient, store: SqliteStore, token: str, caplog: pytest.LogCaptureFixture
) -> None:
    app.state.store = FailingWrites(store)

    with caplog.at_level(logging.ERROR):
        response = post(api, encode_batch([make_event()]), token)

    assert response.status_code == 503
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    assert response.json()["detail"] == "The event store is unavailable. Retry later."
    assert "disk I/O" not in response.text
    [failure] = [r for r in caplog.records if r.name == "debuglens_api.api.v1.dependencies"]
    assert failure.getMessage() == "event store unavailable"
    assert failure.levelno == logging.ERROR
    assert failure.exc_info is not None


# -- logging and documentation ----------------------------------------------


def test_logs_hold_counts_but_never_event_content_or_tokens(
    api: TestClient, token: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        post(api, encode_batch([make_event(note="canary-content-value")]), token)
        post(api, encode_batch([make_event()]), token + "x")

    server_records = [r for r in caplog.records if r.name.startswith("debuglens_api")]
    rendered = "\n".join(JsonFormatter().format(record) for record in server_records)
    assert "canary-content-value" not in rendered
    assert token not in rendered
    [ingested] = [r for r in server_records if r.getMessage() == "events ingested"]
    assert vars(ingested)["device_id"] == "node-1"
    assert vars(ingested)["stored"] == 1
    assert any(r.getMessage().startswith("ingestion refused") for r in server_records)


def test_browsers_cannot_send_events_cross_origin(api: TestClient) -> None:
    response = api.options(
        INGEST_PATH,
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )

    assert response.status_code == 400
    assert "POST" not in response.headers.get("access-control-allow-methods", "")


def test_the_ingestion_contract_is_documented(api: TestClient) -> None:
    document = api.get("/api/openapi.json").json()
    operation = document["paths"][INGEST_PATH]["post"]

    assert operation["security"] == [{"DeviceToken": []}]
    assert document["components"]["securitySchemes"]["DeviceToken"]["scheme"] == "bearer"
    assert {"200", "401", "413", "415", "422", "429", "503"} <= set(operation["responses"])
    assert "Retry-After" in operation["responses"]["429"]["headers"]
    schemas = document["components"]["schemas"]
    assert set(schemas["IngestReport"]["required"]) == {
        "stored",
        "duplicate",
        "rejected",
        "conflict",
        "results",
    }
    assert schemas["ValidationProblem"]["properties"]["errors"]["type"] == "array"
