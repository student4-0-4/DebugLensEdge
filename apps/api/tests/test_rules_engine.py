"""Evaluating rules against stored events and recording findings, on every backend (ADR-012)."""

import asyncio
import logging
from collections.abc import Sequence
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta

import pytest

import debuglens_api.rules.engine as engine_module
from debuglens import (
    Event,
    EventKind,
    SecurityCategory,
    SecurityOutcome,
    SecurityPayload,
    Severity,
    Source,
    TelemetryPayload,
)
from debuglens_api.rules.engine import (
    EvaluationReport,
    burst_containing,
    evaluate_pending_events,
    run_rule_evaluation,
)
from debuglens_api.rules.model import Condition, Operator, Rule
from debuglens_api.storage.base import FindingQuery, RuleWork, Store, StoreError

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
HASH = "a" * 64

FAILURE_CONDITIONS = (
    Condition("kind", Operator.EQUALS, "security"),
    Condition("outcome", Operator.EQUALS, "failure"),
)
EVERY_FAILURE = Rule(
    rule_id="auth.failure",
    title="Authentication failure",
    severity=Severity.NOTICE,
    conditions=FAILURE_CONDITIONS,
    window_seconds=60,
)
REPEATED_FAILURES = Rule(
    rule_id="auth.repeated-failures",
    title="Repeated authentication failures",
    severity=Severity.WARNING,
    conditions=FAILURE_CONDITIONS,
    threshold=3,
    window_seconds=60,
)


@pytest.fixture
def store(backend_store: Store) -> Store:
    """The tests in this module run against every storage backend."""
    backend_store.add_device("node-1", HASH, NOW)
    backend_store.add_device("node-2", "b" * 64, NOW)
    return backend_store


def failure(seconds: float, device_id: str = "node-1") -> Event:
    return Event(
        name="auth.login_failed",
        source=Source(device_id=device_id),
        payload=SecurityPayload(
            category=SecurityCategory.AUTHENTICATION,
            action="login",
            outcome=SecurityOutcome.FAILURE,
        ),
        severity=Severity.WARNING,
        occurred_at=NOW + timedelta(seconds=seconds),
    )


def reading() -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id="node-1"),
        payload=TelemetryPayload(metric="temperature", value=21.5),
        occurred_at=NOW,
    )


def ingest(store: Store, events: Sequence[Event], device_id: str = "node-1") -> None:
    store.store_events(device_id, events, NOW)


def evaluate(store: Store, *rules: Rule) -> EvaluationReport:
    return evaluate_pending_events(store, rules, NOW + timedelta(hours=1))


def findings(store: Store) -> list[tuple[str, str, int]]:
    """(rule id, device id, evidence count) of every finding, oldest first."""
    page = store.query_findings(FindingQuery(limit=100))
    return [(f.rule_id, f.device_id, f.event_count) for f in reversed(page.findings)]


def test_stored_events_wait_for_evaluation(store: Store) -> None:
    events = [failure(0), failure(1)]
    ingest(store, events)
    ingest(store, events)  # duplicates are not queued again

    assert store.count_pending_events() == 2

    report = evaluate(store)

    assert (report.evaluated, report.matches, report.created) == (2, 0, [])
    assert store.count_pending_events() == 0


def test_a_matching_event_becomes_a_finding_with_its_evidence(store: Store) -> None:
    event = failure(0)
    ingest(store, [event, reading()])

    report = evaluate(store, EVERY_FAILURE)

    assert (report.evaluated, report.matches, len(report.created)) == (2, 1, 1)
    [finding] = store.query_findings(FindingQuery(limit=10)).findings
    assert finding.finding_id == report.created[0].finding_id
    assert (finding.rule_id, finding.title, finding.severity) == (
        "auth.failure",
        "Authentication failure",
        Severity.NOTICE,
    )
    assert (finding.device_id, finding.event_count) == ("node-1", 1)
    assert finding.first_seen_us == finding.last_seen_us
    assert finding.created_at == finding.updated_at == NOW + timedelta(hours=1)
    [evidence] = store.finding_evidence(finding.finding_id, limit=10)
    assert evidence.document == event.to_json()


