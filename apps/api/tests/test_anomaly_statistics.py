"""The statistics of anomaly detection, on hand-checked values and synthetic datasets (ADR-019)."""

import json
import math
import random
from dataclasses import replace
from typing import Any

import pytest

from debuglens_api.anomalies.model import AnomalyDetector, Direction, Method
from debuglens_api.anomalies.statistics import (
    MAD_CONSISTENCY,
    MEAN_DEVIATION_CONSISTENCY,
    Assessment,
    assess,
    median,
    parse_assessment,
    robust_baseline,
    weighted_baseline,
)

BASE = AnomalyDetector(
    rule_id="test.detector",
    title="Test detector",
    metric="temperature",
    min_samples=5,
    baseline_samples=30,
)


def detector(**changes: Any) -> AnomalyDetector:
    return replace(BASE, **changes)


# -- hand-checked values ------------------------------------------------------


@pytest.mark.parametrize(
    ("values", "expected"),
    [([3.0], 3.0), ([1.0, 9.0], 5.0), ([5.0, 1.0, 3.0], 3.0), ([4.0, 1.0, 3.0, 2.0], 2.5)],
)
def test_the_median_of_odd_and_even_counts(values: list[float], expected: float) -> None:
    assert median(values) == expected


def test_the_robust_baseline_ignores_an_outlier() -> None:
    center, scale = robust_baseline([1.0, 2.0, 3.0, 4.0, 100.0])

    # Deviations from the median 3 are 2, 1, 0, 1, 97: their median is 1.
    assert center == 3.0
    assert scale == pytest.approx(MAD_CONSISTENCY * 1.0)


def test_a_zero_mad_falls_back_to_the_mean_absolute_deviation() -> None:
    center, scale = robust_baseline([5.0, 5.0, 5.0, 5.0, 9.0])

    # More than half the readings equal the median: the MAD is 0, the mean
    # absolute deviation (0 + 0 + 0 + 0 + 4) / 5 = 0.8.
    assert center == 5.0
    assert scale == pytest.approx(MEAN_DEVIATION_CONSISTENCY * 0.8)


def test_the_weighted_baseline_follows_the_recurrence() -> None:
    mean, deviation = weighted_baseline([10.0, 20.0, 20.0], alpha=0.5)

    # 10 -> mean 15, variance 0.5 * (0 + 10 * 5) = 25 -> mean 17.5,
    # variance 0.5 * (25 + 5 * 2.5) = 18.75.
    assert mean == pytest.approx(17.5)
    assert deviation == pytest.approx(math.sqrt(18.75))


def test_newer_readings_weigh_more_with_a_larger_alpha() -> None:
    readings = [10.0] * 10 + [20.0] * 3

    slow, _ = weighted_baseline(readings, alpha=0.1)
    fast, _ = weighted_baseline(readings, alpha=0.6)

    assert 10 < slow < fast < 20


# -- verdicts -----------------------------------------------------------------


def test_no_verdict_during_the_cold_start() -> None:
    watching = detector(min_samples=5)

    assert assess(watching, [20.0, 20.1, 19.9, 20.0], 99.0) is None
    assert assess(watching, [20.0, 20.1, 19.9, 20.0, 20.2], 99.0) is not None


def test_a_reading_beyond_the_threshold_is_anomalous() -> None:
    baseline = [20.0, 20.5, 19.5, 20.0, 21.0, 19.0, 20.0]
    center, scale = robust_baseline(baseline)
    watching = detector(threshold=3.0)

    within = assess(watching, baseline, center + 2.9 * scale)
    beyond = assess(watching, baseline, center + 3.1 * scale)

    assert within is not None
    assert beyond is not None
    assert (within.anomalous, beyond.anomalous) == (False, True)
    assert beyond.score == pytest.approx(3.1)
    assert beyond.samples == len(baseline)
    # A score equal to the threshold is not beyond it.
    assert beyond.score is not None
    at_threshold = assess(detector(threshold=beyond.score), baseline, beyond.value)
    assert at_threshold is not None
    assert not at_threshold.anomalous


