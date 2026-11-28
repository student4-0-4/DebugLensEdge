"""Event buffers: in memory, and in a file that survives restarts (ADR-017)."""

import json
import logging
import socket
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from debuglens import (
    MAX_BATCH_BYTES,
    MAX_EVENT_BYTES,
    DeliveryError,
    DeliveryErrorKind,
    DeliveryResult,
    DeliveryStatus,
    Event,
    EventSender,
    FileBuffer,
    FileBufferError,
    HttpTransport,
    LogPayload,
    MemoryBuffer,
    Source,
    TelemetryPayload,
)
from debuglens._buffer import APPLICATION_ID, FILE_FORMAT_VERSION, describe_storage_error

SOURCE = Source(device_id="node-1")


def reading(value: float = 1.0, **attributes: str) -> Event:
    return Event(
        name="sensor.temperature",
        source=SOURCE,
        payload=TelemetryPayload(metric="temperature", value=value),
        attributes=attributes,
    )


def size_of(event: Event) -> int:
    return len(event.to_json().encode("utf-8"))


def ids(events: Sequence[Event]) -> list[str]:
    return [str(event.event_id) for event in events]


@dataclass
class Recorder:
    """A transport that records batches; each call pops the next outcome (default: stored)."""

    outcomes: list[DeliveryError | DeliveryStatus] = field(default_factory=list)
    batches: list[list[Event]] = field(default_factory=list)

    def send(self, events: Sequence[Event], /) -> list[DeliveryResult]:
        self.batches.append(list(events))
        outcome = self.outcomes.pop(0) if self.outcomes else DeliveryStatus.STORED
        if isinstance(outcome, DeliveryError):
            raise outcome
        return [DeliveryResult(event.event_id, outcome) for event in events]

    @property
    def sent(self) -> list[Event]:
        return [event for batch in self.batches for event in batch]


def down() -> DeliveryError:
    return DeliveryError("API down", kind=DeliveryErrorKind.UNAVAILABLE)


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "spool" / "events.sqlite3"


# -- surviving restarts --------------------------------------------------------


def test_waiting_events_survive_a_restart_and_are_sent_in_order(path: Path) -> None:
    offline = Recorder(outcomes=[down(), down()])
    first = EventSender(offline, buffer=FileBuffer(path))
    events = [reading(index) for index in range(5)]
    for event in events:
        first.submit(event)
    assert first.flush().remaining == 5
    assert first.close().error is not None  # still down: the events stay in the file

    online = Recorder()
    second = EventSender(online, buffer=FileBuffer(path))
    assert second.buffered == 5
    report = second.close()

    assert (report.delivered, report.remaining) == (5, 0)
    assert ids(online.sent) == ids(events)
    assert online.sent == events


def test_delivered_events_leave_the_file(path: Path) -> None:
    transport = Recorder()
    sender = EventSender(transport, buffer=FileBuffer(path))
    for index in range(3):
        sender.submit(reading(index))

    assert sender.close().delivered == 3

    reopened = FileBuffer(path)
    try:
        assert reopened.buffered == 0
        assert reopened.take(100) == []
    finally:
        reopened.close()


def test_a_batch_in_flight_at_a_crash_is_sent_again(path: Path) -> None:
    buffer = FileBuffer(path)
    events = [reading(index) for index in range(3)]
    for event in events:
        buffer.append(event, size_of(event))

    taken = buffer.take(100)
    assert [entry.event for entry in taken] == events
    buffer.close()  # the process dies before the batch is marked done

    reopened = FileBuffer(path)
    try:
        assert [entry.event for entry in reopened.take(100)] == events
    finally:
        reopened.close()


_CRASHING_PRODUCER = """
import json
import os
import sys

from debuglens import DeliveryError, DeliveryErrorKind, Event, EventSender, FileBuffer
from debuglens import Source, TelemetryPayload


class Offline:
    def send(self, events, /):
        raise DeliveryError("API down", kind=DeliveryErrorKind.UNAVAILABLE)


sender = EventSender(Offline(), buffer=FileBuffer(sys.argv[1]))
events = [
    Event(
        name="sensor.temperature",
        source=Source(device_id="node-1"),
        payload=TelemetryPayload(metric="temperature", value=float(index)),
    )
    for index in range(4)
]
for event in events:
    sender.submit(event)
sender.flush()
print(json.dumps([str(event.event_id) for event in events]), flush=True)
os._exit(3)  # crash: no close(), no clean shutdown
"""


