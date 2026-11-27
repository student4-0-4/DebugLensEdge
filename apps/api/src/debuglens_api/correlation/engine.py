"""Grouping findings into incidents and proposing hypotheses, in the background (ADR-013).

When rule evaluation creates a finding or adds evidence to one, the new
evidence is queued for correlation. The correlator takes the queue in batches,
in one transaction per batch:

1. it records the trace id and the parent event id of each new evidence event
   for its finding, and indexes the trace id;
2. it puts each finding of the batch into an incident together with the
   findings it is related to: findings of the same device whose activity is at
   most one correlation window apart, and findings of any device whose
   evidence shares a trace or a parent event, or is the parent of its
   evidence. Incidents that a finding relates merge into the oldest one;
3. it recomputes the aggregates and hypotheses of every incident that changed.
"""

import asyncio
import logging
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final, Protocol

from fastapi.concurrency import run_in_threadpool

from debuglens import new_event_id
from debuglens_api.correlation.hypotheses import (
    TraceFacts,
    highest_severity,
    propose_hypotheses,
    references_of,
)
from debuglens_api.rules.model import HypothesisRule
from debuglens_api.storage.base import (
    CorrelationWork,
    IncidentRecord,
    PendingEvidence,
    ReferenceKind,
)

logger = logging.getLogger(__name__)

BATCH_SIZE: Final = 100
"""Queued evidence events correlated per transaction."""

CORRELATION_INTERVAL_SECONDS: Final = 1.0
"""How long the correlator waits when it has caught up with the queue."""

FAILURE_BACKOFF_SECONDS: Final = 30.0
"""How long the correlator waits after a failed step before it retries."""

DEFAULT_WINDOW_SECONDS: Final = 1800
"""Default correlation window (``DEBUGLENS_API_CORRELATION_WINDOW_SECONDS``)."""

MAX_ANALYZED_FINDINGS: Final = 200
"""Findings of one incident that hypotheses consider at most (the earliest)."""

MAX_ANALYZED_TRACES: Final = 20
"""Traces of one incident that hypotheses consider at most."""

_MICROSECONDS: Final = 1_000_000


class CorrelationSource(Protocol):
    """The part of a store that correlation needs."""

    def correlation_work(self) -> AbstractContextManager[CorrelationWork]:
        """Start one step of correlation."""
        ...


@dataclass(frozen=True, slots=True)
class CorrelationReport:
    """What one correlation step did.

    Attributes:
        correlated: Queue entries handled.
        created: Ids of the incidents created (and not merged away) in the step.
        merged: (surviving incident, number of incidents merged into it) pairs.
    """

    correlated: int = 0
    created: list[str] = field(default_factory=list)
    merged: list[tuple[str, int]] = field(default_factory=list)


def correlate_pending_evidence(
    store: CorrelationSource,
    relations: Sequence[HypothesisRule],
    now: datetime,
    *,
    window_seconds: int = DEFAULT_WINDOW_SECONDS,
    batch_size: int = BATCH_SIZE,
) -> CorrelationReport:
    """Correlate one batch of queued evidence.

    The batch is committed as a whole: if anything fails, nothing is recorded
    and the evidence stays queued.
    """
    window = window_seconds * _MICROSECONDS
    with store.correlation_work() as work:
        pending = work.pending_evidence(batch_size)
        grouping = _Grouping(work, window, now)
        for finding_id in _record_references(work, pending):
            grouping.place(finding_id)
        for incident_id in sorted(grouping.changed):
            _refresh(work, incident_id, relations, window, now)
        work.mark_correlated([item.seq for item in pending])
    for incident_id in grouping.created:  # logged once committed
        logger.info("incident created", extra={"incident_id": incident_id})
    for incident_id, count in grouping.merged:
        logger.info("incidents merged", extra={"incident_id": incident_id, "merged": count})
    return CorrelationReport(
        correlated=len(pending), created=grouping.created, merged=grouping.merged
    )


