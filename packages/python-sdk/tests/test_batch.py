"""Batches: the request body of POST /api/v1/events."""

import json

import pytest

from debuglens import (
    MAX_BATCH_BYTES,
    MAX_BATCH_EVENTS,
    Event,
    EventValidationError,
    Source,
    TelemetryPayload,
    decode_batch,
    encode_batch,
)


def make_event(value: float = 21.7) -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id="node-1"),
        payload=TelemetryPayload(metric="temperature", value=value),
    )


def test_batches_are_compact_json_objects() -> None:
    events = [make_event(1), make_event(2)]

    body = encode_batch(events)

    assert json.loads(body) == {"events": [event.to_dict() for event in events]}
    assert body.startswith(b'{"events":[{')


def test_batches_round_trip() -> None:
    events = [make_event(index) for index in range(3)]

    assert decode_batch(encode_batch(events)) == events


@pytest.mark.parametrize(
    ("count", "message"),
    [(0, "at least one event"), (MAX_BATCH_EVENTS + 1, "at most 100 events")],
)
def test_batch_size_limits_are_enforced_when_encoding(count: int, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        encode_batch([make_event()] * count)


def test_batch_byte_limit_is_enforced_when_encoding() -> None:
    big = Event(
        name="sensor.dump",
        source=Source(device_id="node-1"),
        payload=TelemetryPayload(metric="size", value=1),
        attributes={f"part_{index:02}": "x" * 1000 for index in range(60)},
    )

    with pytest.raises(ValueError, match=f"must not exceed {MAX_BATCH_BYTES} bytes"):
        encode_batch([big] * 20)


def test_invalid_events_are_reported_per_item_with_batch_paths() -> None:
    valid = make_event().to_dict()
    invalid = {**valid, "name": "Bad Name"}
    body = json.dumps({"events": [valid, invalid]})

    first, second = decode_batch(body)

    assert isinstance(first, Event)
    assert isinstance(second, EventValidationError)
    assert [issue.path for issue in second.issues] == ["/events/1/name"]


@pytest.mark.parametrize(
    ("body", "path"),
    [
        ("[]", ""),
        ("{}", "/events"),
        ('{"events": {}}', "/events"),
        ('{"events": []}', "/events"),
        ('{"events": [1], "device": "x"}', "/device"),
        (json.dumps({"events": [{}] * (MAX_BATCH_EVENTS + 1)}), "/events"),
        ('{"events": [], "events": []}', ""),
        ("not json", ""),
    ],
)
def test_unusable_batches_are_rejected_as_a_whole(body: str, path: str) -> None:
    with pytest.raises(EventValidationError) as excinfo:
        decode_batch(body)

    assert path in {issue.path for issue in excinfo.value.issues}


def test_oversized_batches_are_rejected_before_parsing() -> None:
    with pytest.raises(EventValidationError, match=f"must not exceed {MAX_BATCH_BYTES} bytes"):
        decode_batch(b" " * (MAX_BATCH_BYTES + 1))
