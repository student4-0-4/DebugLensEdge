"""RFC 3339 timestamps as constrained by the event contract."""

from datetime import UTC, datetime, timedelta, timezone

from debuglens._limits import TIMESTAMP


def utc_now() -> datetime:
    """Return the current time as a timezone-aware UTC datetime."""
    return datetime.now(UTC)


def format_timestamp(value: datetime) -> str:
    """Render an aware datetime as RFC 3339, using ``Z`` for UTC.

    The shortest of second, millisecond, or microsecond precision that
    represents the value exactly is used, so timestamps read from events are
    written back unchanged.
    """
    if value.microsecond == 0:
        timespec = "seconds"
    elif value.microsecond % 1000 == 0:
        timespec = "milliseconds"
    else:
        timespec = "microseconds"
    text = value.isoformat(timespec=timespec)
    if value.utcoffset() == timedelta(0):
        text = text[: -len("+00:00")] + "Z"
    return text


def parse_timestamp(text: str) -> datetime:
    """Parse an RFC 3339 timestamp with an explicit offset.

    Fractions of a second beyond microseconds are truncated.

    Raises:
        ValueError: If ``text`` is not a valid timestamp for the contract.
    """
    match = TIMESTAMP.fullmatch(text)
    if match is None:
        raise ValueError(
            "must be an RFC 3339 timestamp with an explicit offset, "
            "for example 2026-01-31T12:00:00Z"
        )
    year, month, day, hour, minute, second, fraction, offset = match.groups()
    microsecond = int((fraction or "").ljust(6, "0")[:6])
    if offset == "Z":
        tzinfo: timezone = UTC
    else:
        sign = -1 if offset[0] == "-" else 1
        tzinfo = timezone(sign * timedelta(hours=int(offset[1:3]), minutes=int(offset[4:6])))
    try:
        return datetime(
            int(year),
            int(month),
            int(day),
            int(hour),
            int(minute),
            int(second),
            microsecond,
            tzinfo=tzinfo,
        )
    except ValueError as error:
        raise ValueError("is not a valid calendar date and time") from error
