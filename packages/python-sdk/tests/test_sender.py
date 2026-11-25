"""EventSender: buffering, batching, redaction, retries, and backoff."""

import random
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field

import pytest

from debuglens import (
    MAX_BATCH_BYTES,
    DeliveryError,
    DeliveryErrorKind,
    DeliveryResult,
    DeliveryStatus,
    Event,
    EventSender,
    LogPayload,
    Source,
    TelemetryPayload,
)

SOURCE = Source(device_id="node-1")


def make_event(value: float = 1.0, **attributes: str) -> Event:
    return Event(
        name="sensor.temperature",
        source=SOURCE,
        payload=TelemetryPayload(metric="temperature", value=value),
        attributes=attributes,
    )


@dataclass
class FakeClock:
    now: float = 1000.0

    def __call__(self) -> float:
        return self.now


@dataclass
class ScriptedTransport:
    """Records batches; each call pops the next scripted outcome (default: stored)."""

    outcomes: list[DeliveryError | DeliveryStatus] = field(default_factory=list)
    batches: list[list[Event]] = field(default_factory=list)
    sent: threading.Event = field(default_factory=threading.Event)

    def send(self, events: Sequence[Event], /) -> list[DeliveryResult]:
        self.batches.append(list(events))
        self.sent.set()
        outcome = self.outcomes.pop(0) if self.outcomes else DeliveryStatus.STORED
        if isinstance(outcome, DeliveryError):
            raise outcome
        return [DeliveryResult(event.event_id, outcome) for event in events]


def unavailable(retry_after: float | None = None) -> DeliveryError:
    return DeliveryError("down", kind=DeliveryErrorKind.UNAVAILABLE, retry_after=retry_after)


def make_sender(transport: ScriptedTransport, clock: FakeClock, **options: object) -> EventSender:
    return EventSender(transport, clock=clock, rng=random.Random(7), **options)  # type: ignore[arg-type]


def test_buffered_events_are_delivered_in_batches() -> None:
    transport, clock = ScriptedTransport(), FakeClock()
    sender = make_sender(transport, clock, max_batch_events=2)
    events = [make_event(index) for index in range(5)]
    for event in events:
        sender.submit(event)

    report = sender.flush()

    assert [len(batch) for batch in transport.batches] == [2, 2, 1]
    assert [event.event_id for batch in transport.batches for event in batch] == [
        event.event_id for event in events
    ]
    assert report.delivered == 5
    assert report.remaining == 0
    assert report.error is None


def test_events_are_redacted_before_they_are_buffered() -> None:
    transport = ScriptedTransport()
    sender = make_sender(transport, FakeClock())
    event = Event(
        name="app.login",
        source=SOURCE,
        payload=LogPayload(message="login with password=hunter2"),
        attributes={"wifi.password": "hunter2"},
    )

    sender.submit(event)
    sender.flush()

    [[sent]] = transport.batches
    assert sent.event_id == event.event_id
    assert "hunter2" not in sent.to_json()


def test_redaction_can_be_disabled() -> None:
    transport = ScriptedTransport()
    sender = make_sender(transport, FakeClock(), redactor=None)

    sender.submit(make_event(note="password=hunter2"))
    sender.flush()

    assert "hunter2" in transport.batches[0][0].to_json()


def test_duplicates_count_as_delivered_and_rejections_are_dropped() -> None:
    transport = ScriptedTransport(outcomes=[DeliveryStatus.DUPLICATE, DeliveryStatus.CONFLICT])
    sender = make_sender(transport, FakeClock(), max_batch_events=1)
    sender.submit(make_event(1))
    sender.submit(make_event(2))

    report = sender.flush()

    assert report.delivered == 1
    assert [result.status for result in report.dropped] == [DeliveryStatus.CONFLICT]
    assert report.remaining == 0


def test_failures_keep_events_and_back_off() -> None:
    transport, clock = ScriptedTransport(outcomes=[unavailable(), unavailable()]), FakeClock()
    sender = make_sender(transport, clock, initial_backoff=2.0)
    event = make_event()
    sender.submit(event)

    first = sender.flush()

    assert first.error is not None
    assert first.remaining == 1
    assert first.retry_in is not None
    assert 1.0 <= first.retry_in <= 2.0  # 2 s with jitter between 50% and 100%
    error_after_first_attempt = sender.last_error  # a local, so MyPy keeps the property wide
    assert error_after_first_attempt is first.error

    clock.now += 0.5
    skipped = sender.flush()
    assert len(transport.batches) == 1  # still backing off: nothing was sent
    assert skipped.retry_in is not None

    clock.now += first.retry_in
    second = sender.flush()
    assert second.retry_in is not None
    assert 2.0 <= second.retry_in <= 4.0  # the delay doubles

    clock.now += second.retry_in
    third = sender.flush()
    assert third.delivered == 1
    assert sender.last_error is None
    assert [batch[0].event_id for batch in transport.batches] == [event.event_id] * 3


