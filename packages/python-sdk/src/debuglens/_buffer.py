"""Where an :class:`EventSender` keeps events until they are delivered (ADR-017).

:class:`MemoryBuffer` keeps them in memory, the default; :class:`FileBuffer`
keeps them in a SQLite file, so that they survive restarts of the process.
Both hold a bounded backlog and drop the oldest waiting events when a new one
exceeds a limit. ``sqlite3`` is imported only when a :class:`FileBuffer` is
created, so importing the SDK never needs it.
"""

import contextlib
import itertools
import logging
import os
import threading
from collections import deque
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, Protocol, TypeAlias

from debuglens._batch import BATCH_ENVELOPE_BYTES, MAX_BATCH_BYTES
from debuglens._errors import EventValidationError
from debuglens._events import Event
from debuglens._limits import MAX_EVENT_BYTES

if TYPE_CHECKING:
    import sqlite3

logger = logging.getLogger("debuglens.buffer")

SyncMode: TypeAlias = Literal["full", "normal"]
"""How a :class:`FileBuffer` writes: synced to disk (``"full"``) or not (``"normal"``)."""

DEFAULT_MEMORY_EVENTS: Final = 10_000
"""Events a :class:`MemoryBuffer` keeps waiting by default."""

DEFAULT_FILE_EVENTS: Final = 50_000
"""Events a :class:`FileBuffer` keeps waiting by default."""

DEFAULT_FILE_BYTES: Final = 16 * 1024 * 1024
"""Bytes of event documents a :class:`FileBuffer` keeps waiting by default."""

APPLICATION_ID: Final = 0x444C4246
"""SQLite application id of DebugLens buffer files ("DLBF")."""

FILE_FORMAT_VERSION: Final = 1
"""Version of the buffer file's schema, kept in SQLite's ``user_version``."""

_LOCK_TIMEOUT_SECONDS: Final = 1.0
_TRIM_CHUNK: Final = 512
_CREATE_TABLE: Final = """
    CREATE TABLE events (
        seq      INTEGER PRIMARY KEY AUTOINCREMENT,
        document TEXT NOT NULL,
        size     INTEGER NOT NULL
    )
"""


class FileBufferError(Exception):
    """A :class:`FileBuffer` cannot use its file; the message says why."""


_CAUSES: Final = (
    ("SQLITE_FULL", "the disk is full"),
    ("SQLITE_READONLY", "the file or its directory is read-only"),
    ("SQLITE_IOERR", "the disk reported an input/output error"),
    ("SQLITE_CORRUPT", "the file is damaged"),
    ("SQLITE_NOTADB", "the file is not a database"),
    ("SQLITE_BUSY", "another process is using the file"),
    ("SQLITE_LOCKED", "another process is using the file"),
    ("SQLITE_CANTOPEN", "the file cannot be opened"),
    ("SQLITE_PERM", "access to the file is denied"),
)


def describe_storage_error(error: BaseException) -> str:
    """A storage failure in plain words, followed by SQLite's own message.

    Uses the SQLite error name (Python 3.11 and later report it), so that
    a full disk, a read-only or damaged file, or a file held by another
    process are named as such.
    """
    name = getattr(error, "sqlite_errorname", "") or ""
    for prefix, cause in _CAUSES:
        if name.startswith(prefix):
            return f"{cause} ({error})"
    if "closed database" in str(error):
        return f"the buffer is closed ({error})"
    return str(error)


@dataclass(frozen=True, slots=True)
class BufferedEvent:
    """A waiting event, as a buffer hands it to the sender."""

    event: Event
    size: int
    """Size of the event's JSON document in bytes (UTF-8)."""
    key: int = 0
    """The buffer's own reference to the event (a :class:`FileBuffer`'s row)."""


