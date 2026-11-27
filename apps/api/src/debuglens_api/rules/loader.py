"""Reading rule files: TOML documents in the rule format version 1 (ADR-012, ADR-013).

Every ``*.toml`` file in the rules directory holds ``format_version = 1`` and
one or more ``[[rules]]`` tables, ``[[hypotheses]]`` tables, or both.
``schemas/rules-v1.schema.json`` describes the same structure. Files are
parsed with the standard library's ``tomllib``: they are data and are never
executed. Problems are collected across all files and reported together, each
naming the file and the key it concerns.
"""

import math
import re
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from debuglens import Severity
from debuglens_api.rules.model import (
    ATTRIBUTE_PREFIX,
    DEFAULT_MAX_DELAY_SECONDS,
    DEFAULT_WINDOW_SECONDS,
    FIELDS,
    LIST_OPERATORS,
    OPERATORS_BY_KIND,
    ORDER_OPERATORS,
    TEXT_OPERATORS,
    Condition,
    HypothesisRule,
    Operator,
    Rule,
    RuleFile,
    RuleSet,
    Scalar,
    ValueKind,
)

FORMAT_VERSION: Final = 1
MAX_FILE_BYTES: Final = 256 * 1024
MAX_FILES: Final = 200
MAX_RULES: Final = 500
MAX_HYPOTHESES: Final = 500
MAX_DELAY_SECONDS: Final = 86_400
MAX_CONDITIONS: Final = 32
MAX_LIST_ITEMS: Final = 256
MAX_TEXT_LENGTH: Final = 1024
MAX_TITLE_LENGTH: Final = 200
MAX_DESCRIPTION_LENGTH: Final = 2000
MAX_THRESHOLD: Final = 10_000
MAX_WINDOW_SECONDS: Final = 86_400
MAX_ATTRIBUTE_NAME_LENGTH: Final = 128
RULE_ID_PATTERN: Final = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
ATTRIBUTE_NAME_PATTERN: Final = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*")

DOCUMENT_KEYS: Final = ("format_version", "hypotheses", "rules")
RULE_KEYS: Final = (
    "description",
    "enabled",
    "id",
    "match",
    "severity",
    "threshold",
    "title",
    "window_seconds",
)
HYPOTHESIS_KEYS: Final = (
    "cause",
    "description",
    "effect",
    "id",
    "max_delay_seconds",
    "same_device",
    "title",
)
_ID_RULES: Final = (
    "1 to 64 lowercase letters, digits, '.', '_', or '-', starting with a letter or digit"
)
MATCH_KEYS: Final = (*sorted(FIELDS), "attributes")
_SEVERITIES: Final = tuple(severity.value for severity in Severity)


class RuleError(Exception):
    """Rule files that cannot be used; ``problems`` describes each issue."""

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = tuple(problems)
        super().__init__("\n".join(self.problems))


class _Problems:
    def __init__(self, source: str) -> None:
        self.source = source
        self.items: list[str] = []

    def add(self, path: str, message: str) -> None:
        prefix = f"{self.source}: {path}" if path else self.source
        self.items.append(f"{prefix}: {message}")


def load_rules(directory: Path | None) -> RuleSet:
    """Load every rule file in ``directory``; no directory means no rules.

    Raises:
        RuleError: With every problem found, if a file or rule is unusable.
    """
    if directory is None:
        return RuleSet()
    try:
        paths = sorted(path for path in directory.iterdir() if path.suffix == ".toml")
    except OSError as error:
        reason = error.strerror or "not a readable directory"
        raise RuleError([f"the rules directory {directory} cannot be read ({reason})"]) from None
    if len(paths) > MAX_FILES:
        raise RuleError([f"the rules directory holds more than {MAX_FILES} rule files"])
    problems: list[str] = []
    rules: list[Rule] = []
    hypotheses: list[HypothesisRule] = []
    for path in paths:
        try:
            content = parse_rule_document(_read(path), path.name)
        except RuleError as error:
            problems.extend(error.problems)
            continue
        rules.extend(content.rules)
        hypotheses.extend(content.hypotheses)
    problems.extend(_duplicate_ids([*rules, *hypotheses]))
    problems.extend(_unknown_references(hypotheses, {rule.rule_id for rule in rules}))
    if len(rules) > MAX_RULES:
        problems.append(f"the rule files hold {len(rules)} rules; at most {MAX_RULES} are allowed")
    if len(hypotheses) > MAX_HYPOTHESES:
        problems.append(
            f"the rule files hold {len(hypotheses)} hypotheses; at most {MAX_HYPOTHESES} "
            "are allowed"
        )
    if problems:
        raise RuleError(problems)
    return RuleSet(
        rules=tuple(rules),
        hypotheses=tuple(hypotheses),
        directory=directory,
        files=tuple(p.name for p in paths),
    )


