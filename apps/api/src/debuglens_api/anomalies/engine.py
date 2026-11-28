"""Assessing telemetry readings against their devices' baselines (ADR-019).

Each step of rule evaluation (:mod:`debuglens_api.rules.engine`) passes its
newly stored events through :func:`assess_readings`. For every enabled
detector that watches an event's metric, the reading is compared with the
device's baseline, the latest earlier readings of that metric, and then
recorded, so that it becomes part of the baseline of later readings. The rule
engine groups anomalous readings into findings of kind ``anomaly``, as it
groups rule matches.

Readings are ordered by ``occurred_at``, so a late reading is compared with the
readings that occurred before it. Anomalous readings stay in the baseline: a
lasting change becomes the new normal once it fills enough of the baseline.
"""

import json
from collections.abc import Sequence
from typing import Final, Protocol

from debuglens import Event
from debuglens_api.anomalies.model import AnomalyDetector
from debuglens_api.anomalies.statistics import Assessment, assess
from debuglens_api.storage.base import PendingEvent

_MICROSECONDS: Final = 1_000_000


class SampleWork(Protocol):
    """The part of a rule evaluation step that anomaly detection needs."""

    def baseline_values(
        self, detector_id: str, event: PendingEvent, limit: int, since_us: int | None
    ) -> list[float]:
        """The device's latest readings of the detector before ``event``, oldest first."""
        ...

    def record_sample(
        self, detector_id: str, event: PendingEvent, value: float, assessment: str | None
    ) -> None:
        """Record the detector's reading in ``event`` and its assessment."""
        ...


def assess_readings(
    work: SampleWork, detectors: Sequence[AnomalyDetector], item: PendingEvent, event: Event
) -> list[tuple[AnomalyDetector, Assessment]]:
    """Assess and record the readings in ``event``; return the anomalous ones.

    Args:
        work: The current step of rule evaluation.
        detectors: The enabled anomaly detectors.
        item: The stored event, as queued for evaluation.
        event: The same event, parsed.

    Returns:
        Each detector for which the reading is anomalous, with its assessment.
    """
    anomalous: list[tuple[AnomalyDetector, Assessment]] = []
    for detector in detectors:
        value = detector.reading(event)
        if value is None:
            continue
        since = (
            None
            if detector.max_age_seconds is None
            else item.occurred_at_us - detector.max_age_seconds * _MICROSECONDS
        )
        baseline = work.baseline_values(detector.rule_id, item, detector.baseline_samples, since)
        assessment = assess(detector, baseline, value)
        document = None if assessment is None else json.dumps(assessment.to_document())
        work.record_sample(detector.rule_id, item, value, document)
        if assessment is not None and assessment.anomalous:
            anomalous.append((detector, assessment))
    return anomalous
