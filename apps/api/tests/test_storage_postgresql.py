"""PostgreSQL storage: connection rules, schema management, and server behavior (ADR-011).

The behavior shared with SQLite is tested on both backends in ``test_storage.py``
and ``test_storage_queries.py``.
"""

import socket
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import pytest
from postgresql_testing import PostgresqlDatabase

import debuglens_api.storage.postgresql as postgresql_module
from debuglens import Correlation, Event, LogPayload, Severity, Source, TelemetryPayload
from debuglens_api.correlation.engine import correlate_pending_evidence
from debuglens_api.storage.base import (
    EventQuery,
    IncidentQuery,
    StoreError,
    microseconds_since_epoch,
)
from debuglens_api.storage.postgresql import (
    SCHEMA_VERSION,
    PostgresqlStore,
    connection_parameters,
)

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
HASH_A = "a" * 64
TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
FINDING_ID = "0193f0c2-8e21-7f40-a1b2-c3d4e5f6a7b8"


def reading(device_id: str = "node-1") -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id=device_id),
        payload=TelemetryPayload(metric="temperature", value=21.5, unit="Cel"),
        occurred_at=datetime(2026, 11, 25, 11, 59, 30, 123456, tzinfo=UTC),
    )


def with_parameter(url: str, name: str, value: str) -> str:
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}{name}={quote(value, safe='')}"


def closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def open_store(database: PostgresqlDatabase, url: str | None = None) -> PostgresqlStore:
    return PostgresqlStore.open(url or database.url, password=database.password)


# -- connection rules (no server needed) -----------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://debuglens@127.0.0.1/debuglens",
        "postgresql://debuglens@localhost:5432/debuglens",
        "postgresql://debuglens@[::1]/debuglens",
        "postgresql://debuglens@localhost,127.0.0.2/debuglens",
        "postgresql:///debuglens?host=/var/run/postgresql",
        "postgresql://debuglens@%2Fvar%2Frun%2Fpostgresql/debuglens",
        "postgresql://debuglens@db.example.com/debuglens?hostaddr=127.0.0.1",
    ],
)
def test_a_server_on_this_machine_keeps_the_tls_defaults_of_libpq(url: str) -> None:
    assert "sslmode" not in connection_parameters(url)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://debuglens@db.example.com/debuglens",
        "postgresql://debuglens@10.0.0.5:5432/debuglens",
        "postgresql://debuglens@127.0.0.1,db.example.com/debuglens",
        "postgresql://debuglens@localhost/debuglens?hostaddr=10.0.0.5",
    ],
)
def test_a_server_on_another_machine_needs_a_verified_certificate(url: str) -> None:
    assert connection_parameters(url)["sslmode"] == "verify-full"


@pytest.mark.parametrize("mode", ["verify-ca", "verify-full"])
def test_explicit_verified_tls_is_kept(mode: str) -> None:
    url = f"postgresql://debuglens@db.example.com/debuglens?sslmode={mode}"

    assert connection_parameters(url)["sslmode"] == mode


@pytest.mark.parametrize("mode", ["disable", "allow", "prefer", "require"])
def test_unverified_tls_to_another_machine_needs_explicit_permission(mode: str) -> None:
    url = f"postgresql://debuglens@db.example.com/debuglens?sslmode={mode}"

    with pytest.raises(StoreError, match="DEBUGLENS_API_POSTGRESQL_ALLOW_INSECURE"):
        connection_parameters(url)

    assert connection_parameters(url, allow_insecure=True)["sslmode"] == mode


def test_timeout_and_application_name_have_defaults_that_the_url_overrides() -> None:
    defaults = connection_parameters("postgresql://debuglens@127.0.0.1/debuglens")
    chosen = connection_parameters(
        "postgresql://debuglens@127.0.0.1/debuglens?connect_timeout=2&application_name=edge-1"
    )

    assert (defaults["connect_timeout"], defaults["application_name"]) == ("5", "debuglens-api")
    assert (chosen["connect_timeout"], chosen["application_name"]) == ("2", "edge-1")


def test_a_url_that_libpq_cannot_parse_is_reported() -> None:
    with pytest.raises(StoreError, match="invalid PostgreSQL URL"):
        connection_parameters("postgresql://debuglens@127.0.0.1/debuglens?no_such_option=1")


def test_an_unreachable_server_is_reported() -> None:
    url = f"postgresql://debuglens@127.0.0.1:{closed_port()}/debuglens"

    with pytest.raises(StoreError, match="cannot use the PostgreSQL database"):
        PostgresqlStore.open(url)


# -- schema -----------------------------------------------------------------


