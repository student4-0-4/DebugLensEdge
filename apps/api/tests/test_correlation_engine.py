"""Grouping findings into incidents and storing hypotheses, on every backend (ADR-013)."""

import asyncio
import json
import logging
from collections.abc import Sequence
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta

import pytest

import debuglens_api.correlation.engine as engine_module
from debuglens import (
    Correlation,
    Event,
    EventKind,
    LogPayload,
    SecurityCategory,
    SecurityOutcome,
    SecurityPayload,
    Severity,
    Source,
    TelemetryPayload,
)
from debuglens_api.correlation.engine import (
    CorrelationReport,
    correlate_pending_evidence,
    run_correlation,
)
from debuglens_api.correlation.hypotheses import Basis, Hypothesis
from debuglens_api.rules.engine import evaluate_pending_events
from debuglens_api.rules.model import Condition, HypothesisRule, Operator, Rule
from debuglens_api.storage.base import (
    CorrelationWork,
    Incident,
    IncidentQuery,
    Store,
    StoreError,
)

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
TRACE_A = "4bf92f3577b34da6a3ce929d0e0e4736"
TRACE_B = "0af7651916cd43dd8448eb211c80319c"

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
HEAT = Rule(
    rule_id="health.heat",
    title="Overheating",
    severity=Severity.WARNING,
    conditions=(
        Condition("metric", Operator.EQUALS, "temperature"),
        Condition("value", Operator.ABOVE, 85),
    ),
    window_seconds=60,
)
FAILURES = Rule(
    rule_id="auth.failure",
    title="Authentication failure",
    severity=Severity.NOTICE,
    conditions=(Condition("outcome", Operator.EQUALS, "failure"),),
    window_seconds=60,
)
HEAT_CAUSES_ERRORS = HypothesisRule(
    rule_id="heat-causes-errors",
    title="Overheating may cause application errors",
    cause="health.heat",
    effect="app.errors",
    description="Hot electronics fail.",
)
ALL_RULES = (ERRORS, HEAT, FAILURES)


@pytest.fixture
def store(backend_store: Store) -> Store:
    """The tests in this module run against every storage backend."""
    for device_id in ("node-1", "node-2", "node-3"):
        backend_store.add_device(device_id, device_id.ljust(64, "x"), NOW)
    return backend_store


def correlation(trace: str | None, parent: Event | None) -> Correlation | None:
    if trace is None and parent is None:
        return None
    return Correlation(trace_id=trace, parent_event_id=None if parent is None else parent.event_id)


def error_log(
    seconds: float,
    device_id: str = "node-1",
    *,
    trace: str | None = None,
    parent: Event | None = None,
    severity: Severity = Severity.ERROR,
    name: str = "app.io_error",
) -> Event:
    return Event(
        name=name,
        source=Source(device_id=device_id),
        payload=LogPayload(message="I/O error"),
        severity=severity,
        occurred_at=NOW + timedelta(seconds=seconds),
        correlation=correlation(trace, parent),
    )


def heat(
    seconds: float, device_id: str = "node-1", *, trace: str | None = None, value: float = 91.0
) -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id=device_id),
        payload=TelemetryPayload(metric="temperature", value=value, unit="Cel"),
        severity=Severity.WARNING,
        occurred_at=NOW + timedelta(seconds=seconds),
        correlation=correlation(trace, None),
    )


def failed_login(
    seconds: float, device_id: str = "node-1", *, parent: Event | None = None
) -> Event:
    return Event(
        name="auth.login_failed",
        source=Source(device_id=device_id),
        payload=SecurityPayload(
            category=SecurityCategory.AUTHENTICATION,
            action="login",
            outcome=SecurityOutcome.FAILURE,
        ),
        severity=Severity.NOTICE,
        occurred_at=NOW + timedelta(seconds=seconds),
        correlation=correlation(None, parent),
    )