def _read(path: Path) -> dict[str, object]:
    try:
        if not path.is_file():
            raise RuleError([f"{path.name}: is not a file"])
        if path.stat().st_size > MAX_FILE_BYTES:
            raise RuleError([f"{path.name}: is larger than {MAX_FILE_BYTES // 1024} KiB"])
        return tomllib.loads(path.read_bytes().decode("utf-8"))
    except OSError as error:
        raise RuleError([f"{path.name}: cannot be read ({error.strerror})"]) from None
    except UnicodeDecodeError:
        raise RuleError([f"{path.name}: is not UTF-8 text"]) from None
    except tomllib.TOMLDecodeError as error:
        raise RuleError([f"{path.name}: is not valid TOML: {error}"]) from None


def _duplicate_ids(rules: Sequence[Rule | HypothesisRule]) -> list[str]:
    first_source: dict[str, str] = {}
    problems: list[str] = []
    for rule in rules:
        if rule.rule_id in first_source:
            problems.append(
                f"{rule.source}: rule id {rule.rule_id!r} is already used in "
                f"{first_source[rule.rule_id]}; rule ids must be unique"
            )
        else:
            first_source[rule.rule_id] = rule.source
    return problems


def _unknown_references(hypotheses: Sequence[HypothesisRule], rule_ids: set[str]) -> list[str]:
    problems: list[str] = []
    for hypothesis in hypotheses:
        for role, rule_id in (("cause", hypothesis.cause), ("effect", hypothesis.effect)):
            if rule_id not in rule_ids:
                problems.append(
                    f"{hypothesis.source}: hypothesis {hypothesis.rule_id!r}: {role} "
                    f"{rule_id!r} is not the id of a rule in the rule files"
                )
    return problems


def parse_rule_document(document: Mapping[str, object], source: str) -> RuleFile:
    """The detection rules and hypothesis rules of one parsed rule file.

    References between files (the rules that hypothesis rules name) are
    checked by :func:`load_rules`, which sees every file.

    Args:
        document: The file's content as parsed by ``tomllib`` (or the
            equivalent JSON data).
        source: The file's name, for messages and the rules' ``source``.

    Raises:
        RuleError: With every problem found in the document.
    """
    problems = _Problems(source)
    _check_keys(problems, "", document, DOCUMENT_KEYS)
    version = document.get("format_version")
    if version is None:
        problems.add("format_version", f"is required; use format_version = {FORMAT_VERSION}")
    elif isinstance(version, bool) or version != FORMAT_VERSION:
        problems.add("format_version", f"must be {FORMAT_VERSION}, the supported rule format")
    rule_tables = document.get("rules")
    hypothesis_tables = document.get("hypotheses")
    if rule_tables is None and hypothesis_tables is None:
        problems.add("rules", "must hold at least one [[rules]] or [[hypotheses]] table")
    rules: list[Rule] = []
    if rule_tables is not None:
        for path, table in _tables(problems, "rules", rule_tables, MAX_RULES):
            rule = _parse_rule(problems, path, table, source)
            if rule is not None:
                rules.append(rule)
    hypotheses: list[HypothesisRule] = []
    if hypothesis_tables is not None:
        for path, table in _tables(problems, "hypotheses", hypothesis_tables, MAX_HYPOTHESES):
            hypothesis = _parse_hypothesis(problems, path, table, source)
            if hypothesis is not None:
                hypotheses.append(hypothesis)
    if problems.items:
        raise RuleError(problems.items)
    return RuleFile(rules=tuple(rules), hypotheses=tuple(hypotheses))


def _tables(problems: _Problems, key: str, value: object, most: int) -> list[tuple[str, object]]:
    """The tables of an array of tables, with their paths; problems if it is not one."""
    if not isinstance(value, list) or not value:
        problems.add(key, f"must hold at least one [[{key}]] table")
        return []
    if len(value) > most:
        problems.add(key, f"must hold at most {most} tables")
        return []
    return [(f"{key}[{index}]", table) for index, table in enumerate(value)]


def _check_keys(
    problems: _Problems, path: str, table: Mapping[str, object], allowed: Sequence[str]
) -> None:
    for key in table:
        if key not in allowed:
            where = f"{path}.{key}" if path else key
            problems.add(where, f"is not a known key; use {', '.join(allowed)}")


