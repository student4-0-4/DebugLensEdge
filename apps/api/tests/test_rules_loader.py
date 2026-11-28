"""Reading rule files in the rule format version 1 (ADR-012, ADR-013)."""

import copy
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import debuglens_api.rules.loader as loader_module
from debuglens import Severity
from debuglens_api.rules.loader import RuleError, load_rules, parse_rule_document
from debuglens_api.rules.model import Condition, HypothesisRule, Operator

Document = dict[str, Any]


def document() -> Document:
    return {
        "format_version": 1,
        "rules": [
            {
                "id": "auth.failures",
                "title": "Repeated authentication failures",
                "severity": "warning",
                "threshold": 5,
                "window_seconds": 300,
                "match": {"kind": "security", "outcome": "failure"},
            }
        ],
    }


def changed(change: Callable[[Document], object]) -> Document:
    result = copy.deepcopy(document())
    change(result)
    return result


def rule_of(doc: Document) -> dict[str, Any]:
    rule: dict[str, Any] = doc["rules"][0]
    return rule


def match_of(doc: Document) -> dict[str, Any]:
    match: dict[str, Any] = rule_of(doc)["match"]
    return match


def test_a_document_becomes_rules() -> None:
    [rule] = parse_rule_document(document(), "auth.toml").rules

    assert rule.rule_id == "auth.failures"
    assert rule.severity is Severity.WARNING
    assert (rule.threshold, rule.window_seconds, rule.enabled) == (5, 300, True)
    assert rule.conditions == (
        Condition("kind", Operator.EQUALS, "security"),
        Condition("outcome", Operator.EQUALS, "failure"),
    )
    assert rule.source == "auth.toml"
    assert rule.description is None


def test_operators_and_attributes_become_conditions() -> None:
    doc = changed(
        lambda d: rule_of(d).update(
            match={
                "severity": {"at_least": "warning", "none_of": ["critical"]},
                "value": {"above": 85, "below": 120.5},
                "attributes": [
                    {"name": "firmware", "one_of": ["1.0", 2, True]},
                    {"name": "wifi.rssi", "below": -80},
                    {"name": "region", "starts_with": "eu-"},
                ],
            },
            enabled=False,
            description="Explains the rule.",
        )
    )

    [rule] = parse_rule_document(doc, "x.toml").rules

    assert rule.conditions == (
        Condition("severity", Operator.AT_LEAST, "warning"),
        Condition("severity", Operator.NONE_OF, ("critical",)),
        Condition("value", Operator.ABOVE, 85),
        Condition("value", Operator.BELOW, 120.5),
        Condition("attributes.firmware", Operator.ONE_OF, ("1.0", 2, True)),
        Condition("attributes.wifi.rssi", Operator.BELOW, -80),
        Condition("attributes.region", Operator.STARTS_WITH, "eu-"),
    )
    assert not rule.enabled
    assert rule.description == "Explains the rule."


