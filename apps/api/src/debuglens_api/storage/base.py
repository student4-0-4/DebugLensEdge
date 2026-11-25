"""Storage ports: what the service needs from any storage backend."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from debuglens import Event


class StoreError(Exception):
    """A storage operation failed for a reason the caller can act on."""


class DeviceExistsError(StoreError):
    """The device id is already registered."""


class UnknownDeviceError(StoreError):
    """No device with this id is registered."""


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

    def list_devices(self) -> list[Device]:
        """All registered devices, ordered by id."""
        ...

    def find_active_device(self, token_hash: str) -> Device | None:
        """The active device holding the token with this hash, if any."""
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


class Store(DeviceStore, EventStore, Protocol):
    """A storage backend for devices and events, as used by the service."""

    def close(self) -> None:
        """Release the backend's resources."""
        ...
