"""The statistics of anomaly detection: pure, deterministic functions (ADR-019).

A detector compares a new reading with its device's baseline, the latest
readings before it, oldest first:

- ``mad``: the baseline's center is its median and its scale 1.4826 times its
  median absolute deviation (MAD), which estimates the standard deviation of
  normally distributed readings while ignoring outliers. When more than half
  the readings are equal, the MAD is zero; the scale is then 1.2533 times the
  mean absolute deviation from the median.
- ``ewma``: the center is the exponentially weighted moving average and the
  scale the exponentially weighted standard deviation, with smoothing factor
  ``alpha``: newer readings weigh more.

The score is the deviation from the center in units of the scale. A reading is
anomalous when its score exceeds the threshold in a watched direction and its
deviation exceeds ``min_deviation``. When the scale is zero (every baseline
reading is equal), any deviation larger than ``min_deviation`` is anomalous,
and there is no score. Verdicts state numbers, never probabilities.
"""

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from debuglens_api.anomalies.model import AnomalyDetector, Direction, Method

MAD_CONSISTENCY: Final = 1.4826
"""Turns a median absolute deviation into an estimate of the standard deviation."""

MEAN_DEVIATION_CONSISTENCY: Final = 1.2533
"""Turns a mean absolute deviation into an estimate of the standard deviation."""

_CENTER_NAMES: Final = {Method.MAD: "median", Method.EWMA: "weighted mean"}
_SCALE_NAMES: Final = {Method.MAD: "robust deviation", Method.EWMA: "weighted deviation"}


@dataclass(frozen=True, slots=True)
class Assessment:
    """How one reading compares with its device's baseline.

    Attributes:
        method: The method that was used.
        value: The reading.
        center: The baseline's median (``mad``) or weighted mean (``ewma``).
        scale: The baseline's spread, an estimate of its standard deviation;
            0 when every baseline reading is equal.
        deviation: ``value`` minus ``center``.
        score: ``deviation`` divided by ``scale``; None when the scale is 0.
        threshold: The detector's threshold for the score.
        samples: How many baseline readings there were.
        direction: Which deviations the detector watches.
        min_deviation: The smallest deviation that can be anomalous.
        anomalous: The verdict.
    """

    method: Method
    value: float
    center: float
    scale: float
    deviation: float
    score: float | None
    threshold: float
    samples: int
    direction: Direction
    min_deviation: float
    anomalous: bool

    def to_document(self) -> dict[str, object]:
        """The assessment as JSON-compatible data, as it is stored."""
        return {
            "method": self.method.value,
            "value": self.value,
            "center": self.center,
            "scale": self.scale,
            "deviation": self.deviation,
            "score": self.score,
            "threshold": self.threshold,
            "samples": self.samples,
            "direction": self.direction.value,
            "min_deviation": self.min_deviation,
            "anomalous": self.anomalous,
        }

    def explanation(self, unit: str | None = None) -> str:
        """Why the reading is, or is not, anomalous, in one or two sentences."""
        suffix = f" {unit}" if unit else ""
        value = f"{_number(self.value)}{suffix}"
        side = "above" if self.deviation > 0 else "below"
        center = f"{_CENTER_NAMES[self.method]} of the last {self.samples} readings"
        if self.score is None:
            if not self.deviation:
                return f"The reading {value} equals the last {self.samples} readings."
            return (
                f"The reading {value} is {_number(abs(self.deviation))}{suffix} {side} the last "
                f"{self.samples} readings, which were all {_number(self.center)}{suffix}."
            )
        scale_name = _SCALE_NAMES[self.method]
        verdict = (
            f"The reading {value} is {_number(abs(self.score), 4)} {scale_name}s {side} the "
            f"{center} ({_number(self.center)}{suffix}; one {scale_name} is "
            f"{_number(self.scale, 4)}{suffix})."
        )
        watched = {
            Direction.ABOVE: "above",
            Direction.BELOW: "below",
            Direction.BOTH: "above or below",
        }[self.direction]
        rule = (
            f" Readings more than {_number(self.threshold, 4)} {scale_name}s {watched} it are "
            "anomalous"
        )
        if self.min_deviation:
            rule += f" when they also differ by more than {_number(self.min_deviation)}{suffix}"
        return f"{verdict}{rule}."


