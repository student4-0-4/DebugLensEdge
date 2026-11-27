"""Proposing root-cause hypotheses from an incident's findings and traces (ADR-013)."""

import json

import pytest

from debuglens import EventKind, Severity
from debuglens_api.correlation.hypotheses import (
    MAX_CITED_EVENTS,
    MAX_HYPOTHESES,
    Basis,
    Hypothesis,
    Relation,
    TraceFacts,
    highest_severity,
    propose_hypotheses,
    references_of,
)
from debuglens_api.rules.model import HypothesisRule
from debuglens_api.storage.base import EventSnapshot, MemberFinding

SECOND = 1_000_000
TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
PARENT = "0193f0c2-8e21-7f40-a1b2-c3d4e5f6a7b8"


def event(event_id: str, seconds: float, *, device_id: str = "node-1") -> EventSnapshot:
    return EventSnapshot(
        event_id=event_id,
        device_id=device_id,
        kind=EventKind.LOG,
        name=f"event.{event_id}",
        severity=Severity.WARNING,
        occurred_at_us=int(seconds * SECOND),
    )


def finding(
    finding_id: str,
    rule_id: str,
    start: float,
    end: float | None = None,
    *,
    device_id: str = "node-1",
) -> MemberFinding:
    return MemberFinding(
        finding_id=finding_id,
        rule_id=rule_id,
        title=rule_id.title(),
        severity=Severity.ERROR,
        device_id=device_id,
        first_seen_us=int(start * SECOND),
        last_seen_us=int((start if end is None else end) * SECOND),
        first_event=event(f"e-{finding_id}", start, device_id=device_id),
    )


HEAT_CAUSES_ERRORS = HypothesisRule(
    rule_id="heat-causes-errors",
    title="Heat causes errors",
    cause="heat",
    effect="errors",
    description="Hot electronics fail.",
    max_delay_seconds=600,
)


def bases(hypotheses: list[Hypothesis]) -> list[Basis]:
    return [hypothesis.basis for hypothesis in hypotheses]


# -- declared relations ----------------------------------------------------------


def test_a_declared_relation_names_cause_effects_and_evidence() -> None:
    heat, errors = finding("f1", "heat", 0, 100), finding("f2", "errors", 200)

    [declared] = propose_hypotheses([heat, errors], [], [HEAT_CAUSES_ERRORS])

    assert declared == Hypothesis(
        basis=Basis.DECLARED,
        cause_finding_id="f1",
        cause_event=heat.first_event,
        effect_finding_ids=("f2",),
        evidence_event_ids=("e-f1", "e-f2"),
        relation=Relation("heat-causes-errors", "Heat causes errors", "Hot electronics fail."),
    )


@pytest.mark.parametrize(
    ("effect_start", "expected"),
    [
        (0, True),  # at the same time as the cause
        (700, True),  # exactly max_delay_seconds after the cause was last seen
        (701, False),  # later than that
        (-1, False),  # before the cause
    ],
)
def test_the_effect_must_follow_the_cause_within_the_delay(
    effect_start: float, expected: bool
) -> None:
    heat, errors = finding("f1", "heat", 0, 100), finding("f2", "errors", effect_start)

    proposed = propose_hypotheses([heat, errors], [], [HEAT_CAUSES_ERRORS])

    assert (Basis.DECLARED in bases(proposed)) is expected


def test_a_relation_on_the_same_device_ignores_other_devices() -> None:
    heat = finding("f1", "heat", 0)
    errors = finding("f2", "errors", 10, device_id="node-2")
    everywhere = HypothesisRule("anywhere", "Anywhere", "heat", "errors", same_device=False)

    assert Basis.DECLARED not in bases(propose_hypotheses([heat, errors], [], [HEAT_CAUSES_ERRORS]))
    assert Basis.DECLARED in bases(propose_hypotheses([heat, errors], [], [everywhere]))


def test_each_effect_is_explained_by_its_closest_preceding_cause() -> None:
    early, late = finding("f1", "heat", 0), finding("f2", "heat", 100)
    first, second = finding("f3", "errors", 150), finding("f4", "errors", 50)

    proposed = propose_hypotheses([early, second, late, first], [], [HEAT_CAUSES_ERRORS])

    declared = [h for h in proposed if h.basis is Basis.DECLARED]
    assert [(h.cause_finding_id, h.effect_finding_ids) for h in declared] == [
        ("f1", ("f4",)),
        ("f2", ("f3",)),
    ]


# -- trace order ------------------------------------------------------------------


def test_the_first_failure_in_a_trace_may_explain_later_findings() -> None:
    errors, heat = finding("f1", "errors", 10), finding("f2", "heat", 20)
    failure = event("stalled", 5, device_id="node-2")
    facts = TraceFacts(
        trace_id=TRACE,
        first_failure=failure,
        evidence=(("f1", event("e1", 10)), ("f2", event("e2", 20))),
    )

    [traced, _] = propose_hypotheses([errors, heat], [facts], [])

    assert traced == Hypothesis(
        basis=Basis.TRACE,
        cause_finding_id=None,
        cause_event=failure,
        effect_finding_ids=("f1", "f2"),
        evidence_event_ids=("stalled", "e1", "e2"),
        trace_id=TRACE,
    )


def test_a_first_failure_that_is_evidence_names_its_finding() -> None:
    errors, heat = finding("f1", "errors", 10), finding("f2", "heat", 20)
    failure = event("e1", 10)
    facts = TraceFacts(TRACE, failure, (("f1", failure), ("f2", event("e2", 20))))

    traced = propose_hypotheses([errors, heat], [facts], [])[0]

    assert (traced.cause_finding_id, traced.effect_finding_ids) == ("f1", ("f2",))


