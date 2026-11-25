"""Deleting expired events (ADR-010).

Retention is set per event kind, in days, and is off for kinds without a
setting. Age counts from when the installation received an event, never from
the device's own clock.
"""

import asyncio
import logging
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Final, Protocol

from fastapi.concurrency import run_in_threadpool

from debuglens import EventKind
from debuglens_api.storage.base import StoreError

logger = logging.getLogger(__name__)

RETENTION_INTERVAL_SECONDS: Final = 3_600.0
"""How often the API deletes expired events (the first run is at startup)."""


class ExpiringEventStore(Protocol):
    """The part of an event store that retention needs."""

    def delete_events_received_before(self, kind: EventKind, cutoff: datetime) -> int:
        """Delete events of ``kind`` received before ``cutoff``; return how many."""
        ...


def delete_expired_events(
    store: ExpiringEventStore, retention_days: Mapping[EventKind, int], now: datetime
) -> dict[EventKind, int]:
    """Delete events older than their kind's retention period.

    Returns:
        How many events of each kind with a retention period were deleted.
    """
    deleted: dict[EventKind, int] = {}
    for kind, days in retention_days.items():
        count = store.delete_events_received_before(kind, now - timedelta(days=days))
        deleted[kind] = count
        if count:
            logger.info(
                "expired events deleted",
                extra={"kind": kind.value, "deleted": count, "retention_days": days},
            )
    return deleted


async def run_retention(
    store: ExpiringEventStore,
    retention_days: Mapping[EventKind, int],
    *,
    interval: float = RETENTION_INTERVAL_SECONDS,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> None:
    """Delete expired events now and then every ``interval`` seconds, until cancelled.

    A failed run is logged and retried at the next interval.
    """
    while True:
        try:
            await run_in_threadpool(delete_expired_events, store, retention_days, clock())
        except StoreError:
            logger.exception("deleting expired events failed; retrying at the next interval")
        await asyncio.sleep(interval)
