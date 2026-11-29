"""Stored AI analyses on every storage backend (ADR-015)."""

import itertools
from datetime import UTC, datetime, timedelta

import pytest

from debuglens import Correlation, Event, EventKind, LogPayload, Severity, Source, new_event_id
from debuglens_api.correlation.engine import correlate_pending_evidence
from debuglens_api.rules.engine import evaluate_pending_events
from debuglens_api.rules.model import Condition, Operator, Rule
from debuglens_api.storage.base import (
    MAX_KEPT_ANALYSES,
    MAX_WAITING_ANALYSES,
    Actor,
    ActorKind,
    AnalysisOutcome,
    AnalysisRefusal,
    AnalysisRefusedError,
    AnalysisStatus,
    AuditAction,
    AuditQuery,
    IncidentQuery,
    NewAnalysis,
    NewAuditEntry,
    Store,
    TargetKind,
)

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
OTHER_TRACE = "0af7651916cd43dd8448eb211c80319c"
# UUIDv7 ids are only ordered across milliseconds; the tests need a strict order.
_ANALYSIS_IDS = (f"019ac5e0-0000-7000-8000-{index:012x}" for index in itertools.count(1))

ERRORS = Rule(
    rule_id="app.errors",
    title="Application errors",
    severity=Severity.ERROR,
    conditions=(Condition("severity", Operator.AT_LEAST, "error"),),
    window_seconds=60,
)


def error(device_id: str, seconds: float, *, trace: str | None = None) -> Event:
    return Event(
        name="app.io_error",
        source=Source(device_id=device_id),
        payload=LogPayload(message="I/O error"),
        severity=Severity.ERROR,
        occurred_at=NOW + timedelta(seconds=seconds),
        correlation=None if trace is None else Correlation(trace_id=trace),
    )


def info(device_id: str, seconds: float, *, trace: str) -> Event:
    return Event(
        name="app.heartbeat",
        source=Source(device_id=device_id),
        payload=LogPayload(message="alive"),
        severity=Severity.INFO,
        occurred_at=NOW + timedelta(seconds=seconds),
        correlation=Correlation(trace_id=trace),
    )


@pytest.fixture
def backend(backend_store: Store) -> Store:
    for device_id in ("node-1", "node-2"):
        backend_store.add_device(device_id, device_id.ljust(64, "x"), NOW)
    return backend_store


def analyze(store: Store) -> None:
    evaluate_pending_events(store, (ERRORS,), LATER)
    correlate_pending_evidence(store, (), LATER)


def incidents(store: Store) -> list[str]:
    return [i.incident_id for i in store.query_incidents(IncidentQuery(limit=100)).incidents]


def new_analysis(
    incident_id: str, event_ids: tuple[str, ...] = (), *, at: datetime = NOW
) -> NewAnalysis:
    return NewAnalysis(
        analysis_id=next(_ANALYSIS_IDS),
        incident_id=incident_id,
        provider="ollama",
        model="llama3.2",
        url="http://127.0.0.1:11434/api/chat",
        requested_by="alice",
        requested_at=at,
        incident_updated_at=LATER,
        request='{"model":"llama3.2","messages":[{"role":"user","content":"ünïcode"}]}',
        request_sha256="a" * 64,
        labels='{"F1":{"kind":"finding","id":"x"}}',
        event_ids=event_ids,
    )


def finished(status: AnalysisStatus = AnalysisStatus.COMPLETED) -> AnalysisOutcome:
    return AnalysisOutcome(
        status=status,
        completed_at=LATER + timedelta(minutes=1),
        answered_by="llama3.2:latest",
        output='{"summary": []}',
        result='{"summary":[]}' if status is AnalysisStatus.COMPLETED else None,
        error=None if status is AnalysisStatus.COMPLETED else "The model gave no answer.",
    )


def one_incident(store: Store) -> tuple[str, str]:
    """An incident of one error on node-1, and that error's event id."""
    event = error("node-1", 0)
    store.store_events("node-1", [event], NOW)
    analyze(store)
    [incident_id] = incidents(store)
    return incident_id, str(event.event_id)


