"""The operator query API: GET /api/v1/operators/me, /devices, and /events (ADR-010)."""

import dataclasses
import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from debuglens import Event, LogPayload, Severity, Source, TelemetryPayload
from debuglens_api.api.v1.events import decode_cursor, encode_cursor
from debuglens_api.app import create_app
from debuglens_api.config import Settings
from debuglens_api.devices import register_device, revoke_device
from debuglens_api.logging_config import JsonFormatter
from debuglens_api.operators import register_operator, revoke_operator
from debuglens_api.problems import PROBLEM_MEDIA_TYPE
from debuglens_api.storage.base import EventPosition, StoreError
from debuglens_api.storage.sqlite import SqliteStore

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)


def telemetry(device_id: str, minutes_ago: int, **changes: Any) -> Event:
    event = Event(
        name="sensor.temperature",
        source=Source(device_id=device_id),
        payload=TelemetryPayload(metric="temperature", value=21.5, unit="Cel"),
        occurred_at=NOW - timedelta(minutes=minutes_ago),
    )
    return dataclasses.replace(event, **changes)


def log_event(device_id: str, minutes_ago: int, severity: Severity) -> Event:
    return Event(
        name="app.log",
        source=Source(device_id=device_id),
        payload=LogPayload(message="disk almost full"),
        severity=severity,
        occurred_at=NOW - timedelta(minutes=minutes_ago),
    )


@pytest.fixture
def app() -> FastAPI:
    return create_app(Settings())


