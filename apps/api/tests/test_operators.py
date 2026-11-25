"""Operator registration, token rotation and revocation, and authentication."""

import pytest

from debuglens_api.devices import authenticate_device, register_device
from debuglens_api.operators import (
    authenticate_operator,
    register_operator,
    revoke_operator,
    rotate_operator_token,
    validate_operator_name,
)
from debuglens_api.security.tokens import OPERATOR_TOKEN_PREFIX, is_well_formed_operator_token
from debuglens_api.storage.base import OperatorExistsError, UnknownOperatorError
from debuglens_api.storage.sqlite import SqliteStore


def test_a_registered_operator_authenticates_with_their_token(store: SqliteStore) -> None:
    token = register_operator(store, "alice")

    operator = authenticate_operator(store, token)

    assert token.startswith(OPERATOR_TOKEN_PREFIX)
    assert is_well_formed_operator_token(token)
    assert operator is not None
    assert operator.name == "alice"


def test_operator_and_device_tokens_are_not_interchangeable(store: SqliteStore) -> None:
    operator_token = register_operator(store, "alice")
    device_token = register_device(store, "node-1")

    assert authenticate_device(store, operator_token) is None
    assert authenticate_operator(store, device_token) is None


def test_rotation_replaces_the_token(store: SqliteStore) -> None:
    old = register_operator(store, "alice")

    new = rotate_operator_token(store, "alice")

    assert new != old
    assert authenticate_operator(store, old) is None
    assert authenticate_operator(store, new) is not None


def test_revoked_operators_cannot_authenticate(store: SqliteStore) -> None:
    token = register_operator(store, "alice")

    revoke_operator(store, "alice")

    assert authenticate_operator(store, token) is None


def test_names_are_unique(store: SqliteStore) -> None:
    register_operator(store, "alice")

    with pytest.raises(OperatorExistsError):
        register_operator(store, "alice")


def test_unknown_operators_cannot_be_rotated_or_revoked(store: SqliteStore) -> None:
    with pytest.raises(UnknownOperatorError):
        rotate_operator_token(store, "nobody")
    with pytest.raises(UnknownOperatorError):
        revoke_operator(store, "nobody")


@pytest.mark.parametrize("name", ["alice", "Bob.Smith", "ops_team-2", "a@example", "x" * 64])
def test_valid_operator_names(name: str) -> None:
    validate_operator_name(name)


@pytest.mark.parametrize("name", ["", "-alice", "two words", "a/b", "x" * 65, "älice"])
def test_invalid_operator_names_are_refused(store: SqliteStore, name: str) -> None:
    with pytest.raises(ValueError, match="invalid operator name"):
        register_operator(store, name)

    assert store.list_operators() == []


@pytest.mark.parametrize("token", ["", "dlo_short", "dlt_" + "a" * 43, "Bearer dlo_" + "a" * 43])
def test_malformed_tokens_authenticate_nobody(store: SqliteStore, token: str) -> None:
    register_operator(store, "alice")

    assert authenticate_operator(store, token) is None