def ingest(store: Store, *events: Event) -> None:
    for event in events:
        store.store_events(event.source.device_id, [event], NOW)


def analyze(
    store: Store,
    relations: Sequence[HypothesisRule] = (),
    *,
    window_seconds: int = 1800,
) -> CorrelationReport:
    evaluate_pending_events(store, ALL_RULES, LATER)
    return correlate_pending_evidence(store, relations, LATER, window_seconds=window_seconds)


def incidents(store: Store) -> list[Incident]:
    """Every incident, oldest first."""
    return list(reversed(store.query_incidents(IncidentQuery(limit=100)).incidents))


def hypotheses(store: Store, incident_id: str) -> list[Hypothesis]:
    return [Hypothesis.from_json(text) for text in store.hypotheses_of_incident(incident_id)]


def rule_ids(store: Store, incident: Incident) -> list[str]:
    return [finding.rule_id for finding in store.findings_of_incident(incident.incident_id, 100)]


# -- grouping -----------------------------------------------------------------


def test_a_finding_becomes_an_incident_of_its_own(store: Store) -> None:
    ingest(store, error_log(0))

    report = analyze(store)

    [incident] = incidents(store)
    assert report.created == [incident.incident_id]
    assert (incident.severity, incident.finding_count, incident.device_ids) == (
        Severity.ERROR,
        1,
        ("node-1",),
    )
    assert (incident.titles, incident.hypothesis_count) == (("Application errors",), 0)
    assert incident.created_at == incident.updated_at == LATER
    assert store.count_pending_evidence() == 0


def test_findings_of_one_device_within_the_window_share_an_incident(store: Store) -> None:
    ingest(store, heat(0), error_log(600))

    analyze(store)

    [incident] = incidents(store)
    assert rule_ids(store, incident) == ["health.heat", "app.errors"]
    assert incident.severity is Severity.ERROR  # the highest of its findings
    assert incident.last_seen_us - incident.first_seen_us == 600_000_000
    assert incident.titles == ("Overheating", "Application errors")


def test_findings_further_apart_than_the_window_are_separate_incidents(store: Store) -> None:
    ingest(store, heat(0), error_log(1000))

    analyze(store, window_seconds=900)

    assert sorted(rule_ids(store, incident) for incident in incidents(store)) == [
        ["app.errors"],
        ["health.heat"],
    ]


def test_devices_are_not_grouped_by_time_alone(store: Store) -> None:
    ingest(store, error_log(0, "node-1"), error_log(0, "node-2"))

    analyze(store)

    assert sorted(incident.device_ids for incident in incidents(store)) == [
        ("node-1",),
        ("node-2",),
    ]


def test_a_shared_trace_groups_findings_of_different_devices(store: Store) -> None:
    ingest(store, error_log(0, "node-1", trace=TRACE_A), heat(5000, "node-2", trace=TRACE_A))

    analyze(store)

    [incident] = incidents(store)
    assert (incident.device_ids, incident.device_count) == (("node-1", "node-2"), 2)


@pytest.mark.parametrize("parent_first", [True, False])
def test_a_parent_event_groups_findings_in_either_order(store: Store, parent_first: bool) -> None:
    parent = failed_login(0, "node-1")
    child = error_log(5000, "node-2", parent=parent)
    if parent_first:
        ingest(store, parent)
        analyze(store)
        ingest(store, child)
    else:
        ingest(store, child)
        analyze(store)
        ingest(store, parent)

    analyze(store)

    [incident] = incidents(store)
    assert incident.device_ids == ("node-1", "node-2")


def test_evidence_with_the_same_parent_groups_findings(store: Store) -> None:
    unmatched_parent = heat(0, "node-3", value=20.0)
    ingest(
        store,
        unmatched_parent,
        error_log(10, "node-1", parent=unmatched_parent),
        failed_login(5000, "node-2", parent=unmatched_parent),
    )

    analyze(store)

    [incident] = incidents(store)
    assert incident.device_ids == ("node-1", "node-2")


