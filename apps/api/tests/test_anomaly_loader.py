"""Loading anomaly detectors from the [[anomalies]] tables of rule files (ADR-019)."""

import tomllib
from pathlib import Path

import pytest

from debuglens import Severity
from debuglens_api.anomalies.model import AnomalyDetector, Direction, Method
from debuglens_api.rules.loader import RuleError, load_rules, parse_rule_document

MINIMAL = """
format_version = 1

[[anomalies]]
id = "health.temperature-anomaly"
title = "Unusual temperature"

[anomalies.match]
metric = "temperature"
"""


def write(directory: Path, name: str, text: str) -> None:
    (directory / name).write_text(text, encoding="utf-8")


def test_a_minimal_detector_takes_the_defaults(tmp_path: Path) -> None:
    write(tmp_path, "a.toml", MINIMAL)

    rule_set = load_rules(tmp_path)

    assert rule_set.anomalies == (
        AnomalyDetector(
            rule_id="health.temperature-anomaly",
            title="Unusual temperature",
            metric="temperature",
            severity=Severity.NOTICE,
            method=Method.MAD,
            baseline_samples=60,
            min_samples=20,
            threshold=3.5,
            direction=Direction.BOTH,
            min_deviation=0.0,
            alpha=0.1,
            max_age_seconds=None,
            window_seconds=900,
            source="a.toml",
        ),
    )
    assert rule_set.active_anomalies == rule_set.anomalies
    assert rule_set.rules == ()


def test_a_small_baseline_lowers_the_default_minimum() -> None:
    document = {
        "format_version": 1,
        "anomalies": [
            {"id": "a", "title": "A", "baseline_samples": 8, "match": {"metric": "rssi"}},
        ],
    }

    [detector] = parse_rule_document(document, "a.toml").anomalies

    assert (detector.baseline_samples, detector.min_samples) == (8, 8)


def test_disabled_detectors_are_loaded_but_not_active(tmp_path: Path) -> None:
    write(
        tmp_path, "a.toml", MINIMAL.replace('title = "Unusual', 'enabled = false\ntitle = "Unusual')
    )

    rule_set = load_rules(tmp_path)

    assert len(rule_set.anomalies) == 1
    assert rule_set.active_anomalies == ()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            'severity = "error"',
            "severity: must be one of info, notice, warning: a statistical deviation alone is "
            "never an error",
        ),
        ('method = "mad"\nalpha = 0.5', 'alpha: applies only to method = "ewma"'),
        (
            "baseline_samples = 10\nmin_samples = 11",
            "min_samples: must be at most baseline_samples",
        ),
        ("threshold = nan", "threshold: must be a number above 0 and at most 1000"),
        ("min_deviation = -inf", "min_deviation: must be a finite number of at least 0"),
        ('method = "ewma"\nalpha = 1', "alpha: must be a number between 0 and 1 (exclusive)"),
        ("max_age_seconds = 30", "max_age_seconds: must be a whole number from 60 to 2592000"),
        ('colour = "red"', "colour: is not a known key"),
    ],
)
def test_invalid_detectors_are_refused_with_the_reason(change: str, message: str) -> None:
    text = MINIMAL.replace(
        'title = "Unusual temperature"', f'title = "Unusual temperature"\n{change}'
    )

    with pytest.raises(RuleError) as refused:
        parse_rule_document(tomllib.loads(text), "a.toml")

    assert any(message in problem for problem in refused.value.problems), refused.value.problems


def test_a_detector_without_a_metric_is_refused() -> None:
    document = {
        "format_version": 1,
        "anomalies": [{"id": "a", "title": "A", "match": {"unit": "Cel"}}],
    }

    with pytest.raises(RuleError) as refused:
        parse_rule_document(document, "a.toml")

    assert refused.value.problems == (
        'a.toml: anomalies[0] (a).match: is required: a table with at least metric = "<metric>"',
    )


def test_detectors_share_the_namespace_of_rule_ids(tmp_path: Path) -> None:
    write(tmp_path, "a.toml", MINIMAL)
    write(
        tmp_path,
        "b.toml",
        """
format_version = 1

[[rules]]
id = "health.temperature-anomaly"
title = "Clash"
severity = "warning"

[rules.match]
kind = "telemetry"
""",
    )

    with pytest.raises(RuleError) as refused:
        load_rules(tmp_path)

    # Rules are checked before detectors, whatever their files are called.
    assert refused.value.problems == (
        "a.toml: rule id 'health.temperature-anomaly' is already used in b.toml; rule ids must "
        "be unique",
    )


def test_hypotheses_may_name_detectors(tmp_path: Path) -> None:
    write(tmp_path, "a.toml", MINIMAL)
    write(
        tmp_path,
        "b.toml",
        """
format_version = 1

[[rules]]
id = "health.error-burst"
title = "Errors"
severity = "warning"

[rules.match]
kind = "log"

[[hypotheses]]
id = "health.heat-before-errors"
title = "Unusual heat can cause application errors"
cause = "health.temperature-anomaly"
effect = "health.error-burst"
""",
    )

    rule_set = load_rules(tmp_path)

    [relation] = rule_set.hypotheses
    assert (relation.cause, relation.effect) == ("health.temperature-anomaly", "health.error-burst")