def parse_assessment(document: str) -> Assessment | None:
    """A stored assessment document, or None if it is not one (a database edited by hand)."""
    try:
        data = json.loads(document)
        score = data["score"]
        assessment = Assessment(
            method=Method(data["method"]),
            value=float(data["value"]),
            center=float(data["center"]),
            scale=float(data["scale"]),
            deviation=float(data["deviation"]),
            score=None if score is None else float(score),
            threshold=float(data["threshold"]),
            samples=int(data["samples"]),
            direction=Direction(data["direction"]),
            min_deviation=float(data["min_deviation"]),
            anomalous=bool(data["anomalous"]),
        )
    except (ValueError, TypeError, KeyError):
        return None
    numbers = (assessment.value, assessment.center, assessment.scale, assessment.deviation)
    if not all(math.isfinite(number) for number in numbers):
        return None
    return assessment


def median(values: Sequence[float]) -> float:
    """The median of at least one value."""
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def robust_baseline(values: Sequence[float]) -> tuple[float, float]:
    """The median of at least one value, and the robust estimate of their spread."""
    center = median(values)
    deviations = [abs(value - center) for value in values]
    mad = median(deviations)
    if mad > 0:
        return center, MAD_CONSISTENCY * mad
    return center, MEAN_DEVIATION_CONSISTENCY * math.fsum(deviations) / len(deviations)


def weighted_baseline(values: Sequence[float], alpha: float) -> tuple[float, float]:
    """The exponentially weighted mean and standard deviation, oldest value first.

    The mean starts at the first value with no spread; each later value moves
    the mean by ``alpha`` times its difference and updates the weighted
    variance accordingly.
    """
    mean = values[0]
    variance = 0.0
    for value in values[1:]:
        difference = value - mean
        increment = alpha * difference
        mean += increment
        variance = (1 - alpha) * (variance + difference * increment)
    return mean, math.sqrt(variance)


def assess(detector: AnomalyDetector, baseline: Sequence[float], value: float) -> Assessment | None:
    """Compare ``value`` with its baseline, oldest reading first.

    Returns:
        The assessment; None while the baseline has fewer than
        ``detector.min_samples`` readings (the cold start), or when its
        statistics are not finite numbers (readings near the float range).
    """
    if len(baseline) < max(detector.min_samples, 1):
        return None
    if detector.method is Method.MAD:
        center, scale = robust_baseline(baseline)
    else:
        center, scale = weighted_baseline(baseline, detector.alpha)
    deviation = value - center
    if not (math.isfinite(center) and math.isfinite(scale) and math.isfinite(deviation)):
        return None
    score = deviation / scale if scale > 0 else None
    return Assessment(
        method=detector.method,
        value=value,
        center=center,
        scale=scale,
        deviation=deviation,
        score=score,
        threshold=detector.threshold,
        samples=len(baseline),
        direction=detector.direction,
        min_deviation=detector.min_deviation,
        anomalous=_anomalous(detector, deviation, score),
    )


def _anomalous(detector: AnomalyDetector, deviation: float, score: float | None) -> bool:
    if detector.direction is Direction.ABOVE and deviation <= 0:
        return False
    if detector.direction is Direction.BELOW and deviation >= 0:
        return False
    if abs(deviation) <= detector.min_deviation or not deviation:
        return False
    return score is None or abs(score) > detector.threshold


def _number(value: float, digits: int = 6) -> str:
    """A number for explanations, with at most ``digits`` significant digits."""
    return format(value, f".{digits}g")
