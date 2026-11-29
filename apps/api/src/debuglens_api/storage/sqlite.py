"""SQLite storage adapter (standard library ``sqlite3``).

One database file holds registered devices, operators, and accepted events.
The file and its directory are created on first use; on POSIX systems a new
directory is accessible only by its owner and a new database file is readable
only by its owner. The schema is versioned with ``PRAGMA user_version`` and
migrated forward automatically; a database written by a newer version is
refused. Values reach SQL only as bound parameters.
"""

import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Self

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

_BUSY_TIMEOUT_SECONDS: Final = 5.0
_DELETE_CHUNK: Final = 5_000
_ALL_SEVERITIES: Final = tuple(Severity)
_FAILURES: Final = tuple(severity.value for severity in FAILURE_SEVERITIES)
_WAITING: Final = tuple(status.value for status in WAITING_STATUSES)

# One tuple of statements per schema version. Never edit a released
# migration: append a new one.
_MIGRATIONS: Final[tuple[tuple[str, ...], ...]] = (
    (
        """
        CREATE TABLE devices (
            device_id        TEXT PRIMARY KEY,
            token_hash       TEXT NOT NULL UNIQUE,
            created_at       TEXT NOT NULL,
            token_rotated_at TEXT,
            revoked_at       TEXT
        )
        """,
        """
        CREATE TABLE events (
            event_id       TEXT PRIMARY KEY,
            device_id      TEXT NOT NULL REFERENCES devices (device_id),
            kind           TEXT NOT NULL,
            name           TEXT NOT NULL,
            severity       TEXT NOT NULL,
            occurred_at_us INTEGER NOT NULL,
            received_at    TEXT NOT NULL,
            document       TEXT NOT NULL
        )
        """,
        "CREATE INDEX events_by_device_and_time ON events (device_id, occurred_at_us)",
    ),
    (
        """
        CREATE TABLE operators (
            name             TEXT PRIMARY KEY,
            token_hash       TEXT NOT NULL UNIQUE,
            created_at       TEXT NOT NULL,
            token_rotated_at TEXT,
            revoked_at       TEXT
        )
        """,
        "CREATE INDEX events_by_time ON events (occurred_at_us, event_id)",
        "CREATE INDEX events_by_kind_and_receipt ON events (kind, received_at)",
    ),
    (
        """
        CREATE TABLE rule_queue (
            seq      INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT NOT NULL UNIQUE REFERENCES events (event_id) ON DELETE CASCADE
        )
        """,
        """
        CREATE TABLE findings (
            finding_id    TEXT PRIMARY KEY,
            rule_id       TEXT NOT NULL,
            title         TEXT NOT NULL,
            severity      TEXT NOT NULL,
            device_id     TEXT NOT NULL REFERENCES devices (device_id),
            first_seen_us INTEGER NOT NULL,
            last_seen_us  INTEGER NOT NULL,
            created_at    TEXT NOT NULL,
            updated_at    TEXT NOT NULL
        )
        """,
        "CREATE INDEX findings_by_rule_and_device ON findings (rule_id, device_id, last_seen_us)",
        "CREATE INDEX findings_by_device ON findings (device_id)",
        """
        CREATE TABLE rule_matches (
            rule_id        TEXT NOT NULL,
            event_id       TEXT NOT NULL REFERENCES events (event_id) ON DELETE CASCADE,
            device_id      TEXT NOT NULL,
            occurred_at_us INTEGER NOT NULL,
            finding_id     TEXT REFERENCES findings (finding_id) ON DELETE CASCADE,
            PRIMARY KEY (rule_id, event_id)
        )
        """,
        "CREATE INDEX rule_matches_by_device_and_time "
        "ON rule_matches (rule_id, device_id, occurred_at_us)",
        "CREATE INDEX rule_matches_by_event ON rule_matches (event_id)",
        "CREATE INDEX rule_matches_by_finding ON rule_matches (finding_id)",
    ),
    (
        "ALTER TABLE events ADD COLUMN trace_id TEXT",
        "CREATE INDEX events_by_trace ON events (trace_id, occurred_at_us) "
        "WHERE trace_id IS NOT NULL",
        """
        CREATE TABLE incidents (
            incident_id   TEXT PRIMARY KEY,
            severity      TEXT NOT NULL,
            first_seen_us INTEGER NOT NULL,
            last_seen_us  INTEGER NOT NULL,
            finding_count INTEGER NOT NULL,
            created_at    TEXT NOT NULL,
            updated_at    TEXT NOT NULL
        )
        """,
        "ALTER TABLE findings ADD COLUMN incident_id TEXT REFERENCES incidents (incident_id)",
        "CREATE INDEX findings_by_incident ON findings (incident_id)",
        "CREATE INDEX findings_by_device_and_time ON findings (device_id, last_seen_us)",
        "CREATE INDEX rule_matches_by_finding_and_time "
        "ON rule_matches (finding_id, occurred_at_us, event_id)",
        """
        CREATE TABLE incident_aliases (
            alias_id    TEXT PRIMARY KEY,
            incident_id TEXT NOT NULL REFERENCES incidents (incident_id) ON DELETE CASCADE
        )
        """,
        "CREATE INDEX incident_aliases_by_incident ON incident_aliases (incident_id)",
        """
        CREATE TABLE hypotheses (
            incident_id TEXT NOT NULL REFERENCES incidents (incident_id) ON DELETE CASCADE,
            rank        INTEGER NOT NULL,
            document    TEXT NOT NULL,
            PRIMARY KEY (incident_id, rank)
        )
        """,
        """
        CREATE TABLE finding_references (
            finding_id TEXT NOT NULL REFERENCES findings (finding_id) ON DELETE CASCADE,
            kind       TEXT NOT NULL,
            value      TEXT NOT NULL,
            PRIMARY KEY (finding_id, kind, value)
        )
        """,
        "CREATE INDEX finding_references_by_value ON finding_references (kind, value)",
        """
        CREATE TABLE correlation_queue (
            seq        INTEGER PRIMARY KEY AUTOINCREMENT,
            finding_id TEXT NOT NULL REFERENCES findings (finding_id) ON DELETE CASCADE,
            event_id   TEXT REFERENCES events (event_id) ON DELETE CASCADE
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
            analysis_id         TEXT PRIMARY KEY,
            incident_id         TEXT NOT NULL REFERENCES incidents (incident_id) ON DELETE CASCADE,
            status              TEXT NOT NULL,
            provider            TEXT NOT NULL,
            model               TEXT NOT NULL,
            url                 TEXT NOT NULL,
            requested_by        TEXT NOT NULL,
            requested_at        TEXT NOT NULL,
            incident_updated_at TEXT NOT NULL,
            request             TEXT NOT NULL,
            request_sha256      TEXT NOT NULL,
            request_bytes       INTEGER NOT NULL,
            labels              TEXT NOT NULL,
            started_at          TEXT,
            completed_at        TEXT,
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
            analysis_id TEXT NOT NULL REFERENCES analyses (analysis_id) ON DELETE CASCADE,
            event_id    TEXT NOT NULL,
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
        # AUTOINCREMENT: sequence numbers are never reused, also after retention.
        """
        CREATE TABLE audit_log (
            sequence    INTEGER PRIMARY KEY AUTOINCREMENT,
            occurred_at TEXT NOT NULL,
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
        CREATE TRIGGER audit_log_is_append_only BEFORE UPDATE ON audit_log
        BEGIN
            SELECT RAISE(ABORT, 'the audit log is append-only');
        END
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
            occurred_at_us INTEGER NOT NULL,
            value          REAL NOT NULL,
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

# Constant statements for the two shapes of event queries: across all devices
# (walks the time index) and for one device (walks the device index). Every
# value is a bound parameter; unused filters are bound to NULL.
_QUERY_ALL_DEVICES: Final = """
    SELECT event_id, occurred_at_us, received_at, document FROM events
    WHERE (:kind IS NULL OR kind = :kind)
      AND severity IN (:s0, :s1, :s2, :s3, :s4, :s5)
      AND (:since IS NULL OR occurred_at_us >= :since)
      AND (:until IS NULL OR occurred_at_us < :until)
      AND (
          :after_time IS NULL
          OR occurred_at_us < :after_time
          OR (occurred_at_us = :after_time AND event_id < :after_id)
      )
    ORDER BY occurred_at_us DESC, event_id DESC
    LIMIT :limit
"""
_QUERY_FINDINGS: Final = """
    SELECT f.finding_id, f.rule_id, f.title, f.severity, f.device_id, f.first_seen_us,
           f.last_seen_us,
           (SELECT COUNT(*) FROM rule_matches AS m WHERE m.finding_id = f.finding_id),
           f.created_at, f.updated_at, f.kind
    FROM findings AS f
    WHERE (:rule_id IS NULL OR f.rule_id = :rule_id)
      AND (:device_id IS NULL OR f.device_id = :device_id)
      AND f.severity IN (:s0, :s1, :s2, :s3, :s4, :s5)
      AND (:after IS NULL OR f.finding_id < :after)
    ORDER BY f.finding_id DESC
    LIMIT :limit
"""
_GET_FINDING: Final = """
    SELECT f.finding_id, f.rule_id, f.title, f.severity, f.device_id, f.first_seen_us,
           f.last_seen_us,
           (SELECT COUNT(*) FROM rule_matches AS m WHERE m.finding_id = f.finding_id),
           f.created_at, f.updated_at, f.kind
    FROM findings AS f
    WHERE f.finding_id = ?
"""
_INCIDENT_FINDINGS: Final = """
    SELECT f.finding_id, f.rule_id, f.title, f.severity, f.device_id, f.first_seen_us,
           f.last_seen_us,
           (SELECT COUNT(*) FROM rule_matches AS m WHERE m.finding_id = f.finding_id),
           f.created_at, f.updated_at, f.kind
    FROM findings AS f
    WHERE f.incident_id = ?
    ORDER BY f.first_seen_us, f.finding_id
    LIMIT ?
"""
_QUERY_INCIDENTS: Final = """
    SELECT i.incident_id, i.severity, i.first_seen_us, i.last_seen_us, i.finding_count,
           i.created_at, i.updated_at
    FROM incidents AS i
    WHERE i.severity IN (:s0, :s1, :s2, :s3, :s4, :s5)
      AND (:after IS NULL OR i.incident_id < :after)
      AND (
          :device_id IS NULL
          OR EXISTS (
              SELECT 1 FROM findings AS f
              WHERE f.incident_id = i.incident_id AND f.device_id = :device_id
          )
      )
    ORDER BY i.incident_id DESC
    LIMIT :limit
"""
_GET_INCIDENT: Final = """
    SELECT i.incident_id, i.severity, i.first_seen_us, i.last_seen_us, i.finding_count,
           i.created_at, i.updated_at
    FROM incidents AS i
    WHERE i.incident_id = :id
       OR i.incident_id = (SELECT a.incident_id FROM incident_aliases AS a WHERE a.alias_id = :id)
"""
_QUERY_ONE_DEVICE: Final = """
    SELECT event_id, occurred_at_us, received_at, document FROM events
    WHERE device_id = :device_id
      AND (:kind IS NULL OR kind = :kind)
      AND severity IN (:s0, :s1, :s2, :s3, :s4, :s5)
      AND (:since IS NULL OR occurred_at_us >= :since)
      AND (:until IS NULL OR occurred_at_us < :until)
      AND (
          :after_time IS NULL
          OR occurred_at_us < :after_time
          OR (occurred_at_us = :after_time AND event_id < :after_id)
      )
    ORDER BY occurred_at_us DESC, event_id DESC
    LIMIT :limit
"""
_ANALYSES_OF_INCIDENT: Final = """
    SELECT analysis_id, incident_id, status, provider, model, url, requested_by, requested_at,
           incident_updated_at, request_sha256, request_bytes, started_at, completed_at,
           answered_by, result, error
    FROM analyses WHERE incident_id = ? ORDER BY analysis_id DESC LIMIT ?
"""
_LATEST_FINISHED_ANALYSIS: Final = """
    SELECT analysis_id, incident_id, status, provider, model, url, requested_by, requested_at,
           incident_updated_at, request_sha256, request_bytes, started_at, completed_at,
           answered_by, result, error
    FROM analyses
    WHERE provider = ? AND url = ? AND status IN ('completed', 'failed')
      AND started_at IS NOT NULL AND completed_at IS NOT NULL
    ORDER BY completed_at DESC, analysis_id DESC LIMIT 1
"""
_GET_ANALYSIS: Final = """
    SELECT analysis_id, incident_id, status, provider, model, url, requested_by, requested_at,
           incident_updated_at, request_sha256, request_bytes, started_at, completed_at,
           answered_by, result, error, request, labels, output
    FROM analyses WHERE analysis_id = ?
"""
_INSERT_ANALYSIS: Final = """
    INSERT INTO analyses (analysis_id, incident_id, status, provider, model, url, requested_by,
                          requested_at, incident_updated_at, request, request_sha256,
                          request_bytes, labels)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""
_FINISH_ANALYSIS: Final = """
    UPDATE analyses SET status = ?, completed_at = ?, answered_by = ?, output = ?, result = ?,
                        error = ?
    WHERE analysis_id = ? AND status = ? AND started_at = ?
"""
# Analyses hold copies of event content, so they go when their events go.
_DELETE_ANALYSES_OF_DEVICE: Final = """
    DELETE FROM analyses WHERE analysis_id IN (
        SELECT h.analysis_id FROM analysis_events AS h
        JOIN events AS e ON e.event_id = h.event_id
        WHERE e.device_id = ?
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
    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
"""
_QUERY_AUDIT: Final = """
    SELECT sequence, occurred_at, actor_kind, actor, action, outcome, target_kind, target, details
    FROM audit_log
    WHERE (:before IS NULL OR sequence < :before)
      AND (:action IS NULL OR action = :action)
      AND (:actor IS NULL OR actor = :actor)
      AND (:target IS NULL OR target = :target)
      AND (:outcome IS NULL OR outcome = :outcome)
    ORDER BY sequence DESC
    LIMIT :limit
"""


def _timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _optional_datetime(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _record(db: sqlite3.Connection, entry: NewAuditEntry | None) -> None:
    """Append ``entry`` to the audit log in the current transaction, if there is one."""
    if entry is None:
        return
    db.execute(
        _INSERT_AUDIT,
        (
            _timestamp(entry.occurred_at),
            entry.actor.kind.value,
            entry.actor.name,
            entry.action.value,
            entry.outcome.value,
            None if entry.target_kind is None else entry.target_kind.value,
            entry.target,
            audit_details_json(entry.details),
        ),
    )


@contextmanager
def _immediate_transaction(connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run the block in a write transaction: committed on success, else rolled back."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield connection
        connection.execute("COMMIT")
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise


def _migrate(connection: sqlite3.Connection) -> None:
    with _immediate_transaction(connection) as db:
        (version,) = db.execute("PRAGMA user_version").fetchone()
        if version > SCHEMA_VERSION:
            raise StoreError(
                f"the database uses schema version {version}, but this version of "
                f"debuglens-api supports up to {SCHEMA_VERSION}; upgrade debuglens-api"
            )
        for migration in _MIGRATIONS[version:]:
            for statement in migration:
                db.execute(statement)
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION:d}")


class SqliteStore:
    """Device, operator, and event storage in a single SQLite database.

    Safe to share between threads: every operation holds an internal lock.
    Acknowledged writes are durable (``synchronous=FULL``); the WAL journal
    lets the command-line tools run while the server is running. Database
    failures are raised as :class:`StoreError`.
    """

    def __init__(self, connection: sqlite3.Connection) -> None:
        """Wrap an open connection; use :meth:`open` to open a database file."""
        self._connection = connection
        self._lock = threading.Lock()

    @classmethod
    def open(cls, path: Path) -> Self:
        """Open the database at ``path``, creating or migrating it as needed.

        Raises:
            StoreError: If the database cannot be opened, or was written by a
                newer version of the service.
        """
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            path.touch(mode=0o600, exist_ok=True)
            connection = sqlite3.connect(
                path,
                isolation_level=None,  # transactions are managed explicitly
                check_same_thread=False,  # access is serialized by the store's lock
                timeout=_BUSY_TIMEOUT_SECONDS,
            )
        except (OSError, sqlite3.Error) as error:
            raise StoreError(f"cannot open the database {path}: {error}") from error
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("PRAGMA foreign_keys = ON")
            _migrate(connection)
        except sqlite3.Error as error:
            connection.close()
            raise StoreError(f"cannot use the database {path}: {error}") from error
        except BaseException:
            connection.close()
            raise
        return cls(connection)

    def close(self) -> None:
        """Close the database connection."""
        with self._lock:
            self._connection.close()

    def check(self) -> None:
        """Verify that the database answers and has the expected schema."""
        with self._locked() as db:
            (version,) = db.execute("PRAGMA user_version").fetchone()
        if version != SCHEMA_VERSION:
            raise StoreError(
                f"the database uses schema version {version}, expected {SCHEMA_VERSION}"
            )

    @contextmanager
    def _locked(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._connection
            except sqlite3.Error as error:
                raise StoreError(f"database error: {error}") from error

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._locked() as connection, _immediate_transaction(connection):
            yield connection

    # -- devices -----------------------------------------------------------

    def add_device(
        self, device_id: str, token_hash: str, now: datetime, *, audit: NewAuditEntry | None = None
    ) -> None:
        """Register a device. Raises :class:`DeviceExistsError`."""
        with self._transaction() as db:
            exists = db.execute(
                "SELECT 1 FROM devices WHERE device_id = ?", (device_id,)
            ).fetchone()
            if exists is not None:
                raise DeviceExistsError(device_id)
            db.execute(
                "INSERT INTO devices (device_id, token_hash, created_at) VALUES (?, ?, ?)",
                (device_id, token_hash, _timestamp(now)),
            )
            _record(db, audit)

    def replace_token(
        self, device_id: str, token_hash: str, now: datetime, *, audit: NewAuditEntry | None = None
    ) -> None:
        """Store a new token hash and re-enable the device. Raises :class:`UnknownDeviceError`."""
        with self._transaction() as db:
            cursor = db.execute(
                "UPDATE devices SET token_hash = ?, token_rotated_at = ?, revoked_at = NULL "
                "WHERE device_id = ?",
                (token_hash, _timestamp(now), device_id),
            )
            if cursor.rowcount == 0:
                raise UnknownDeviceError(device_id)
            _record(db, audit)

    def revoke_device(
        self, device_id: str, now: datetime, *, audit: NewAuditEntry | None = None
    ) -> None:
        """Disable a device's token; its events are kept. Raises :class:`UnknownDeviceError`."""
        with self._transaction() as db:
            cursor = db.execute(
                "UPDATE devices SET revoked_at = COALESCE(revoked_at, ?) WHERE device_id = ?",
                (_timestamp(now), device_id),
            )
            if cursor.rowcount == 0:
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
            exists = db.execute(
                "SELECT 1 FROM devices WHERE device_id = ?", (device_id,)
            ).fetchone()
            if exists is None:
                raise UnknownDeviceError(device_id)
            db.execute(_DELETE_ANALYSES_OF_DEVICE, (device_id,))
            incidents = db.execute(
                "SELECT DISTINCT incident_id FROM findings "
                "WHERE device_id = ? AND incident_id IS NOT NULL",
                (device_id,),
            ).fetchall()
            for (incident_id,) in incidents:
                db.execute(
                    "INSERT INTO correlation_queue (finding_id) SELECT finding_id FROM findings "
                    "WHERE incident_id = ? AND device_id <> ? ORDER BY first_seen_us, finding_id",
                    (incident_id, device_id),
                )
                db.execute(
                    "UPDATE findings SET incident_id = NULL WHERE incident_id = ?", (incident_id,)
                )
                db.execute("DELETE FROM incidents WHERE incident_id = ?", (incident_id,))
            findings: int = db.execute(
                "DELETE FROM findings WHERE device_id = ?", (device_id,)
            ).rowcount
            events: int = db.execute(
                "DELETE FROM events WHERE device_id = ?", (device_id,)
            ).rowcount
            db.execute("DELETE FROM devices WHERE device_id = ?", (device_id,))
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
        with self._locked() as db:
            rows = db.execute(
                "SELECT device_id, created_at, token_rotated_at, revoked_at "
                "FROM devices ORDER BY device_id"
            ).fetchall()
        return [_device(row) for row in rows]

    def device_summaries(self) -> list[DeviceSummary]:
        """All registered devices with their event counts, ordered by id."""
        with self._locked() as db:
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
                last_received_at=_optional_datetime(row[5]),
            )
            for row in rows
        ]

    def find_active_device(self, token_hash: str) -> Device | None:
        """The active device holding the token with this hash, if any."""
        with self._locked() as db:
            row = db.execute(
                "SELECT device_id, created_at, token_rotated_at, revoked_at FROM devices "
                "WHERE token_hash = ? AND revoked_at IS NULL",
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
            exists = db.execute("SELECT 1 FROM operators WHERE name = ?", (name,)).fetchone()
            if exists is not None:
                raise OperatorExistsError(name)
            db.execute(
                "INSERT INTO operators (name, token_hash, created_at, role) VALUES (?, ?, ?, ?)",
                (name, token_hash, _timestamp(now), role.value),
            )
            _record(db, audit)

    def replace_operator_token(
        self, name: str, token_hash: str, now: datetime, *, audit: NewAuditEntry | None = None
    ) -> None:
        """Store a new token hash and re-enable the operator.

        Raises :class:`UnknownOperatorError`.
        """
        with self._transaction() as db:
            cursor = db.execute(
                "UPDATE operators SET token_hash = ?, token_rotated_at = ?, revoked_at = NULL "
                "WHERE name = ?",
                (token_hash, _timestamp(now), name),
            )
            if cursor.rowcount == 0:
                raise UnknownOperatorError(name)
            _record(db, audit)

    def revoke_operator(
        self, name: str, now: datetime, *, audit: NewAuditEntry | None = None
    ) -> None:
        """Disable an operator's token. Raises :class:`UnknownOperatorError`."""
        with self._transaction() as db:
            cursor = db.execute(
                "UPDATE operators SET revoked_at = COALESCE(revoked_at, ?) WHERE name = ?",
                (_timestamp(now), name),
            )
            if cursor.rowcount == 0:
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
            row = db.execute("SELECT role FROM operators WHERE name = ?", (name,)).fetchone()
            if row is None:
                raise UnknownOperatorError(name)
            previous = Role(row[0])
            if previous is not role:
                db.execute("UPDATE operators SET role = ? WHERE name = ?", (role.value, name))
                if audit is not None:
                    _record(db, audit.with_details(previous_role=previous.value))
        return previous

    def list_operators(self) -> list[Operator]:
        """All registered operators, ordered by name."""
        with self._locked() as db:
            rows = db.execute(
                "SELECT name, created_at, token_rotated_at, revoked_at, role FROM operators "
                "ORDER BY name"
            ).fetchall()
        return [_operator(row) for row in rows]

    def find_active_operator(self, token_hash: str) -> Operator | None:
        """The active operator holding the token with this hash, if any."""
        with self._locked() as db:
            row = db.execute(
                "SELECT name, created_at, token_rotated_at, revoked_at, role FROM operators "
                "WHERE token_hash = ? AND revoked_at IS NULL",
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
        received = _timestamp(received_at)
        with self._transaction() as db:
            for event in events:
                event_id = str(event.event_id)
                document = event.to_json()
                cursor = db.execute(
                    "INSERT INTO events (event_id, device_id, kind, name, severity, "
                    "occurred_at_us, received_at, document, trace_id) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (event_id) DO NOTHING",
                    (
                        event_id,
                        device_id,
                        event.kind.value,
                        event.name,
                        event.severity.value,
                        microseconds_since_epoch(event.occurred_at),
                        received,
                        document,
                        trace_id_of(event),
                    ),
                )
                if cursor.rowcount == 1:
                    db.execute("INSERT INTO rule_queue (event_id) VALUES (?)", (event_id,))
                    outcomes.append(StoreOutcome.STORED)
                    continue
                existing = db.execute(
                    "SELECT device_id, document FROM events WHERE event_id = ?", (event_id,)
                ).fetchone()
                same = existing is not None and tuple(existing) == (device_id, document)
                outcomes.append(StoreOutcome.DUPLICATE if same else StoreOutcome.CONFLICT)
        return outcomes

    def count_events(self, device_id: str | None = None) -> int:
        """Number of stored events, optionally for one device."""
        with self._locked() as db:
            if device_id is None:
                row = db.execute("SELECT COUNT(*) FROM events").fetchone()
            else:
                row = db.execute(
                    "SELECT COUNT(*) FROM events WHERE device_id = ?", (device_id,)
                ).fetchone()
        count: int = row[0]
        return count

    def query_events(self, query: EventQuery) -> EventPage:
        """List stored events, newest ``occurred_at`` first (ties: highest event id first)."""
        severities = _ALL_SEVERITIES if query.severities is None else tuple(query.severities)
        slots = [severity.value for severity in severities]
        parameters: dict[str, object] = {
            "device_id": query.device_id,
            "kind": None if query.kind is None else query.kind.value,
            "since": query.since_us,
            "until": query.until_us,
            "after_time": None if query.after is None else query.after.occurred_at_us,
            "after_id": None if query.after is None else query.after.event_id,
            "limit": query.limit + 1,  # one more, to tell whether another page follows
        }
        for index in range(len(_ALL_SEVERITIES)):
            parameters[f"s{index}"] = slots[index] if index < len(slots) else None
        statement = _QUERY_ALL_DEVICES if query.device_id is None else _QUERY_ONE_DEVICE
        with self._locked() as db:
            rows = db.execute(statement, parameters).fetchall()
        events = [
            StoredEvent(
                document=document,
                received_at=datetime.fromisoformat(received_at),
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
        cutoff_text = _timestamp(cutoff)
        total = 0
        while True:
            with self._transaction() as db:
                deleted: int = db.execute(
                    "DELETE FROM events WHERE rowid IN ("
                    "SELECT rowid FROM events WHERE kind = ? AND received_at < ? LIMIT ?)",
                    (kind.value, cutoff_text, _DELETE_CHUNK),
                ).rowcount
            total += deleted
            if deleted < _DELETE_CHUNK:
                break
        with self._transaction() as db:
            db.execute(_DELETE_ORPHANED_ANALYSES)
        return total

    # -- rules and findings ------------------------------------------------

    @contextmanager
    def rule_work(self) -> Iterator[RuleWork]:
        """Start one step of rule evaluation, in a write transaction."""
        with self._transaction() as db:
            yield _SqliteRuleWork(db)

    def count_pending_events(self) -> int:
        """Number of stored events waiting for rule evaluation."""
        with self._locked() as db:
            (count,) = db.execute("SELECT COUNT(*) FROM rule_queue").fetchone()
        pending: int = count
        return pending

    def query_findings(self, query: FindingQuery) -> FindingPage:
        """List findings, newest first (by finding id, which grows with time)."""
        severities = _ALL_SEVERITIES if query.severities is None else tuple(query.severities)
        slots = [severity.value for severity in severities]
        parameters: dict[str, object] = {
            "rule_id": query.rule_id,
            "device_id": query.device_id,
            "after": query.after,
            "limit": query.limit + 1,
        }
        for index in range(len(_ALL_SEVERITIES)):
            parameters[f"s{index}"] = slots[index] if index < len(slots) else None
        with self._locked() as db:
            rows = db.execute(_QUERY_FINDINGS, parameters).fetchall()
        return FindingPage(
            findings=[_finding(row) for row in rows[: query.limit]],
            has_more=len(rows) > query.limit,
        )

    def get_finding(self, finding_id: str) -> Finding | None:
        """The finding with this id, if any."""
        with self._locked() as db:
            row = db.execute(_GET_FINDING, (finding_id,)).fetchone()
        return None if row is None else _finding(row)

    def finding_evidence(self, finding_id: str, limit: int) -> list[StoredEvent]:
        """The finding's evidence events that are still stored, oldest first."""
        with self._locked() as db:
            rows = db.execute(
                "SELECT e.event_id, e.occurred_at_us, e.received_at, e.document "
                "FROM rule_matches AS m JOIN events AS e ON e.event_id = m.event_id "
                "WHERE m.finding_id = ? ORDER BY e.occurred_at_us, e.event_id LIMIT ?",
                (finding_id, limit),
            ).fetchall()
        return [
            StoredEvent(
                document=document,
                received_at=datetime.fromisoformat(received_at),
                position=EventPosition(occurred_at_us=occurred_at_us, event_id=event_id),
            )
            for event_id, occurred_at_us, received_at, document in rows
        ]

    def rule_activity(self) -> dict[str, RuleActivity]:
        """Finding counts and latest activity per rule id."""
        with self._locked() as db:
            rows = db.execute(
                "SELECT rule_id, COUNT(*), MAX(updated_at) FROM findings GROUP BY rule_id"
            ).fetchall()
        return {
            rule_id: RuleActivity(finding_count=count, last_finding_at=_optional_datetime(last))
            for rule_id, count, last in rows
        }

    def finding_assessments(self, finding_id: str) -> dict[str, str]:
        """The stored assessments of an anomaly finding's evidence, by event id."""
        with self._locked() as db:
            rows = db.execute(
                "SELECT m.event_id, s.assessment FROM rule_matches AS m "
                "JOIN metric_samples AS s "
                "ON s.detector_id = m.rule_id AND s.event_id = m.event_id "
                "WHERE m.finding_id = ? AND s.assessment IS NOT NULL",
                (finding_id,),
            ).fetchall()
        return dict(rows)

    def sample_counts(self) -> dict[str, int]:
        """Readings recorded per anomaly detector id."""
        with self._locked() as db:
            rows = db.execute(
                "SELECT detector_id, COUNT(*) FROM metric_samples GROUP BY detector_id"
            ).fetchall()
        return dict(rows)

    def count_findings(self, device_id: str | None = None) -> int:
        """Number of findings, optionally for one device."""
        with self._locked() as db:
            if device_id is None:
                row = db.execute("SELECT COUNT(*) FROM findings").fetchone()
            else:
                row = db.execute(
                    "SELECT COUNT(*) FROM findings WHERE device_id = ?", (device_id,)
                ).fetchone()
        count: int = row[0]
        return count

    # -- incidents -----------------------------------------------------------

    @contextmanager
    def correlation_work(self) -> Iterator[CorrelationWork]:
        """Start one step of correlation, in a write transaction."""
        with self._transaction() as db:
            yield _SqliteCorrelationWork(db)

    def count_pending_evidence(self) -> int:
        """Number of evidence events waiting for correlation."""
        with self._locked() as db:
            (count,) = db.execute("SELECT COUNT(*) FROM correlation_queue").fetchone()
        pending: int = count
        return pending

    def query_incidents(self, query: IncidentQuery) -> IncidentPage:
        """List incidents, newest first (by incident id, which grows with time)."""
        severities = _ALL_SEVERITIES if query.severities is None else tuple(query.severities)
        slots = [severity.value for severity in severities]
        parameters: dict[str, object] = {
            "device_id": query.device_id,
            "after": query.after,
            "limit": query.limit + 1,
        }
        for index in range(len(_ALL_SEVERITIES)):
            parameters[f"s{index}"] = slots[index] if index < len(slots) else None
        with self._locked() as db:
            rows = db.execute(_QUERY_INCIDENTS, parameters).fetchall()
            incidents = _incidents(db, rows[: query.limit])
        return IncidentPage(incidents=incidents, has_more=len(rows) > query.limit)

    def get_incident(self, incident_id: str) -> Incident | None:
        """The incident with this id, or the one an incident with this id was merged into."""
        with self._locked() as db:
            row = db.execute(_GET_INCIDENT, {"id": incident_id}).fetchone()
            incidents = [] if row is None else _incidents(db, [row])
        return incidents[0] if incidents else None

    def findings_of_incident(self, incident_id: str, limit: int) -> list[Finding]:
        """The incident's findings, earliest ``first_seen`` first."""
        with self._locked() as db:
            rows = db.execute(_INCIDENT_FINDINGS, (incident_id, limit)).fetchall()
        return [_finding(row) for row in rows]

    def hypotheses_of_incident(self, incident_id: str) -> list[str]:
        """The incident's hypotheses as stored (JSON documents), strongest first."""
        with self._locked() as db:
            rows = db.execute(
                "SELECT document FROM hypotheses WHERE incident_id = ? ORDER BY rank",
                (incident_id,),
            ).fetchall()
        return [document for (document,) in rows]

    def stored_events(self, event_ids: Sequence[str]) -> list[StoredEvent]:
        """Those of these events that are still stored, oldest ``occurred_at`` first."""
        events: list[StoredEvent] = []
        with self._locked() as db:
            for event_id in dict.fromkeys(event_ids):
                row = db.execute(
                    "SELECT event_id, occurred_at_us, received_at, document FROM events "
                    "WHERE event_id = ?",
                    (event_id,),
                ).fetchone()
                if row is not None:
                    events.append(_stored_event(row))
        return sorted(events, key=_by_occurrence)

    def trace_context(
        self, incident_id: str, start_us: int, end_us: int, trace_limit: int, event_limit: int
    ) -> tuple[list[str], list[TraceEvent]]:
        """The incident's trace ids and the stored events of those traces in the time range."""
        events: list[StoredEvent] = []
        evidence: dict[str, list[str]] = {}
        with self._locked() as db:
            trace_ids = _incident_traces(db, incident_id, trace_limit)
            for trace_id in trace_ids:
                rows = db.execute(
                    "SELECT event_id, occurred_at_us, received_at, document FROM events "
                    "WHERE trace_id = ? AND occurred_at_us BETWEEN ? AND ? "
                    "ORDER BY occurred_at_us, event_id LIMIT ?",
                    (trace_id, start_us, end_us, event_limit),
                ).fetchall()
                events.extend(_stored_event(row) for row in rows)
            events = sorted(events, key=_by_occurrence)[:event_limit]
            for stored in events:
                event_id = stored.position.event_id
                rows = db.execute(
                    "SELECT m.finding_id FROM rule_matches AS m "
                    "JOIN findings AS f ON f.finding_id = m.finding_id "
                    "WHERE m.event_id = ? AND f.incident_id = ? ORDER BY m.finding_id",
                    (event_id, incident_id),
                ).fetchall()
                evidence[event_id] = [finding_id for (finding_id,) in rows]
        return trace_ids, [
            TraceEvent(event=stored, finding_ids=tuple(evidence[stored.position.event_id]))
            for stored in events
        ]

    # -- AI analyses ---------------------------------------------------------

    def add_analysis(self, analysis: NewAnalysis, *, audit: NewAuditEntry | None = None) -> None:
        """Record a pending analysis, keeping the incident's newest; may refuse it."""
        incident_id = analysis.incident_id
        event_ids = list(dict.fromkeys(analysis.event_ids))
        with self._transaction() as db:
            if (
                db.execute(
                    "SELECT 1 FROM incidents WHERE incident_id = ?", (incident_id,)
                ).fetchone()
                is None
            ):
                raise AnalysisRefusedError(AnalysisRefusal.INCIDENT_GONE)
            for event_id in event_ids:
                if (
                    db.execute("SELECT 1 FROM events WHERE event_id = ?", (event_id,)).fetchone()
                    is None
                ):
                    raise AnalysisRefusedError(AnalysisRefusal.EVIDENCE_GONE)
            (waiting_here,) = db.execute(
                "SELECT COUNT(*) FROM analyses WHERE incident_id = ? AND status IN (?, ?)",
                (incident_id, *_WAITING),
            ).fetchone()
            if waiting_here:
                raise AnalysisRefusedError(AnalysisRefusal.IN_PROGRESS)
            (waiting,) = db.execute(
                "SELECT COUNT(*) FROM analyses WHERE status IN (?, ?)", _WAITING
            ).fetchone()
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
                    _timestamp(analysis.requested_at),
                    _timestamp(analysis.incident_updated_at),
                    analysis.request,
                    analysis.request_sha256,
                    len(analysis.request.encode("utf-8")),
                    analysis.labels,
                ),
            )
            db.executemany(
                "INSERT INTO analysis_events (analysis_id, event_id) VALUES (?, ?)",
                [(analysis.analysis_id, event_id) for event_id in event_ids],
            )
            db.execute(
                "DELETE FROM analyses WHERE incident_id = ? AND analysis_id NOT IN ("
                "SELECT analysis_id FROM analyses WHERE incident_id = ? "
                "ORDER BY analysis_id DESC LIMIT ?)",
                (incident_id, incident_id, MAX_KEPT_ANALYSES),
            )
            _record(db, audit)

    def analyses_of_incident(self, incident_id: str, limit: int) -> list[Analysis]:
        """The incident's analyses, newest first."""
        with self._locked() as db:
            rows = db.execute(_ANALYSES_OF_INCIDENT, (incident_id, limit)).fetchall()
        return [_analysis(row) for row in rows]

    def latest_finished_analysis(self, provider: str, url: str) -> Analysis | None:
        """The provider's latest analysis that was sent to it and has finished, if any."""
        with self._locked() as db:
            row = db.execute(_LATEST_FINISHED_ANALYSIS, (provider, url)).fetchone()
        return None if row is None else _analysis(row)

    def get_analysis(self, analysis_id: str) -> AnalysisDetail | None:
        """The analysis with this id, with its request and the raw answer, if any."""
        with self._locked() as db:
            row = db.execute(_GET_ANALYSIS, (analysis_id,)).fetchone()
        if row is None:
            return None
        return AnalysisDetail(
            analysis=_analysis(row[:16]), request=row[16], labels=row[17], output=row[18]
        )

    def fail_stale_analyses(self, started_before: datetime, error: str, now: datetime) -> int:
        """Mark analyses running since before ``started_before`` as failed; return how many."""
        with self._transaction() as db:
            failed: int = db.execute(
                "UPDATE analyses SET status = ?, completed_at = ?, error = ? "
                "WHERE status = ? AND started_at < ?",
                (
                    AnalysisStatus.FAILED.value,
                    _timestamp(now),
                    error,
                    AnalysisStatus.RUNNING.value,
                    _timestamp(started_before),
                ),
            ).rowcount
        return failed

    def fail_waiting_analyses(self, error: str, now: datetime) -> int:
        """Mark every analysis that has not ended as failed; return how many."""
        with self._transaction() as db:
            failed: int = db.execute(
                "UPDATE analyses SET status = ?, completed_at = ?, error = ? "
                "WHERE status IN (?, ?)",
                (AnalysisStatus.FAILED.value, _timestamp(now), error, *_WAITING),
            ).rowcount
        return failed

    def claim_analysis(self, now: datetime) -> ClaimedAnalysis | None:
        """Start the oldest pending analysis, if any."""
        with self._transaction() as db:
            row = db.execute(
                "SELECT analysis_id, provider, model, url, request, labels FROM analyses "
                "WHERE status = ? ORDER BY analysis_id LIMIT 1",
                (AnalysisStatus.PENDING.value,),
            ).fetchone()
            if row is None:
                return None
            db.execute(
                "UPDATE analyses SET status = ?, started_at = ? WHERE analysis_id = ?",
                (AnalysisStatus.RUNNING.value, _timestamp(now), row[0]),
            )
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
        with self._transaction() as db:
            updated: int = db.execute(
                _FINISH_ANALYSIS,
                (
                    outcome.status.value,
                    _timestamp(outcome.completed_at),
                    outcome.answered_by,
                    outcome.output,
                    outcome.result,
                    outcome.error,
                    analysis_id,
                    AnalysisStatus.RUNNING.value,
                    _timestamp(started_at),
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
        with self._locked() as db:
            rows = db.execute(_QUERY_AUDIT, parameters).fetchall()
        return AuditPage(
            entries=[_audit_entry(row) for row in rows[: query.limit]],
            has_more=len(rows) > query.limit,
        )

    def delete_audit_entries_before(self, cutoff: datetime, *, audit: NewAuditEntry) -> int:
        """Delete the entries that occurred before ``cutoff``, and record that; return how many."""
        with self._transaction() as db:
            deleted: int = db.execute(
                "DELETE FROM audit_log WHERE occurred_at < ?", (_timestamp(cutoff),)
            ).rowcount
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
        requested_at=datetime.fromisoformat(requested_at),
        incident_updated_at=datetime.fromisoformat(incident_updated_at),
        request_sha256=request_sha256,
        request_bytes=request_bytes,
        started_at=_optional_datetime(started_at),
        completed_at=_optional_datetime(completed_at),
        answered_by=answered_by,
        result=result,
        error=error,
    )


def _by_occurrence(stored: StoredEvent) -> tuple[int, str]:
    return stored.position.occurred_at_us, stored.position.event_id


def _stored_event(row: Sequence[Any]) -> StoredEvent:
    event_id, occurred_at_us, received_at, document = row
    return StoredEvent(
        document=document,
        received_at=datetime.fromisoformat(received_at),
        position=EventPosition(occurred_at_us=occurred_at_us, event_id=event_id),
    )


def _incidents(db: sqlite3.Connection, rows: Sequence[Any]) -> list[Incident]:
    """Incidents from rows of :data:`_QUERY_INCIDENTS`, with their devices and titles."""
    incidents: list[Incident] = []
    for row in rows:
        incident_id, severity, first, last, finding_count, created_at, updated_at = row
        devices = [
            device_id
            for (device_id,) in db.execute(
                "SELECT DISTINCT device_id FROM findings WHERE incident_id = ? ORDER BY device_id",
                (incident_id,),
            ).fetchall()
        ]
        titles = [
            title
            for title, _ in db.execute(
                "SELECT title, MIN(first_seen_us) AS first FROM findings WHERE incident_id = ? "
                "GROUP BY title ORDER BY first, title LIMIT ?",
                (incident_id, MAX_LISTED_TITLES),
            ).fetchall()
        ]
        (hypothesis_count,) = db.execute(
            "SELECT COUNT(*) FROM hypotheses WHERE incident_id = ?", (incident_id,)
        ).fetchone()
        incidents.append(
            Incident(
                incident_id=incident_id,
                severity=Severity(severity),
                first_seen_us=first,
                last_seen_us=last,
                finding_count=finding_count,
                device_ids=tuple(devices[:MAX_LISTED_DEVICES]),
                device_count=len(devices),
                titles=tuple(titles),
                hypothesis_count=hypothesis_count,
                created_at=datetime.fromisoformat(created_at),
                updated_at=datetime.fromisoformat(updated_at),
            )
        )
    return incidents


class _SqliteRuleWork:
    """:class:`RuleWork` on a connection inside a write transaction."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    def pending_events(self, limit: int) -> list[PendingEvent]:
        rows = self._db.execute(
            "SELECT e.event_id, e.device_id, e.occurred_at_us, e.document "
            "FROM rule_queue AS q JOIN events AS e ON e.event_id = q.event_id "
            "ORDER BY q.seq LIMIT ?",
            (limit,),
        ).fetchall()
        return [PendingEvent(*row) for row in rows]

    def record_match(self, rule_id: str, event: PendingEvent) -> None:
        self._db.execute(
            "INSERT INTO rule_matches (rule_id, event_id, device_id, occurred_at_us) "
            "VALUES (?, ?, ?, ?) ON CONFLICT (rule_id, event_id) DO NOTHING",
            (rule_id, event.event_id, event.device_id, event.occurred_at_us),
        )

    def finding_overlapping(
        self, rule_id: str, device_id: str, start_us: int, end_us: int
    ) -> FindingSpan | None:
        row = self._db.execute(
            "SELECT finding_id, first_seen_us, last_seen_us FROM findings "
            "WHERE rule_id = ? AND device_id = ? AND first_seen_us <= ? AND last_seen_us >= ? "
            "ORDER BY last_seen_us DESC LIMIT 1",
            (rule_id, device_id, end_us, start_us),
        ).fetchone()
        return None if row is None else FindingSpan(*row)

    def unassigned_matches(
        self, rule_id: str, device_id: str, start_us: int, end_us: int, limit: int
    ) -> list[tuple[int, str]]:
        rows = self._db.execute(
            "SELECT occurred_at_us, event_id FROM rule_matches "
            "WHERE rule_id = ? AND device_id = ? AND finding_id IS NULL "
            "AND occurred_at_us BETWEEN ? AND ? ORDER BY occurred_at_us, event_id LIMIT ?",
            (rule_id, device_id, start_us, end_us, limit),
        ).fetchall()
        return [(occurred_at_us, event_id) for occurred_at_us, event_id in rows]

    def create_finding(self, finding: NewFinding, event_ids: Sequence[str]) -> None:
        created = _timestamp(finding.created_at)
        self._db.execute(
            "INSERT INTO findings (finding_id, rule_id, title, severity, device_id, "
            "first_seen_us, last_seen_us, created_at, updated_at, kind) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                finding.finding_id,
                finding.rule_id,
                finding.title,
                finding.severity.value,
                finding.device_id,
                finding.first_seen_us,
                finding.last_seen_us,
                created,
                created,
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
            "UPDATE findings SET first_seen_us = MIN(first_seen_us, ?), "
            "last_seen_us = MAX(last_seen_us, ?), updated_at = ? WHERE finding_id = ?",
            (span[0], span[1], _timestamp(now), finding_id),
        )

    def mark_evaluated(self, event_ids: Sequence[str]) -> None:
        self._db.executemany(
            "DELETE FROM rule_queue WHERE event_id = ?", [(event_id,) for event_id in event_ids]
        )

    def baseline_values(
        self, detector_id: str, event: PendingEvent, limit: int, since_us: int | None
    ) -> list[float]:
        rows = self._db.execute(
            "SELECT value FROM metric_samples "
            "WHERE detector_id = ? AND device_id = ? "
            "AND (occurred_at_us < ? OR (occurred_at_us = ? AND event_id < ?)) "
            "AND (? IS NULL OR occurred_at_us >= ?) "
            "ORDER BY occurred_at_us DESC, event_id DESC LIMIT ?",
            (
                detector_id,
                event.device_id,
                event.occurred_at_us,
                event.occurred_at_us,
                event.event_id,
                since_us,
                since_us,
                limit,
            ),
        ).fetchall()
        return [value for (value,) in reversed(rows)]

    def record_sample(
        self, detector_id: str, event: PendingEvent, value: float, assessment: str | None
    ) -> None:
        self._db.execute(
            "INSERT INTO metric_samples "
            "(detector_id, event_id, device_id, occurred_at_us, value, assessment) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (detector_id, event_id) DO NOTHING",
            (detector_id, event.event_id, event.device_id, event.occurred_at_us, value, assessment),
        )

    def _assign(self, finding_id: str, rule_id: str, event_ids: Sequence[str]) -> None:
        self._db.executemany(
            "UPDATE rule_matches SET finding_id = ? WHERE rule_id = ? AND event_id = ?",
            [(finding_id, rule_id, event_id) for event_id in event_ids],
        )
        self._db.executemany(
            "INSERT INTO correlation_queue (finding_id, event_id) VALUES (?, ?)",
            [(finding_id, event_id) for event_id in event_ids],
        )


class _SqliteCorrelationWork:
    """:class:`CorrelationWork` on a connection inside a write transaction."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._db = connection

    def pending_evidence(self, limit: int) -> list[PendingEvidence]:
        rows = self._db.execute(
            "SELECT q.seq, q.finding_id, q.event_id, e.document FROM correlation_queue AS q "
            "LEFT JOIN events AS e ON e.event_id = q.event_id ORDER BY q.seq LIMIT ?",
            (limit,),
        ).fetchall()
        return [PendingEvidence(*row) for row in rows]

    def index_trace(self, event_id: str, trace_id: str) -> None:
        self._db.execute(
            "UPDATE events SET trace_id = ? WHERE event_id = ? AND trace_id IS NULL",
            (trace_id, event_id),
        )

    def add_reference(self, finding_id: str, kind: ReferenceKind, value: str) -> None:
        self._db.execute(
            "INSERT INTO finding_references (finding_id, kind, value) VALUES (?, ?, ?) "
            "ON CONFLICT DO NOTHING",
            (finding_id, kind.value, value),
        )

    def finding(self, finding_id: str) -> CorrelatedFinding | None:
        row = self._db.execute(
            "SELECT finding_id, device_id, first_seen_us, last_seen_us, incident_id "
            "FROM findings WHERE finding_id = ?",
            (finding_id,),
        ).fetchone()
        return None if row is None else CorrelatedFinding(*row)

    def incidents_near(self, device_id: str, start_us: int, end_us: int) -> set[str]:
        rows = self._db.execute(
            "SELECT DISTINCT incident_id FROM findings WHERE device_id = ? "
            "AND last_seen_us >= ? AND first_seen_us <= ? AND incident_id IS NOT NULL",
            (device_id, start_us, end_us),
        ).fetchall()
        return {incident_id for (incident_id,) in rows}

    def linked_incidents(self, finding_id: str) -> set[str]:
        parent = ReferenceKind.PARENT.value
        rows = self._db.execute(
            # Evidence that shares a trace or a parent event.
            "SELECT f.incident_id FROM finding_references AS own "
            "JOIN finding_references AS other ON other.kind = own.kind AND other.value = own.value "
            "JOIN findings AS f ON f.finding_id = other.finding_id "
            "WHERE own.finding_id = :finding AND f.incident_id IS NOT NULL "
            "UNION "
            # Evidence that is the parent of this finding's evidence.
            "SELECT f.incident_id FROM finding_references AS own "
            "JOIN rule_matches AS m ON m.event_id = own.value "
            "JOIN findings AS f ON f.finding_id = m.finding_id "
            "WHERE own.finding_id = :finding AND own.kind = :parent AND f.incident_id IS NOT NULL "
            "UNION "
            # Evidence whose parent is this finding's evidence.
            "SELECT f.incident_id FROM rule_matches AS m "
            "JOIN finding_references AS other ON other.kind = :parent AND other.value = m.event_id "
            "JOIN findings AS f ON f.finding_id = other.finding_id "
            "WHERE m.finding_id = :finding AND f.incident_id IS NOT NULL",
            {"finding": finding_id, "parent": parent},
        ).fetchall()
        return {incident_id for (incident_id,) in rows}

    def create_incident(self, incident_id: str, now: datetime) -> None:
        created = _timestamp(now)
        self._db.execute(
            "INSERT INTO incidents (incident_id, severity, first_seen_us, last_seen_us, "
            "finding_count, created_at, updated_at) VALUES (?, ?, 0, 0, 0, ?, ?)",
            (incident_id, Severity.DEBUG.value, created, created),
        )

    def assign(self, finding_id: str, incident_id: str) -> None:
        self._db.execute(
            "UPDATE findings SET incident_id = ? WHERE finding_id = ?", (incident_id, finding_id)
        )

    def merge(self, survivor: str, merged: Sequence[str]) -> None:
        for incident_id in merged:
            self._db.execute(
                "UPDATE findings SET incident_id = ? WHERE incident_id = ?", (survivor, incident_id)
            )
            self._db.execute(
                "UPDATE incident_aliases SET incident_id = ? WHERE incident_id = ?",
                (survivor, incident_id),
            )
            self._db.execute(
                "INSERT INTO incident_aliases (alias_id, incident_id) VALUES (?, ?)",
                (incident_id, survivor),
            )
            self._db.execute(
                "UPDATE analyses SET incident_id = ? WHERE incident_id = ?", (survivor, incident_id)
            )
            self._db.execute("DELETE FROM incidents WHERE incident_id = ?", (incident_id,))

    def incident_stats(self, incident_id: str) -> IncidentStats:
        severities = self._db.execute(
            "SELECT DISTINCT severity FROM findings WHERE incident_id = ?", (incident_id,)
        ).fetchall()
        first, last, count = self._db.execute(
            "SELECT MIN(first_seen_us), MAX(last_seen_us), COUNT(*) FROM findings "
            "WHERE incident_id = ?",
            (incident_id,),
        ).fetchone()
        return IncidentStats(
            severities=frozenset(Severity(severity) for (severity,) in severities),
            first_seen_us=first or 0,
            last_seen_us=last or 0,
            finding_count=count,
        )

    def incident_findings(self, incident_id: str, limit: int) -> list[MemberFinding]:
        rows = self._db.execute(
            "SELECT finding_id, rule_id, title, severity, device_id, first_seen_us, last_seen_us "
            "FROM findings WHERE incident_id = ? ORDER BY first_seen_us, finding_id LIMIT ?",
            (incident_id, limit),
        ).fetchall()
        members: list[MemberFinding] = []
        for finding_id, rule_id, title, severity, device_id, first, last in rows:
            event = self._db.execute(
                "SELECT e.event_id, e.device_id, e.kind, e.name, e.severity, e.occurred_at_us "
                "FROM rule_matches AS m JOIN events AS e ON e.event_id = m.event_id "
                "WHERE m.finding_id = ? "
                "ORDER BY m.occurred_at_us, m.event_id LIMIT 1",
                (finding_id,),
            ).fetchone()
            members.append(
                MemberFinding(
                    finding_id=finding_id,
                    rule_id=rule_id,
                    title=title,
                    severity=Severity(severity),
                    device_id=device_id,
                    first_seen_us=first,
                    last_seen_us=last,
                    first_event=None if event is None else _snapshot(event),
                )
            )
        return members

    def incident_traces(self, incident_id: str, limit: int) -> list[str]:
        return _incident_traces(self._db, incident_id, limit)

    def first_failure(self, trace_id: str, start_us: int, end_us: int) -> EventSnapshot | None:
        row = self._db.execute(
            "SELECT e.event_id, e.device_id, e.kind, e.name, e.severity, e.occurred_at_us "
            "FROM events AS e WHERE e.trace_id = ? "
            "AND e.occurred_at_us BETWEEN ? AND ? AND e.severity IN (?, ?, ?) "
            "ORDER BY e.occurred_at_us, e.event_id LIMIT 1",
            (trace_id, start_us, end_us, *_FAILURES),
        ).fetchone()
        return None if row is None else _snapshot(row)

    def trace_evidence(self, incident_id: str, trace_id: str) -> list[tuple[str, EventSnapshot]]:
        rows = self._db.execute(
            "SELECT m.finding_id, e.event_id, e.device_id, e.kind, e.name, e.severity, "
            "e.occurred_at_us FROM events AS e "
            "JOIN rule_matches AS m ON m.event_id = e.event_id "
            "JOIN findings AS f ON f.finding_id = m.finding_id "
            "WHERE e.trace_id = ? AND f.incident_id = ? "
            "ORDER BY e.occurred_at_us, e.event_id",
            (trace_id, incident_id),
        ).fetchall()
        earliest: dict[str, EventSnapshot] = {}
        for finding_id, *snapshot in rows:
            if finding_id not in earliest:
                earliest[finding_id] = _snapshot(snapshot)
        return list(earliest.items())

    def save_incident(
        self, incident_id: str, record: IncidentRecord, hypotheses: Sequence[str], now: datetime
    ) -> None:
        self._db.execute(
            "UPDATE incidents SET severity = ?, first_seen_us = ?, last_seen_us = ?, "
            "finding_count = ?, updated_at = ? WHERE incident_id = ?",
            (
                record.severity.value,
                record.first_seen_us,
                record.last_seen_us,
                record.finding_count,
                _timestamp(now),
                incident_id,
            ),
        )
        self._db.execute("DELETE FROM hypotheses WHERE incident_id = ?", (incident_id,))
        self._db.executemany(
            "INSERT INTO hypotheses (incident_id, rank, document) VALUES (?, ?, ?)",
            [(incident_id, rank, document) for rank, document in enumerate(hypotheses, start=1)],
        )

    def mark_correlated(self, seqs: Sequence[int]) -> None:
        self._db.executemany(
            "DELETE FROM correlation_queue WHERE seq = ?", [(seq,) for seq in seqs]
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


def _incident_traces(db: sqlite3.Connection, incident_id: str, limit: int) -> list[str]:
    rows = db.execute(
        "SELECT DISTINCT r.value FROM finding_references AS r "
        "JOIN findings AS f ON f.finding_id = r.finding_id "
        "WHERE f.incident_id = ? AND r.kind = ? ORDER BY r.value LIMIT ?",
        (incident_id, ReferenceKind.TRACE.value, limit),
    ).fetchall()
    return [trace_id for (trace_id,) in rows]


def _finding(row: tuple[str, str, str, str, str, int, int, int, str, str, str]) -> Finding:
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
        created_at=datetime.fromisoformat(created_at),
        updated_at=datetime.fromisoformat(updated_at),
        kind=FindingKind(kind),
    )


def _device(row: tuple[str, str, str | None, str | None]) -> Device:
    device_id, created_at, rotated_at, revoked_at = row
    return Device(
        device_id=device_id,
        created_at=datetime.fromisoformat(created_at),
        token_rotated_at=_optional_datetime(rotated_at),
        revoked_at=_optional_datetime(revoked_at),
    )


def _operator(row: tuple[str, str, str | None, str | None, str]) -> Operator:
    name, created_at, rotated_at, revoked_at, role = row
    return Operator(
        name=name,
        created_at=datetime.fromisoformat(created_at),
        token_rotated_at=_optional_datetime(rotated_at),
        revoked_at=_optional_datetime(revoked_at),
        role=Role(role),
    )


def _audit_entry(row: Sequence[Any]) -> AuditEntry:
    sequence, occurred_at, actor_kind, actor, action, outcome, target_kind, target, details = row
    return AuditEntry(
        sequence=sequence,
        occurred_at=datetime.fromisoformat(occurred_at),
        actor_kind=actor_kind,
        actor=actor,
        action=action,
        outcome=outcome,
        target_kind=target_kind,
        target=target,
        details=parse_audit_details(details),
    )
