"""Reading rule files: TOML documents in the rule format version 1 (ADR-012, ADR-013).

Every ``*.toml`` file in the rules directory holds ``format_version = 1`` and
one or more ``[[rules]]``, ``[[hypotheses]]``, or ``[[anomalies]]`` tables
(ADR-019).
``schemas/rules-v1.schema.json`` describes the same structure. Files are
parsed with the standard library's ``tomllib``: they are data and are never
executed. Problems are collected across all files and reported together, each
naming the file and the key it concerns.
"""

import math
import re
import tomllib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final, TypeVar

from debuglens import Severity
from debuglens_api.anomalies.model import (
    ALLOWED_SEVERITIES,
    DEFAULT_ALPHA,
    DEFAULT_BASELINE_SAMPLES,
    DEFAULT_MIN_SAMPLES,
    DEFAULT_SEVERITY,
    DEFAULT_THRESHOLD,
    AnomalyDetector,
    Direction,
    Method,
)
from debuglens_api.anomalies.model import DEFAULT_WINDOW_SECONDS as DEFAULT_ANOMALY_WINDOW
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
MAX_ANOMALIES: Final = 200
MIN_BASELINE_SAMPLES: Final = 5
MAX_BASELINE_SAMPLES: Final = 1000
MIN_MIN_SAMPLES: Final = 3
MAX_ANOMALY_THRESHOLD: Final = 1000
MIN_MAX_AGE_SECONDS: Final = 60
MAX_MAX_AGE_SECONDS: Final = 2_592_000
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

DOCUMENT_KEYS: Final = ("anomalies", "format_version", "hypotheses", "rules")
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
ANOMALY_KEYS: Final = (
    "alpha",
    "baseline_samples",
    "description",
    "direction",
    "enabled",
    "id",
    "match",
    "max_age_seconds",
    "method",
    "min_deviation",
    "min_samples",
    "severity",
    "threshold",
    "title",
    "window_seconds",
)
ANOMALY_MATCH_KEYS: Final = ("component", "metric", "name", "unit")
_ANOMALY_SEVERITIES: Final = tuple(severity.value for severity in ALLOWED_SEVERITIES)
_METHODS: Final = tuple(method.value for method in Method)
_DIRECTIONS: Final = tuple(direction.value for direction in Direction)
_ID_RULES: Final = (
    "1 to 64 lowercase letters, digits, '.', '_', or '-', starting with a letter or digit"
)
MATCH_KEYS: Final = (*sorted(FIELDS), "attributes")
_SEVERITIES: Final = tuple(severity.value for severity in Severity)


_Parsed = TypeVar("_Parsed", Rule, HypothesisRule, AnomalyDetector)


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
    anomalies: list[AnomalyDetector] = []
    for path in paths:
        try:
            content = parse_rule_document(_read(path), path.name)
        except RuleError as error:
            problems.extend(error.problems)
            continue
        rules.extend(content.rules)
        hypotheses.extend(content.hypotheses)
        anomalies.extend(content.anomalies)
    problems.extend(_duplicate_ids([*rules, *hypotheses, *anomalies]))
    detecting = {rule.rule_id for rule in rules} | {detector.rule_id for detector in anomalies}
    problems.extend(_unknown_references(hypotheses, detecting))
    if len(anomalies) > MAX_ANOMALIES:
        problems.append(
            f"the rule files hold {len(anomalies)} anomaly detectors; at most {MAX_ANOMALIES} "
            "are allowed"
        )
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
        anomalies=tuple(anomalies),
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


def _duplicate_ids(rules: Sequence[Rule | HypothesisRule | AnomalyDetector]) -> list[str]:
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
                    f"{rule_id!r} is not the id of a rule or anomaly detector in the rule files"
                )
    return problems


