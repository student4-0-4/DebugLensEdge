"""Forwarding broker messages to the DebugLens API, independent of the MQTT client.

The MQTT client's thread hands every message to :meth:`Forwarder.accept`.
Messages that carry a valid v1 event for a known device wait in a per-device
queue; :meth:`Forwarder.forward` sends them in batches with the device's own
transport, and :meth:`Forwarder.take_acks` returns the acknowledgements of
messages whose fate is final, strictly in arrival order (ADR-009).
"""

import logging
import random
import threading
import time
from collections import Counter, deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from debuglens import (
    MAX_BATCH_BYTES,
    MAX_BATCH_EVENTS,
    MAX_EVENT_BYTES,
    DeliveryError,
    DeliveryErrorKind,
    DeliveryResult,
    DeliveryStatus,
    Event,
    EventValidationError,
    Transport,
)
from debuglens_mqtt_bridge.tokens import is_valid_device_id

logger = logging.getLogger(__name__)

Ack = Callable[[], object]
"""Acknowledges one message to the broker."""

_UNAUTHORIZED: Final = 401
_BATCH_ENVELOPE_BYTES: Final = len(b'{"events":[]}')
_EVENTS_SUFFIX: Final = "/events"


class Outcome(StrEnum):
    """The final fate of a message, after which it is acknowledged."""

    FORWARDED = "forwarded"
    """Stored by the API now or before (a duplicate)."""
    REJECTED = "rejected"
    """Refused by the API for good: invalid, from another device, or conflicting."""
    TOKEN_REFUSED = "token_refused"  # noqa: S105 - an outcome name, not a secret
    """The API refused the device's token (HTTP 401)."""
    BATCH_REFUSED = "batch_refused"
    """The API refused the whole batch (an unexpected HTTP 4xx)."""
    INVALID_EVENT = "invalid_event"
    """Not a valid v1 event, or larger than 64 KiB."""
    WRONG_DEVICE = "wrong_device"
    """The event's source.device_id is not the device named in the topic."""
    UNKNOWN_DEVICE = "unknown_device"
    """No token is configured for the device named in the topic."""
    INVALID_TOPIC = "invalid_topic"
    """The topic names no valid device id."""
    IGNORED_TOPIC = "ignored_topic"
    """Not an events topic (``<prefix>/<device-id>/events``)."""


_DROP_MESSAGES: Final[Mapping[Outcome, str]] = {
    Outcome.REJECTED: "the API did not accept some events; they were dropped",
    Outcome.TOKEN_REFUSED: (
        "the API refused the device's token; its messages are dropped until the token "
        "file is fixed and the bridge restarted"
    ),
    Outcome.BATCH_REFUSED: "the API refused a batch; its messages were dropped",
    Outcome.INVALID_EVENT: "message dropped: the payload is not a valid v1 event",
    Outcome.WRONG_DEVICE: "message dropped: the event's source.device_id does not match the topic",
    Outcome.UNKNOWN_DEVICE: "message dropped: no token is configured for the device",
    Outcome.INVALID_TOPIC: "message dropped: the topic does not contain a valid device id",
    Outcome.IGNORED_TOPIC: "message ignored: not an events topic",
}
_RETRY_KEY: Final = "retry"


def device_id_from_topic(topic: str, prefix: str) -> str | None:
    """Return the device id of an events topic below ``prefix``, or None.

    ``<prefix>/<device-id>/events``; the device id may itself contain ``/``.
    """
    head = prefix + "/"
    if not topic.startswith(head) or not topic.endswith(_EVENTS_SUFFIX):
        return None
    return topic[len(head) : -len(_EVENTS_SUFFIX)] or None


@dataclass(eq=False)
class _Message:
    """One received message, in arrival order, until it is acknowledged."""

    ack: Ack | None
    generation: int
    outcome: Outcome | None = None


@dataclass(frozen=True, eq=False)
class _Pending:
    """A message with a valid event, waiting to be sent."""

    message: _Message
    event: Event
    size: int


