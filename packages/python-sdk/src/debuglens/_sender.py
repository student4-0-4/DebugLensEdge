"""Buffered, retrying delivery of events to the DebugLens API."""

import logging
import random
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Final, Protocol, Self

from debuglens._batch import BATCH_ENVELOPE_BYTES, MAX_BATCH_BYTES, MAX_BATCH_EVENTS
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
    * The buffer is bounded; when it is full the oldest event is dropped and
      counted in :attr:`dropped`.
    * Failed deliveries are retried with exponential backoff and jitter,
      honoring ``Retry-After``. Retries reuse event ids, so the API stores
      each event once.
    * Events the API rejects are dropped and reported, because retrying
      cannot help.

    Call :meth:`flush` yourself, or :meth:`start` a background thread that
    flushes periodically. Always :meth:`close` the sender (or use it as a
    context manager) so that buffered events get a final delivery attempt.
    """

    def __init__(
        self,
        transport: Transport,
        *,
        redactor: Redactor | None = _DEFAULT_REDACTOR,
        max_buffered: int = 10_000,
        max_batch_events: int = MAX_BATCH_EVENTS,
        initial_backoff: float = 1.0,
        max_backoff: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
    ) -> None:
        if max_buffered < 1:
            raise ValueError("max_buffered must be at least 1")
        if not 1 <= max_batch_events <= MAX_BATCH_EVENTS:
            raise ValueError(f"max_batch_events must be between 1 and {MAX_BATCH_EVENTS}")
        if initial_backoff <= 0 or max_backoff < initial_backoff:
            raise ValueError("backoff must satisfy 0 < initial_backoff <= max_backoff")
        self._transport = transport
        self._redactor = redactor
        self._max_buffered = max_buffered
        self._max_batch_events = max_batch_events
        self._initial_backoff = initial_backoff
        self._max_backoff = max_backoff
        self._clock = clock
        self._rng = rng or random.Random()  # noqa: S311 - jitter, not cryptography
        self._buffer: deque[tuple[Event, int]] = deque()
        self._lock = threading.Lock()
        self._flush_lock = threading.Lock()
        self._dropped = 0
        self._failures = 0
        self._next_attempt_at = 0.0
        self._last_error: DeliveryError | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def buffered(self) -> int:
        """Events waiting for delivery."""
        with self._lock:
            return len(self._buffer)

    @property
    def dropped(self) -> int:
        """Events dropped because the buffer was full."""
        with self._lock:
            return self._dropped

    @property
    def last_error(self) -> DeliveryError | None:
        """The most recent delivery failure, cleared by the next success."""
        return self._last_error

    def submit(self, event: Event) -> None:
        """Queue an event for delivery (redacting it first, if configured)."""
        if not isinstance(event, Event):
            raise TypeError("submit() expects a debuglens.Event")
        prepared = self._redactor.redact(event) if self._redactor is not None else event
        size = len(prepared.to_json().encode("utf-8"))
        with self._lock:
            self._buffer.append((prepared, size))
            self._trim()

    def flush(self, *, force: bool = False) -> FlushReport:
        """Deliver buffered events now, batch by batch.

        Stops at the first failure that is worth retrying and schedules the
        next attempt. While backing off, nothing is sent unless ``force`` is
        true.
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
            while batch := self._take_batch():
                events = [event for event, _ in batch]
                try:
                    results = self._transport.send(events)
                except DeliveryError as error:
                    if error.kind is DeliveryErrorKind.REJECTED:
                        logger.warning(
                            "the API refused a batch of %d events: %s", len(events), error
                        )
                        dropped.extend(
                            DeliveryResult(event.event_id, DeliveryStatus.REJECTED)
                            for event in events
                        )
                        continue
                    self._give_back(batch)
                    retry_in = self._schedule_retry(error)
                    logger.warning("event delivery failed, retrying in %.1f s: %s", retry_in, error)
                    return FlushReport(
                        delivered=delivered,
                        dropped=tuple(dropped),
                        remaining=self.buffered,
                        error=error,
                        retry_in=retry_in,
                    )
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
        """Stop the background thread and make a final delivery attempt."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None
        return self.flush(force=True)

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

    def _trim(self) -> None:
        while len(self._buffer) > self._max_buffered:
            self._buffer.popleft()
            self._dropped += 1

    def _take_batch(self) -> list[tuple[Event, int]]:
        with self._lock:
            batch: list[tuple[Event, int]] = []
            size = BATCH_ENVELOPE_BYTES
            while self._buffer and len(batch) < self._max_batch_events:
                event_size = self._buffer[0][1] + 1  # one byte for the separating comma
                if batch and size + event_size > MAX_BATCH_BYTES:
                    break
                batch.append(self._buffer.popleft())
                size += event_size
            return batch

    def _give_back(self, batch: list[tuple[Event, int]]) -> None:
        with self._lock:
            self._buffer.extendleft(reversed(batch))
            self._trim()

    def _schedule_retry(self, error: DeliveryError) -> float:
        self._failures += 1
        delay = min(self._max_backoff, self._initial_backoff * 2.0 ** (self._failures - 1))
        delay *= self._rng.uniform(0.5, 1.0)
        if error.retry_after is not None:
            delay = max(delay, min(error.retry_after, self._max_backoff))
        self._next_attempt_at = self._clock() + delay
        self._last_error = error
        return delay