@pytest.fixture
def api(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client


@pytest.fixture
def operator_token(store: SqliteStore) -> str:
    return register_operator(store, "alice")


def get(client: TestClient, path: str, token: str | None, **params: Any) -> httpx2.Response:
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return client.get(path, headers=headers, params=params)


# -- operator authentication ------------------------------------------------


def test_operators_see_who_they_are_signed_in_as(api: TestClient, operator_token: str) -> None:
    response = get(api, "/api/v1/operators/me", operator_token)

    assert response.status_code == 200
    assert response.json() == {"name": "alice", "role": "viewer", "permissions": ["read_data"]}


@pytest.mark.parametrize("path", ["/api/v1/operators/me", "/api/v1/devices", "/api/v1/events"])
def test_requests_without_a_token_are_challenged(api: TestClient, path: str) -> None:
    response = get(api, path, None)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Bearer realm="debuglens-operators"'
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE


def test_device_tokens_cannot_read_stored_data(api: TestClient, store: SqliteStore) -> None:
    device_token = register_device(store, "node-1")

    response = get(api, "/api/v1/events", device_token)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == (
        'Bearer realm="debuglens-operators", error="invalid_token"'
    )


def test_operator_tokens_cannot_ingest_events(api: TestClient, operator_token: str) -> None:
    response = api.post(
        "/api/v1/events",
        content=b'{"events": []}',
        headers={"Authorization": f"Bearer {operator_token}", "Content-Type": "application/json"},
    )

    assert response.status_code == 401


def test_revoked_operators_are_refused_at_once(
    api: TestClient, store: SqliteStore, operator_token: str
) -> None:
    assert get(api, "/api/v1/operators/me", operator_token).status_code == 200

    revoke_operator(store, "alice")

    assert get(api, "/api/v1/operators/me", operator_token).status_code == 401


# -- devices ----------------------------------------------------------------


def test_devices_are_listed_with_their_stored_events(
    api: TestClient, store: SqliteStore, operator_token: str
) -> None:
    register_device(store, "node-b")
    register_device(store, "node-a")
    store.store_events("node-a", [telemetry("node-a", 5), telemetry("node-a", 1)], NOW)
    revoke_device(store, "node-b")

    response = get(api, "/api/v1/devices", operator_token)

    assert response.status_code == 200
    node_a, node_b = response.json()["devices"]
    assert node_a["device_id"] == "node-a"
    assert node_a["status"] == "active"
    assert node_a["event_count"] == 2
    assert node_a["last_received_at"] == "2026-11-25T12:00:00Z"
    assert node_a["revoked_at"] is None
    assert node_a["registered_at"] == node_a["token_issued_at"]
    assert node_b["device_id"] == "node-b"
    assert node_b["status"] == "revoked"
    assert node_b["event_count"] == 0
    assert node_b["last_received_at"] is None
    assert node_b["revoked_at"] is not None


def test_no_devices_is_an_empty_list(api: TestClient, operator_token: str) -> None:
    assert get(api, "/api/v1/devices", operator_token).json() == {"devices": []}


# -- events -----------------------------------------------------------------


@pytest.fixture
def stored_events(store: SqliteStore) -> list[Event]:
    """Five events of two devices, returned newest first."""
    register_device(store, "node-1")
    register_device(store, "node-2")
    node_1 = [
        telemetry("node-1", 50),
        log_event("node-1", 40, Severity.WARNING),
        log_event("node-1", 30, Severity.DEBUG),
    ]
    node_2 = [telemetry("node-2", 20), log_event("node-2", 10, Severity.CRITICAL)]
    store.store_events("node-1", node_1, NOW)
    store.store_events("node-2", node_2, NOW + timedelta(seconds=1))
    return sorted([*node_1, *node_2], key=lambda event: event.occurred_at, reverse=True)


def ids(response: httpx2.Response) -> list[str]:
    return [item["event"]["event_id"] for item in response.json()["events"]]


def test_events_are_listed_newest_first_as_stored(
    api: TestClient, operator_token: str, stored_events: list[Event]
) -> None:
    response = get(api, "/api/v1/events", operator_token)

    assert response.status_code == 200
    body = response.json()
    assert ids(response) == [str(event.event_id) for event in stored_events]
    assert body["events"][0]["event"] == stored_events[0].to_dict()
    assert body["events"][0]["received_at"] == "2026-11-25T12:00:01Z"
    assert body["next_cursor"] is None


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"device_id": "node-1"}, [2, 3, 4]),
        ({"kind": "log"}, [0, 2, 3]),
        ({"min_severity": "warning"}, [0, 3]),
        ({"device_id": "node-2", "kind": "telemetry"}, [1]),
        ({"since": "2026-11-25T11:30:00Z"}, [0, 1, 2]),
        ({"until": "2026-11-25T11:30:00+00:00"}, [3, 4]),
        # 13:15+02:00 is 11:15 UTC; "until" is exclusive, so 11:50 itself is left out.
        ({"since": "2026-11-25T13:15:00+02:00", "until": "2026-11-25T11:50:00Z"}, [1, 2, 3]),
        ({"device_id": "node-9"}, []),
    ],
)
def test_events_can_be_filtered(
    api: TestClient,
    operator_token: str,
    stored_events: list[Event],
    params: dict[str, str],
    expected: list[int],
) -> None:
    response = get(api, "/api/v1/events", operator_token, **params)

    assert response.status_code == 200
    assert ids(response) == [str(stored_events[index].event_id) for index in expected]


def test_pages_continue_where_the_previous_page_ended(
    api: TestClient, store: SqliteStore, operator_token: str, stored_events: list[Event]
) -> None:
    first = get(api, "/api/v1/events", operator_token, limit=2)
    store.store_events("node-2", [telemetry("node-2", 0)], NOW)  # arrives meanwhile
    second = get(api, "/api/v1/events", operator_token, limit=2, cursor=first.json()["next_cursor"])
    third = get(api, "/api/v1/events", operator_token, limit=2, cursor=second.json()["next_cursor"])

    expected = [str(event.event_id) for event in stored_events]
    assert ids(first) + ids(second) + ids(third) == expected
    assert first.json()["next_cursor"] is not None
    assert third.json()["next_cursor"] is None


def test_events_at_the_same_time_are_paged_by_event_id(
    api: TestClient, store: SqliteStore, operator_token: str
) -> None:
    register_device(store, "node-1")
    same_time = [telemetry("node-1", 5) for _ in range(5)]
    store.store_events("node-1", same_time, NOW)

    pages = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 2} if cursor is None else {"limit": 2, "cursor": cursor}
        response = get(api, "/api/v1/events", operator_token, **params)
        pages.extend(ids(response))
        cursor = response.json()["next_cursor"]
        if cursor is None:
            break

    assert pages == sorted((str(event.event_id) for event in same_time), reverse=True)


