"""Operator roles and the audit log on every storage backend (ADR-016)."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from postgresql_testing import PostgresqlDatabase

import debuglens_api.storage.postgresql as postgresql_module
import debuglens_api.storage.sqlite as sqlite_module
from debuglens import Event, Source, TelemetryPayload
from debuglens_api.storage.base import (
    Actor,
    ActorKind,
    AuditAction,
    AuditOutcome,
    AuditQuery,
    DeviceDeletion,
    DeviceExistsError,
    NewAuditEntry,
    OperatorExistsError,
    Role,
    Store,
    TargetKind,
    UnknownDeviceError,
    UnknownOperatorError,
)
from debuglens_api.storage.postgresql import PostgresqlStore
from debuglens_api.storage.sqlite import SqliteStore

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
HASH_A = "a" * 64
HASH_B = "b" * 64
HOST = Actor(ActorKind.HOST, "root")
ALICE = Actor(ActorKind.OPERATOR, "alice")


def entry(
    action: AuditAction = AuditAction.DEVICE_REGISTER,
    *,
    at: datetime = NOW,
    actor: Actor = HOST,
    outcome: AuditOutcome = AuditOutcome.SUCCEEDED,
    target: str | None = "node-1",
    target_kind: TargetKind | None = TargetKind.DEVICE,
    **details: str | int | bool,
) -> NewAuditEntry:
    return NewAuditEntry(
        occurred_at=at,
        actor=actor,
        action=action,
        outcome=outcome,
        target_kind=target_kind,
        target=target,
        details=details,
    )


def everything(store: Store) -> list[tuple[str, str, str | None, dict[str, str | int | bool]]]:
    """(action, outcome, target, details) of every entry, oldest first."""
    page = store.audit_entries(AuditQuery(limit=1000))
    return [
        (item.action, item.outcome, item.target, item.details) for item in reversed(page.entries)
    ]


def reading(device_id: str = "node-1") -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id=device_id),
        payload=TelemetryPayload(metric="temperature", value=21.5),
    )


# -- roles ------------------------------------------------------------------


def test_operators_have_roles_and_are_viewers_by_default(backend_store: Store) -> None:
    backend_store.add_operator("bob", HASH_B, NOW)
    backend_store.add_operator("alice", HASH_A, NOW, role=Role.RESPONDER)

    alice = backend_store.find_active_operator(HASH_A)
    assert alice is not None
    assert alice.role is Role.RESPONDER
    assert [(o.name, o.role) for o in backend_store.list_operators()] == [
        ("alice", Role.RESPONDER),
        ("bob", Role.VIEWER),
    ]


def test_a_role_change_returns_the_previous_role_and_is_recorded(backend_store: Store) -> None:
    backend_store.add_operator("alice", HASH_A, NOW)

    previous = backend_store.set_operator_role(
        "alice",
        Role.ADMIN,
        audit=entry(
            AuditAction.OPERATOR_SET_ROLE,
            target="alice",
            target_kind=TargetKind.OPERATOR,
            role="admin",
        ),
    )

    assert previous is Role.VIEWER
    alice = backend_store.find_active_operator(HASH_A)
    assert alice is not None
    assert alice.role is Role.ADMIN
    assert everything(backend_store) == [
        ("operator.set_role", "succeeded", "alice", {"previous_role": "viewer", "role": "admin"})
    ]


def test_giving_an_operator_their_own_role_changes_and_records_nothing(
    backend_store: Store,
) -> None:
    backend_store.add_operator("alice", HASH_A, NOW, role=Role.ADMIN)

    previous = backend_store.set_operator_role(
        "alice", Role.ADMIN, audit=entry(AuditAction.OPERATOR_SET_ROLE)
    )

    assert previous is Role.ADMIN
    assert everything(backend_store) == []


def test_roles_of_unknown_operators_cannot_be_set(backend_store: Store) -> None:
    with pytest.raises(UnknownOperatorError):
        backend_store.set_operator_role(
            "nobody", Role.ADMIN, audit=entry(AuditAction.OPERATOR_SET_ROLE)
        )

    assert everything(backend_store) == []


# -- administration is recorded with the change ------------------------------


def test_device_administration_is_recorded(backend_store: Store) -> None:
    backend_store.add_device("node-1", HASH_A, NOW, audit=entry(AuditAction.DEVICE_REGISTER))
    backend_store.replace_token("node-1", HASH_B, NOW, audit=entry(AuditAction.DEVICE_ROTATE_TOKEN))
    backend_store.revoke_device("node-1", NOW, audit=entry(AuditAction.DEVICE_REVOKE))
    backend_store.store_events("node-1", [reading(), reading()], NOW)

    deletion = backend_store.delete_device("node-1", audit=entry(AuditAction.DEVICE_DELETE))

    assert deletion == DeviceDeletion(events=2, findings=0, incidents=0)
    assert everything(backend_store) == [
        ("device.register", "succeeded", "node-1", {}),
        ("device.rotate_token", "succeeded", "node-1", {}),
        ("device.revoke", "succeeded", "node-1", {}),
        ("device.delete", "succeeded", "node-1", {"events": 2, "findings": 0, "incidents": 0}),
    ]


def about_alice(action: AuditAction, **details: str | int | bool) -> NewAuditEntry:
    return NewAuditEntry(
        occurred_at=NOW,
        actor=HOST,
        action=action,
        target_kind=TargetKind.OPERATOR,
        target="alice",
        details=details,
    )


def test_operator_administration_is_recorded(backend_store: Store) -> None:
    backend_store.add_operator(
        "alice",
        HASH_A,
        NOW,
        role=Role.RESPONDER,
        audit=about_alice(AuditAction.OPERATOR_REGISTER, role="responder"),
    )
    backend_store.replace_operator_token(
        "alice", HASH_B, NOW, audit=about_alice(AuditAction.OPERATOR_ROTATE_TOKEN)
    )
    backend_store.revoke_operator("alice", NOW, audit=about_alice(AuditAction.OPERATOR_REVOKE))

    assert everything(backend_store) == [
        ("operator.register", "succeeded", "alice", {"role": "responder"}),
        ("operator.rotate_token", "succeeded", "alice", {}),
        ("operator.revoke", "succeeded", "alice", {}),
    ]


def test_a_change_that_fails_records_nothing(backend_store: Store) -> None:
    backend_store.add_device("node-1", HASH_A, NOW)
    backend_store.add_operator("alice", HASH_B, NOW)

    with pytest.raises(DeviceExistsError):
        backend_store.add_device("node-1", "c" * 64, NOW, audit=entry())
    with pytest.raises(UnknownDeviceError):
        backend_store.revoke_device("node-9", NOW, audit=entry(AuditAction.DEVICE_REVOKE))
    with pytest.raises(UnknownDeviceError):
        backend_store.replace_token("node-9", "d" * 64, NOW, audit=entry())
    with pytest.raises(UnknownDeviceError):
        backend_store.delete_device("node-9", audit=entry(AuditAction.DEVICE_DELETE))
    with pytest.raises(OperatorExistsError):
        backend_store.add_operator("alice", "e" * 64, NOW, audit=entry())
    with pytest.raises(UnknownOperatorError):
        backend_store.replace_operator_token("nobody", "f" * 64, NOW, audit=entry())
    with pytest.raises(UnknownOperatorError):
        backend_store.revoke_operator("nobody", NOW, audit=entry())

    assert everything(backend_store) == []


# -- reading the audit log ---------------------------------------------------


def test_entries_are_listed_newest_first_with_what_was_recorded(backend_store: Store) -> None:
    backend_store.record_audit(entry(at=NOW))
    backend_store.record_audit(
        entry(
            AuditAction.CAPSULE_EXPORT,
            at=NOW + timedelta(seconds=1),
            actor=ALICE,
            target="0194a1b2-0000-7000-8000-000000000001",
            target_kind=TargetKind.INCIDENT,
            events=12,
            complete=False,
            note="ünïcode",
        )
    )
    backend_store.record_audit(
        entry(
            AuditAction.RETENTION_DELETE_EVENTS,
            at=NOW + timedelta(seconds=2),
            actor=Actor(ActorKind.SYSTEM, "retention"),
            target=None,
            target_kind=TargetKind.EVENTS,
        )
    )

    page = backend_store.audit_entries(AuditQuery(limit=10))

    assert not page.has_more
    newest, export, first = page.entries
    assert newest.sequence > export.sequence > first.sequence
    assert (newest.action, newest.actor_kind, newest.actor) == (
        "retention.delete_events",
        "system",
        "retention",
    )
    assert (newest.target_kind, newest.target) == ("events", None)
    assert export.occurred_at == NOW + timedelta(seconds=1)
    assert (export.actor_kind, export.actor, export.outcome) == ("operator", "alice", "succeeded")
    assert export.details == {"events": 12, "complete": False, "note": "ünïcode"}
    assert export.details["complete"] is False
    assert (first.target_kind, first.target) == ("device", "node-1")


def test_entries_page_by_sequence(backend_store: Store) -> None:
    for index in range(5):
        backend_store.record_audit(entry(at=NOW + timedelta(seconds=index)))

    first = backend_store.audit_entries(AuditQuery(limit=2))
    second = backend_store.audit_entries(AuditQuery(limit=2, before=first.entries[-1].sequence))
    last = backend_store.audit_entries(AuditQuery(limit=2, before=second.entries[-1].sequence))

    sequences = [item.sequence for page in (first, second, last) for item in page.entries]
    assert sequences == sorted(sequences, reverse=True)
    assert len(set(sequences)) == 5
    assert (first.has_more, second.has_more, last.has_more) == (True, True, False)


def test_entries_are_filtered_exactly(backend_store: Store) -> None:
    backend_store.record_audit(entry(AuditAction.DEVICE_REGISTER, target="node-1"))
    backend_store.record_audit(entry(AuditAction.DEVICE_REGISTER, target="node-10"))
    backend_store.record_audit(
        entry(AuditAction.CAPSULE_EXPORT, actor=ALICE, outcome=AuditOutcome.DENIED, target="x")
    )

    def actions(query: AuditQuery) -> list[tuple[str, str | None]]:
        return [(e.action, e.target) for e in backend_store.audit_entries(query).entries]

    assert actions(AuditQuery(limit=10, target="node-1")) == [("device.register", "node-1")]
    assert actions(AuditQuery(limit=10, actor="alice")) == [("capsule.export", "x")]
    assert actions(AuditQuery(limit=10, outcome=AuditOutcome.DENIED)) == [("capsule.export", "x")]
    assert actions(AuditQuery(limit=10, action=AuditAction.DEVICE_REGISTER)) == [
        ("device.register", "node-10"),
        ("device.register", "node-1"),
    ]
    assert actions(AuditQuery(limit=10, actor="root", target="x")) == []


# -- retention ---------------------------------------------------------------


def test_retention_deletes_older_entries_and_records_that(backend_store: Store) -> None:
    backend_store.record_audit(entry(at=NOW - timedelta(days=40)))
    backend_store.record_audit(entry(at=NOW - timedelta(days=31)))
    backend_store.record_audit(entry(at=NOW - timedelta(days=1)))
    retention = entry(
        AuditAction.RETENTION_DELETE_AUDIT_ENTRIES,
        actor=Actor(ActorKind.SYSTEM, "retention"),
        target=None,
        target_kind=TargetKind.AUDIT_LOG,
        retention_days=30,
    )

    deleted = backend_store.delete_audit_entries_before(NOW - timedelta(days=30), audit=retention)

    assert deleted == 2
    assert everything(backend_store) == [
        ("device.register", "succeeded", "node-1", {}),
        ("retention.delete_audit_entries", "succeeded", None, {"entries": 2, "retention_days": 30}),
    ]
    assert backend_store.delete_audit_entries_before(NOW - timedelta(days=30), audit=retention) == 0
    assert len(everything(backend_store)) == 2  # nothing deleted: nothing recorded


def test_sequence_numbers_are_never_reused(backend_store: Store) -> None:
    backend_store.record_audit(entry(at=NOW - timedelta(days=2)))
    [old] = backend_store.audit_entries(AuditQuery(limit=10)).entries
    backend_store.delete_audit_entries_before(
        NOW, audit=entry(AuditAction.RETENTION_DELETE_AUDIT_ENTRIES, at=NOW)
    )
    backend_store.delete_audit_entries_before(
        NOW + timedelta(days=1),
        audit=entry(AuditAction.RETENTION_DELETE_AUDIT_ENTRIES, at=NOW + timedelta(days=1)),
    )
    backend_store.record_audit(entry(at=NOW + timedelta(days=1)))

    sequences = [e.sequence for e in backend_store.audit_entries(AuditQuery(limit=10)).entries]

    assert min(sequences) > old.sequence


def test_entries_stay_when_what_they_name_is_deleted(backend_store: Store) -> None:
    backend_store.add_device("node-1", HASH_A, NOW, audit=entry())
    backend_store.delete_device("node-1", audit=entry(AuditAction.DEVICE_DELETE))

    assert [action for action, *_ in everything(backend_store)] == [
        "device.register",
        "device.delete",
    ]


# -- append-only and migrations ----------------------------------------------


def test_the_sqlite_database_refuses_to_change_entries(database: Path) -> None:
    store = SqliteStore.open(database)
    try:
        store.record_audit(entry())
    finally:
        store.close()

    connection = sqlite3.connect(database)
    try:
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            connection.execute("UPDATE audit_log SET actor = 'mallory'")
    finally:
        connection.close()


def test_the_postgresql_database_refuses_to_change_entries(
    postgresql: PostgresqlDatabase,
) -> None:
    store = PostgresqlStore.open(postgresql.url, password=postgresql.password)
    try:
        store.record_audit(entry())
    finally:
        store.close()

    with postgresql.connect() as connection, pytest.raises(psycopg.errors.RaiseException):
        connection.execute("UPDATE audit_log SET actor = 'mallory'")


def test_sqlite_operators_from_before_roles_become_admins(database: Path) -> None:
    database.parent.mkdir()
    connection = sqlite3.connect(database)
    for migration in sqlite_module._MIGRATIONS[:5]:
        for statement in migration:
            connection.execute(statement)
    connection.execute(
        "INSERT INTO operators (name, token_hash, created_at) VALUES (?, ?, ?)",
        ("alice", HASH_A, NOW.isoformat()),
    )
    connection.execute("PRAGMA user_version = 5")
    connection.commit()
    connection.close()

    store = SqliteStore.open(database)
    try:
        [alice] = store.list_operators()
        assert alice.role is Role.ADMIN
        store.add_operator("bob", HASH_B, NOW)
        assert [o.role for o in store.list_operators()] == [Role.ADMIN, Role.VIEWER]
    finally:
        store.close()


def test_postgresql_operators_from_before_roles_become_admins(
    postgresql: PostgresqlDatabase,
) -> None:
    with postgresql.connect() as connection:
        connection.execute(postgresql_module._CREATE_VERSION_TABLE)
        connection.execute("INSERT INTO debuglens_schema (version) VALUES (4)")
        for migration in postgresql_module._MIGRATIONS[:4]:
            for statement in migration:
                connection.execute(statement)
        connection.execute(
            "INSERT INTO operators (name, token_hash, created_at) VALUES (%s, %s, %s)",
            ("alice", HASH_A, NOW),
        )

    store = PostgresqlStore.open(postgresql.url, password=postgresql.password)
    try:
        [alice] = store.list_operators()
        assert alice.role is Role.ADMIN
        store.add_operator("bob", HASH_B, NOW)
        assert [o.role for o in store.list_operators()] == [Role.ADMIN, Role.VIEWER]
    finally:
        store.close()


def test_the_database_refuses_unknown_roles(database: Path) -> None:
    SqliteStore.open(database).close()
    connection = sqlite3.connect(database)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO operators (name, token_hash, created_at, role) VALUES (?, ?, ?, ?)",
                ("mallory", HASH_A, NOW.isoformat(), "root"),
            )
    finally:
        connection.close()
