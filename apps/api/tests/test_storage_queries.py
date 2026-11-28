"""Storage of operators, summaries, queries, deletion, and retention, on every backend."""

import dataclasses
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import debuglens_api.storage.sqlite as sqlite_module
from debuglens import (
    Correlation,
    Event,
    EventKind,
    LogPayload,
    Severity,
    Source,
    TelemetryPayload,
)
from debuglens_api.correlation.engine import correlate_pending_evidence
from debuglens_api.storage.base import (
    DeviceDeletion,
    EventQuery,
    IncidentQuery,
    OperatorExistsError,
    Store,
    StoreError,
    UnknownDeviceError,
    UnknownOperatorError,
    microseconds_since_epoch,
)
from debuglens_api.storage.sqlite import SCHEMA_VERSION, SqliteStore

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
HASH_A = "a" * 64
HASH_B = "b" * 64
TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
FINDING_ID = "0193f0c2-8e21-7f40-a1b2-c3d4e5f6a7b8"


@pytest.fixture
def store(backend_store: Store) -> Store:
    """The behavior tests in this module run against every storage backend."""
    return backend_store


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


# -- SQLite migration -------------------------------------------------------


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

    assert SCHEMA_VERSION == 7
    assert query(database, "PRAGMA user_version") == [(7,)]
    names = {name for (name,) in query(database, "SELECT name FROM sqlite_master")}
    assert {"operators", "events_by_time", "events_by_kind_and_receipt"} <= names
    assert {"rule_queue", "rule_matches", "findings"} <= names
    assert {"metric_samples", "metric_samples_by_device_and_time"} <= names
    assert {
        "incidents",
        "incident_aliases",
        "hypotheses",
        "finding_references",
        "correlation_queue",
        "events_by_trace",
    } <= names
    assert {"analyses", "analysis_events", "analysis_events_by_event"} <= names
    assert {"audit_log", "audit_log_by_time", "audit_log_is_append_only"} <= names


def test_a_version_2_database_is_migrated_without_evaluating_old_events(database: Path) -> None:
    database.parent.mkdir()
    connection = sqlite3.connect(database)
    for migration in sqlite_module._MIGRATIONS[:2]:
        for statement in migration:
            connection.execute(statement)
    connection.execute(
        "INSERT INTO devices (device_id, token_hash, created_at) VALUES (?, ?, ?)",
        ("node-1", HASH_A, NOW.isoformat()),
    )
    old = telemetry()
    connection.execute(
        "INSERT INTO events (event_id, device_id, kind, name, severity, occurred_at_us, "
        "received_at, document) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            str(old.event_id),
            "node-1",
            "telemetry",
            old.name,
            "info",
            microseconds_since_epoch(old.occurred_at),
            NOW.isoformat(),
            old.to_json(),
        ),
    )
    connection.execute("PRAGMA user_version = 2")
    connection.commit()
    connection.close()

    store = SqliteStore.open(database)
    try:
        assert store.count_events() == 1
        assert store.count_pending_events() == 0  # rules apply to events stored from now on
        store.store_events("node-1", [telemetry(minutes_ago=1)], NOW)
        assert store.count_pending_events() == 1
        store.check()
    finally:
        store.close()

    assert query(database, "PRAGMA user_version") == [(SCHEMA_VERSION,)]


