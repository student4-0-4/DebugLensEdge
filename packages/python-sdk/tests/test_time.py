"""RFC 3339 timestamp rendering and parsing."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from debuglens._time import format_timestamp, parse_timestamp

PLUS_ONE = timezone(timedelta(hours=1))
MINUS_FIVE_THIRTY = timezone(-timedelta(hours=5, minutes=30))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (datetime(2026, 11, 24, 10, 15, 30, tzinfo=UTC), "2026-11-24T10:15:30Z"),
        (datetime(2026, 11, 24, 10, 15, 30, 120_000, tzinfo=UTC), "2026-11-24T10:15:30.120Z"),
        (
            datetime(2026, 11, 24, 10, 15, 30, 123_456, tzinfo=UTC),
            "2026-11-24T10:15:30.123456Z",
        ),
        (datetime(2026, 11, 24, 10, 15, 30, tzinfo=PLUS_ONE), "2026-11-24T10:15:30+01:00"),
        (
            datetime(2026, 11, 24, 10, 15, 30, tzinfo=MINUS_FIVE_THIRTY),
            "2026-11-24T10:15:30-05:30",
        ),
    ],
)
def test_timestamps_use_the_shortest_exact_precision(value: datetime, expected: str) -> None:
    assert format_timestamp(value) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-11-24T10:15:30Z", datetime(2026, 11, 24, 10, 15, 30, tzinfo=UTC)),
        ("2026-11-24T10:15:30.5Z", datetime(2026, 11, 24, 10, 15, 30, 500_000, tzinfo=UTC)),
        (
            "2026-11-24T10:15:30.123456789Z",
            datetime(2026, 11, 24, 10, 15, 30, 123_456, tzinfo=UTC),
        ),
        ("2026-11-24T10:15:30+01:00", datetime(2026, 11, 24, 10, 15, 30, tzinfo=PLUS_ONE)),
        (
            "2026-11-24T10:15:30-05:30",
            datetime(2026, 11, 24, 10, 15, 30, tzinfo=MINUS_FIVE_THIRTY),
        ),
    ],
)
def test_rfc3339_timestamps_are_parsed(text: str, expected: datetime) -> None:
    parsed = parse_timestamp(text)

    assert parsed == expected
    assert parsed.utcoffset() == expected.utcoffset()


@pytest.mark.parametrize(
    "text",
    [
        "2026-11-24T10:15:30",  # no offset
        "2026-11-24 10:15:30Z",  # space separator
        "2026-11-24t10:15:30z",  # lowercase designators
        "2026-11-24T24:00:00Z",  # hour out of range
        "2026-11-24T10:15:60Z",  # leap second
        "2026-13-01T00:00:00Z",  # month out of range
        "2026-02-30T00:00:00Z",  # not a calendar date
        "2026-11-24T10:15:30.1234567890Z",  # more than nine fraction digits
        "2026-11-24T10:15:30+24:00",  # offset out of range
        "٢٠٢٦-11-24T10:15:30Z",  # non-ASCII digits
        "yesterday",
    ],
)
def test_invalid_timestamps_are_rejected(text: str) -> None:
    with pytest.raises(ValueError, match=r"RFC 3339|calendar"):
        parse_timestamp(text)


def test_formatting_and_parsing_round_trip() -> None:
    value = datetime(2026, 1, 31, 23, 59, 59, 999_999, tzinfo=MINUS_FIVE_THIRTY)

    assert parse_timestamp(format_timestamp(value)) == value
