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
    FAILURE_SEVERITIES,
    MAX_KEPT_ANALYSES,
    MAX_LISTED_DEVICES,
    MAX_LISTED_TITLES,
    MAX_WAITING_ANALYSES,
    WAITING_STATUSES,
    Analysis,
    AnalysisDetail,
    AnalysisOutcome,
    AnalysisRefusal,
    AnalysisRefusedError,
    AnalysisStatus,
    AuditEntry,
    AuditPage,
    AuditQuery,
    ClaimedAnalysis,
    CorrelatedFinding,
    CorrelationWork,
    Device,
    DeviceDeletion,
    DeviceExistsError,
    DeviceSummary,
    EventPage,
    EventPosition,
    EventQuery,
    EventSnapshot,
    Finding,
    FindingKind,
    FindingPage,
    FindingQuery,
    FindingSpan,
    Incident,
    IncidentPage,
    IncidentQuery,
    IncidentRecord,
    IncidentStats,
    MemberFinding,
    NewAnalysis,
    NewAuditEntry,
    NewFinding,
    Operator,
    OperatorExistsError,
    PendingEvent,
    PendingEvidence,
    ReferenceKind,
    Role,
    RuleActivity,
    RuleWork,
    StoredEvent,
    StoreError,
    StoreOutcome,
    TraceEvent,
    UnknownDeviceError,
    UnknownOperatorError,
    audit_details_json,
    microseconds_since_epoch,
    parse_audit_details,
    trace_id_of,
)

Connection = psycopg.Connection[TupleRow]

