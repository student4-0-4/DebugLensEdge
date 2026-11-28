"""Detection rules and findings for operators: GET /api/v1/rules and /api/v1/findings (ADR-012)."""

import asyncio
import re
import time
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import debuglens_api.app as app_module
from debuglens import (
    Event,
    SecurityCategory,
    SecurityOutcome,
    SecurityPayload,
    Severity,
    Source,
)
from debuglens_api.api.v1.findings import encode_cursor
from debuglens_api.app import create_app
from debuglens_api.config import Settings
from debuglens_api.devices import register_device
from debuglens_api.operators import register_operator
from debuglens_api.problems import PROBLEM_MEDIA_TYPE
from debuglens_api.rules.engine import evaluate_pending_events
from debuglens_api.rules.loader import RuleError
from debuglens_api.rules.model import Rule
from debuglens_api.storage.base import Store
from debuglens_api.storage.sqlite import SqliteStore

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)

RULES = """
format_version = 1

[[rules]]
id = "auth.failure"
title = "Authentication failure"
severity = "notice"
window_seconds = 60

[rules.match]
kind = "security"
outcome = "failure"

[[rules]]
id = "auth.repeated-failures"
title = "Repeated authentication failures"
description = "Three failures within a minute."
severity = "warning"
threshold = 3
window_seconds = 60

[rules.match]
kind = "security"
outcome = "failure"
action = { one_of = ["login", "sudo"] }

[[rules]]
id = "health.overheating"
title = "Overheating"
severity = "error"
enabled = false

[rules.match]
metric = "temperature"
value = { above = 85 }

[[rules.match.attributes]]
name = "zone"
equals = "north"
"""


@pytest.fixture
def rules_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "rules"
    directory.mkdir()
    (directory / "rules.toml").write_text(RULES, encoding="utf-8")
    return directory