def test_an_analysis_is_recorded_claimed_and_finished(backend: Store) -> None:
    incident_id, event_id = one_incident(backend)
    analysis = new_analysis(incident_id, (event_id,))

    backend.add_analysis(analysis)

    [pending] = backend.analyses_of_incident(incident_id, 10)
    assert (pending.analysis_id, pending.status) == (analysis.analysis_id, AnalysisStatus.PENDING)
    assert (pending.requested_by, pending.requested_at) == ("alice", NOW)
    assert pending.request_bytes == len(analysis.request.encode("utf-8"))
    assert (pending.started_at, pending.result, pending.error) == (None, None, None)

    claimed = backend.claim_analysis(LATER)
    assert claimed is not None
    assert (claimed.analysis_id, claimed.request, claimed.labels) == (
        analysis.analysis_id,
        analysis.request,
        analysis.labels,
    )
    assert backend.claim_analysis(LATER) is None  # nothing else is pending
    assert backend.finish_analysis(analysis.analysis_id, LATER, finished())

    detail = backend.get_analysis(analysis.analysis_id)
    assert detail is not None
    done = detail.analysis
    assert (done.status, done.started_at, done.answered_by) == (
        AnalysisStatus.COMPLETED,
        LATER,
        "llama3.2:latest",
    )
    assert (detail.request, detail.output) == (analysis.request, '{"summary": []}')
    assert done.result == '{"summary":[]}'
    assert backend.get_analysis(str(new_event_id())) is None


def test_a_result_is_recorded_only_while_the_analysis_runs(backend: Store) -> None:
    incident_id, _ = one_incident(backend)
    analysis = new_analysis(incident_id)
    backend.add_analysis(analysis)
    claimed = backend.claim_analysis(LATER)
    assert claimed is not None

    assert backend.fail_stale_analyses(LATER + timedelta(seconds=1), "interrupted", LATER) == 1
    assert not backend.finish_analysis(analysis.analysis_id, LATER, finished())

    [failed] = backend.analyses_of_incident(incident_id, 10)
    assert (failed.status, failed.error) == (AnalysisStatus.FAILED, "interrupted")


def test_running_analyses_are_stale_only_after_the_cutoff(backend: Store) -> None:
    incident_id, _ = one_incident(backend)
    backend.add_analysis(new_analysis(incident_id))
    assert backend.claim_analysis(LATER) is not None

    assert backend.fail_stale_analyses(LATER, "interrupted", LATER) == 0
    assert backend.analyses_of_incident(incident_id, 10)[0].status is AnalysisStatus.RUNNING


def test_waiting_analyses_fail_when_ai_analysis_is_switched_off(backend: Store) -> None:
    incident_id, _ = one_incident(backend)
    backend.add_analysis(new_analysis(incident_id))

    assert backend.fail_waiting_analyses("switched off", LATER) == 1
    assert backend.fail_waiting_analyses("switched off", LATER) == 0
    [failed] = backend.analyses_of_incident(incident_id, 10)
    assert (failed.status, failed.error, failed.completed_at) == (
        AnalysisStatus.FAILED,
        "switched off",
        LATER,
    )


def test_one_analysis_per_incident_may_wait(backend: Store) -> None:
    incident_id, _ = one_incident(backend)
    backend.add_analysis(new_analysis(incident_id))

    with pytest.raises(AnalysisRefusedError) as caught:
        backend.add_analysis(new_analysis(incident_id))

    assert caught.value.reason is AnalysisRefusal.IN_PROGRESS


def test_at_most_twenty_analyses_wait_in_all(backend: Store) -> None:
    events = [error("node-1", index * 3600.0) for index in range(MAX_WAITING_ANALYSES + 1)]
    backend.store_events("node-1", events, NOW)
    analyze(backend)
    ids = incidents(backend)
    assert len(ids) == MAX_WAITING_ANALYSES + 1
    for incident_id in ids[:MAX_WAITING_ANALYSES]:
        backend.add_analysis(new_analysis(incident_id))

    with pytest.raises(AnalysisRefusedError) as caught:
        backend.add_analysis(new_analysis(ids[-1]))

    assert caught.value.reason is AnalysisRefusal.QUEUE_FULL


