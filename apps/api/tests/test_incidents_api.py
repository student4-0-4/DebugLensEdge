"""Incidents and hypotheses for operators: GET /api/v1/incidents (ADR-013)."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import debuglens_api.app as app_module
from debuglens import (
    Correlation,
    Event,
    LogPayload,
    Severity,
    Source,
    TelemetryPayload,
)
from debuglens_api.api.v1.findings import encode_cursor
from debuglens_api.app import create_app
from debuglens_api.config import Settings
from debuglens_api.correlation.engine import correlate_pending_evidence
from debuglens_api.devices import register_device
from debuglens_api.operators import register_operator
from debuglens_api.problems import PROBLEM_MEDIA_TYPE
from debuglens_api.rules.engine import evaluate_pending_events
from debuglens_api.storage.base import Store
from debuglens_api.storage.sqlite import SqliteStore

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
TRACE_A = "4bf92f3577b34da6a3ce929d0e0e4736"
TRACE_B = "0af7651916cd43dd8448eb211c80319c"
UNKNOWN_ID = "0193f0c2-8e21-7f40-a1b2-c3d4e5f6a7b8"

RULES = """
format_version = 1

[[rules]]
id = "health.heat"
title = "Overheating"
severity = "warning"
window_seconds = 60

[rules.match]
metric = "temperature"
value = { above = 85 }

[[rules]]
id = "app.errors"
title = "Application errors"
severity = "error"
window_seconds = 60

[rules.match]
kind = "log"
severity = { at_least = "error" }