@pytest.mark.parametrize(
    ("direction", "high", "low"),
    [(Direction.BOTH, True, True), (Direction.ABOVE, True, False), (Direction.BELOW, False, True)],
)
def test_the_direction_decides_which_side_counts(
    direction: Direction, high: bool, low: bool
) -> None:
    baseline = [20.0, 20.5, 19.5, 20.0, 21.0, 19.0, 20.0]
    watching = detector(direction=direction)

    above = assess(watching, baseline, 40.0)
    below = assess(watching, baseline, 0.0)

    assert above is not None
    assert below is not None
    assert (above.anomalous, below.anomalous) == (high, low)


def test_small_deviations_stay_normal_below_the_minimum_deviation() -> None:
    baseline = [20.0, 20.01, 19.99, 20.0, 20.02, 19.98, 20.0]
    sensitive = detector(min_deviation=0.0)
    tolerant = detector(min_deviation=0.5)

    noticed = assess(sensitive, baseline, 20.3)
    tolerated = assess(tolerant, baseline, 20.3)

    assert noticed is not None
    assert tolerated is not None
    assert (noticed.anomalous, tolerated.anomalous) == (True, False)


def test_a_constant_baseline_has_no_score() -> None:
    watching = detector(min_deviation=0.5)
    constant = [1.0] * 10

    changed = assess(watching, constant, 2.0)
    slight = assess(watching, constant, 1.2)
    same = assess(watching, constant, 1.0)

    assert changed is not None
    assert slight is not None
    assert same is not None
    assert (changed.scale, changed.score, changed.anomalous) == (0.0, None, True)
    assert (slight.anomalous, same.anomalous) == (False, False)
    assert changed.explanation() == (
        "The reading 2 is 1 above the last 10 readings, which were all 1."
    )
    assert same.explanation() == "The reading 1 equals the last 10 readings."


def test_statistics_beyond_the_float_range_give_no_verdict() -> None:
    assert assess(detector(), [1e308, -1e308] * 5, 0.0) is None


def test_explanations_state_numbers_and_never_probabilities() -> None:
    baseline = [21.0, 21.2, 20.8, 21.1, 20.9, 21.0, 21.3, 20.7]
    robust = assess(detector(threshold=3.5, min_deviation=2), baseline, 27.4)
    weighted = assess(detector(method=Method.EWMA, direction=Direction.ABOVE), baseline, 27.4)

    assert robust is not None
    assert weighted is not None
    assert robust.explanation("Cel") == (
        "The reading 27.4 Cel is 28.78 robust deviations above the median of the last 8 "
        "readings (21 Cel; one robust deviation is 0.2224 Cel). Readings more than 3.5 robust "
        "deviations above or below it are anomalous when they also differ by more than 2 Cel."
    )
    text = weighted.explanation("Cel")
    assert text.startswith("The reading 27.4 Cel is ")
    assert "weighted deviations above the weighted mean of the last 8 readings" in text
    for explanation in (robust.explanation("Cel"), text):
        assert "%" not in explanation
        assert "probab" not in explanation.lower()
        assert "likel" not in explanation.lower()


def test_assessments_survive_storage() -> None:
    assessment = assess(detector(), [20.0, 20.5, 19.5, 20.0, 21.0, 19.0], 35.0)
    assert assessment is not None

    stored = json.dumps(assessment.to_document())

    assert parse_assessment(stored) == assessment


@pytest.mark.parametrize(
    "document",
    ["not json", "{}", '{"method": "zscore"}', "[]", '{"method": "mad", "value": "x"}'],
)
def test_unreadable_assessments_are_ignored(document: str) -> None:
    assert parse_assessment(document) is None


# -- synthetic datasets ---------------------------------------------------------


def _readings(seed: int, count: int, mean: float, spread: float) -> list[float]:
    generator = random.Random(seed)
    return [round(generator.gauss(mean, spread), 3) for _ in range(count)]


