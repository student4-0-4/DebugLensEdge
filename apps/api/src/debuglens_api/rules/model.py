"""Detection rules: the rule model and how a rule matches an event (ADR-012).

A rule is data: conditions on event fields, the severity of the findings it
produces, and how many matching events from one device must occur within a
time window. Rules never execute code, and no condition uses a regular
expression, so matching stays fast on hostile event text. Hypothesis rules,
also data, declare that one rule's findings can cause another's (ADR-013).
"""

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from debuglens import (
    Event,
    EventKind,
    LogPayload,
    SecurityCategory,
    SecurityOutcome,
    SecurityPayload,
    Severity,
    TelemetryPayload,
)
from debuglens_api.anomalies.model import AnomalyDetector

Scalar = str | int | float | bool
"""A value that conditions compare: event fields and attribute values are scalars."""

ATTRIBUTE_PREFIX: Final = "attributes."
"""Conditions on attributes name their field ``attributes.<attribute name>``."""

DEFAULT_WINDOW_SECONDS: Final = 300

DEFAULT_MAX_DELAY_SECONDS: Final = 1800
"""Default longest delay between a declared cause and its effect (ADR-013)."""


class Operator(StrEnum):
    """How a condition compares an event's value with the rule's value."""

    EQUALS = "equals"
    ONE_OF = "one_of"
    NONE_OF = "none_of"
    CONTAINS = "contains"
    STARTS_WITH = "starts_with"
    ABOVE = "above"
    AT_LEAST = "at_least"
    BELOW = "below"
    AT_MOST = "at_most"


LIST_OPERATORS: Final = frozenset({Operator.ONE_OF, Operator.NONE_OF})
TEXT_OPERATORS: Final = frozenset({Operator.CONTAINS, Operator.STARTS_WITH})
ORDER_OPERATORS: Final = frozenset(
    {Operator.ABOVE, Operator.AT_LEAST, Operator.BELOW, Operator.AT_MOST}
)
_EQUALITY_OPERATORS: Final = frozenset({Operator.EQUALS}) | LIST_OPERATORS


class ValueKind(StrEnum):
    """What an event field holds, which decides the operators that apply to it."""

    TEXT = "text"
    CHOICE = "choice"
    SEVERITY = "severity"
    NUMBER = "number"
    ANY = "any"  # attributes: text, numbers, or booleans


OPERATORS_BY_KIND: Final[Mapping[ValueKind, frozenset[Operator]]] = {
    ValueKind.TEXT: _EQUALITY_OPERATORS | TEXT_OPERATORS,
    ValueKind.CHOICE: _EQUALITY_OPERATORS,
    ValueKind.SEVERITY: _EQUALITY_OPERATORS | {Operator.AT_LEAST, Operator.AT_MOST},
    ValueKind.NUMBER: _EQUALITY_OPERATORS | ORDER_OPERATORS,
    ValueKind.ANY: frozenset(Operator),
}


@dataclass(frozen=True, slots=True)
class EventField:
    """A field of an event that rules can test."""

    name: str
    kind: ValueKind
    read: Callable[[Event], Scalar | None]
    choices: frozenset[str] = frozenset()


def _telemetry(event: Event) -> TelemetryPayload | None:
    return event.payload if isinstance(event.payload, TelemetryPayload) else None


def _log(event: Event) -> LogPayload | None:
    return event.payload if isinstance(event.payload, LogPayload) else None


def _security(event: Event) -> SecurityPayload | None:
    return event.payload if isinstance(event.payload, SecurityPayload) else None


def _metric(event: Event) -> str | None:
    payload = _telemetry(event)
    return None if payload is None else payload.metric


def _value(event: Event) -> int | float | None:
    payload = _telemetry(event)
    return None if payload is None else payload.value


def _unit(event: Event) -> str | None:
    payload = _telemetry(event)
    return None if payload is None else payload.unit


def _message(event: Event) -> str | None:
    payload = _log(event)
    return None if payload is None else payload.message


def _logger(event: Event) -> str | None:
    payload = _log(event)
    return None if payload is None else payload.logger


def _exception_type(event: Event) -> str | None:
    payload = _log(event)
    return None if payload is None or payload.exception is None else payload.exception.type