def _parse_rule(problems: _Problems, path: str, table: object, source: str) -> Rule | None:
    if not isinstance(table, dict):
        problems.add(path, "must be a table")
        return None
    found_before = len(problems.items)
    rule_id = table.get("id")
    if isinstance(rule_id, str) and RULE_ID_PATTERN.fullmatch(rule_id):
        path = f"{path} ({rule_id})"
    else:
        problems.add(f"{path}.id", f"is required: {_ID_RULES}")
    _check_keys(problems, path, table, RULE_KEYS)
    title = _text(problems, f"{path}.title", table.get("title"), MAX_TITLE_LENGTH, required=True)
    description = _text(
        problems, f"{path}.description", table.get("description"), MAX_DESCRIPTION_LENGTH
    )
    severity = table.get("severity")
    if severity not in _SEVERITIES:
        problems.add(f"{path}.severity", f"is required; use one of {', '.join(_SEVERITIES)}")
    enabled = table.get("enabled", True)
    if not isinstance(enabled, bool):
        problems.add(f"{path}.enabled", "must be true or false")
    threshold = _bounded_integer(
        problems, f"{path}.threshold", table.get("threshold", 1), MAX_THRESHOLD
    )
    window = _bounded_integer(
        problems,
        f"{path}.window_seconds",
        table.get("window_seconds", DEFAULT_WINDOW_SECONDS),
        MAX_WINDOW_SECONDS,
    )
    conditions = _parse_match(problems, f"{path}.match", table.get("match"))
    if (
        len(problems.items) > found_before
        or not isinstance(rule_id, str)
        or title is None
        or not isinstance(enabled, bool)
    ):
        return None
    return Rule(
        rule_id=rule_id,
        title=title,
        severity=Severity(str(severity)),
        conditions=tuple(conditions),
        description=description,
        enabled=enabled,
        threshold=threshold,
        window_seconds=window,
        source=source,
    )


def _parse_hypothesis(
    problems: _Problems, path: str, table: object, source: str
) -> HypothesisRule | None:
    if not isinstance(table, dict):
        problems.add(path, "must be a table")
        return None
    found_before = len(problems.items)
    rule_id = table.get("id")
    if isinstance(rule_id, str) and RULE_ID_PATTERN.fullmatch(rule_id):
        path = f"{path} ({rule_id})"
    else:
        problems.add(f"{path}.id", f"is required: {_ID_RULES}")
    _check_keys(problems, path, table, HYPOTHESIS_KEYS)
    title = _text(problems, f"{path}.title", table.get("title"), MAX_TITLE_LENGTH, required=True)
    description = _text(
        problems, f"{path}.description", table.get("description"), MAX_DESCRIPTION_LENGTH
    )
    cause = _rule_reference(problems, f"{path}.cause", table.get("cause"))
    effect = _rule_reference(problems, f"{path}.effect", table.get("effect"))
    if cause is not None and cause == effect:
        problems.add(f"{path}.effect", "must name another rule than cause")
    max_delay = _bounded_integer(
        problems,
        f"{path}.max_delay_seconds",
        table.get("max_delay_seconds", DEFAULT_MAX_DELAY_SECONDS),
        MAX_DELAY_SECONDS,
    )
    same_device = table.get("same_device", True)
    if not isinstance(same_device, bool):
        problems.add(f"{path}.same_device", "must be true or false")
    if (
        len(problems.items) > found_before
        or not isinstance(rule_id, str)
        or title is None
        or cause is None
        or effect is None
        or not isinstance(same_device, bool)
    ):
        return None
    return HypothesisRule(
        rule_id=rule_id,
        title=title,
        cause=cause,
        effect=effect,
        description=description,
        max_delay_seconds=max_delay,
        same_device=same_device,
        source=source,
    )


def _rule_reference(problems: _Problems, path: str, value: object) -> str | None:
    if isinstance(value, str) and RULE_ID_PATTERN.fullmatch(value):
        return value
    problems.add(path, "is required: the id of a rule in the rule files")
    return None


def _text(
    problems: _Problems, path: str, value: object, max_length: int, *, required: bool = False
) -> str | None:
    if value is None:
        if required:
            problems.add(path, "is required")
        return None
    if not isinstance(value, str) or not value.strip():
        problems.add(path, "must be non-empty text")
        return None
    if len(value) > max_length or "\x00" in value:
        problems.add(path, f"must have at most {max_length} characters and no NUL character")
        return None
    return value


