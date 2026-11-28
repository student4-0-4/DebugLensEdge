"""Anomaly detectors, as loaded from the ``[[anomalies]]`` tables of rule files (ADR-019)."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from debuglens import Event, Severity, TelemetryPayload

DEFAULT_SEVERITY: Final = Severity.NOTICE
ALLOWED_SEVERITIES: Final = (Severity.INFO, Severity.NOTICE, Severity.WARNING)
"""A statistical deviation alone never reaches ``error``: those severities stay
with rules that recognize failures and security events."""

DEFAULT_BASELINE_SAMPLES: Final = 60
DEFAULT_MIN_SAMPLES: Final = 20
DEFAULT_THRESHOLD: Final = 3.5
DEFAULT_ALPHA: Final = 0.1
DEFAULT_WINDOW_SECONDS: Final = 900


class Method(StrEnum):
    """How a reading is compared with its baseline."""

    MAD = "mad"
    """Rolling median and median absolute deviation: robust against outliers."""

    EWMA = "ewma"
    """Exponentially weighted moving average and deviation: follows recent readings."""


class Direction(StrEnum):
    """Which deviations count."""

    ABOVE = "above"
    BELOW = "below"
    BOTH = "both"


@dataclass(frozen=True, slots=True)
class AnomalyDetector:
    """One anomaly detector of a rule file.

    Attributes:
        rule_id: Unique id, shared with the rules' namespace of ids.
        title: Short human-readable name; findings carry it.
        metric: The telemetry metric it watches (``payload.metric``).
        severity: Severity of its findings: ``info``, ``notice``, or ``warning``.
        method: ``mad`` or ``ewma``.
        baseline_samples: How many of the device's latest readings form the
            baseline.
        min_samples: Readings the baseline needs before any verdict (cold
            start); until then, readings only build the baseline.
        threshold: Deviation, in units of the baseline's scale, above which a
            reading is anomalous.
        direction: Whether readings above, below, or on both sides count.
        min_deviation: Smallest absolute deviation from the baseline's center
            that can be anomalous, in the metric's unit.
        alpha: Smoothing factor of ``ewma``: the weight of each newer reading.
        max_age_seconds: Readings older than this, before the new one, leave
            the baseline; None keeps them until they are replaced.
        window_seconds: Anomalies of one device closer than this (by
            ``occurred_at``) form one finding.
        unit: Only readings in this unit, when set.
        name: Only events of this name, when set.
        component: Only events of this source component, when set.
        description: Optional explanation for operators.
        enabled: Disabled detectors are listed but not evaluated.
        source: Name of the rule file.
    """

    rule_id: str
    title: str
    metric: str
    severity: Severity = DEFAULT_SEVERITY
    method: Method = Method.MAD
    baseline_samples: int = DEFAULT_BASELINE_SAMPLES
    min_samples: int = DEFAULT_MIN_SAMPLES
    threshold: float = DEFAULT_THRESHOLD
    direction: Direction = Direction.BOTH
    min_deviation: float = 0.0
    alpha: float = DEFAULT_ALPHA
    max_age_seconds: int | None = None
    window_seconds: int = DEFAULT_WINDOW_SECONDS
    unit: str | None = None
    name: str | None = None
    component: str | None = None
    description: str | None = None
    enabled: bool = True
    source: str = ""

    def reading(self, event: Event) -> float | None:
        """The value this detector watches in ``event``, or None if it does not apply."""
        payload = event.payload
        if not isinstance(payload, TelemetryPayload) or payload.metric != self.metric:
            return None
        if self.unit is not None and payload.unit != self.unit:
            return None
        if self.name is not None and event.name != self.name:
            return None
        if self.component is not None and event.source.component != self.component:
            return None
        return float(payload.value)