_POOL_MAX_SIZE: Final = 10
_POOL_TIMEOUT_SECONDS: Final = 5.0
_CHECK_TIMEOUT_SECONDS: Final = 2.0
_CONNECT_TIMEOUT_SECONDS: Final = 5
_DELETE_CHUNK: Final = 5_000
_APPLICATION_NAME: Final = "debuglens-api"
_MIGRATION_LOCK: Final = 0x44_42_4C_45_4E_53  # advisory lock key ("DBLENS") for migrations
# Advisory lock key ("DBRULE"): one rule evaluator or correlator at a time.
_EVALUATION_LOCK: Final = 0x44_42_52_55_4C_45
_VERIFIED_SSL_MODES: Final = frozenset({"verify-ca", "verify-full"})
_FAILURES: Final = tuple(severity.value for severity in FAILURE_SEVERITIES)
_WAITING: Final = [status.value for status in WAITING_STATUSES]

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
    (
        'ALTER TABLE events ADD COLUMN trace_id TEXT COLLATE "C"',
        "CREATE INDEX events_by_trace ON events (trace_id, occurred_at_us) "
        "WHERE trace_id IS NOT NULL",
        """
        CREATE TABLE incidents (
            incident_id   TEXT COLLATE "C" PRIMARY KEY,
            severity      TEXT NOT NULL,
            first_seen_us BIGINT NOT NULL,
            last_seen_us  BIGINT NOT NULL,
            finding_count INTEGER NOT NULL,
            created_at    TIMESTAMPTZ NOT NULL,
            updated_at    TIMESTAMPTZ NOT NULL
        )
        """,
        'ALTER TABLE findings ADD COLUMN incident_id TEXT COLLATE "C" '
        "REFERENCES incidents (incident_id)",
        "CREATE INDEX findings_by_incident ON findings (incident_id)",
        "CREATE INDEX findings_by_device_and_time ON findings (device_id, last_seen_us)",
        "CREATE INDEX rule_matches_by_finding_and_time "
        "ON rule_matches (finding_id, occurred_at_us, event_id)",
        """
        CREATE TABLE incident_aliases (
            alias_id    TEXT COLLATE "C" PRIMARY KEY,
            incident_id TEXT COLLATE "C" NOT NULL
                        REFERENCES incidents (incident_id) ON DELETE CASCADE
        )
        """,
        "CREATE INDEX incident_aliases_by_incident ON incident_aliases (incident_id)",
        """
        CREATE TABLE hypotheses (
            incident_id TEXT COLLATE "C" NOT NULL
                        REFERENCES incidents (incident_id) ON DELETE CASCADE,
            rank        INTEGER NOT NULL,
            document    TEXT NOT NULL,
            PRIMARY KEY (incident_id, rank)
        )
        """,
        """
        CREATE TABLE finding_references (
            finding_id TEXT COLLATE "C" NOT NULL
                       REFERENCES findings (finding_id) ON DELETE CASCADE,
            kind       TEXT COLLATE "C" NOT NULL,
            value      TEXT COLLATE "C" NOT NULL,
            PRIMARY KEY (finding_id, kind, value)
        )
        """,
        "CREATE INDEX finding_references_by_value ON finding_references (kind, value)",
        """
        CREATE TABLE correlation_queue (
            seq        BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            finding_id TEXT COLLATE "C" NOT NULL
                       REFERENCES findings (finding_id) ON DELETE CASCADE,
            event_id   TEXT COLLATE "C" REFERENCES events (event_id) ON DELETE CASCADE
        )
        """,
        "CREATE INDEX correlation_queue_by_finding ON correlation_queue (finding_id)",
        "CREATE INDEX correlation_queue_by_event ON correlation_queue (event_id)",
        # Findings recorded before this version are correlated too.
        "INSERT INTO correlation_queue (finding_id, event_id) "
        "SELECT finding_id, event_id FROM rule_matches WHERE finding_id IS NOT NULL "
        "ORDER BY occurred_at_us, event_id",
    ),
    (
        """
        CREATE TABLE analyses (
            analysis_id         TEXT COLLATE "C" PRIMARY KEY,
            incident_id         TEXT COLLATE "C" NOT NULL
                                REFERENCES incidents (incident_id) ON DELETE CASCADE,
            status              TEXT COLLATE "C" NOT NULL,
            provider            TEXT NOT NULL,
            model               TEXT NOT NULL,
            url                 TEXT NOT NULL,
            requested_by        TEXT NOT NULL,
            requested_at        TIMESTAMPTZ NOT NULL,
            incident_updated_at TIMESTAMPTZ NOT NULL,
            request             TEXT NOT NULL,
            request_sha256      TEXT NOT NULL,
            request_bytes       INTEGER NOT NULL,
            labels              TEXT NOT NULL,
            started_at          TIMESTAMPTZ,
            completed_at        TIMESTAMPTZ,
            answered_by         TEXT,
            output              TEXT,
            result              TEXT,
            error               TEXT
        )
        """,
        "CREATE INDEX analyses_by_incident ON analyses (incident_id, analysis_id)",
        "CREATE INDEX analyses_by_status ON analyses (status, analysis_id)",
        """
        CREATE TABLE analysis_events (
            analysis_id TEXT COLLATE "C" NOT NULL
                        REFERENCES analyses (analysis_id) ON DELETE CASCADE,
            event_id    TEXT COLLATE "C" NOT NULL,
            PRIMARY KEY (analysis_id, event_id)
        )
        """,
        "CREATE INDEX analysis_events_by_event ON analysis_events (event_id)",
    ),
    (
        # Operators registered before roles existed keep full access (ADR-016);
        # new operators are always registered with an explicit role.
        "ALTER TABLE operators ADD COLUMN role TEXT NOT NULL DEFAULT 'admin' "
        "CHECK (role IN ('viewer', 'responder', 'admin'))",
        # An identity column's numbers are never reused, also after retention.
        """
        CREATE TABLE audit_log (
            sequence    BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            occurred_at TIMESTAMPTZ NOT NULL,
            actor_kind  TEXT NOT NULL,
            actor       TEXT NOT NULL,
            action      TEXT NOT NULL,
            outcome     TEXT NOT NULL,
            target_kind TEXT,
            target      TEXT,
            details     TEXT NOT NULL
        )
        """,
        "CREATE INDEX audit_log_by_time ON audit_log (occurred_at)",
        """
        CREATE OR REPLACE FUNCTION debuglens_refuse_audit_update() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'the audit log is append-only';
        END
        $$
        """,
        """
        CREATE TRIGGER audit_log_is_append_only BEFORE UPDATE ON audit_log
        FOR EACH ROW EXECUTE FUNCTION debuglens_refuse_audit_update()
        """,
    ),
    (
        # Anomaly detection (ADR-019): each detector's readings per device form
        # its baselines, and findings say what produced them.
        """
        CREATE TABLE metric_samples (
            detector_id    TEXT NOT NULL,
            event_id       TEXT NOT NULL REFERENCES events (event_id) ON DELETE CASCADE,
            device_id      TEXT NOT NULL,
            occurred_at_us BIGINT NOT NULL,
            value          DOUBLE PRECISION NOT NULL,
            assessment     TEXT,
            PRIMARY KEY (detector_id, event_id)
        )
        """,
        "CREATE INDEX metric_samples_by_device_and_time "
        "ON metric_samples (detector_id, device_id, occurred_at_us, event_id)",
        "CREATE INDEX metric_samples_by_event ON metric_samples (event_id)",
        "ALTER TABLE findings ADD COLUMN kind TEXT NOT NULL DEFAULT 'rule' "
        "CHECK (kind IN ('rule', 'anomaly'))",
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
           f.created_at, f.updated_at, f.kind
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
           f.created_at, f.updated_at, f.kind
    FROM findings AS f
    WHERE f.finding_id = %s
"""
_INCIDENT_FINDINGS: Final = """
    SELECT f.finding_id, f.rule_id, f.title, f.severity, f.device_id, f.first_seen_us,
           f.last_seen_us,
           (SELECT COUNT(*) FROM rule_matches AS m WHERE m.finding_id = f.finding_id),
           f.created_at, f.updated_at, f.kind
    FROM findings AS f
    WHERE f.incident_id = %s
    ORDER BY f.first_seen_us, f.finding_id
    LIMIT %s
"""
_QUERY_INCIDENTS: Final = """
    SELECT i.incident_id, i.severity, i.first_seen_us, i.last_seen_us, i.finding_count,
           i.created_at, i.updated_at
    FROM incidents AS i
    WHERE i.severity = ANY (%(severities)s::text[])
      AND (%(after)s::text IS NULL OR i.incident_id < %(after)s::text)
      AND (
          %(device_id)s::text IS NULL
          OR EXISTS (
              SELECT 1 FROM findings AS f
              WHERE f.incident_id = i.incident_id AND f.device_id = %(device_id)s::text
          )
      )
    ORDER BY i.incident_id DESC
    LIMIT %(limit)s
"""
_GET_INCIDENT: Final = """
    SELECT i.incident_id, i.severity, i.first_seen_us, i.last_seen_us, i.finding_count,
           i.created_at, i.updated_at
    FROM incidents AS i
    WHERE i.incident_id = %(id)s
       OR i.incident_id = (
           SELECT a.incident_id FROM incident_aliases AS a WHERE a.alias_id = %(id)s
       )
"""
_LINKED_INCIDENTS: Final = """
    SELECT f.incident_id
    FROM finding_references AS own
    JOIN finding_references AS other ON other.kind = own.kind AND other.value = own.value
    JOIN findings AS f ON f.finding_id = other.finding_id
    WHERE own.finding_id = %(finding)s AND f.incident_id IS NOT NULL
    UNION
    SELECT f.incident_id
    FROM finding_references AS own
    JOIN rule_matches AS m ON m.event_id = own.value
    JOIN findings AS f ON f.finding_id = m.finding_id
    WHERE own.finding_id = %(finding)s AND own.kind = %(parent)s AND f.incident_id IS NOT NULL
    UNION
    SELECT f.incident_id
    FROM rule_matches AS m
    JOIN finding_references AS other ON other.kind = %(parent)s AND other.value = m.event_id
    JOIN findings AS f ON f.finding_id = other.finding_id
    WHERE m.finding_id = %(finding)s AND f.incident_id IS NOT NULL
"""
_MEMBER_FINDINGS: Final = """
    SELECT f.finding_id, f.rule_id, f.title, f.severity, f.device_id, f.first_seen_us,
           f.last_seen_us,
           e.event_id, e.device_id, e.kind, e.name, e.severity, e.occurred_at_us
    FROM findings AS f
    LEFT JOIN LATERAL (
        SELECT ev.event_id, ev.device_id, ev.kind, ev.name, ev.severity, ev.occurred_at_us
        FROM rule_matches AS m JOIN events AS ev ON ev.event_id = m.event_id
        WHERE m.finding_id = f.finding_id
        ORDER BY m.occurred_at_us, m.event_id
        LIMIT 1
    ) AS e ON TRUE
    WHERE f.incident_id = %s
    ORDER BY f.first_seen_us, f.finding_id
    LIMIT %s
"""
_ANALYSES_OF_INCIDENT: Final = """
    SELECT analysis_id, incident_id, status, provider, model, url, requested_by, requested_at,
           incident_updated_at, request_sha256, request_bytes, started_at, completed_at,
           answered_by, result, error
    FROM analyses WHERE incident_id = %s ORDER BY analysis_id DESC LIMIT %s
"""
_LATEST_FINISHED_ANALYSIS: Final = """
    SELECT analysis_id, incident_id, status, provider, model, url, requested_by, requested_at,
           incident_updated_at, request_sha256, request_bytes, started_at, completed_at,
           answered_by, result, error
    FROM analyses
    WHERE provider = %s AND url = %s AND status IN ('completed', 'failed')
      AND started_at IS NOT NULL AND completed_at IS NOT NULL
    ORDER BY completed_at DESC, analysis_id DESC LIMIT 1
"""
_GET_ANALYSIS: Final = """
    SELECT analysis_id, incident_id, status, provider, model, url, requested_by, requested_at,
           incident_updated_at, request_sha256, request_bytes, started_at, completed_at,
           answered_by, result, error, request, labels, output
    FROM analyses WHERE analysis_id = %s
"""
_INSERT_ANALYSIS: Final = """
    INSERT INTO analyses (analysis_id, incident_id, status, provider, model, url, requested_by,
                          requested_at, incident_updated_at, request, request_sha256,
                          request_bytes, labels)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
"""
_CLAIM_ANALYSIS: Final = """
    UPDATE analyses SET status = %s, started_at = %s
    WHERE analysis_id = (
        SELECT analysis_id FROM analyses WHERE status = %s
        ORDER BY analysis_id LIMIT 1 FOR UPDATE SKIP LOCKED
    )
    RETURNING analysis_id, provider, model, url, request, labels
"""
_FINISH_ANALYSIS: Final = """
    UPDATE analyses SET status = %s, completed_at = %s, answered_by = %s, output = %s,
                        result = %s, error = %s
    WHERE analysis_id = %s AND status = %s AND started_at = %s
"""
# Analyses hold copies of event content, so they go when their events go.
_DELETE_ANALYSES_OF_DEVICE: Final = """
    DELETE FROM analyses WHERE analysis_id IN (
        SELECT h.analysis_id FROM analysis_events AS h
        JOIN events AS e ON e.event_id = h.event_id
        WHERE e.device_id = %s
    )
"""
_DELETE_ORPHANED_ANALYSES: Final = """
    DELETE FROM analyses WHERE analysis_id IN (
        SELECT h.analysis_id FROM analysis_events AS h
        WHERE NOT EXISTS (SELECT 1 FROM events AS e WHERE e.event_id = h.event_id)
    )
"""
_INSERT_AUDIT: Final = """
    INSERT INTO audit_log (occurred_at, actor_kind, actor, action, outcome, target_kind, target,
                           details)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
"""
_QUERY_AUDIT: Final = """
    SELECT sequence, occurred_at, actor_kind, actor, action, outcome, target_kind, target, details
    FROM audit_log
    WHERE (%(before)s::bigint IS NULL OR sequence < %(before)s::bigint)
      AND (%(action)s::text IS NULL OR action = %(action)s::text)
      AND (%(actor)s::text IS NULL OR actor = %(actor)s::text)
      AND (%(target)s::text IS NULL OR target = %(target)s::text)
      AND (%(outcome)s::text IS NULL OR outcome = %(outcome)s::text)
    ORDER BY sequence DESC
    LIMIT %(limit)s
"""


def _record(db: Connection, entry: NewAuditEntry | None) -> None:
    """Append ``entry`` to the audit log in the current transaction, if there is one."""
    if entry is None:
        return
    db.execute(
        _INSERT_AUDIT,
        (
            entry.occurred_at,
            entry.actor.kind.value,
            entry.actor.name,
            entry.action.value,
            entry.outcome.value,
            None if entry.target_kind is None else entry.target_kind.value,
            entry.target,
            audit_details_json(entry.details),
        ),
    )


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

    def add_device(
        self, device_id: str, token_hash: str, now: datetime, *, audit: NewAuditEntry | None = None
    ) -> None:
        """Register a device. Raises :class:`DeviceExistsError`."""
        with self._transaction() as db:
            added = db.execute(
                "INSERT INTO devices (device_id, token_hash, created_at) VALUES (%s, %s, %s) "
                "ON CONFLICT (device_id) DO NOTHING",
                (device_id, token_hash, now),
            ).rowcount
            if added == 0:
                raise DeviceExistsError(device_id)
            _record(db, audit)

    def replace_token(
        self, device_id: str, token_hash: str, now: datetime, *, audit: NewAuditEntry | None = None
    ) -> None:
        """Store a new token hash and re-enable the device. Raises :class:`UnknownDeviceError`."""
        with self._transaction() as db:
            updated = db.execute(
                "UPDATE devices SET token_hash = %s, token_rotated_at = %s, revoked_at = NULL "
                "WHERE device_id = %s",
                (token_hash, now, device_id),
            ).rowcount
            if updated == 0:
                raise UnknownDeviceError(device_id)
            _record(db, audit)

    def revoke_device(
        self, device_id: str, now: datetime, *, audit: NewAuditEntry | None = None
    ) -> None:
        """Disable a device's token; its events are kept. Raises :class:`UnknownDeviceError`."""
        with self._transaction() as db:
            updated = db.execute(
                "UPDATE devices SET revoked_at = COALESCE(revoked_at, %s) WHERE device_id = %s",
                (now, device_id),
            ).rowcount
            if updated == 0:
                raise UnknownDeviceError(device_id)
            _record(db, audit)

    def delete_device(
        self, device_id: str, *, audit: NewAuditEntry | None = None
    ) -> DeviceDeletion:
        """Delete a device, its events, its findings, and their incidents in one transaction.

        The other devices' findings in those incidents are queued for
        correlation again. Raises :class:`UnknownDeviceError`.
        """
        with self._transaction() as db:
            # The evaluator's lock keeps rule evaluation and correlation from
            # changing the device's findings and incidents meanwhile. It is
            # taken first, as they take it before they touch device rows.
            db.execute("SELECT pg_advisory_xact_lock(%s::bigint)", (_EVALUATION_LOCK,))
            # Locking the device row makes concurrent ingestion for it wait,
            # and then fail its foreign key check, instead of racing the delete.
            exists = db.execute(
                "SELECT 1 FROM devices WHERE device_id = %s FOR UPDATE", (device_id,)
            ).fetchone()
            if exists is None:
                raise UnknownDeviceError(device_id)
            db.execute(_DELETE_ANALYSES_OF_DEVICE, (device_id,))
            incidents = db.execute(
                "SELECT DISTINCT incident_id FROM findings "
                "WHERE device_id = %s AND incident_id IS NOT NULL",
                (device_id,),
            ).fetchall()
            for (incident_id,) in incidents:
                db.execute(
                    "INSERT INTO correlation_queue (finding_id) SELECT finding_id FROM findings "
                    "WHERE incident_id = %s AND device_id <> %s "
                    "ORDER BY first_seen_us, finding_id",
                    (incident_id, device_id),
                )
                db.execute(
                    "UPDATE findings SET incident_id = NULL WHERE incident_id = %s", (incident_id,)
                )
                db.execute("DELETE FROM incidents WHERE incident_id = %s", (incident_id,))
            findings = db.execute(
                "DELETE FROM findings WHERE device_id = %s", (device_id,)
            ).rowcount
            events = db.execute("DELETE FROM events WHERE device_id = %s", (device_id,)).rowcount
            db.execute("DELETE FROM devices WHERE device_id = %s", (device_id,))
            deletion = DeviceDeletion(events=events, findings=findings, incidents=len(incidents))
            if audit is not None:
                _record(
                    db,
                    audit.with_details(
                        events=deletion.events,
                        findings=deletion.findings,
                        incidents=deletion.incidents,
                    ),
                )
        return deletion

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

    def add_operator(
        self,
        name: str,
        token_hash: str,
        now: datetime,
        *,
        role: Role = Role.VIEWER,
        audit: NewAuditEntry | None = None,
    ) -> None:
        """Register an operator with a role. Raises :class:`OperatorExistsError`."""
        with self._transaction() as db:
            added = db.execute(
                "INSERT INTO operators (name, token_hash, created_at, role) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (name) DO NOTHING",
                (name, token_hash, now, role.value),
            ).rowcount
            if added == 0:
                raise OperatorExistsError(name)
            _record(db, audit)

    def replace_operator_token(
        self, name: str, token_hash: str, now: datetime, *, audit: NewAuditEntry | None = None
    ) -> None:
        """Store a new token hash and re-enable the operator.

        Raises :class:`UnknownOperatorError`.
        """
        with self._transaction() as db:
            updated = db.execute(
                "UPDATE operators SET token_hash = %s, token_rotated_at = %s, revoked_at = NULL "
                "WHERE name = %s",
                (token_hash, now, name),
            ).rowcount
            if updated == 0:
                raise UnknownOperatorError(name)
            _record(db, audit)

    def revoke_operator(
        self, name: str, now: datetime, *, audit: NewAuditEntry | None = None
    ) -> None:
        """Disable an operator's token. Raises :class:`UnknownOperatorError`."""
        with self._transaction() as db:
            updated = db.execute(
                "UPDATE operators SET revoked_at = COALESCE(revoked_at, %s) WHERE name = %s",
                (now, name),
            ).rowcount
            if updated == 0:
                raise UnknownOperatorError(name)
            _record(db, audit)

    def set_operator_role(
        self, name: str, role: Role, *, audit: NewAuditEntry | None = None
    ) -> Role:
        """Give an operator another role; return the role they had.

        Nothing is changed or recorded if they already have ``role``. Raises
        :class:`UnknownOperatorError`.
        """
        with self._transaction() as db:
            row = db.execute(
                "SELECT role FROM operators WHERE name = %s FOR UPDATE", (name,)
            ).fetchone()
            if row is None:
                raise UnknownOperatorError(name)
            previous = Role(row[0])
            if previous is not role:
                db.execute("UPDATE operators SET role = %s WHERE name = %s", (role.value, name))
                if audit is not None:
                    _record(db, audit.with_details(previous_role=previous.value))
        return previous

    def list_operators(self) -> list[Operator]:
        """All registered operators, ordered by name."""
        with self._connection() as db:
            rows = db.execute(
                "SELECT name, created_at, token_rotated_at, revoked_at, role FROM operators "
                "ORDER BY name"
            ).fetchall()
        return [_operator(row) for row in rows]

    def find_active_operator(self, token_hash: str) -> Operator | None:
        """The active operator holding the token with this hash, if any."""
        with self._connection() as db:
            row = db.execute(
                "SELECT name, created_at, token_rotated_at, revoked_at, role FROM operators "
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
                    "occurred_at_us, received_at, document, trace_id) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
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
                        trace_id_of(event),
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

        Deletes in small transactions, so that ingestion waits only briefly,
        and then the AI analyses that hold an event no longer stored.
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
                break
        with self._connection() as db:
            db.execute(_DELETE_ORPHANED_ANALYSES)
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

    def finding_assessments(self, finding_id: str) -> dict[str, str]:
        """The stored assessments of an anomaly finding's evidence, by event id."""
        with self._connection() as db:
            rows = db.execute(
                "SELECT m.event_id, s.assessment FROM rule_matches AS m "
                "JOIN metric_samples AS s "
                "ON s.detector_id = m.rule_id AND s.event_id = m.event_id "
                "WHERE m.finding_id = %s AND s.assessment IS NOT NULL",
                (finding_id,),
            ).fetchall()
        return dict(rows)

    def sample_counts(self) -> dict[str, int]:
        """Readings recorded per anomaly detector id."""
        with self._connection() as db:
            rows = db.execute(
                "SELECT detector_id, COUNT(*) FROM metric_samples GROUP BY detector_id"
            ).fetchall()
        return dict(rows)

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

    # -- incidents -----------------------------------------------------------

    @contextmanager
    def correlation_work(self) -> Iterator[CorrelationWork]:
        """Start one step of correlation; one at a time with rule evaluation, across processes."""
        with self._transaction() as db:
            db.execute("SELECT pg_advisory_xact_lock(%s::bigint)", (_EVALUATION_LOCK,))
            yield _PostgresqlCorrelationWork(db)

    def count_pending_evidence(self) -> int:
        """Number of evidence events waiting for correlation."""
        with self._connection() as db:
            row = db.execute("SELECT COUNT(*) FROM correlation_queue").fetchone()
        count: int = _single(row)
        return count

    def query_incidents(self, query: IncidentQuery) -> IncidentPage:
        """List incidents, newest first (by incident id, which grows with time)."""
        severities = Severity if query.severities is None else query.severities
        parameters: dict[str, object] = {
            "device_id": query.device_id,
            "severities": [severity.value for severity in severities],
            "after": query.after,
            "limit": query.limit + 1,
        }
        with self._connection() as db:
            rows = db.execute(_QUERY_INCIDENTS, parameters).fetchall()
            incidents = _incidents(db, rows[: query.limit])
        return IncidentPage(incidents=incidents, has_more=len(rows) > query.limit)

    def get_incident(self, incident_id: str) -> Incident | None:
        """The incident with this id, or the one an incident with this id was merged into."""
        with self._connection() as db:
            row = db.execute(_GET_INCIDENT, {"id": incident_id}).fetchone()
            incidents = [] if row is None else _incidents(db, [row])
        return incidents[0] if incidents else None

    def findings_of_incident(self, incident_id: str, limit: int) -> list[Finding]:
        """The incident's findings, earliest ``first_seen`` first."""
        with self._connection() as db:
            rows = db.execute(_INCIDENT_FINDINGS, (incident_id, limit)).fetchall()
        return [_finding(row) for row in rows]

    def hypotheses_of_incident(self, incident_id: str) -> list[str]:
        """The incident's hypotheses as stored (JSON documents), strongest first."""
        with self._connection() as db:
            rows = db.execute(
                "SELECT document FROM hypotheses WHERE incident_id = %s ORDER BY rank",
                (incident_id,),
            ).fetchall()
        return [document for (document,) in rows]

    def stored_events(self, event_ids: Sequence[str]) -> list[StoredEvent]:
        """Those of these events that are still stored, oldest ``occurred_at`` first."""
        if not event_ids:
            return []
        with self._connection() as db:
            rows = db.execute(
                "SELECT event_id, occurred_at_us, received_at, document FROM events "
                "WHERE event_id = ANY (%s::text[]) ORDER BY occurred_at_us, event_id",
                (list(event_ids),),
            ).fetchall()
        return [_stored_event(row) for row in rows]

    def trace_context(
        self, incident_id: str, start_us: int, end_us: int, trace_limit: int, event_limit: int
    ) -> tuple[list[str], list[TraceEvent]]:
        """The incident's trace ids and the stored events of those traces in the time range."""
        with self._connection() as db:
            trace_ids = _incident_traces(db, incident_id, trace_limit)
            if not trace_ids:
                return [], []
            rows = db.execute(
                "SELECT event_id, occurred_at_us, received_at, document FROM events "
                "WHERE trace_id = ANY (%s::text[]) AND occurred_at_us BETWEEN %s AND %s "
                "ORDER BY occurred_at_us, event_id LIMIT %s",
                (trace_ids, start_us, end_us, event_limit),
            ).fetchall()
            events = [_stored_event(row) for row in rows]
            evidence: dict[str, list[str]] = {}
            for event_id, finding_id in db.execute(
                "SELECT m.event_id, m.finding_id FROM rule_matches AS m "
                "JOIN findings AS f ON f.finding_id = m.finding_id "
                "WHERE f.incident_id = %s AND m.event_id = ANY (%s::text[]) "
                "ORDER BY m.finding_id",
                (incident_id, [stored.position.event_id for stored in events]),
            ).fetchall():
                evidence.setdefault(event_id, []).append(finding_id)
        return trace_ids, [
            TraceEvent(event=stored, finding_ids=tuple(evidence.get(stored.position.event_id, ())))
            for stored in events
        ]

    # -- AI analyses ---------------------------------------------------------

    def add_analysis(self, analysis: NewAnalysis, *, audit: NewAuditEntry | None = None) -> None:
        """Record a pending analysis, keeping the incident's newest; may refuse it."""
        incident_id = analysis.incident_id
        event_ids = list(dict.fromkeys(analysis.event_ids))
        with self._transaction() as db:
            # The evaluator's lock serializes this with correlation, which
            # merges and deletes incidents, and with device deletion; it also
            # keeps concurrent requests from passing the limits together.
            db.execute("SELECT pg_advisory_xact_lock(%s::bigint)", (_EVALUATION_LOCK,))
            if (
                db.execute(
                    "SELECT 1 FROM incidents WHERE incident_id = %s", (incident_id,)
                ).fetchone()
                is None
            ):
                raise AnalysisRefusedError(AnalysisRefusal.INCIDENT_GONE)
            stored: int = _single(
                db.execute(
                    "SELECT COUNT(*) FROM events WHERE event_id = ANY (%s::text[])", (event_ids,)
                ).fetchone()
            )
            if stored < len(event_ids):
                raise AnalysisRefusedError(AnalysisRefusal.EVIDENCE_GONE)
            waiting_here: int = _single(
                db.execute(
                    "SELECT COUNT(*) FROM analyses "
                    "WHERE incident_id = %s AND status = ANY (%s::text[])",
                    (incident_id, _WAITING),
                ).fetchone()
            )
            if waiting_here:
                raise AnalysisRefusedError(AnalysisRefusal.IN_PROGRESS)
            waiting: int = _single(
                db.execute(
                    "SELECT COUNT(*) FROM analyses WHERE status = ANY (%s::text[])", (_WAITING,)
                ).fetchone()
            )
            if waiting >= MAX_WAITING_ANALYSES:
                raise AnalysisRefusedError(AnalysisRefusal.QUEUE_FULL)
            db.execute(
                _INSERT_ANALYSIS,
                (
                    analysis.analysis_id,
                    incident_id,
                    AnalysisStatus.PENDING.value,
                    analysis.provider,
                    analysis.model,
                    analysis.url,
                    analysis.requested_by,
                    analysis.requested_at,
                    analysis.incident_updated_at,
                    analysis.request,
                    analysis.request_sha256,
                    len(analysis.request.encode("utf-8")),
                    analysis.labels,
                ),
            )
            with db.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO analysis_events (analysis_id, event_id) VALUES (%s, %s)",
                    [(analysis.analysis_id, event_id) for event_id in event_ids],
                )
            db.execute(
                "DELETE FROM analyses WHERE incident_id = %s AND analysis_id NOT IN ("
                "SELECT analysis_id FROM analyses WHERE incident_id = %s "
                "ORDER BY analysis_id DESC LIMIT %s)",
                (incident_id, incident_id, MAX_KEPT_ANALYSES),
            )
            _record(db, audit)

    def analyses_of_incident(self, incident_id: str, limit: int) -> list[Analysis]:
        """The incident's analyses, newest first."""
        with self._connection() as db:
            rows = db.execute(_ANALYSES_OF_INCIDENT, (incident_id, limit)).fetchall()
        return [_analysis(row) for row in rows]

    def latest_finished_analysis(self, provider: str, url: str) -> Analysis | None:
        """The provider's latest analysis that was sent to it and has finished, if any."""
        with self._connection() as db:
            row = db.execute(_LATEST_FINISHED_ANALYSIS, (provider, url)).fetchone()
        return None if row is None else _analysis(row)

    def get_analysis(self, analysis_id: str) -> AnalysisDetail | None:
        """The analysis with this id, with its request and the raw answer, if any."""
        with self._connection() as db:
            row = db.execute(_GET_ANALYSIS, (analysis_id,)).fetchone()
        if row is None:
            return None
        return AnalysisDetail(
            analysis=_analysis(row[:16]), request=row[16], labels=row[17], output=row[18]
        )

    def fail_stale_analyses(self, started_before: datetime, error: str, now: datetime) -> int:
        """Mark analyses running since before ``started_before`` as failed; return how many."""
        with self._connection() as db:
            failed: int = db.execute(
                "UPDATE analyses SET status = %s, completed_at = %s, error = %s "
                "WHERE status = %s AND started_at < %s",
                (
                    AnalysisStatus.FAILED.value,
                    now,
                    error,
                    AnalysisStatus.RUNNING.value,
                    started_before,
                ),
            ).rowcount
        return failed

    def fail_waiting_analyses(self, error: str, now: datetime) -> int:
        """Mark every analysis that has not ended as failed; return how many."""
        with self._connection() as db:
            failed: int = db.execute(
                "UPDATE analyses SET status = %s, completed_at = %s, error = %s "
                "WHERE status = ANY (%s::text[])",
                (AnalysisStatus.FAILED.value, now, error, _WAITING),
            ).rowcount
        return failed

    def claim_analysis(self, now: datetime) -> ClaimedAnalysis | None:
        """Start the oldest pending analysis, if any; other processes skip it."""
        with self._connection() as db:
            row = db.execute(
                _CLAIM_ANALYSIS,
                (AnalysisStatus.RUNNING.value, now, AnalysisStatus.PENDING.value),
            ).fetchone()
        if row is None:
            return None
        analysis_id, provider, model, url, request, labels = row
        return ClaimedAnalysis(
            analysis_id=analysis_id,
            provider=provider,
            model=model,
            url=url,
            request=request,
            labels=labels,
            started_at=now,
        )

    def finish_analysis(
        self, analysis_id: str, started_at: datetime, outcome: AnalysisOutcome
    ) -> bool:
        """Record how a running analysis ended; False if it is no longer running."""
        with self._connection() as db:
            updated = db.execute(
                _FINISH_ANALYSIS,
                (
                    outcome.status.value,
                    outcome.completed_at,
                    outcome.answered_by,
                    outcome.output,
                    outcome.result,
                    outcome.error,
                    analysis_id,
                    AnalysisStatus.RUNNING.value,
                    started_at,
                ),
            ).rowcount
        return updated == 1

    # -- audit log -----------------------------------------------------------

    def record_audit(self, entry: NewAuditEntry) -> None:
        """Append an entry to the audit log."""
        with self._transaction() as db:
            _record(db, entry)

    def audit_entries(self, query: AuditQuery) -> AuditPage:
        """List audit entries, newest first."""
        parameters: dict[str, object] = {
            "before": query.before,
            "action": None if query.action is None else query.action.value,
            "actor": query.actor,
            "target": query.target,
            "outcome": None if query.outcome is None else query.outcome.value,
            "limit": query.limit + 1,  # one more, to tell whether another page follows
        }
        with self._connection() as db:
            rows = db.execute(_QUERY_AUDIT, parameters).fetchall()
        return AuditPage(
            entries=[_audit_entry(row) for row in rows[: query.limit]],
            has_more=len(rows) > query.limit,
        )

    def delete_audit_entries_before(self, cutoff: datetime, *, audit: NewAuditEntry) -> int:
        """Delete the entries that occurred before ``cutoff``, and record that; return how many."""
        with self._transaction() as db:
            deleted = db.execute("DELETE FROM audit_log WHERE occurred_at < %s", (cutoff,)).rowcount
            if deleted:
                _record(db, audit.with_details(entries=deleted))
        return deleted


def _analysis(row: Sequence[Any]) -> Analysis:
    (
        analysis_id,
        incident_id,
        status,
        provider,
        model,
        url,
        requested_by,
        requested_at,
        incident_updated_at,
        request_sha256,
        request_bytes,
        started_at,
        completed_at,
        answered_by,
        result,
        error,
    ) = row
    return Analysis(
        analysis_id=analysis_id,
        incident_id=incident_id,
        status=AnalysisStatus(status),
        provider=provider,
        model=model,
        url=url,
        requested_by=requested_by,
        requested_at=_utc(requested_at),
        incident_updated_at=_utc(incident_updated_at),
        request_sha256=request_sha256,
        request_bytes=request_bytes,
        started_at=_optional_utc(started_at),
        completed_at=_optional_utc(completed_at),
        answered_by=answered_by,
        result=result,
        error=error,
    )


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
            "first_seen_us, last_seen_us, created_at, updated_at, kind) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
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
                finding.kind.value,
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

    def baseline_values(
        self, detector_id: str, event: PendingEvent, limit: int, since_us: int | None
    ) -> list[float]:
        rows = self._db.execute(
            "SELECT value FROM metric_samples "
            "WHERE detector_id = %s AND device_id = %s "
            "AND (occurred_at_us, event_id) < (%s, %s) "
            "AND (%s::bigint IS NULL OR occurred_at_us >= %s::bigint) "
            "ORDER BY occurred_at_us DESC, event_id DESC LIMIT %s",
            (
                detector_id,
                event.device_id,
                event.occurred_at_us,
                event.event_id,
                since_us,
                since_us,
                limit,
            ),
        ).fetchall()
        return [float(value) for (value,) in reversed(rows)]

    def record_sample(
        self, detector_id: str, event: PendingEvent, value: float, assessment: str | None
    ) -> None:
        self._db.execute(
            "INSERT INTO metric_samples "
            "(detector_id, event_id, device_id, occurred_at_us, value, assessment) "
            "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (detector_id, event_id) DO NOTHING",
            (detector_id, event.event_id, event.device_id, event.occurred_at_us, value, assessment),
        )

    def _assign(self, finding_id: str, rule_id: str, event_ids: Sequence[str]) -> None:
        with self._db.cursor() as cursor:
            cursor.executemany(
                "UPDATE rule_matches SET finding_id = %s WHERE rule_id = %s AND event_id = %s",
                [(finding_id, rule_id, event_id) for event_id in event_ids],
            )
            cursor.executemany(
                "INSERT INTO correlation_queue (finding_id, event_id) VALUES (%s, %s)",
                [(finding_id, event_id) for event_id in event_ids],
            )


class _PostgresqlCorrelationWork:
    """:class:`CorrelationWork` on a connection inside a transaction that holds the lock."""

    def __init__(self, connection: Connection) -> None:
        self._db = connection

    def pending_evidence(self, limit: int) -> list[PendingEvidence]:
        rows = self._db.execute(
            "SELECT q.seq, q.finding_id, q.event_id, e.document FROM correlation_queue AS q "
            "LEFT JOIN events AS e ON e.event_id = q.event_id ORDER BY q.seq LIMIT %s",
            (limit,),
        ).fetchall()
        return [PendingEvidence(*row) for row in rows]

    def index_trace(self, event_id: str, trace_id: str) -> None:
        self._db.execute(
            "UPDATE events SET trace_id = %s WHERE event_id = %s AND trace_id IS NULL",
            (trace_id, event_id),
        )

    def add_reference(self, finding_id: str, kind: ReferenceKind, value: str) -> None:
        self._db.execute(
            "INSERT INTO finding_references (finding_id, kind, value) VALUES (%s, %s, %s) "
            "ON CONFLICT DO NOTHING",
            (finding_id, kind.value, value),
        )

    def finding(self, finding_id: str) -> CorrelatedFinding | None:
        row = self._db.execute(
            "SELECT finding_id, device_id, first_seen_us, last_seen_us, incident_id "
            "FROM findings WHERE finding_id = %s",
            (finding_id,),
        ).fetchone()
        return None if row is None else CorrelatedFinding(*row)

    def incidents_near(self, device_id: str, start_us: int, end_us: int) -> set[str]:
        rows = self._db.execute(
            "SELECT DISTINCT incident_id FROM findings WHERE device_id = %s "
            "AND last_seen_us >= %s AND first_seen_us <= %s AND incident_id IS NOT NULL",
            (device_id, start_us, end_us),
        ).fetchall()
        return {incident_id for (incident_id,) in rows}

    def linked_incidents(self, finding_id: str) -> set[str]:
        rows = self._db.execute(
            _LINKED_INCIDENTS, {"finding": finding_id, "parent": ReferenceKind.PARENT.value}
        ).fetchall()
        return {incident_id for (incident_id,) in rows}

    def create_incident(self, incident_id: str, now: datetime) -> None:
        self._db.execute(
            "INSERT INTO incidents (incident_id, severity, first_seen_us, last_seen_us, "
            "finding_count, created_at, updated_at) VALUES (%s, %s, 0, 0, 0, %s, %s)",
            (incident_id, Severity.DEBUG.value, now, now),
        )

    def assign(self, finding_id: str, incident_id: str) -> None:
        self._db.execute(
            "UPDATE findings SET incident_id = %s WHERE finding_id = %s", (incident_id, finding_id)
        )

    def merge(self, survivor: str, merged: Sequence[str]) -> None:
        for incident_id in merged:
            self._db.execute(
                "UPDATE findings SET incident_id = %s WHERE incident_id = %s",
                (survivor, incident_id),
            )
            self._db.execute(
                "UPDATE incident_aliases SET incident_id = %s WHERE incident_id = %s",
                (survivor, incident_id),
            )
            self._db.execute(
                "INSERT INTO incident_aliases (alias_id, incident_id) VALUES (%s, %s)",
                (incident_id, survivor),
            )
            self._db.execute(
                "UPDATE analyses SET incident_id = %s WHERE incident_id = %s",
                (survivor, incident_id),
            )
            self._db.execute("DELETE FROM incidents WHERE incident_id = %s", (incident_id,))

    def incident_stats(self, incident_id: str) -> IncidentStats:
        severities = self._db.execute(
            "SELECT DISTINCT severity FROM findings WHERE incident_id = %s", (incident_id,)
        ).fetchall()
        row = self._db.execute(
            "SELECT MIN(first_seen_us), MAX(last_seen_us), COUNT(*) FROM findings "
            "WHERE incident_id = %s",
            (incident_id,),
        ).fetchone()
        first, last, count = (None, None, 0) if row is None else row
        return IncidentStats(
            severities=frozenset(Severity(severity) for (severity,) in severities),
            first_seen_us=first or 0,
            last_seen_us=last or 0,
            finding_count=count,
        )

    def incident_findings(self, incident_id: str, limit: int) -> list[MemberFinding]:
        rows = self._db.execute(_MEMBER_FINDINGS, (incident_id, limit)).fetchall()
        return [
            MemberFinding(
                finding_id=row[0],
                rule_id=row[1],
                title=row[2],
                severity=Severity(row[3]),
                device_id=row[4],
                first_seen_us=row[5],
                last_seen_us=row[6],
                first_event=None if row[7] is None else _snapshot(row[7:]),
            )
            for row in rows
        ]

    def incident_traces(self, incident_id: str, limit: int) -> list[str]:
        return _incident_traces(self._db, incident_id, limit)

    def first_failure(self, trace_id: str, start_us: int, end_us: int) -> EventSnapshot | None:
        row = self._db.execute(
            "SELECT e.event_id, e.device_id, e.kind, e.name, e.severity, e.occurred_at_us "
            "FROM events AS e WHERE e.trace_id = %s AND e.occurred_at_us BETWEEN %s AND %s "
            "AND e.severity = ANY (%s::text[]) ORDER BY e.occurred_at_us, e.event_id LIMIT 1",
            (trace_id, start_us, end_us, list(_FAILURES)),
        ).fetchone()
        return None if row is None else _snapshot(row)

    def trace_evidence(self, incident_id: str, trace_id: str) -> list[tuple[str, EventSnapshot]]:
        rows = self._db.execute(
            "SELECT m.finding_id, e.event_id, e.device_id, e.kind, e.name, e.severity, "
            "e.occurred_at_us FROM events AS e "
            "JOIN rule_matches AS m ON m.event_id = e.event_id "
            "JOIN findings AS f ON f.finding_id = m.finding_id "
            "WHERE e.trace_id = %s AND f.incident_id = %s "
            "ORDER BY e.occurred_at_us, e.event_id",
            (trace_id, incident_id),
        ).fetchall()
        earliest: dict[str, EventSnapshot] = {}
        for row in rows:
            if row[0] not in earliest:
                earliest[row[0]] = _snapshot(row[1:])
        return list(earliest.items())

    def save_incident(
        self, incident_id: str, record: IncidentRecord, hypotheses: Sequence[str], now: datetime
    ) -> None:
        self._db.execute(
            "UPDATE incidents SET severity = %s, first_seen_us = %s, last_seen_us = %s, "
            "finding_count = %s, updated_at = %s WHERE incident_id = %s",
            (
                record.severity.value,
                record.first_seen_us,
                record.last_seen_us,
                record.finding_count,
                now,
                incident_id,
            ),
        )
        self._db.execute("DELETE FROM hypotheses WHERE incident_id = %s", (incident_id,))
        with self._db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO hypotheses (incident_id, rank, document) VALUES (%s, %s, %s)",
                [
                    (incident_id, rank, document)
                    for rank, document in enumerate(hypotheses, start=1)
                ],
            )

    def mark_correlated(self, seqs: Sequence[int]) -> None:
        with self._db.cursor() as cursor:
            cursor.executemany(
                "DELETE FROM correlation_queue WHERE seq = %s", [(seq,) for seq in seqs]
            )