def parse_rule_document(document: Mapping[str, object], source: str) -> RuleFile:
    """The detection rules, hypothesis rules, and anomaly detectors of one rule file.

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
    anomaly_tables = document.get("anomalies")
    if rule_tables is None and hypothesis_tables is None and anomaly_tables is None:
        problems.add(
            "rules", "must hold at least one [[rules]], [[hypotheses]], or [[anomalies]] table"
        )
    rules = _parsed(problems, "rules", rule_tables, MAX_RULES, _parse_rule)
    hypotheses = _parsed(
        problems, "hypotheses", hypothesis_tables, MAX_HYPOTHESES, _parse_hypothesis
    )
    anomalies = _parsed(problems, "anomalies", anomaly_tables, MAX_ANOMALIES, _parse_anomaly)
    if problems.items:
        raise RuleError(problems.items)
    return RuleFile(rules=tuple(rules), hypotheses=tuple(hypotheses), anomalies=tuple(anomalies))


def _parsed(
    problems: _Problems,
    key: str,
    value: object,
    most: int,
    parse: Callable[[_Problems, str, object, str], _Parsed | None],
) -> list[_Parsed]:
    """The valid items of an optional array of tables; problems for the others."""
    if value is None:
        return []
    parsed = (
        parse(problems, path, table, problems.source)
        for path, table in _tables(problems, key, value, most)
    )
    return [item for item in parsed if item is not None]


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
    problems.add(path, "is required: the id of a rule or anomaly detector in the rule files")
    return None


def _parse_anomaly(  # noqa: PLR0912 - one check per key of the table
    problems: _Problems, path: str, table: object, source: str
) -> AnomalyDetector | None:
    if not isinstance(table, dict):
        problems.add(path, "must be a table")
        return None
    found_before = len(problems.items)
    rule_id = table.get("id")
    if isinstance(rule_id, str) and RULE_ID_PATTERN.fullmatch(rule_id):
        path = f"{path} ({rule_id})"
    else:
        problems.add(f"{path}.id", f"is required: {_ID_RULES}")
    _check_keys(problems, path, table, ANOMALY_KEYS)
    title = _text(problems, f"{path}.title", table.get("title"), MAX_TITLE_LENGTH, required=True)
    description = _text(
        problems, f"{path}.description", table.get("description"), MAX_DESCRIPTION_LENGTH
    )
    severity = table.get("severity", DEFAULT_SEVERITY.value)
    if severity not in _ANOMALY_SEVERITIES:
        problems.add(
            f"{path}.severity",
            f"must be one of {', '.join(_ANOMALY_SEVERITIES)}: a statistical deviation alone "
            "is never an error",
        )
    enabled = table.get("enabled", True)
    if not isinstance(enabled, bool):
        problems.add(f"{path}.enabled", "must be true or false")
    method = table.get("method", Method.MAD.value)
    if method not in _METHODS:
        problems.add(f"{path}.method", f"must be one of {', '.join(_METHODS)}")
    direction = table.get("direction", Direction.BOTH.value)
    if direction not in _DIRECTIONS:
        problems.add(f"{path}.direction", f"must be one of {', '.join(_DIRECTIONS)}")
    baseline = _integer_between(
        problems,
        f"{path}.baseline_samples",
        table.get("baseline_samples", DEFAULT_BASELINE_SAMPLES),
        MIN_BASELINE_SAMPLES,
        MAX_BASELINE_SAMPLES,
    )
    min_samples = _integer_between(
        problems,
        f"{path}.min_samples",
        table.get("min_samples", min(DEFAULT_MIN_SAMPLES, baseline)),
        MIN_MIN_SAMPLES,
        MAX_BASELINE_SAMPLES,
    )
    if min_samples > baseline:
        problems.add(f"{path}.min_samples", "must be at most baseline_samples")
    threshold = _positive_number(
        problems,
        f"{path}.threshold",
        table.get("threshold", DEFAULT_THRESHOLD),
        MAX_ANOMALY_THRESHOLD,
    )
    min_deviation = _number_at_least_zero(
        problems, f"{path}.min_deviation", table.get("min_deviation", 0.0)
    )
    alpha_value = table.get("alpha")
    alpha = DEFAULT_ALPHA
    if alpha_value is not None:
        if method != Method.EWMA.value:
            problems.add(f"{path}.alpha", 'applies only to method = "ewma"')
        elif (
            isinstance(alpha_value, bool)
            or not isinstance(alpha_value, int | float)
            or not 0 < alpha_value < 1
        ):
            problems.add(f"{path}.alpha", "must be a number between 0 and 1 (exclusive)")
        else:
            alpha = float(alpha_value)
    max_age_value = table.get("max_age_seconds")
    max_age = (
        None
        if max_age_value is None
        else _integer_between(
            problems,
            f"{path}.max_age_seconds",
            max_age_value,
            MIN_MAX_AGE_SECONDS,
            MAX_MAX_AGE_SECONDS,
        )
    )
    window = _bounded_integer(
        problems,
        f"{path}.window_seconds",
        table.get("window_seconds", DEFAULT_ANOMALY_WINDOW),
        MAX_WINDOW_SECONDS,
    )
    selection = _parse_anomaly_match(problems, f"{path}.match", table.get("match"))
    if (
        len(problems.items) > found_before
        or not isinstance(rule_id, str)
        or title is None
        or not isinstance(enabled, bool)
        or selection is None
    ):
        return None
    return AnomalyDetector(
        rule_id=rule_id,
        title=title,
        metric=selection["metric"],
        severity=Severity(str(severity)),
        method=Method(str(method)),
        baseline_samples=baseline,
        min_samples=min_samples,
        threshold=threshold,
        direction=Direction(str(direction)),
        min_deviation=min_deviation,
        alpha=alpha,
        max_age_seconds=max_age,
        window_seconds=window,
        unit=selection.get("unit"),
        name=selection.get("name"),
        component=selection.get("component"),
        description=description,
        enabled=enabled,
        source=source,
    )


def _parse_anomaly_match(problems: _Problems, path: str, table: object) -> dict[str, str] | None:
    if not isinstance(table, dict) or "metric" not in table:
        problems.add(path, 'is required: a table with at least metric = "<metric>"')
        return None
    _check_keys(problems, path, table, ANOMALY_MATCH_KEYS)
    selection: dict[str, str] = {}
    for key in ANOMALY_MATCH_KEYS:
        if key in table:
            value = _text(problems, f"{path}.{key}", table[key], MAX_TEXT_LENGTH)
            if value is not None:
                selection[key] = value
    return selection if "metric" in selection else None


def _integer_between(
    problems: _Problems, path: str, value: object, lowest: int, highest: int
) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lowest <= value <= highest:
        problems.add(path, f"must be a whole number from {lowest} to {highest}")
        return lowest
    return value


def _positive_number(problems: _Problems, path: str, value: object, highest: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or not 0 < value <= highest
    ):
        problems.add(path, f"must be a number above 0 and at most {highest}")
        return 1.0
    return float(value)


def _number_at_least_zero(problems: _Problems, path: str, value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value < 0
    ):
        problems.add(path, "must be a finite number of at least 0")
        return 0.0
    return float(value)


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