def _record_references(work: CorrelationWork, pending: Sequence[PendingEvidence]) -> list[str]:
    """Record the traces and parent events of new evidence; return the findings, in order."""
    findings: dict[str, None] = {}
    for item in pending:
        findings[item.finding_id] = None
        if item.event_id is None or item.document is None:
            continue  # correlated again without new evidence
        trace_id, parent_id = references_of(item.document)
        if trace_id is not None:
            work.index_trace(item.event_id, trace_id)
            work.add_reference(item.finding_id, ReferenceKind.TRACE, trace_id)
        if parent_id is not None:
            work.add_reference(item.finding_id, ReferenceKind.PARENT, parent_id)
    return list(findings)


@dataclass
class _Grouping:
    """Places the findings of one step into incidents, and remembers what changed."""

    work: CorrelationWork
    window: int
    now: datetime
    created: list[str] = field(default_factory=list)
    merged: list[tuple[str, int]] = field(default_factory=list)
    changed: set[str] = field(default_factory=set)

    def place(self, finding_id: str) -> None:
        """Put the finding into one incident with every finding it is related to."""
        finding = self.work.finding(finding_id)
        if finding is None:
            return
        related = self.work.incidents_near(
            finding.device_id,
            finding.first_seen_us - self.window,
            finding.last_seen_us + self.window,
        )
        related |= self.work.linked_incidents(finding_id)
        if finding.incident_id is not None:
            related.add(finding.incident_id)
        incident_id = self._join(related) if related else self._create()
        if finding.incident_id != incident_id:
            self.work.assign(finding_id, incident_id)
        self.changed.add(incident_id)

    def _create(self) -> str:
        incident_id = str(new_event_id())
        self.work.create_incident(incident_id, self.now)
        self.created.append(incident_id)
        return incident_id

    def _join(self, related: set[str]) -> str:
        survivor = min(related)  # the oldest: ids grow with time
        others = sorted(related - {survivor})
        if others:
            self.work.merge(survivor, others)
            self.merged.append((survivor, len(others)))
            self.changed.difference_update(others)
            self.created = [incident for incident in self.created if incident not in others]
        return survivor


def _refresh(
    work: CorrelationWork,
    incident_id: str,
    relations: Sequence[HypothesisRule],
    window: int,
    now: datetime,
) -> None:
    """Recompute an incident's aggregates and hypotheses."""
    stats = work.incident_stats(incident_id)
    findings = work.incident_findings(incident_id, MAX_ANALYZED_FINDINGS)
    start = stats.first_seen_us - window
    traces = [
        TraceFacts(
            trace_id=trace_id,
            first_failure=work.first_failure(trace_id, start, stats.last_seen_us),
            evidence=tuple(work.trace_evidence(incident_id, trace_id)),
        )
        for trace_id in work.incident_traces(incident_id, MAX_ANALYZED_TRACES)
    ]
    hypotheses = propose_hypotheses(findings, traces, relations)
    record = IncidentRecord(
        severity=highest_severity(stats.severities),
        first_seen_us=stats.first_seen_us,
        last_seen_us=stats.last_seen_us,
        finding_count=stats.finding_count,
    )
    work.save_incident(incident_id, record, [h.to_json() for h in hypotheses], now)


async def run_correlation(
    store: CorrelationSource,
    relations: Sequence[HypothesisRule],
    *,
    window_seconds: int = DEFAULT_WINDOW_SECONDS,
    interval: float = CORRELATION_INTERVAL_SECONDS,
    backoff: float = FAILURE_BACKOFF_SECONDS,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> None:
    """Correlate queued evidence until cancelled.

    Works through the queue batch by batch and then waits ``interval``
    seconds for new evidence. A failed step is logged and retried after
    ``backoff`` seconds, so a persistent problem cannot flood the log.
    """
    while True:
        try:
            report = await run_in_threadpool(
                correlate_pending_evidence,
                store,
                relations,
                clock(),
                window_seconds=window_seconds,
            )
        except Exception:
            logger.exception("correlation failed; retrying later")
            await asyncio.sleep(backoff)
            continue
        if report.correlated < BATCH_SIZE:
            await asyncio.sleep(interval)
