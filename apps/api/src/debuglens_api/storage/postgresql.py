"""PostgreSQL storage adapter (psycopg 3), installed with ``debuglens-api[postgresql]``.

Selected with ``DEBUGLENS_API_POSTGRESQL_URL`` (ADR-011). The database holds
registered devices, operators, and accepted events in the same shape as the
SQLite adapter. Its schema is versioned in the ``debuglens_schema`` table and
migrated forward automatically, under an advisory lock so that several
processes may start at once; a database written by a newer version is
refused. Connections come from a small pool, and values reach SQL only as
bound parameters.

A server on another machine is reached over TLS that verifies its certificate
and host name (``sslmode=verify-full``), unless the URL asks for
``sslmode=verify-ca``; weaker modes are refused unless explicitly allowed.
"""

import ipaddress
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any, Final, Self

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool

from debuglens import Event, EventKind, Severity
from debuglens_api.storage.base import (
    Device,
    DeviceExistsError,
    DeviceSummary,
    EventPage,
    EventPosition,
    EventQuery,
    Finding,
    FindingPage,
    FindingQuery,
    FindingSpan,
    NewFinding,
    Operator,
    OperatorExistsError,
    PendingEvent,
    RuleActivity,
    RuleWork,
    StoredEvent,
    StoreError,
    StoreOutcome,
    UnknownDeviceError,
    UnknownOperatorError,
    microseconds_since_epoch,
)

Connection = psycopg.Connection[TupleRow]

_POOL_MAX_SIZE: Final = 10
_POOL_TIMEOUT_SECONDS: Final = 5.0
_CHECK_TIMEOUT_SECONDS: Final = 2.0
_CONNECT_TIMEOUT_SECONDS: Final = 5
_DELETE_CHUNK: Final = 5_000
_APPLICATION_NAME: Final = "debuglens-api"
_MIGRATION_LOCK: Final = 0x44_42_4C_45_4E_53  # advisory lock key ("DBLENS") for migrations
_EVALUATION_LOCK: Final = 0x44_42_52_55_4C_45  # advisory lock key ("DBRULE"): one rule evaluator
_VERIFIED_SSL_MODES: Final = frozenset({"verify-ca", "verify-full"})

# One tuple of statements per schema version. Never edit a released
# migration: append a new one. Identifiers compare byte by byte (COLLATE "C"),
# so ordering and paging match the SQLite adapter.
_MIGRATIONS: Final[tuple[tuple[str, ...], ...]] = (
    (
        """
        CREATE TABLE devices (
            device_id        TEXT COLLATE "C" PRIMARY KEY,
            token_hash       TEXT NOT NULL UNIQUE,
            created_at       TIMESTAMPTZ NOT NULL,
            token_rotated_at TIMESTAMPTZ,
            revoked_at       TIMESTAMPTZ
        )
        """,
        """
        CREATE TABLE operators (
            name             TEXT COLLATE "C" PRIMARY KEY,
            token_hash       TEXT NOT NULL UNIQUE,
            created_at       TIMESTAMPTZ NOT NULL,
            token_rotated_at TIMESTAMPTZ,
            revoked_at       TIMESTAMPTZ
        )
        """,
        """
        CREATE TABLE events (
            event_id       TEXT COLLATE "C" PRIMARY KEY,
            device_id      TEXT COLLATE "C" NOT NULL REFERENCES devices (device_id),
            kind           TEXT NOT NULL,
            name           TEXT NOT NULL,
            severity       TEXT NOT NULL,
            occurred_at_us BIGINT NOT NULL,
            received_at    TIMESTAMPTZ NOT NULL,
            document       TEXT NOT NULL
        )
        """,
        "CREATE INDEX events_by_device_and_time ON events (device_id, occurred_at_us, event_id)",
        "CREATE INDEX events_by_time ON events (occurred_at_us, event_id)",
        "CREATE INDEX events_by_kind_and_receipt ON events (kind, received_at)",
    ),
    (
        """
        CREATE TABLE rule_queue (
            seq      BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            event_id TEXT COLLATE "C" NOT NULL UNIQUE
                     REFERENCES events (event_id) ON DELETE CASCADE
        )
        """,
        """
        CREATE TABLE findings (
            finding_id    TEXT COLLATE "C" PRIMARY KEY,
            rule_id       TEXT COLLATE "C" NOT NULL,
            title         TEXT NOT NULL,
            severity      TEXT NOT NULL,
            device_id     TEXT COLLATE "C" NOT NULL REFERENCES devices (device_id),
            first_seen_us BIGINT NOT NULL,
            last_seen_us  BIGINT NOT NULL,
            created_at    TIMESTAMPTZ NOT NULL,
            updated_at    TIMESTAMPTZ NOT NULL
        )
        """,
        "CREATE INDEX findings_by_rule_and_device ON findings (rule_id, device_id, last_seen_us)",
        "CREATE INDEX findings_by_device ON findings (device_id)",
        """
        CREATE TABLE rule_matches (
            rule_id        TEXT COLLATE "C" NOT NULL,
            event_id       TEXT COLLATE "C" NOT NULL
                           REFERENCES events (event_id) ON DELETE CASCADE,
            device_id      TEXT COLLATE "C" NOT NULL,
            occurred_at_us BIGINT NOT NULL,
            finding_id     TEXT COLLATE "C" REFERENCES findings (finding_id) ON DELETE CASCADE,
            PRIMARY KEY (rule_id, event_id)
        )
        """,
        "CREATE INDEX rule_matches_by_device_and_time "
        "ON rule_matches (rule_id, device_id, occurred_at_us)",
        "CREATE INDEX rule_matches_by_event ON rule_matches (event_id)",
        "CREATE INDEX rule_matches_by_finding ON rule_matches (finding_id)",
    ),
)

