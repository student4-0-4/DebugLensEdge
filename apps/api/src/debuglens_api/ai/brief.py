"""The brief: what an AI provider learns about one incident (ADR-015).

The brief is a minimized, redacted JSON document assembled from stored data:
the incident, its findings, its hypotheses, and a selection of its events.
Labels replace the ids (``F1`` for findings, ``H1`` for hypotheses, ``E1`` for
events, ``T1`` for traces). What each label stands for stays in the API, which
maps the provider's citations back to findings and events.

Events pass the SDK's default :class:`~debuglens.Redactor` before anything is
copied, and only their essentials are kept: never stack traces, SDK details,
observation times, span ids, or the ids of events, findings, incidents, and
traces (device ids and rule ids are kept).
"""

import json
import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final, Protocol

from debuglens import (
    Event,
    EventValidationError,
    LogPayload,
    Redactor,
    SecurityPayload,
    TelemetryPayload,
)
from debuglens_api.ai.provider import canonical_json
from debuglens_api.correlation.hypotheses import Basis, Hypothesis
from debuglens_api.rules.model import RuleSet
from debuglens_api.storage.base import (
    FAILURE_SEVERITIES,
    EventSnapshot,
    Finding,
    Incident,
    StoredEvent,
    TraceEvent,
)

logger = logging.getLogger(__name__)

MAX_FINDINGS: Final = 40
"""Findings a brief holds at most (the earliest)."""

MAX_EVENTS: Final = 60
"""Events a brief holds at most."""

MAX_EVIDENCE_PER_FINDING: Final = 3
"""Evidence events of each finding a brief holds at most (the earliest)."""

MAX_TRACES: Final = 20
"""Traces whose failures a brief looks at, at most."""

MAX_TRACE_EVENTS: Final = 200
"""Events of the incident's traces that are looked at for failures, at most."""

MAX_ATTRIBUTES: Final = 16
"""Attributes of one event a brief holds at most (by name)."""

MAX_BRIEF_BYTES: Final = 64 * 1024
"""Size of a brief (compact UTF-8 JSON) at most."""

MAX_MESSAGE_CHARS: Final = 500
MAX_EXCEPTION_CHARS: Final = 300
MAX_ATTRIBUTE_CHARS: Final = 200
MAX_DESCRIPTION_CHARS: Final = 500

BASIS_MEANINGS: Final[Mapping[Basis, str]] = {
    Basis.DECLARED: (
        "A hypothesis rule declares that findings of the cause's rule can lead to findings of "
        "the effects' rules, and the incident's findings occurred in that order."
    ),
    Basis.TRACE: (
        "Within a trace, the cause event was the first of severity warning or worse, and it "
        "came before the effects' evidence in that trace."
    ),
    Basis.TIME: "The cause finding started before the incident's other findings.",
}
"""How each kind of hypothesis was derived, in the words the brief uses."""

_MICROSECONDS: Final = 1_000_000
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_REDACTOR: Final = Redactor()
_FAILURES: Final = frozenset(severity.value for severity in FAILURE_SEVERITIES)


class BriefSource(Protocol):
    """The part of a store that a brief is assembled from."""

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

    def stored_events(self, event_ids: Sequence[str]) -> list[StoredEvent]:
        """Those of these events that are still stored, oldest first."""
        ...

    def trace_context(
        self, incident_id: str, start_us: int, end_us: int, trace_limit: int, event_limit: int
    ) -> tuple[list[str], list[TraceEvent]]:
        """The incident's trace ids and the stored events of those traces in the time range."""
        ...


