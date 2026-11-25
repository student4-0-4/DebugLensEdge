"""The forwarder: classification, batching, retries, and acknowledgement order."""

import logging
import random
from collections.abc import Callable, Sequence

import pytest
from mqtt_testing import RecordingTransport, events_topic, make_event

from debuglens import (
    MAX_BATCH_BYTES,
    MAX_BATCH_EVENTS,
    MAX_EVENT_BYTES,
    DeliveryError,
    DeliveryErrorKind,
    DeliveryResult,
    Event,
    Source,
    TelemetryPayload,
    Transport,
    encode_batch,
)
from debuglens_mqtt_bridge.forwarder import Forwarder, Outcome, device_id_from_topic

PREFIX = "debuglens/v1"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


class Acks:
    """Hands out acknowledgement callbacks and records which were called, in order."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, name: str) -> Callable[[], None]:
        return lambda: self.calls.append(name)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def acks() -> Acks:
    return Acks()


def make_forwarder(clock: FakeClock, **transports: Transport) -> Forwarder:
    return Forwarder(
        {device_id.replace("_", "-"): transport for device_id, transport in transports.items()},
        topic_prefix=PREFIX,
        clock=clock,
        rng=random.Random(7),
    )


def acknowledge(forwarder: Forwarder) -> None:
    for ack in forwarder.take_acks():
        ack()


def unavailable(retry_after: float | None = None, status: int = 503) -> DeliveryError:
    return DeliveryError(
        "the API is temporarily unavailable",
        kind=DeliveryErrorKind.UNAVAILABLE,
        status=status,
        retry_after=retry_after,
    )


def misconfigured(status: int) -> DeliveryError:
    return DeliveryError("refused", kind=DeliveryErrorKind.MISCONFIGURED, status=status)


# -- topics -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("topic", "device_id"),
    [
        ("debuglens/v1/node-1/events", "node-1"),
        ("debuglens/v1/plant/line-2/events", "plant/line-2"),
        ("debuglens/v1/events", None),
        ("debuglens/v1//events", None),
        ("debuglens/v1/node-1/events/extra", None),
        ("debuglens/v1/node-1/status", None),
        ("debuglens/v2/node-1/events", None),
        ("other/debuglens/v1/node-1/events", None),
    ],
)
def test_device_ids_are_taken_from_events_topics(topic: str, device_id: str | None) -> None:
    assert device_id_from_topic(topic, PREFIX) == device_id


# -- forwarding and acknowledging -------------------------------------------


def test_events_are_acknowledged_only_after_the_api_stored_them(
    clock: FakeClock, acks: Acks
) -> None:
    transport = RecordingTransport()
    forwarder = make_forwarder(clock, node_1=transport)
    events = [make_event("node-1", value) for value in (20.0, 21.0)]
    for number, event in enumerate(events):
        forwarder.accept(events_topic("node-1"), event.to_json().encode(), acks(f"m{number}"))

    acknowledge(forwarder)
    assert acks.calls == []

    forwarder.forward()
    acknowledge(forwarder)

    assert acks.calls == ["m0", "m1"]
    assert transport.batches == [events]
    assert forwarder.counts == {Outcome.FORWARDED: 2}
    assert forwarder.unacknowledged == 0


def test_acknowledgements_keep_the_arrival_order_across_devices(
    clock: FakeClock, acks: Acks
) -> None:
    slow, fast = RecordingTransport(), RecordingTransport()
    slow.failures.append(unavailable())
    forwarder = make_forwarder(clock, node_1=slow, node_2=fast)
    forwarder.accept(events_topic("node-1"), make_event("node-1").to_json().encode(), acks("first"))
    forwarder.accept(
        events_topic("node-2"), make_event("node-2").to_json().encode(), acks("second")
    )

    forwarder.forward()
    acknowledge(forwarder)

    assert fast.stored_ids  # node-2 was delivered ...
    assert acks.calls == []  # ... but its acknowledgement waits for the older message

    clock.now += 60.0
    forwarder.forward()
    acknowledge(forwarder)

    assert acks.calls == ["first", "second"]


def test_device_ids_may_contain_slashes(clock: FakeClock, acks: Acks) -> None:
    transport = RecordingTransport()
    forwarder = Forwarder({"plant/line-2": transport}, topic_prefix=PREFIX, clock=clock)
    event = make_event("plant/line-2")

    forwarder.accept(events_topic("plant/line-2"), event.to_json().encode(), acks("m"))
    forwarder.forward()
    acknowledge(forwarder)

    assert acks.calls == ["m"]
    assert transport.stored_ids == [event.event_id]


@pytest.mark.parametrize(
    ("topic", "payload", "outcome"),
    [
        ("debuglens/v1/node-1/status", None, Outcome.IGNORED_TOPIC),
        ("elsewhere/node-1/events", None, Outcome.IGNORED_TOPIC),
        ("debuglens/v1/not a device/events", None, Outcome.INVALID_TOPIC),
        ("debuglens/v1/node-9/events", None, Outcome.UNKNOWN_DEVICE),
        ("debuglens/v1/node-1/events", b"not json", Outcome.INVALID_EVENT),
        ("debuglens/v1/node-1/events", b'{"name": "sensor.temperature"}', Outcome.INVALID_EVENT),
        ("debuglens/v1/node-1/events", b" " * (MAX_EVENT_BYTES + 1), Outcome.INVALID_EVENT),
        ("debuglens/v1/node-1/events", b"\xff\xfe", Outcome.INVALID_EVENT),
        ("debuglens/v1/node-1/events", "node-2", Outcome.WRONG_DEVICE),
    ],
)
def test_messages_that_cannot_succeed_are_acknowledged_without_contacting_the_api(
    clock: FakeClock, acks: Acks, topic: str, payload: bytes | str | None, outcome: Outcome
) -> None:
    transport = RecordingTransport()
    forwarder = make_forwarder(clock, node_1=transport)
    if payload is None:
        payload = make_event("node-1").to_json().encode()
    elif isinstance(payload, str):  # a valid event of another device
        payload = make_event(payload).to_json().encode()

    forwarder.accept(topic, payload, acks("m"))
    forwarder.forward()
    acknowledge(forwarder)

    assert acks.calls == ["m"]
    assert transport.batches == []
    assert forwarder.counts == {outcome: 1}


def test_messages_without_acknowledgement_qos0_are_handled(clock: FakeClock) -> None:
    transport = RecordingTransport()
    forwarder = make_forwarder(clock, node_1=transport)

    forwarder.accept(events_topic("node-1"), make_event("node-1").to_json().encode(), None)
    forwarder.forward()

    assert forwarder.take_acks() == []
    assert forwarder.unacknowledged == 0
    assert len(transport.stored_ids) == 1


# -- batching ---------------------------------------------------------------


def test_batches_hold_at_most_the_maximum_number_of_events(clock: FakeClock, acks: Acks) -> None:
    transport = RecordingTransport()
    forwarder = make_forwarder(clock, node_1=transport)
    for number in range(150):
        event = make_event("node-1", float(number))
        forwarder.accept(events_topic("node-1"), event.to_json().encode(), acks(str(number)))

    forwarder.forward()
    forwarder.forward()
    acknowledge(forwarder)

    assert [len(batch) for batch in transport.batches] == [MAX_BATCH_EVENTS, 50]
    assert acks.calls == [str(number) for number in range(150)]


def test_batches_stay_within_the_size_limit(clock: FakeClock, acks: Acks) -> None:
    transport = RecordingTransport()
    forwarder = make_forwarder(clock, node_1=transport)
    for number in range(60):
        event = Event(
            name="sensor.temperature",
            source=Source(device_id="node-1"),
            payload=TelemetryPayload(metric="temperature", value=float(number)),
            attributes={f"note.n{index:02d}": "x" * 1000 for index in range(20)},
        )
        forwarder.accept(events_topic("node-1"), event.to_json().encode(), acks(str(number)))

    while forwarder.seconds_until_due() is not None:
        forwarder.forward()

    assert len(transport.batches) == 2
    assert sum(len(batch) for batch in transport.batches) == 60
    for batch in transport.batches:
        assert len(encode_batch(batch)) <= MAX_BATCH_BYTES  # raises if it were too large


# -- failures ---------------------------------------------------------------


def test_messages_stay_unacknowledged_while_the_api_is_unavailable(
    clock: FakeClock, acks: Acks
) -> None:
    transport = RecordingTransport()
    transport.failures.extend([unavailable(), unavailable()])
    forwarder = make_forwarder(clock, node_1=transport)
    forwarder.accept(events_topic("node-1"), make_event("node-1").to_json().encode(), acks("m"))

    forwarder.forward()
    first_wait = forwarder.seconds_until_due()
    forwarder.forward()  # not due yet: nothing is sent

    assert first_wait is not None
    assert 0.5 <= first_wait <= 1.0
    assert len(transport.batches) == 1
    clock.now += first_wait
    forwarder.forward()
    second_wait = forwarder.seconds_until_due()
    assert second_wait is not None
    assert 1.0 <= second_wait <= 2.0
    acknowledge(forwarder)
    assert acks.calls == []

    clock.now += second_wait
    forwarder.forward()
    acknowledge(forwarder)

    assert acks.calls == ["m"]
    assert len(transport.batches) == 3


def test_retry_after_is_honored_up_to_the_maximum_backoff(clock: FakeClock) -> None:
    transport = RecordingTransport()
    transport.failures.extend([unavailable(retry_after=30.0, status=429), unavailable(3_600.0)])
    forwarder = make_forwarder(clock, node_1=transport)
    forwarder.accept(events_topic("node-1"), make_event("node-1").to_json().encode(), None)

    forwarder.forward()
    assert forwarder.seconds_until_due() == pytest.approx(30.0)

    clock.now += 30.0
    forwarder.forward()
    assert forwarder.seconds_until_due() == pytest.approx(60.0)


@pytest.mark.parametrize("status", [404, 405, 415, 302])
def test_a_wrong_api_url_is_retried_rather_than_dropping_messages(
    clock: FakeClock, acks: Acks, status: int
) -> None:
    transport = RecordingTransport()
    transport.failures.append(misconfigured(status))
    forwarder = make_forwarder(clock, node_1=transport)
    forwarder.accept(events_topic("node-1"), make_event("node-1").to_json().encode(), acks("m"))

    forwarder.forward()
    acknowledge(forwarder)

    assert acks.calls == []
    assert forwarder.seconds_until_due() is not None


def test_a_refused_token_drops_only_that_devices_messages(
    clock: FakeClock, acks: Acks, caplog: pytest.LogCaptureFixture
) -> None:
    refused, accepted = RecordingTransport(), RecordingTransport()
    refused.failures.append(misconfigured(401))
    forwarder = make_forwarder(clock, node_1=refused, node_2=accepted)
    forwarder.accept(events_topic("node-1"), make_event("node-1").to_json().encode(), acks("a"))
    forwarder.accept(events_topic("node-2"), make_event("node-2").to_json().encode(), acks("b"))

    with caplog.at_level(logging.WARNING):
        forwarder.forward()
    acknowledge(forwarder)

    assert acks.calls == ["a", "b"]
    assert forwarder.counts == {Outcome.TOKEN_REFUSED: 1, Outcome.FORWARDED: 1}
    [record] = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert vars(record)["device_id"] == "node-1"
    assert vars(record)["reason"] == "token_refused"


def test_a_batch_refused_as_a_whole_is_dropped(clock: FakeClock, acks: Acks) -> None:
    transport = RecordingTransport()
    transport.failures.append(
        DeliveryError("rejected", kind=DeliveryErrorKind.REJECTED, status=422)
    )
    forwarder = make_forwarder(clock, node_1=transport)
    forwarder.accept(events_topic("node-1"), make_event("node-1").to_json().encode(), acks("m"))

    forwarder.forward()
    acknowledge(forwarder)

    assert acks.calls == ["m"]
    assert forwarder.counts == {Outcome.BATCH_REFUSED: 1}


def test_events_the_api_rejects_or_reports_as_conflicts_are_acknowledged(
    clock: FakeClock, acks: Acks
) -> None:
    transport = RecordingTransport()
    rejected = make_event("node-1", 1.0)
    transport.rejected_ids.add(rejected.event_id)
    stored = make_event("node-1", 2.0)
    forwarder = make_forwarder(clock, node_1=transport)
    for name, event in (("rejected", rejected), ("stored", stored)):
        forwarder.accept(events_topic("node-1"), event.to_json().encode(), acks(name))

    forwarder.forward()
    acknowledge(forwarder)

    assert acks.calls == ["rejected", "stored"]
    assert forwarder.counts == {Outcome.REJECTED: 1, Outcome.FORWARDED: 1}


def test_redelivered_events_are_duplicates_not_new_events(clock: FakeClock, acks: Acks) -> None:
    transport = RecordingTransport()
    forwarder = make_forwarder(clock, node_1=transport)
    payload = make_event("node-1").to_json().encode()

    for name in ("original", "redelivered"):
        forwarder.accept(events_topic("node-1"), payload, acks(name))
        forwarder.forward()
        acknowledge(forwarder)

    assert acks.calls == ["original", "redelivered"]
    assert len(transport.stored_ids) == 1
    assert forwarder.counts == {Outcome.FORWARDED: 2}


# -- lost connections -------------------------------------------------------


def test_a_lost_connection_forgets_unacknowledged_messages(clock: FakeClock, acks: Acks) -> None:
    transport = RecordingTransport()
    forwarder = make_forwarder(clock, node_1=transport)
    forwarder.accept(events_topic("node-1"), make_event("node-1").to_json().encode(), acks("m"))
    forwarder.accept(events_topic("node-9"), b"{}", acks("dropped"))

    forwarder.reset()
    forwarder.forward()
    acknowledge(forwarder)

    assert acks.calls == []
    assert transport.batches == []
    assert forwarder.unacknowledged == 0


class ResettingTransport(RecordingTransport):
    """Loses the broker connection while a batch is on its way to the API."""

    def __init__(self, fail: bool) -> None:
        super().__init__()
        self.forwarder: Forwarder | None = None
        self.fail = fail

    def send(self, events: Sequence[Event], /) -> list[DeliveryResult]:
        assert self.forwarder is not None
        self.forwarder.reset()
        if self.fail:
            raise unavailable()
        return super().send(events)


@pytest.mark.parametrize("fail", [False, True])
def test_batches_in_flight_during_a_reconnect_are_neither_acknowledged_nor_retried(
    clock: FakeClock, acks: Acks, fail: bool
) -> None:
    transport = ResettingTransport(fail)
    forwarder = make_forwarder(clock, node_1=transport)
    transport.forwarder = forwarder
    forwarder.accept(events_topic("node-1"), make_event("node-1").to_json().encode(), acks("m"))

    forwarder.forward()
    acknowledge(forwarder)

    assert acks.calls == []
    assert forwarder.unacknowledged == 0
    assert forwarder.seconds_until_due() is None  # the broker redelivers it instead


# -- logging ----------------------------------------------------------------


def test_dropped_messages_are_logged_at_most_once_per_interval(
    clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    forwarder = make_forwarder(clock, node_1=RecordingTransport())

    with caplog.at_level(logging.WARNING):
        for _ in range(50):
            forwarder.accept(events_topic("node-1"), b"not json", None)
        clock.now += 60.0
        forwarder.accept(events_topic("node-1"), b"not json", None)

    records = [r for r in caplog.records if r.name == "debuglens_mqtt_bridge.forwarder"]
    assert len(records) == 2
    assert "suppressed" not in vars(records[0])
    assert vars(records[1])["suppressed"] == 49
    assert forwarder.counts == {Outcome.INVALID_EVENT: 51}


def test_logs_never_contain_payloads(clock: FakeClock, caplog: pytest.LogCaptureFixture) -> None:
    forwarder = make_forwarder(clock, node_1=RecordingTransport())
    secret_event = Event(
        name="sensor.temperature",
        source=Source(device_id="node-1"),
        payload=TelemetryPayload(metric="temperature", value=1.0),
        attributes={"note": "canary-content"},
    )

    with caplog.at_level(logging.DEBUG):
        forwarder.accept(events_topic("node-1"), b'{"canary-content": true}', None)
        forwarder.accept(events_topic("node-1"), secret_event.to_json().encode(), None)
        forwarder.accept("debuglens/v1/canary content/events", b"{}", None)
        forwarder.forward()

    rendered = "\n".join(f"{r.getMessage()} {vars(r)}" for r in caplog.records)
    assert "canary" not in rendered
    assert "events forwarded" in rendered


def test_an_idle_forwarder_has_nothing_due(clock: FakeClock) -> None:
    forwarder = make_forwarder(clock, node_1=RecordingTransport())

    assert forwarder.seconds_until_due() is None


@pytest.mark.parametrize(("initial", "maximum"), [(0.0, 1.0), (2.0, 1.0)])
def test_the_backoff_must_be_positive_and_ordered(initial: float, maximum: float) -> None:
    with pytest.raises(ValueError, match="backoff"):
        Forwarder({}, topic_prefix=PREFIX, initial_backoff=initial, max_backoff=maximum)