def _snapshot(row: Sequence[Any]) -> EventSnapshot:
    event_id, device_id, kind, name, severity, occurred_at_us = row
    return EventSnapshot(
        event_id=event_id,
        device_id=device_id,
        kind=EventKind(kind),
        name=name,
        severity=Severity(severity),
        occurred_at_us=occurred_at_us,
    )


def _incident_traces(db: Connection, incident_id: str, limit: int) -> list[str]:
    rows = db.execute(
        "SELECT DISTINCT r.value FROM finding_references AS r "
        "JOIN findings AS f ON f.finding_id = r.finding_id "
        "WHERE f.incident_id = %s AND r.kind = %s ORDER BY r.value LIMIT %s",
        (incident_id, ReferenceKind.TRACE.value, limit),
    ).fetchall()
    return [trace_id for (trace_id,) in rows]


def _stored_event(row: Sequence[Any]) -> StoredEvent:
    event_id, occurred_at_us, received_at, document = row
    return StoredEvent(
        document=document,
        received_at=_utc(received_at),
        position=EventPosition(occurred_at_us=occurred_at_us, event_id=event_id),
    )


def _incidents(db: Connection, rows: Sequence[Any]) -> list[Incident]:
    """Incidents from rows of :data:`_QUERY_INCIDENTS`, with their devices and titles."""
    if not rows:
        return []
    ids = [row[0] for row in rows]
    devices: dict[str, list[str]] = {}
    for incident_id, device_id in db.execute(
        "SELECT DISTINCT incident_id, device_id FROM findings "
        "WHERE incident_id = ANY (%s::text[]) ORDER BY incident_id, device_id",
        (ids,),
    ).fetchall():
        devices.setdefault(incident_id, []).append(device_id)
    titles: dict[str, list[str]] = {}
    for incident_id, title, _ in db.execute(
        "SELECT incident_id, title, MIN(first_seen_us) AS first FROM findings "
        "WHERE incident_id = ANY (%s::text[]) GROUP BY incident_id, title "
        "ORDER BY incident_id, first, title",
        (ids,),
    ).fetchall():
        titles.setdefault(incident_id, []).append(title)
    counts: dict[str, int] = dict(
        db.execute(
            "SELECT incident_id, COUNT(*) FROM hypotheses "
            "WHERE incident_id = ANY (%s::text[]) GROUP BY incident_id",
            (ids,),
        ).fetchall()
    )
    incidents: list[Incident] = []
    for row in rows:
        incident_id, severity, first, last, finding_count, created_at, updated_at = row
        own_devices = devices.get(incident_id, [])
        incidents.append(
            Incident(
                incident_id=incident_id,
                severity=Severity(severity),
                first_seen_us=first,
                last_seen_us=last,
                finding_count=finding_count,
                device_ids=tuple(own_devices[:MAX_LISTED_DEVICES]),
                device_count=len(own_devices),
                titles=tuple(titles.get(incident_id, [])[:MAX_LISTED_TITLES]),
                hypothesis_count=counts.get(incident_id, 0),
                created_at=_utc(created_at),
                updated_at=_utc(updated_at),
            )
        )
    return incidents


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
        kind,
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
        kind=FindingKind(kind),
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
    name, created_at, rotated_at, revoked_at, role = row
    return Operator(
        name=name,
        created_at=_utc(created_at),
        token_rotated_at=_optional_utc(rotated_at),
        revoked_at=_optional_utc(revoked_at),
        role=Role(role),
    )


def _audit_entry(row: TupleRow) -> AuditEntry:
    sequence, occurred_at, actor_kind, actor, action, outcome, target_kind, target, details = row
    return AuditEntry(
        sequence=sequence,
        occurred_at=_utc(occurred_at),
        actor_kind=actor_kind,
        actor=actor,
        action=action,
        outcome=outcome,
        target_kind=target_kind,
        target=target,
        details=parse_audit_details(details),
    )