def _bounded_integer(problems: _Problems, path: str, value: object, highest: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= highest:
        problems.add(path, f"must be a whole number from 1 to {highest}")
        return 1
    return value


def _parse_match(problems: _Problems, path: str, table: object) -> list[Condition]:
    if not isinstance(table, dict) or not table:
        problems.add(path, "is required: a table with at least one condition")
        return []
    _check_keys(problems, path, table, MATCH_KEYS)
    conditions: list[Condition] = []
    for key, value in table.items():
        if key == "attributes":
            conditions.extend(_parse_attributes(problems, f"{path}.attributes", value))
        elif key in FIELDS:
            field = FIELDS[key]
            conditions.extend(
                _parse_tests(problems, f"{path}.{key}", key, field.kind, field.choices, value)
            )
    if len(conditions) > MAX_CONDITIONS:
        problems.add(path, f"must have at most {MAX_CONDITIONS} conditions")
    return conditions


def _parse_attributes(problems: _Problems, path: str, value: object) -> list[Condition]:
    if not isinstance(value, list) or not value:
        problems.add(
            path, 'must be a list of tables such as { name = "firmware", equals = "1.2.0" }'
        )
        return []
    conditions: list[Condition] = []
    for index, table in enumerate(value):
        where = f"{path}[{index}]"
        if not isinstance(table, dict):
            problems.add(where, "must be a table with a name and at least one operator")
            continue
        name = table.get("name")
        if (
            not isinstance(name, str)
            or len(name) > MAX_ATTRIBUTE_NAME_LENGTH
            or not ATTRIBUTE_NAME_PATTERN.fullmatch(name)
        ):
            problems.add(
                f"{where}.name",
                "is required: an attribute name such as firmware or wifi.rssi "
                "(lowercase, dot-separated)",
            )
            continue
        tests = {key: item for key, item in table.items() if key != "name"}
        conditions.extend(
            _parse_tests(
                problems, where, f"{ATTRIBUTE_PREFIX}{name}", ValueKind.ANY, frozenset(), tests
            )
        )
    return conditions


def _parse_tests(
    problems: _Problems,
    path: str,
    field: str,
    kind: ValueKind,
    choices: frozenset[str],
    value: object,
) -> list[Condition]:
    if not isinstance(value, dict):
        scalar = _scalar(problems, path, kind, choices, value, Operator.EQUALS)
        return [] if scalar is None else [Condition(field, Operator.EQUALS, scalar)]
    if not value:
        problems.add(path, "must name at least one operator")
        return []
    allowed = OPERATORS_BY_KIND[kind]
    conditions: list[Condition] = []
    for name, operand in value.items():
        where = f"{path}.{name}"
        if name not in allowed:
            problems.add(where, f"is not an operator for this field; use {', '.join(allowed)}")
            continue
        operator = Operator(name)
        expected = _operand(problems, where, kind, choices, operator, operand)
        if expected is not None:
            conditions.append(Condition(field, operator, expected))
    return conditions


def _operand(
    problems: _Problems,
    path: str,
    kind: ValueKind,
    choices: frozenset[str],
    operator: Operator,
    operand: object,
) -> Scalar | tuple[Scalar, ...] | None:
    if operator not in LIST_OPERATORS:
        return _scalar(problems, path, kind, choices, operand, operator)
    if not isinstance(operand, list) or not 1 <= len(operand) <= MAX_LIST_ITEMS:
        problems.add(path, f"must be a list of 1 to {MAX_LIST_ITEMS} values")
        return None
    items = [
        _scalar(problems, f"{path}[{index}]", kind, choices, item, operator)
        for index, item in enumerate(operand)
    ]
    valid = [item for item in items if item is not None]
    return tuple(valid) if len(valid) == len(items) else None


def _scalar(
    problems: _Problems,
    path: str,
    kind: ValueKind,
    choices: frozenset[str],
    value: object,
    operator: Operator,
) -> Scalar | None:
    if kind is ValueKind.CHOICE or kind is ValueKind.SEVERITY:
        allowed = sorted(choices) if kind is ValueKind.CHOICE else list(_SEVERITIES)
        if isinstance(value, str) and value in allowed:
            return value
        problems.add(path, f"must be one of {', '.join(allowed)}")
        return None
    return _plain_scalar(problems, path, kind, value, operator)


def _plain_scalar(
    problems: _Problems, path: str, kind: ValueKind, value: object, operator: Operator
) -> Scalar | None:
    wants_text = kind is ValueKind.TEXT or operator in TEXT_OPERATORS
    wants_number = kind is ValueKind.NUMBER or operator in ORDER_OPERATORS
    if isinstance(value, str) and not wants_number:
        if len(value) <= MAX_TEXT_LENGTH and "\x00" not in value:
            return value
        problems.add(path, f"must have at most {MAX_TEXT_LENGTH} characters and no NUL character")
        return None
    if isinstance(value, bool):
        if not wants_text and not wants_number:
            return value
    elif isinstance(value, int | float) and not wants_text and math.isfinite(value):
        return value
    if wants_text:
        expected = "text"
    elif wants_number:
        expected = "a finite number"
    else:
        expected = "text, a finite number, or a boolean"
    problems.add(path, f"must be {expected}")
    return None
