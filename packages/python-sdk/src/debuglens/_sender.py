"""Buffered, retrying delivery of events to the DebugLens API."""

import logging
import random
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Final, Protocol, Self

from debuglens._batch import MAX_BATCH_EVENTS
from debuglens._buffer import DEFAULT_MEMORY_EVENTS, EventBuffer, FileBuffer, MemoryBuffer
from debuglens._events import Event
from debuglens._redaction import Redactor
from debuglens._transport import (
    DeliveryError,
    DeliveryErrorKind,
    DeliveryResult,
    DeliveryStatus,
)

logger = logging.getLogger("debuglens.sender")

_DEFAULT_REDACTOR: Final = Redactor()


class Transport(Protocol):
    """Sends one batch and returns a result per event (see :class:`HttpTransport`)."""

    def send(self, events: Sequence[Event], /) -> list[DeliveryResult]:
        """Deliver ``events`` as one batch."""
        ...


@dataclass(frozen=True, slots=True)
class FlushReport:
    """Outcome of one :meth:`EventSender.flush`.

    Attributes:
        delivered: Events now stored at the API (including duplicates of
            events stored earlier).
        dropped: Events given up on: rejected, conflicting, or part of a batch
            the API refused as a whole. They cannot succeed by retrying.
        remaining: Events still buffered for a later attempt.
        error: Why delivery stopped early, if it did.
        retry_in: Seconds until the next attempt is allowed, while backing off.
    """

    delivered: int = 0
    dropped: tuple[DeliveryResult, ...] = ()
    remaining: int = 0
    error: DeliveryError | None = None
    retry_in: float | None = None


