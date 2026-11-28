"""Anomaly detection in each step of rule evaluation, on every storage backend (ADR-019)."""

import json
import random
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from debuglens import Event, Severity, Source, TelemetryPayload
from debuglens_api.anomalies.model import AnomalyDetector, Method
from debuglens_api.rules.engine import EvaluationReport, evaluate_pending_events
from debuglens_api.rules.model import Condition, Operator, Rule
from debuglens_api.storage.base import FindingKind, FindingQuery, Store

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)

TEMPERATURE = AnomalyDetector(
    rule_id="health.temperature-anomaly",
    title="Unusual temperature",
    metric="temperature",
    unit="Cel",
    baseline_samples=30,
    min_samples=10,
    threshold=5.0,
    window_seconds=600,
)


@pytest.fixture
def store(backend_store: Store) -> Store:
    """The tests in this module run against every storage backend."""
    backend_store.add_device("node-1", "a" * 64, NOW)
    backend_store.add_device("node-2", "b" * 64, NOW)
    return backend_store


def reading(
    seconds: float,
    value: float,
    *,
    device_id: str = "node-1",
    metric: str = "temperature",
    unit: str | None = "Cel",
) -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id=device_id),
        payload=TelemetryPayload(metric=metric, value=value, unit=unit),
        occurred_at=NOW + timedelta(seconds=seconds),
    )


def series(count: int, *, mean: float = 21.0, seed: int = 1) -> list[float]:
    generator = random.Random(seed)
    return [round(generator.gauss(mean, 0.2), 2) for _ in range(count)]


def ingest(store: Store, events: Sequence[Event], device_id: str = "node-1") -> None:
    store.store_events(device_id, events, NOW)


def evaluate(
    store: Store, *detectors: AnomalyDetector, rules: Sequence[Rule] = ()
) -> EvaluationReport:
    return evaluate_pending_events(
        store, rules, NOW + timedelta(hours=1), anomalies=detectors, batch_size=1000
    )


def steady_then(store: Store, values: Sequence[float], device_id: str = "node-1") -> None:
    """Readings 60 seconds apart."""
    ingest(
        store,
        [reading(60 * index, value, device_id=device_id) for index, value in enumerate(values)],
        device_id,
    )


def test_an_anomalous_reading_becomes_an_anomaly_finding_with_its_numbers(store: Store) -> None:
    values = [*series(20), 35.0]
    steady_then(store, values)

    report = evaluate(store, TEMPERATURE)

    assert (report.evaluated, report.matches, report.anomalies) == (21, 0, 1)
    [note] = report.created
    assert (note.rule_id, note.kind, note.event_count) == (
        "health.temperature-anomaly",
        FindingKind.ANOMALY,
        1,
    )
    [finding] = store.query_findings(FindingQuery(limit=10)).findings
    assert (finding.kind, finding.title, finding.severity) == (
        FindingKind.ANOMALY,
        "Unusual temperature",
        Severity.NOTICE,
    )
    [evidence] = store.finding_evidence(finding.finding_id, limit=10)
    assessments = store.finding_assessments(finding.finding_id)
    assessment = json.loads(assessments[evidence.position.event_id])
    assert assessment["value"] == 35.0
    assert assessment["samples"] == 20
    assert assessment["anomalous"] is True
    assert assessment["score"] > 5.0
    assert store.sample_counts() == {"health.temperature-anomaly": 21}


def test_readings_build_the_baseline_during_the_cold_start(store: Store) -> None:
    steady_then(store, [21.0, 21.1, 20.9, 60.0, 21.0])  # a spike before min_samples readings

    report = evaluate(store, TEMPERATURE)

    assert (report.anomalies, report.created) == (0, [])
    assert store.sample_counts() == {"health.temperature-anomaly": 5}


def test_each_device_has_its_own_baseline(store: Store) -> None:
    steady_then(store, series(20, mean=21.0), "node-1")
    steady_then(store, series(20, mean=40.0, seed=2), "node-2")
    evaluate(store, TEMPERATURE)

    # 40 °C is ordinary for node-2 but not for node-1, and the other way round.
    ingest(store, [reading(3600, 40.1, device_id="node-2")], "node-2")
    ingest(store, [reading(3600, 40.1, device_id="node-1")], "node-1")
    report = evaluate(store, TEMPERATURE)

    assert [(note.device_id, note.kind) for note in report.created] == [
        ("node-1", FindingKind.ANOMALY)
    ]


