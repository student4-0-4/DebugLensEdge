"""Evaluating detection rules against newly stored events (ADR-012).

Ingestion queues every newly stored event. The evaluator takes them in
batches, in one transaction per batch, and records which enabled rules each
event matches. A finding groups one rule's matches on one device:

- a match within ``window_seconds`` of an existing finding of the same rule
  and device joins that finding;
- otherwise, once ``threshold`` matches lie within one window around the new
  match, they become a new finding.

Matches are counted by the events' ``occurred_at``, so events that arrive late
or out of order are grouped as if they had arrived in time. Matches that do
not reach a threshold stay recorded until their events are deleted.

The same step assesses telemetry readings with the enabled anomaly detectors
(ADR-019, :mod:`debuglens_api.anomalies.engine`); each anomalous reading makes
or joins a finding of kind ``anomaly`` in the same way, with a threshold of one.
"""

import asyncio
import logging
from bisect import bisect_right
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import Final, Protocol

from fastapi.concurrency import run_in_threadpool

from debuglens import Event, EventValidationError, Severity, new_event_id
from debuglens_api.anomalies.engine import assess_readings
from debuglens_api.anomalies.model import AnomalyDetector
from debuglens_api.rules.model import Rule
from debuglens_api.storage.base import FindingKind, NewFinding, PendingEvent, RuleWork

logger = logging.getLogger(__name__)

BATCH_SIZE: Final = 100
"""Events evaluated per transaction."""

EVALUATION_INTERVAL_SECONDS: Final = 1.0
"""How long the evaluator waits when it has caught up with ingestion."""

FAILURE_BACKOFF_SECONDS: Final = 30.0
"""How long the evaluator waits after a failed step before it retries."""

MAX_MATCHES_SCANNED: Final = 10_000
"""Matches read at most when looking for a threshold, so a flood stays bounded."""

_MICROSECONDS: Final = 1_000_000


class RuleWorkSource(Protocol):
    """The part of a store that rule evaluation needs."""

    def rule_work(self) -> AbstractContextManager[RuleWork]:
        """Start one step of rule evaluation."""
        ...


@dataclass(frozen=True, slots=True)
class NewFindingNote:
    """A finding created by one evaluation step, for the log."""

    finding_id: str
    rule_id: str
    device_id: str
    event_count: int
    kind: FindingKind = FindingKind.RULE


@dataclass(frozen=True, slots=True)
class EvaluationReport:
    """What one evaluation step did."""

    evaluated: int = 0
    matches: int = 0
    created: list[NewFindingNote] = field(default_factory=list)
    anomalies: int = 0


@dataclass(frozen=True, slots=True)
class _Detection:
    """What turns matches into findings: a rule, or an anomaly detector."""

    rule_id: str
    title: str
    severity: Severity
    threshold: int
    window_seconds: int
    kind: FindingKind

    @classmethod
    def of_rule(cls, rule: Rule) -> "_Detection":
        return cls(
            rule.rule_id,
            rule.title,
            rule.severity,
            rule.threshold,
            rule.window_seconds,
            FindingKind.RULE,
        )

    @classmethod
    def of_detector(cls, detector: AnomalyDetector) -> "_Detection":
        return cls(
            detector.rule_id,
            detector.title,
            detector.severity,
            1,
            detector.window_seconds,
            FindingKind.ANOMALY,
        )


def evaluate_pending_events(
    store: RuleWorkSource,
    rules: Sequence[Rule],
    now: datetime,
    *,
    anomalies: Sequence[AnomalyDetector] = (),
    batch_size: int = BATCH_SIZE,
) -> EvaluationReport:
    """Evaluate one batch of queued events against the enabled rules and detectors.

    The batch is committed as a whole: if anything fails, nothing is recorded
    and the events stay queued.
    """
    active = [_Detection.of_rule(rule) for rule in rules if rule.enabled]
    matching = [rule for rule in rules if rule.enabled]
    detectors = [detector for detector in anomalies if detector.enabled]
    matches = 0
    anomalous = 0
    created: list[NewFindingNote] = []
    with store.rule_work() as work:
        pending = work.pending_events(batch_size)
        for item in pending:
            event = _parse(item)
            if event is None:
                continue
            for rule, detection in zip(matching, active, strict=True):
                if rule.matches(event):
                    matches += 1
                    note = _apply(work, detection, item, now)
                    if note is not None:
                        created.append(note)
            for detector, _ in assess_readings(work, detectors, item, event):
                anomalous += 1
                note = _apply(work, _Detection.of_detector(detector), item, now)
                if note is not None:
                    created.append(note)
        work.mark_evaluated([item.event_id for item in pending])
    for note in created:  # logged once committed
        logger.info(
            "finding created",
            extra={
                "finding_id": note.finding_id,
                "rule_id": note.rule_id,
                "device_id": note.device_id,
                "event_count": note.event_count,
                "kind": note.kind.value,
            },
        )
    return EvaluationReport(
        evaluated=len(pending), matches=matches, created=created, anomalies=anomalous
    )


