"""Event identifiers."""

import os
import time
from uuid import UUID

_TIMESTAMP_MASK = (1 << 48) - 1
_RAND_B_MASK = (1 << 62) - 1


def new_event_id() -> UUID:
    """Generate a new event identifier: a time-ordered UUIDv7 (RFC 9562).

    The first 48 bits hold the Unix time in milliseconds, so identifiers sort
    by creation time across milliseconds. The remaining bits are random
    (``os.urandom``); order within the same millisecond is not guaranteed.
    """
    unix_ms = time.time_ns() // 1_000_000
    random_bits = int.from_bytes(os.urandom(10), "big")
    rand_a = random_bits >> 68  # 12 bits
    rand_b = random_bits & _RAND_B_MASK  # 62 bits
    value = (unix_ms & _TIMESTAMP_MASK) << 80
    value |= 0x7 << 76  # version 7
    value |= rand_a << 64
    value |= 0b10 << 62  # RFC 9562 variant
    value |= rand_b
    return UUID(int=value)
