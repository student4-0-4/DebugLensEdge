"""Field-level checks shared by event construction and parsing.

Each ``check_*`` function records problems in an :class:`IssueCollector`
instead of raising, so that callers can report every problem at once.
"""

import math
import re
from collections.abc import Mapping
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import TypeAlias, TypeVar
from uuid import UUID

from debuglens import _limits
from debuglens._errors import EventValidationError, ValidationIssue

AttributeValue: TypeAlias = str | int | float | bool
"""Type of an attribute value: a string, a finite number, or a boolean."""

EnumT = TypeVar("EnumT", bound=StrEnum)


class IssueCollector:
    """Accumulates validation issues and raises them together."""

    __slots__ = ("_issues",)

    def __init__(self) -> None:
        self._issues: list[ValidationIssue] = []

    def __bool__(self) -> bool:
        return bool(self._issues)

    def __len__(self) -> int:
        return len(self._issues)

    def add(self, path: str, message: str) -> None:
        """Record one issue at ``path``."""
        self._issues.append(ValidationIssue(path, message))

    def merge(self, prefix: str, error: EventValidationError) -> None:
        """Record the issues of a nested object, below ``prefix``."""
        for issue in error.issues:
            self.add(prefix + issue.path, issue.message)

    def raise_if_any(self) -> None:
        """Raise :class:`EventValidationError` if any issue was recorded."""
        if self._issues:
            raise EventValidationError(self._issues)


def child(path: str, key: str | int) -> str:
    """Extend a JSON Pointer with one reference token (RFC 6901 escaping)."""
    token = str(key).replace("~", "~0").replace("/", "~1")
    return f"{path}/{token}"


def text_problem(value: str) -> str | None:
    """Describe why ``value`` is not acceptable event text, or return None."""
    if "\x00" in value:
        return "must not contain the NUL character (U+0000)"
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return "must be valid Unicode text (unpaired surrogates are not allowed)"
    return None


def check_string(
    issues: IssueCollector,
    path: str,
    value: object,
    *,
    max_length: int,
    min_length: int = 1,
    pattern: re.Pattern[str] | None = None,
    pattern_rule: str = "",
) -> None:
    """Check a string's type, length, optional pattern, and text validity."""
    if not isinstance(value, str):
        issues.add(path, "must be a string")
        return
    if len(value) < min_length:
        issues.add(path, "must not be empty")
    elif len(value) > max_length:
        issues.add(path, f"must be at most {max_length} characters long")
    elif pattern is not None and pattern.fullmatch(value) is None:
        issues.add(path, pattern_rule)
    problem = text_problem(value)
    if problem is not None:
        issues.add(path, problem)


def check_dotted_name(issues: IssueCollector, path: str, value: object) -> None:
    """Check a dotted lowercase name such as ``sensor.temperature``."""
    check_string(
        issues,
        path,
        value,
        max_length=_limits.MAX_NAME_LENGTH,
        pattern=_limits.DOTTED_NAME,
        pattern_rule=(
            "must be a dotted lowercase name such as 'sensor.temperature' "
            "(segments start with a letter; letters, digits, and underscores only)"
        ),
    )


def check_identifier(issues: IssueCollector, path: str, value: object) -> None:
    """Check an operator-chosen identifier such as a device id."""
    check_string(
        issues,
        path,
        value,
        max_length=_limits.MAX_IDENTIFIER_LENGTH,
        pattern=_limits.IDENTIFIER,
        pattern_rule=(
            "must start with a letter or digit and contain only letters, digits, "
            "and the characters . _ : @ / -"
        ),
    )


def check_number(issues: IssueCollector, path: str, value: object) -> None:
    """Check a finite JSON number (booleans are not numbers)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        issues.add(path, "must be a number")
    elif isinstance(value, float) and not math.isfinite(value):
        issues.add(path, "must be a finite number")


def check_timestamp(issues: IssueCollector, path: str, value: object) -> None:
    """Check a timezone-aware datetime with a whole-minute UTC offset."""
    if not isinstance(value, datetime):
        issues.add(path, "must be a datetime")
        return
    offset = value.utcoffset()
    if offset is None:
        issues.add(path, "must be timezone-aware, for example datetime.now(timezone.utc)")
    elif offset % timedelta(minutes=1):
        issues.add(path, "must have a UTC offset of whole minutes")


def check_uuid(issues: IssueCollector, path: str, value: object) -> None:
    """Check a :class:`uuid.UUID` instance."""
    if not isinstance(value, UUID):
        issues.add(path, "must be a uuid.UUID")


def coerce_enum(
    issues: IssueCollector, path: str, value: object, enum_type: type[EnumT]
) -> EnumT | None:
    """Return ``value`` as a member of ``enum_type``, accepting its string values."""
    if isinstance(value, enum_type):
        return value
    if isinstance(value, str):
        try:
            return enum_type(value)
        except ValueError:
            pass
    allowed = ", ".join(repr(member.value) for member in enum_type)
    issues.add(path, f"must be one of {allowed}")
    return None


def freeze_attributes(
    issues: IssueCollector, path: str, value: object
) -> Mapping[str, AttributeValue]:
    """Validate attributes and return a read-only copy.

    The returned mapping is only meaningful when no issue was recorded.
    """
    if not isinstance(value, Mapping):
        issues.add(path, "must be a mapping of attribute names to values")
        return MappingProxyType({})
    if len(value) > _limits.MAX_ATTRIBUTES:
        issues.add(path, f"must have at most {_limits.MAX_ATTRIBUTES} entries")
    frozen: dict[str, AttributeValue] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            issues.add(path, "attribute names must be strings")
            continue
        item_path = child(path, key)
        if len(key) > _limits.MAX_NAME_LENGTH or _limits.DOTTED_NAME.fullmatch(key) is None:
            issues.add(
                item_path,
                f"attribute name must be a dotted lowercase name of at most "
                f"{_limits.MAX_NAME_LENGTH} characters",
            )
        if isinstance(item, bool):
            frozen[key] = item
        elif isinstance(item, int | float):
            check_number(issues, item_path, item)
            frozen[key] = item
        elif isinstance(item, str):
            check_string(
                issues,
                item_path,
                item,
                min_length=0,
                max_length=_limits.MAX_ATTRIBUTE_STRING_LENGTH,
            )
            frozen[key] = item
        else:
            issues.add(item_path, "must be a string, a finite number, or a boolean")
    return MappingProxyType(frozen)