SCHEMA_VERSION: Final = len(_MIGRATIONS)
"""Schema version written by this version of the service."""

_CREATE_VERSION_TABLE: Final = """
    CREATE TABLE debuglens_schema (
        singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
        version   INTEGER NOT NULL
    )
"""

# Every value is a bound parameter; unused filters are bound to NULL. Without
# server-side prepared statements, each query is planned for its own values,
# so the unused conditions cost nothing.
_QUERY_EVENTS: Final = """
    SELECT event_id, occurred_at_us, received_at, document FROM events
    WHERE (%(device_id)s::text IS NULL OR device_id = %(device_id)s::text)
      AND (%(kind)s::text IS NULL OR kind = %(kind)s::text)
      AND severity = ANY (%(severities)s::text[])
      AND (%(since)s::bigint IS NULL OR occurred_at_us >= %(since)s::bigint)
      AND (%(until)s::bigint IS NULL OR occurred_at_us < %(until)s::bigint)
      AND (
          %(after_time)s::bigint IS NULL
          OR (occurred_at_us, event_id) < (%(after_time)s::bigint, %(after_id)s::text)
      )
    ORDER BY occurred_at_us DESC, event_id DESC
    LIMIT %(limit)s
"""
_QUERY_FINDINGS: Final = """
    SELECT f.finding_id, f.rule_id, f.title, f.severity, f.device_id, f.first_seen_us,
           f.last_seen_us,
           (SELECT COUNT(*) FROM rule_matches AS m WHERE m.finding_id = f.finding_id),
           f.created_at, f.updated_at
    FROM findings AS f
    WHERE (%(rule_id)s::text IS NULL OR f.rule_id = %(rule_id)s::text)
      AND (%(device_id)s::text IS NULL OR f.device_id = %(device_id)s::text)
      AND f.severity = ANY (%(severities)s::text[])
      AND (%(after)s::text IS NULL OR f.finding_id < %(after)s::text)
    ORDER BY f.finding_id DESC
    LIMIT %(limit)s
"""
_GET_FINDING: Final = """
    SELECT f.finding_id, f.rule_id, f.title, f.severity, f.device_id, f.first_seen_us,
           f.last_seen_us,
           (SELECT COUNT(*) FROM rule_matches AS m WHERE m.finding_id = f.finding_id),
           f.created_at, f.updated_at
    FROM findings AS f
    WHERE f.finding_id = %s
"""