def test_defaults_are_one_match_and_a_five_minute_window() -> None:
    doc = changed(lambda d: [rule_of(d).pop(key) for key in ("threshold", "window_seconds")])

    [rule] = parse_rule_document(doc, "x.toml").rules

    assert (rule.threshold, rule.window_seconds) == (1, 300)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d.pop("format_version"), "format_version: is required"),
        (lambda d: d.update(format_version=2), "format_version: must be 1"),
        (lambda d: d.update(format_version=True), "format_version: must be 1"),
        (lambda d: d.update(rules=[]), "rules: must hold at least one [[rules]] table"),
        (lambda d: d.update(rules="none"), "rules: must hold at least one [[rules]] table"),
        (lambda d: d.update(version=1), "version: is not a known key"),
        (lambda d: d.update(rules=["x"]), "rules[0]: must be a table"),
        (lambda d: rule_of(d).pop("id"), "rules[0].id: is required"),
        (lambda d: rule_of(d).update(id="Auth Failures"), "rules[0].id: is required"),
        (lambda d: rule_of(d).update(id="-auth"), "rules[0].id: is required"),
        (lambda d: rule_of(d).update(colour="red"), "(auth.failures).colour: is not a known key"),
        (lambda d: rule_of(d).pop("title"), ".title: is required"),
        (lambda d: rule_of(d).update(title="   "), ".title: must be non-empty text"),
        (lambda d: rule_of(d).update(title="x" * 201), ".title: must have at most 200"),
        (lambda d: rule_of(d).update(description=""), ".description: must be non-empty text"),
        (lambda d: rule_of(d).update(description="a\x00b"), ".description: must have at most"),
        (lambda d: rule_of(d).update(severity="fatal"), ".severity: is required; use one of"),
        (lambda d: rule_of(d).pop("severity"), ".severity: is required"),
        (lambda d: rule_of(d).update(enabled="yes"), ".enabled: must be true or false"),
        (lambda d: rule_of(d).update(threshold=0), ".threshold: must be a whole number from 1"),
        (lambda d: rule_of(d).update(threshold=10_001), ".threshold: must be a whole number"),
        (lambda d: rule_of(d).update(threshold=2.5), ".threshold: must be a whole number"),
        (lambda d: rule_of(d).update(threshold=True), ".threshold: must be a whole number"),
        (lambda d: rule_of(d).update(window_seconds=0), ".window_seconds: must be a whole"),
        (lambda d: rule_of(d).update(window_seconds=86_401), ".window_seconds: must be a whole"),
        (lambda d: rule_of(d).pop("match"), ".match: is required"),
        (lambda d: rule_of(d).update(match={}), ".match: is required"),
        (lambda d: rule_of(d).update(match="kind"), ".match: is required"),
        (lambda d: match_of(d).update(colour="red"), ".match.colour: is not a known key"),
        (lambda d: match_of(d).update(kind="metrics"), ".match.kind: must be one of log, security"),
        (lambda d: match_of(d).update(kind={"like": "s"}), ".match.kind.like: is not an operator"),
        (lambda d: match_of(d).update(kind={}), ".match.kind: must name at least one operator"),
        (
            lambda d: match_of(d).update(severity={"contains": "err"}),
            ".match.severity.contains: is not an operator",
        ),
        (lambda d: match_of(d).update(severity="fatal"), ".match.severity: must be one of debug"),
        (lambda d: match_of(d).update(value="high"), ".match.value: must be a finite number"),
        (
            lambda d: match_of(d).update(value={"above": float("inf")}),
            ".match.value.above: must be a finite number",
        ),
        (lambda d: match_of(d).update(value={"above": True}), "must be a finite number"),
        (lambda d: match_of(d).update(name=5), ".match.name: must be text"),
        (lambda d: match_of(d).update(name=True), ".match.name: must be text"),
        (
            lambda d: match_of(d).update(name=datetime(2026, 1, 1, tzinfo=UTC)),
            ".match.name: must be text",
        ),
        (lambda d: match_of(d).update(name="x" * 1025), ".match.name: must have at most 1024"),
        (lambda d: match_of(d).update(name="a\x00"), ".match.name: must have at most 1024"),
        (lambda d: match_of(d).update(name={"one_of": []}), ".one_of: must be a list of 1 to 256"),
        (lambda d: match_of(d).update(name={"one_of": "a"}), ".one_of: must be a list of 1"),
        (
            lambda d: match_of(d).update(name={"one_of": ["a"] * 257}),
            ".one_of: must be a list of 1 to 256",
        ),
        (lambda d: match_of(d).update(name={"one_of": ["a", 2]}), ".one_of[1]: must be text"),
        (lambda d: match_of(d).update(attributes={}), ".attributes: must be a list of tables"),
        (lambda d: match_of(d).update(attributes=["x"]), ".attributes[0]: must be a table"),
        (
            lambda d: match_of(d).update(attributes=[{"equals": "1"}]),
            ".attributes[0].name: is required",
        ),
        (
            lambda d: match_of(d).update(attributes=[{"name": "Wifi RSSI", "equals": 1}]),
            ".attributes[0].name: is required",
        ),
        (
            lambda d: match_of(d).update(attributes=[{"name": "firmware"}]),
            ".attributes[0]: must name at least one operator",
        ),
        (
            lambda d: match_of(d).update(attributes=[{"name": "firmware", "contains": 1}]),
            ".attributes[0].contains: must be text",
        ),
        (
            lambda d: match_of(d).update(attributes=[{"name": "rssi", "below": "-80"}]),
            ".attributes[0].below: must be a finite number",
        ),
        (
            lambda d: match_of(d).update(attributes=[{"name": "rssi", "equals": [1]}]),
            ".attributes[0].equals: must be text, a finite number, or a boolean",
        ),
        (
            lambda d: match_of(d).update(
                attributes=[{"name": f"a{i}", "equals": i} for i in range(31)]
            ),
            ".match: must have at most 32 conditions",
        ),
    ],
)
def test_invalid_documents_are_refused_with_the_reason(
    change: Callable[[Document], object], message: str
) -> None:
    with pytest.raises(RuleError) as refused:
        parse_rule_document(changed(change), "rules.toml")

    assert any(message in problem for problem in refused.value.problems), refused.value.problems
    assert all(problem.startswith("rules.toml: ") for problem in refused.value.problems)