def test_a_version_3_database_is_migrated_and_its_findings_are_correlated(
    database: Path,
) -> None:
    database.parent.mkdir()
    connection = sqlite3.connect(database)
    for migration in sqlite_module._MIGRATIONS[:3]:
        for statement in migration:
            connection.execute(statement)
    connection.execute(
        "INSERT INTO devices (device_id, token_hash, created_at) VALUES (?, ?, ?)",
        ("node-1", HASH_A, NOW.isoformat()),
    )
    traced = dataclasses.replace(
        log_entry(severity=Severity.ERROR), correlation=Correlation(trace_id=TRACE)
    )
    other = dataclasses.replace(telemetry(), correlation=Correlation(trace_id=TRACE))
    for event in (traced, other):
        connection.execute(
            "INSERT INTO events (event_id, device_id, kind, name, severity, occurred_at_us, "
            "received_at, document) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                str(event.event_id),
                "node-1",
                event.kind.value,
                event.name,
                event.severity.value,
                microseconds_since_epoch(event.occurred_at),
                NOW.isoformat(),
                event.to_json(),
            ),
        )
    moment = microseconds_since_epoch(traced.occurred_at)
    connection.execute(
        "INSERT INTO findings (finding_id, rule_id, title, severity, device_id, first_seen_us, "
        "last_seen_us, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            FINDING_ID,
            "app.errors",
            "Errors",
            "error",
            "node-1",
            moment,
            moment,
            NOW.isoformat(),
            NOW.isoformat(),
        ),
    )
    connection.execute(
        "INSERT INTO rule_matches (rule_id, event_id, device_id, occurred_at_us, finding_id) "
        "VALUES (?, ?, ?, ?, ?)",
        ("app.errors", str(traced.event_id), "node-1", moment, FINDING_ID),
    )
    connection.execute("PRAGMA user_version = 3")
    connection.commit()
    connection.close()

    store = SqliteStore.open(database)
    try:
        assert store.count_pending_evidence() == 1  # the existing finding is queued
        correlate_pending_evidence(store, (), NOW)
        [incident] = store.query_incidents(IncidentQuery(limit=10)).incidents
        assert [f.finding_id for f in store.findings_of_incident(incident.incident_id, 10)] == [
            FINDING_ID
        ]
        store.check()
    finally:
        store.close()

    # Evidence is indexed by trace when it is correlated; other old events are not.
    rows = query(database, "SELECT event_id, trace_id FROM events")
    indexed = {str(event_id): trace_id for event_id, trace_id in rows}
    assert indexed == {str(traced.event_id): TRACE, str(other.event_id): None}


# -- health -----------------------------------------------------------------


def test_a_closed_store_fails_its_check(store: Store) -> None:
    store.check()
    store.close()

    with pytest.raises(StoreError):
        store.check()


# -- operators --------------------------------------------------------------


def test_operators_are_registered_found_and_listed(store: Store) -> None:
    store.add_operator("bob", HASH_B, NOW)
    store.add_operator("alice", HASH_A, NOW + timedelta(seconds=1))

    found = store.find_active_operator(HASH_A)

    assert found is not None
    assert found.name == "alice"
    assert found.created_at == NOW + timedelta(seconds=1)
    assert [operator.name for operator in store.list_operators()] == ["alice", "bob"]
    assert store.find_active_operator("c" * 64) is None


def test_an_operator_name_can_be_registered_only_once(store: Store) -> None:
    store.add_operator("alice", HASH_A, NOW)

    with pytest.raises(OperatorExistsError):
        store.add_operator("alice", HASH_B, NOW)


def test_operator_tokens_can_be_replaced_and_revoked(store: Store) -> None:
    store.add_operator("alice", HASH_A, NOW)

    store.replace_operator_token("alice", HASH_B, NOW + timedelta(hours=1))
    assert store.find_active_operator(HASH_A) is None
    assert store.find_active_operator(HASH_B) is not None

    store.revoke_operator("alice", NOW + timedelta(hours=2))
    store.revoke_operator("alice", NOW + timedelta(hours=3))
    assert store.find_active_operator(HASH_B) is None
    [alice] = store.list_operators()
    assert not alice.active
    assert alice.token_rotated_at == NOW + timedelta(hours=1)
    assert alice.revoked_at == NOW + timedelta(hours=2)


def test_unknown_operators_are_reported(store: Store) -> None:
    with pytest.raises(UnknownOperatorError):
        store.replace_operator_token("nobody", HASH_A, NOW)
    with pytest.raises(UnknownOperatorError):
        store.revoke_operator("nobody", NOW)


