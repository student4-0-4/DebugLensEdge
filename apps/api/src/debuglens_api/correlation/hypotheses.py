"""Root-cause hypotheses: deterministic, ranked, and citing their evidence (ADR-013).

A hypothesis names a suspected cause (a finding, an event, or both), the
findings it may explain, and the evidence events it rests on. Three bases,
from strongest to weakest:

- ``declared``: a hypothesis rule says that findings of one rule can cause
  findings of another, and the incident holds such a pair in the right order;
- ``trace``: within a trace of the incident's evidence, the earliest event of
  severity warning or higher came before the findings' evidence in the trace;
- ``time``: the incident's earliest finding started before the others.

Hypotheses are advice for people; nothing acts on them.
"""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from debuglens import EventKind, Severity
from debuglens_api.rules.model import HypothesisRule
from debuglens_api.storage.base import EventSnapshot, MemberFinding

MAX_HYPOTHESES: Final = 20
"""Hypotheses kept per incident at most, strongest first."""

MAX_CITED_EVENTS: Final = 50
"""Evidence events one hypothesis cites at most."""

_MICROSECONDS: Final = 1_000_000
_SEVERITY_ORDER: Final = tuple(Severity)
_TRACE_ID: Final = re.compile(r"[0-9a-f]{32}")
_UUID: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class Basis(StrEnum):
    """What a hypothesis rests on, from strongest to weakest."""

    DECLARED = "declared"
    TRACE = "trace"
    TIME = "time"


@dataclass(frozen=True, slots=True)
class TraceFacts:
    """What correlation knows about one trace of an incident's evidence.

    Attributes:
        trace_id: The W3C trace id.
        first_failure: The trace's earliest event of severity warning or
            higher, from one correlation window before the incident on.
        evidence: The incident's findings with evidence in the trace, each with
            its earliest evidence event there.
    """

    trace_id: str
    first_failure: EventSnapshot | None
    evidence: tuple[tuple[str, EventSnapshot], ...]


@dataclass(frozen=True, slots=True)
class Relation:
    """The hypothesis rule behind a declared hypothesis, as it was when proposed."""

    rule_id: str
    title: str
    description: str | None


@dataclass(frozen=True, slots=True)
class Hypothesis:
    """A suspected cause of some of an incident's findings.

    Attributes:
        basis: What the hypothesis rests on.
        cause_finding_id: The finding suspected as the cause, if any.
        cause_event: The event that marks the cause: the cause finding's first
            evidence event, or the first failure of a trace.
        effect_finding_ids: The findings the cause may explain, earliest first.
        evidence_event_ids: The events the hypothesis cites.
        relation: The hypothesis rule, for ``declared`` hypotheses.
        trace_id: The trace, for ``trace`` hypotheses.
    """

    basis: Basis
    cause_finding_id: str | None
    cause_event: EventSnapshot | None
    effect_finding_ids: tuple[str, ...]
    evidence_event_ids: tuple[str, ...]
    relation: Relation | None = None
    trace_id: str | None = None

    def to_json(self) -> str:
        """The stored form: a JSON document."""
        event = self.cause_event
        return json.dumps(
            {
                "basis": self.basis.value,
                "relation": None
                if self.relation is None
                else {
                    "rule_id": self.relation.rule_id,
                    "title": self.relation.title,
                    "description": self.relation.description,
                },
                "trace_id": self.trace_id,
                "cause": {
                    "finding_id": self.cause_finding_id,
                    "event": None
                    if event is None
                    else {
                        "event_id": event.event_id,
                        "device_id": event.device_id,
                        "kind": event.kind.value,
                        "name": event.name,
                        "severity": event.severity.value,
                        "occurred_at_us": event.occurred_at_us,
                    },
                },
                "effects": list(self.effect_finding_ids),
                "evidence": list(self.evidence_event_ids),
            },
            separators=(",", ":"),
            ensure_ascii=False,
        )

    @classmethod
    def from_json(cls, text: str) -> "Hypothesis":
        """Read a hypothesis from its stored form.

        Raises:
            ValueError: If ``text`` is not a stored hypothesis.
        """
        data = _object(json.loads(text))
        cause = _object(data["cause"])
        relation = data.get("relation")
        event = cause.get("event")
        trace_id = data.get("trace_id")
        cause_finding = cause.get("finding_id")
        return cls(
            basis=Basis(_text(data["basis"])),
            cause_finding_id=None if cause_finding is None else _text(cause_finding),
            cause_event=None if event is None else _snapshot(_object(event)),
            effect_finding_ids=_texts(data["effects"]),
            evidence_event_ids=_texts(data["evidence"]),
            relation=None if relation is None else _relation(_object(relation)),
            trace_id=None if trace_id is None else _text(trace_id),
        )