def test_every_problem_in_a_document_is_reported() -> None:
    doc = changed(lambda d: rule_of(d).update(severity="fatal", threshold=0, title=""))

    with pytest.raises(RuleError) as refused:
        parse_rule_document(doc, "rules.toml")

    assert len(refused.value.problems) == 3


# -- hypothesis rules ---------------------------------------------------------------


def relation_of(doc: Document) -> dict[str, Any]:
    relation: dict[str, Any] = doc["hypotheses"][0]
    return relation


def with_relation(**table: object) -> Document:
    doc = document()
    doc["hypotheses"] = [
        {
            "id": "auth.guessing-before-tampering",
            "title": "Guessing may have led to tampering",
            "cause": "auth.failures",
            "effect": "integrity.failure",
            **table,
        }
    ]
    return doc


def test_a_document_can_declare_hypothesis_rules() -> None:
    content = parse_rule_document(
        with_relation(description="Why.", max_delay_seconds=600, same_device=False), "x.toml"
    )

    assert [rule.rule_id for rule in content.rules] == ["auth.failures"]
    assert content.hypotheses == (
        HypothesisRule(
            rule_id="auth.guessing-before-tampering",
            title="Guessing may have led to tampering",
            cause="auth.failures",
            effect="integrity.failure",
            description="Why.",
            max_delay_seconds=600,
            same_device=False,
            source="x.toml",
        ),
    )


def test_a_hypothesis_rule_defaults_to_thirty_minutes_on_the_same_device() -> None:
    [relation] = parse_rule_document(with_relation(), "x.toml").hypotheses

    assert (relation.max_delay_seconds, relation.same_device, relation.description) == (
        1800,
        True,
        None,
    )


def test_a_file_may_hold_only_hypothesis_rules() -> None:
    doc = with_relation()
    del doc["rules"]

    content = parse_rule_document(doc, "x.toml")

    assert (content.rules, len(content.hypotheses)) == ((), 1)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            lambda d: (d.pop("rules"), d.pop("hypotheses")),
            "rules: must hold at least one [[rules]], [[hypotheses]], or [[anomalies]] table",
        ),
        (lambda d: d.update(hypotheses=[]), "hypotheses: must hold at least one [[hypotheses]]"),
        (lambda d: d.update(hypotheses=["x"]), "hypotheses[0]: must be a table"),
        (lambda d: relation_of(d).pop("id"), "hypotheses[0].id: is required"),
        (lambda d: relation_of(d).pop("title"), ".title: is required"),
        (lambda d: relation_of(d).pop("cause"), ".cause: is required: the id of a rule"),
        (lambda d: relation_of(d).update(effect="Not An Id"), ".effect: is required"),
        (
            lambda d: relation_of(d).update(effect="auth.failures"),
            ".effect: must name another rule than cause",
        ),
        (lambda d: relation_of(d).update(max_delay_seconds=0), ".max_delay_seconds: must be"),
        (lambda d: relation_of(d).update(max_delay_seconds=86_401), ".max_delay_seconds: must"),
        (lambda d: relation_of(d).update(same_device=1), ".same_device: must be true or false"),
        (
            lambda d: relation_of(d).update(severity="error"),
            "(auth.guessing-before-tampering).severity: is not a known key",
        ),
    ],
)
def test_invalid_hypothesis_rules_are_refused_with_the_reason(
    change: Callable[[Document], object], message: str
) -> None:
    doc = with_relation()
    change(doc)

    with pytest.raises(RuleError) as refused:
        parse_rule_document(doc, "rules.toml")

    assert any(message in problem for problem in refused.value.problems), refused.value.problems


# -- rule files ---------------------------------------------------------------

VALID_FILE = """
format_version = 1

[[rules]]
id = "{rule_id}"
title = "A rule"
severity = "notice"

[rules.match]
kind = "log"
"""


