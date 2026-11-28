"""Assembling an Incident Capsule's content from the store (ADR-014).

A capsule holds an incident, its findings and hypotheses, every stored evidence
event of its findings, the stored events of its traces around it, and the
definitions of the rules involved. Limits keep one export from exhausting the
API host; what they leave out is counted, so the capsule can say so.
"""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final, Protocol

from debuglens_api.anomalies.model import AnomalyDetector
from debuglens_api.correlation.hypotheses import Hypothesis
from debuglens_api.rules.model import HypothesisRule, Rule, RuleSet
from debuglens_api.storage.base import (
    Finding,
    FindingKind,
    Incident,
    StoredEvent,
    TraceEvent,
)

logger = logging.getLogger(__name__)

MAX_FINDINGS: Final = 1_000
"""Findings of an incident that a capsule holds at most (the earliest)."""

MAX_EVENTS: Final = 10_000
"""Events that a capsule holds at most."""

MAX_EVENT_BYTES: Final = 50 * 1024 * 1024
"""Bytes of event documents (UTF-8 JSON) that a capsule holds at most."""

MAX_TRACES: Final = 20
"""Traces whose events a capsule holds at most."""

_MICROSECONDS: Final = 1_000_000


class CapsuleSource(Protocol):
    """The part of a store that a capsule is assembled from."""

    def get_incident(self, incident_id: str) -> Incident | None:
        """The incident, or the one it was merged into."""
        ...

    def findings_of_incident(self, incident_id: str, limit: int) -> list[Finding]:
        """The incident's findings, earliest first."""
        ...

    def hypotheses_of_incident(self, incident_id: str) -> list[str]:
        """The incident's hypotheses as stored, strongest first."""
        ...

    def finding_evidence(self, finding_id: str, limit: int) -> list[StoredEvent]:
        """The finding's evidence events that are still stored, oldest first."""
        ...

    def finding_assessments(self, finding_id: str) -> dict[str, str]:
        """The stored assessments of an anomaly finding's evidence, by event id."""
        ...

    def trace_context(
        self, incident_id: str, start_us: int, end_us: int, trace_limit: int, event_limit: int
    ) -> tuple[list[str], list[TraceEvent]]:
        """The incident's trace ids and the stored events of those traces in the time range."""
        ...


@dataclass(frozen=True, slots=True)
class CapsuleEvent:
    """A stored event in a capsule, with the capsule's findings it is evidence of."""

    stored: StoredEvent
    finding_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CapsuleContent:
    """Everything a capsule holds.

    Attributes:
        incident: The exported incident.
        findings: Its findings in the capsule, earliest first.
        hypotheses: Its hypotheses, strongest first.
        events: The capsule's events, oldest ``occurred_at`` first, each once.
        trace_ids: The traces whose events the capsule holds.
        rules: Definitions of the rules that produced the findings.
        hypothesis_rules: Definitions of the hypothesis rules behind declared
            hypotheses.
        missing_rule_ids: Rules and hypothesis rules referred to but no longer
            loaded.
        anomaly_detectors: Definitions of the anomaly detectors that produced
            findings (ADR-019).
        assessments: For anomaly findings, the stored assessment documents of
            their evidence in the capsule, by finding id and event id.
        omitted_findings: Findings of the incident left out by the limits.
        omitted_evidence: Stored evidence events of the capsule's findings left
            out by the limits.
        trace_events_cut: Whether events of the incident's traces may be
            missing because of the limits.
        exported_at: When the capsule was exported.
        exported_by: The name of the operator who exported it.
    """

    incident: Incident
    findings: tuple[Finding, ...]
    hypotheses: tuple[Hypothesis, ...]
    events: tuple[CapsuleEvent, ...]
    trace_ids: tuple[str, ...]
    rules: tuple[Rule, ...]
    hypothesis_rules: tuple[HypothesisRule, ...]
    missing_rule_ids: tuple[str, ...]
    omitted_findings: int
    omitted_evidence: int
    trace_events_cut: bool
    exported_at: datetime
    exported_by: str
    anomaly_detectors: tuple[AnomalyDetector, ...] = ()
    assessments: Mapping[str, Mapping[str, str]] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        """Whether nothing was left out by the limits."""
        return not (self.omitted_findings or self.omitted_evidence or self.trace_events_cut)

    @property
    def evidence_event_count(self) -> int:
        """Events that are evidence of at least one finding in the capsule."""
        return sum(1 for event in self.events if event.finding_ids)


