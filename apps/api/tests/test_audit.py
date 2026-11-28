"""Audit actors and how audit entries read (ADR-016)."""

import json
from datetime import UTC, datetime

import pytest

from debuglens_api import audit
from debuglens_api.audit import (
    MAX_NAME_LENGTH,
    RETENTION,
    clean_name,
    details_text,
    entry_document,
    entry_json,
    host_actor,
    operator_actor,
)
from debuglens_api.storage.base import ActorKind, AuditEntry

ENTRY = AuditEntry(
    sequence=7,
    occurred_at=datetime(2026, 11, 28, 10, 0, 0, 123456, tzinfo=UTC),
    actor_kind="operator",
    actor="alice",
    action="capsule.export",
    outcome="succeeded",
    target_kind="incident",
    target="0194a1b2-0000-7000-8000-000000000001",
    details={"events": 12, "complete": True, "bytes": 2048},
)


def test_actors_name_operators_host_accounts_and_retention() -> None:
    assert operator_actor("alice").kind is ActorKind.OPERATOR
    assert operator_actor("alice").name == "alice"
    assert RETENTION.kind is ActorKind.SYSTEM
    assert RETENTION.name == "retention"
    host = host_actor()
    assert host.kind is ActorKind.HOST
    assert host.name
    assert host.name == clean_name(host.name)


def test_a_host_account_without_a_name_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audit, "_account_name", lambda: "\x1b\x07\n")

    assert host_actor().name == "unknown"


def test_names_lose_control_characters_and_are_cut() -> None:
    assert clean_name("  ali\x1b[31mce\n ") == "ali[31mce"
    assert clean_name("\u202eevil") == "evil"
    assert len(clean_name("x" * 500)) == MAX_NAME_LENGTH


def test_an_entry_reads_as_the_api_shows_it() -> None:
    document = entry_document(ENTRY)

    assert document == {
        "sequence": 7,
        "occurred_at": "2026-11-28T10:00:00.123456Z",
        "actor": {"kind": "operator", "name": "alice"},
        "action": "capsule.export",
        "outcome": "succeeded",
        "target": {"kind": "incident", "id": "0194a1b2-0000-7000-8000-000000000001"},
        "details": {"events": 12, "complete": True, "bytes": 2048},
    }
    assert json.loads(entry_json(ENTRY)) == document


def test_an_entry_without_a_target_has_none() -> None:
    entry = AuditEntry(
        sequence=1,
        occurred_at=datetime(2026, 11, 28, tzinfo=UTC),
        actor_kind="system",
        actor="retention",
        action="retention.delete_events",
        outcome="succeeded",
        target_kind=None,
        target=None,
        details={},
    )

    assert entry_document(entry)["target"] is None
    assert entry_document(entry)["occurred_at"] == "2026-11-28T00:00:00Z"


def test_details_read_as_sorted_pairs() -> None:
    assert details_text({"findings": 2, "events": 12, "complete": False}) == (
        "complete=no events=12 findings=2"
    )
    assert details_text({}) == ""