@pytest.mark.parametrize(
    ("params", "path"),
    [
        ({"cursor": "not-a-cursor"}, "/query/cursor"),
        ({"cursor": encode_cursor(EventPosition(1, "x")) + "A"}, "/query/cursor"),
        ({"limit": "0"}, "/query/limit"),
        ({"limit": "101"}, "/query/limit"),
        ({"kind": "metrics"}, "/query/kind"),
        ({"min_severity": "loud"}, "/query/min_severity"),
        ({"since": "2026-11-25T12:00:00"}, "/query/since"),
        ({"until": "yesterday"}, "/query/until"),
        ({"device": "node-1"}, "/query/device"),
    ],
)
def test_invalid_query_parameters_are_refused(
    api: TestClient, operator_token: str, params: dict[str, str], path: str
) -> None:
    response = get(api, "/api/v1/events", operator_token, **params)

    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    assert path in [error["path"] for error in response.json()["errors"]]
    for value in params.values():
        assert value not in response.text


@pytest.mark.parametrize(
    "value",
    ["", "W10", "WzEsMiwzXQ", "WyJ4IiwiMDE5M2YwYzItNmM0ZS03YTFiLTliMmYtMmQ0YzZlOGYwYTExIl0", "ä"],
)
def test_cursors_that_this_api_did_not_issue_are_not_decoded(value: str) -> None:
    assert decode_cursor(value) is None


def test_issued_cursors_round_trip() -> None:
    position = EventPosition(1_795_608_000_123_456, "0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11")

    assert decode_cursor(encode_cursor(position)) == position


@pytest.mark.usefixtures("stored_events")
def test_queries_are_logged_with_the_operator_but_without_tokens_or_content(
    api: TestClient, operator_token: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        get(api, "/api/v1/events", operator_token, device_id="node-1")
        get(api, "/api/v1/devices", operator_token)

    records = [r for r in caplog.records if r.name.startswith("debuglens_api")]
    rendered = "\n".join(JsonFormatter().format(record) for record in records)
    assert operator_token not in rendered
    assert "disk almost full" not in rendered
    assert "node-1" not in rendered.replace('"device_id"', "")  # filters are not logged
    [listed] = [r for r in records if r.getMessage() == "events listed"]
    assert vars(listed)["operator"] == "alice"
    assert vars(listed)["count"] == 3


def test_an_unavailable_store_answers_503(
    app: FastAPI, api: TestClient, operator_token: str, store: SqliteStore
) -> None:
    class FailingQueries:
        def find_active_operator(self, token_hash: str) -> Any:
            return store.find_active_operator(token_hash)

        def query_events(self, _query: Any) -> Any:
            raise StoreError("database error: disk I/O error")

    app.state.store = FailingQueries()

    response = get(api, "/api/v1/events", operator_token)

    assert response.status_code == 503
    assert "disk I/O" not in response.text


# -- browser access and documentation ---------------------------------------


def test_allowlisted_browsers_may_send_operator_tokens(api: TestClient) -> None:
    response = api.options(
        "/api/v1/events",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )

    assert response.status_code == 200
    assert "authorization" in response.headers["access-control-allow-headers"].lower()
    assert "access-control-allow-credentials" not in response.headers


def test_other_browser_origins_are_still_refused(api: TestClient) -> None:
    response = api.options(
        "/api/v1/events",
        headers={
            "Origin": "https://attacker.example",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_the_query_api_is_documented(api: TestClient) -> None:
    document = api.get("/api/openapi.json").json()
    schemes = document["components"]["securitySchemes"]

    assert schemes["OperatorToken"]["scheme"] == "bearer"
    for path in ("/api/v1/operators/me", "/api/v1/devices"):
        assert document["paths"][path]["get"]["security"] == [{"OperatorToken": []}]
    listing = document["paths"]["/api/v1/events"]["get"]
    assert listing["security"] == [{"OperatorToken": []}]
    assert {"200", "401", "422", "503"} <= set(listing["responses"])
    parameters = {parameter["name"] for parameter in listing["parameters"]}
    assert parameters == {"device_id", "kind", "min_severity", "since", "until", "limit", "cursor"}