def _object(value: object) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")  # noqa: TRY004 (a format error)
    return value


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("expected text")  # noqa: TRY004 (a format error)
    return value


def _texts(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError("expected a list")  # noqa: TRY004 (a format error)
    return tuple(_text(item) for item in value)


def _snapshot(data: Mapping[str, object]) -> EventSnapshot:
    occurred = data["occurred_at_us"]
    if isinstance(occurred, bool) or not isinstance(occurred, int):
        raise ValueError("expected a time in microseconds")  # noqa: TRY004 (a format error)
    return EventSnapshot(
        event_id=_text(data["event_id"]),
        device_id=_text(data["device_id"]),
        kind=EventKind(_text(data["kind"])),
        name=_text(data["name"]),
        severity=Severity(_text(data["severity"])),
        occurred_at_us=occurred,
    )


def _relation(data: Mapping[str, object]) -> Relation:
    description = data.get("description")
    return Relation(
        rule_id=_text(data["rule_id"]),
        title=_text(data["title"]),
        description=None if description is None else _text(description),
    )


def highest_severity(severities: Iterable[Severity]) -> Severity:
    """The most severe of ``severities`` (``debug`` for none)."""
    return max(severities, key=_SEVERITY_ORDER.index, default=Severity.DEBUG)


def references_of(document: str) -> tuple[str | None, str | None]:
    """The trace id and the parent event id that a stored event document carries."""
    try:
        data: object = json.loads(document)
    except ValueError:
        return None, None
    correlation = data.get("correlation") if isinstance(data, dict) else None
    if not isinstance(correlation, dict):
        return None, None
    trace_id = correlation.get("trace_id")
    parent_id = correlation.get("parent_event_id")
    return (
        trace_id if isinstance(trace_id, str) and _TRACE_ID.fullmatch(trace_id) else None,
        parent_id if isinstance(parent_id, str) and _UUID.fullmatch(parent_id) else None,
    )


def propose_hypotheses(
    findings: Sequence[MemberFinding],
    traces: Sequence[TraceFacts],
    relations: Sequence[HypothesisRule],
) -> list[Hypothesis]:
    """The hypotheses for an incident, strongest first.

    Args:
        findings: The incident's findings, earliest ``first_seen`` first.
        traces: What is known about the traces of the incident's evidence.
        relations: The loaded hypothesis rules.

    Returns:
        At most :data:`MAX_HYPOTHESES` hypotheses: declared ones first, then
        trace ones, then the time one; within a basis, by the cause's time.
    """
    declared = _declared(findings, relations)
    traced = _traced(findings, traces)
    timed = _timed(findings, [*declared, *traced])
    return [*declared, *traced, *timed][:MAX_HYPOTHESES]


def _start(finding: MemberFinding) -> tuple[int, str]:
    return finding.first_seen_us, finding.finding_id


def _moment(event: EventSnapshot) -> tuple[int, str]:
    return event.occurred_at_us, event.event_id


def _cited(*events: EventSnapshot | None) -> tuple[str, ...]:
    """Event ids of ``events`` that are known, without repeats, at most :data:`MAX_CITED_EVENTS`."""
    ids = dict.fromkeys(event.event_id for event in events if event is not None)
    return tuple(ids)[:MAX_CITED_EVENTS]


def _declared(
    findings: Sequence[MemberFinding], relations: Sequence[HypothesisRule]
) -> list[Hypothesis]:
    hypotheses: list[tuple[tuple[int, str], str, Hypothesis]] = []
    for relation in relations:
        causes = [finding for finding in findings if finding.rule_id == relation.cause]
        effects = [finding for finding in findings if finding.rule_id == relation.effect]
        delay = relation.max_delay_seconds * _MICROSECONDS
        explained: dict[str, list[MemberFinding]] = {}
        for effect in effects:
            candidates = [
                cause
                for cause in causes
                if (not relation.same_device or cause.device_id == effect.device_id)
                and cause.first_seen_us <= effect.first_seen_us <= cause.last_seen_us + delay
            ]
            if candidates:  # the closest preceding cause explains the effect
                closest = max(candidates, key=_start)
                explained.setdefault(closest.finding_id, []).append(effect)
        for cause in causes:
            if cause.finding_id not in explained:
                continue
            caused = sorted(explained[cause.finding_id], key=_start)
            hypothesis = Hypothesis(
                basis=Basis.DECLARED,
                cause_finding_id=cause.finding_id,
                cause_event=cause.first_event,
                effect_finding_ids=tuple(effect.finding_id for effect in caused),
                evidence_event_ids=_cited(
                    cause.first_event, *(effect.first_event for effect in caused)
                ),
                relation=Relation(relation.rule_id, relation.title, relation.description),
            )
            hypotheses.append((_start(cause), relation.rule_id, hypothesis))
    return [hypothesis for *_, hypothesis in sorted(hypotheses, key=lambda item: item[:2])]


def _traced(findings: Sequence[MemberFinding], traces: Sequence[TraceFacts]) -> list[Hypothesis]:
    members = {finding.finding_id for finding in findings}
    hypotheses: list[tuple[tuple[int, str], str, Hypothesis]] = []
    for facts in traces:
        failure = facts.first_failure
        if failure is None:
            continue
        evidence = sorted(
            ((finding_id, event) for finding_id, event in facts.evidence if finding_id in members),
            key=lambda item: (_moment(item[1]), item[0]),
        )
        causes = [
            finding_id for finding_id, event in evidence if event.event_id == failure.event_id
        ]
        effects = [
            (finding_id, event)
            for finding_id, event in evidence
            if _moment(event) > _moment(failure)
        ]
        if not effects:
            continue
        hypothesis = Hypothesis(
            basis=Basis.TRACE,
            cause_finding_id=causes[0] if causes else None,
            cause_event=failure,
            effect_finding_ids=tuple(finding_id for finding_id, _ in effects),
            evidence_event_ids=_cited(failure, *(event for _, event in effects)),
            trace_id=facts.trace_id,
        )
        hypotheses.append((_moment(failure), facts.trace_id, hypothesis))
    return [hypothesis for *_, hypothesis in sorted(hypotheses, key=lambda item: item[:2])]


def _timed(findings: Sequence[MemberFinding], stronger: Sequence[Hypothesis]) -> list[Hypothesis]:
    if len(findings) < 2:  # noqa: PLR2004 (a pair is the least that has an order)
        return []
    first = min(findings, key=_start)
    later = sorted(
        (finding for finding in findings if finding.first_seen_us > first.first_seen_us),
        key=_start,
    )
    if not later:
        return []
    later_ids = {finding.finding_id for finding in later}
    for hypothesis in stronger:
        if hypothesis.cause_finding_id == first.finding_id and later_ids <= set(
            hypothesis.effect_finding_ids
        ):
            return []  # a stronger hypothesis already says the same
    return [
        Hypothesis(
            basis=Basis.TIME,
            cause_finding_id=first.finding_id,
            cause_event=first.first_event,
            effect_finding_ids=tuple(finding.finding_id for finding in later),
            evidence_event_ids=_cited(first.first_event, *(f.first_event for f in later)),
        )
    ]
