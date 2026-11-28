"""The rule format version 1: the JSON Schema and the API's loader must agree (ADR-012)."""

import copy
import json
import re
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from debuglens import EventKind, SecurityCategory, SecurityOutcome, Severity
from debuglens_api.anomalies.model import ALLOWED_SEVERITIES, Direction, Method
from debuglens_api.rules import loader
from debuglens_api.rules.loader import RuleError, parse_rule_document
from debuglens_api.rules.model import FIELDS, OPERATORS_BY_KIND, ValueKind

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
SCHEMA: dict[str, Any] = json.loads(
    (REPOSITORY_ROOT / "schemas" / "rules-v1.schema.json").read_text(encoding="utf-8")
)
DEFS: dict[str, Any] = SCHEMA["$defs"]
EXAMPLES = sorted((REPOSITORY_ROOT / "examples" / "rules").glob("*.toml"))
VALIDATOR = Draft202012Validator(SCHEMA)

Document = dict[str, Any]


def schema_accepts(document: Document) -> bool:
    return VALIDATOR.is_valid(document)


def loader_accepts(document: Document) -> bool:
    try:
        parse_rule_document(document, "contract.toml")
    except RuleError:
        return False
    return True


def test_the_schema_is_a_valid_draft_2020_12_schema() -> None:
    Draft202012Validator.check_schema(SCHEMA)


def test_there_are_example_rule_files() -> None:
    assert [path.name for path in EXAMPLES] == [
        "anomalies.toml",
        "authentication.toml",
        "device-health.toml",
        "hypotheses.toml",
        "security.toml",
    ]


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda path: path.name)
def test_example_rule_files_conform_to_the_schema_and_load(path: Path) -> None:
    document = tomllib.loads(path.read_text(encoding="utf-8"))

    assert list(VALIDATOR.iter_errors(document)) == []
    content = parse_rule_document(document, path.name)
    assert content.rules or content.hypotheses or content.anomalies


# -- the vocabulary is the same -------------------------------------------------

_TEST_DEFINITIONS = {
    ValueKind.TEXT: "textTest",
    ValueKind.NUMBER: "numberTest",
    ValueKind.SEVERITY: "severityTest",
}


def _operators(definition: str) -> set[str]:
    return set(DEFS[definition]["anyOf"][1]["properties"])


def test_the_document_keys_are_the_same() -> None:
    assert set(SCHEMA["properties"]) == set(loader.DOCUMENT_KEYS)


def test_the_rule_keys_are_the_same() -> None:
    assert set(DEFS["rule"]["properties"]) == set(loader.RULE_KEYS)


def test_the_hypothesis_keys_are_the_same() -> None:
    assert set(DEFS["hypothesis"]["properties"]) == set(loader.HYPOTHESIS_KEYS)


def test_the_anomaly_keys_are_the_same() -> None:
    assert set(DEFS["anomaly"]["properties"]) == set(loader.ANOMALY_KEYS)
    assert set(DEFS["anomalyMatch"]["properties"]) == set(loader.ANOMALY_MATCH_KEYS)


def test_the_anomaly_choices_are_the_same() -> None:
    properties = DEFS["anomaly"]["properties"]

    assert properties["severity"]["enum"] == [s.value for s in ALLOWED_SEVERITIES]
    assert properties["method"]["enum"] == [method.value for method in Method]
    assert properties["direction"]["enum"] == [direction.value for direction in Direction]


def test_the_anomaly_limits_are_the_same() -> None:
    properties = DEFS["anomaly"]["properties"]

    assert SCHEMA["properties"]["anomalies"]["maxItems"] == loader.MAX_ANOMALIES
    assert (
        properties["baseline_samples"]["minimum"],
        properties["baseline_samples"]["maximum"],
    ) == (loader.MIN_BASELINE_SAMPLES, loader.MAX_BASELINE_SAMPLES)
    assert (properties["min_samples"]["minimum"], properties["min_samples"]["maximum"]) == (
        loader.MIN_MIN_SAMPLES,
        loader.MAX_BASELINE_SAMPLES,
    )
    assert properties["threshold"]["maximum"] == loader.MAX_ANOMALY_THRESHOLD
    assert (
        properties["max_age_seconds"]["minimum"],
        properties["max_age_seconds"]["maximum"],
    ) == (loader.MIN_MAX_AGE_SECONDS, loader.MAX_MAX_AGE_SECONDS)
    assert properties["window_seconds"]["maximum"] == loader.MAX_WINDOW_SECONDS
    assert properties["title"]["maxLength"] == loader.MAX_TITLE_LENGTH
    assert properties["description"]["maxLength"] == loader.MAX_DESCRIPTION_LENGTH
    assert DEFS["nonEmptyText"]["maxLength"] == loader.MAX_TEXT_LENGTH