def test_a_finding_that_relates_two_incidents_merges_them_into_the_older(store: Store) -> None:
    ingest(store, error_log(0, "node-1", trace=TRACE_A))
    analyze(store)
    ingest(store, error_log(0, "node-2", trace=TRACE_B))
    analyze(store)
    older, newer = incidents(store)  # by id: the older one has the smaller id

    ingest(
        store, error_log(5000, "node-3", trace=TRACE_A), error_log(5000, "node-3", trace=TRACE_B)
    )
    report = analyze(store)

    [merged] = incidents(store)
    assert merged.incident_id == older.incident_id
    assert report.merged == [(older.incident_id, 1)]
    assert merged.device_ids == ("node-1", "node-2", "node-3")
    assert merged.finding_count == 3
    alias = store.get_incident(newer.incident_id)
    assert alias is not None
    assert alias.incident_id == older.incident_id


def test_aliases_follow_a_later_merge(store: Store) -> None:
    for device_id, trace in (("node-2", TRACE_A), ("node-3", TRACE_B), ("node-1", None)):
        ingest(store, error_log(0, device_id, trace=trace))
        analyze(store)
    first, *others = incidents(store)  # by id: the oldest first
    ingest(store, error_log(10, "node-1", trace=TRACE_B))  # node-3's incident joins node-1's
    analyze(store)
    ingest(store, error_log(20, "node-1", trace=TRACE_A))  # node-2's incident joins too
    analyze(store)

    [incident] = incidents(store)
    assert incident.incident_id == first.incident_id
    for alias in others:
        resolved = store.get_incident(alias.incident_id)
        assert resolved is not None
        assert resolved.incident_id == first.incident_id


def test_new_evidence_widens_the_incident(store: Store) -> None:
    ingest(store, error_log(0))
    analyze(store)
    [before] = incidents(store)

    ingest(store, error_log(30))  # joins the finding, which joins the incident
    analyze(store)

    [after] = incidents(store)
    assert after.incident_id == before.incident_id
    assert after.last_seen_us - after.first_seen_us == 30_000_000
    assert after.updated_at == LATER


def test_trace_ids_are_indexed_for_the_trace_context(store: Store) -> None:
    unmatched = error_log(-30, "node-2", trace=TRACE_A, severity=Severity.INFO, name="db.slow")
    ingest(store, unmatched, error_log(0, "node-1", trace=TRACE_A), error_log(9999, "node-3"))
    analyze(store)
    [incident] = [i for i in incidents(store) if i.device_ids == ("node-1",)]

    trace_ids, events = store.trace_context(
        incident.incident_id, incident.first_seen_us - 60_000_000, incident.last_seen_us, 20, 100
    )

    assert trace_ids == [TRACE_A]
    names = [Event.from_json(item.event.document).name for item in events]
    assert names == ["db.slow", "app.io_error"]
    [finding] = store.findings_of_incident(incident.incident_id, 10)
    assert [item.finding_ids for item in events] == [(), (finding.finding_id,)]


def test_the_trace_context_is_limited_to_the_time_range(store: Store) -> None:
    ingest(
        store,
        error_log(0, trace=TRACE_A),
        error_log(-7200, "node-2", trace=TRACE_A, severity=Severity.INFO),
    )
    analyze(store)
    [incident] = incidents(store)

    _, events = store.trace_context(
        incident.incident_id, incident.first_seen_us - 60_000_000, incident.last_seen_us, 20, 100
    )

    assert len(events) == 1


# -- hypotheses -----------------------------------------------------------------


