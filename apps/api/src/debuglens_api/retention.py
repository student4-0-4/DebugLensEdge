"""Deleting expired events and audit entries (ADR-010, ADR-016).

Retention is set per event kind, in days, and is off for kinds without a
setting. Age counts from when the installation received an event, never from
the device's own clock. Audit entries have their own retention period, also
off unless set. Every run that deletes something records that in the audit
log.
"""

import asyncio
import logging
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Final, Protocol

from fastapi.concurrency import run_in_threadpool

from debuglens import EventKind
from debuglens_api.audit import RETENTION
from debuglens_api.storage.base import AuditAction, NewAuditEntry, StoreError, TargetKind

logger = logging.getLogger(__name__)

RETENTION_INTERVAL_SECONDS: Final = 3_600.0
"""How often the API deletes expired data (the first run is at startup)."""


class ExpiringStore(Protocol):
    """The part of a store that retention needs."""

    def delete_events_received_before(self, kind: EventKind, cutoff: datetime) -> int:
        """Delete events of ``kind`` received before ``cutoff``; return how many."""
        ...

    def record_audit(self, entry: NewAuditEntry) -> None:
        """Append an entry to the audit log."""
        ...

    def delete_audit_entries_before(self, cutoff: datetime, *, audit: NewAuditEntry) -> int:
        """Delete audit entries that occurred before ``cutoff``, recording that; how many."""
        ...


def delete_expired_events(
    store: ExpiringStore, retention_days: Mapping[EventKind, int], now: datetime
) -> dict[EventKind, int]:
    """Delete events older than their kind's retention period.

    If any were deleted, one audit entry records how many of each kind.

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
    if any(deleted.values()):
        store.record_audit(
            NewAuditEntry(
                occurred_at=now,
                actor=RETENTION,
                action=AuditAction.RETENTION_DELETE_EVENTS,
                target_kind=TargetKind.EVENTS,
                details={kind.value: count for kind, count in deleted.items()},
            )
        )
    return deleted


def delete_expired_audit_entries(store: ExpiringStore, retention_days: int, now: datetime) -> int:
    """Delete audit entries older than ``retention_days``; the deletion is recorded.

    Returns:
        How many entries were deleted.
    """
    deleted = store.delete_audit_entries_before(
        now - timedelta(days=retention_days),
        audit=NewAuditEntry(
            occurred_at=now,
            actor=RETENTION,
            action=AuditAction.RETENTION_DELETE_AUDIT_ENTRIES,
            target_kind=TargetKind.AUDIT_LOG,
            details={"retention_days": retention_days},
        ),
    )
    if deleted:
        logger.info(
            "expired audit entries deleted",
            extra={"deleted": deleted, "retention_days": retention_days},
        )
    return deleted


def delete_expired(
    store: ExpiringStore,
    retention_days: Mapping[EventKind, int],
    audit_retention_days: int | None,
    now: datetime,
) -> None:
    """One retention run: expired events, then expired audit entries."""
    delete_expired_events(store, retention_days, now)
    if audit_retention_days is not None:
        delete_expired_audit_entries(store, audit_retention_days, now)


async def run_retention(
    store: ExpiringStore,
    retention_days: Mapping[EventKind, int],
    *,
    audit_retention_days: int | None = None,
    interval: float = RETENTION_INTERVAL_SECONDS,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> None:
    """Delete expired data now and then every ``interval`` seconds, until cancelled.

    A failed run is logged and retried at the next interval.
    """
    while True:
        try:
            await run_in_threadpool(
                delete_expired, store, retention_days, audit_retention_days, clock()
            )
        except StoreError:
            logger.exception("deleting expired data failed; retrying at the next interval")
        await asyncio.sleep(interval)
