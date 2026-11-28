"""Roles and the audit log on the command line (ADR-016)."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from debuglens import Event, Source, TelemetryPayload
from debuglens_api.audit import host_actor
from debuglens_api.cli import main
from debuglens_api.operators import authenticate_operator
from debuglens_api.storage.base import (
    Actor,
    ActorKind,
    AuditAction,
    AuditOutcome,
    AuditQuery,
    NewAuditEntry,
    Role,
    TargetKind,
)
from debuglens_api.storage.sqlite import SqliteStore

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def run(capsys: pytest.CaptureFixture[str], *arguments: str) -> tuple[int, str, str]:
    code = main(list(arguments))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def recorded(
    database: Path,
) -> list[tuple[str, str, str, str | None, dict[str, str | int | bool]]]:
    """(actor kind, actor, action, target, details) of every entry, oldest first."""
    store = SqliteStore.open(database)
    try:
        entries = store.audit_entries(AuditQuery(limit=1000)).entries
    finally:
        store.close()
    return [(e.actor_kind, e.actor, e.action, e.target, e.details) for e in reversed(entries)]


# -- roles --------------------------------------------------------------------


def test_new_operators_are_viewers_unless_a_role_is_given(
    capsys: pytest.CaptureFixture[str], database: Path
) -> None:
    run(capsys, "operators", "add", "alice")
    code, token, err = run(capsys, "operators", "add", "bob", "--role", "responder")

    assert code == 0
    assert "Registered operator 'bob' with the role responder." in err
    store = SqliteStore.open(database)
    try:
        bob = authenticate_operator(store, token.strip())
        assert bob is not None
        assert bob.role is Role.RESPONDER
        assert [(o.name, o.role) for o in store.list_operators()] == [
            ("alice", Role.VIEWER),
            ("bob", Role.RESPONDER),
        ]
    finally:
        store.close()


def test_an_unknown_role_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["operators", "add", "alice", "--role", "root"])

    assert exit_info.value.code == 2
    assert "invalid choice: 'root'" in capsys.readouterr().err


def test_set_role_changes_the_role_and_says_from_what(
    capsys: pytest.CaptureFixture[str], database: Path
) -> None:
    run(capsys, "operators", "add", "alice")

    code, out, err = run(capsys, "operators", "set-role", "alice", "admin")
    _, listing, _ = run(capsys, "operators", "list")

    assert code == 0
    assert out == ""
    assert "Changed the role of operator 'alice' from viewer to admin." in err
    assert "sign in again" in err
    assert listing.splitlines()[1].split()[:2] == ["alice", "admin"]
    account = host_actor().name
    assert recorded(database)[-1] == (
        "host",
        account,
        "operator.set_role",
        "alice",
        {"previous_role": "viewer", "role": "admin"},
    )


def test_setting_the_role_an_operator_has_changes_nothing(
    capsys: pytest.CaptureFixture[str], database: Path
) -> None:
    run(capsys, "operators", "add", "alice", "--role", "responder")
    before = recorded(database)

    code, _, err = run(capsys, "operators", "set-role", "alice", "responder")

    assert code == 0
    assert "already has the role responder; nothing changed" in err
    assert recorded(database) == before


def test_roles_of_unknown_operators_are_not_set(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(capsys, "operators", "set-role", "nobody", "admin")

    assert code == 1
    assert "no operator 'nobody' is registered" in err


# -- administration is recorded ---------------------------------------------


def test_device_and_operator_commands_are_recorded_with_the_host_account(
    capsys: pytest.CaptureFixture[str], database: Path
) -> None:
    run(capsys, "devices", "add", "node-1")
    run(capsys, "devices", "rotate", "node-1")
    run(capsys, "devices", "revoke", "node-1")
    store = SqliteStore.open(database)
    try:
        reading = Event(
            name="sensor.temperature",
            source=Source(device_id="node-1"),
            payload=TelemetryPayload(metric="temperature", value=21.5),
        )
        store.store_events("node-1", [reading], NOW)
    finally:
        store.close()
    run(capsys, "devices", "delete", "node-1")  # not confirmed: nothing happens
    run(capsys, "devices", "delete", "node-1", "--yes")
    run(capsys, "operators", "add", "alice", "--role", "admin")
    run(capsys, "operators", "rotate", "alice")
    run(capsys, "operators", "revoke", "alice")
    run(capsys, "operators", "add", "alice")  # already registered: nothing happens

    account = host_actor().name
    assert recorded(database) == [
        ("host", account, "device.register", "node-1", {}),
        ("host", account, "device.rotate_token", "node-1", {}),
        ("host", account, "device.revoke", "node-1", {}),
        ("host", account, "device.delete", "node-1", {"events": 1, "findings": 0, "incidents": 0}),
        ("host", account, "operator.register", "alice", {"role": "admin"}),
        ("host", account, "operator.rotate_token", "alice", {}),
        ("host", account, "operator.revoke", "alice", {}),
    ]


def test_tokens_never_reach_the_audit_log(capsys: pytest.CaptureFixture[str]) -> None:
    _, device_token, _ = run(capsys, "devices", "add", "node-1")
    _, operator_token, _ = run(capsys, "operators", "add", "alice")

    _, table, _ = run(capsys, "audit", "list")
    _, lines, _ = run(capsys, "audit", "list", "--json")

    for token in (device_token.strip(), operator_token.strip()):
        assert token not in table + lines


# -- audit list ---------------------------------------------------------------


def test_the_audit_log_is_listed_newest_first(capsys: pytest.CaptureFixture[str]) -> None:
    run(capsys, "devices", "add", "node-1")
    run(capsys, "operators", "add", "alice")

    code, out, err = run(capsys, "audit", "list")

    assert code == 0
    header, *rows = out.splitlines()
    assert header.split() == [
        "SEQUENCE",
        "TIME",
        "ACTOR",
        "ACTION",
        "OUTCOME",
        "TARGET",
        "DETAILS",
    ]
    newest, oldest = rows
    assert f"host:{host_actor().name}" in newest
    # The account name may contain spaces: read the other columns from the ends.
    assert newest.split()[-4:] == [
        "operator.register",
        "succeeded",
        "operator:alice",
        "role=viewer",
    ]
    assert oldest.split()[-3:] == ["device.register", "succeeded", "device:node-1"]
    assert int(newest.split()[0]) > int(oldest.split()[0])
    assert "Database:" in err


def test_the_audit_log_is_listed_as_json_lines(
    capsys: pytest.CaptureFixture[str], database: Path
) -> None:
    store = SqliteStore.open(database)
    try:
        store.record_audit(
            NewAuditEntry(
                occurred_at=NOW,
                actor=Actor(ActorKind.OPERATOR, "alice"),
                action=AuditAction.CAPSULE_EXPORT,
                outcome=AuditOutcome.DENIED,
                target_kind=TargetKind.INCIDENT,
                target="0194a1b2-0000-7000-8000-000000000001",
                details={"role": "viewer", "permission": "export_capsules"},
            )
        )
    finally:
        store.close()

    code, out, _ = run(capsys, "audit", "list", "--json")

    assert code == 0
    [line] = out.splitlines()
    assert json.loads(line) == {
        "sequence": 1,
        "occurred_at": "2026-11-28T12:00:00Z",
        "actor": {"kind": "operator", "name": "alice"},
        "action": "capsule.export",
        "outcome": "denied",
        "target": {"kind": "incident", "id": "0194a1b2-0000-7000-8000-000000000001"},
        "details": {"permission": "export_capsules", "role": "viewer"},
    }


def test_the_audit_log_is_filtered_and_paged(
    capsys: pytest.CaptureFixture[str], database: Path
) -> None:
    store = SqliteStore.open(database)
    try:
        for index in range(3):
            store.record_audit(
                NewAuditEntry(
                    occurred_at=NOW + timedelta(seconds=index),
                    actor=Actor(ActorKind.HOST, "root"),
                    action=AuditAction.DEVICE_REGISTER,
                    target_kind=TargetKind.DEVICE,
                    target=f"node-{index}",
                )
            )
        store.record_audit(
            NewAuditEntry(
                occurred_at=NOW,
                actor=Actor(ActorKind.OPERATOR, "alice"),
                action=AuditAction.AUDIT_LOG_READ,
                outcome=AuditOutcome.DENIED,
                target_kind=TargetKind.AUDIT_LOG,
            )
        )
    finally:
        store.close()

    _, page, hint = run(
        capsys, "audit", "list", "--json", "--action", "device.register", "--limit", "2"
    )
    targets = [json.loads(line)["target"]["id"] for line in page.splitlines()]
    last = json.loads(page.splitlines()[-1])["sequence"]
    _, rest, _ = run(
        capsys, "audit", "list", "--json", "--action", "device.register", "--before", str(last)
    )
    _, denied, _ = run(capsys, "audit", "list", "--outcome", "denied", "--actor", "alice")
    _, none, nothing = run(capsys, "audit", "list", "--target", "node-9")

    assert targets == ["node-2", "node-1"]
    assert f"older ones follow with --before {last}" in hint
    assert [json.loads(line)["target"]["id"] for line in rest.splitlines()] == ["node-0"]
    assert [row.split()[3] for row in denied.splitlines()[1:]] == ["audit_log.read"]
    assert denied.splitlines()[1].split()[5] == "audit_log"
    assert none == ""
    assert "No audit entries match." in nothing


def test_an_empty_audit_log_says_so(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = run(capsys, "audit", "list")

    assert (code, out) == (0, "")
    assert "The audit log is empty." in err


@pytest.mark.parametrize(
    "arguments",
    [
        ["--limit", "0"],
        ["--limit", "many"],
        ["--before", "0"],
        ["--action", "device.explode"],
        ["--outcome", "maybe"],
    ],
)
def test_invalid_audit_list_options_are_usage_errors(arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["audit", "list", *arguments])

    assert exit_info.value.code == 2