def test_a_crashed_process_leaves_its_events_for_the_next_run(path: Path) -> None:
    crashed = subprocess.run(
        [sys.executable, "-I", "-c", _CRASHING_PRODUCER, str(path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert crashed.returncode == 3, crashed.stderr
    submitted: list[str] = json.loads(crashed.stdout)

    transport = Recorder()
    report = EventSender(transport, buffer=FileBuffer(path)).close()

    assert report.delivered == 4
    assert ids(transport.sent) == submitted


# -- limits ------------------------------------------------------------------


def test_the_oldest_events_make_room(path: Path) -> None:
    transport = Recorder()
    sender = EventSender(transport, buffer=FileBuffer(path, max_events=3))
    events = [reading(index) for index in range(5)]
    for event in events:
        sender.submit(event)

    assert (sender.buffered, sender.dropped) == (3, 2)
    sender.close()
    assert transport.sent == events[2:]


def test_the_backlog_is_bounded_by_the_size_of_its_documents(path: Path) -> None:
    big = {f"part_{index:02}": "x" * 1000 for index in range(30)}
    events = [reading(index, **big) for index in range(5)]
    sizes = [size_of(event) for event in events]
    buffer = FileBuffer(path, max_bytes=MAX_EVENT_BYTES)
    for event, size in zip(events, sizes, strict=True):
        buffer.append(event, size)

    kept = MAX_EVENT_BYTES // sizes[0]
    assert buffer.buffered == kept
    assert buffer.dropped == len(events) - kept
    assert [entry.event for entry in buffer.take(100)] == events[-kept:]
    buffer.close()


def test_smaller_limits_trim_the_backlog_when_the_file_is_opened(path: Path) -> None:
    events = [reading(index) for index in range(5)]
    buffer = FileBuffer(path)
    for event in events:
        buffer.append(event, size_of(event))
    buffer.close()

    smaller = FileBuffer(path, max_events=2)
    try:
        assert (smaller.buffered, smaller.dropped) == (2, 3)
        assert [entry.event for entry in smaller.take(100)] == events[3:]
    finally:
        smaller.close()


@dataclass
class SubmittingTransport:
    """Stores every batch; while sending the first, the application submits more events."""

    late: list[Event]
    sender: EventSender | None = None
    batches: list[list[Event]] = field(default_factory=list)

    def send(self, events: Sequence[Event], /) -> list[DeliveryResult]:
        self.batches.append(list(events))
        if self.sender is not None and len(self.batches) == 1:
            for event in self.late:
                self.sender.submit(event)
        return [DeliveryResult(event.event_id, DeliveryStatus.STORED) for event in events]


@pytest.mark.parametrize("kind", ["memory", "file"])
def test_a_batch_being_sent_is_never_dropped(path: Path, kind: str) -> None:
    early = [reading(index) for index in range(2)]
    late = [reading(10 + index) for index in range(3)]
    transport = SubmittingTransport(late)
    buffer = MemoryBuffer(max_events=2) if kind == "memory" else FileBuffer(path, max_events=2)
    sender = EventSender(transport, buffer=buffer)
    transport.sender = sender
    for event in early:
        sender.submit(event)

    report = sender.flush()

    # The batch in flight did not count toward the limit, so the oldest late
    # event made room instead; the flush then sent the rest.
    assert (report.delivered, sender.buffered, sender.dropped) == (4, 0, 1)
    assert transport.batches == [early, late[1:]]
    sender.close()


def test_batches_from_a_file_respect_the_byte_limit(path: Path) -> None:
    transport = Recorder()
    sender = EventSender(transport, buffer=FileBuffer(path), redactor=None)
    big = {f"part_{index:02}": "x" * 1000 for index in range(60)}
    for index in range(20):
        sender.submit(reading(index, **big))

    sender.close()

    assert len(transport.batches) == 2
    for batch in transport.batches:
        size = sum(size_of(event) + 1 for event in batch) + len('{"events":[]}')
        assert size <= MAX_BATCH_BYTES


# -- failures ------------------------------------------------------------------


def test_failed_deliveries_keep_the_events_in_the_file(path: Path) -> None:
    transport = Recorder(outcomes=[down()])
    sender = EventSender(transport, buffer=FileBuffer(path))
    sender.submit(reading())

    report = sender.flush(force=True)

    assert (report.delivered, report.remaining) == (0, 1)
    assert sender.close().delivered == 1
    assert len(transport.batches) == 2


def test_refused_events_leave_the_file(path: Path) -> None:
    rejected = DeliveryError("bad batch", kind=DeliveryErrorKind.REJECTED)
    transport = Recorder(outcomes=[rejected, DeliveryStatus.CONFLICT])
    sender = EventSender(transport, buffer=FileBuffer(path), max_batch_events=1)
    sender.submit(reading(1))
    sender.submit(reading(2))

    report = sender.close()

    assert (report.delivered, len(report.dropped), report.remaining) == (0, 2, 0)
    reopened = FileBuffer(path)
    assert reopened.buffered == 0
    reopened.close()


class BrokenTransport:
    def send(self, _events: Sequence[Event], /) -> list[DeliveryResult]:
        raise RuntimeError("a bug in a custom transport")


@pytest.mark.parametrize("kind", ["memory", "file"])
def test_a_failing_transport_keeps_its_batch(path: Path, kind: str) -> None:
    buffer = MemoryBuffer() if kind == "memory" else FileBuffer(path)
    sender = EventSender(BrokenTransport(), buffer=buffer)
    sender.submit(reading())

    with pytest.raises(RuntimeError, match="custom transport"):
        sender.flush()

    assert sender.buffered == 1
    buffer.close()


def test_unreadable_documents_are_dropped_and_logged(
    path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    events = [reading(index) for index in range(3)]
    buffer = FileBuffer(path)
    for event in events:
        buffer.append(event, size_of(event))
    buffer.close()
    connection = sqlite3.connect(path)
    connection.execute(
        "UPDATE events SET document = ? WHERE seq = 2", ('{"name": "not an event"}',)
    )
    connection.commit()
    connection.close()

    transport = Recorder()
    sender = EventSender(transport, buffer=FileBuffer(path))
    with caplog.at_level(logging.WARNING, logger="debuglens.buffer"):
        report = sender.close()

    assert report.delivered == 2
    assert transport.sent == [events[0], events[2]]
    assert sender.dropped == 1
    assert "could not be read back" in caplog.text


def test_events_that_cannot_be_written_are_dropped_not_raised(
    path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    buffer = FileBuffer(path)
    buffer.close()
    event = reading()

    with caplog.at_level(logging.WARNING, logger="debuglens.buffer"):
        buffer.append(event, size_of(event))

    assert buffer.dropped == 1
    assert "could not be written" in caplog.text


def test_flush_reports_a_file_it_cannot_read(path: Path) -> None:
    buffer = FileBuffer(path)
    sender = EventSender(Recorder(), buffer=buffer)
    buffer.close()

    with pytest.raises(FileBufferError, match="cannot read"):
        sender.flush()


# -- the file -------------------------------------------------------------------


def test_events_reach_the_file_redacted(path: Path) -> None:
    sender = EventSender(Recorder(outcomes=[down()]), buffer=FileBuffer(path))
    sender.submit(
        Event(
            name="app.login",
            source=SOURCE,
            payload=LogPayload(message="login with password=hunter2"),
        )
    )
    sender.close()

    connection = sqlite3.connect(path)
    try:
        [(document,)] = connection.execute("SELECT document FROM events").fetchall()
    finally:
        connection.close()
    assert "hunter2" not in document
    assert "[REDACTED]" in document
    assert b"hunter2" not in path.read_bytes()


def test_the_file_is_marked_as_a_debuglens_buffer(path: Path) -> None:
    FileBuffer(path).close()

    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA application_id").fetchone() == (APPLICATION_ID,)
        assert connection.execute("PRAGMA user_version").fetchone() == (FILE_FORMAT_VERSION,)
    finally:
        connection.close()


@pytest.mark.parametrize(("sync", "level"), [("full", 2), ("normal", 1)])
def test_the_sync_mode_decides_how_writes_reach_the_disk(path: Path, sync: str, level: int) -> None:
    buffer = FileBuffer(path, sync=sync)  # type: ignore[arg-type]
    try:
        connection = buffer._connection  # inspecting the SQLite settings
        assert connection.execute("PRAGMA synchronous").fetchone() == (level,)
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert connection.execute("PRAGMA locking_mode").fetchone() == ("exclusive",)
    finally:
        buffer.close()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file permissions")
def test_a_new_file_and_its_directory_are_private(path: Path) -> None:
    FileBuffer(path).close()

    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700


def test_one_process_at_a_time_uses_a_file(path: Path) -> None:
    first = FileBuffer(path)
    try:
        with pytest.raises(FileBufferError, match="in use by another process"):
            FileBuffer(path)
    finally:
        first.close()

    FileBuffer(path).close()  # free again


def _sqlite_file(path: Path, *statements: str) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    for statement in statements:
        connection.execute(statement)
    connection.commit()
    connection.close()
    return path.read_bytes()


@pytest.mark.parametrize(
    "statements",
    [
        ("CREATE TABLE readings (value REAL)",),
        ("PRAGMA application_id = 42", "CREATE TABLE events (x)"),
    ],
)
def test_other_databases_are_refused_and_left_unchanged(
    path: Path, statements: tuple[str, ...]
) -> None:
    before = _sqlite_file(path, *statements)

    with pytest.raises(FileBufferError, match="not a DebugLens buffer file"):
        FileBuffer(path)

    assert path.read_bytes() == before
    assert not path.with_name(path.name + "-wal").exists()


def test_files_that_are_not_databases_are_refused_and_left_unchanged(path: Path) -> None:
    path.parent.mkdir(parents=True)
    path.write_text("my notes, not a database\n" * 100, encoding="utf-8")
    before = path.read_bytes()

    with pytest.raises(FileBufferError, match="not a DebugLens buffer file"):
        FileBuffer(path)

    assert path.read_bytes() == before


def test_a_file_from_a_newer_sdk_is_refused(path: Path) -> None:
    FileBuffer(path).close()
    connection = sqlite3.connect(path)
    connection.execute(f"PRAGMA user_version = {FILE_FORMAT_VERSION + 1:d}")
    connection.commit()
    connection.close()

    with pytest.raises(FileBufferError, match="newer version of the DebugLens SDK"):
        FileBuffer(path)


def test_a_path_that_cannot_be_created_is_reported(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x", encoding="utf-8")

    with pytest.raises(FileBufferError, match="cannot open the buffer file"):
        FileBuffer(blocker / "events.sqlite3")


@pytest.mark.parametrize(
    "options",
    [
        {"max_events": 0},
        {"max_bytes": MAX_EVENT_BYTES - 1},
        {"sync": "sometimes"},
    ],
)
def test_invalid_options_are_refused(path: Path, options: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="must"):
        FileBuffer(path, **options)  # type: ignore[arg-type]
    assert not path.exists()


# -- the sender's options -------------------------------------------------------


def test_max_buffered_and_a_buffer_are_not_combined() -> None:
    with pytest.raises(ValueError, match="must not be combined with a buffer"):
        EventSender(Recorder(), buffer=MemoryBuffer(), max_buffered=5)


def test_a_memory_buffer_can_be_passed_explicitly() -> None:
    transport = Recorder()
    sender = EventSender(transport, buffer=MemoryBuffer(max_events=2))
    events = [reading(index) for index in range(3)]
    for event in events:
        sender.submit(event)

    assert (sender.buffered, sender.dropped) == (2, 1)
    sender.close()
    assert transport.sent == events[1:]


def test_memory_buffers_refuse_an_empty_limit() -> None:
    with pytest.raises(ValueError, match="must be at least 1"):
        MemoryBuffer(max_events=0)


def test_closing_twice_changes_nothing(path: Path) -> None:
    transport = Recorder(outcomes=[down()])
    sender = EventSender(transport, buffer=FileBuffer(path))
    sender.submit(reading())

    first = sender.close()
    second = sender.close()

    assert (first.remaining, second.remaining) == (1, 1)
    assert len(transport.batches) == 1
    reopened = FileBuffer(path)
    assert reopened.buffered == 1
    reopened.close()


# -- concurrency, disk errors, damage, duplicates (ADR-017) --------------------


@dataclass
class CountingTransport:
    """Stores every batch and records each event id it sees, thread-safely."""

    seen: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def send(self, events: Sequence[Event], /) -> list[DeliveryResult]:
        with self.lock:
            self.seen.extend(str(event.event_id) for event in events)
        return [DeliveryResult(event.event_id, DeliveryStatus.STORED) for event in events]


@pytest.mark.parametrize("kind", ["memory", "file"])
def test_concurrent_submits_and_flushes_lose_and_duplicate_nothing(path: Path, kind: str) -> None:
    transport = CountingTransport()
    buffer = MemoryBuffer() if kind == "memory" else FileBuffer(path, sync="normal")
    sender = EventSender(transport, buffer=buffer, max_batch_events=7)
    sender.start(interval=0.005)
    submitted: list[str] = []
    submitted_lock = threading.Lock()

    def produce(offset: int) -> None:
        for index in range(50):
            event = reading(offset + index)
            sender.submit(event)
            with submitted_lock:
                submitted.append(str(event.event_id))
            if index % 10 == 0:
                sender.flush(force=True)

    threads = [threading.Thread(target=produce, args=(1000 * n,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    report = sender.close()

    assert report.remaining == 0
    assert sender.dropped == 0
    assert sorted(transport.seen) == sorted(submitted)
    assert len(set(transport.seen)) == 200  # every event exactly once


def test_a_full_disk_drops_new_events_with_a_clear_warning(
    path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    buffer = FileBuffer(path)
    sender = EventSender(Recorder(outcomes=[down()]), buffer=buffer, redactor=None)
    sender.submit(reading(1))
    # Cap the file at its current size: SQLite then reports SQLITE_FULL, as on a full disk.
    connection = buffer._connection  # inspecting and limiting the SQLite file
    (pages,) = connection.execute("PRAGMA page_count").fetchone()
    connection.execute(f"PRAGMA max_page_count = {pages:d}")
    big = {f"part_{index:02}": "x" * 1000 for index in range(40)}

    with caplog.at_level(logging.WARNING, logger="debuglens.buffer"):
        sender.submit(reading(2, **big))  # never raises

    assert (sender.buffered, sender.dropped) == (1, 1)
    assert "could not be written to the buffer file and was dropped: the disk is full" in (
        caplog.text
    )
    sender.close()


def test_a_damaged_file_is_refused_with_an_explanation_and_left_unchanged(path: Path) -> None:
    buffer = FileBuffer(path)
    for index in range(300):
        event = reading(index, note="x" * 200)
        buffer.append(event, size_of(event))
    buffer.close()
    assert not path.with_name(path.name + "-wal").exists()  # everything is in the file itself
    data = bytearray(path.read_bytes())
    data[4096 * 3 : 4096 * 3 + 1024] = b"\xff" * 1024  # garbage in the middle of a page
    path.write_bytes(bytes(data))

    with pytest.raises(FileBufferError, match="is damaged") as refused:
        FileBuffer(path)

    assert "move it aside" in str(refused.value)
    assert path.read_bytes() == bytes(data)


def test_retries_reuse_event_ids_and_delivered_events_are_never_sent_again(path: Path) -> None:
    transport = Recorder(outcomes=[down()])
    sender = EventSender(transport, buffer=FileBuffer(path))
    events = [reading(index) for index in range(3)]
    for event in events:
        sender.submit(event)

    failed = sender.flush(force=True)
    delivered = sender.flush(force=True)
    sender.close()

    assert (failed.remaining, delivered.delivered) == (3, 3)
    assert [ids(batch) for batch in transport.batches] == [ids(events), ids(events)]
    again = Recorder()
    assert EventSender(again, buffer=FileBuffer(path)).close().delivered == 0
    assert again.batches == []


def test_an_unreachable_api_keeps_the_events_in_the_file(path: Path) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]  # closed again: nothing listens there
    transport = HttpTransport(f"http://127.0.0.1:{port}", f"dlt_{'a' * 43}", timeout=2)
    sender = EventSender(transport, buffer=FileBuffer(path))
    sender.submit(reading())

    report = sender.close()

    assert report.error is not None
    assert report.error.kind is DeliveryErrorKind.UNAVAILABLE
    reopened = FileBuffer(path)
    assert reopened.buffered == 1
    reopened.close()


@dataclass
class FakeSqliteError(Exception):
    sqlite_errorname: str


@pytest.mark.parametrize(
    ("name", "words"),
    [
        ("SQLITE_FULL", "the disk is full"),
        ("SQLITE_READONLY_DIRECTORY", "read-only"),
        ("SQLITE_IOERR_WRITE", "input/output error"),
        ("SQLITE_CORRUPT", "the file is damaged"),
        ("SQLITE_BUSY", "another process"),
        ("SQLITE_PERM", "access to the file is denied"),
    ],
)
def test_storage_errors_are_described_in_plain_words(name: str, words: str) -> None:
    described = describe_storage_error(FakeSqliteError(name))

    assert words in described
    assert described.endswith(f"({name})")


def test_unknown_storage_errors_keep_their_own_message() -> None:
    assert describe_storage_error(ValueError("something else")) == "something else"