def test_a_declared_relation_becomes_the_strongest_hypothesis(store: Store) -> None:
    ingest(store, heat(0), error_log(600))

    analyze(store, [HEAT_CAUSES_ERRORS])

    [incident] = incidents(store)
    heat_finding, errors_finding = store.findings_of_incident(incident.incident_id, 10)
    [declared] = hypotheses(store, incident.incident_id)  # time order would say the same
    assert declared.basis is Basis.DECLARED
    assert declared.relation is not None
    assert (declared.relation.rule_id, declared.relation.title) == (
        "heat-causes-errors",
        "Overheating may cause application errors",
    )
    assert declared.cause_finding_id == heat_finding.finding_id
    assert declared.effect_finding_ids == (errors_finding.finding_id,)
    assert declared.cause_event is not None
    assert declared.cause_event.name == "sensor.temperature"
    assert len(declared.evidence_event_ids) == 2
    assert incident.hypothesis_count == 1


def test_the_first_failure_in_a_trace_becomes_a_hypothesis(store: Store) -> None:
    stalled = error_log(-60, "node-2", trace=TRACE_A, severity=Severity.WARNING, name="fan.stalled")
    ingest(store, stalled, error_log(0, "node-1", trace=TRACE_A))

    analyze(store)

    [incident] = incidents(store)
    [traced] = hypotheses(store, incident.incident_id)
    assert (traced.basis, traced.trace_id, traced.cause_finding_id) == (Basis.TRACE, TRACE_A, None)
    assert traced.cause_event is not None
    assert (traced.cause_event.event_id, traced.cause_event.device_id) == (
        str(stalled.event_id),
        "node-2",
    )
    [errors_finding] = store.findings_of_incident(incident.incident_id, 10)
    assert traced.effect_finding_ids == (errors_finding.finding_id,)
    assert traced.evidence_event_ids[0] == str(stalled.event_id)


def test_hypotheses_are_ranked_and_survive_expired_evidence(store: Store) -> None:
    stalled = error_log(-60, trace=TRACE_A, severity=Severity.WARNING, name="fan.stalled")
    ingest(store, stalled, heat(0, trace=TRACE_A), error_log(600, trace=TRACE_A))
    analyze(store, [HEAT_CAUSES_ERRORS])
    [incident] = incidents(store)

    store.delete_events_received_before(EventKind.LOG, NOW + timedelta(days=1))
    store.delete_events_received_before(EventKind.TELEMETRY, NOW + timedelta(days=1))

    stored = hypotheses(store, incident.incident_id)
    assert [hypothesis.basis for hypothesis in stored] == [Basis.DECLARED, Basis.TRACE]
    assert stored[1].cause_event is not None
    assert stored[1].cause_event.name == "fan.stalled"  # kept with the hypothesis
    assert store.stored_events(list(stored[1].evidence_event_ids)) == []
    [still] = incidents(store)
    assert still.finding_count == 2


# -- deletion -----------------------------------------------------------------------


def test_deleting_a_device_regroups_the_findings_of_other_devices(store: Store) -> None:
    ingest(
        store,
        error_log(0, "node-1", trace=TRACE_A),
        error_log(10, "node-2", trace=TRACE_A),
        error_log(20, "node-3", trace=TRACE_A),
    )
    analyze(store)
    [before] = incidents(store)

    store.delete_device("node-1")

    assert incidents(store) == []
    assert store.count_pending_evidence() == 2
    analyze(store)
    [after] = incidents(store)
    assert after.incident_id != before.incident_id
    assert after.device_ids == ("node-2", "node-3")  # still linked by their trace
    assert store.get_incident(before.incident_id) is None


def test_deleting_a_device_keeps_unrelated_incidents(store: Store) -> None:
    ingest(store, error_log(0, "node-1"), error_log(0, "node-2"))
    analyze(store)
    [kept] = [i for i in incidents(store) if i.device_ids == ("node-2",)]

    store.delete_device("node-1")

    assert [incident.incident_id for incident in incidents(store)] == [kept.incident_id]
    assert store.count_pending_evidence() == 0


# -- listing ------------------------------------------------------------------------