class EventSender:
    """Buffers events and delivers them in batches, retrying with backoff.

    * Events are redacted when submitted (pass ``redactor=None`` to disable).
    * Events wait in a buffer: in memory by default, or in a file that
      survives restarts of the process (``buffer=FileBuffer(path)``, ADR-017).
      The buffer is bounded; when it is full the oldest event is dropped and
      counted in :attr:`dropped`.
    * Failed deliveries are retried with exponential backoff and jitter,
      honoring ``Retry-After``. Retries reuse event ids, so the API stores
      each event once.
    * Events the API rejects are dropped and reported, because retrying
      cannot help.

    Call :meth:`flush` yourself, or :meth:`start` a background thread that
    flushes periodically. Always :meth:`close` the sender (or use it as a
    context manager) so that buffered events get a final delivery attempt;
    closing also closes the buffer.
    """

    def __init__(  # noqa: PLR0913 (keyword-only options of a public API)
        self,
        transport: Transport,
        *,
        buffer: MemoryBuffer | FileBuffer | None = None,
        redactor: Redactor | None = _DEFAULT_REDACTOR,
        max_buffered: int | None = None,
        max_batch_events: int = MAX_BATCH_EVENTS,
        initial_backoff: float = 1.0,
        max_backoff: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
    ) -> None:
        """Create a sender; nothing is sent until it is flushed.

        Args:
            transport: Sends one batch, such as an :class:`HttpTransport`.
            buffer: Where events wait: a :class:`FileBuffer` to keep them
                across restarts, or a :class:`MemoryBuffer` (the default).
            redactor: Applied to every event on submit; ``None`` disables
                redaction, so events are buffered (and stored) as given.
            max_buffered: The most events the default in-memory buffer holds
                (10,000); not combined with ``buffer``, which has its own limits.
            max_batch_events: The most events per batch, 1 to 100.
            initial_backoff: Seconds to wait after the first failure.
            max_backoff: The longest wait between attempts.
            clock: Monotonic time source (injected in tests).
            rng: Random source for the jitter (injected in tests).

        Raises:
            ValueError: If an option is out of range, or ``max_buffered`` is
                combined with ``buffer``.
        """
        if buffer is not None and max_buffered is not None:
            raise ValueError(
                "max_buffered must not be combined with a buffer: set its limits instead"
            )
        if max_buffered is not None and max_buffered < 1:
            raise ValueError("max_buffered must be at least 1")
        if not 1 <= max_batch_events <= MAX_BATCH_EVENTS:
            raise ValueError(f"max_batch_events must be between 1 and {MAX_BATCH_EVENTS}")
        if initial_backoff <= 0 or max_backoff < initial_backoff:
            raise ValueError("backoff must satisfy 0 < initial_backoff <= max_backoff")
        self._transport = transport
        self._buffer: EventBuffer = (
            buffer
            if buffer is not None
            else MemoryBuffer(DEFAULT_MEMORY_EVENTS if max_buffered is None else max_buffered)
        )
        self._redactor = redactor
        self._max_batch_events = max_batch_events
        self._initial_backoff = initial_backoff
        self._max_backoff = max_backoff
        self._clock = clock
        self._rng = rng or random.Random()  # noqa: S311 - jitter, not cryptography
        self._flush_lock = threading.Lock()
        self._closed = False
        self._failures = 0
        self._next_attempt_at = 0.0
        self._last_error: DeliveryError | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def buffered(self) -> int:
        """Events waiting for delivery."""
        return self._buffer.buffered

    @property
    def dropped(self) -> int:
        """Events dropped because the buffer was full (or, for a file, could not be kept)."""
        return self._buffer.dropped

    @property
    def last_error(self) -> DeliveryError | None:
        """The most recent delivery failure, cleared by the next success."""
        return self._last_error

    def submit(self, event: Event) -> None:
        """Queue an event for delivery (redacting it first, if configured).

        Never blocks on the network. With a :class:`FileBuffer` in its default
        mode, the event is on disk when this returns; an event that cannot be
        written is dropped and counted instead of raising.
        """
        if not isinstance(event, Event):
            raise TypeError("submit() expects a debuglens.Event")
        prepared = self._redactor.redact(event) if self._redactor is not None else event
        size = len(prepared.to_json().encode("utf-8"))
        self._buffer.append(prepared, size)

    def flush(self, *, force: bool = False) -> FlushReport:
        """Deliver buffered events now, batch by batch.

        Stops at the first failure that is worth retrying and schedules the
        next attempt. While backing off, nothing is sent unless ``force`` is
        true.

        Raises:
            FileBufferError: If the buffer file cannot be read.
        """
        with self._flush_lock:
            now = self._clock()
            if not force and now < self._next_attempt_at:
                return FlushReport(
                    remaining=self.buffered,
                    error=self._last_error,
                    retry_in=self._next_attempt_at - now,
                )
            delivered = 0
            dropped: list[DeliveryResult] = []
            while batch := self._buffer.take(self._max_batch_events):
                events = [entry.event for entry in batch]
                try:
                    results = self._transport.send(events)
                except DeliveryError as error:
                    if error.kind is DeliveryErrorKind.REJECTED:
                        logger.warning(
                            "the API refused a batch of %d events: %s", len(events), error
                        )
                        self._buffer.done(batch)
                        dropped.extend(
                            DeliveryResult(event.event_id, DeliveryStatus.REJECTED)
                            for event in events
                        )
                        continue
                    self._buffer.give_back(batch)
                    retry_in = self._schedule_retry(error)
                    logger.warning("event delivery failed, retrying in %.1f s: %s", retry_in, error)
                    return FlushReport(
                        delivered=delivered,
                        dropped=tuple(dropped),
                        remaining=self.buffered,
                        error=error,
                        retry_in=retry_in,
                    )
                except BaseException:
                    self._buffer.give_back(batch)  # keep the events of a failing transport
                    raise
                self._buffer.done(batch)
                for result in results:
                    if result.delivered:
                        delivered += 1
                    else:
                        dropped.append(result)
                self._failures = 0
                self._next_attempt_at = 0.0
                self._last_error = None
            if dropped:
                logger.warning("the API did not accept %d events; they were dropped", len(dropped))
            return FlushReport(delivered=delivered, dropped=tuple(dropped), remaining=self.buffered)

    def start(self, interval: float = 5.0) -> None:
        """Flush in a background thread every ``interval`` seconds."""
        if interval <= 0:
            raise ValueError("interval must be positive")
        if self._thread is not None:
            raise RuntimeError("the sender is already started")
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, args=(interval,), name="debuglens-sender", daemon=True
        )
        self._thread.start()

    def close(self, timeout: float = 10.0) -> FlushReport:
        """Stop the background thread, make a final delivery attempt, and close the buffer.

        Events still waiting in a :class:`FileBuffer` stay in its file for the
        next run. Closing again changes nothing.
        """
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None
        if self._closed:
            return FlushReport(remaining=self.buffered, error=self._last_error)
        self._closed = True
        try:
            return self.flush(force=True)
        finally:
            self._buffer.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def _run(self, interval: float) -> None:
        while not self._stop.wait(interval):
            try:
                self.flush()
            except Exception:  # A background thread must survive any failure.
                logger.exception("unexpected error while delivering events")

    def _schedule_retry(self, error: DeliveryError) -> float:
        self._failures += 1
        delay = min(self._max_backoff, self._initial_backoff * 2.0 ** (self._failures - 1))
        delay *= self._rng.uniform(0.5, 1.0)
        if error.retry_after is not None:
            delay = max(delay, min(error.retry_after, self._max_backoff))
        self._next_attempt_at = self._clock() + delay
        self._last_error = error
        return delay