def _flagged(watching: AnomalyDetector, readings: list[float]) -> list[int]:
    """Indices of anomalous readings, each assessed against the readings before it."""
    flagged = []
    for index, value in enumerate(readings):
        baseline = readings[max(0, index - watching.baseline_samples) : index]
        assessment = assess(watching, baseline, value)
        if assessment is not None and assessment.anomalous:
            flagged.append(index)
    return flagged


@pytest.mark.parametrize("method", list(Method))
def test_injected_spikes_are_found_in_noisy_readings(method: Method) -> None:
    readings = _readings(seed=7, count=300, mean=21.0, spread=0.3)
    spikes = {60: 26.0, 130: 15.0, 210: 27.5, 280: 14.0}
    for index, value in spikes.items():
        readings[index] = value
    watching = detector(
        method=method, baseline_samples=60, min_samples=20, threshold=5.0, alpha=0.1
    )

    assert _flagged(watching, readings) == sorted(spikes)


def test_the_cold_start_hides_early_spikes() -> None:
    readings = _readings(seed=11, count=80, mean=50.0, spread=1.0)
    readings[10] = 90.0  # before min_samples readings exist
    readings[50] = 90.0

    assert _flagged(detector(baseline_samples=40, min_samples=20, threshold=5.0), readings) == [50]


def test_the_robust_method_tolerates_many_outliers_in_its_baseline() -> None:
    generator = random.Random(23)
    readings = [round(generator.gauss(10.0, 0.2), 3) for _ in range(200)]
    for index in range(0, 200, 10):  # one reading in ten is a wild outlier
        readings[index] = 100.0
    watching = detector(baseline_samples=50, min_samples=20, threshold=5.0)

    flagged = _flagged(watching, readings)

    # Every outlier is still found, and nothing else: the median and the MAD
    # stay with the ordinary readings.
    assert flagged == list(range(20, 200, 10))


def test_a_lasting_change_becomes_the_new_normal() -> None:
    readings = _readings(seed=5, count=100, mean=20.0, spread=0.2) + _readings(
        seed=6, count=100, mean=30.0, spread=0.2
    )
    robust = _flagged(detector(baseline_samples=40, min_samples=20, threshold=5.0), readings)
    weighted = _flagged(
        detector(method=Method.EWMA, baseline_samples=40, min_samples=20, threshold=5.0),
        readings,
    )

    # The step is noticed at once. The median accepts the new level once it
    # fills half of the 40 baseline readings; the weighted mean follows at once.
    assert robust == list(range(100, 120))
    assert weighted == [100]


def test_ordinary_noise_raises_no_alarm() -> None:
    readings = _readings(seed=99, count=1000, mean=-65.0, spread=2.0)

    for method in Method:
        watching = detector(method=method, baseline_samples=100, min_samples=30, threshold=6.0)
        assert _flagged(watching, readings) == []


def test_verdicts_are_deterministic() -> None:
    readings = _readings(seed=3, count=200, mean=1.0, spread=0.05)
    readings[150] = 3.0
    watching = detector(baseline_samples=50, min_samples=10)

    runs = [_flagged(watching, list(readings)) for _ in range(3)]

    assert runs[0] == runs[1] == runs[2] == [150]


def test_an_assessment_holds_every_number() -> None:
    assessment = assess(detector(), [1.0, 2.0, 3.0, 4.0, 5.0], 30.0)

    assert assessment == Assessment(
        method=Method.MAD,
        value=30.0,
        center=3.0,
        scale=pytest.approx(MAD_CONSISTENCY),  # type: ignore[arg-type]
        deviation=27.0,
        score=pytest.approx(27.0 / MAD_CONSISTENCY),  # type: ignore[arg-type]
        threshold=3.5,
        samples=5,
        direction=Direction.BOTH,
        min_deviation=0.0,
        anomalous=True,
    )