def test_incidents_are_listed_newest_first_with_filters(store: Store) -> None:
    ingest(store, error_log(0, "node-1"), failed_login(0, "node-2"), heat(0, "node-3"))
    analyze(store)
    oldest, middle, newest = incidents(store)

    page = store.query_incidents(IncidentQuery(limit=2))
    assert [i.incident_id for i in page.incidents] == [newest.incident_id, middle.incident_id]
    assert page.has_more
    rest = store.query_incidents(IncidentQuery(limit=2, after=middle.incident_id))
    assert [i.incident_id for i in rest.incidents] == [oldest.incident_id]
    assert not rest.has_more

    by_device = store.query_incidents(IncidentQuery(limit=10, device_id="node-2"))
    assert [i.device_ids for i in by_device.incidents] == [("node-2",)]
    severe = store.query_incidents(
        IncidentQuery(limit=10, severities=frozenset({Severity.WARNING, Severity.ERROR}))
    )
    assert {i.severity for i in severe.incidents} == {Severity.WARNING, Severity.ERROR}


def test_an_unknown_incident_is_none(store: Store) -> None:
    assert store.get_incident("01234567-89ab-7def-8123-456789abcdef") is None


# -- steps and the loop ---------------------------------------------------------------


def test_correlation_works_in_batches(store: Store) -> None:
    ingest(store, *(error_log(seconds * 100) for seconds in range(5)))
    evaluate_pending_events(store, ALL_RULES, LATER)

    report = correlate_pending_evidence(store, (), LATER, batch_size=2)

    assert report.correlated == 2
    assert store.count_pending_evidence() == 3


def test_a_failed_step_records_nothing_and_keeps_the_evidence_queued(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    ingest(store, error_log(0))
    evaluate_pending_events(store, ALL_RULES, LATER)

    def fail(*_: object) -> None:
        raise RuntimeError("correlation failed")

    monkeypatch.setattr(engine_module, "_refresh", fail)

    with pytest.raises(RuntimeError, match="correlation failed"):
        correlate_pending_evidence(store, (), LATER)

    assert incidents(store) == []
    assert store.count_pending_evidence() == 1


def test_created_incidents_are_logged_after_commit(
    store: Store, caplog: pytest.LogCaptureFixture
) -> None:
    ingest(store, error_log(0, trace=TRACE_A))

    with caplog.at_level(logging.INFO, logger="debuglens_api.correlation.engine"):
        report = analyze(store)

    [record] = [r for r in caplog.records if r.getMessage() == "incident created"]
    assert record.__dict__["incident_id"] == report.created[0]
    assert TRACE_A not in json.dumps([r.__dict__.get("incident_id") for r in caplog.records])


class _FailingStore:
    def __init__(self) -> None:
        self.attempts = 0

    def correlation_work(self) -> AbstractContextManager[CorrelationWork]:
        self.attempts += 1
        raise StoreError("database error: locked")


def test_the_loop_logs_failures_and_retries_after_a_pause(
    caplog: pytest.LogCaptureFixture,
) -> None:
    failing = _FailingStore()

    async def run_briefly() -> None:
        task = asyncio.create_task(run_correlation(failing, [], interval=0.01, backoff=0.05))
        await asyncio.sleep(0.12)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with caplog.at_level(logging.ERROR, logger="debuglens_api.correlation.engine"):
        asyncio.run(run_briefly())

    assert 2 <= failing.attempts <= 4  # retried, but only after the back-off
    assert {record.getMessage() for record in caplog.records} == {
        "correlation failed; retrying later"
    }


def test_the_loop_correlates_new_evidence_until_cancelled(store: Store) -> None:
    ingest(store, error_log(0))
    evaluate_pending_events(store, ALL_RULES, LATER)

    async def run_briefly() -> None:
        task = asyncio.create_task(run_correlation(store, [], interval=0.01, clock=lambda: LATER))
        for _ in range(500):
            if store.count_pending_evidence() == 0:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run_briefly())

    assert len(incidents(store)) == 1