def _parse(item: PendingEvent) -> Event | None:
    try:
        return Event.from_json(item.document)
    except EventValidationError:
        # Stored documents were validated at ingestion; this guards against
        # a database edited by hand.
        logger.warning(
            "stored event skipped by the rules: not a valid v1 event",
            extra={"device_id": item.device_id},
        )
        return None


def _apply(
    work: RuleWork, rule: _Detection, item: PendingEvent, now: datetime
) -> NewFindingNote | None:
    window = rule.window_seconds * _MICROSECONDS
    moment = item.occurred_at_us
    work.record_match(rule.rule_id, item)
    existing = work.finding_overlapping(
        rule.rule_id, item.device_id, moment - window, moment + window
    )
    if existing is not None:
        work.add_to_finding(
            existing.finding_id, rule.rule_id, [item.event_id], (moment, moment), now
        )
        return None
    nearby = work.unassigned_matches(
        rule.rule_id, item.device_id, moment - window, moment + window, MAX_MATCHES_SCANNED
    )
    burst = burst_containing(nearby, moment, window, rule.threshold)
    if burst is None:
        return None
    # The finding also takes the unassigned matches that are close to the burst.
    first, last = burst[0][0], burst[-1][0]
    evidence = [match for match in nearby if first - window <= match[0] <= last + window]
    finding = NewFinding(
        finding_id=str(new_event_id()),
        rule_id=rule.rule_id,
        title=rule.title,
        severity=rule.severity,
        device_id=item.device_id,
        first_seen_us=evidence[0][0],
        last_seen_us=evidence[-1][0],
        created_at=now,
        kind=rule.kind,
    )
    work.create_finding(finding, [event_id for _, event_id in evidence])
    return NewFindingNote(
        finding.finding_id, rule.rule_id, item.device_id, len(evidence), rule.kind
    )


def burst_containing(
    matches: Sequence[tuple[int, str]], moment: int, window_us: int, threshold: int
) -> list[tuple[int, str]] | None:
    """The earliest run of at least ``threshold`` matches within one window around ``moment``.

    Args:
        matches: (time, event id) pairs ordered by time.
        moment: The time the window must include.
        window_us: The window's length, in microseconds.
        threshold: How many matches the window needs.

    Returns:
        Every match in the first window that starts at or before ``moment``,
        ends at or after it, and holds at least ``threshold`` matches; or
        None if there is no such window.
    """
    times = [time for time, _ in matches]
    for start, start_time in enumerate(times):
        if start_time > moment:
            break
        if start_time < moment - window_us:
            continue
        end = bisect_right(times, start_time + window_us)
        if end - start >= threshold:
            return list(matches[start:end])
    return None


async def run_rule_evaluation(
    store: RuleWorkSource,
    rules: Sequence[Rule],
    *,
    anomalies: Sequence[AnomalyDetector] = (),
    interval: float = EVALUATION_INTERVAL_SECONDS,
    backoff: float = FAILURE_BACKOFF_SECONDS,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> None:
    """Evaluate queued events until cancelled.

    Works through the queue batch by batch and then waits ``interval``
    seconds for new events. A failed step is logged and retried after
    ``backoff`` seconds, so a persistent problem cannot flood the log.
    """
    while True:
        try:
            report = await run_in_threadpool(
                partial(evaluate_pending_events, anomalies=anomalies), store, rules, clock()
            )
        except Exception:
            logger.exception("rule evaluation failed; retrying later")
            await asyncio.sleep(backoff)
            continue
        if report.evaluated < BATCH_SIZE:
            await asyncio.sleep(interval)
