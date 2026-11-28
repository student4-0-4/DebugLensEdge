"""The brief of an incident: minimized, redacted, labeled, and bounded (ADR-015)."""

import json
import re
from datetime import UTC, datetime, timedelta

import pytest

import debuglens_api.ai.brief as brief_module
from debuglens import (
    Correlation,
    Event,
    EventKind,
    ExceptionInfo,
    LogPayload,
    SecurityCategory,
    SecurityOutcome,
    SecurityPayload,
    Severity,
    Source,
    TelemetryPayload,
)
from debuglens_api.ai.brief import BASIS_MEANINGS, Brief, build_brief
from debuglens_api.correlation.engine import correlate_pending_evidence
from debuglens_api.correlation.hypotheses import Basis
from debuglens_api.rules.engine import evaluate_pending_events
from debuglens_api.rules.model import Condition, HypothesisRule, Operator, Rule, RuleSet
from debuglens_api.storage.base import IncidentQuery, Store

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

HEAT = Rule(
    rule_id="health.heat",
    title="Overheating",
    description="The device runs hotter than 85 degrees Celsius.",
    severity=Severity.WARNING,
    conditions=(
        Condition("metric", Operator.EQUALS, "temperature"),
        Condition("value", Operator.ABOVE, 85),
    ),
    window_seconds=60,
)
ERRORS = Rule(
    rule_id="app.errors",
    title="Application errors",
    severity=Severity.ERROR,
    conditions=(
        Condition("kind", Operator.EQUALS, "log"),
        Condition("severity", Operator.AT_LEAST, "error"),
    ),
    window_seconds=60,
)
HEAT_CAUSES_ERRORS = HypothesisRule(
    rule_id="heat-causes-errors",
    title="Overheating may cause application errors",
    description="Storage fails when the device overheats.",
    cause="health.heat",
    effect="app.errors",
)
RULES = RuleSet(rules=(HEAT, ERRORS), hypotheses=(HEAT_CAUSES_ERRORS,))


def log(
    seconds: float,
    *,
    severity: Severity = Severity.ERROR,
    name: str = "app.io_error",
    message: str = "I/O error",
    exception: ExceptionInfo | None = None,
    attributes: dict[str, str | int | float | bool] | None = None,
) -> Event:
    return Event(
        name=name,
        source=Source(device_id="node-1", component="storage"),
        payload=LogPayload(message=message, logger="app.storage", exception=exception),
        severity=severity,
        occurred_at=NOW + timedelta(seconds=seconds),
        observed_at=NOW + timedelta(seconds=seconds + 1),
        attributes=attributes or {},
        correlation=Correlation(trace_id=TRACE, span_id="00f067aa0ba902b7"),
    )


def hot(seconds: float) -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id="node-1"),
        payload=TelemetryPayload(metric="temperature", value=91.5, unit="Cel"),
        severity=Severity.WARNING,
        occurred_at=NOW + timedelta(seconds=seconds),
        correlation=Correlation(trace_id=TRACE),
    )


def story() -> list[Event]:
    """A stalled fan (matched by no rule), overheating, and two errors, in one trace."""
    return [
        log(-60, severity=Severity.WARNING, name="fan.stalled", message="Fan stalled"),
        hot(0),
        log(120),
        log(130),
    ]


@pytest.fixture
def backend(backend_store: Store) -> Store:
    """The brief tests run against every storage backend."""
    backend_store.add_device("node-1", "a" * 64, NOW)
    backend_store.add_device("node-2", "b" * 64, NOW)
    return backend_store


def incident_of(store: Store, events: list[Event], device_id: str = "node-1") -> str:
    store.store_events(device_id, events, NOW)
    evaluate_pending_events(store, RULES.active, LATER)
    correlate_pending_evidence(store, RULES.hypotheses, LATER)
    [incident] = store.query_incidents(IncidentQuery(limit=10)).incidents
    return incident.incident_id


def brief_of(store: Store, incident_id: str) -> Brief:
    brief = build_brief(store, incident_id, RULES, window_seconds=1800)
    assert brief is not None
    return brief


def entries(brief: Brief, part: str) -> list[dict[str, object]]:
    items = brief.document[part]
    assert isinstance(items, list)
    return items