def test_anomalies_close_in_time_form_one_finding(store: Store) -> None:
    steady_then(store, series(20))
    evaluate(store, TEMPERATURE)
    ingest(store, [reading(1200 + offset, 35.0 + offset / 60) for offset in (0, 60, 120)])
    ingest(store, [reading(1200 + 3600, 35.0)])  # an hour later: a finding of its own

    report = evaluate(store, TEMPERATURE)

    assert report.anomalies == 4
    page = store.query_findings(FindingQuery(limit=10)).findings
    assert sorted(finding.event_count for finding in page) == [1, 3]


def test_only_matching_readings_feed_a_detector(store: Store) -> None:
    ingest(
        store,
        [
            *[reading(60 * index, 21.0 + index % 2 / 10) for index in range(15)],
            reading(1000, 99.0, unit="Fahrenheit"),  # another unit
            reading(1001, 99.0, metric="humidity"),  # another metric
        ],
    )

    report = evaluate(store, TEMPERATURE)

    assert report.anomalies == 0
    assert store.sample_counts() == {"health.temperature-anomaly": 15}


def test_disabled_detectors_record_nothing(store: Store) -> None:
    steady_then(store, [*series(20), 35.0])

    report = evaluate(store, replace(TEMPERATURE, enabled=False))

    assert (report.anomalies, store.sample_counts()) == (0, {})


def test_old_readings_leave_the_baseline(store: Store) -> None:
    steady_then(store, series(20))  # 20 minutes of readings
    evaluate(store, TEMPERATURE)
    aging = replace(TEMPERATURE, max_age_seconds=3600)
    ingest(store, [reading(10 * 3600, 35.0)])  # ten hours later

    report = evaluate(store, aging)

    # The baseline is empty again: a cold start, no verdict.
    assert report.anomalies == 0


def test_a_late_reading_is_compared_with_the_readings_before_it(store: Store) -> None:
    steady_then(store, [*series(20), *series(20, mean=40.0, seed=3)])
    evaluate(store, TEMPERATURE)
    # A reading that occurred during the first, cooler phase arrives late.
    ingest(store, [reading(60 * 15 + 1, 40.0)])

    report = evaluate(store, TEMPERATURE)

    assert report.anomalies == 1


def test_samples_are_recorded_once_per_event_and_detector(store: Store) -> None:
    events = [reading(60 * index, 21.0) for index in range(12)]
    ingest(store, events)
    evaluate(store, TEMPERATURE)
    weighted = replace(TEMPERATURE, rule_id="health.weighted", method=Method.EWMA)

    ingest(store, events)  # duplicates are not queued again
    evaluate(store, TEMPERATURE, weighted)

    assert store.sample_counts() == {"health.temperature-anomaly": 12}


def test_rules_and_detectors_run_in_the_same_step(store: Store) -> None:
    hot = Rule(
        rule_id="health.overheating",
        title="Overheating",
        severity=Severity.ERROR,
        conditions=(Condition("value", Operator.ABOVE, 30),),
    )
    steady_then(store, [*series(20), 35.0])

    report = evaluate(store, TEMPERATURE, rules=[hot])

    assert (report.matches, report.anomalies) == (1, 1)
    kinds = sorted(
        (f.kind.value, f.rule_id) for f in store.query_findings(FindingQuery(limit=10)).findings
    )
    assert kinds == [
        ("anomaly", "health.temperature-anomaly"),
        ("rule", "health.overheating"),
    ]


def test_deleting_a_device_deletes_its_readings(store: Store) -> None:
    steady_then(store, [*series(20), 35.0])
    evaluate(store, TEMPERATURE)

    store.delete_device("node-1")

    assert store.sample_counts() == {}
    assert store.query_findings(FindingQuery(limit=10)).findings == []


def test_rule_findings_have_no_assessments(store: Store) -> None:
    hot = Rule(
        rule_id="health.overheating",
        title="Overheating",
        severity=Severity.ERROR,
        conditions=(Condition("value", Operator.ABOVE, 30),),
    )
    steady_then(store, [*series(20), 35.0])
    evaluate(store, TEMPERATURE, rules=[hot])

    rule_finding = next(
        f
        for f in store.query_findings(FindingQuery(limit=10)).findings
        if f.kind is FindingKind.RULE
    )

    assert store.finding_assessments(rule_finding.finding_id) == {}
