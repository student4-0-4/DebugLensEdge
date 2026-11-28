"""AI analysis over HTTP: review, approve, run in the background, read (ADR-015)."""

import asyncio
import hashlib
import json
import logging
import re
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from ai_testing import FakeProviderServer, Reply, answer, ollama_reply
from fastapi import FastAPI
from fastapi.testclient import TestClient

import debuglens_api.app as app_module
import debuglens_api.storage.sqlite as sqlite_module
from debuglens import Event, LogPayload, Severity, Source
from debuglens_api.ai.provider import canonical_json
from debuglens_api.ai.worker import CONFIGURATION_CHANGED, SWITCHED_OFF
from debuglens_api.app import create_app
from debuglens_api.config import Settings
from debuglens_api.correlation.engine import correlate_pending_evidence
from debuglens_api.operators import register_operator
from debuglens_api.rules.engine import evaluate_pending_events
from debuglens_api.storage.base import AuditAction, AuditQuery, IncidentQuery, Role, Store
from debuglens_api.storage.sqlite import SqliteStore

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
UNKNOWN = "0193f0c2-8e21-7f40-a1b2-c3d4e5f6a7b8"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
RULES = """
format_version = 1

[[rules]]
id = "app.errors"
title = "Application errors"
severity = "error"
window_seconds = 60

[rules.match]
kind = "log"
severity = { at_least = "error" }
"""


async def idle(*_: object, **__: object) -> None:
    await asyncio.Event().wait()


@pytest.fixture
def ollama() -> Iterator[FakeProviderServer]:
    with FakeProviderServer(default=ollama_reply(answer([("Storage failed.", ["F1", "E1"])]))) as (
        server
    ):
        yield server


@pytest.fixture
def rules_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "rules"
    directory.mkdir()
    (directory / "rules.toml").write_text(RULES, encoding="utf-8")
    return directory