def test_a_brief_describes_the_incident_with_labels_instead_of_ids(backend: Store) -> None:
    events = story()
    incident_id = incident_of(backend, events)

    brief = brief_of(backend, incident_id)

    heat, errors = entries(brief, "findings")
    assert (heat["label"], heat["rule_id"], heat["title"]) == ("F1", "health.heat", "Overheating")
    assert heat["rule_description"] == HEAT.description
    assert (errors["label"], errors["event_count"]) == ("F2", 2)
    declared, traced = entries(brief, "hypotheses")
    assert declared == {
        "label": "H1",
        "basis": "declared",
        "basis_meaning": BASIS_MEANINGS[Basis.DECLARED],
        "rule": {
            "title": HEAT_CAUSES_ERRORS.title,
            "description": HEAT_CAUSES_ERRORS.description,
        },
        "cause_finding": "F1",
        "cause_event": "E2",
        "effect_findings": ["F2"],
        "evidence": ["E2", "E3"],
    }
    assert (traced["basis"], traced["trace"], traced["cause_event"]) == ("trace", "T1", "E1")
    assert [(e["label"], e["name"]) for e in entries(brief, "events")] == [
        ("E1", "fan.stalled"),
        ("E2", "sensor.temperature"),
        ("E3", "app.io_error"),
        ("E4", "app.io_error"),
    ]
    assert brief.document["omitted"] == {"findings": 0, "events": 0}
    assert brief.document["incident"] == {
        "severity": "error",
        "first_seen_at": "2026-11-27T12:00:00.000Z",
        "last_seen_at": "2026-11-27T12:02:10.000Z",
        "finding_count": 2,
        "device_count": 1,
        "devices": ["node-1"],
    }
    assert UUID.search(brief.text()) is None
    assert TRACE not in brief.text()
    assert brief.labels["E1"]["id"] == str(events[0].event_id)
    assert brief.labels["F2"]["kind"] == "finding"
    hypothesis = brief.labels["H1"]["hypothesis"]
    assert isinstance(hypothesis, dict)
    assert (hypothesis["rank"], hypothesis["basis"]) == (1, "declared")
    assert brief.event_ids == tuple(str(event.event_id) for event in events)
    assert (brief.finding_labels, brief.hypothesis_labels) == (("F1", "F2"), ("H1", "H2"))
    assert brief.evidence_labels == ("F1", "F2", "E1", "E2", "E3", "E4")


def test_events_keep_only_their_essentials(backend: Store) -> None:
    events = story()
    incident_id = incident_of(backend, events)

    fan, heat, error, _ = entries(brief_of(backend, incident_id), "events")

    assert fan == {
        "label": "E1",
        "device_id": "node-1",
        "component": "storage",
        "kind": "log",
        "name": "fan.stalled",
        "severity": "warning",
        "occurred_at": "2026-11-27T11:59:00.000Z",
        "trace": "T1",
        "message": "Fan stalled",
        "logger": "app.storage",
    }
    assert heat["metric"] == "temperature"
    assert (heat["value"], heat["unit"], heat["findings"]) == (91.5, "Cel", ["F1"])
    assert error["findings"] == ["F2"]
    text = json.dumps(entries(brief_of(backend, incident_id), "events"))
    for absent in ("observed_at", "span", "sdk", "event_id", "00f067aa0ba902b7"):
        assert absent not in text


def test_secrets_and_stack_traces_never_reach_the_brief(backend: Store) -> None:
    leaky = log(
        120,
        message="login failed: password=hunter2, contact bob@example.com",
        exception=ExceptionInfo(
            type="StorageError",
            message="token=abc123def456 rejected",
            stacktrace='Traceback (most recent call last):\n  File "/home/alice/app.py"',
        ),
        attributes={"wifi.password": "letmein", "api_token": "t0k3n", "path": "/var/data"},
    )
    incident_id = incident_of(backend, [hot(0), leaky])

    text = brief_of(backend, incident_id).text()

    for secret in ("hunter2", "bob@example.com", "abc123def456", "letmein", "t0k3n"):
        assert secret not in text
    assert "[REDACTED]" in text
    assert "Traceback" not in text
    assert "/home/alice" not in text
    assert "/var/data" in text  # attributes that are not secrets are kept


