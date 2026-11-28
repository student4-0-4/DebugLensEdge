"""Anomaly detectors and anomaly findings over HTTP, in capsules, and in `rules check` (ADR-019)."""

import asyncio
import io
import json
import shutil
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

import debuglens_api.app as app_module
from debuglens import Event, Source, TelemetryPayload
from debuglens_api.app import create_app
from debuglens_api.cli import main
from debuglens_api.config import Settings
from debuglens_api.correlation.engine import correlate_pending_evidence
from debuglens_api.devices import register_device
from debuglens_api.operators import register_operator
from debuglens_api.rules.engine import evaluate_pending_events
from debuglens_api.rules.loader import load_rules
from debuglens_api.storage.base import Role
from debuglens_api.storage.sqlite import SqliteStore

REPOSITORY = Path(__file__).resolve().parents[3]
EXAMPLE_DETECTORS = REPOSITORY / "examples" / "rules" / "anomalies.toml"
CAPSULE_SCHEMA = json.loads(
    (REPOSITORY / "schemas" / "capsule-v1.schema.json").read_text(encoding="utf-8")
)
NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
STEADY = (21.0, 21.2, 20.8, 21.1, 20.9, 21.0, 21.3, 20.7, 21.1, 20.9)


@pytest.fixture
def rules_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "rules"
    directory.mkdir()
    shutil.copy(EXAMPLE_DETECTORS, directory)
    return directory