def test_device_and_operator_token_hashes_are_separate(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    store.add_operator("alice", HASH_B, NOW)

    assert store.find_active_operator(HASH_A) is None
    assert store.find_active_device(HASH_B) is None


# -- device summaries and deletion ------------------------------------------


def test_summaries_count_events_and_find_the_latest_receipt(store: Store) -> None:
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


def test_deleting_a_device_deletes_its_events_only(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    store.add_device("node-2", HASH_B, NOW)
    store.store_events("node-1", [telemetry("node-1"), telemetry("node-1", 1)], NOW)
    store.store_events("node-2", [telemetry("node-2")], NOW)

    assert store.delete_device("node-1") == DeviceDeletion(events=2, findings=0, incidents=0)

    assert [device.device_id for device in store.list_devices()] == ["node-2"]
    assert store.count_events() == 1
    assert store.find_active_device(HASH_A) is None


def test_deleting_an_unknown_device_fails(store: Store) -> None:
    with pytest.raises(UnknownDeviceError):
        store.delete_device("node-9")


def test_a_deleted_device_id_can_be_registered_again(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    store.delete_device("node-1")

    store.add_device("node-1", HASH_B, NOW)

    assert store.find_active_device(HASH_B) is not None


# -- queries ----------------------------------------------------------------


def ids(store: Store, query: EventQuery) -> list[str]:
    return [stored.position.event_id for stored in store.query_events(query).events]


def test_a_page_reports_whether_more_events_follow(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    store.store_events("node-1", [telemetry(minutes_ago=minutes) for minutes in range(3)], NOW)

    first = store.query_events(EventQuery(limit=2))
    rest = store.query_events(EventQuery(limit=2, after=first.events[-1].position))

    assert (len(first.events), first.has_more) == (2, True)
    assert (len(rest.events), rest.has_more) == (1, False)


def test_pages_continue_through_events_of_the_same_time_by_event_id(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    events = [telemetry() for _ in range(5)]  # all occurred at NOW
    store.store_events("node-1", events, NOW)

    seen: list[str] = []
    page = store.query_events(EventQuery(limit=2))
    seen.extend(stored.position.event_id for stored in page.events)
    while page.has_more:
        page = store.query_events(EventQuery(limit=2, after=page.events[-1].position))
        seen.extend(stored.position.event_id for stored in page.events)

    assert seen == sorted((str(event.event_id) for event in events), reverse=True)


def test_queries_filter_by_device_kind_and_time(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    store.add_device("node-2", HASH_B, NOW)
    older = telemetry("node-1", minutes_ago=10)
    newer = telemetry("node-2", minutes_ago=5)
    latest = log_entry("node-1")
    store.store_events("node-1", [older, latest], NOW)
    store.store_events("node-2", [newer], NOW)
    older_id, newer_id, latest_id = (str(e.event_id) for e in (older, newer, latest))

    assert ids(store, EventQuery(limit=10)) == [latest_id, newer_id, older_id]
    assert ids(store, EventQuery(limit=10, device_id="node-1")) == [latest_id, older_id]
    assert ids(store, EventQuery(limit=10, device_id="node-3")) == []
    assert ids(store, EventQuery(limit=10, kind=EventKind.LOG)) == [latest_id]
    window = EventQuery(
        limit=10,
        since_us=microseconds_since_epoch(NOW - timedelta(minutes=5)),
        until_us=microseconds_since_epoch(NOW),
    )
    assert ids(store, window) == [newer_id]  # since is inclusive, until exclusive
    [first] = store.query_events(EventQuery(limit=1, device_id="node-1")).events
    assert ids(store, EventQuery(limit=10, device_id="node-1", after=first.position)) == [older_id]


def test_queries_filter_by_a_set_of_severities(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    events = [log_entry(severity=severity) for severity in Severity]
    store.store_events("node-1", events, NOW)

    page = store.query_events(
        EventQuery(limit=10, severities=frozenset({Severity.ERROR, Severity.CRITICAL}))
    )

    severities = {Event.from_json(stored.document).severity for stored in page.events}
    assert severities == {Severity.ERROR, Severity.CRITICAL}


# -- retention --------------------------------------------------------------


def test_expired_events_of_one_kind_are_deleted_by_receipt_time(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    old, new = telemetry(minutes_ago=1), telemetry(minutes_ago=2)
    store.store_events("node-1", [old, log_entry()], NOW - timedelta(days=10))
    store.store_events("node-1", [new], NOW)

    deleted = store.delete_events_received_before(EventKind.TELEMETRY, NOW - timedelta(days=1))

    assert deleted == 1
    remaining = set(ids(store, EventQuery(limit=10)))
    assert str(old.event_id) not in remaining
    assert str(new.event_id) in remaining
    assert store.count_events() == 2  # the old log event is kept: other kind


def test_expired_events_are_deleted_in_small_transactions(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.modules[type(store).__module__], "_DELETE_CHUNK", 2)
    store.add_device("node-1", HASH_A, NOW)
    store.store_events(
        "node-1", [telemetry(minutes_ago=minutes) for minutes in range(5)], NOW - timedelta(days=9)
    )

    assert store.delete_events_received_before(EventKind.TELEMETRY, NOW) == 5
    assert store.count_events() == 0


def test_events_received_exactly_at_the_cutoff_are_kept(store: Store) -> None:
    store.add_device("node-1", HASH_A, NOW)
    event = dataclasses.replace(telemetry(), name="sensor.humidity")
    store.store_events("node-1", [event], NOW)

    assert store.delete_events_received_before(EventKind.TELEMETRY, NOW) == 0
    assert store.count_events() == 1