@pytest.fixture(autouse=True)
def quiet_background(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests evaluate rules and correlate when they choose; the AI worker runs."""
    monkeypatch.setattr(app_module, "run_rule_evaluation", idle)
    monkeypatch.setattr(app_module, "run_correlation", idle)


def ai_settings(rules_dir: Path, ollama: FakeProviderServer, model: str = "llama3.2") -> Settings:
    return Settings(
        rules_dir=rules_dir, ai_provider="ollama", ai_model=model, ai_ollama_url=ollama.url
    )


@pytest.fixture
def app(rules_dir: Path, ollama: FakeProviderServer) -> FastAPI:
    return create_app(ai_settings(rules_dir, ollama))


@pytest.fixture
def api(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client


@pytest.fixture
def token(store: SqliteStore) -> str:
    return register_operator(store, "alice", role=Role.RESPONDER)


def headers(token: str | None) -> dict[str, str]:
    return {} if token is None else {"Authorization": f"Bearer {token}"}


def incident_with_errors(app: FastAPI, store: SqliteStore, message: str = "I/O error") -> str:
    store.add_device("node-1", "a" * 64, NOW)
    events = [
        Event(
            name="app.io_error",
            source=Source(device_id="node-1"),
            payload=LogPayload(message=message),
            severity=Severity.ERROR,
            occurred_at=NOW + timedelta(seconds=index),
        )
        for index in range(2)
    ]
    store.store_events("node-1", events, NOW)
    live: Store = app.state.store
    evaluate_pending_events(live, app.state.rules.active, LATER)
    correlate_pending_evidence(live, (), LATER)
    [incident] = live.query_incidents(IncidentQuery(limit=10)).incidents
    return incident.incident_id


def preview(api: TestClient, token: str, incident_id: str) -> dict[str, Any]:
    response = api.get(f"/api/v1/incidents/{incident_id}/analysis-request", headers=headers(token))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def approve(api: TestClient, token: str, incident_id: str, digest: str) -> httpx2.Response:
    return api.post(
        f"/api/v1/incidents/{incident_id}/analyses",
        headers=headers(token),
        json={"request_sha256": digest},
    )


def wait_for(api: TestClient, token: str, incident_id: str) -> dict[str, Any]:
    """The incident's newest analysis once it has ended."""
    deadline = time.monotonic() + 10
    while True:
        response = api.get(f"/api/v1/incidents/{incident_id}/analyses", headers=headers(token))
        assert response.status_code == 200
        newest: dict[str, Any] = response.json()["analyses"][0]
        if newest["status"] in {"completed", "failed"} or time.monotonic() > deadline:
            return newest
        time.sleep(0.05)


# -- the provider ----------------------------------------------------------------------


def test_the_provider_is_shown_to_signed_in_operators(
    api: TestClient, token: str, ollama: FakeProviderServer
) -> None:
    assert api.get("/api/v1/ai/provider").status_code == 401
    response = api.get("/api/v1/ai/provider", headers=headers(token))

    assert response.json() == {
        "enabled": True,
        "provider": "ollama",
        "location": "local",
        "model": "llama3.2",
        "url": f"{ollama.url}/api/chat",
    }


def test_ai_analysis_is_off_unless_configured(rules_dir: Path, store: SqliteStore) -> None:
    token = register_operator(store, "alice", role=Role.RESPONDER)
    with TestClient(create_app(Settings(rules_dir=rules_dir))) as client:
        provider = client.get("/api/v1/ai/provider", headers=headers(token))
        reviewed = client.get(
            f"/api/v1/incidents/{UNKNOWN}/analysis-request", headers=headers(token)
        )
        requested = client.post(
            f"/api/v1/incidents/{UNKNOWN}/analyses",
            headers=headers(token),
            json={"request_sha256": "0" * 64},
        )

    assert provider.json() == {
        "enabled": False,
        "provider": None,
        "location": None,
        "model": None,
        "url": None,
    }
    assert (reviewed.status_code, reviewed.json()["reason"]) == (409, "ai_off")
    assert (requested.status_code, requested.json()["reason"]) == (409, "ai_off")


# -- reviewing and requesting ----------------------------------------------------------


def test_the_review_shows_exactly_what_would_be_sent(
    api: TestClient,
    app: FastAPI,
    store: SqliteStore,
    token: str,
    ollama: FakeProviderServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    incident_id = incident_with_errors(app, store, message="disk full on /dev/sda1")

    with caplog.at_level(logging.INFO, logger="debuglens_api.api.v1.analyses"):
        reviewed = preview(api, token, incident_id)

    body = reviewed["body"]
    assert reviewed["sha256"] == hashlib.sha256(canonical_json(body)).hexdigest()
    assert reviewed["bytes"] == len(canonical_json(body))
    assert (reviewed["provider"], reviewed["location"], reviewed["model"]) == (
        "ollama",
        "local",
        "llama3.2",
    )
    assert reviewed["url"] == f"{ollama.url}/api/chat"
    assert reviewed["headers"] == {"Content-Type": "application/json", "Accept": "application/json"}
    assert reviewed["counts"] == {
        "findings": 1,
        "hypotheses": 0,
        "events": 2,
        "omitted_findings": 0,
        "omitted_events": 0,
    }
    assert isinstance(body, dict)
    messages = body["messages"]
    assert json.loads(messages[1]["content"]) == reviewed["brief"]
    assert UUID.search(messages[1]["content"]) is None
    assert ollama.requests == []  # reviewing sends nothing
    [record] = [r for r in caplog.records if r.getMessage() == "AI analysis request reviewed"]
    assert record.__dict__["operator"] == "alice"
    assert "disk full" not in str(record.__dict__)


def test_an_approved_request_is_sent_exactly_as_reviewed_and_its_answer_checked(
    api: TestClient,
    app: FastAPI,
    store: SqliteStore,
    token: str,
    ollama: FakeProviderServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    incident_id = incident_with_errors(app, store)
    reviewed = preview(api, token, incident_id)

    with caplog.at_level(logging.INFO, logger="debuglens_api"):
        response = approve(api, token, incident_id, str(reviewed["sha256"]))
        done = wait_for(api, token, incident_id)

    assert response.status_code == 202, response.text
    pending = response.json()
    assert (pending["status"], pending["ai_generated"], pending["requested_by"]) == (
        "pending",
        True,
        "alice",
    )
    [sent] = ollama.requests
    assert sent.body == canonical_json(reviewed["body"])
    assert done["status"] == "completed", done
    assert (done["analysis_id"], done["answered_by"]) == (pending["analysis_id"], "llama3.2:latest")
    [statement] = done["summary"]
    assert statement["text"] == "Storage failed."
    [finding] = done["cited_findings"]
    assert statement["finding_ids"] == [finding["finding_id"]]
    assert finding["title"] == "Application errors"
    [event] = done["cited_events"]
    assert statement["event_ids"] == [event["event_id"]]
    assert (event["name"], event["kind"], event["stored"]) == ("app.io_error", "log", True)
    assert done["request_sha256"] == reviewed["sha256"]
    [requested] = [r for r in caplog.records if r.getMessage() == "AI analysis requested"]
    assert (requested.__dict__["operator"], requested.__dict__["model"]) == ("alice", "llama3.2")
    assert requested.__dict__["location"] == "local"
    assert "Storage failed" not in str([r.__dict__ for r in caplog.records])

    detail = api.get(f"/api/v1/analyses/{pending['analysis_id']}", headers=headers(token))
    assert detail.status_code == 200
    stored = detail.json()
    assert stored["request"] == {"url": f"{ollama.url}/api/chat", "body": reviewed["body"]}
    assert stored["output"] == answer([("Storage failed.", ["F1", "E1"])])
    assert stored["labels"]["F1"] == {"kind": "finding", "id": finding["finding_id"], "rank": None}


def test_a_request_is_refused_when_the_incident_changed_since_the_review(
    api: TestClient, app: FastAPI, store: SqliteStore, token: str, ollama: FakeProviderServer
) -> None:
    incident_id = incident_with_errors(app, store)
    reviewed = preview(api, token, incident_id)
    store.store_events(
        "node-1",
        [
            Event(
                name="app.io_error",
                source=Source(device_id="node-1"),
                payload=LogPayload(message="I/O error again"),
                severity=Severity.ERROR,
                occurred_at=NOW + timedelta(seconds=30),
            )
        ],
        NOW,
    )
    evaluate_pending_events(app.state.store, app.state.rules.active, LATER)
    correlate_pending_evidence(app.state.store, (), LATER)

    response = approve(api, token, incident_id, str(reviewed["sha256"]))

    assert (response.status_code, response.json()["reason"]) == (409, "request_changed")
    assert ollama.requests == []
    requests = AuditQuery(limit=10, action=AuditAction.AI_ANALYSIS_REQUEST)
    assert store.audit_entries(requests).entries == []  # nothing was requested


def test_every_request_is_recorded_in_the_audit_log(
    api: TestClient, app: FastAPI, store: SqliteStore, token: str, ollama: FakeProviderServer
) -> None:
    incident_id = incident_with_errors(app, store)
    reviewed = preview(api, token, incident_id)

    response = approve(api, token, incident_id, str(reviewed["sha256"]))
    wait_for(api, token, incident_id)

    assert response.status_code == 202, response.text
    requests = AuditQuery(limit=10, action=AuditAction.AI_ANALYSIS_REQUEST)
    [entry] = store.audit_entries(requests).entries
    assert (entry.actor_kind, entry.actor, entry.action, entry.outcome) == (
        "operator",
        "alice",
        "ai_analysis.request",
        "succeeded",
    )
    assert (entry.target_kind, entry.target) == ("incident", incident_id)
    assert entry.details == {
        "analysis_id": response.json()["analysis_id"],
        "provider": "ollama",
        "location": "local",
        "model": "llama3.2",
        "url": f"{ollama.url}/api/chat",
        "request_sha256": reviewed["sha256"],
        "bytes": reviewed["bytes"],
    }


def test_one_analysis_of_an_incident_runs_at_a_time(
    rules_dir: Path,
    store: SqliteStore,
    token: str,
    ollama: FakeProviderServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app_module, "run_analyses", idle)  # requests stay pending
    app = create_app(ai_settings(rules_dir, ollama))
    with TestClient(app) as client:
        incident_id = incident_with_errors(app, store)
        digest = str(preview(client, token, incident_id)["sha256"])

        first = approve(client, token, incident_id, digest)
        second = approve(client, token, incident_id, digest)

    assert first.status_code == 202
    assert (second.status_code, second.json()["reason"]) == (409, "analysis_in_progress")


def test_too_many_waiting_analyses_are_refused(
    api: TestClient,
    app: FastAPI,
    store: SqliteStore,
    token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sqlite_module, "MAX_WAITING_ANALYSES", 0)
    incident_id = incident_with_errors(app, store)

    response = approve(api, token, incident_id, str(preview(api, token, incident_id)["sha256"]))

    assert response.status_code == 429
    assert response.headers["retry-after"] == "60"


@pytest.mark.parametrize(
    ("body", "content_type", "status"),
    [
        (b'{"request_sha256": "nope"}', "application/json", 422),
        (b'{"request_sha256": "' + b"0" * 64 + b'", "extra": 1}', "application/json", 422),
        (b"not json", "application/json", 422),
        (b'{"request_sha256": "' + b"0" * 64 + b'"}', "text/plain", 415),
        (b'{"request_sha256": "' + b"0" * 64 + b'"}' + b" " * 2000, "application/json", 413),
    ],
)
def test_invalid_approvals_are_refused(
    api: TestClient, token: str, body: bytes, content_type: str, status: int
) -> None:
    response = api.post(
        f"/api/v1/incidents/{UNKNOWN}/analyses",
        headers={**headers(token), "Content-Type": content_type},
        content=body,
    )

    assert response.status_code == status
    assert "nope" not in response.text


def test_a_failed_provider_call_is_recorded(
    api: TestClient, app: FastAPI, store: SqliteStore, token: str, ollama: FakeProviderServer
) -> None:
    ollama.reply(Reply(status=404, body={"error": "model 'llama3.2' not found"}))
    incident_id = incident_with_errors(app, store)

    approve(api, token, incident_id, str(preview(api, token, incident_id)["sha256"]))
    done = wait_for(api, token, incident_id)

    assert done["status"] == "failed"
    assert "ollama pull llama3.2" in str(done["error"])
    assert (done["summary"], done["ranking"]) == ([], [])


@pytest.mark.parametrize("incident_id", [UNKNOWN, "not-a-uuid"])
def test_unknown_incidents_have_no_analyses(api: TestClient, token: str, incident_id: str) -> None:
    assert (
        api.get(f"/api/v1/incidents/{incident_id}/analyses", headers=headers(token)).status_code
        == 404
    )
    assert (
        api.get(
            f"/api/v1/incidents/{incident_id}/analysis-request", headers=headers(token)
        ).status_code
        == 404
    )
    assert approve(api, token, incident_id, "0" * 64).status_code == 404


@pytest.mark.parametrize("analysis_id", [UNKNOWN, "not-a-uuid"])
def test_unknown_analyses_are_not_found(api: TestClient, token: str, analysis_id: str) -> None:
    response = api.get(f"/api/v1/analyses/{analysis_id}", headers=headers(token))

    assert response.status_code == 404


def test_every_endpoint_needs_an_operator_token(api: TestClient) -> None:
    paths = [
        ("GET", "/api/v1/ai/provider"),
        ("GET", f"/api/v1/incidents/{UNKNOWN}/analysis-request"),
        ("GET", f"/api/v1/incidents/{UNKNOWN}/analyses"),
        ("POST", f"/api/v1/incidents/{UNKNOWN}/analyses"),
        ("GET", f"/api/v1/analyses/{UNKNOWN}"),
    ]

    for method, path in paths:
        assert api.request(method, path, json={}).status_code == 401, path


# -- restarts ---------------------------------------------------------------------------


def test_waiting_analyses_fail_when_ai_analysis_is_switched_off(
    rules_dir: Path,
    store: SqliteStore,
    token: str,
    ollama: FakeProviderServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(app_module, "run_analyses", idle)
    app = create_app(ai_settings(rules_dir, ollama))
    with TestClient(app) as client:
        incident_id = incident_with_errors(app, store)
        approve(client, token, incident_id, str(preview(client, token, incident_id)["sha256"]))

    with TestClient(create_app(Settings(rules_dir=rules_dir))) as client:
        [analysis] = client.get(
            f"/api/v1/incidents/{incident_id}/analyses", headers=headers(token)
        ).json()["analyses"]

    assert (analysis["status"], analysis["error"]) == ("failed", SWITCHED_OFF)
    assert ollama.requests == []


def test_waiting_analyses_are_not_sent_to_another_model(
    rules_dir: Path,
    store: SqliteStore,
    token: str,
    ollama: FakeProviderServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(app_module, "run_analyses", idle)
        app = create_app(ai_settings(rules_dir, ollama))
        with TestClient(app) as client:
            incident_id = incident_with_errors(app, store)
            approve(client, token, incident_id, str(preview(client, token, incident_id)["sha256"]))

    with TestClient(create_app(ai_settings(rules_dir, ollama, model="qwen2.5"))) as client:
        analysis = wait_for(client, token, incident_id)

    assert (analysis["status"], analysis["error"]) == ("failed", CONFIGURATION_CHANGED)
    assert ollama.requests == []


def test_the_endpoints_are_documented(api: TestClient) -> None:
    document = api.get("/api/openapi.json").json()
    paths = document["paths"]

    assert "get" in paths["/api/v1/ai/provider"]
    assert "get" in paths["/api/v1/incidents/{incident_id}/analysis-request"]
    operation = paths["/api/v1/incidents/{incident_id}/analyses"]["post"]
    assert {"202", "401", "404", "409", "422", "429", "503"} <= set(operation["responses"])
    assert operation["requestBody"]["required"] is True
    assert "get" in paths["/api/v1/incidents/{incident_id}/analyses"]
    assert "get" in paths["/api/v1/analyses/{analysis_id}"]