[[hypotheses]]
id = "heat-causes-errors"
title = "Overheating may cause application errors"
description = "Hot electronics fail."
cause = "health.heat"
effect = "app.errors"
"""


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """The application with the test rules; tests evaluate and correlate when they choose."""

    async def idle(*_: object, **__: object) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(app_module, "run_rule_evaluation", idle)
    monkeypatch.setattr(app_module, "run_correlation", idle)
    directory = tmp_path / "rules"
    directory.mkdir()
    (directory / "rules.toml").write_text(RULES, encoding="utf-8")
    return create_app(Settings(rules_dir=directory))


@pytest.fixture
def api(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client


@pytest.fixture
def operator_token(store: SqliteStore) -> str:
    return register_operator(store, "alice")


def stalled_fan(seconds: int, device_id: str = "node-1", trace: str | None = None) -> Event:
    return Event(
        name="fan.stalled",
        source=Source(device_id=device_id),
        payload=LogPayload(message="Fan stalled"),
        severity=Severity.WARNING,
        occurred_at=NOW + timedelta(seconds=seconds),
        correlation=None if trace is None else Correlation(trace_id=trace),
    )


def hot(seconds: int, device_id: str = "node-1", trace: str | None = None) -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id=device_id),
        payload=TelemetryPayload(metric="temperature", value=91.5, unit="Cel"),
        severity=Severity.WARNING,
        occurred_at=NOW + timedelta(seconds=seconds),
        correlation=None if trace is None else Correlation(trace_id=trace),
    )


def failing(seconds: int, device_id: str = "node-1", trace: str | None = None) -> Event:
    return Event(
        name="app.io_error",
        source=Source(device_id=device_id),
        payload=LogPayload(message="I/O error"),
        severity=Severity.ERROR,
        occurred_at=NOW + timedelta(seconds=seconds),
        correlation=None if trace is None else Correlation(trace_id=trace),
    )


def analyze(app: FastAPI) -> None:
    store: Store = app.state.store
    rules = app.state.rules
    evaluate_pending_events(store, rules.active, LATER)
    correlate_pending_evidence(store, rules.hypotheses, LATER)


def get(client: TestClient, path: str, token: str | None, **params: Any) -> httpx2.Response:
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return client.get(path, headers=headers, params=params)


@pytest.fixture
def incident(api: TestClient, app: FastAPI, store: SqliteStore) -> list[Event]:
    """node-1: a stalled fan, then overheating, then errors, all in one trace."""
    del api  # requested so that the application, and its store, are running
    for device_id in ("node-1", "node-2", "node-3"):
        store.add_device(device_id, device_id.ljust(64, "x"), NOW)
    events = [stalled_fan(-60, trace=TRACE_A), hot(0, trace=TRACE_A), failing(600, trace=TRACE_A)]
    store.store_events("node-1", events, NOW)
    analyze(app)
    return events


# -- access -------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/api/v1/incidents", f"/api/v1/incidents/{UNKNOWN_ID}"])
def test_incidents_need_an_operator_token(api: TestClient, store: SqliteStore, path: str) -> None:
    device_token = register_device(store, "node-1")

    missing = get(api, path, None)
    device = get(api, path, device_token)

    assert (missing.status_code, device.status_code) == (401, 401)


def test_hypothesis_rules_are_listed_with_the_rules(api: TestClient, operator_token: str) -> None:
    body = get(api, "/api/v1/rules", operator_token).json()

    assert body["hypothesis_rules"] == [
        {
            "rule_id": "heat-causes-errors",
            "title": "Overheating may cause application errors",
            "description": "Hot electronics fail.",
            "cause_rule_id": "health.heat",
            "effect_rule_id": "app.errors",
            "max_delay_seconds": 1800,
            "same_device": True,
            "source": "rules.toml",
        }
    ]


# -- listing ------------------------------------------------------------------------


def test_incidents_are_listed(api: TestClient, operator_token: str, incident: list[Event]) -> None:
    del incident
    response = get(api, "/api/v1/incidents", operator_token)

    assert response.status_code == 200
    body = response.json()
    assert body["next_cursor"] is None
    [listed] = body["incidents"]
    assert listed == {
        "incident_id": listed["incident_id"],
        "severity": "error",
        "first_seen_at": "2026-11-26T12:00:00Z",
        "last_seen_at": "2026-11-26T12:10:00Z",
        "finding_count": 2,
        "device_ids": ["node-1"],
        "device_count": 1,
        "titles": ["Overheating", "Application errors"],
        "hypothesis_count": 2,
        "created_at": "2026-11-26T13:00:00Z",
        "updated_at": "2026-11-26T13:00:00Z",
    }


def test_incidents_can_be_filtered_and_paged(
    api: TestClient, app: FastAPI, store: SqliteStore, operator_token: str, incident: list[Event]
) -> None:
    del incident
    store.store_events("node-2", [hot(0, "node-2")], NOW)
    analyze(app)

    first = get(api, "/api/v1/incidents", operator_token, limit=1).json()
    second = get(
        api, "/api/v1/incidents", operator_token, limit=1, cursor=first["next_cursor"]
    ).json()
    by_device = get(api, "/api/v1/incidents", operator_token, device_id="node-2").json()
    severe = get(api, "/api/v1/incidents", operator_token, min_severity="error").json()

    assert first["next_cursor"] is not None
    assert second["next_cursor"] is None
    assert first["incidents"][0]["incident_id"] > second["incidents"][0]["incident_id"]
    assert [i["device_ids"] for i in by_device["incidents"]] == [["node-2"]]
    assert [i["severity"] for i in severe["incidents"]] == ["error"]


@pytest.mark.parametrize(
    "params",
    [{"cursor": "not-a-cursor"}, {"limit": 0}, {"min_severity": "fatal"}, {"colour": "red"}],
)
def test_invalid_parameters_are_refused(
    api: TestClient, operator_token: str, params: dict[str, Any]
) -> None:
    response = get(api, "/api/v1/incidents", operator_token, **params)

    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE


def test_a_cursor_of_another_list_still_pages(api: TestClient, operator_token: str) -> None:
    response = get(api, "/api/v1/incidents", operator_token, cursor=encode_cursor(UNKNOWN_ID))

    assert response.status_code == 200
    assert response.json() == {"incidents": [], "next_cursor": None}


# -- one incident ---------------------------------------------------------------------


def test_an_incident_comes_with_findings_hypotheses_and_evidence(
    api: TestClient, operator_token: str, incident: list[Event]
) -> None:
    stalled, heat_event, error_event = incident
    [listed] = get(api, "/api/v1/incidents", operator_token).json()["incidents"]

    response = get(api, f"/api/v1/incidents/{listed['incident_id']}", operator_token)

    assert response.status_code == 200
    body = response.json()
    heat_finding, errors_finding = body["findings"]
    assert (heat_finding["rule_id"], errors_finding["rule_id"]) == ("health.heat", "app.errors")
    declared, traced = body["hypotheses"]
    assert declared == {
        "rank": 1,
        "basis": "declared",
        "relation": {
            "rule_id": "heat-causes-errors",
            "title": "Overheating may cause application errors",
            "description": "Hot electronics fail.",
        },
        "trace_id": None,
        "cause_finding_id": heat_finding["finding_id"],
        "cause_event": {
            "event_id": str(heat_event.event_id),
            "device_id": "node-1",
            "kind": "telemetry",
            "name": "sensor.temperature",
            "severity": "warning",
            "occurred_at": "2026-11-26T12:00:00Z",
        },
        "effect_finding_ids": [errors_finding["finding_id"]],
        "evidence_event_ids": [str(heat_event.event_id), str(error_event.event_id)],
    }
    assert (traced["rank"], traced["basis"], traced["trace_id"]) == (2, "trace", TRACE_A)
    assert traced["cause_finding_id"] is None
    assert traced["cause_event"]["name"] == "fan.stalled"
    assert traced["effect_finding_ids"] == [
        heat_finding["finding_id"],
        errors_finding["finding_id"],
    ]
    cited = [stored["event"]["event_id"] for stored in body["cited_events"]]
    assert cited == [str(stalled.event_id), str(heat_event.event_id), str(error_event.event_id)]
    assert body["trace_ids"] == [TRACE_A]
    trace_events = [(e["event"]["name"], e["finding_ids"]) for e in body["trace_events"]]
    assert trace_events == [
        ("fan.stalled", []),
        ("sensor.temperature", [heat_finding["finding_id"]]),
        ("app.io_error", [errors_finding["finding_id"]]),
    ]


@pytest.mark.parametrize("incident_id", [UNKNOWN_ID, "not-a-uuid", UNKNOWN_ID.upper()])
def test_unknown_incidents_are_not_found(
    api: TestClient, operator_token: str, incident_id: str
) -> None:
    response = get(api, f"/api/v1/incidents/{incident_id}", operator_token)

    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE


def test_a_merged_incident_leads_to_the_incident_it_joined(
    api: TestClient, app: FastAPI, store: SqliteStore, operator_token: str
) -> None:
    del api
    for device_id in ("node-1", "node-2", "node-3"):
        store.add_device(device_id, device_id.ljust(64, "x"), NOW)
    store.store_events("node-1", [failing(0, "node-1", TRACE_A)], NOW)
    analyze(app)
    store.store_events("node-2", [failing(0, "node-2", TRACE_B)], NOW)
    analyze(app)
    with TestClient(app) as client:
        ids = sorted(
            i["incident_id"]
            for i in get(client, "/api/v1/incidents", operator_token).json()["incidents"]
        )
        store.store_events(
            "node-3", [failing(5000, "node-3", TRACE_A), failing(5000, "node-3", TRACE_B)], NOW
        )
        analyze(app)

        response = get(client, f"/api/v1/incidents/{ids[1]}", operator_token)

    assert response.status_code == 200
    assert response.json()["incident_id"] == ids[0]
    assert response.json()["device_ids"] == ["node-1", "node-2", "node-3"]
