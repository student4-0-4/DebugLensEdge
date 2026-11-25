"""Event batches: the request body of ``POST /api/v1/events``.

A batch is a JSON object with a single member, ``events``, holding 1 to
:data:`MAX_BATCH_EVENTS` events, at most :data:`MAX_BATCH_BYTES` in total.
The SDK's sender writes batches with :func:`encode_batch`; the API reads them
with :func:`decode_batch`, so both sides share one implementation.
"""

from collections.abc import Sequence
from typing import Final

from debuglens._errors import EventValidationError, ValidationIssue
from debuglens._events import Event, decode_untrusted_json
from debuglens._validation import IssueCollector, child

MAX_BATCH_EVENTS: Final = 100
"""Maximum number of events in one batch."""

MAX_BATCH_BYTES: Final = 1_048_576
"""Maximum size of one batch serialized as UTF-8 encoded JSON."""

BATCH_ENVELOPE_BYTES: Final = len(b'{"events":[]}')
"""Size of the batch wrapper around the comma-separated events."""


def encode_batch(events: Sequence[Event]) -> bytes:
    """Serialize events as a batch request body: ``{"events": [...]}``.

    Raises:
        ValueError: If the batch is empty, holds more than
            :data:`MAX_BATCH_EVENTS` events, or exceeds :data:`MAX_BATCH_BYTES`.
    """
    if not events:
        raise ValueError("a batch must contain at least one event")
    if len(events) > MAX_BATCH_EVENTS:
        raise ValueError(f"a batch must contain at most {MAX_BATCH_EVENTS} events")
    body = ('{"events":[' + ",".join(event.to_json() for event in events) + "]}").encode()
    if len(body) > MAX_BATCH_BYTES:
        raise ValueError(f"a batch must not exceed {MAX_BATCH_BYTES} bytes")
    return body


def decode_batch(data: str | bytes | bytearray) -> list[Event | EventValidationError]:
    """Decode an untrusted batch into one result per event, in order.

    Each element is either a valid :class:`Event` or the
    :class:`EventValidationError` explaining why it is invalid, with issue
    paths relative to the whole batch (for example ``/events/2/name``).

    Raises:
        EventValidationError: If the batch itself is unusable: too large, not
            JSON, not an object, or without 1 to :data:`MAX_BATCH_EVENTS` events.
    """
    document = decode_untrusted_json(data, limit=MAX_BATCH_BYTES)
    if not isinstance(document, dict):
        raise EventValidationError([ValidationIssue("", "a batch must be a JSON object")])
    issues = IssueCollector()
    for key in document:
        if key != "events":
            issues.add(child("", key), "is not defined by the batch format")
    events = document.get("events")
    if "events" not in document:
        issues.add("/events", "is required")
    elif not isinstance(events, list):
        issues.add("/events", "must be an array of events")
    elif not 1 <= len(events) <= MAX_BATCH_EVENTS:
        issues.add("/events", f"must contain between 1 and {MAX_BATCH_EVENTS} events")
    issues.raise_if_any()

    results: list[Event | EventValidationError] = []
    for index, item in enumerate(events if isinstance(events, list) else []):
        try:
            results.append(Event.from_dict(item))
        except EventValidationError as error:
            prefix = f"/events/{index}"
            results.append(
                EventValidationError(
                    ValidationIssue(prefix + issue.path, issue.message) for issue in error.issues
                )
            )
    return results