def test_security_events_keep_their_category_action_outcome_actor_and_target(
    backend: Store,
) -> None:
    attempts = [
        Event(
            name="auth.login",
            source=Source(device_id="node-1"),
            payload=SecurityPayload(
                category=SecurityCategory.AUTHENTICATION,
                action="login",
                outcome=SecurityOutcome.FAILURE,
                actor="admin",
                target="ssh",
            ),
            severity=Severity.ERROR,
            occurred_at=NOW + timedelta(seconds=index),
        )
        for index in range(2)
    ]
    rules = RuleSet(
        rules=(
            Rule(
                rule_id="auth.failures",
                title="Failed logins",
                severity=Severity.WARNING,
                conditions=(Condition("kind", Operator.EQUALS, "security"),),
            ),
        )
    )
    backend.store_events("node-1", attempts, NOW)
    evaluate_pending_events(backend, rules.active, LATER)
    correlate_pending_evidence(backend, (), LATER)
    [incident] = backend.query_incidents(IncidentQuery(limit=10)).incidents

    brief = build_brief(backend, incident.incident_id, rules, window_seconds=1800)

    assert brief is not None
    first = entries(brief, "events")[0]
    assert (first["kind"], first["category"], first["action"]) == (
        "security",
        "authentication",
        "login",
    )
    assert (first["outcome"], first["actor"], first["target"]) == ("failure", "admin", "ssh")
    assert entries(brief, "hypotheses") == []
    assert brief.hypothesis_labels == ()


def test_the_most_important_events_are_kept_within_the_limit(
    backend: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(brief_module, "MAX_EVENTS", 2)
    events = story()
    incident_id = incident_of(backend, events)

    brief = brief_of(backend, incident_id)

    # The hypotheses cite the overheating, the first error, and the stalled fan,
    # in this order; the limit keeps the first two, labeled in time order.
    assert [e["name"] for e in entries(brief, "events")] == [
        "sensor.temperature",
        "app.io_error",
    ]
    assert brief.document["omitted"] == {"findings": 0, "events": 2}
    assert brief.omitted_events == 2
    declared = entries(brief, "hypotheses")[0]
    assert declared["evidence"] == ["E1", "E2"]


def test_a_brief_that_is_too_large_drops_events_until_it_fits(
    backend: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    incident_id = incident_of(backend, story())
    full = brief_of(backend, incident_id)
    size = len(full.text().encode())
    monkeypatch.setattr(brief_module, "MAX_BRIEF_BYTES", size - 1)

    smaller = brief_of(backend, incident_id)

    assert len(smaller.text().encode()) <= size - 1
    assert len(smaller.event_labels) < len(full.event_labels)
    omitted = smaller.document["omitted"]
    assert isinstance(omitted, dict)
    assert omitted["events"] == len(full.event_labels) - len(smaller.event_labels)


def test_findings_beyond_the_limit_are_counted(
    backend: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(brief_module, "MAX_FINDINGS", 1)
    incident_id = incident_of(backend, story())

    brief = brief_of(backend, incident_id)

    assert [f["label"] for f in entries(brief, "findings")] == ["F1"]
    assert brief.document["omitted"] == {"findings": 1, "events": 0}
    declared = entries(brief, "hypotheses")[0]
    assert declared["effect_findings"] == []  # the effect finding is not in the brief


def test_a_cited_event_that_is_no_longer_stored_appears_from_its_snapshot(
    backend: Store,
) -> None:
    incident_id = incident_of(backend, story())
    backend.delete_events_received_before(EventKind.TELEMETRY, LATER)
    backend.delete_events_received_before(EventKind.LOG, LATER)

    brief = brief_of(backend, incident_id)

    events = entries(brief, "events")
    assert [(e["name"], e["stored"]) for e in events] == [
        ("fan.stalled", False),
        ("sensor.temperature", False),
    ]
    assert "message" not in events[0]
    assert brief.event_ids == ()
    assert brief.labels["E1"]["stored"] is False


def test_an_unknown_incident_has_no_brief(backend: Store) -> None:
    assert build_brief(
        backend, "0193f0c2-8e21-7f40-a1b2-c3d4e5f6a7b8", RULES, window_seconds=60
    ) is (None)
