"""Storage of devices and events: the behavior of every backend, and the SQLite file."""

import dataclasses
import sqlite3
import sys
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import psycopg
import pytest

from debuglens import Event, Severity, Source, TelemetryPayload
from debuglens_api.storage.base import (
    DeviceExistsError,
    EventQuery,
    Store,
    StoreError,
    StoreOutcome,
    UnknownDeviceError,
)
from debuglens_api.storage.sqlite import SCHEMA_VERSION, SqliteStore

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
HASH_A = "a" * 64
HASH_B = "b" * 64

STORED = StoreOutcome.STORED
DUPLICATE = StoreOutcome.DUPLICATE
CONFLICT = StoreOutcome.CONFLICT


@pytest.fixture
def store(backend_store: Store) -> Store:
    """The behavior tests in this module run against every storage backend."""
    return backend_store


@pytest.fixture
def sqlite_store(database: Path) -> Iterator[SqliteStore]:
    opened = SqliteStore.open(database)
    yield opened
    opened.close()


def make_event(device_id: str = "node-1", value: float = 21.5) -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id=device_id),
        payload=TelemetryPayload(metric="temperature", value=value, unit="Cel"),
    )


def query(database: Path, sql: str) -> list[tuple[object, ...]]:
    connection = sqlite3.connect(database)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


# -- the SQLite file: opening and migrating ---------------------------------


def test_opening_creates_the_database_with_the_current_schema(database: Path) -> None:
    SqliteStore.open(database).close()

    assert database.is_file()
    assert query(database, "PRAGMA user_version") == [(SCHEMA_VERSION,)]
    assert query(database, "PRAGMA journal_mode") == [("wal",)]


def test_data_survives_reopening(database: Path) -> None:
    first = SqliteStore.open(database)
    first.add_device("node-1", HASH_A, NOW)
    first.store_events("node-1", [make_event()], NOW)
    first.close()

    reopened = SqliteStore.open(database)
    try:
        assert [device.device_id for device in reopened.list_devices()] == ["node-1"]
        assert reopened.count_events() == 1
    finally:
        reopened.close()


def test_a_database_from_a_newer_version_is_refused_and_left_unchanged(database: Path) -> None:
    SqliteStore.open(database).close()
    connection = sqlite3.connect(database)
    connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    connection.close()

    with pytest.raises(StoreError, match="upgrade debuglens-api"):
        SqliteStore.open(database)

    assert query(database, "PRAGMA user_version") == [(SCHEMA_VERSION + 1,)]
    database.unlink()  # the refused connection was closed (Windows keeps open files)


def test_a_file_that_is_not_a_database_is_refused(database: Path) -> None:
    database.parent.mkdir()
    database.write_bytes(b"not a database " * 100)

    with pytest.raises(StoreError, match="cannot use the database"):
        SqliteStore.open(database)

    database.unlink()


def test_an_unusable_location_is_reported(tmp_path: Path) -> None:
    blocker = tmp_path / "occupied"
    blocker.write_text("a file where the data directory should be")

    with pytest.raises(StoreError, match="cannot open the database"):
        SqliteStore.open(blocker / "debuglens.sqlite3")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file permissions")
def test_new_files_are_accessible_only_by_their_owner(database: Path) -> None:
    SqliteStore.open(database).close()

    assert database.parent.stat().st_mode & 0o077 == 0
    assert database.stat().st_mode & 0o077 == 0


def test_changes_are_visible_to_other_connections_at_once(database: Path) -> None:
    server = SqliteStore.open(database)
    operator = SqliteStore.open(database)
    try:
        operator.add_device("node-1", HASH_A, NOW)
        assert server.find_active_device(HASH_A) is not None

        operator.revoke_device("node-1", NOW)
        assert server.find_active_device(HASH_A) is None
    finally:
        operator.close()
        server.close()


def test_sqlite_rows_hold_the_canonical_document_and_query_columns(
    sqlite_store: SqliteStore, database: Path
) -> None:
    sqlite_store.add_device("node-1", HASH_A, NOW)
    occurred = datetime(2026, 11, 25, 11, 59, 30, 123456, tzinfo=UTC)
    event = dataclasses.replace(make_event(), occurred_at=occurred)
    received = NOW + timedelta(seconds=5)

    sqlite_store.store_events("node-1", [event], received)

    [row] = query(
        database,
        "SELECT event_id, device_id, kind, name, severity, occurred_at_us, received_at, "
        "document FROM events",
    )
    assert row == (
        str(event.event_id),
        "node-1",
        "telemetry",
        "sensor.temperature",
        "info",
        int(occurred.replace(microsecond=0).timestamp()) * 1_000_000 + 123456,
        "2026-11-25T12:00:05.000000+00:00",
        event.to_json(),
    )


# -- devices (every backend) ------------------------------------------------


def test_registered_devices_are_listed_by_id(store: Store) -> None:
    store.add_device("node-2", HASH_B, NOW)
    store.add_device("node-1", HASH_A, NOW + timedelta(seconds=1))

    devices = store.list_devices()

    assert [device.device_id for device in devices] == ["node-1", "node-2"]
    assert devices[0].created_at == NOW + timedelta(seconds=1)
    assert devices[0].created_at.tzinfo is UTC
    assert devices[0].token_rotated_at is None
    assert devices[0].revoked_at is None
    assert devices[0].active


def test_device_ids_are_ordered_byte_by_byte(store: Store) -> None:
    device_ids = ["node-a", "Node-B", "node-B", "node-10", "node-9"]
    for number, device_id in enumerate(device_ids):
        store.add_device(device_id, f"{number:064x}", NOW)

    listed = [device.device_id for device in store.list_devices()]

    assert listed == ["Node-B", "node-10", "node-9", "node-B", "node-a"]
    assert [summary.device.device_id for summary in store.device_summaries()] == listed


