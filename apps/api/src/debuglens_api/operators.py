"""Operator registration and authentication (ADR-010).

Operators read stored devices and events through the query API and the
dashboard. Their tokens leave the service only once, when they are issued;
storage only ever sees their hashes.
"""

import re
from datetime import UTC, datetime
from typing import Final

from debuglens_api.security.tokens import (
    hash_device_token,
    is_well_formed_operator_token,
    new_operator_token,
)
from debuglens_api.storage.base import Operator, OperatorStore

_OPERATOR_NAME: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,63}")


def validate_operator_name(name: str) -> None:
    """Check an operator name: 1 to 64 letters, digits, '.', '_', '@', or '-'.

    Raises:
        ValueError: If the name breaks the rule.
    """
    if _OPERATOR_NAME.fullmatch(name) is None:
        raise ValueError(
            "invalid operator name: use 1 to 64 letters, digits, '.', '_', '@', or '-', "
            "starting with a letter or digit"
        )


def register_operator(store: OperatorStore, name: str) -> str:
    """Register an operator and return their new token (shown once).

    Raises:
        ValueError: If the name is invalid.
        OperatorExistsError: If the name is already registered.
    """
    validate_operator_name(name)
    token = new_operator_token()
    store.add_operator(name, hash_device_token(token), datetime.now(UTC))
    return token


def rotate_operator_token(store: OperatorStore, name: str) -> str:
    """Issue a new token for an operator; the old token stops working immediately.

    Rotation also re-enables a revoked operator.

    Raises:
        UnknownOperatorError: If the operator is not registered.
    """
    token = new_operator_token()
    store.replace_operator_token(name, hash_device_token(token), datetime.now(UTC))
    return token


def revoke_operator(store: OperatorStore, name: str) -> None:
    """Disable an operator's token.

    Raises:
        UnknownOperatorError: If the operator is not registered.
    """
    store.revoke_operator(name, datetime.now(UTC))


def authenticate_operator(store: OperatorStore, token: str) -> Operator | None:
    """Return the active operator who holds ``token``, or None."""
    if not is_well_formed_operator_token(token):
        return None
    return store.find_active_operator(hash_device_token(token))
