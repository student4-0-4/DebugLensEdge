"""Event identifiers: time-ordered UUIDv7 (RFC 9562)."""

import time
from uuid import UUID

from debuglens import new_event_id


def test_event_ids_are_version_7_uuids_with_the_rfc_variant() -> None:
    event_id = new_event_id()

    assert isinstance(event_id, UUID)
    assert event_id.version == 7
    assert (event_id.int >> 62) & 0b11 == 0b10


def test_event_ids_embed_the_creation_time_in_milliseconds() -> None:
    before = time.time_ns() // 1_000_000
    event_id = new_event_id()
    after = time.time_ns() // 1_000_000

    assert before <= event_id.int >> 80 <= after


def test_event_ids_are_unique() -> None:
    assert len({new_event_id() for _ in range(10_000)}) == 10_000


def test_event_ids_sort_by_creation_time_across_milliseconds() -> None:
    first = new_event_id()
    time.sleep(0.005)
    second = new_event_id()

    assert str(first) < str(second)