@dataclass(frozen=True)
class _Accepted:
    """A message to forward: a valid event of a device the bridge serves."""

    device_id: str
    event: Event


@dataclass(frozen=True)
class _Dropped:
    """A message to acknowledge without contacting the API."""

    outcome: Outcome
    device_id: str | None = None


def _parse_event(device_id: str, payload: bytes | bytearray) -> _Accepted | _Dropped:
    if len(payload) > MAX_EVENT_BYTES:
        return _Dropped(Outcome.INVALID_EVENT, device_id)
    try:
        event = Event.from_json(payload)
    except EventValidationError:
        return _Dropped(Outcome.INVALID_EVENT, device_id)
    if event.source.device_id != device_id:
        return _Dropped(Outcome.WRONG_DEVICE, device_id)
    return _Accepted(device_id, event)


@dataclass
class _DeviceQueue:
    unsent: deque[_Pending] = field(default_factory=deque)
    failures: int = 0
    next_attempt_at: float = 0.0


class _Throttle:
    """Lets one log record per key through per interval and counts the others."""

    def __init__(self, interval: float, clock: Callable[[], float]) -> None:
        self._interval = interval
        self._clock = clock
        self._next_allowed: dict[str, float] = {}
        self._suppressed: Counter[str] = Counter()
        self._lock = threading.Lock()

    def allow(self, key: str) -> int | None:
        """Return how many records were suppressed if one may be logged now, else None."""
        with self._lock:
            now = self._clock()
            if now < self._next_allowed.get(key, float("-inf")):
                self._suppressed[key] += 1
                return None
            self._next_allowed[key] = now + self._interval
            return self._suppressed.pop(key, 0)


