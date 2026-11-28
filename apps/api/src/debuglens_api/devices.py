"""Device registration and authentication.

Tokens are created here and leave the service only once, when they are
issued. Storage only ever sees their hashes. Every change is recorded in the
audit log, in the same transaction (ADR-016); devices are managed only with
commands on the API host, so the actor is the host account by default.
"""

from datetime import UTC, datetime

from debuglens import EventValidationError, Source
from debuglens_api.audit import host_actor
from debuglens_api.security.tokens import hash_device_token, is_well_formed_token, new_device_token
from debuglens_api.storage.base import (
    Actor,
    AuditAction,
    Device,
    DeviceDeletion,
    DeviceStore,
    NewAuditEntry,
    TargetKind,
)


def validate_device_id(device_id: str) -> None:
    """Check a device id against the event contract's identifier rules.

    Raises:
        ValueError: With the rule the id violates.
    """
    try:
        Source(device_id=device_id, sdk=None)
    except EventValidationError as error:
        raise ValueError(f"invalid device id: {error.issues[0].message}") from None


def _entry(
    action: AuditAction, device_id: str, actor: Actor | None, now: datetime
) -> NewAuditEntry:
    return NewAuditEntry(
        occurred_at=now,
        actor=host_actor() if actor is None else actor,
        action=action,
        target_kind=TargetKind.DEVICE,
        target=device_id,
    )


def register_device(store: DeviceStore, device_id: str, *, actor: Actor | None = None) -> str:
    """Register a device and return its new token (shown to the operator once).

    Raises:
        ValueError: If the device id is invalid.
        DeviceExistsError: If the device is already registered.
    """
    validate_device_id(device_id)
    token = new_device_token()
    now = datetime.now(UTC)
    store.add_device(
        device_id,
        hash_device_token(token),
        now,
        audit=_entry(AuditAction.DEVICE_REGISTER, device_id, actor, now),
    )
    return token


def rotate_device_token(store: DeviceStore, device_id: str, *, actor: Actor | None = None) -> str:
    """Issue a new token for a device; the old token stops working immediately.

    Rotation also re-enables a revoked device.

    Raises:
        UnknownDeviceError: If the device is not registered.
    """
    token = new_device_token()
    now = datetime.now(UTC)
    store.replace_token(
        device_id,
        hash_device_token(token),
        now,
        audit=_entry(AuditAction.DEVICE_ROTATE_TOKEN, device_id, actor, now),
    )
    return token


def revoke_device(store: DeviceStore, device_id: str, *, actor: Actor | None = None) -> None:
    """Disable a device's token. Its stored events are kept.

    Raises:
        UnknownDeviceError: If the device is not registered.
    """
    now = datetime.now(UTC)
    store.revoke_device(
        device_id, now, audit=_entry(AuditAction.DEVICE_REVOKE, device_id, actor, now)
    )


def delete_device(
    store: DeviceStore, device_id: str, *, actor: Actor | None = None
) -> DeviceDeletion:
    """Delete a device with its token, events, findings, and their incidents.

    Raises:
        UnknownDeviceError: If the device is not registered.
    """
    return store.delete_device(
        device_id,
        audit=_entry(AuditAction.DEVICE_DELETE, device_id, actor, datetime.now(UTC)),
    )


def authenticate_device(store: DeviceStore, token: str) -> Device | None:
    """Return the active device that holds ``token``, or None."""
    if not is_well_formed_token(token):
        return None
    return store.find_active_device(hash_device_token(token))
