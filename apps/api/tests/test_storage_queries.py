"""SQLite storage, schema version 2: operators, summaries, queries, and deletion."""

import dataclasses
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import debuglens_api.storage.sqlite as sqlite_module
from debuglens import Event, EventKind, LogPayload, Severity, Source, TelemetryPayload
from debuglens_api.storage.base import (
    EventQuery,
    OperatorExistsError,
    StoreError,
    UnknownDeviceError,
    UnknownOperatorError,
)
from debuglens_api.storage.sqlite import SCHEMA_VERSION, SqliteStore

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
HASH_A = "a" * 64
HASH_B = "b" * 64


def telemetry(device_id: str = "node-1", minutes_ago: int = 0) -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id=device_id),
        payload=TelemetryPayload(metric="temperature", value=21.5),
        occurred_at=NOW - timedelta(minutes=minutes_ago),
    )


def log_entry(device_id: str = "node-1", severity: Severity = Severity.INFO) -> Event:
    return Event(
        name="app.log",
        source=Source(device_id=device_id),
        payload=LogPayload(message="hello"),
        severity=severity,
        occurred_at=NOW,
    )


def query(database: Path, sql: str) -> list[tuple[object, ...]]:
    connection = sqlite3.connect(database)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


# -- migration and health ---------------------------------------------------


def test_a_version_1_database_is_migrated_and_keeps_its_data(database: Path) -> None:
    database.parent.mkdir()
    connection = sqlite3.connect(database)
    for statement in sqlite_module._MIGRATIONS[0]:
        connection.execute(statement)
    connection.execute(
        "INSERT INTO devices (device_id, token_hash, created_at) VALUES (?, ?, ?)",
        ("node-1", HASH_A, NOW.isoformat()),
    )
    connection.execute("PRAGMA user_version = 1")
    connection.commit()
    connection.close()

    store = SqliteStore.open(database)
    try:
        assert [device.device_id for device in store.list_devices()] == ["node-1"]
        assert store.list_operators() == []
        store.check()
    finally:
        store.close()

    assert SCHEMA_VERSION == 2
    assert query(database, "PRAGMA user_version") == [(2,)]
    indexes = {name for (name,) in query(database, "SELECT name FROM sqlite_master")}
    assert {"operators", "events_by_time", "events_by_kind_and_receipt"} <= indexes


def test_a_closed_store_fails_its_check(database: Path) -> None:
    store = SqliteStore.open(database)
    store.check()
    store.close()

    with pytest.raises(StoreError):
        store.check()


# -- operators --------------------------------------------------------------


def test_operators_are_registered_found_and_listed(store: SqliteStore) -> None:
    store.add_operator("bob", HASH_B, NOW)
    store.add_operator("alice", HASH_A, NOW + timedelta(seconds=1))

    found = store.find_active_operator(HASH_A)

    assert found is not None
    assert found.name == "alice"
    assert [operator.name for operator in store.list_operators()] == ["alice", "bob"]
    assert store.find_active_operator("c" * 64) is None


def test_an_operator_name_can_be_registered_only_once(store: SqliteStore) -> None:
    store.add_operator("alice", HASH_A, NOW)

    with pytest.raises(OperatorExistsError):
        store.add_operator("alice", HASH_B, NOW)


def test_operator_tokens_can_be_replaced_and_revoked(store: SqliteStore) -> None:
    store.add_operator("alice", HASH_A, NOW)

    store.replace_operator_token("alice", HASH_B, NOW + timedelta(hours=1))
    assert store.find_active_operator(HASH_A) is None
    assert store.find_active_operator(HASH_B) is not None

    store.revoke_operator("alice", NOW + timedelta(hours=2))
    assert store.find_active_operator(HASH_B) is None
    [alice] = store.list_operators()
    assert not alice.active
    assert alice.token_rotated_at == NOW + timedelta(hours=1)


def test_unknown_operators_are_reported(store: SqliteStore) -> None:
    with pytest.raises(UnknownOperatorError):
        store.replace_operator_token("nobody", HASH_A, NOW)
    with pytest.raises(UnknownOperatorError):
        store.revoke_operator("nobody", NOW)


def test_device_and_operator_token_hashes_are_separate(store: SqliteStore) -> None:
    store.add_device("node-1", HASH_A, NOW)
    store.add_operator("alice", HASH_B, NOW)

    assert store.find_active_operator(HASH_A) is None
    assert store.find_active_device(HASH_B) is None


# -- device summaries and deletion ------------------------------------------


