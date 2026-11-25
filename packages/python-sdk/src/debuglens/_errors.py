"""Errors raised when data does not conform to the event contract."""

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """One reason why an event, or a part of it, is invalid.

    Attributes:
        path: JSON Pointer (RFC 6901) to the offending value, relative to the
            object being validated; the empty string designates the object
            itself. For example ``/source/device_id``.
        message: What is wrong. Messages describe the rule that was violated
            and never repeat the offending value, so they are safe to log or
            return to clients.
    """

    path: str
    message: str

    def __str__(self) -> str:
        return f"{self.path or '/'}: {self.message}"


class EventValidationError(ValueError):
    """Raised when data does not conform to the DebugLens event contract.

    Attributes:
        issues: Every problem found, not only the first one.
    """

    issues: tuple[ValidationIssue, ...]

    def __init__(self, issues: Iterable[ValidationIssue]) -> None:
        self.issues = tuple(issues)
        super().__init__(self._summary())

    def _summary(self) -> str:
        shown = "; ".join(str(issue) for issue in self.issues[:3])
        hidden = len(self.issues) - 3
        suffix = f" (and {hidden} more)" if hidden > 0 else ""
        return f"invalid event: {shown}{suffix}"

    def __reduce__(self) -> tuple[type["EventValidationError"], tuple[tuple[ValidationIssue, ...]]]:
        return (type(self), (self.issues,))
