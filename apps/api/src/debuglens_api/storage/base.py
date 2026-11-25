"""Storage ports: what the service needs from any storage backend."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Final, Protocol

from debuglens import Event, EventKind, Severity

_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)


def microseconds_since_epoch(value: datetime) -> int:
    """The stored form of an event time: whole microseconds since 1970-01-01 UTC.

    ``value`` must be timezone-aware.
    """
    return (value - _EPOCH) // timedelta(microseconds=1)


class StoreError(Exception):
    """A storage operation failed for a reason the caller can act on."""


class DeviceExistsError(StoreError):
    """The device id is already registered."""


class UnknownDeviceError(StoreError):
    """No device with this id is registered."""


class OperatorExistsError(StoreError):
    """The operator name is already registered."""


class UnknownOperatorError(StoreError):
    """No operator with this name is registered."""


class StoreOutcome(StrEnum):
    """What happened when storing one event."""

    STORED = "stored"
    DUPLICATE = "duplicate"
    CONFLICT = "conflict"


@dataclass(frozen=True, slots=True)
class Device:
    """A registered device. Its token is never stored, only a hash of it."""

    device_id: str
    created_at: datetime
    token_rotated_at: datetime | None
    revoked_at: datetime | None

    @property
    def active(self) -> bool:
        """Whether the device may send events."""
        return self.revoked_at is None


@dataclass(frozen=True, slots=True)
class DeviceSummary:
    """A registered device with what is stored for it."""

    device: Device
    event_count: int
    last_received_at: datetime | None


@dataclass(frozen=True, slots=True)
class Operator:
    """A registered operator. Its token is never stored, only a hash of it."""

    name: str
    created_at: datetime
    token_rotated_at: datetime | None
    revoked_at: datetime | None

    @property
    def active(self) -> bool:
        """Whether the operator may sign in."""
        return self.revoked_at is None


@dataclass(frozen=True, slots=True)
class EventPosition:
    """Where a page of events ended: the last event's occurrence time and id."""

    occurred_at_us: int
    event_id: str


@dataclass(frozen=True, slots=True)
class EventQuery:
    """Which stored events to list, newest ``occurred_at`` first.

    Attributes:
        device_id: Only events of this device.
        kind: Only events of this kind.
        severities: Only events with one of these severities.
        since_us: Only events that occurred at or after this time (microseconds
            since the Unix epoch).
        until_us: Only events that occurred before this time.
        after: Continue after this position (from the previous page).
        limit: Maximum number of events to return.
    """

    limit: int
    device_id: str | None = None
    kind: EventKind | None = None
    severities: frozenset[Severity] | None = None
    since_us: int | None = None
    until_us: int | None = None
    after: EventPosition | None = None


@dataclass(frozen=True, slots=True)
class StoredEvent:
    """An event as stored: its canonical v1 document and when it was received."""

    document: str
    received_at: datetime
    position: EventPosition


@dataclass(frozen=True, slots=True)
class EventPage:
    """One page of stored events and whether more follow."""

    events: list[StoredEvent]
    has_more: bool


class DeviceStore(Protocol):
    """Registered devices and the hashes of their tokens."""

    def add_device(self, device_id: str, token_hash: str, now: datetime) -> None:
        """Register a device. Raises :class:`DeviceExistsError`."""
        ...

    def replace_token(self, device_id: str, token_hash: str, now: datetime) -> None:
        """Store a new token hash and re-enable the device. Raises :class:`UnknownDeviceError`."""
        ...

    def revoke_device(self, device_id: str, now: datetime) -> None:
        """Disable a device's token. Raises :class:`UnknownDeviceError`."""
        ...

    def delete_device(self, device_id: str) -> int:
        """Delete a device and all its events; return how many events were deleted.

        Raises :class:`UnknownDeviceError`.
        """
        ...

    def list_devices(self) -> list[Device]:
        """All registered devices, ordered by id."""
        ...

    def device_summaries(self) -> list[DeviceSummary]:
        """All registered devices with their event counts, ordered by id."""
        ...

    def find_active_device(self, token_hash: str) -> Device | None:
        """The active device holding the token with this hash, if any."""
        ...


class OperatorStore(Protocol):
    """Registered operators and the hashes of their tokens."""

    def add_operator(self, name: str, token_hash: str, now: datetime) -> None:
        """Register an operator. Raises :class:`OperatorExistsError`."""
        ...

    def replace_operator_token(self, name: str, token_hash: str, now: datetime) -> None:
        """Store a new token hash and re-enable the operator.

        Raises :class:`UnknownOperatorError`.
        """
        ...

    def revoke_operator(self, name: str, now: datetime) -> None:
        """Disable an operator's token. Raises :class:`UnknownOperatorError`."""
        ...

    def list_operators(self) -> list[Operator]:
        """All registered operators, ordered by name."""
        ...

    def find_active_operator(self, token_hash: str) -> Operator | None:
        """The active operator holding the token with this hash, if any."""
        ...


class EventStore(Protocol):
    """Accepted events, stored once per event id."""

    def store_events(
        self, device_id: str, events: Sequence[Event], received_at: datetime
    ) -> list[StoreOutcome]:
        """Store events of one device atomically; return one outcome per event, in order.

        An event whose id is already stored is a duplicate if it was stored by
        the same device with identical content, and a conflict otherwise.
        """
        ...

    def count_events(self, device_id: str | None = None) -> int:
        """Number of stored events, optionally for one device."""
        ...

    def query_events(self, query: EventQuery) -> EventPage:
        """List stored events, newest ``occurred_at`` first (ties: highest event id first)."""
        ...

    def delete_events_received_before(self, kind: EventKind, cutoff: datetime) -> int:
        """Delete events of ``kind`` received before ``cutoff``; return how many."""
        ...


class Store(DeviceStore, OperatorStore, EventStore, Protocol):
    """A storage backend for devices, operators, and events, as used by the service."""

    def check(self) -> None:
        """Verify that the store can be used. Raises :class:`StoreError`."""
        ...

    def close(self) -> None:
        """Release the backend's resources."""
        ...