def test_analyses_of_unknown_incidents_or_deleted_events_are_refused(backend: Store) -> None:
    incident_id, event_id = one_incident(backend)

    with pytest.raises(AnalysisRefusedError) as unknown:
        backend.add_analysis(new_analysis(str(new_event_id())))
    with pytest.raises(AnalysisRefusedError) as gone:
        backend.add_analysis(new_analysis(incident_id, (event_id, str(new_event_id()))))

    assert unknown.value.reason is AnalysisRefusal.INCIDENT_GONE
    assert gone.value.reason is AnalysisRefusal.EVIDENCE_GONE


def requested(incident_id: str, analysis_id: str) -> NewAuditEntry:
    return NewAuditEntry(
        occurred_at=NOW,
        actor=Actor(ActorKind.OPERATOR, "alice"),
        action=AuditAction.AI_ANALYSIS_REQUEST,
        target_kind=TargetKind.INCIDENT,
        target=incident_id,
        details={"analysis_id": analysis_id},
    )


def test_an_analysis_is_recorded_in_the_audit_log_with_its_request(backend: Store) -> None:
    incident_id, event_id = one_incident(backend)
    analysis = new_analysis(incident_id, (event_id,))

    backend.add_analysis(analysis, audit=requested(incident_id, analysis.analysis_id))

    [entry] = backend.audit_entries(AuditQuery(limit=10)).entries
    assert (entry.action, entry.target) == ("ai_analysis.request", incident_id)
    assert entry.details == {"analysis_id": analysis.analysis_id}


def test_a_refused_analysis_is_not_recorded(backend: Store) -> None:
    incident_id, _ = one_incident(backend)
    first = new_analysis(incident_id)
    backend.add_analysis(first, audit=requested(incident_id, first.analysis_id))
    second = new_analysis(incident_id)

    with pytest.raises(AnalysisRefusedError):
        backend.add_analysis(second, audit=requested(incident_id, second.analysis_id))
    gone = str(new_event_id())
    with pytest.raises(AnalysisRefusedError):
        backend.add_analysis(new_analysis(gone), audit=requested(gone, "x"))

    [entry] = backend.audit_entries(AuditQuery(limit=10)).entries
    assert entry.details == {"analysis_id": first.analysis_id}


def test_the_newest_analyses_of_an_incident_are_kept(backend: Store) -> None:
    incident_id, _ = one_incident(backend)
    added = []
    for index in range(MAX_KEPT_ANALYSES + 2):
        analysis = new_analysis(incident_id, at=NOW + timedelta(minutes=index))
        backend.add_analysis(analysis)
        claimed = backend.claim_analysis(LATER)
        assert claimed is not None
        assert backend.finish_analysis(claimed.analysis_id, LATER, finished())
        added.append(analysis.analysis_id)

    kept = [a.analysis_id for a in backend.analyses_of_incident(incident_id, 100)]

    assert kept == list(reversed(added))[:MAX_KEPT_ANALYSES]


def test_analyses_are_claimed_oldest_first(backend: Store) -> None:
    events = [error("node-1", 0), error("node-1", 7200)]
    backend.store_events("node-1", events, NOW)
    analyze(backend)
    one, other = incidents(backend)
    first = new_analysis(one)
    second = new_analysis(other)
    backend.add_analysis(second)  # recorded first, but its id is the newer one
    backend.add_analysis(first)

    claimed = [backend.claim_analysis(LATER), backend.claim_analysis(LATER)]

    assert [c.analysis_id if c else None for c in claimed] == [
        first.analysis_id,
        second.analysis_id,
    ]


def test_analyses_move_to_the_incident_their_incident_is_merged_into(backend: Store) -> None:
    # Two incidents of different devices and traces, each with an analysis...
    backend.store_events("node-1", [error("node-1", 0, trace=TRACE)], NOW)
    analyze(backend)
    backend.store_events("node-2", [error("node-2", 10, trace=OTHER_TRACE)], NOW)
    analyze(backend)
    separate = incidents(backend)
    assert len(separate) == 2
    analyses = [new_analysis(incident_id) for incident_id in separate]
    for analysis in analyses:
        backend.add_analysis(analysis)
    # ...that a later error of node-1 in the other trace relates.
    backend.store_events("node-1", [error("node-1", 20, trace=OTHER_TRACE)], NOW)
    analyze(backend)

    [survivor] = incidents(backend)

    assert {a.analysis_id for a in backend.analyses_of_incident(survivor, 10)} == {
        analysis.analysis_id for analysis in analyses
    }
    for incident_id in separate:
        merged = backend.get_incident(incident_id)
        assert merged is not None
        assert merged.incident_id == survivor