def connection_parameters(url: str, *, allow_insecure: bool = False) -> dict[str, Any]:
    """The libpq connection parameters for ``url``, with this service's defaults.

    Adds a connection timeout and an application name unless the URL sets
    them. A server that is not on this machine must be reached over TLS that
    verifies its certificate: ``sslmode`` defaults to ``verify-full`` for it,
    and a weaker explicit mode is refused unless ``allow_insecure`` is true.

    Raises:
        StoreError: If libpq cannot parse ``url``, or the TLS rule refuses it.
    """
    try:
        parameters = conninfo_to_dict(url)
    except psycopg.Error as error:
        raise StoreError(f"invalid PostgreSQL URL: {error}") from error
    if not all(_is_on_this_machine(address) for address in _server_addresses(parameters)):
        ssl_mode = parameters.get("sslmode")
        if ssl_mode is None:
            parameters["sslmode"] = "verify-full"
        elif ssl_mode not in _VERIFIED_SSL_MODES and not allow_insecure:
            raise StoreError(
                f"the PostgreSQL server is on another machine, but sslmode={ssl_mode} does "
                "not verify its certificate; remove sslmode to use verify-full, or set "
                "DEBUGLENS_API_POSTGRESQL_ALLOW_INSECURE=true on a network you trust completely"
            )
    parameters.setdefault("connect_timeout", str(_CONNECT_TIMEOUT_SECONDS))
    parameters.setdefault("application_name", _APPLICATION_NAME)
    return parameters


def _entries(value: object) -> list[str]:
    return [] if not value else [entry.strip() for entry in str(value).split(",")]


def _server_addresses(parameters: Mapping[str, Any]) -> list[str]:
    """Where libpq connects: each ``hostaddr`` entry if given, else its ``host`` entry."""
    hosts = _entries(parameters.get("host"))
    addresses = _entries(parameters.get("hostaddr"))
    if not addresses:
        return hosts or [""]
    if not hosts:
        return addresses
    return [address or host for host, address in zip(hosts, addresses, strict=False)]


def _is_on_this_machine(address: str) -> bool:
    if not address or address.startswith(("/", "@")):
        return True  # libpq's default, a Unix-domain socket directory, or an abstract socket
    if address.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(address.strip("[]")).is_loopback
    except ValueError:
        return False


def _migrate(connection: Connection) -> None:
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(%s::bigint)", (_MIGRATION_LOCK,))
        exists = connection.execute("SELECT to_regclass('debuglens_schema') IS NOT NULL")
        if not _single(exists.fetchone()):
            connection.execute(_CREATE_VERSION_TABLE)
            connection.execute("INSERT INTO debuglens_schema (version) VALUES (0)")
        version: int = _single(
            connection.execute("SELECT version FROM debuglens_schema").fetchone()
        )
        if version > SCHEMA_VERSION:
            raise StoreError(
                f"the database uses schema version {version}, but this version of "
                f"debuglens-api supports up to {SCHEMA_VERSION}; upgrade debuglens-api"
            )
        for migration in _MIGRATIONS[version:]:
            for statement in migration:
                connection.execute(statement)
        connection.execute("UPDATE debuglens_schema SET version = %s", (SCHEMA_VERSION,))


def _single(row: TupleRow | None) -> Any:
    """The first value of a row that must exist."""
    if row is None:
        raise StoreError("the database returned no row")
    return row[0]