def test_opening_creates_the_current_schema(postgresql: PostgresqlDatabase) -> None:
    open_store(postgresql).close()

    with postgresql.connect() as connection:
        version = connection.execute("SELECT version FROM debuglens_schema").fetchall()
        tables = connection.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
        ).fetchall()
        indexes = connection.execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'"
        ).fetchall()

    assert version == [(SCHEMA_VERSION,)]
    assert [name for (name,) in tables] == [
        "analyses",
        "analysis_events",
        "audit_log",
        "correlation_queue",
        "debuglens_schema",
        "devices",
        "events",
        "finding_references",
        "findings",
        "hypotheses",
        "incident_aliases",
        "incidents",
        "metric_samples",
        "operators",
        "rule_matches",
        "rule_queue",
    ]
    assert {
        "events_by_device_and_time",
        "events_by_time",
        "events_by_kind_and_receipt",
        "events_by_trace",
        "findings_by_rule_and_device",
        "findings_by_incident",
        "rule_matches_by_device_and_time",
        "rule_matches_by_event",
        "rule_matches_by_finding_and_time",
        "finding_references_by_value",
        "analyses_by_incident",
        "analyses_by_status",
        "analysis_events_by_event",
        "audit_log_by_time",
        "metric_samples_by_device_and_time",
        "metric_samples_by_event",
    } <= {name for (name,) in indexes}


def test_data_survives_reopening(postgresql: PostgresqlDatabase) -> None:
    first = open_store(postgresql)
    first.add_device("node-1", HASH_A, NOW)
    first.store_events("node-1", [reading()], NOW)
    first.close()

    reopened = open_store(postgresql)
    try:
        assert [device.device_id for device in reopened.list_devices()] == ["node-1"]
        assert reopened.count_events() == 1
        reopened.check()
    finally:
        reopened.close()


def test_a_database_from_a_newer_version_is_refused_and_left_unchanged(
    postgresql: PostgresqlDatabase,
) -> None:
    open_store(postgresql).close()
    with postgresql.connect() as connection:
        connection.execute("UPDATE debuglens_schema SET version = %s", (SCHEMA_VERSION + 1,))

    with pytest.raises(StoreError, match="upgrade debuglens-api"):
        open_store(postgresql)

    with postgresql.connect() as connection:
        version = connection.execute("SELECT version FROM debuglens_schema").fetchall()
    assert version == [(SCHEMA_VERSION + 1,)]


def test_a_version_1_database_is_migrated_and_keeps_its_data(
    postgresql: PostgresqlDatabase,
) -> None:
    with postgresql.connect() as connection:
        connection.execute(postgresql_module._CREATE_VERSION_TABLE)
        connection.execute("INSERT INTO debuglens_schema (version) VALUES (1)")
        for statement in postgresql_module._MIGRATIONS[0]:
            connection.execute(statement)
        connection.execute(
            "INSERT INTO devices (device_id, token_hash, created_at) VALUES (%s, %s, %s)",
            ("node-1", HASH_A, NOW),
        )

    store = open_store(postgresql)
    try:
        assert [device.device_id for device in store.list_devices()] == ["node-1"]
        assert store.count_pending_events() == 0
        store.store_events("node-1", [reading()], NOW)
        assert store.count_pending_events() == 1
        store.check()
    finally:
        store.close()

    with postgresql.connect() as connection:
        version = connection.execute("SELECT version FROM debuglens_schema").fetchall()
    assert version == [(SCHEMA_VERSION,)]
    assert SCHEMA_VERSION == 6


def test_a_version_2_database_is_migrated_and_its_findings_are_correlated(
    postgresql: PostgresqlDatabase,
) -> None:
    event = Event(
        name="app.io_error",
        source=Source(device_id="node-1"),
        payload=LogPayload(message="I/O error"),
        severity=Severity.ERROR,
        occurred_at=NOW,
        correlation=Correlation(trace_id=TRACE),
    )
    moment = microseconds_since_epoch(event.occurred_at)
    with postgresql.connect() as connection:
        connection.execute(postgresql_module._CREATE_VERSION_TABLE)
        connection.execute("INSERT INTO debuglens_schema (version) VALUES (2)")
        for migration in postgresql_module._MIGRATIONS[:2]:
            for statement in migration:
                connection.execute(statement)
        connection.execute(
            "INSERT INTO devices (device_id, token_hash, created_at) VALUES (%s, %s, %s)",
            ("node-1", HASH_A, NOW),
        )
        connection.execute(
            "INSERT INTO events (event_id, device_id, kind, name, severity, occurred_at_us, "
            "received_at, document) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (
                str(event.event_id),
                "node-1",
                "log",
                event.name,
                "error",
                moment,
                NOW,
                event.to_json(),
            ),
        )
        connection.execute(
            "INSERT INTO findings (finding_id, rule_id, title, severity, device_id, "
            "first_seen_us, last_seen_us, created_at, updated_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (FINDING_ID, "app.errors", "Errors", "error", "node-1", moment, moment, NOW, NOW),
        )
        connection.execute(
            "INSERT INTO rule_matches (rule_id, event_id, device_id, occurred_at_us, finding_id) "
            "VALUES (%s, %s, %s, %s, %s)",
            ("app.errors", str(event.event_id), "node-1", moment, FINDING_ID),
        )

    store = open_store(postgresql)
    try:
        assert store.count_pending_evidence() == 1  # the existing finding is queued
        correlate_pending_evidence(store, (), NOW)
        [incident] = store.query_incidents(IncidentQuery(limit=10)).incidents
        assert incident.finding_count == 1
        store.check()
    finally:
        store.close()

    with postgresql.connect() as connection:
        indexed = connection.execute("SELECT trace_id FROM events").fetchall()
    assert indexed == [(TRACE,)]