def test_the_match_fields_are_the_same() -> None:
    assert set(DEFS["match"]["properties"]) == set(loader.MATCH_KEYS)


@pytest.mark.parametrize("field", sorted(FIELDS))
def test_each_field_allows_the_same_operators(field: str) -> None:
    reference = DEFS["match"]["properties"][field]["$ref"].removeprefix("#/$defs/")

    assert _operators(reference) == {str(op) for op in OPERATORS_BY_KIND[FIELDS[field].kind]}


def test_attribute_conditions_allow_every_operator() -> None:
    properties = set(DEFS["attributeTest"]["properties"]) - {"name"}

    assert properties == {str(op) for op in OPERATORS_BY_KIND[ValueKind.ANY]}


@pytest.mark.parametrize(
    ("definition", "values"),
    [
        ("severity", [s.value for s in Severity]),
        ("kind", [k.value for k in EventKind]),
        ("category", sorted(c.value for c in SecurityCategory)),
        ("outcome", sorted(o.value for o in SecurityOutcome)),
    ],
)
def test_enumerations_are_the_same(definition: str, values: list[str]) -> None:
    assert DEFS[definition]["enum"] == values


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (SCHEMA["properties"]["rules"]["maxItems"], loader.MAX_RULES),
        (SCHEMA["properties"]["hypotheses"]["maxItems"], loader.MAX_HYPOTHESES),
        (
            DEFS["hypothesis"]["properties"]["max_delay_seconds"]["maximum"],
            loader.MAX_DELAY_SECONDS,
        ),
        (DEFS["hypothesis"]["properties"]["title"]["maxLength"], loader.MAX_TITLE_LENGTH),
        (
            DEFS["hypothesis"]["properties"]["description"]["maxLength"],
            loader.MAX_DESCRIPTION_LENGTH,
        ),
        (DEFS["rule"]["properties"]["threshold"]["maximum"], loader.MAX_THRESHOLD),
        (DEFS["rule"]["properties"]["window_seconds"]["maximum"], loader.MAX_WINDOW_SECONDS),
        (DEFS["rule"]["properties"]["title"]["maxLength"], loader.MAX_TITLE_LENGTH),
        (DEFS["rule"]["properties"]["description"]["maxLength"], loader.MAX_DESCRIPTION_LENGTH),
        (DEFS["text"]["maxLength"], loader.MAX_TEXT_LENGTH),
        (DEFS["textList"]["maxItems"], loader.MAX_LIST_ITEMS),
        (DEFS["match"]["properties"]["attributes"]["maxItems"], loader.MAX_CONDITIONS),
        (
            DEFS["attributeTest"]["properties"]["name"]["maxLength"],
            loader.MAX_ATTRIBUTE_NAME_LENGTH,
        ),
    ],
)
def test_limits_are_the_same(value: int, expected: int) -> None:
    assert value == expected


@pytest.mark.parametrize(
    ("pattern", "compiled", "samples"),
    [
        (
            DEFS["ruleId"]["pattern"],
            loader.RULE_ID_PATTERN,
            [
                "a",
                "auth.repeated-failures",
                "x_1",
                "9.x",
                "A",
                "-a",
                ".a",
                "a b",
                "a" * 64,
                "a" * 65,
            ],
        ),
        (
            DEFS["attributeTest"]["properties"]["name"]["pattern"],
            loader.ATTRIBUTE_NAME_PATTERN,
            ["firmware", "wifi.rssi", "a_1.b2", "Firmware", "1st", "a..b", "a.", "_a", "a-b"],
        ),
    ],
)
def test_patterns_agree(pattern: str, compiled: re.Pattern[str], samples: list[str]) -> None:
    for sample in samples:
        assert (re.search(pattern, sample) is not None) == (
            compiled.fullmatch(sample) is not None
        ), sample


# -- both accept and refuse the same documents --------------------------------------


def base() -> Document:
    return {
        "format_version": 1,
        "rules": [
            {
                "id": "contract.rule",
                "title": "Contract rule",
                "severity": "warning",
                "match": {"kind": "security"},
            }
        ],
    }


def with_change(change: Callable[[Document], object]) -> Document:
    document = copy.deepcopy(base())
    change(document)
    return document


