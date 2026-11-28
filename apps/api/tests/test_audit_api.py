"""Roles over HTTP, and reading the audit log (ADR-016)."""

import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from debuglens_api.app import create_app
from debuglens_api.config import Settings
from debuglens_api.operators import register_operator, set_operator_role
from debuglens_api.storage.base import (
    Actor,
    ActorKind,
    AuditAction,
    AuditQuery,
    NewAuditEntry,
    Role,
    StoreError,
    TargetKind,
)
from debuglens_api.storage.sqlite import SqliteStore

INCIDENT = "0194a1b2-0000-7000-8000-000000000001"
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
ROOT = Actor(ActorKind.HOST, "root")


@pytest.fixture
def app() -> FastAPI:
    return create_app(Settings())


@pytest.fixture
def api(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client


def get(client: TestClient, path: str, token: str | None, **params: Any) -> httpx2.Response:
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return client.get(path, headers=headers, params=params)


def denials(store: SqliteStore) -> list[tuple[str, str, str | None, dict[str, Any]]]:
    """(actor, action, target, details) of the recorded refusals, oldest first."""
    page = store.audit_entries(AuditQuery(limit=100))
    return [
        (entry.actor, entry.action, entry.target, entry.details)
        for entry in reversed(page.entries)
        if entry.outcome == "denied"
    ]


@pytest.mark.parametrize(
    ("role", "permissions"),
    [
        (Role.VIEWER, ["read_data"]),
        (Role.RESPONDER, ["read_data", "export_capsules", "request_ai_analyses"]),
        (Role.ADMIN, ["read_data", "export_capsules", "request_ai_analyses", "read_audit_log"]),
    ],
)
def test_operators_learn_their_role_and_what_it_permits(
    api: TestClient, store: SqliteStore, role: Role, permissions: list[str]
) -> None:
    token = register_operator(store, "alice", role=role)

    response = get(api, "/api/v1/operators/me", token)

    assert response.status_code == 200
    assert response.json() == {"name": "alice", "role": role.value, "permissions": permissions}


def test_a_role_change_applies_to_the_next_request(api: TestClient, store: SqliteStore) -> None:
    token = register_operator(store, "alice")
    assert get(api, "/api/v1/audit-log", token).status_code == 403

    set_operator_role(store, "alice", Role.ADMIN, actor=ROOT)

    assert get(api, "/api/v1/audit-log", token).status_code == 200
    assert get(api, "/api/v1/operators/me", token).json()["role"] == "admin"


def test_viewers_cannot_send_data_out_and_every_attempt_is_recorded(
    api: TestClient, store: SqliteStore
) -> None:
    token = register_operator(store, "alice")
    headers = {"Authorization": f"Bearer {token}"}

    exported = get(api, f"/api/v1/incidents/{INCIDENT}/capsule", token)
    reviewed = get(api, f"/api/v1/incidents/{INCIDENT}/analysis-request", token)
    requested = api.post(
        f"/api/v1/incidents/{INCIDENT}/analyses",
        headers=headers,
        json={"request_sha256": "0" * 64},
    )

    for response, permission in (
        (exported, "export_capsules"),
        (reviewed, "request_ai_analyses"),
        (requested, "request_ai_analyses"),
    ):
        assert response.status_code == 403
        assert response.headers["content-type"] == "application/problem+json"
        problem = response.json()
        assert (problem["title"], problem["reason"]) == ("Forbidden", "insufficient_role")
        assert (problem["role"], problem["permission"]) == ("viewer", permission)
        assert "responder or admin role" in problem["detail"]
        assert "debuglens-api operators set-role" in problem["detail"]
    details = {"role": "viewer", "permission": "export_capsules"}
    ai_details = {"role": "viewer", "permission": "request_ai_analyses"}
    assert denials(store) == [
        ("alice", "capsule.export", INCIDENT, details),
        ("alice", "ai_analysis.review", INCIDENT, ai_details),
        ("alice", "ai_analysis.request", INCIDENT, ai_details),
    ]
    [entry] = store.audit_entries(AuditQuery(limit=1)).entries
    assert (entry.actor_kind, entry.target_kind) == ("operator", "incident")


def test_viewers_and_responders_can_still_read_stored_data(
    api: TestClient, store: SqliteStore
) -> None:
    for name, role in (("alice", Role.VIEWER), ("bob", Role.RESPONDER)):
        token = register_operator(store, name, role=role)
        for path in ("/api/v1/devices", "/api/v1/events", "/api/v1/incidents", "/api/v1/rules"):
            assert get(api, path, token).status_code == 200, (role, path)


def test_only_admins_read_the_audit_log(api: TestClient, store: SqliteStore) -> None:
    viewer = register_operator(store, "alice")
    responder = register_operator(store, "bob", role=Role.RESPONDER)

    assert get(api, "/api/v1/audit-log", viewer).status_code == 403
    assert get(api, "/api/v1/audit-log", responder).json()["permission"] == "read_audit_log"
    assert [(actor, action) for actor, action, _, _ in denials(store)] == [
        ("alice", "audit_log.read"),
        ("bob", "audit_log.read"),
    ]


def test_requests_without_a_valid_token_are_not_recorded(
    api: TestClient, store: SqliteStore
) -> None:
    assert get(api, "/api/v1/audit-log", None).status_code == 401
    assert get(api, "/api/v1/audit-log", f"dlo_{'x' * 43}").status_code == 401
    assert get(api, f"/api/v1/incidents/{INCIDENT}/capsule", None).status_code == 401

    assert store.audit_entries(AuditQuery(limit=10)).entries == []


def test_a_refusal_stands_when_it_cannot_be_recorded(
    app: FastAPI,
    api: TestClient,
    store: SqliteStore,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    token = register_operator(store, "alice")

    def unavailable(_entry: NewAuditEntry) -> None:
        raise StoreError("database error: disk I/O error")

    monkeypatch.setattr(app.state.store, "record_audit", unavailable)
    with caplog.at_level(logging.ERROR):
        response = get(api, f"/api/v1/incidents/{INCIDENT}/capsule", token)

    assert response.status_code == 403
    assert any("not recorded in the audit log" in r.getMessage() for r in caplog.records)


def test_admins_read_the_audit_log_newest_first(api: TestClient, store: SqliteStore) -> None:
    token = register_operator(store, "root", role=Role.ADMIN, actor=ROOT)
    register_operator(store, "alice", actor=ROOT)
    store.record_audit(
        NewAuditEntry(
            occurred_at=NOW,
            actor=Actor(ActorKind.SYSTEM, "retention"),
            action=AuditAction.RETENTION_DELETE_EVENTS,
            target_kind=TargetKind.EVENTS,
            details={"telemetry": 3},
        )
    )

    response = get(api, "/api/v1/audit-log", token)

    assert response.status_code == 200
    body = response.json()
    assert body["next_cursor"] is None
    newest, alice, admin = body["entries"]
    assert newest == {
        "sequence": newest["sequence"],
        "occurred_at": "2026-11-28T12:00:00Z",
        "actor": {"kind": "system", "name": "retention"},
        "action": "retention.delete_events",
        "outcome": "succeeded",
        "target": {"kind": "events", "id": None},
        "details": {"telemetry": 3},
    }
    assert newest["sequence"] > alice["sequence"] > admin["sequence"]
    assert alice["actor"] == {"kind": "host", "name": "root"}
    assert (alice["action"], alice["target"]) == (
        "operator.register",
        {"kind": "operator", "id": "alice"},
    )
    assert alice["details"] == {"role": "viewer"}
    assert admin["details"] == {"role": "admin"}


def test_the_audit_log_is_filtered_and_paged(api: TestClient, store: SqliteStore) -> None:
    token = register_operator(store, "root", role=Role.ADMIN, actor=ROOT)
    for index in range(3):
        store.record_audit(
            NewAuditEntry(
                occurred_at=NOW + timedelta(seconds=index),
                actor=ROOT,
                action=AuditAction.DEVICE_REGISTER,
                target_kind=TargetKind.DEVICE,
                target=f"node-{index}",
            )
        )

    first = get(api, "/api/v1/audit-log", token, action="device.register", limit=2).json()
    second = get(
        api, "/api/v1/audit-log", token, action="device.register", cursor=first["next_cursor"]
    ).json()
    targeted = get(api, "/api/v1/audit-log", token, target="node-1").json()
    by_actor = get(api, "/api/v1/audit-log", token, actor="root", outcome="succeeded").json()

    assert [e["target"]["id"] for e in first["entries"]] == ["node-2", "node-1"]
    assert [e["target"]["id"] for e in second["entries"]] == ["node-0"]
    assert second["next_cursor"] is None
    assert [e["target"]["id"] for e in targeted["entries"]] == ["node-1"]
    assert len(by_actor["entries"]) == 4  # the three devices and the admin's registration


@pytest.mark.parametrize(
    ("params", "path"),
    [
        ({"cursor": "not-ours"}, "/query/cursor"),
        ({"cursor": "WyJ4Il0"}, "/query/cursor"),  # ["x"]
        ({"cursor": "WzBd"}, "/query/cursor"),  # [0]
        ({"action": "device.explode"}, "/query/action"),
        ({"outcome": "maybe"}, "/query/outcome"),
        ({"limit": 101}, "/query/limit"),
        ({"since": "yesterday"}, "/query/since"),
    ],
)
def test_invalid_audit_log_queries_are_refused(
    api: TestClient, store: SqliteStore, params: dict[str, Any], path: str
) -> None:
    token = register_operator(store, "root", role=Role.ADMIN)

    response = get(api, "/api/v1/audit-log", token, **params)

    assert response.status_code == 422
    assert path in [error["path"] for error in response.json()["errors"]]


def test_the_audit_log_cannot_be_changed_over_http(api: TestClient, store: SqliteStore) -> None:
    token = register_operator(store, "root", role=Role.ADMIN)
    headers = {"Authorization": f"Bearer {token}"}

    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert api.request(method, "/api/v1/audit-log", headers=headers).status_code == 405


def test_the_openapi_document_describes_roles_and_the_audit_log(api: TestClient) -> None:
    document = api.get("/api/openapi.json").json()

    assert "/api/v1/audit-log" in document["paths"]
    capsule = document["paths"]["/api/v1/incidents/{incident_id}/capsule"]["get"]
    assert "403" in capsule["responses"]
    me = document["components"]["schemas"]["CurrentOperator"]
    assert {"name", "role", "permissions"} <= set(me["properties"])