@dataclass(frozen=True, slots=True)
class Brief:
    """The brief of one incident, and what its labels stand for.

    Attributes:
        incident: The incident the brief describes.
        document: The brief, as the provider receives it (JSON-compatible).
        labels: What each label stands for: findings, events (stored or
            not), and hypotheses with their content as stated in the brief.
        event_ids: The stored events whose content the brief holds.
        finding_labels: The labels of the brief's findings, in order.
        event_labels: The labels of the brief's events, in order.
        hypothesis_labels: The labels of the brief's hypotheses, strongest first.
        omitted_findings: Findings of the incident that the brief leaves out.
        omitted_events: Selected events that the brief leaves out for its limits.
    """

    incident: Incident
    document: dict[str, object]
    labels: dict[str, dict[str, object]]
    event_ids: tuple[str, ...]
    finding_labels: tuple[str, ...]
    event_labels: tuple[str, ...]
    hypothesis_labels: tuple[str, ...]
    omitted_findings: int
    omitted_events: int

    @property
    def evidence_labels(self) -> tuple[str, ...]:
        """The labels that statements may cite: findings, then events."""
        return (*self.finding_labels, *self.event_labels)

    def text(self) -> str:
        """The brief as the provider receives it: compact JSON."""
        return canonical_json(self.document).decode("utf-8")


@dataclass(slots=True)
class _Candidate:
    """An event selected for the brief, with the brief's findings it is evidence of.

    ``stored`` is None for a cited event that is no longer stored; its
    hypothesis's ``snapshot`` of it is kept instead.
    """

    event_id: str
    moment: tuple[int, str]
    stored: StoredEvent | None
    snapshot: EventSnapshot | None
    finding_ids: list[str]


class _Selection:
    """Events chosen for the brief, by priority, each once."""

    def __init__(self) -> None:
        self.candidates: dict[str, _Candidate] = {}

    def add(self, stored: StoredEvent, finding_ids: Iterable[str]) -> None:
        position = stored.position
        known = self.candidates.get(position.event_id)
        if known is None:
            known = _Candidate(
                position.event_id, (position.occurred_at_us, position.event_id), stored, None, []
            )
            self.candidates[position.event_id] = known
        known.finding_ids.extend(f for f in finding_ids if f not in known.finding_ids)

    def add_gone(self, snapshot: EventSnapshot) -> None:
        """Add an event that is no longer stored, from a hypothesis's snapshot of it."""
        if snapshot.event_id not in self.candidates:
            moment = (snapshot.occurred_at_us, snapshot.event_id)
            self.candidates[snapshot.event_id] = _Candidate(
                snapshot.event_id, moment, None, snapshot, []
            )

    def knows(self, event_id: str) -> bool:
        return event_id in self.candidates


def build_brief(
    store: BriefSource, incident_id: str, rule_set: RuleSet, *, window_seconds: int
) -> Brief | None:
    """Assemble the brief of an incident; None if there is no such incident.

    An incident that was merged into another one is described as that one.
    """
    incident = store.get_incident(incident_id)
    if incident is None:
        return None
    found = incident.incident_id
    findings = store.findings_of_incident(found, MAX_FINDINGS)
    if not findings:
        return None
    hypotheses = _hypotheses(store.hypotheses_of_incident(found), found)
    selection = _select_events(store, incident, findings, hypotheses, window_seconds)
    events = {
        candidate.event_id: _redacted(candidate.stored)
        for candidate in selection.candidates.values()
        if candidate.stored is not None
    }
    ranked = [
        candidate
        for candidate in selection.candidates.values()
        if candidate.stored is None or events[candidate.event_id] is not None
    ]
    descriptions = {rule.rule_id: rule.description for rule in rule_set.rules}
    finding_count = len(findings)
    event_count = min(len(ranked), MAX_EVENTS)
    while True:
        brief = _assemble(
            incident,
            findings[:finding_count],
            hypotheses,
            ranked[:event_count],
            events,
            descriptions,
            omitted_findings=max(0, incident.finding_count - finding_count),
            omitted_events=len(ranked) - event_count,
        )
        if len(canonical_json(brief.document)) <= MAX_BRIEF_BYTES:
            return brief
        if event_count > 0:
            event_count -= 1
        elif finding_count > 1:
            finding_count -= 1
        else:
            return brief  # one finding and no events cannot be smaller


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