def write(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


def test_no_directory_means_no_rules() -> None:
    rule_set = load_rules(None)

    assert (rule_set.rules, rule_set.directory, rule_set.files) == ((), None, ())


def test_rule_files_are_read_in_name_order_and_other_files_ignored(tmp_path: Path) -> None:
    write(tmp_path, "b.toml", VALID_FILE.format(rule_id="b.rule"))
    write(tmp_path, "a.toml", VALID_FILE.format(rule_id="a.rule"))
    write(tmp_path, "README.md", "not a rule file")

    rule_set = load_rules(tmp_path)

    assert [rule.rule_id for rule in rule_set.rules] == ["a.rule", "b.rule"]
    assert rule_set.files == ("a.toml", "b.toml")
    assert rule_set.directory == tmp_path


def test_an_empty_directory_has_no_rules(tmp_path: Path) -> None:
    assert load_rules(tmp_path).rules == ()


@pytest.mark.parametrize("missing", ["absent", "file.txt"])
def test_an_unusable_directory_is_reported(tmp_path: Path, missing: str) -> None:
    write(tmp_path, "file.txt", "a file, not a directory")

    with pytest.raises(RuleError, match="cannot be read"):
        load_rules(tmp_path / missing)


def test_problems_of_every_file_are_reported_together(tmp_path: Path) -> None:
    write(tmp_path, "broken.toml", "format_version = 1\n[[rules]\n")
    write(tmp_path, "binary.toml", "")
    (tmp_path / "binary.toml").write_bytes(b"\xff\xfe not utf-8")
    write(tmp_path, "huge.toml", "# " + "x" * (256 * 1024))
    write(tmp_path, "one.toml", VALID_FILE.format(rule_id="same.id"))
    write(tmp_path, "two.toml", VALID_FILE.format(rule_id="same.id"))

    with pytest.raises(RuleError) as refused:
        load_rules(tmp_path)

    problems = refused.value.problems
    assert any(p.startswith("broken.toml: is not valid TOML") for p in problems)
    assert "binary.toml: is not UTF-8 text" in problems
    assert "huge.toml: is larger than 256 KiB" in problems
    assert any(
        p.startswith("two.toml: rule id 'same.id' is already used in one.toml") for p in problems
    )


RELATIONS_FILE = """
format_version = 1

[[hypotheses]]
id = "{relation_id}"
title = "A relation"
cause = "{cause}"
effect = "{effect}"
"""


def relations(relation_id: str, cause: str, effect: str) -> str:
    return RELATIONS_FILE.format(relation_id=relation_id, cause=cause, effect=effect)


def test_hypothesis_rules_may_name_rules_of_other_files(tmp_path: Path) -> None:
    write(tmp_path, "a.toml", VALID_FILE.format(rule_id="a.rule"))
    write(tmp_path, "b.toml", VALID_FILE.format(rule_id="b.rule"))
    write(tmp_path, "c.toml", relations("c", "a.rule", "b.rule"))

    rule_set = load_rules(tmp_path)

    assert [(h.rule_id, h.cause, h.effect, h.source) for h in rule_set.hypotheses] == [
        ("c", "a.rule", "b.rule", "c.toml")
    ]
    assert rule_set.files == ("a.toml", "b.toml", "c.toml")


def test_hypothesis_rules_must_name_loaded_rules(tmp_path: Path) -> None:
    write(tmp_path, "a.toml", VALID_FILE.format(rule_id="a.rule"))
    write(tmp_path, "c.toml", relations("c", "a.rule", "gone"))

    with pytest.raises(RuleError) as refused:
        load_rules(tmp_path)

    assert refused.value.problems == (
        "c.toml: hypothesis 'c': effect 'gone' is not the id of a rule or anomaly detector "
        "in the rule files",
    )


def test_rules_and_hypothesis_rules_share_their_ids(tmp_path: Path) -> None:
    write(tmp_path, "a.toml", VALID_FILE.format(rule_id="a.rule"))
    write(tmp_path, "b.toml", VALID_FILE.format(rule_id="b.rule"))
    write(tmp_path, "c.toml", relations("a.rule", "a.rule", "b.rule"))

    with pytest.raises(RuleError, match=re.escape("rule id 'a.rule' is already used in a.toml")):
        load_rules(tmp_path)


def test_the_number_of_hypothesis_rules_is_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(loader_module, "MAX_HYPOTHESES", 1)
    write(tmp_path, "a.toml", VALID_FILE.format(rule_id="a.rule"))
    write(tmp_path, "b.toml", VALID_FILE.format(rule_id="b.rule"))
    for name in ("c", "d"):
        write(tmp_path, f"{name}.toml", relations(name, "a.rule", "b.rule"))

    with pytest.raises(RuleError, match="2 hypotheses; at most 1 are allowed"):
        load_rules(tmp_path)


def test_the_number_of_rules_is_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loader_module, "MAX_RULES", 1)
    write(tmp_path, "a.toml", VALID_FILE.format(rule_id="a.rule"))
    write(tmp_path, "b.toml", VALID_FILE.format(rule_id="b.rule"))

    with pytest.raises(RuleError, match="at most 1 are allowed"):
        load_rules(tmp_path)


def test_the_number_of_rule_files_is_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(loader_module, "MAX_FILES", 1)
    write(tmp_path, "a.toml", VALID_FILE.format(rule_id="a.rule"))
    write(tmp_path, "b.toml", VALID_FILE.format(rule_id="b.rule"))

    with pytest.raises(RuleError, match="more than 1 rule files"):
        load_rules(tmp_path)