def test_a_device_id_can_be_registered_only_once(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)

    with pytest.raises(DeviceExistsError):
        store.add_device("node-1", HASH_B, NOW)

    assert store.find_active_device(HASH_A) is not None
    assert store.find_active_device(HASH_B) is None


def test_devices_are_found_by_the_hash_of_their_token(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)

    device = store.find_active_device(HASH_A)

    assert device is not None
    assert device.device_id == "node-1"
    assert store.find_active_device("c" * 64) is None


def test_a_replaced_token_stops_working(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    later = NOW + timedelta(hours=1)

    store.replace_token("node-1", HASH_B, later)

    assert store.find_active_device(HASH_A) is None
    device = store.find_active_device(HASH_B)
    assert device is not None
    assert device.token_rotated_at == later
    assert device.created_at == NOW


def test_revoked_devices_are_not_found_but_still_listed(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)

    store.revoke_device("node-1", NOW + timedelta(minutes=1))
    store.revoke_device("node-1", NOW + timedelta(minutes=2))

    assert store.find_active_device(HASH_A) is None
    [device] = store.list_devices()
    assert not device.active
    assert device.revoked_at == NOW + timedelta(minutes=1)


def test_a_new_token_re_enables_a_revoked_device(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    store.revoke_device("node-1", NOW)

    store.replace_token("node-1", HASH_B, NOW)

    device = store.find_active_device(HASH_B)
    assert device is not None
    assert device.active


def test_replacing_the_token_of_an_unknown_device_fails(store: Store) -> None:
    with pytest.raises(UnknownDeviceError):
        store.replace_token("node-9", HASH_A, NOW)


def test_revoking_an_unknown_device_fails(store: Store) -> None:
    with pytest.raises(UnknownDeviceError):
        store.revoke_device("node-9", NOW)


# -- events (every backend) -------------------------------------------------


def test_events_are_stored_once_per_event_id(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    events = [make_event(), make_event(value=22.0)]

    assert store.store_events("node-1", events, NOW) == [STORED, STORED]
    assert store.store_events("node-1", events, NOW) == [DUPLICATE, DUPLICATE]
    assert store.count_events() == 2


def test_different_content_under_a_stored_event_id_is_a_conflict(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    event = make_event()
    store.store_events("node-1", [event], NOW)

    changed = dataclasses.replace(event, severity=Severity.WARNING)

    assert store.store_events("node-1", [changed], NOW) == [CONFLICT]
    [stored] = store.query_events(EventQuery(limit=10)).events
    assert stored.document == event.to_json()


def test_an_event_id_stored_by_another_device_is_a_conflict(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    store.add_device("node-2", HASH_B, NOW)
    event = make_event("node-1")
    store.store_events("node-1", [event], NOW)

    assert store.store_events("node-2", [event], NOW) == [CONFLICT]
    assert store.count_events("node-1") == 1
    assert store.count_events("node-2") == 0


def test_repeated_event_ids_within_one_call_are_classified_in_order(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    event = make_event()
    changed = dataclasses.replace(event, severity=Severity.ERROR)

    outcomes = store.store_events("node-1", [event, event, changed], NOW)

    assert outcomes == [STORED, DUPLICATE, CONFLICT]
    assert store.count_events() == 1


def test_stored_events_keep_their_document_and_times(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    occurred = datetime(2026, 11, 25, 11, 59, 30, 123456, tzinfo=UTC)
    event = dataclasses.replace(make_event(), occurred_at=occurred)
    received = NOW + timedelta(seconds=5, microseconds=7)

    store.store_events("node-1", [event], received)

    [stored] = store.query_events(EventQuery(limit=10)).events
    assert stored.document == event.to_json()
    assert stored.received_at == received
    assert stored.received_at.tzinfo is UTC
    assert stored.position.event_id == str(event.event_id)
    assert stored.position.occurred_at_us == (
        int(occurred.replace(microsecond=0).timestamp()) * 1_000_000 + 123456
    )


def test_a_failed_call_stores_nothing(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)

    def interrupted() -> Iterator[Event]:
        yield make_event()
        raise RuntimeError("interrupted")

    with pytest.raises(RuntimeError, match="interrupted"):
        store.store_events("node-1", cast("Sequence[Event]", interrupted()), NOW)

    assert store.count_events() == 0
    assert store.store_events("node-1", [make_event()], NOW) == [STORED]


def test_events_of_unregistered_devices_are_refused(store: Store) -> None:
    with pytest.raises(StoreError) as refused:
        store.store_events("node-9", [make_event("node-9")], NOW)

    # The foreign key refuses them. (PostgreSQL words its messages in the
    # server's language, so the error class is checked, not the text.)
    cause = refused.value.__cause__
    assert isinstance(cause, psycopg.errors.ForeignKeyViolation) or (
        isinstance(cause, sqlite3.IntegrityError) and "FOREIGN KEY" in str(cause)
    )
    assert store.count_events() == 0


def test_concurrent_writes_from_several_threads_are_all_stored(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    events = [make_event(value=float(number)) for number in range(200)]
    batches = [events[start : start + 10] for start in range(0, len(events), 10)]

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda batch: store.store_events("node-1", batch, NOW), batches))

    assert [outcome for result in results for outcome in result] == [STORED] * 200
    assert store.count_events("node-1") == 200


def test_events_are_counted_per_device(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    store.add_device("node-2", HASH_B, NOW)
    store.store_events("node-1", [make_event("node-1"), make_event("node-1")], NOW)
    store.store_events("node-2", [make_event("node-2")], NOW)

    assert store.count_events() == 3
    assert store.count_events("node-1") == 2
    assert store.count_events("node-2") == 1
    assert store.count_events("node-3") == 0