def _select_events(
    store: BriefSource,
    incident: Incident,
    findings: Sequence[Finding],
    hypotheses: Sequence[Hypothesis],
    window_seconds: int,
) -> _Selection:
    """The events worth sending, most important first.

    First the events the hypotheses cite, then the earliest evidence of each
    finding, then the events of severity warning or worse in the incident's
    traces, from one correlation window before the incident to one after it.
    """
    selection = _Selection()
    member_ids = {finding.finding_id for finding in findings}
    cited = list(
        dict.fromkeys(
            event_id
            for hypothesis in hypotheses
            for event_id in (
                *(() if hypothesis.cause_event is None else (hypothesis.cause_event.event_id,)),
                *hypothesis.evidence_event_ids,
            )
        )
    )
    stored_cited = {stored.position.event_id: stored for stored in store.stored_events(cited)}
    snapshots = {h.cause_event.event_id: h.cause_event for h in hypotheses if h.cause_event}
    for event_id in cited:
        if event_id in stored_cited:
            selection.add(stored_cited[event_id], ())
        elif event_id in snapshots:
            selection.add_gone(snapshots[event_id])
    for finding in findings:
        if finding.event_count > 0:
            for stored in store.finding_evidence(finding.finding_id, MAX_EVIDENCE_PER_FINDING):
                selection.add(stored, (finding.finding_id,))
    window = window_seconds * _MICROSECONDS
    _, trace_events = store.trace_context(
        incident.incident_id,
        incident.first_seen_us - window,
        incident.last_seen_us + window,
        MAX_TRACES,
        MAX_TRACE_EVENTS,
    )
    for item in trace_events:
        if selection.knows(item.event.position.event_id) or _is_failure(item.event):
            selection.add(item.event, (f for f in item.finding_ids if f in member_ids))
    return selection


def _is_failure(stored: StoredEvent) -> bool:
    try:
        data: object = json.loads(stored.document)
    except ValueError:
        return False
    severity = data.get("severity") if isinstance(data, dict) else None
    return isinstance(severity, str) and severity in _FAILURES


def _redacted(stored: StoredEvent | None) -> Event | None:
    """The stored event after the SDK's default redaction; None if it cannot be read."""
    if stored is None:
        return None
    try:
        return _REDACTOR.redact(Event.from_json(stored.document))
    except EventValidationError:
        # Stored by this service; this guards against a database edited by hand.
        logger.warning(
            "event left out of an AI brief: unreadable",
            extra={"event_id": stored.position.event_id},
        )
        return None


def _assemble(
    incident: Incident,
    findings: Sequence[Finding],
    hypotheses: Sequence[Hypothesis],
    chosen: Sequence[_Candidate],
    events: Mapping[str, Event | None],
    descriptions: Mapping[str, str | None],
    *,
    omitted_findings: int,
    omitted_events: int,
) -> Brief:
    finding_labels = {f.finding_id: f"F{index}" for index, f in enumerate(findings, start=1)}
    ordered = sorted(chosen, key=lambda candidate: candidate.moment)
    event_labels = {c.event_id: f"E{index}" for index, c in enumerate(ordered, start=1)}
    trace_labels: dict[str, str] = {}
    for candidate in ordered:
        event = events.get(candidate.event_id)
        trace_id = (
            None if event is None or event.correlation is None else event.correlation.trace_id
        )
        if trace_id is not None and trace_id not in trace_labels:
            trace_labels[trace_id] = f"T{len(trace_labels) + 1}"
    for hypothesis in hypotheses:
        if hypothesis.trace_id is not None and hypothesis.trace_id not in trace_labels:
            trace_labels[hypothesis.trace_id] = f"T{len(trace_labels) + 1}"

    labels: dict[str, dict[str, object]] = {}
    finding_entries: list[dict[str, object]] = []
    for finding in findings:
        label = finding_labels[finding.finding_id]
        finding_entries.append(_finding_entry(label, finding, descriptions.get(finding.rule_id)))
        labels[label] = {
            "kind": "finding",
            "id": finding.finding_id,
            "title": finding.title,
            "rule_id": finding.rule_id,
            "device_id": finding.device_id,
        }
    event_entries: list[dict[str, object]] = []
    for candidate in ordered:
        label = event_labels[candidate.event_id]
        event = events.get(candidate.event_id)
        if event is not None:
            entry, described = _event_entry(
                label,
                event,
                trace_labels=trace_labels,
                event_labels=event_labels,
                finding_labels=[
                    finding_labels[f] for f in candidate.finding_ids if f in finding_labels
                ],
            )
        elif candidate.snapshot is not None:
            entry, described = _gone_entry(label, candidate.snapshot)
        else:  # pragma: no cover - unreadable stored events are never chosen
            continue
        event_entries.append(entry)
        labels[label] = described
    hypothesis_entries: list[dict[str, object]] = []
    for rank, hypothesis in enumerate(hypotheses, start=1):
        label = f"H{rank}"
        hypothesis_entries.append(
            _hypothesis_entry(label, hypothesis, finding_labels, event_labels, trace_labels)
        )
        labels[label] = {"kind": "hypothesis", "hypothesis": hypothesis_document(rank, hypothesis)}

    document: dict[str, object] = {
        "incident": {
            "severity": incident.severity.value,
            "first_seen_at": _moment(incident.first_seen_us),
            "last_seen_at": _moment(incident.last_seen_us),
            "finding_count": incident.finding_count,
            "device_count": incident.device_count,
            "devices": list(incident.device_ids),
        },
        "findings": finding_entries,
        "hypotheses": hypothesis_entries,
        "events": event_entries,
        "omitted": {"findings": omitted_findings, "events": omitted_events},
    }
    return Brief(
        incident=incident,
        document=document,
        labels=labels,
        event_ids=tuple(c.event_id for c in ordered if events.get(c.event_id) is not None),
        finding_labels=tuple(finding_labels.values()),
        event_labels=tuple(event_labels.values()),
        hypothesis_labels=tuple(f"H{rank}" for rank in range(1, len(hypotheses) + 1)),
        omitted_findings=omitted_findings,
        omitted_events=omitted_events,
    )