class PostgresqlStore:
    """Device, operator, and event storage in a PostgreSQL database.

    Safe to share between threads: each operation takes a connection from a
    pool. Database failures, including an unreachable server, are raised as
    :class:`StoreError`.
    """

    def __init__(self, pool: ConnectionPool[Connection]) -> None:
        """Wrap an open pool; use :meth:`open` to connect to a database."""
        self._pool = pool

    @classmethod
    def open(cls, url: str, *, password: str | None = None, allow_insecure: bool = False) -> Self:
        """Connect to the database at ``url``, creating or migrating its schema as needed.

        Args:
            url: A PostgreSQL URL (or libpq connection string).
            password: The password, unless a PostgreSQL password file provides it.
            allow_insecure: Allow a server on another machine without
                verified TLS (see :func:`connection_parameters`).

        Raises:
            StoreError: If the URL is unsuitable, the server cannot be reached or
                refuses the connection, or the schema was written by a newer
                version of the service.
        """
        conninfo = make_conninfo("", **connection_parameters(url, allow_insecure=allow_insecure))
        options: dict[str, Any] = {"autocommit": True, "prepare_threshold": None}
        if password is not None:
            options["password"] = password
        # One direct connection first: it reports why a connection fails
        # (where the pool would only time out) and migrates the schema.
        try:
            with psycopg.connect(conninfo, **options) as connection:
                _migrate(connection)
        except psycopg.Error as error:
            raise StoreError(f"cannot use the PostgreSQL database: {error}") from error
        pool: ConnectionPool[Connection] = ConnectionPool(
            conninfo,
            kwargs=options,
            min_size=1,
            max_size=_POOL_MAX_SIZE,
            timeout=_POOL_TIMEOUT_SECONDS,
            name="debuglens",
            open=False,
            check=ConnectionPool.check_connection,
        )
        try:
            pool.open(wait=True, timeout=_POOL_TIMEOUT_SECONDS)
        except psycopg.Error as error:
            pool.close()
            raise StoreError(f"cannot use the PostgreSQL database: {error}") from error
        return cls(pool)

    def close(self) -> None:
        """Close the pool's connections."""
        self._pool.close()

    def check(self) -> None:
        """Verify that the database answers and has the expected schema."""
        with self._connection(timeout=_CHECK_TIMEOUT_SECONDS) as db:
            version = _single(db.execute("SELECT version FROM debuglens_schema").fetchone())
        if version != SCHEMA_VERSION:
            raise StoreError(
                f"the database uses schema version {version}, expected {SCHEMA_VERSION}"
            )

    @contextmanager
    def _connection(self, timeout: float = _POOL_TIMEOUT_SECONDS) -> Iterator[Connection]:
        try:
            with self._pool.connection(timeout=timeout) as connection:
                yield connection
        except psycopg.Error as error:
            raise StoreError(f"database error: {error}") from error

    @contextmanager
    def _transaction(self) -> Iterator[Connection]:
        with self._connection() as connection, connection.transaction():
            yield connection

    # -- devices -----------------------------------------------------------

    def add_device(self, device_id: str, token_hash: str, now: datetime) -> None:
        """Register a device. Raises :class:`DeviceExistsError`."""
        with self._connection() as db:
            added = db.execute(
                "INSERT INTO devices (device_id, token_hash, created_at) VALUES (%s, %s, %s) "
                "ON CONFLICT (device_id) DO NOTHING",
                (device_id, token_hash, now),
            ).rowcount
        if added == 0:
            raise DeviceExistsError(device_id)

    def replace_token(self, device_id: str, token_hash: str, now: datetime) -> None:
        """Store a new token hash and re-enable the device. Raises :class:`UnknownDeviceError`."""
        with self._connection() as db:
            updated = db.execute(
                "UPDATE devices SET token_hash = %s, token_rotated_at = %s, revoked_at = NULL "
                "WHERE device_id = %s",
                (token_hash, now, device_id),
            ).rowcount
        if updated == 0:
            raise UnknownDeviceError(device_id)

    def revoke_device(self, device_id: str, now: datetime) -> None:
        """Disable a device's token; its events are kept. Raises :class:`UnknownDeviceError`."""
        with self._connection() as db:
            updated = db.execute(
                "UPDATE devices SET revoked_at = COALESCE(revoked_at, %s) WHERE device_id = %s",
                (now, device_id),
            ).rowcount
        if updated == 0:
            raise UnknownDeviceError(device_id)

    def delete_device(self, device_id: str) -> int:
        """Delete a device, its events, and its findings in one transaction.

        Returns the number of deleted events. Raises :class:`UnknownDeviceError`.
        """
        with self._transaction() as db:
            # Locking the device row makes concurrent ingestion for it wait,
            # and then fail its foreign key check, instead of racing the delete.
            exists = db.execute(
                "SELECT 1 FROM devices WHERE device_id = %s FOR UPDATE", (device_id,)
            ).fetchone()
            if exists is None:
                raise UnknownDeviceError(device_id)
            db.execute("DELETE FROM findings WHERE device_id = %s", (device_id,))
            deleted = db.execute("DELETE FROM events WHERE device_id = %s", (device_id,)).rowcount
            db.execute("DELETE FROM devices WHERE device_id = %s", (device_id,))
        return deleted

    def list_devices(self) -> list[Device]:
        """All registered devices, ordered by id."""
        with self._connection() as db:
            rows = db.execute(
                "SELECT device_id, created_at, token_rotated_at, revoked_at "
                "FROM devices ORDER BY device_id"
            ).fetchall()
        return [_device(row) for row in rows]

    def device_summaries(self) -> list[DeviceSummary]:
        """All registered devices with their event counts, ordered by id."""
        with self._connection() as db:
            rows = db.execute(
                "SELECT d.device_id, d.created_at, d.token_rotated_at, d.revoked_at, "
                "COUNT(e.event_id), MAX(e.received_at) "
                "FROM devices AS d LEFT JOIN events AS e ON e.device_id = d.device_id "
                "GROUP BY d.device_id ORDER BY d.device_id"
            ).fetchall()
        return [
            DeviceSummary(
                device=_device(row[:4]),
                event_count=row[4],
                last_received_at=_optional_utc(row[5]),
            )
            for row in rows
        ]

    def find_active_device(self, token_hash: str) -> Device | None:
        """The active device holding the token with this hash, if any."""
        with self._connection() as db:
            row = db.execute(
                "SELECT device_id, created_at, token_rotated_at, revoked_at FROM devices "
                "WHERE token_hash = %s AND revoked_at IS NULL",
                (token_hash,),
            ).fetchone()
        return None if row is None else _device(row)

    # -- operators -----------------------------------------------------------

    def add_operator(self, name: str, token_hash: str, now: datetime) -> None:
        """Register an operator. Raises :class:`OperatorExistsError`."""
        with self._connection() as db:
            added = db.execute(
                "INSERT INTO operators (name, token_hash, created_at) VALUES (%s, %s, %s) "
                "ON CONFLICT (name) DO NOTHING",
                (name, token_hash, now),
            ).rowcount
        if added == 0:
            raise OperatorExistsError(name)

    def replace_operator_token(self, name: str, token_hash: str, now: datetime) -> None:
        """Store a new token hash and re-enable the operator.

        Raises :class:`UnknownOperatorError`.
        """
        with self._connection() as db:
            updated = db.execute(
                "UPDATE operators SET token_hash = %s, token_rotated_at = %s, revoked_at = NULL "
                "WHERE name = %s",
                (token_hash, now, name),
            ).rowcount
        if updated == 0:
            raise UnknownOperatorError(name)

    def revoke_operator(self, name: str, now: datetime) -> None:
        """Disable an operator's token. Raises :class:`UnknownOperatorError`."""
        with self._connection() as db:
            updated = db.execute(
                "UPDATE operators SET revoked_at = COALESCE(revoked_at, %s) WHERE name = %s",
                (now, name),
            ).rowcount
        if updated == 0:
            raise UnknownOperatorError(name)

    def list_operators(self) -> list[Operator]:
        """All registered operators, ordered by name."""
        with self._connection() as db:
            rows = db.execute(
                "SELECT name, created_at, token_rotated_at, revoked_at FROM operators ORDER BY name"
            ).fetchall()
        return [_operator(row) for row in rows]

    def find_active_operator(self, token_hash: str) -> Operator | None:
        """The active operator holding the token with this hash, if any."""
        with self._connection() as db:
            row = db.execute(
                "SELECT name, created_at, token_rotated_at, revoked_at FROM operators "
                "WHERE token_hash = %s AND revoked_at IS NULL",
                (token_hash,),
            ).fetchone()
        return None if row is None else _operator(row)

    # -- events ------------------------------------------------------------

    def store_events(
        self, device_id: str, events: Sequence[Event], received_at: datetime
    ) -> list[StoreOutcome]:
        """Store events of one device atomically; return one outcome per event, in order.

        An event whose id is already stored is a duplicate if it was stored by
        the same device with identical content, and a conflict otherwise.
        """
        outcomes: list[StoreOutcome] = []
        with self._transaction() as db:
            for event in events:
                event_id = str(event.event_id)
                document = event.to_json()
                inserted = db.execute(
                    "INSERT INTO events (event_id, device_id, kind, name, severity, "
                    "occurred_at_us, received_at, document) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (event_id) DO NOTHING",
                    (
                        event_id,
                        device_id,
                        event.kind.value,
                        event.name,
                        event.severity.value,
                        microseconds_since_epoch(event.occurred_at),
                        received_at,
                        document,
                    ),
                ).rowcount
                if inserted == 1:
                    db.execute("INSERT INTO rule_queue (event_id) VALUES (%s)", (event_id,))
                    outcomes.append(StoreOutcome.STORED)
                    continue
                existing = db.execute(
                    "SELECT device_id, document FROM events WHERE event_id = %s", (event_id,)
                ).fetchone()
                same = existing is not None and tuple(existing) == (device_id, document)
                outcomes.append(StoreOutcome.DUPLICATE if same else StoreOutcome.CONFLICT)
        return outcomes

    def count_events(self, device_id: str | None = None) -> int:
        """Number of stored events, optionally for one device."""
        with self._connection() as db:
            if device_id is None:
                row = db.execute("SELECT COUNT(*) FROM events").fetchone()
            else:
                row = db.execute(
                    "SELECT COUNT(*) FROM events WHERE device_id = %s", (device_id,)
                ).fetchone()
        count: int = _single(row)
        return count

    def query_events(self, query: EventQuery) -> EventPage:
        """List stored events, newest ``occurred_at`` first (ties: highest event id first)."""
        severities = Severity if query.severities is None else query.severities
        parameters: dict[str, object] = {
            "device_id": query.device_id,
            "kind": None if query.kind is None else query.kind.value,
            "severities": [severity.value for severity in severities],
            "since": query.since_us,
            "until": query.until_us,
            "after_time": None if query.after is None else query.after.occurred_at_us,
            "after_id": None if query.after is None else query.after.event_id,
            "limit": query.limit + 1,  # one more, to tell whether another page follows
        }
        with self._connection() as db:
            rows = db.execute(_QUERY_EVENTS, parameters).fetchall()
        events = [
            StoredEvent(
                document=document,
                received_at=_utc(received_at),
                position=EventPosition(occurred_at_us=occurred_at_us, event_id=event_id),
            )
            for event_id, occurred_at_us, received_at, document in rows[: query.limit]
        ]
        return EventPage(events=events, has_more=len(rows) > query.limit)

    def delete_events_received_before(self, kind: EventKind, cutoff: datetime) -> int:
        """Delete events of ``kind`` received before ``cutoff``; return how many.

        Deletes in small transactions, so that ingestion waits only briefly.
        """
        total = 0
        while True:
            with self._connection() as db:
                deleted = db.execute(
                    "DELETE FROM events WHERE event_id IN ("
                    "SELECT event_id FROM events WHERE kind = %s AND received_at < %s LIMIT %s)",
                    (kind.value, cutoff, _DELETE_CHUNK),
                ).rowcount
            total += deleted
            if deleted < _DELETE_CHUNK:
                return total

    # -- rules and findings ------------------------------------------------

    @contextmanager
    def rule_work(self) -> Iterator[RuleWork]:
        """Start one step of rule evaluation; one evaluator at a time, across processes."""
        with self._transaction() as db:
            db.execute("SELECT pg_advisory_xact_lock(%s::bigint)", (_EVALUATION_LOCK,))
            yield _PostgresqlRuleWork(db)

    def count_pending_events(self) -> int:
        """Number of stored events waiting for rule evaluation."""
        with self._connection() as db:
            row = db.execute("SELECT COUNT(*) FROM rule_queue").fetchone()
        count: int = _single(row)
        return count

    def query_findings(self, query: FindingQuery) -> FindingPage:
        """List findings, newest first (by finding id, which grows with time)."""
        severities = Severity if query.severities is None else query.severities
        parameters: dict[str, object] = {
            "rule_id": query.rule_id,
            "device_id": query.device_id,
            "severities": [severity.value for severity in severities],
            "after": query.after,
            "limit": query.limit + 1,
        }
        with self._connection() as db:
            rows = db.execute(_QUERY_FINDINGS, parameters).fetchall()
        return FindingPage(
            findings=[_finding(row) for row in rows[: query.limit]],
            has_more=len(rows) > query.limit,
        )

    def get_finding(self, finding_id: str) -> Finding | None:
        """The finding with this id, if any."""
        with self._connection() as db:
            row = db.execute(_GET_FINDING, (finding_id,)).fetchone()
        return None if row is None else _finding(row)

    def finding_evidence(self, finding_id: str, limit: int) -> list[StoredEvent]:
        """The finding's evidence events that are still stored, oldest first."""
        with self._connection() as db:
            rows = db.execute(
                "SELECT e.event_id, e.occurred_at_us, e.received_at, e.document "
                "FROM rule_matches AS m JOIN events AS e ON e.event_id = m.event_id "
                "WHERE m.finding_id = %s ORDER BY e.occurred_at_us, e.event_id LIMIT %s",
                (finding_id, limit),
            ).fetchall()
        return [
            StoredEvent(
                document=document,
                received_at=_utc(received_at),
                position=EventPosition(occurred_at_us=occurred_at_us, event_id=event_id),
            )
            for event_id, occurred_at_us, received_at, document in rows
        ]

    def rule_activity(self) -> dict[str, RuleActivity]:
        """Finding counts and latest activity per rule id."""
        with self._connection() as db:
            rows = db.execute(
                "SELECT rule_id, COUNT(*), MAX(updated_at) FROM findings GROUP BY rule_id"
            ).fetchall()
        return {
            rule_id: RuleActivity(finding_count=count, last_finding_at=_optional_utc(last))
            for rule_id, count, last in rows
        }

    def count_findings(self, device_id: str | None = None) -> int:
        """Number of findings, optionally for one device."""
        with self._connection() as db:
            if device_id is None:
                row = db.execute("SELECT COUNT(*) FROM findings").fetchone()
            else:
                row = db.execute(
                    "SELECT COUNT(*) FROM findings WHERE device_id = %s", (device_id,)
                ).fetchone()
        count: int = _single(row)
        return count