def test_the_check_notices_a_schema_changed_underneath(postgresql: PostgresqlDatabase) -> None:
    store = open_store(postgresql)
    try:
        store.check()
        with postgresql.connect() as connection:
            connection.execute("UPDATE debuglens_schema SET version = %s", (SCHEMA_VERSION + 1,))

        with pytest.raises(StoreError, match="schema version"):
            store.check()
    finally:
        store.close()


def test_several_processes_can_create_the_schema_at_once(postgresql: PostgresqlDatabase) -> None:
    with ThreadPoolExecutor(max_workers=4) as pool:
        stores = list(pool.map(lambda _: open_store(postgresql), range(4)))
    try:
        stores[0].add_device("node-1", HASH_A, NOW)
        assert all(store.find_active_device(HASH_A) is not None for store in stores)
    finally:
        for store in stores:
            store.close()

    with postgresql.connect() as connection:
        version = connection.execute("SELECT version FROM debuglens_schema").fetchall()
    assert version == [(SCHEMA_VERSION,)]


# -- data -------------------------------------------------------------------


def test_changes_are_visible_to_other_stores_at_once(postgresql: PostgresqlDatabase) -> None:
    server = open_store(postgresql)
    operator = open_store(postgresql)
    try:
        operator.add_device("node-1", HASH_A, NOW)
        assert server.find_active_device(HASH_A) is not None

        operator.revoke_device("node-1", NOW)
        assert server.find_active_device(HASH_A) is None
    finally:
        operator.close()
        server.close()


def test_rows_hold_the_canonical_document_and_query_columns(
    postgresql: PostgresqlDatabase,
) -> None:
    store = open_store(postgresql)
    try:
        store.add_device("node-1", HASH_A, NOW)
        event = reading()
        store.store_events("node-1", [event], NOW + timedelta(seconds=5))
    finally:
        store.close()

    with postgresql.connect() as connection:
        [row] = connection.execute(
            "SELECT event_id, device_id, kind, name, severity, occurred_at_us, received_at, "
            "document FROM events"
        ).fetchall()
    assert row == (
        str(event.event_id),
        "node-1",
        "telemetry",
        "sensor.temperature",
        "info",
        int(event.occurred_at.replace(microsecond=0).timestamp()) * 1_000_000 + 123456,
        NOW + timedelta(seconds=5),
        event.to_json(),
    )


def test_times_come_back_in_utc_whatever_the_session_time_zone(
    postgresql: PostgresqlDatabase,
) -> None:
    url = with_parameter(postgresql.url, "options", "-c TimeZone=Asia/Kolkata")
    store = open_store(postgresql, url)
    try:
        store.add_device("node-1", HASH_A, NOW)
        store.store_events("node-1", [reading()], NOW)

        [device] = store.list_devices()
        [summary] = store.device_summaries()
        [stored] = store.query_events(EventQuery(limit=1)).events
    finally:
        store.close()

    for value in (device.created_at, summary.last_received_at, stored.received_at):
        assert value == NOW
        assert value is not None
        assert value.tzinfo is UTC


def test_values_are_bound_as_data(postgresql: PostgresqlDatabase) -> None:
    hostile = "node-'%s\"); DROP TABLE events; --"
    store = open_store(postgresql)
    try:
        store.add_device(hostile, HASH_A, NOW)

        assert [device.device_id for device in store.list_devices()] == [hostile]
        assert store.count_events(hostile) == 0
    finally:
        store.close()


# -- connections ------------------------------------------------------------


def test_a_wrong_password_is_refused_without_echoing_it(postgresql: PostgresqlDatabase) -> None:
    if postgresql.password is None:
        pytest.skip("the test server trusts its clients without a password")

    with pytest.raises(StoreError, match="cannot use the PostgreSQL database") as refused:
        PostgresqlStore.open(postgresql.url, password="wrong-password-canary")

    assert "wrong-password-canary" not in str(refused.value)


def test_connections_closed_by_the_server_are_replaced(postgresql: PostgresqlDatabase) -> None:
    store = open_store(postgresql)
    try:
        store.add_device("node-1", HASH_A, NOW)
        with postgresql.connect() as connection:
            terminated = connection.execute(
                "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> pg_backend_pid()"
            ).fetchall()
        assert terminated[0][0] >= 1  # the store's pooled connection

        assert [device.device_id for device in store.list_devices()] == ["node-1"]
        store.check()
    finally:
        store.close()
