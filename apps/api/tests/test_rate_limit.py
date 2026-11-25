"""Per-device token-bucket rate limiting."""

import pytest

from debuglens_api.security.rate_limit import TokenBucketLimiter


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def test_a_burst_of_a_sixth_of_the_per_minute_limit_is_allowed(clock: FakeClock) -> None:
    limiter = TokenBucketLimiter(per_minute=60, clock=clock)

    assert [limiter.acquire("node-1") for _ in range(10)] == [None] * 10
    assert limiter.acquire("node-1") == pytest.approx(1.0)


def test_requests_become_available_at_the_configured_rate(clock: FakeClock) -> None:
    limiter = TokenBucketLimiter(per_minute=120, clock=clock)
    for _ in range(20):
        assert limiter.acquire("node-1") is None

    assert limiter.acquire("node-1") == pytest.approx(0.5)
    clock.now += 0.25
    assert limiter.acquire("node-1") == pytest.approx(0.25)
    clock.now += 0.25
    assert limiter.acquire("node-1") is None
    assert limiter.acquire("node-1") == pytest.approx(0.5)


def test_refused_requests_use_up_nothing(clock: FakeClock) -> None:
    limiter = TokenBucketLimiter(per_minute=60, clock=clock)
    for _ in range(10):
        limiter.acquire("node-1")

    waits = [limiter.acquire("node-1") for _ in range(5)]

    assert waits == pytest.approx([1.0] * 5)
    clock.now += 1.0
    assert limiter.acquire("node-1") is None


def test_idle_time_never_allows_more_than_one_burst(clock: FakeClock) -> None:
    limiter = TokenBucketLimiter(per_minute=60, clock=clock)
    assert limiter.acquire("node-1") is None
    clock.now += 3_600.0

    allowed = sum(limiter.acquire("node-1") is None for _ in range(50))

    assert allowed == 10


def test_devices_are_limited_independently(clock: FakeClock) -> None:
    limiter = TokenBucketLimiter(per_minute=6, clock=clock)

    assert limiter.acquire("node-1") is None
    assert limiter.acquire("node-1") is not None
    assert limiter.acquire("node-2") is None


def test_a_limit_below_six_per_minute_still_allows_single_requests(clock: FakeClock) -> None:
    limiter = TokenBucketLimiter(per_minute=1, clock=clock)

    assert limiter.acquire("node-1") is None
    assert limiter.acquire("node-1") == pytest.approx(60.0)
    clock.now += 60.0
    assert limiter.acquire("node-1") is None


@pytest.mark.parametrize("per_minute", [0, -1])
def test_the_limit_must_be_positive(per_minute: int) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        TokenBucketLimiter(per_minute=per_minute)