def test_matches_within_the_window_join_the_finding(store: Store) -> None:
    ingest(store, [failure(0)])
    evaluate(store, EVERY_FAILURE)
    ingest(store, [failure(50), failure(100)])  # each within 60 s of the previous one

    report = evaluate_pending_events(store, [EVERY_FAILURE], NOW + timedelta(hours=2))

    assert report.created == []
    [finding] = store.query_findings(FindingQuery(limit=10)).findings
    assert finding.event_count == 3
    assert finding.last_seen_us - finding.first_seen_us == 100_000_000
    assert finding.updated_at > finding.created_at


def test_a_later_burst_becomes_a_new_finding(store: Store) -> None:
    ingest(store, [failure(0)])
    ingest(store, [failure(1000)])

    evaluate(store, EVERY_FAILURE)

    assert findings(store) == [("auth.failure", "node-1", 1), ("auth.failure", "node-1", 1)]


def test_a_threshold_needs_enough_matches_within_the_window(store: Store) -> None:
    ingest(store, [failure(0), failure(30)])
    evaluate(store, REPEATED_FAILURES)
    assert findings(store) == []

    ingest(store, [failure(200)])  # three matches, but not within one window
    evaluate(store, REPEATED_FAILURES)
    assert findings(store) == []

    ingest(store, [failure(55)])
    report = evaluate(store, REPEATED_FAILURES)

    assert len(report.created) == 1
    assert report.created[0].event_count == 3
    assert findings(store) == [("auth.repeated-failures", "node-1", 3)]


def test_events_that_arrive_late_are_grouped_by_their_time(store: Store) -> None:
    ingest(store, [failure(40), failure(10), failure(20), failure(30), failure(0)])

    evaluate(store, REPEATED_FAILURES)

    [finding] = store.query_findings(FindingQuery(limit=10)).findings
    assert finding.event_count == 5
    evidence = store.finding_evidence(finding.finding_id, limit=10)
    occurred = [Event.from_json(e.document).occurred_at for e in evidence]
    assert occurred == sorted(occurred)


def test_matches_of_other_devices_do_not_count(store: Store) -> None:
    ingest(store, [failure(0), failure(10)])
    ingest(store, [failure(5, "node-2")], device_id="node-2")

    evaluate(store, REPEATED_FAILURES)

    assert findings(store) == []


def test_each_rule_has_its_own_findings(store: Store) -> None:
    ingest(store, [failure(0), failure(10), failure(20)])

    evaluate(store, EVERY_FAILURE, REPEATED_FAILURES)

    assert sorted(findings(store)) == [
        ("auth.failure", "node-1", 3),
        ("auth.repeated-failures", "node-1", 3),
    ]
    activity = store.rule_activity()
    assert activity["auth.failure"].finding_count == 1
    assert activity["auth.failure"].last_finding_at == NOW + timedelta(hours=1)


def test_disabled_rules_are_not_evaluated(store: Store) -> None:
    ingest(store, [failure(0)])

    report = evaluate(store, Rule("off", "Off", Severity.INFO, FAILURE_CONDITIONS, enabled=False))

    assert (report.evaluated, report.matches) == (1, 0)
    assert findings(store) == []


def test_events_are_evaluated_in_batches(store: Store) -> None:
    ingest(store, [failure(seconds) for seconds in range(5)])

    first = evaluate_pending_events(store, [EVERY_FAILURE], NOW, batch_size=2)

    assert first.evaluated == 2
    assert store.count_pending_events() == 3


