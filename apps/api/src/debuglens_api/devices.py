"""Device registration and authentication.

Tokens are created here and leave the service only once, when they are
issued. Storage only ever sees their hashes.
"""

from datetime import UTC, datetime

from debuglens import EventValidationError, Source
from debuglens_api.security.tokens import hash_device_token, is_well_formed_token, new_device_token
from debuglens_api.storage.base import Device, DeviceStore


def validate_device_id(device_id: str) -> None:
    """Check a device id against the event contract's identifier rules.

    Raises:
        ValueError: With the rule the id violates.
    """
    try:
        Source(device_id=device_id, sdk=None)
    except EventValidationError as error:
        raise ValueError(f"invalid device id: {error.issues[0].message}") from None


def register_device(store: DeviceStore, device_id: str) -> str:
    """Register a device and return its new token (shown to the operator once).

    Raises:
        ValueError: If the device id is invalid.
        DeviceExistsError: If the device is already registered.
    """
    validate_device_id(device_id)
    token = new_device_token()
    store.add_device(device_id, hash_device_token(token), datetime.now(UTC))
    return token


def rotate_device_token(store: DeviceStore, device_id: str) -> str:
    """Issue a new token for a device; the old token stops working immediately.

    Rotation also re-enables a revoked device.

    Raises:
        UnknownDeviceError: If the device is not registered.
    """
    token = new_device_token()
    store.replace_token(device_id, hash_device_token(token), datetime.now(UTC))
    return token


def revoke_device(store: DeviceStore, device_id: str) -> None:
    """Disable a device's token. Its stored events are kept.

    Raises:
        UnknownDeviceError: If the device is not registered.
    """
    store.revoke_device(device_id, datetime.now(UTC))


def authenticate_device(store: DeviceStore, token: str) -> Device | None:
    """Return the active device that holds ``token``, or None."""
    if not is_well_formed_token(token):
        return None
    return store.find_active_device(hash_device_token(token))