def rule(document: Document) -> dict[str, Any]:
    first: dict[str, Any] = document["rules"][0]
    return first


def match(document: Document) -> dict[str, Any]:
    conditions: dict[str, Any] = rule(document)["match"]
    return conditions


def relation(**changes: object) -> dict[str, Any]:
    """A hypothesis table, with ``changes`` applied (a None value removes the key)."""
    table: dict[str, Any] = {
        "id": "contract.relation",
        "title": "Contract relation",
        "cause": "contract.rule",
        "effect": "contract.other",
    }
    for key, value in changes.items():
        if value is None:
            table.pop(key, None)
        else:
            table[key] = value
    return table


def only_hypotheses(document: Document, *tables: dict[str, Any]) -> None:
    del document["rules"]
    document["hypotheses"] = list(tables)


def detector(**changes: object) -> dict[str, Any]:
    """An anomaly table, with ``changes`` applied (a None value removes the key)."""
    table: dict[str, Any] = {
        "id": "contract.detector",
        "title": "Contract detector",
        "match": {"metric": "temperature"},
    }
    for key, value in changes.items():
        if value is None:
            table.pop(key, None)
        else:
            table[key] = value
    return table


def only_anomalies(document: Document, *tables: dict[str, Any]) -> None:
    del document["rules"]
    document["anomalies"] = list(tables)


