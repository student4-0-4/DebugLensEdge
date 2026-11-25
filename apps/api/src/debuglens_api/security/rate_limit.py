"""In-process token-bucket rate limiting."""

import threading
import time
from collections.abc import Callable


class TokenBucketLimiter:
    """Allows ``per_minute`` requests per key, with bursts of up to ten seconds' worth.

    Keys are authenticated device ids, so the number of buckets is bounded by
    the number of registered devices. State lives in the process: limits are
    per server process. Safe to use from several threads.
    """

    def __init__(self, *, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        """Create a limiter.

        Args:
            per_minute: Sustained number of requests allowed per key and minute.
            clock: Monotonic time source in seconds (replaceable in tests).

        Raises:
            ValueError: If ``per_minute`` is less than 1.
        """
        if per_minute < 1:
            raise ValueError("per_minute must be at least 1")
        self._rate = per_minute / 60.0
        self._capacity = max(1.0, per_minute / 6.0)
        self._clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def acquire(self, key: str) -> float | None:
        """Take one request from ``key``'s bucket.

        Returns:
            ``None`` if the request is allowed, otherwise the number of seconds
            until it would be. Refused requests use up nothing.
        """
        with self._lock:
            now = self._clock()
            tokens, updated = self._buckets.get(key, (self._capacity, now))
            tokens = min(self._capacity, tokens + (now - updated) * self._rate)
            if tokens >= 1.0:
                self._buckets[key] = (tokens - 1.0, now)
                return None
            self._buckets[key] = (tokens, now)
            return (1.0 - tokens) / self._rate
