"""SQLite storage adapter (standard library ``sqlite3``).

One database file holds registered devices and accepted events. The file and
its directory are created on first use; on POSIX systems a new directory is
accessible only by its owner and a new database file is readable only by its
owner. The schema is versioned with ``PRAGMA user_version`` and migrated
forward automatically; a database written by a newer version is refused.
"""

import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, Self

from debuglens import Event
from debuglens_api.storage.base import (
    Device,
    DeviceExistsError,
    StoreError,
    StoreOutcome,
    UnknownDeviceError,
)

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_BUSY_TIMEOUT_SECONDS: Final = 5.0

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
)

SCHEMA_VERSION: Final = len(_MIGRATIONS)
"""Schema version written by this version of the service."""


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
    """Device and event storage in a single SQLite database.

    Safe to share between threads: every operation holds an internal lock.
    Acknowledged writes are durable (``synchronous=FULL``); the WAL journal
    lets the device commands run while the server is running. Database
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

    def list_devices(self) -> list[Device]:
        """All registered devices, ordered by id."""
        with self._locked() as db:
            rows = db.execute(
                "SELECT device_id, created_at, token_rotated_at, revoked_at "
                "FROM devices ORDER BY device_id"
            ).fetchall()
        return [_device(row) for row in rows]

    def find_active_device(self, token_hash: str) -> Device | None:
        """The active device holding the token with this hash, if any."""
        with self._locked() as db:
            row = db.execute(
                "SELECT device_id, created_at, token_rotated_at, revoked_at FROM devices "
                "WHERE token_hash = ? AND revoked_at IS NULL",
                (token_hash,),
            ).fetchone()
        return None if row is None else _device(row)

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
                        (event.occurred_at - _EPOCH) // timedelta(microseconds=1),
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


def _device(row: tuple[str, str, str | None, str | None]) -> Device:
    device_id, created_at, rotated_at, revoked_at = row
    return Device(
        device_id=device_id,
        created_at=datetime.fromisoformat(created_at),
        token_rotated_at=_optional_datetime(rotated_at),
        revoked_at=_optional_datetime(revoked_at),
    )
