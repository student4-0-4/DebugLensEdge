# ADR-017: A restart-safe delivery buffer in the SDK

- **Status:** Accepted (implemented in Phase 10)
- **Date:** 2026-11-28

## Context

The SDK's `EventSender` buffers events, delivers them in batches, and retries
with backoff ([ADR-006](ADR-006-data-flow.md)): delivery is at least once, and
the API stores each event once per event id. Its buffer lives in memory, so it
survives network outages but not a restart of the producing process. On IoT
devices restarts are common, and often the reason something needs diagnosing:
a watchdog reset, a crash, a power cut, an update. The events that explain a
restart are exactly the ones an in-memory buffer loses.

The SDK has no runtime dependencies ([ADR-002](ADR-002-core-sdk.md)), and
importing it must not perform I/O.

## Decision

### 1. An opt-in file buffer

`EventSender` keeps its events in a buffer object:

- `MemoryBuffer(max_events=10_000)`: the default, as before. Events do not
  survive a restart. `EventSender(..., max_buffered=N)` still configures it.
- `FileBuffer(path, max_events=50_000, max_bytes=16 MiB, sync="full")`: keeps
  events in a SQLite file, through the standard library's `sqlite3`, so that
  they survive restarts. It is used only when an application passes one:
  `EventSender(transport, buffer=FileBuffer(path))`.

Nothing is written to disk unless the application asks for it.

### 2. What is stored, and how

- Events are stored after redaction, exactly as they would be sent: the
  sender redacts on submit (unless redaction is switched off), so the
  secrets that redaction removes never reach the disk.
- One table holds the waiting events in submission order: a sequence number,
  the event's JSON document, and its size. The file is marked with a SQLite
  application id and a schema version: a file that belongs to something else,
  or that a newer SDK wrote, is refused with `FileBufferError` and left
  unchanged.
- `sqlite3` is imported only when a `FileBuffer` is created, so `import
  debuglens` still works on Python builds without it; there, creating a
  `FileBuffer` raises `FileBufferError`.
- The file is created readable by its owner only on POSIX systems, and its
  directory is created if it is missing. One process at a time uses a file:
  it is opened in SQLite's exclusive locking mode, and a second
  `FileBuffer` for the same file fails with `FileBufferError`.

### 3. Durability is configurable, safe by default

- `sync="full"` (the default): `submit()` returns after the event is written
  and synced to disk (SQLite write-ahead log, `synchronous=FULL`). A crash or a
  power cut loses no submitted event.
- `sync="normal"`: the event is written but not synced (`synchronous=NORMAL`).
  An application crash loses nothing, but a power cut or an operating system
  crash can lose the most recent events. The file is never corrupted in either
  mode.

### 4. Delivery across restarts

- Delivered events, and events the API refuses for good, are deleted from the
  file. Events whose delivery failed and may succeed later stay.
- After a restart, the waiting events are sent first, oldest first, with their
  original event ids. A batch that reached the API just before a crash is sent
  again; the API stores it once ([ADR-008](ADR-008-authenticated-ingestion.md)).
- A stored document that no longer reads as a valid event (for example a file
  changed by hand) is deleted, counted as dropped, and logged.
- Opening a file runs SQLite's quick integrity check. A damaged file is refused
  with `FileBufferError` and left unchanged, so that it can be inspected or
  moved aside; a new buffer then starts with a new file.

### 5. Limits: the oldest events make room

- The waiting events are limited by number (`max_events`) and by the total
  size of their documents (`max_bytes`, at least 64 KiB, the largest event).
  When a new event exceeds a limit, the oldest waiting events are deleted and
  counted in `dropped`, as the in-memory buffer does.
- The batch being sent does not count toward the limits until it comes back,
  so a batch in flight is never dropped mid-delivery. The file therefore holds
  at most one batch (100 events, 1 MiB) more than the limits.
- Opening a file with smaller limits than before deletes the oldest events
  until the backlog fits.
- The file itself is larger than its documents (SQLite pages and the write-ahead
  log), and it does not shrink after delivery; it is bounded by its largest
  backlog.

### 6. Failures never break the application

- `submit()` never raises because of the file: an event that cannot be
  written (for example on a full disk) is dropped, counted in `dropped`, and
  logged under the `debuglens.buffer` logger.
- `flush()` raises `FileBufferError` when it cannot read the file; the
  background thread logs it and tries again at its next interval. If
  delivered events cannot be deleted, they are sent again later, and the API
  stores them once.
- Errors and warnings name the cause in plain words, from SQLite's error code:
  a full disk, a read-only file or directory, an input/output error, a damaged
  file, or a file in use by another process.

## Consequences

**Positive**

- Evidence survives restarts, crashes, and, in the default mode, power cuts:
  the events that lead up to a restart are delivered after it.
- No new dependency, and nothing changes for applications that do not opt in.

**Negative**

- The file holds event content (redacted) on the device. Keep it in a
  directory that only the application's account can read; on Windows, the
  file inherits the directory's permissions.
- In the default mode every event costs a disk sync, which limits bursts on
  slow storage such as SD cards; `sync="normal"` trades the last events before
  a power cut for speed.
- Re-sending after a crash can deliver an event twice to the network; the API
  stores it once, but other receivers would have to deduplicate by event id.
- Some Python builds omit `sqlite3`; they keep the in-memory buffer.

## Alternatives considered

- **Append-only segment files.** Rejected: they work without `sqlite3`, but
  need their own recovery from torn writes, their own compaction, and their
  own locking, all of which SQLite already provides.
- **One file per event.** Rejected: simple, but many small files wear SD cards
  and slow down with large backlogs.
- **Keeping events on disk by default.** Rejected: it would write event content
  to disk without an application asking for it.
- **Refusing new events when full.** Rejected: the newest events usually
  matter most, and dropping the oldest matches the in-memory buffer.
- **A maximum age for stored events.** Deferred: the API's retention already
  removes old events after delivery.
