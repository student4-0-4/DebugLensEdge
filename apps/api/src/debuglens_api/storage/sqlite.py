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
from typing import Final, Self

from debuglens import Event, EventKind, Severity
from debuglens_api.storage.base import (
    Device,
    DeviceExistsError,
    DeviceSummary,
    EventPage,
    EventPosition,
    EventQuery,
    Operator,
    OperatorExistsError,
    StoredEvent,
    StoreError,
    StoreOutcome,
    UnknownDeviceError,
    UnknownOperatorError,
    microseconds_since_epoch,
)

_BUSY_TIMEOUT_SECONDS: Final = 5.0
_DELETE_CHUNK: Final = 5_000
_ALL_SEVERITIES: Final = tuple(Severity)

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


def _timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _optional_datetime(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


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

    def add_device(self, device_id: str, token_hash: str, now: datetime) -> None:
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

    def replace_token(self, device_id: str, token_hash: str, now: datetime) -> None:
        """Store a new token hash and re-enable the device. Raises :class:`UnknownDeviceError`."""
        with self._transaction() as db:
            cursor = db.execute(
                "UPDATE devices SET token_hash = ?, token_rotated_at = ?, revoked_at = NULL "
                "WHERE device_id = ?",
                (token_hash, _timestamp(now), device_id),
            )
            if cursor.rowcount == 0:
                raise UnknownDeviceError(device_id)

    def revoke_device(self, device_id: str, now: datetime) -> None:
        """Disable a device's token; its events are kept. Raises :class:`UnknownDeviceError`."""
        with self._transaction() as db:
            cursor = db.execute(
                "UPDATE devices SET revoked_at = COALESCE(revoked_at, ?) WHERE device_id = ?",
                (_timestamp(now), device_id),
            )
            if cursor.rowcount == 0:
                raise UnknownDeviceError(device_id)

    def delete_device(self, device_id: str) -> int:
        """Delete a device and its events in one transaction; return the event count.

        Raises :class:`UnknownDeviceError`.
        """
        with self._transaction() as db:
            exists = db.execute(
                "SELECT 1 FROM devices WHERE device_id = ?", (device_id,)
            ).fetchone()
            if exists is None:
                raise UnknownDeviceError(device_id)
            deleted: int = db.execute(
                "DELETE FROM events WHERE device_id = ?", (device_id,)
            ).rowcount
            db.execute("DELETE FROM devices WHERE device_id = ?", (device_id,))
        return deleted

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

    def add_operator(self, name: str, token_hash: str, now: datetime) -> None:
        """Register an operator. Raises :class:`OperatorExistsError`."""
        with self._transaction() as db:
            exists = db.execute("SELECT 1 FROM operators WHERE name = ?", (name,)).fetchone()
            if exists is not None:
                raise OperatorExistsError(name)
            db.execute(
                "INSERT INTO operators (name, token_hash, created_at) VALUES (?, ?, ?)",
                (name, token_hash, _timestamp(now)),
            )

    def replace_operator_token(self, name: str, token_hash: str, now: datetime) -> None:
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

    def revoke_operator(self, name: str, now: datetime) -> None:
        """Disable an operator's token. Raises :class:`UnknownOperatorError`."""
        with self._transaction() as db:
            cursor = db.execute(
                "UPDATE operators SET revoked_at = COALESCE(revoked_at, ?) WHERE name = ?",
                (_timestamp(now), name),
            )
            if cursor.rowcount == 0:
                raise UnknownOperatorError(name)

    def list_operators(self) -> list[Operator]:
        """All registered operators, ordered by name."""
        with self._locked() as db:
            rows = db.execute(
                "SELECT name, created_at, token_rotated_at, revoked_at FROM operators ORDER BY name"
            ).fetchall()
        return [_operator(row) for row in rows]

    def find_active_operator(self, token_hash: str) -> Operator | None:
        """The active operator holding the token with this hash, if any."""
        with self._locked() as db:
            row = db.execute(
                "SELECT name, created_at, token_rotated_at, revoked_at FROM operators "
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
                    "occurred_at_us, received_at, document) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (event_id) DO NOTHING",
                    (
                        event_id,
                        device_id,
                        event.kind.value,
                        event.name,
                        event.severity.value,
                        microseconds_since_epoch(event.occurred_at),
                        received,
                        document,
                    ),
                )
                if cursor.rowcount == 1:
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

        Deletes in small transactions, so that ingestion waits only briefly.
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
                return total


def _device(row: tuple[str, str, str | None, str | None]) -> Device:
    device_id, created_at, rotated_at, revoked_at = row
    return Device(
        device_id=device_id,
        created_at=datetime.fromisoformat(created_at),
        token_rotated_at=_optional_datetime(rotated_at),
        revoked_at=_optional_datetime(revoked_at),
    )


def _operator(row: tuple[str, str, str | None, str | None]) -> Operator:
    name, created_at, rotated_at, revoked_at = row
    return Operator(
        name=name,
        created_at=datetime.fromisoformat(created_at),
        token_rotated_at=_optional_datetime(rotated_at),
        revoked_at=_optional_datetime(revoked_at),
    )
