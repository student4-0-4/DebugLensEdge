"""Device registration, token rotation and revocation, and authentication."""

from pathlib import Path

import pytest

from debuglens_api.devices import (
    authenticate_device,
    register_device,
    revoke_device,
    rotate_device_token,
    validate_device_id,
)
from debuglens_api.security.tokens import hash_device_token, is_well_formed_token
from debuglens_api.storage.base import DeviceExistsError, UnknownDeviceError
from debuglens_api.storage.sqlite import SqliteStore


def test_a_registered_device_authenticates_with_its_token(store: SqliteStore) -> None:
    token = register_device(store, "node-1")

    device = authenticate_device(store, token)

    assert is_well_formed_token(token)
    assert device is not None
    assert device.device_id == "node-1"


def test_only_the_hash_of_a_token_reaches_the_disk(store: SqliteStore, database: Path) -> None:
    token = register_device(store, "node-1")

    def database_files() -> bytes:
        return b"".join(path.read_bytes() for path in sorted(database.parent.iterdir()))

    contents = database_files()  # database, write-ahead log, and shared memory
    assert token.encode() not in contents
    assert hash_device_token(token).encode() in contents

    store.close()  # checkpoints the write-ahead log into the database file
    contents = database_files()
    assert token.encode() not in contents
    assert hash_device_token(token).encode() in contents


def test_a_device_can_be_registered_only_once(store: SqliteStore) -> None:
    token = register_device(store, "node-1")

    with pytest.raises(DeviceExistsError):
        register_device(store, "node-1")

    assert authenticate_device(store, token) is not None


@pytest.mark.parametrize("device_id", ["", "node 1", "-node", ".node", "node#1", "nöde", "n" * 129])
def test_device_ids_must_follow_the_event_contract(store: SqliteStore, device_id: str) -> None:
    with pytest.raises(ValueError, match="invalid device id"):
        register_device(store, device_id)

    assert store.list_devices() == []


@pytest.mark.parametrize(
    "device_id", ["greenhouse-node-07", "Plant-A/line_2:pump@site.1", "n" * 128]
)
def test_device_ids_allowed_by_the_event_contract_pass(device_id: str) -> None:
    validate_device_id(device_id)


def test_rotation_replaces_the_token(store: SqliteStore) -> None:
    old_token = register_device(store, "node-1")

    new_token = rotate_device_token(store, "node-1")

    assert new_token != old_token
    assert authenticate_device(store, old_token) is None
    device = authenticate_device(store, new_token)
    assert device is not None
    assert device.token_rotated_at is not None


def test_revoked_devices_cannot_authenticate(store: SqliteStore) -> None:
    token = register_device(store, "node-1")

    revoke_device(store, "node-1")

    assert authenticate_device(store, token) is None


def test_rotating_a_revoked_device_enables_it_with_the_new_token(store: SqliteStore) -> None:
    old_token = register_device(store, "node-1")
    revoke_device(store, "node-1")

    new_token = rotate_device_token(store, "node-1")

    assert authenticate_device(store, old_token) is None
    assert authenticate_device(store, new_token) is not None


def test_unknown_devices_cannot_be_rotated(store: SqliteStore) -> None:
    with pytest.raises(UnknownDeviceError):
        rotate_device_token(store, "node-9")


def test_unknown_devices_cannot_be_revoked(store: SqliteStore) -> None:
    with pytest.raises(UnknownDeviceError):
        revoke_device(store, "node-9")


@pytest.mark.parametrize(
    "token",
    ["", "secret", "dlt_" + "a" * 43, "Bearer dlt_" + "a" * 43, "dlt_äöü"],
)
def test_unknown_or_malformed_tokens_authenticate_nothing(store: SqliteStore, token: str) -> None:
    register_device(store, "node-1")

    assert authenticate_device(store, token) is None