def test_summaries_count_events_and_find_the_latest_receipt(store: SqliteStore) -> None:
    store.add_device("node-1", HASH_A, NOW)
    store.add_device("node-2", HASH_B, NOW)
    store.store_events("node-1", [telemetry()], NOW)
    store.store_events("node-1", [telemetry(minutes_ago=5)], NOW + timedelta(minutes=3))

    first, second = store.device_summaries()

    assert (first.device.device_id, first.event_count) == ("node-1", 2)
    assert first.last_received_at == NOW + timedelta(minutes=3)
    assert (second.device.device_id, second.event_count, second.last_received_at) == (
        "node-2",
        0,
        None,
    )


def test_deleting_a_device_deletes_its_events_only(store: SqliteStore) -> None:
    store.add_device("node-1", HASH_A, NOW)
    store.add_device("node-2", HASH_B, NOW)
    store.store_events("node-1", [telemetry("node-1"), telemetry("node-1", 1)], NOW)
    store.store_events("node-2", [telemetry("node-2")], NOW)

    assert store.delete_device("node-1") == 2

    assert [device.device_id for device in store.list_devices()] == ["node-2"]
    assert store.count_events() == 1
    assert store.find_active_device(HASH_A) is None


def test_deleting_an_unknown_device_fails(store: SqliteStore) -> None:
    with pytest.raises(UnknownDeviceError):
        store.delete_device("node-9")


def test_a_deleted_device_id_can_be_registered_again(store: SqliteStore) -> None:
    store.add_device("node-1", HASH_A, NOW)
    store.delete_device("node-1")

    store.add_device("node-1", HASH_B, NOW)

    assert store.find_active_device(HASH_B) is not None


# -- queries ----------------------------------------------------------------


def test_a_page_reports_whether_more_events_follow(store: SqliteStore) -> None:
    store.add_device("node-1", HASH_A, NOW)
    store.store_events("node-1", [telemetry(minutes_ago=minutes) for minutes in range(3)], NOW)

    first = store.query_events(EventQuery(limit=2))
    rest = store.query_events(EventQuery(limit=2, after=first.events[-1].position))

    assert (len(first.events), first.has_more) == (2, True)
    assert (len(rest.events), rest.has_more) == (1, False)


def test_queries_filter_by_a_set_of_severities(store: SqliteStore) -> None:
    store.add_device("node-1", HASH_A, NOW)
    events = [log_entry(severity=severity) for severity in Severity]
    store.store_events("node-1", events, NOW)

    page = store.query_events(
        EventQuery(limit=10, severities=frozenset({Severity.ERROR, Severity.CRITICAL}))
    )

    severities = {Event.from_json(stored.document).severity for stored in page.events}
    assert severities == {Severity.ERROR, Severity.CRITICAL}


# -- retention --------------------------------------------------------------


def test_expired_events_of_one_kind_are_deleted_by_receipt_time(store: SqliteStore) -> None:
    store.add_device("node-1", HASH_A, NOW)
    old, new = telemetry(minutes_ago=1), telemetry(minutes_ago=2)
    store.store_events("node-1", [old, log_entry()], NOW - timedelta(days=10))
    store.store_events("node-1", [new], NOW)

    deleted = store.delete_events_received_before(EventKind.TELEMETRY, NOW - timedelta(days=1))

    assert deleted == 1
    remaining = {
        Event.from_json(s.document).event_id
        for s in store.query_events(EventQuery(limit=10)).events
    }
    assert old.event_id not in remaining
    assert new.event_id in remaining
    assert store.count_events() == 2  # the old log event is kept: other kind


def test_expired_events_are_deleted_in_small_transactions(
    store: SqliteStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sqlite_module, "_DELETE_CHUNK", 2)
    store.add_device("node-1", HASH_A, NOW)
    store.store_events(
        "node-1", [telemetry(minutes_ago=minutes) for minutes in range(5)], NOW - timedelta(days=9)
    )

    assert store.delete_events_received_before(EventKind.TELEMETRY, NOW) == 5
    assert store.count_events() == 0


def test_events_received_exactly_at_the_cutoff_are_kept(store: SqliteStore) -> None:
    store.add_device("node-1", HASH_A, NOW)
    event = dataclasses.replace(telemetry(), name="sensor.humidity")
    store.store_events("node-1", [event], NOW)

    assert store.delete_events_received_before(EventKind.TELEMETRY, NOW) == 0
    assert store.count_events() == 1