def test_a_failed_step_records_nothing_and_keeps_the_events_queued(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    ingest(store, [failure(0), failure(1)])
    calls = 0

    def apply_then_fail(*args: object) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("evaluation failed")
        original(*args)  # type: ignore[arg-type]

    original = engine_module._apply
    monkeypatch.setattr(engine_module, "_apply", apply_then_fail)

    with pytest.raises(RuntimeError, match="evaluation failed"):
        evaluate(store, EVERY_FAILURE)

    assert findings(store) == []
    assert store.count_pending_events() == 2


def test_deleted_events_take_their_evidence_and_queue_entries_along(store: Store) -> None:
    ingest(store, [failure(0)])
    evaluate(store, EVERY_FAILURE)
    store.store_events("node-1", [failure(500)], NOW - timedelta(days=30))

    assert store.delete_events_received_before(EventKind.SECURITY, NOW - timedelta(days=1)) == 1
    assert store.count_pending_events() == 0

    store.delete_events_received_before(EventKind.SECURITY, NOW + timedelta(days=1))
    [finding] = store.query_findings(FindingQuery(limit=10)).findings
    assert finding.event_count == 0  # the finding stays; its evidence expired
    assert store.finding_evidence(finding.finding_id, limit=10) == []


def test_deleting_a_device_deletes_its_findings(store: Store) -> None:
    ingest(store, [failure(0)])
    ingest(store, [failure(0, "node-2")], device_id="node-2")
    evaluate(store, EVERY_FAILURE)

    store.delete_device("node-1")

    assert findings(store) == [("auth.failure", "node-2", 1)]
    assert store.count_findings() == 1
    assert store.count_findings("node-1") == 0


# -- the windows of a threshold ---------------------------------------------


def matches(*times: int) -> list[tuple[int, str]]:
    return [(time, f"e{time}") for time in times]


@pytest.mark.parametrize(
    ("times", "moment", "threshold", "expected"),
    [
        ((0, 5, 9), 9, 3, (0, 5, 9)),
        ((0, 5, 11), 11, 3, None),  # 0 and 11 are more than one window apart
        ((0, 5, 11, 14), 11, 3, (5, 11, 14)),
        ((0, 5, 10), 10, 3, (0, 5, 10)),  # both ends of a window count
        ((3,), 3, 1, (3,)),
        ((0, 1, 2, 30), 30, 1, (30,)),
        ((0, 1, 2), 2, 4, None),
    ],
)
def test_a_burst_must_include_the_moment_and_fit_in_one_window(
    times: tuple[int, ...], moment: int, threshold: int, expected: tuple[int, ...] | None
) -> None:
    burst = burst_containing(matches(*times), moment, 10, threshold)

    assert (None if burst is None else tuple(time for time, _ in burst)) == expected


# -- the evaluation loop --------------------------------------------------------


class _FailingStore:
    def __init__(self) -> None:
        self.attempts = 0

    def rule_work(self) -> AbstractContextManager[RuleWork]:
        self.attempts += 1
        raise StoreError("database error: locked")


def test_the_loop_logs_failures_and_retries_after_a_pause(
    caplog: pytest.LogCaptureFixture,
) -> None:
    failing = _FailingStore()

    async def run_briefly() -> None:
        task = asyncio.create_task(run_rule_evaluation(failing, [], interval=0.01, backoff=0.05))
        await asyncio.sleep(0.12)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with caplog.at_level(logging.ERROR, logger="debuglens_api.rules.engine"):
        asyncio.run(run_briefly())

    assert 2 <= failing.attempts <= 4  # retried, but only after the back-off
    messages = {record.getMessage() for record in caplog.records}
    assert messages == {"rule evaluation failed; retrying later"}


def test_the_loop_evaluates_new_events_until_cancelled(store: Store) -> None:
    ingest(store, [failure(0)])

    async def run_briefly() -> None:
        task = asyncio.create_task(
            run_rule_evaluation(store, [EVERY_FAILURE], interval=0.01, clock=lambda: NOW)
        )
        for _ in range(500):
            if store.count_pending_events() == 0:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run_briefly())

    assert findings(store) == [("auth.failure", "node-1", 1)]