def _finding_entry(label: str, finding: Finding, description: str | None) -> dict[str, object]:
    entry: dict[str, object] = {
        "label": label,
        "rule_id": finding.rule_id,
        "title": finding.title,
        "severity": finding.severity.value,
        "device_id": finding.device_id,
        "first_seen_at": _moment(finding.first_seen_us),
        "last_seen_at": _moment(finding.last_seen_us),
        "event_count": finding.event_count,
    }
    if description:
        entry["rule_description"] = _cut(description, MAX_DESCRIPTION_CHARS)
    return entry


def _event_entry(
    label: str,
    event: Event,
    *,
    trace_labels: Mapping[str, str],
    event_labels: Mapping[str, str],
    finding_labels: Sequence[str],
) -> tuple[dict[str, object], dict[str, object]]:
    """The brief's entry for a stored event, and what its label stands for."""
    entry: dict[str, object] = {"label": label, "device_id": event.source.device_id}
    if event.source.component is not None:
        entry["component"] = event.source.component
    entry.update(
        kind=event.kind.value,
        name=event.name,
        severity=event.severity.value,
        occurred_at=_time(event.occurred_at),
    )
    correlation = event.correlation
    if correlation is not None:
        if correlation.trace_id is not None and correlation.trace_id in trace_labels:
            entry["trace"] = trace_labels[correlation.trace_id]
        parent = None if correlation.parent_event_id is None else str(correlation.parent_event_id)
        if parent is not None and parent in event_labels:
            entry["parent"] = event_labels[parent]
    if finding_labels:
        entry["findings"] = list(finding_labels)
    entry.update(_payload_fields(event))
    attributes = sorted(event.attributes.items())
    if attributes:
        entry["attributes"] = {
            name: _cut(value, MAX_ATTRIBUTE_CHARS) if isinstance(value, str) else value
            for name, value in attributes[:MAX_ATTRIBUTES]
        }
    if len(attributes) > MAX_ATTRIBUTES:
        entry["attributes_omitted"] = len(attributes) - MAX_ATTRIBUTES
    described: dict[str, object] = {
        "kind": "event",
        "id": str(event.event_id),
        "name": event.name,
        "event_kind": event.kind.value,
        "severity": event.severity.value,
        "device_id": event.source.device_id,
        "occurred_at": _time(event.occurred_at),
        "stored": True,
    }
    return entry, described