class EventBuffer(Protocol):
    """Where an :class:`EventSender` keeps events until they are delivered.

    The sender takes the oldest events in batches and then either marks them
    done (delivered, or refused for good) or gives them back to be retried.
    A batch that has been taken does not count toward the limits until it is
    given back.
    """

    @property
    def buffered(self) -> int:
        """Events waiting for delivery, not counting a batch being sent."""
        ...

    @property
    def dropped(self) -> int:
        """Events dropped to keep within the limits, or because they could not be kept."""
        ...

    def append(self, event: Event, size: int) -> None:
        """Keep ``event`` (whose document has ``size`` bytes) for delivery; never raises."""
        ...

    def take(self, max_events: int) -> list[BufferedEvent]:
        """The oldest waiting events that fit into one batch, now being sent."""
        ...

    def done(self, batch: Sequence[BufferedEvent]) -> None:
        """Forget a taken batch: it was delivered, or refused for good."""
        ...

    def give_back(self, batch: Sequence[BufferedEvent]) -> None:
        """Return a taken batch, to be sent again first."""
        ...

    def close(self) -> None:
        """Release the buffer's resources; waiting events stay where they are kept."""
        ...


def batch_length(sizes: Sequence[int]) -> int:
    """How many of the leading event sizes fit into one batch (at least one, if any)."""
    total = BATCH_ENVELOPE_BYTES
    for count, size in enumerate(sizes):
        total += size + 1  # one byte for the separating comma
        if count and total > MAX_BATCH_BYTES:
            return count
    return len(sizes)


class MemoryBuffer:
    """Keeps waiting events in memory, the default: they do not survive a restart.

    Holds at most ``max_events`` events (not counting a batch being sent);
    when a new event exceeds that, the oldest is dropped and counted.
    """

    def __init__(self, max_events: int = DEFAULT_MEMORY_EVENTS) -> None:
        """Create an empty buffer.

        Raises:
            ValueError: If ``max_events`` is less than 1.
        """
        if max_events < 1:
            raise ValueError("max_events must be at least 1")
        self._max_events = max_events
        self._entries: deque[BufferedEvent] = deque()
        self._lock = threading.Lock()
        self._dropped = 0

    @property
    def buffered(self) -> int:
        """Events waiting for delivery, not counting a batch being sent."""
        with self._lock:
            return len(self._entries)

    @property
    def dropped(self) -> int:
        """Events dropped because the buffer was full."""
        with self._lock:
            return self._dropped

    def append(self, event: Event, size: int) -> None:
        """Keep ``event`` for delivery, dropping the oldest if the buffer is full."""
        with self._lock:
            self._entries.append(BufferedEvent(event, size))
            self._trim()

    def take(self, max_events: int) -> list[BufferedEvent]:
        """Remove and return the oldest events that fit into one batch."""
        with self._lock:
            sizes = [entry.size for entry in itertools.islice(self._entries, max_events)]
            return [self._entries.popleft() for _ in range(batch_length(sizes))]

    def done(self, batch: Sequence[BufferedEvent]) -> None:
        """Nothing to do: taken events have already left the buffer."""

    def give_back(self, batch: Sequence[BufferedEvent]) -> None:
        """Put a taken batch back in front, dropping the oldest events if the buffer is full."""
        with self._lock:
            self._entries.extendleft(reversed(batch))
            self._trim()

    def close(self) -> None:
        """Nothing to release; the events are lost with the process."""

    def _trim(self) -> None:
        while len(self._entries) > self._max_events:
            self._entries.popleft()
            self._dropped += 1