@pytest.mark.parametrize(
    "facts",
    [
        TraceFacts(TRACE, None, (("f1", event("e1", 10)),)),  # no failure in the trace
        TraceFacts(TRACE, event("late", 30), (("f1", event("e1", 10)),)),  # failure came later
        TraceFacts(TRACE, event("e1", 10), (("f1", event("e1", 10)),)),  # nothing else to explain
        TraceFacts(TRACE, event("x", 5), (("gone", event("e9", 10)),)),  # not this incident's
    ],
)
def test_a_trace_without_a_preceding_failure_proposes_nothing(facts: TraceFacts) -> None:
    assert propose_hypotheses([finding("f1", "errors", 10)], [facts], []) == []


# -- time order ----------------------------------------------------------------------


def test_the_earliest_finding_is_the_weakest_hypothesis() -> None:
    first, second, third = finding("f1", "a", 0), finding("f2", "b", 10), finding("f3", "c", 20)

    [timed] = propose_hypotheses([second, first, third], [], [])

    assert (timed.basis, timed.cause_finding_id, timed.effect_finding_ids) == (
        Basis.TIME,
        "f1",
        ("f2", "f3"),
    )
    assert timed.evidence_event_ids == ("e-f1", "e-f2", "e-f3")


def test_findings_that_start_together_have_no_time_order() -> None:
    assert propose_hypotheses([finding("f1", "a", 0), finding("f2", "b", 0)], [], []) == []
    assert propose_hypotheses([finding("f1", "a", 0)], [], []) == []


def test_time_order_is_left_out_when_a_stronger_hypothesis_says_the_same() -> None:
    heat, errors = finding("f1", "heat", 0), finding("f2", "errors", 10)
    other = finding("f3", "other", 20)

    assert bases(propose_hypotheses([heat, errors], [], [HEAT_CAUSES_ERRORS])) == [Basis.DECLARED]
    assert bases(propose_hypotheses([heat, errors, other], [], [HEAT_CAUSES_ERRORS])) == [
        Basis.DECLARED,
        Basis.TIME,
    ]


# -- ranking and limits ------------------------------------------------------------------


def test_hypotheses_are_ranked_by_basis() -> None:
    heat, errors = finding("f1", "heat", 10), finding("f2", "errors", 20)
    unrelated = finding("f0", "other", 0)
    facts = TraceFacts(TRACE, event("x", 5), (("f2", event("e2", 20)),))

    proposed = propose_hypotheses([unrelated, heat, errors], [facts], [HEAT_CAUSES_ERRORS])

    assert bases(proposed) == [Basis.DECLARED, Basis.TRACE, Basis.TIME]


def test_the_number_of_hypotheses_and_citations_is_bounded() -> None:
    errors = finding("f0", "errors", 1000)
    traces = [
        TraceFacts(f"{index:032x}", event(f"x{index}", index), (("f0", event("e0", 1000)),))
        for index in range(1, MAX_HYPOTHESES + 5)
    ]
    later = [finding(f"f{index}", "later", 2000 + index) for index in range(1, 80)]

    proposed = propose_hypotheses([errors, *later], traces, [])

    assert len(proposed) == MAX_HYPOTHESES
    timed = propose_hypotheses([errors, *later], [], [])[0]
    assert len(timed.effect_finding_ids) == 79
    assert len(timed.evidence_event_ids) == MAX_CITED_EVENTS


# -- stored form and helpers ----------------------------------------------------------------


def test_hypotheses_survive_their_stored_form() -> None:
    heat, errors = finding("f1", "heat", 0), finding("f2", "errors", 10)
    facts = TraceFacts(TRACE, event("x", -5), (("f1", event("e1", 0)),))

    for hypothesis in propose_hypotheses([heat, errors], [facts], [HEAT_CAUSES_ERRORS]):
        assert Hypothesis.from_json(hypothesis.to_json()) == hypothesis


@pytest.mark.parametrize(
    "document",
    [
        "[]",
        '{"basis": "declared"}',
        '{"basis": "hunch", "cause": {}, "effects": [], "evidence": []}',
        '{"basis": "time", "cause": {"finding_id": 7}, "effects": [], "evidence": []}',
        '{"basis": "time", "cause": {"event": {"event_id": "x"}}, "effects": [], "evidence": []}',
    ],
)
def test_an_unreadable_stored_hypothesis_is_refused(document: str) -> None:
    with pytest.raises((ValueError, KeyError)):
        Hypothesis.from_json(document)


@pytest.mark.parametrize(
    ("correlation", "expected"),
    [
        ({"trace_id": TRACE, "parent_event_id": PARENT}, (TRACE, PARENT)),
        ({"trace_id": TRACE.upper()}, (None, None)),
        ({"trace_id": "0" * 31}, (None, None)),
        ({"parent_event_id": "not-a-uuid"}, (None, None)),
        ({"span_id": "00f067aa0ba902b7"}, (None, None)),
        (None, (None, None)),
        ("text", (None, None)),
    ],
)
def test_references_are_read_from_stored_documents(
    correlation: object, expected: tuple[str | None, str | None]
) -> None:
    document = json.dumps({"name": "x", "correlation": correlation})

    assert references_of(document) == expected


def test_references_of_something_else_are_none() -> None:
    assert references_of("not json") == (None, None)
    assert references_of("[1, 2]") == (None, None)


def test_the_highest_severity_wins() -> None:
    assert (
        highest_severity({Severity.NOTICE, Severity.CRITICAL, Severity.INFO}) is Severity.CRITICAL
    )
    assert highest_severity(set()) is Severity.DEBUG
