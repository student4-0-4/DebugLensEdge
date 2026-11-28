"""Who acted, and how audit entries read (ADR-016).

Audit entries are written by the storage adapters, mostly in the same
transaction as the change they record; this module names the actors and turns
entries into text and JSON for the command line and the API.
"""

import getpass
import json
import os
import sys
import unicodedata
from datetime import UTC
from typing import Final

from debuglens_api.storage.base import Actor, ActorKind, AuditEntry, AuditValue

MAX_NAME_LENGTH: Final = 128
"""Longest actor name that is recorded; longer names are cut."""

RETENTION: Final = Actor(ActorKind.SYSTEM, "retention")
"""The actor of retention runs."""


def operator_actor(name: str) -> Actor:
    """The actor for a signed-in operator."""
    return Actor(ActorKind.OPERATOR, clean_name(name))


def host_actor() -> Actor:
    """The actor for a command on the API host: the account that runs this process.

    The name is what the operating system reports: the account's entry in the
    password database on POSIX systems, the user name of the session on
    Windows. It identifies the account; whoever controls the account controls
    the name.
    """
    return Actor(ActorKind.HOST, clean_name(_account_name()) or "unknown")


def _account_name() -> str:
    if sys.platform != "win32":
        import pwd  # noqa: PLC0415 (POSIX only)

        try:
            return pwd.getpwuid(os.geteuid()).pw_name
        except KeyError:
            pass  # an account without an entry: fall back to the environment
    try:
        return getpass.getuser()
    except (OSError, ImportError, KeyError):  # no name in the environment either
        return ""


def clean_name(name: str) -> str:
    """``name`` without control characters, at most :data:`MAX_NAME_LENGTH` long."""
    printable = "".join(
        character for character in name if not unicodedata.category(character).startswith("C")
    )
    return printable.strip()[:MAX_NAME_LENGTH]


def entry_document(entry: AuditEntry) -> dict[str, object]:
    """An audit entry as the API and ``debuglens-api audit list --json`` show it."""
    return {
        "sequence": entry.sequence,
        # RFC 3339 in UTC, as the API writes times.
        "occurred_at": entry.occurred_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "actor": {"kind": entry.actor_kind, "name": entry.actor},
        "action": entry.action,
        "outcome": entry.outcome,
        "target": (
            None if entry.target_kind is None else {"kind": entry.target_kind, "id": entry.target}
        ),
        "details": dict(entry.details),
    }


def entry_json(entry: AuditEntry) -> str:
    """One audit entry as a line of JSON."""
    return json.dumps(entry_document(entry), ensure_ascii=False, separators=(",", ":"))


def details_text(details: dict[str, AuditValue]) -> str:
    """Details as ``key=value`` pairs, sorted by key: ``events=12 findings=2``."""
    return " ".join(f"{key}={_value_text(details[key])}" for key in sorted(details))


def _value_text(value: AuditValue) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return clean_name(str(value))