@pytest.fixture
def manual_evaluation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the background evaluator, so that tests evaluate when they choose."""

    async def idle(*_: object, **__: object) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(app_module, "run_rule_evaluation", idle)
    monkeypatch.setattr(app_module, "run_correlation", idle)


@pytest.fixture
def app(rules_dir: Path) -> FastAPI:
    return create_app(Settings(rules_dir=rules_dir))


@pytest.fixture
def api(app: FastAPI, manual_evaluation: None) -> Iterator[TestClient]:
    del manual_evaluation
    with TestClient(app) as client:
        yield client


@pytest.fixture
def operator_token(store: SqliteStore) -> str:
    return register_operator(store, "alice")


def failure(seconds: int, device_id: str = "node-1", action: str = "login") -> Event:
    return Event(
        name="auth.login_failed",
        source=Source(device_id=device_id),
        payload=SecurityPayload(
            category=SecurityCategory.AUTHENTICATION, action=action, outcome=SecurityOutcome.FAILURE
        ),
        severity=Severity.WARNING,
        occurred_at=NOW + timedelta(seconds=seconds),
    )


def evaluate(app: FastAPI) -> None:
    rules: Sequence[Rule] = app.state.rules.rules
    store: Store = app.state.store
    evaluate_pending_events(store, rules, NOW + timedelta(hours=1))


def get(client: TestClient, path: str, token: str | None, **params: Any) -> httpx2.Response:
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return client.get(path, headers=headers, params=params)


@pytest.fixture
def three_findings(api: TestClient, app: FastAPI, store: SqliteStore) -> list[Event]:
    """node-1: three failures (two findings); node-2: one failure (one finding)."""
    del api  # requested so that the application, and its store, are running
    store.add_device("node-1", "a" * 64, NOW)
    store.add_device("node-2", "b" * 64, NOW)
    events = [failure(0), failure(10), failure(20)]
    store.store_events("node-1", events, NOW)
    store.store_events("node-2", [failure(5, "node-2")], NOW)
    evaluate(app)
    return events


# -- access -------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/rules",
        "/api/v1/findings",
        "/api/v1/findings/0193f0c2-8e21-7f40-a1b2-c3d4e5f6a7b8",
    ],
)
def test_rules_and_findings_need_an_operator_token(
    api: TestClient, store: SqliteStore, path: str
) -> None:
    device_token = register_device(store, "node-1")

    missing = get(api, path, None)
    device = get(api, path, device_token)

    assert (missing.status_code, device.status_code) == (401, 401)
    assert missing.headers["www-authenticate"] == 'Bearer realm="debuglens-operators"'


# -- rules ----------------------------------------------------------------------


def test_the_loaded_rules_are_listed(api: TestClient, operator_token: str) -> None:
    response = get(api, "/api/v1/rules", operator_token)

    assert response.status_code == 200
    body = response.json()
    assert body["rules_configured"] is True
    assert [rule["rule_id"] for rule in body["rules"]] == [
        "auth.failure",
        "auth.repeated-failures",
        "health.overheating",
    ]
    repeated = body["rules"][1]
    assert repeated == {
        "rule_id": "auth.repeated-failures",
        "title": "Repeated authentication failures",
        "description": "Three failures within a minute.",
        "severity": "warning",
        "enabled": True,
        "threshold": 3,
        "window_seconds": 60,
        "source": "rules.toml",
        "conditions": [
            {"field": "kind", "operator": "equals", "value": "security"},
            {"field": "outcome", "operator": "equals", "value": "failure"},
            {"field": "action", "operator": "one_of", "value": ["login", "sudo"]},
        ],
        "finding_count": 0,
        "last_finding_at": None,
    }
    overheating = body["rules"][2]
    assert overheating["enabled"] is False
    assert overheating["conditions"] == [
        {"field": "metric", "operator": "equals", "value": "temperature"},
        {"field": "value", "operator": "above", "value": 85},
        {"field": "attributes.zone", "operator": "equals", "value": "north"},
    ]


def test_rules_show_their_findings(
    api: TestClient, operator_token: str, three_findings: list[Event]
) -> None:
    del three_findings
    rules = get(api, "/api/v1/rules", operator_token).json()["rules"]

    counts = {rule["rule_id"]: (rule["finding_count"], rule["last_finding_at"]) for rule in rules}
    assert counts == {
        "auth.failure": (2, "2026-11-25T13:00:00Z"),
        "auth.repeated-failures": (1, "2026-11-25T13:00:00Z"),
        "health.overheating": (0, None),
    }


def test_without_a_rules_directory_no_rules_are_listed(
    manual_evaluation: None, store: SqliteStore
) -> None:
    del manual_evaluation
    token = register_operator(store, "alice")

    with TestClient(create_app(Settings())) as client:
        body = get(client, "/api/v1/rules", token).json()

    assert body == {
        "rules_configured": False,
        "rules": [],
        "hypothesis_rules": [],
        "anomaly_detectors": [],
    }


def test_invalid_rule_files_stop_the_application(tmp_path: Path) -> None:
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "bad.toml").write_text("format_version = 2\n", encoding="utf-8")

    with pytest.raises(RuleError, match=re.escape("bad.toml: format_version: must be 1")):
        create_app(Settings(rules_dir=broken))


# -- findings -------------------------------------------------------------------


def test_findings_are_listed_newest_first(
    api: TestClient, operator_token: str, three_findings: list[Event]
) -> None:
    del three_findings
    response = get(api, "/api/v1/findings", operator_token)

    assert response.status_code == 200
    body = response.json()
    findings = body["findings"]
    assert sorted((f["rule_id"], f["device_id"], f["event_count"]) for f in findings) == [
        ("auth.failure", "node-1", 3),
        ("auth.failure", "node-2", 1),
        ("auth.repeated-failures", "node-1", 3),
    ]
    ids = [finding["finding_id"] for finding in findings]
    assert ids == sorted(ids, reverse=True)
    assert body["next_cursor"] is None
    repeated = next(f for f in findings if f["rule_id"] == "auth.repeated-failures")
    assert repeated["title"] == "Repeated authentication failures"
    assert repeated["severity"] == "warning"
    assert repeated["first_seen_at"] == "2026-11-25T12:00:00Z"
    assert repeated["last_seen_at"] == "2026-11-25T12:00:20Z"
    assert repeated["created_at"] == repeated["updated_at"] == "2026-11-25T13:00:00Z"


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"rule_id": "auth.repeated-failures"}, [("auth.repeated-failures", "node-1")]),
        ({"device_id": "node-2"}, [("auth.failure", "node-2")]),
        ({"min_severity": "warning"}, [("auth.repeated-failures", "node-1")]),
        ({"rule_id": "health.overheating"}, []),
    ],
)
def test_findings_can_be_filtered(
    api: TestClient,
    operator_token: str,
    three_findings: list[Event],
    params: dict[str, str],
    expected: list[tuple[str, str]],
) -> None:
    del three_findings
    findings = get(api, "/api/v1/findings", operator_token, **params).json()["findings"]

    assert [(f["rule_id"], f["device_id"]) for f in findings] == expected


def test_findings_are_paged_with_a_cursor(
    api: TestClient, operator_token: str, three_findings: list[Event]
) -> None:
    del three_findings
    seen: list[str] = []
    cursor: str | None = None
    for _ in range(3):
        params = {"limit": "1"} if cursor is None else {"limit": "1", "cursor": cursor}
        body = get(api, "/api/v1/findings", operator_token, **params).json()
        seen.extend(finding["finding_id"] for finding in body["findings"])
        cursor = body["next_cursor"]
    assert cursor is None
    assert len(set(seen)) == 3
    assert seen == sorted(seen, reverse=True)


@pytest.mark.parametrize(
    "params",
    [
        {"cursor": "not-a-cursor"},
        {"cursor": encode_cursor("0193f0c2-8e21-7f40-a1b2-c3d4e5f6a7b8")[:-2]},
        {"limit": "0"},
        {"limit": "101"},
        {"min_severity": "fatal"},
        {"colour": "red"},
    ],
)
def test_invalid_finding_queries_are_refused(
    api: TestClient, operator_token: str, params: dict[str, str]
) -> None:
    response = get(api, "/api/v1/findings", operator_token, **params)

    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE


def test_a_finding_is_returned_with_its_evidence(
    api: TestClient, operator_token: str, three_findings: list[Event]
) -> None:
    listed = get(api, "/api/v1/findings", operator_token, rule_id="auth.repeated-failures")
    [summary] = listed.json()["findings"]

    response = get(api, f"/api/v1/findings/{summary['finding_id']}", operator_token)

    assert response.status_code == 200
    detail = response.json()
    assert {key: value for key, value in detail.items() if key != "evidence"} == summary
    assert [item["event"]["event_id"] for item in detail["evidence"]] == [
        str(event.event_id) for event in three_findings
    ]
    assert all(item["received_at"] == "2026-11-25T12:00:00Z" for item in detail["evidence"])


@pytest.mark.parametrize(
    "finding_id", ["0193f0c2-8e21-7f40-a1b2-c3d4e5f6a7b8", "not-a-finding", "A" * 36]
)
def test_unknown_findings_are_not_found(
    api: TestClient, operator_token: str, finding_id: str
) -> None:
    response = get(api, f"/api/v1/findings/{finding_id}", operator_token)

    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE


# -- the background evaluator ---------------------------------------------------------


def test_findings_appear_shortly_after_ingestion(
    app: FastAPI, store: SqliteStore, operator_token: str
) -> None:
    device_token = register_device(store, "node-1")
    batch = {"events": [failure(seconds).to_dict() for seconds in (0, 10, 20)]}

    with TestClient(app) as client:
        stored = client.post(
            "/api/v1/events", json=batch, headers={"Authorization": f"Bearer {device_token}"}
        )
        deadline = time.monotonic() + 15
        findings: list[dict[str, Any]] = []
        while time.monotonic() < deadline and len(findings) < 2:
            findings = get(client, "/api/v1/findings", operator_token).json()["findings"]
            time.sleep(0.1)

    assert stored.status_code == 200
    assert sorted(f["rule_id"] for f in findings) == ["auth.failure", "auth.repeated-failures"]
    assert store.count_pending_events() == 0