def test_deleting_a_device_deletes_the_analyses_that_hold_its_events(backend: Store) -> None:
    # node-2's event is only trace context of node-1's incident, yet the
    # analysis holds its content, so it goes with node-2.
    evidence = error("node-1", 0, trace=TRACE)
    context = info("node-2", 1, trace=TRACE)
    backend.store_events("node-1", [evidence], NOW)
    backend.store_events("node-2", [context], NOW)
    analyze(backend)
    [incident_id] = incidents(backend)
    analysis = new_analysis(incident_id, (str(evidence.event_id), str(context.event_id)))
    backend.add_analysis(analysis)

    backend.delete_device("node-2")

    assert incidents(backend) == [incident_id]  # node-1's incident stays
    assert backend.analyses_of_incident(incident_id, 10) == []
    assert backend.get_analysis(analysis.analysis_id) is None


def test_deleting_the_incidents_device_deletes_its_analyses(backend: Store) -> None:
    incident_id, event_id = one_incident(backend)
    analysis = new_analysis(incident_id, (event_id,))
    backend.add_analysis(analysis)

    backend.delete_device("node-1")

    assert backend.get_analysis(analysis.analysis_id) is None


def test_retention_deletes_the_analyses_that_hold_expired_events(backend: Store) -> None:
    incident_id, event_id = one_incident(backend)
    holding = new_analysis(incident_id, (event_id,))
    backend.add_analysis(holding)
    claimed = backend.claim_analysis(LATER)
    assert claimed is not None
    backend.finish_analysis(claimed.analysis_id, LATER, finished())
    without_events = new_analysis(incident_id)
    backend.add_analysis(without_events)

    deleted = backend.delete_events_received_before(EventKind.LOG, LATER)

    assert deleted == 1
    assert backend.get_analysis(holding.analysis_id) is None
    assert backend.get_analysis(without_events.analysis_id) is not None


def test_retention_keeps_analyses_whose_events_are_kept(backend: Store) -> None:
    incident_id, event_id = one_incident(backend)
    analysis = new_analysis(incident_id, (event_id,))
    backend.add_analysis(analysis)

    backend.delete_events_received_before(EventKind.TELEMETRY, LATER)
    backend.delete_events_received_before(EventKind.LOG, NOW - timedelta(days=1))

    assert backend.get_analysis(analysis.analysis_id) is not None


def test_the_latest_finished_analysis_of_a_provider_is_found(backend: Store) -> None:
    incident_id, _ = one_incident(backend)
    url = "http://127.0.0.1:11434/api/chat"
    assert backend.latest_finished_analysis("ollama", url) is None

    first = new_analysis(incident_id)
    backend.add_analysis(first)
    assert backend.claim_analysis(LATER) is not None
    backend.finish_analysis(first.analysis_id, LATER, finished())
    second = new_analysis(incident_id)
    backend.add_analysis(second)
    assert backend.latest_finished_analysis("ollama", url) is not None  # one still pending
    assert backend.claim_analysis(LATER) is not None
    failed = AnalysisOutcome(
        status=AnalysisStatus.FAILED,
        completed_at=LATER + timedelta(minutes=5),
        error="The provider could not be reached.",
    )
    backend.finish_analysis(second.analysis_id, LATER, failed)
    backend.add_analysis(new_analysis(incident_id))  # pending: not finished

    latest = backend.latest_finished_analysis("ollama", url)

    assert latest is not None
    assert (latest.analysis_id, latest.status, latest.answered_by) == (
        second.analysis_id,
        AnalysisStatus.FAILED,
        None,
    )
    assert backend.latest_finished_analysis("anthropic", url) is None
    assert backend.latest_finished_analysis("ollama", "http://other:11434/api/chat") is None


def test_analyses_failed_before_they_were_sent_do_not_count(backend: Store) -> None:
    incident_id, _ = one_incident(backend)
    backend.add_analysis(new_analysis(incident_id))

    assert backend.fail_waiting_analyses("AI analysis was switched off.", LATER) == 1

    assert backend.latest_finished_analysis("ollama", "http://127.0.0.1:11434/api/chat") is None