class _Collected:
    """The events gathered so far, within the limits."""

    def __init__(self) -> None:
        self.events: dict[str, tuple[StoredEvent, list[str]]] = {}
        self.size = 0

    @property
    def full(self) -> bool:
        """Whether no further event fits."""
        return len(self.events) >= MAX_EVENTS or self.size >= MAX_EVENT_BYTES

    def add(self, stored: StoredEvent, finding_ids: Sequence[str]) -> bool:
        """Add an event (or more findings to one already added); False if it does not fit."""
        event_id = stored.position.event_id
        known = self.events.get(event_id)
        if known is not None:
            known[1].extend(f for f in finding_ids if f not in known[1])
            return True
        size = len(stored.document.encode("utf-8"))
        if len(self.events) >= MAX_EVENTS or self.size + size > MAX_EVENT_BYTES:
            return False
        self.events[event_id] = (stored, list(finding_ids))
        self.size += size
        return True

    def ordered(self) -> tuple[CapsuleEvent, ...]:
        items = sorted(
            self.events.values(),
            key=lambda item: (item[0].position.occurred_at_us, item[0].position.event_id),
        )
        return tuple(
            CapsuleEvent(stored=stored, finding_ids=tuple(sorted(finding_ids)))
            for stored, finding_ids in items
        )


def assemble_capsule(
    store: CapsuleSource,
    incident_id: str,
    rule_set: RuleSet,
    *,
    exported_by: str,
    now: datetime,
    window_seconds: int,
) -> CapsuleContent | None:
    """Assemble the capsule of an incident; None if there is no such incident.

    An incident that was merged into another one is assembled as that one.
    """
    incident = store.get_incident(incident_id)
    if incident is None:
        return None
    found = incident.incident_id
    findings = store.findings_of_incident(found, MAX_FINDINGS)
    member_ids = {finding.finding_id for finding in findings}
    collected = _Collected()
    omitted_evidence = 0
    for finding in findings:
        taken = 0
        if finding.event_count > 0 and not collected.full:
            for stored in store.finding_evidence(
                finding.finding_id, min(finding.event_count, MAX_EVENTS)
            ):
                if not collected.add(stored, [finding.finding_id]):
                    break
                taken += 1
        omitted_evidence += max(0, finding.event_count - taken)
    window = window_seconds * _MICROSECONDS
    start, end = incident.first_seen_us - window, incident.last_seen_us + window
    all_traces, _ = store.trace_context(found, start, end, MAX_TRACES + 1, 0)
    trace_ids, trace_events = store.trace_context(found, start, end, MAX_TRACES, MAX_EVENTS)
    trace_events_cut = len(all_traces) > MAX_TRACES or len(trace_events) >= MAX_EVENTS
    for item in trace_events:
        if not collected.add(item.event, [f for f in item.finding_ids if f in member_ids]):
            trace_events_cut = True
            break
    hypotheses = _hypotheses(store.hypotheses_of_incident(found), found)
    rules, relations, missing = _definitions(rule_set, findings, hypotheses)
    detector_ids = {f.rule_id for f in findings if f.kind is FindingKind.ANOMALY}
    detectors = tuple(d for d in rule_set.anomalies if d.rule_id in detector_ids)
    missing = tuple(m for m in missing if m not in {d.rule_id for d in detectors})
    in_capsule = {event.stored.position.event_id for event in collected.ordered()}
    assessments = {
        finding.finding_id: {
            event_id: document
            for event_id, document in store.finding_assessments(finding.finding_id).items()
            if event_id in in_capsule
        }
        for finding in findings
        if finding.kind is FindingKind.ANOMALY
    }
    return CapsuleContent(
        incident=incident,
        findings=tuple(findings),
        hypotheses=tuple(hypotheses),
        events=collected.ordered(),
        trace_ids=tuple(trace_ids),
        rules=rules,
        hypothesis_rules=relations,
        missing_rule_ids=missing,
        omitted_findings=max(0, incident.finding_count - len(findings)),
        omitted_evidence=omitted_evidence,
        trace_events_cut=trace_events_cut,
        exported_at=now,
        exported_by=exported_by,
        anomaly_detectors=detectors,
        assessments=assessments,
    )


def _hypotheses(documents: Sequence[str], incident_id: str) -> list[Hypothesis]:
    hypotheses: list[Hypothesis] = []
    for document in documents:
        try:
            hypotheses.append(Hypothesis.from_json(document))
        except (ValueError, KeyError):
            # Stored by this service; this guards against a database edited by hand.
            logger.warning(
                "stored hypothesis skipped: unreadable", extra={"incident_id": incident_id}
            )
    return hypotheses


def _definitions(
    rule_set: RuleSet, findings: Sequence[Finding], hypotheses: Sequence[Hypothesis]
) -> tuple[tuple[Rule, ...], tuple[HypothesisRule, ...], tuple[str, ...]]:
    """The loaded rules and hypothesis rules that the capsule refers to, and the missing ids."""
    rule_ids = {finding.rule_id for finding in findings}
    relation_ids = {h.relation.rule_id for h in hypotheses if h.relation is not None}
    rules = tuple(rule for rule in rule_set.rules if rule.rule_id in rule_ids)
    relations = tuple(rule for rule in rule_set.hypotheses if rule.rule_id in relation_ids)
    loaded = {rule.rule_id for rule in rules} | {rule.rule_id for rule in relations}
    return rules, relations, tuple(sorted((rule_ids | relation_ids) - loaded))