def _payload_fields(event: Event) -> dict[str, object]:
    payload = event.payload
    fields: dict[str, object] = {}
    if isinstance(payload, TelemetryPayload):
        fields["metric"] = payload.metric
        fields["value"] = payload.value
        if payload.unit is not None:
            fields["unit"] = payload.unit
    elif isinstance(payload, LogPayload):
        fields["message"] = _cut(payload.message, MAX_MESSAGE_CHARS)
        if payload.logger is not None:
            fields["logger"] = payload.logger
        exception = payload.exception
        if exception is not None:
            described: dict[str, object] = {"type": exception.type}
            if exception.message is not None:
                described["message"] = _cut(exception.message, MAX_EXCEPTION_CHARS)
            fields["exception"] = described
    elif isinstance(payload, SecurityPayload):
        fields["category"] = payload.category.value
        fields["action"] = payload.action
        fields["outcome"] = payload.outcome.value
        if payload.actor is not None:
            fields["actor"] = payload.actor
        if payload.target is not None:
            fields["target"] = payload.target
    return fields


def _gone_entry(label: str, snapshot: EventSnapshot) -> tuple[dict[str, object], dict[str, object]]:
    """The brief's entry for a cited event that is no longer stored, from its snapshot."""
    entry: dict[str, object] = {
        "label": label,
        "device_id": snapshot.device_id,
        "kind": snapshot.kind.value,
        "name": snapshot.name,
        "severity": snapshot.severity.value,
        "occurred_at": _moment(snapshot.occurred_at_us),
        "stored": False,
    }
    described: dict[str, object] = {
        "kind": "event",
        "id": snapshot.event_id,
        "name": snapshot.name,
        "event_kind": snapshot.kind.value,
        "severity": snapshot.severity.value,
        "device_id": snapshot.device_id,
        "occurred_at": _moment(snapshot.occurred_at_us),
        "stored": False,
    }
    return entry, described


def _hypothesis_entry(
    label: str,
    hypothesis: Hypothesis,
    finding_labels: Mapping[str, str],
    event_labels: Mapping[str, str],
    trace_labels: Mapping[str, str],
) -> dict[str, object]:
    entry: dict[str, object] = {
        "label": label,
        "basis": hypothesis.basis.value,
        "basis_meaning": BASIS_MEANINGS[hypothesis.basis],
    }
    relation = hypothesis.relation
    if relation is not None:
        rule: dict[str, object] = {"title": relation.title}
        if relation.description:
            rule["description"] = _cut(relation.description, MAX_DESCRIPTION_CHARS)
        entry["rule"] = rule
    if hypothesis.trace_id is not None and hypothesis.trace_id in trace_labels:
        entry["trace"] = trace_labels[hypothesis.trace_id]
    cause_finding = hypothesis.cause_finding_id
    if cause_finding is not None and cause_finding in finding_labels:
        entry["cause_finding"] = finding_labels[cause_finding]
    cause_event = hypothesis.cause_event
    if cause_event is not None and cause_event.event_id in event_labels:
        entry["cause_event"] = event_labels[cause_event.event_id]
    entry["effect_findings"] = [
        finding_labels[f] for f in hypothesis.effect_finding_ids if f in finding_labels
    ]
    entry["evidence"] = [
        event_labels[e] for e in hypothesis.evidence_event_ids if e in event_labels
    ]
    return entry


def hypothesis_document(rank: int, hypothesis: Hypothesis) -> dict[str, object]:
    """A hypothesis in the shape of the HTTP API's hypotheses (JSON-compatible)."""
    event = hypothesis.cause_event
    relation = hypothesis.relation
    return {
        "rank": rank,
        "basis": hypothesis.basis.value,
        "relation": None
        if relation is None
        else {
            "rule_id": relation.rule_id,
            "title": relation.title,
            "description": relation.description,
        },
        "trace_id": hypothesis.trace_id,
        "cause_finding_id": hypothesis.cause_finding_id,
        "cause_event": None
        if event is None
        else {
            "event_id": event.event_id,
            "device_id": event.device_id,
            "kind": event.kind.value,
            "name": event.name,
            "severity": event.severity.value,
            "occurred_at": _moment(event.occurred_at_us),
        },
        "effect_finding_ids": list(hypothesis.effect_finding_ids),
        "evidence_event_ids": list(hypothesis.evidence_event_ids),
    }


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _time(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _moment(microseconds: int) -> str:
    return _time(_EPOCH + timedelta(microseconds=microseconds))