@pytest.fixture
def manual_evaluation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the background workers, so that tests evaluate when they choose."""

    async def idle(*_: object, **__: object) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(app_module, "run_rule_evaluation", idle)
    monkeypatch.setattr(app_module, "run_correlation", idle)


@pytest.fixture
def api(rules_dir: Path, manual_evaluation: None) -> Iterator[TestClient]:
    del manual_evaluation
    with TestClient(create_app(Settings(rules_dir=rules_dir))) as client:
        yield client


def readings(values: list[float], device_id: str = "node-1") -> list[Event]:
    return [
        Event(
            name="sensor.temperature",
            source=Source(device_id=device_id),
            payload=TelemetryPayload(metric="temperature", value=value, unit="Cel"),
            occurred_at=NOW + timedelta(minutes=index),
        )
        for index, value in enumerate(values)
    ]


def spike(store: SqliteStore, rules_dir: Path) -> None:
    """Twenty ordinary readings, then a hot one; evaluate and correlate them."""
    register_device(store, "node-1")
    store.store_events("node-1", readings([*STEADY, *STEADY, 29.5]), NOW)
    rule_set = load_rules(rules_dir)
    evaluate_pending_events(
        store, rule_set.active, NOW + timedelta(hours=1), anomalies=rule_set.active_anomalies
    )
    correlate_pending_evidence(store, (), NOW + timedelta(hours=1))


def get(client: TestClient, path: str, token: str) -> dict[str, object]:
    response = client.get(path, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


def test_the_rules_endpoint_lists_the_detectors(
    api: TestClient, store: SqliteStore, rules_dir: Path
) -> None:
    spike(store, rules_dir)
    token = register_operator(store, "alice")

    body = get(api, "/api/v1/rules", token)

    detectors = body["anomaly_detectors"]
    assert isinstance(detectors, list)
    by_id = {detector["rule_id"]: detector for detector in detectors}
    temperature = by_id["health.temperature-anomaly"]
    assert {key: temperature[key] for key in ("metric", "unit", "method", "severity")} == {
        "metric": "temperature",
        "unit": "Cel",
        "method": "mad",
        "severity": "notice",
    }
    assert (temperature["baseline_samples"], temperature["min_samples"]) == (60, 20)
    assert (temperature["threshold"], temperature["min_deviation"]) == (3.5, 2.0)
    assert temperature["alpha"] is None
    assert (temperature["readings"], temperature["finding_count"]) == (21, 1)
    cpu = by_id["health.cpu-load-anomaly"]
    assert (cpu["method"], cpu["alpha"], cpu["direction"]) == ("ewma", 0.2, "above")
    assert (cpu["readings"], cpu["finding_count"], cpu["last_finding_at"]) == (0, 0, None)


def test_an_anomaly_finding_shows_its_numbers_and_explanation(
    api: TestClient, store: SqliteStore, rules_dir: Path
) -> None:
    spike(store, rules_dir)
    token = register_operator(store, "alice")

    page = get(api, "/api/v1/findings", token)
    findings = page["findings"]
    assert isinstance(findings, list)
    [listed] = findings
    detail = get(api, f"/api/v1/findings/{listed['finding_id']}", token)

    assert (listed["kind"], listed["rule_id"], listed["severity"]) == (
        "anomaly",
        "health.temperature-anomaly",
        "notice",
    )
    evidence = detail["evidence"]
    assert isinstance(evidence, list)
    [item] = evidence
    anomaly = item["anomaly"]
    assert (anomaly["method"], anomaly["value"], anomaly["unit"]) == ("mad", 29.5, "Cel")
    assert (anomaly["center"], anomaly["samples"], anomaly["threshold"]) == (21.0, 20, 3.5)
    assert anomaly["deviation"] == pytest.approx(8.5)
    assert anomaly["score"] > 3.5
    explanation = anomaly["explanation"]
    assert explanation.startswith("The reading 29.5 Cel is ")
    assert explanation.endswith("when they also differ by more than 2 Cel.")
    assert "%" not in anomaly["explanation"]


def test_incidents_tell_anomaly_findings_apart(
    api: TestClient, store: SqliteStore, rules_dir: Path
) -> None:
    spike(store, rules_dir)
    token = register_operator(store, "alice")

    incidents = get(api, "/api/v1/incidents", token)["incidents"]
    assert isinstance(incidents, list)
    [incident] = incidents
    detail = get(api, f"/api/v1/incidents/{incident['incident_id']}", token)

    findings = detail["findings"]
    assert isinstance(findings, list)
    assert [finding["kind"] for finding in findings] == ["anomaly"]


def test_a_capsule_holds_the_numbers_and_the_detector(
    api: TestClient, store: SqliteStore, rules_dir: Path
) -> None:
    spike(store, rules_dir)
    token = register_operator(store, "bob", role=Role.RESPONDER)
    incidents = get(api, "/api/v1/incidents", token)["incidents"]
    assert isinstance(incidents, list)
    incident_id = incidents[0]["incident_id"]

    response = api.get(
        f"/api/v1/incidents/{incident_id}/capsule", headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 200
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    folder = f"debuglens-capsule-{incident_id}"
    incident = json.loads(archive.read(f"{folder}/incident.json"))
    rules = json.loads(archive.read(f"{folder}/rules.json"))
    report = archive.read(f"{folder}/report.html").decode("utf-8")
    for document, definition in ((incident, "incident"), (rules, "rules")):
        schema = {
            "$schema": CAPSULE_SCHEMA["$schema"],
            "$defs": CAPSULE_SCHEMA["$defs"],
            "$ref": f"#/$defs/{definition}",
        }
        assert list(Draft202012Validator(schema).iter_errors(document)) == []
    [finding] = incident["findings"]
    assert finding["kind"] == "anomaly"
    [assessment] = finding["assessments"]
    assert (assessment["value"], assessment["anomalous"]) == (29.5, True)
    assert [d["rule_id"] for d in rules["anomaly_detectors"]] == ["health.temperature-anomaly"]
    assert rules["missing_rule_ids"] == []
    assert "Anomalous readings" in report
    assert "(statistical anomaly)" in report
    assert "The reading 29.5 Cel is" in report


def test_rules_check_lists_the_detectors(
    rules_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["rules", "check", str(rules_dir)])

    out, err = capsys.readouterr()
    assert code == 0
    assert "DETECTOR ID" in out
    assert "health.temperature-anomaly  temperature  mad     20-60 readings" in out
    assert err.splitlines()[-1] == (
        "0 rules and 2 anomaly detectors in 1 file are valid; 0 rules and "
        "2 anomaly detectors are enabled."
    )