class FileBuffer:
    """Keeps waiting events in a SQLite file, so that they survive restarts (ADR-017).

    Events are stored as the sender submits them, after redaction, and
    deleted once they are delivered or refused for good. After a restart, the
    waiting events are sent first, oldest first, with their original event
    ids; a batch that reached the API just before a crash is sent again, and
    the API stores it once.

    One process at a time can use a file. The backlog is bounded by
    ``max_events`` and ``max_bytes`` (the total size of the waiting events'
    documents, not counting a batch being sent): the oldest waiting events
    make room for new ones and are counted in :attr:`dropped`. The file itself
    is larger than its documents and does not shrink after delivery.
    """

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        max_events: int = DEFAULT_FILE_EVENTS,
        max_bytes: int = DEFAULT_FILE_BYTES,
        sync: SyncMode = "full",
    ) -> None:
        """Open the buffer file, creating it and its directory if they are missing.

        Args:
            path: The file. On POSIX systems a new file is readable by its
                owner only, and a new directory accessible by its owner only.
            max_events: The most events kept waiting.
            max_bytes: The most bytes of event documents kept waiting; at
                least :data:`MAX_EVENT_BYTES`, so that every event fits.
            sync: ``"full"`` (the default): each event is synced to disk
                before ``submit()`` returns, so even a power cut loses no
                submitted event. ``"normal"``: faster; a power cut or an
                operating system crash can lose the most recent events, an
                application crash cannot.

        Raises:
            ValueError: If a limit or ``sync`` is invalid.
            FileBufferError: If the file cannot be used: Python has no
                ``sqlite3`` module, the file cannot be created or opened, it is
                not a DebugLens buffer file, a newer SDK wrote it, or another
                process is using it. The file is left unchanged.
        """
        if max_events < 1:
            raise ValueError("max_events must be at least 1")
        if max_bytes < MAX_EVENT_BYTES:
            raise ValueError(
                f"max_bytes must be at least {MAX_EVENT_BYTES}, the size of the largest event"
            )
        if sync not in ("full", "normal"):
            raise ValueError('sync must be "full" or "normal"')
        try:
            import sqlite3  # noqa: PLC0415 (only when a file buffer is used; ADR-017)
        except ImportError:
            raise FileBufferError(
                "this Python has no sqlite3 module, so events cannot be kept in a file; "
                "use the in-memory buffer"
            ) from None
        self._path = Path(path)
        self._max_events = max_events
        self._max_bytes = max_bytes
        self._error: type[sqlite3.Error] = sqlite3.Error
        self._lock = threading.Lock()
        self._dropped = 0
        self._taken_after = 0  # rows up to this sequence number are being sent
        self._before_take = 0
        self._closed = False
        self._connection = _open(self._path, sync)
        try:
            totals: tuple[int, int] = self._connection.execute(
                "SELECT COUNT(*), COALESCE(SUM(size), 0) FROM events"
            ).fetchone()
            self._count, self._bytes = totals
            if self._count:
                logger.info(
                    "%d events from an earlier run wait in the buffer file for delivery",
                    self._count,
                )
            with self._transaction() as db:
                self._count, self._bytes, dropped = self._trimmed(db, self._count, self._bytes)
        except sqlite3.Error as error:
            self._connection.close()
            raise FileBufferError(
                f"cannot read the buffer file {self._path}: {describe_storage_error(error)}"
            ) from error
        self._dropped += dropped

    @property
    def path(self) -> Path:
        """The buffer file."""
        return self._path

    @property
    def buffered(self) -> int:
        """Events waiting for delivery, not counting a batch being sent."""
        with self._lock:
            return self._count

    @property
    def dropped(self) -> int:
        """Events dropped since the file was opened.

        These are the oldest waiting events when a limit was exceeded, events
        that could not be written, and stored events that could not be read
        back.
        """
        with self._lock:
            return self._dropped

    def append(self, event: Event, size: int) -> None:
        """Write ``event`` to the file, dropping the oldest waiting events if needed.

        Never raises: an event that cannot be written is dropped, counted, and
        logged.
        """
        document = event.to_json()
        with self._lock:
            try:
                with self._transaction() as db:
                    db.execute(
                        "INSERT INTO events (document, size) VALUES (?, ?)", (document, size)
                    )
                    count, total, dropped = self._trimmed(db, self._count + 1, self._bytes + size)
            except self._error as error:
                self._dropped += 1
                logger.warning(
                    "an event could not be written to the buffer file and was dropped: %s",
                    describe_storage_error(error),
                )
                return
            self._count, self._bytes = count, total
            self._dropped += dropped

    def take(self, max_events: int) -> list[BufferedEvent]:
        """The oldest waiting events that fit into one batch; they now count as being sent.

        Stored documents that no longer read as valid events are deleted,
        counted as dropped, and logged.

        Raises:
            FileBufferError: If the file cannot be read.
        """
        with self._lock:
            before = self._taken_after
            while True:
                try:
                    rows: list[tuple[int, str, int]] = self._connection.execute(
                        "SELECT seq, document, size FROM events WHERE seq > ? ORDER BY seq LIMIT ?",
                        (self._taken_after, max_events),
                    ).fetchall()
                except self._error as error:
                    raise FileBufferError(
                        f"cannot read the buffer file {self._path}: {describe_storage_error(error)}"
                    ) from error
                if not rows:
                    return []
                rows = rows[: batch_length([size for _, _, size in rows])]
                batch: list[BufferedEvent] = []
                unreadable: list[tuple[int, int]] = []
                for seq, document, size in rows:
                    try:
                        batch.append(BufferedEvent(Event.from_json(document), size, seq))
                    except (EventValidationError, ValueError):
                        unreadable.append((seq, size))
                self._taken_after = rows[-1][0]
                self._count -= len(rows)
                self._bytes -= sum(size for _, _, size in rows)
                if unreadable:
                    self._forget(unreadable)
                if batch:
                    self._before_take = before
                    return batch

    def done(self, batch: Sequence[BufferedEvent]) -> None:
        """Delete a taken batch from the file: it was delivered, or refused for good.

        If the file cannot be changed, the batch stays in it and is sent again
        after a restart; the API stores it once.
        """
        if not batch:
            return
        with self._lock:
            try:
                with self._transaction() as db:
                    db.execute(
                        "DELETE FROM events WHERE seq BETWEEN ? AND ?",
                        (batch[0].key, batch[-1].key),
                    )
            except self._error as error:
                logger.warning(
                    "delivered events could not be deleted from the buffer file; they will be "
                    "sent again after a restart: %s",
                    describe_storage_error(error),
                )

    def give_back(self, batch: Sequence[BufferedEvent]) -> None:
        """Make a taken batch wait again, in front of the other waiting events.

        If the backlog is now larger than the limits, the oldest events are
        dropped.
        """
        if not batch:
            return
        with self._lock:
            self._taken_after = self._before_take
            count = self._count + len(batch)
            total = self._bytes + sum(entry.size for entry in batch)
            dropped = 0
            try:
                with self._transaction() as db:
                    count, total, dropped = self._trimmed(db, count, total)
            except self._error as error:
                logger.warning(
                    "the buffer file could not be trimmed to its limits: %s",
                    describe_storage_error(error),
                )
            self._count, self._bytes = count, total
            self._dropped += dropped

    def close(self) -> None:
        """Close the file. Waiting events stay in it for the next run."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._connection.close()
            except self._error as error:
                logger.warning(
                    "the buffer file could not be closed cleanly: %s", describe_storage_error(error)
                )

    @contextmanager
    def _transaction(self) -> Iterator["sqlite3.Connection"]:
        db = self._connection
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise

    def _trimmed(self, db: "sqlite3.Connection", count: int, total: int) -> tuple[int, int, int]:
        """Delete the oldest waiting events until the backlog fits the limits.

        Returns:
            The new number and size of the waiting events, and how many were deleted.
        """
        dropped = 0
        last: int | None = None
        while count > self._max_events or total > self._max_bytes:
            after = self._taken_after if last is None else last
            rows: list[tuple[int, int]] = db.execute(
                "SELECT seq, size FROM events WHERE seq > ? ORDER BY seq LIMIT ?",
                (after, _TRIM_CHUNK),
            ).fetchall()
            if not rows:
                break
            for seq, size in rows:
                if count <= self._max_events and total <= self._max_bytes:
                    break
                count -= 1
                total -= size
                dropped += 1
                last = seq
        if last is not None:
            db.execute("DELETE FROM events WHERE seq > ? AND seq <= ?", (self._taken_after, last))
        return count, total, dropped

    def _forget(self, unreadable: Sequence[tuple[int, int]]) -> None:
        """Delete stored documents that are not valid events (lock held)."""
        self._dropped += len(unreadable)
        logger.warning("%d stored events could not be read back and were dropped", len(unreadable))
        try:
            with self._transaction() as db:
                db.executemany(
                    "DELETE FROM events WHERE seq = ?", [(seq,) for seq, _ in unreadable]
                )
        except self._error as error:
            logger.warning(
                "unreadable events could not be deleted from the buffer file: %s",
                describe_storage_error(error),
            )


def _open(path: Path, sync: SyncMode) -> "sqlite3.Connection":
    """Open and check a buffer file, creating it if missing; hold it for this process."""
    import sqlite3  # noqa: PLC0415 (only when a file buffer is used; ADR-017)

    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # An existing file is checked below and left unchanged if refused.
        with contextlib.suppress(FileExistsError):
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        connection: sqlite3.Connection = sqlite3.connect(
            path,
            isolation_level=None,  # transactions are managed explicitly
            check_same_thread=False,  # access is serialized by the buffer's lock
            timeout=_LOCK_TIMEOUT_SECONDS,
        )
    except OSError as error:
        raise FileBufferError(f"cannot open the buffer file {path}: {error}") from error
    except sqlite3.Error as error:
        raise FileBufferError(
            f"cannot open the buffer file {path}: {describe_storage_error(error)}"
        ) from error
    try:
        # Exclusive locking: this process holds the file until it closes it,
        # and the write-ahead log needs no shared-memory file.
        connection.execute("PRAGMA locking_mode = EXCLUSIVE")
        _prepare(connection, path)
        connection.execute("PRAGMA journal_mode = WAL")
        if sync == "full":
            connection.execute("PRAGMA synchronous = FULL")
        else:
            connection.execute("PRAGMA synchronous = NORMAL")
    except sqlite3.Error as error:
        connection.close()
        name = getattr(error, "sqlite_errorname", "") or ""
        if name.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")) or "locked" in str(error):
            raise FileBufferError(
                f"the buffer file {path} is in use by another process: use one FileBuffer per file"
            ) from error
        if name.startswith("SQLITE_CORRUPT"):
            raise FileBufferError(_damaged(path, str(error))) from error
        if name.startswith("SQLITE_NOTADB"):
            raise FileBufferError(f"{path} is not a DebugLens buffer file: {error}") from error
        raise FileBufferError(
            f"cannot use the buffer file {path}: {describe_storage_error(error)}"
        ) from error
    except BaseException:
        connection.close()
        raise
    return connection


def _prepare(connection: "sqlite3.Connection", path: Path) -> None:
    """Check the file's schema, or create it in a new file; refuse anything else."""
    connection.execute("BEGIN EXCLUSIVE")
    try:
        if _is_empty(connection):
            connection.execute(_CREATE_TABLE)
            connection.execute(f"PRAGMA application_id = {APPLICATION_ID:d}")
            connection.execute(f"PRAGMA user_version = {FILE_FORMAT_VERSION:d}")
        else:
            _check_schema(connection, path)
            _check_integrity(connection, path)
        connection.execute("COMMIT")
    except BaseException:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise


def _is_empty(connection: "sqlite3.Connection") -> bool:
    """Whether the database is new: no application id, no version, no objects."""
    (application_id,) = connection.execute("PRAGMA application_id").fetchone()
    (version,) = connection.execute("PRAGMA user_version").fetchone()
    (objects,) = connection.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
    return bool(application_id == 0 and version == 0 and objects == 0)


def _check_schema(connection: "sqlite3.Connection", path: Path) -> None:
    """Refuse a file that is not a DebugLens buffer file this SDK can read."""
    (application_id,) = connection.execute("PRAGMA application_id").fetchone()
    (version,) = connection.execute("PRAGMA user_version").fetchone()
    if application_id != APPLICATION_ID:
        raise FileBufferError(
            f"{path} is not a DebugLens buffer file; choose another path, so that it stays "
            "unchanged"
        )
    if version > FILE_FORMAT_VERSION:
        raise FileBufferError(
            f"the buffer file {path} was written by a newer version of the DebugLens SDK "
            f"(format {version}; this version reads format {FILE_FORMAT_VERSION})"
        )


def _check_integrity(connection: "sqlite3.Connection", path: Path) -> None:
    """Refuse a damaged buffer file, leaving it unchanged for inspection."""
    (result,) = connection.execute("PRAGMA quick_check(1)").fetchone()
    if result != "ok":
        raise FileBufferError(_damaged(path, str(result)))


def _damaged(path: Path, detail: str) -> str:
    return (
        f"the buffer file {path} is damaged ({detail}); it was left unchanged: move it aside "
        "(or delete it) to start a new buffer, and keep it if its events are needed"
    )