def test_retry_after_is_honored() -> None:
    transport = ScriptedTransport(outcomes=[unavailable(retry_after=30)])
    sender = make_sender(transport, FakeClock())
    sender.submit(make_event())

    report = sender.flush()

    assert report.retry_in is not None
    assert report.retry_in >= 30


def test_misconfiguration_keeps_events_for_later() -> None:
    error = DeliveryError("bad token", kind=DeliveryErrorKind.MISCONFIGURED, status=401)
    transport = ScriptedTransport(outcomes=[error])
    sender = make_sender(transport, FakeClock())
    sender.submit(make_event())

    report = sender.flush()

    assert report.error is error
    assert report.remaining == 1
    assert report.dropped == ()


def test_batches_refused_as_a_whole_are_dropped_and_delivery_continues() -> None:
    refused = DeliveryError("bad batch", kind=DeliveryErrorKind.REJECTED, status=422)
    transport = ScriptedTransport(outcomes=[refused])
    sender = make_sender(transport, FakeClock(), max_batch_events=1)
    sender.submit(make_event(1))
    sender.submit(make_event(2))

    report = sender.flush()

    assert len(report.dropped) == 1
    assert report.delivered == 1
    assert report.remaining == 0


def test_the_buffer_is_bounded_and_drops_the_oldest_events() -> None:
    transport = ScriptedTransport()
    sender = make_sender(transport, FakeClock(), max_buffered=3)
    events = [make_event(index) for index in range(5)]

    for event in events:
        sender.submit(event)

    assert sender.buffered == 3
    assert sender.dropped == 2
    sender.flush()
    assert [event.event_id for event in transport.batches[0]] == [
        event.event_id for event in events[2:]
    ]


def test_batches_respect_the_byte_limit() -> None:
    transport = ScriptedTransport()
    sender = make_sender(transport, FakeClock(), redactor=None)
    big = {f"part_{index:02}": "x" * 1000 for index in range(60)}
    for index in range(20):
        sender.submit(make_event(index, **big))

    sender.flush()

    assert len(transport.batches) == 2
    for batch in transport.batches:
        size = sum(len(event.to_json().encode()) + 1 for event in batch) + len('{"events":[]}')
        assert size <= MAX_BATCH_BYTES


def test_close_makes_a_final_attempt_even_while_backing_off() -> None:
    transport, clock = ScriptedTransport(outcomes=[unavailable()]), FakeClock()
    sender = make_sender(transport, clock)
    sender.submit(make_event())
    sender.flush()

    report = sender.close()

    assert report.delivered == 1
    assert len(transport.batches) == 2


def test_the_background_thread_flushes_periodically() -> None:
    transport = ScriptedTransport()
    with EventSender(transport) as sender:
        sender.start(interval=0.01)
        sender.submit(make_event())

        assert transport.sent.wait(timeout=5)

    assert sender.buffered == 0


def test_a_sender_can_only_be_started_once() -> None:
    sender = EventSender(ScriptedTransport())
    sender.start(interval=10)
    try:
        with pytest.raises(RuntimeError, match="already started"):
            sender.start(interval=10)
    finally:
        sender.close()


@pytest.mark.parametrize(
    "options",
    [
        {"max_buffered": 0},
        {"max_batch_events": 0},
        {"max_batch_events": 101},
        {"initial_backoff": 0},
        {"initial_backoff": 10, "max_backoff": 5},
    ],
)
def test_invalid_configuration_is_refused(options: dict[str, float]) -> None:
    with pytest.raises(ValueError, match="must"):
        EventSender(ScriptedTransport(), **options)  # type: ignore[arg-type]


def test_only_events_can_be_submitted() -> None:
    sender = EventSender(ScriptedTransport())

    with pytest.raises(TypeError, match=r"debuglens\.Event"):
        sender.submit({"name": "not an event"})  # type: ignore[arg-type]