class _PostgresqlRuleWork:
    """:class:`RuleWork` on a connection inside a transaction that holds the evaluator lock."""

    def __init__(self, connection: Connection) -> None:
        self._db = connection

    def pending_events(self, limit: int) -> list[PendingEvent]:
        rows = self._db.execute(
            "SELECT e.event_id, e.device_id, e.occurred_at_us, e.document "
            "FROM rule_queue AS q JOIN events AS e ON e.event_id = q.event_id "
            "ORDER BY q.seq LIMIT %s",
            (limit,),
        ).fetchall()
        return [PendingEvent(*row) for row in rows]

    def record_match(self, rule_id: str, event: PendingEvent) -> None:
        self._db.execute(
            "INSERT INTO rule_matches (rule_id, event_id, device_id, occurred_at_us) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT (rule_id, event_id) DO NOTHING",
            (rule_id, event.event_id, event.device_id, event.occurred_at_us),
        )

    def finding_overlapping(
        self, rule_id: str, device_id: str, start_us: int, end_us: int
    ) -> FindingSpan | None:
        row = self._db.execute(
            "SELECT finding_id, first_seen_us, last_seen_us FROM findings "
            "WHERE rule_id = %s AND device_id = %s AND first_seen_us <= %s "
            "AND last_seen_us >= %s ORDER BY last_seen_us DESC LIMIT 1",
            (rule_id, device_id, end_us, start_us),
        ).fetchone()
        return None if row is None else FindingSpan(*row)

    def unassigned_matches(
        self, rule_id: str, device_id: str, start_us: int, end_us: int, limit: int
    ) -> list[tuple[int, str]]:
        rows = self._db.execute(
            "SELECT occurred_at_us, event_id FROM rule_matches "
            "WHERE rule_id = %s AND device_id = %s AND finding_id IS NULL "
            "AND occurred_at_us BETWEEN %s AND %s ORDER BY occurred_at_us, event_id LIMIT %s",
            (rule_id, device_id, start_us, end_us, limit),
        ).fetchall()
        return [(occurred_at_us, event_id) for occurred_at_us, event_id in rows]

    def create_finding(self, finding: NewFinding, event_ids: Sequence[str]) -> None:
        self._db.execute(
            "INSERT INTO findings (finding_id, rule_id, title, severity, device_id, "
            "first_seen_us, last_seen_us, created_at, updated_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                finding.finding_id,
                finding.rule_id,
                finding.title,
                finding.severity.value,
                finding.device_id,
                finding.first_seen_us,
                finding.last_seen_us,
                finding.created_at,
                finding.created_at,
            ),
        )
        self._assign(finding.finding_id, finding.rule_id, event_ids)

    def add_to_finding(
        self,
        finding_id: str,
        rule_id: str,
        event_ids: Sequence[str],
        span: tuple[int, int],
        now: datetime,
    ) -> None:
        self._assign(finding_id, rule_id, event_ids)
        self._db.execute(
            "UPDATE findings SET first_seen_us = LEAST(first_seen_us, %s), "
            "last_seen_us = GREATEST(last_seen_us, %s), updated_at = %s WHERE finding_id = %s",
            (span[0], span[1], now, finding_id),
        )

    def mark_evaluated(self, event_ids: Sequence[str]) -> None:
        with self._db.cursor() as cursor:
            cursor.executemany(
                "DELETE FROM rule_queue WHERE event_id = %s",
                [(event_id,) for event_id in event_ids],
            )

    def _assign(self, finding_id: str, rule_id: str, event_ids: Sequence[str]) -> None:
        with self._db.cursor() as cursor:
            cursor.executemany(
                "UPDATE rule_matches SET finding_id = %s WHERE rule_id = %s AND event_id = %s",
                [(finding_id, rule_id, event_id) for event_id in event_ids],
            )


def _finding(row: TupleRow) -> Finding:
    (
        finding_id,
        rule_id,
        title,
        severity,
        device_id,
        first_seen_us,
        last_seen_us,
        event_count,
        created_at,
        updated_at,
    ) = row
    return Finding(
        finding_id=finding_id,
        rule_id=rule_id,
        title=title,
        severity=Severity(severity),
        device_id=device_id,
        first_seen_us=first_seen_us,
        last_seen_us=last_seen_us,
        event_count=event_count,
        created_at=_utc(created_at),
        updated_at=_utc(updated_at),
    )


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def _optional_utc(value: datetime | None) -> datetime | None:
    return None if value is None else value.astimezone(UTC)


def _device(row: TupleRow) -> Device:
    device_id, created_at, rotated_at, revoked_at = row
    return Device(
        device_id=device_id,
        created_at=_utc(created_at),
        token_rotated_at=_optional_utc(rotated_at),
        revoked_at=_optional_utc(revoked_at),
    )


def _operator(row: TupleRow) -> Operator:
    name, created_at, rotated_at, revoked_at = row
    return Operator(
        name=name,
        created_at=_utc(created_at),
        token_rotated_at=_optional_utc(rotated_at),
        revoked_at=_optional_utc(revoked_at),
    )