@pytest.mark.parametrize(
    "change",
    [
        lambda _: None,
        lambda d: rule(d).update(threshold=10_000, window_seconds=86_400, enabled=False),
        lambda d: rule(d).update(description="Line one.\nLine two."),
        lambda d: match(d).update(severity={"at_least": "error", "none_of": ["critical"]}),
        lambda d: match(d).update(value={"above": -80.5, "at_most": 0}),
        lambda d: match(d).update(name={"one_of": ["a"] * 256}),
        lambda d: match(d).update(message=""),
        lambda d: match(d).update(
            attributes=[
                {"name": "a.b", "equals": True},
                {"name": "c", "one_of": ["x", 1, False]},
                {"name": "d", "starts_with": "eu-"},
            ]
        ),
        lambda d: d.update(hypotheses=[relation()]),
        lambda d: only_hypotheses(d, relation(), relation(id="contract.second")),
        lambda d: d.update(
            hypotheses=[
                relation(
                    description="Why the cause leads to the effect.",
                    max_delay_seconds=86_400,
                    same_device=False,
                )
            ]
        ),
        lambda d: d.update(hypotheses=[relation(max_delay_seconds=1)]),
        lambda d: d.update(anomalies=[detector()]),
        lambda d: only_anomalies(d, detector(), detector(id="contract.second")),
        lambda d: only_anomalies(
            d,
            detector(
                description="Readings far from the device's own.",
                severity="warning",
                enabled=False,
                method="ewma",
                alpha=0.05,
                baseline_samples=1000,
                min_samples=1000,
                threshold=1000,
                direction="below",
                min_deviation=0.5,
                max_age_seconds=2_592_000,
                window_seconds=86_400,
                match={"metric": "wifi.rssi", "unit": "dBm", "name": "radio", "component": "fw"},
            ),
        ),
        lambda d: only_anomalies(
            d, detector(baseline_samples=5, min_samples=3, threshold=0.1, max_age_seconds=60)
        ),
        lambda d: only_anomalies(d, detector(severity="info", min_deviation=0, threshold=2)),
    ],
)
def test_both_accept_valid_documents(change: Callable[[Document], object]) -> None:
    document = with_change(change)

    assert schema_accepts(document)
    assert loader_accepts(document)


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(format_version=2),
        lambda d: d.update(rules=[]),
        lambda d: d.update(extra=1),
        lambda d: rule(d).update(id="Upper"),
        lambda d: rule(d).update(title=" "),
        lambda d: rule(d).update(title="x" * 201),
        lambda d: rule(d).update(severity="fatal"),
        lambda d: rule(d).update(enabled="yes"),
        lambda d: rule(d).update(threshold=0),
        lambda d: rule(d).update(threshold=1.5),
        lambda d: rule(d).update(window_seconds=86_401),
        lambda d: rule(d).update(match={}),
        lambda d: match(d).update(colour="red"),
        lambda d: match(d).update(kind="metrics"),
        lambda d: match(d).update(kind={"contains": "sec"}),
        lambda d: match(d).update(severity={"above": "info"}),
        lambda d: match(d).update(value="hot"),
        lambda d: match(d).update(value=True),
        lambda d: match(d).update(name={"one_of": []}),
        lambda d: match(d).update(name={"one_of": ["a"] * 257}),
        lambda d: match(d).update(name="a\x00b"),
        lambda d: match(d).update(name={}),
        lambda d: match(d).update(attributes=[{"name": "a"}]),
        lambda d: d.update(anomalies=[]),
        lambda d: only_anomalies(d, detector(id="Upper")),
        lambda d: only_anomalies(d, detector(title=None)),
        lambda d: only_anomalies(d, detector(match=None)),
        lambda d: only_anomalies(d, detector(match={})),
        lambda d: only_anomalies(d, detector(match={"unit": "Cel"})),
        lambda d: only_anomalies(d, detector(match={"metric": ""})),
        lambda d: only_anomalies(d, detector(match={"metric": "t", "colour": "red"})),
        lambda d: only_anomalies(d, detector(severity="error")),
        lambda d: only_anomalies(d, detector(severity="critical")),
        lambda d: only_anomalies(d, detector(method="zscore")),
        lambda d: only_anomalies(d, detector(direction="up")),
        lambda d: only_anomalies(d, detector(baseline_samples=4)),
        lambda d: only_anomalies(d, detector(baseline_samples=1001)),
        lambda d: only_anomalies(d, detector(min_samples=2)),
        lambda d: only_anomalies(d, detector(threshold=0)),
        lambda d: only_anomalies(d, detector(threshold=1001)),
        lambda d: only_anomalies(d, detector(threshold="high")),
        lambda d: only_anomalies(d, detector(min_deviation=-1)),
        lambda d: only_anomalies(d, detector(method="ewma", alpha=0)),
        lambda d: only_anomalies(d, detector(method="ewma", alpha=1)),
        lambda d: only_anomalies(d, detector(max_age_seconds=59)),
        lambda d: only_anomalies(d, detector(window_seconds=0)),
        lambda d: only_anomalies(d, detector(enabled="yes")),
        lambda d: only_anomalies(d, detector(extra=1)),
        lambda d: match(d).update(attributes=[{"name": "A", "equals": 1}]),
        lambda d: match(d).update(attributes=[{"name": "a", "contains": 1}]),
        lambda d: match(d).update(attributes=[{"name": "a", "below": "1"}]),
        lambda d: match(d).update(attributes=[{"name": "a", "equals": [1]}]),
        lambda d: d.pop("rules"),
        lambda d: d.update(hypotheses=[]),
        only_hypotheses,
        lambda d: d.update(hypotheses=[relation(cause=None)]),
        lambda d: d.update(hypotheses=[relation(effect=None)]),
        lambda d: d.update(hypotheses=[relation(title=None)]),
        lambda d: d.update(hypotheses=[relation(title="\t")]),
        lambda d: d.update(hypotheses=[relation(id="Upper")]),
        lambda d: d.update(hypotheses=[relation(cause="Not a rule id")]),
        lambda d: d.update(hypotheses=[relation(effect=3)]),
        lambda d: d.update(hypotheses=[relation(max_delay_seconds=0)]),
        lambda d: d.update(hypotheses=[relation(max_delay_seconds=86_401)]),
        lambda d: d.update(hypotheses=[relation(max_delay_seconds=60.5)]),
        lambda d: d.update(hypotheses=[relation(same_device="yes")]),
        lambda d: d.update(hypotheses=[relation(severity="error")]),
        lambda d: d.update(hypotheses=["contract.rule"]),
    ],
)
def test_both_refuse_invalid_documents(change: Callable[[Document], object]) -> None:
    document = with_change(change)

    assert not schema_accepts(document)
    assert not loader_accepts(document)


@pytest.mark.parametrize(
    "change",
    [
        lambda d: match(d).update(value={"above": float("inf")}),
        lambda d: match(d).update(
            attributes=[{"name": f"a{index}", "equals": index} for index in range(32)]
        ),
        lambda d: d.update(hypotheses=[relation(effect="contract.rule")]),
        lambda d: only_anomalies(d, detector(baseline_samples=10, min_samples=11)),
        lambda d: only_anomalies(d, detector(alpha=0.5)),
        lambda d: only_anomalies(d, detector(method="mad", alpha=0.5)),
        lambda d: only_anomalies(d, detector(threshold=float("nan"))),
        lambda d: only_anomalies(d, detector(min_deviation=float("inf"))),
    ],
)
def test_the_loader_enforces_rules_beyond_the_schema(change: Callable[[Document], object]) -> None:
    document = with_change(change)

    assert schema_accepts(document)
    assert not loader_accepts(document)