def _category(event: Event) -> str | None:
    payload = _security(event)
    return None if payload is None else payload.category.value


def _action(event: Event) -> str | None:
    payload = _security(event)
    return None if payload is None else payload.action


def _outcome(event: Event) -> str | None:
    payload = _security(event)
    return None if payload is None else payload.outcome.value


def _actor(event: Event) -> str | None:
    payload = _security(event)
    return None if payload is None else payload.actor


def _target(event: Event) -> str | None:
    payload = _security(event)
    return None if payload is None else payload.target


FIELDS: Final[Mapping[str, EventField]] = {
    field.name: field
    for field in (
        EventField(
            "kind", ValueKind.CHOICE, lambda e: e.kind.value, frozenset(k.value for k in EventKind)
        ),
        EventField("name", ValueKind.TEXT, lambda e: e.name),
        EventField("severity", ValueKind.SEVERITY, lambda e: e.severity.value),
        EventField("device_id", ValueKind.TEXT, lambda e: e.source.device_id),
        EventField("component", ValueKind.TEXT, lambda e: e.source.component),
        EventField("metric", ValueKind.TEXT, _metric),
        EventField("value", ValueKind.NUMBER, _value),
        EventField("unit", ValueKind.TEXT, _unit),
        EventField("message", ValueKind.TEXT, _message),
        EventField("logger", ValueKind.TEXT, _logger),
        EventField("exception_type", ValueKind.TEXT, _exception_type),
        EventField(
            "category", ValueKind.CHOICE, _category, frozenset(c.value for c in SecurityCategory)
        ),
        EventField("action", ValueKind.TEXT, _action),
        EventField(
            "outcome", ValueKind.CHOICE, _outcome, frozenset(o.value for o in SecurityOutcome)
        ),
        EventField("actor", ValueKind.TEXT, _actor),
        EventField("target", ValueKind.TEXT, _target),
    )
}
"""Every event field that rules can test, by the name rules use for it."""

_SEVERITY_RANK: Final = {severity.value: rank for rank, severity in enumerate(Severity)}


def read_field(event: Event, field: str) -> Scalar | None:
    """The value of ``field`` in ``event``, or None when the event has no such value."""
    if field.startswith(ATTRIBUTE_PREFIX):
        return event.attributes.get(field.removeprefix(ATTRIBUTE_PREFIX))
    return FIELDS[field].read(event)


def _same(left: Scalar, right: Scalar) -> bool:
    # Booleans, text, and numbers never equal each other (in Python, True == 1).
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, str) or isinstance(right, str):
        return isinstance(left, str) and isinstance(right, str) and left == right
    return left == right


def _rank(value: Scalar, *, severity: bool) -> float | None:
    if severity:
        return _SEVERITY_RANK.get(value) if isinstance(value, str) else None
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value if math.isfinite(value) else None


_ORDER_TESTS: Final[Mapping[Operator, Callable[[float, float], bool]]] = {
    Operator.ABOVE: lambda actual, limit: actual > limit,
    Operator.AT_LEAST: lambda actual, limit: actual >= limit,
    Operator.BELOW: lambda actual, limit: actual < limit,
    Operator.AT_MOST: lambda actual, limit: actual <= limit,
}


def compare(
    operator: Operator,
    actual: Scalar,
    expected: Scalar | tuple[Scalar, ...],
    *,
    severity: bool = False,
) -> bool:
    """Whether ``actual`` passes ``operator`` with the rule's ``expected`` value.

    ``severity`` orders text values by severity instead of comparing numbers.
    A value of the wrong type never passes.
    """
    if isinstance(expected, tuple):
        found = any(_same(actual, item) for item in expected)
        return found if operator is Operator.ONE_OF else not found
    if operator is Operator.EQUALS:
        return _same(actual, expected)
    if operator in TEXT_OPERATORS:
        if not isinstance(actual, str) or not isinstance(expected, str):
            return False
        return expected in actual if operator is Operator.CONTAINS else actual.startswith(expected)
    actual_rank = _rank(actual, severity=severity)
    expected_rank = _rank(expected, severity=severity)
    if actual_rank is None or expected_rank is None:
        return False
    return _ORDER_TESTS[operator](actual_rank, expected_rank)