class Forwarder:
    """Turns broker messages into API deliveries and acknowledgements.

    :meth:`accept` is called from the MQTT client's thread; :meth:`forward`,
    :meth:`take_acks`, and :meth:`wait_for_work` from one other thread.

    Args:
        transports: The transport (with the device's token) for each device
            the bridge serves.
        topic_prefix: Topics are ``<topic_prefix>/<device-id>/events``.
        initial_backoff: Seconds to wait after a device's first failed attempt.
        max_backoff: Upper bound for the doubling backoff, and for
            ``Retry-After``.
        clock: Monotonic time source in seconds (replaceable in tests).
        rng: Random source for the jitter (replaceable in tests).
        log_interval: Seconds between log records about the same kind of
            dropped message.
    """

    def __init__(
        self,
        transports: Mapping[str, Transport],
        *,
        topic_prefix: str,
        initial_backoff: float = 1.0,
        max_backoff: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
        log_interval: float = 60.0,
    ) -> None:
        if initial_backoff <= 0 or max_backoff < initial_backoff:
            raise ValueError("backoff must satisfy 0 < initial_backoff <= max_backoff")
        self._transports = dict(transports)
        self._prefix = topic_prefix
        self._initial_backoff = initial_backoff
        self._max_backoff = max_backoff
        self._clock = clock
        self._rng = rng or random.Random()  # noqa: S311 - jitter, not cryptography
        self._throttle = _Throttle(log_interval, clock)
        self._lock = threading.Lock()
        self._work = threading.Event()
        self._arrivals: deque[_Message] = deque()
        self._devices = {device_id: _DeviceQueue() for device_id in self._transports}
        self._generation = 0
        self._counts: Counter[Outcome] = Counter()

    @property
    def counts(self) -> dict[Outcome, int]:
        """How many messages reached each outcome so far."""
        with self._lock:
            return dict(self._counts)

    @property
    def unacknowledged(self) -> int:
        """Messages received and not yet acknowledged."""
        with self._lock:
            return len(self._arrivals)

    # -- receiving (MQTT client thread) -------------------------------------

    def accept(self, topic: str, payload: bytes | bytearray, ack: Ack | None) -> None:
        """Take one message from the broker.

        Args:
            topic: The message's topic.
            payload: The message's payload.
            ack: Acknowledges the message to the broker; None for messages
                that need no acknowledgement (QoS 0).
        """
        verdict = self._inspect(topic, payload)
        with self._lock:
            message = _Message(ack=ack, generation=self._generation)
            self._arrivals.append(message)
            if isinstance(verdict, _Accepted):
                size = len(verdict.event.to_json().encode("utf-8"))
                queue = self._devices[verdict.device_id]
                queue.unsent.append(_Pending(message, verdict.event, size))
            else:
                message.outcome = verdict.outcome
                self._counts[verdict.outcome] += 1
        if isinstance(verdict, _Dropped):
            self._log_drop(verdict.outcome, verdict.device_id, count=1)
        self._work.set()

    def _inspect(self, topic: str, payload: bytes | bytearray) -> _Accepted | _Dropped:
        device_id = device_id_from_topic(topic, self._prefix)
        if device_id is None:
            return _Dropped(Outcome.IGNORED_TOPIC)
        if not is_valid_device_id(device_id):
            return _Dropped(Outcome.INVALID_TOPIC)
        if device_id not in self._transports:
            return _Dropped(Outcome.UNKNOWN_DEVICE, device_id)
        return _parse_event(device_id, payload)

    # -- forwarding (bridge thread) -----------------------------------------

    def forward(self) -> None:
        """Send every batch that is due, one request per device."""
        for device_id, batch in self._take_due_batches():
            try:
                results = self._transports[device_id].send([pending.event for pending in batch])
            except DeliveryError as error:
                self._handle_failure(device_id, batch, error)
            else:
                self._handle_results(device_id, batch, results)

    def take_acks(self) -> list[Ack]:
        """Remove the messages whose fate is final from the head of the arrival queue.

        Returns:
            Their acknowledgements, in arrival order. Call them in this order.
        """
        acks: list[Ack] = []
        with self._lock:
            while self._arrivals and self._arrivals[0].outcome is not None:
                message = self._arrivals.popleft()
                if message.ack is not None:
                    acks.append(message.ack)
        return acks

    def reset(self) -> None:
        """Forget every unacknowledged message after the connection to the broker was lost.

        The broker delivers them again; the API stores each event once.
        """
        with self._lock:
            self._generation += 1
            self._arrivals.clear()
            for queue in self._devices.values():
                queue.unsent.clear()

    def seconds_until_due(self) -> float | None:
        """Seconds until a waiting batch may be sent, or None if nothing waits."""
        now = self._clock()
        with self._lock:
            waits = [
                max(0.0, queue.next_attempt_at - now)
                for queue in self._devices.values()
                if queue.unsent
            ]
        return min(waits, default=None)

    def wait_for_work(self, timeout: float) -> None:
        """Block until a message arrives or ``timeout`` seconds have passed."""
        self._work.wait(timeout)
        self._work.clear()

    def wake(self) -> None:
        """End a :meth:`wait_for_work` early (for example to stop)."""
        self._work.set()

    def _take_due_batches(self) -> list[tuple[str, list[_Pending]]]:
        now = self._clock()
        batches: list[tuple[str, list[_Pending]]] = []
        with self._lock:
            for device_id, queue in self._devices.items():
                if queue.unsent and queue.next_attempt_at <= now:
                    batches.append((device_id, _take_batch(queue.unsent)))
        return batches

    def _handle_results(
        self, device_id: str, batch: list[_Pending], results: list[DeliveryResult]
    ) -> None:
        statuses: Counter[DeliveryStatus] = Counter()
        with self._lock:
            queue = self._devices[device_id]
            queue.failures = 0
            queue.next_attempt_at = 0.0
            for pending, result in zip(batch, results, strict=True):
                outcome = Outcome.FORWARDED if result.delivered else Outcome.REJECTED
                pending.message.outcome = outcome
                self._counts[outcome] += 1
                statuses[result.status] += 1
        logger.info(
            "events forwarded",
            extra={
                "device_id": device_id,
                "stored": statuses[DeliveryStatus.STORED],
                "duplicate": statuses[DeliveryStatus.DUPLICATE],
                "rejected": statuses[DeliveryStatus.REJECTED],
                "conflict": statuses[DeliveryStatus.CONFLICT],
            },
        )
        not_accepted = statuses[DeliveryStatus.REJECTED] + statuses[DeliveryStatus.CONFLICT]
        if not_accepted:
            self._log_drop(Outcome.REJECTED, device_id, count=not_accepted)

    def _handle_failure(self, device_id: str, batch: list[_Pending], error: DeliveryError) -> None:
        if error.kind is DeliveryErrorKind.REJECTED:
            self._finish(batch, Outcome.BATCH_REFUSED)
            self._log_drop(Outcome.BATCH_REFUSED, device_id, count=len(batch), status=error.status)
            return
        if error.kind is DeliveryErrorKind.MISCONFIGURED and error.status == _UNAUTHORIZED:
            self._finish(batch, Outcome.TOKEN_REFUSED)
            self._log_drop(Outcome.TOKEN_REFUSED, device_id, count=len(batch), status=error.status)
            return
        # The API is unavailable or the API URL is wrong: keep the messages
        # unacknowledged (the broker holds the rest) and try again later.
        delay = self._retry_later(device_id, batch, error)
        suppressed = self._throttle.allow(_RETRY_KEY)
        if suppressed is not None:
            logger.warning(
                "forwarding failed; the messages stay unacknowledged and are retried",
                extra={
                    "device_id": device_id,
                    "status": error.status,
                    "error": str(error),
                    "retry_in": round(delay, 1),
                    "suppressed": suppressed,
                },
            )

    def _retry_later(self, device_id: str, batch: list[_Pending], error: DeliveryError) -> float:
        with self._lock:
            queue = self._devices[device_id]
            # Messages from before a reconnect are redelivered by the broker.
            current = [
                pending for pending in batch if pending.message.generation == self._generation
            ]
            queue.unsent.extendleft(reversed(current))
            queue.failures += 1
            delay = min(self._max_backoff, self._initial_backoff * 2.0 ** (queue.failures - 1))
            delay *= self._rng.uniform(0.5, 1.0)
            if error.retry_after is not None:
                delay = max(delay, min(error.retry_after, self._max_backoff))
            queue.next_attempt_at = self._clock() + delay
        return delay

    def _finish(self, batch: Iterable[_Pending], outcome: Outcome) -> None:
        with self._lock:
            for pending in batch:
                pending.message.outcome = outcome
                self._counts[outcome] += 1

    def _log_drop(
        self, outcome: Outcome, device_id: str | None, *, count: int, status: int | None = None
    ) -> None:
        suppressed = self._throttle.allow(outcome.value)
        if suppressed is None:
            return
        context: dict[str, object] = {"reason": outcome.value, "count": count}
        if device_id is not None and outcome is not Outcome.INVALID_TOPIC:
            context["device_id"] = device_id
        if status is not None:
            context["status"] = status
        if suppressed:
            context["suppressed"] = suppressed
        level = logging.ERROR if outcome is Outcome.TOKEN_REFUSED else logging.WARNING
        if outcome is Outcome.IGNORED_TOPIC:
            level = logging.DEBUG
        logger.log(level, _DROP_MESSAGES[outcome], extra=context)


def _take_batch(unsent: deque[_Pending]) -> list[_Pending]:
    """Remove the oldest events that fit into one batch (count and size limits)."""
    batch: list[_Pending] = []
    size = _BATCH_ENVELOPE_BYTES
    while unsent and len(batch) < MAX_BATCH_EVENTS:
        event_size = unsent[0].size + 1  # one byte for the separating comma
        if batch and size + event_size > MAX_BATCH_BYTES:
            break
        batch.append(unsent.popleft())
        size += event_size
    return batch