@dataclass(frozen=True, slots=True)
class Condition:
    """One test of an event; a rule matches an event when all its conditions hold.

    Attributes:
        field: A key of :data:`FIELDS`, or ``attributes.<name>``.
        operator: How to compare.
        value: The rule's value; a tuple for ``one_of`` and ``none_of``.
    """

    field: str
    operator: Operator
    value: Scalar | tuple[Scalar, ...]

    def holds(self, event: Event) -> bool:
        """Whether ``event`` passes this condition. An absent value never does."""
        actual = read_field(event, self.field)
        if actual is None:
            return False
        return compare(self.operator, actual, self.value, severity=self.field == "severity")


@dataclass(frozen=True, slots=True)
class Rule:
    """A detection rule, as loaded from a rule file.

    Attributes:
        rule_id: Unique id, such as ``auth.repeated-failures``.
        title: Short human-readable name; findings carry it.
        severity: Severity of the findings this rule produces.
        conditions: All must hold for an event to match.
        description: Optional explanation for operators.
        enabled: Disabled rules are listed but not evaluated.
        threshold: Matching events from one device needed within the window.
        window_seconds: Matching events closer than this (by ``occurred_at``)
            count towards the threshold and are grouped into one finding.
        source: Name of the rule file.
    """

    rule_id: str
    title: str
    severity: Severity
    conditions: tuple[Condition, ...]
    description: str | None = None
    enabled: bool = True
    threshold: int = 1
    window_seconds: int = DEFAULT_WINDOW_SECONDS
    source: str = ""

    def matches(self, event: Event) -> bool:
        """Whether every condition holds for ``event``."""
        return all(condition.holds(event) for condition in self.conditions)


@dataclass(frozen=True, slots=True)
class HypothesisRule:
    """A declared relation: one rule's findings can cause another rule's (ADR-013).

    Correlation proposes a hypothesis when an incident holds a finding of
    ``cause`` that started no later than a finding of ``effect``, and the
    effect started at most ``max_delay_seconds`` after the cause was last seen.

    Attributes:
        rule_id: Unique id; detection rules and hypothesis rules share one
            namespace of ids.
        title: Short statement of the relation; hypotheses carry it.
        cause: Id of the rule whose findings may cause the effect.
        effect: Id of the rule whose findings may be caused.
        description: Optional explanation for operators.
        max_delay_seconds: Longest time from the cause's last evidence to the
            effect's first.
        same_device: Whether cause and effect must concern the same device.
        source: Name of the rule file.
    """

    rule_id: str
    title: str
    cause: str
    effect: str
    description: str | None = None
    max_delay_seconds: int = DEFAULT_MAX_DELAY_SECONDS
    same_device: bool = True
    source: str = ""


@dataclass(frozen=True, slots=True)
class RuleFile:
    """The content of one rule file: detection rules, hypothesis rules, and anomaly detectors."""

    rules: tuple[Rule, ...] = ()
    hypotheses: tuple[HypothesisRule, ...] = ()
    anomalies: tuple[AnomalyDetector, ...] = ()


@dataclass(frozen=True, slots=True)
class RuleSet:
    """The rules loaded from the rules directory.

    Attributes:
        rules: Every detection rule, ordered by file and position in the file.
        hypotheses: Every hypothesis rule, ordered the same way.
        anomalies: Every anomaly detector (ADR-019), ordered the same way.
        directory: The rules directory; None when none is configured.
        files: Names of the rule files that were read.
    """

    rules: tuple[Rule, ...] = ()
    hypotheses: tuple[HypothesisRule, ...] = ()
    anomalies: tuple[AnomalyDetector, ...] = ()
    directory: Path | None = None
    files: tuple[str, ...] = ()

    @property
    def active(self) -> tuple[Rule, ...]:
        """The enabled rules, which are evaluated."""
        return tuple(rule for rule in self.rules if rule.enabled)

    @property
    def active_anomalies(self) -> tuple[AnomalyDetector, ...]:
        """The enabled anomaly detectors, which are evaluated."""
        return tuple(detector for detector in self.anomalies if detector.enabled)
