"""Operator registration, roles, and authentication (ADR-010, ADR-016).

Operators read stored data through the query API and the dashboard; their
role says what else they may do. Their tokens leave the service only once,
when they are issued; storage only ever sees their hashes. Every change is
recorded in the audit log, in the same transaction; operators are managed only
with commands on the API host, so the actor is the host account by default.
"""

import re
from datetime import UTC, datetime
from typing import Final

from debuglens_api.audit import host_actor
from debuglens_api.security.tokens import (
    hash_device_token,
    is_well_formed_operator_token,
    new_operator_token,
)
from debuglens_api.storage.base import (
    Actor,
    AuditAction,
    AuditValue,
    NewAuditEntry,
    Operator,
    OperatorStore,
    Role,
    TargetKind,
)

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


def _entry(
    action: AuditAction, name: str, actor: Actor | None, now: datetime, **details: AuditValue
) -> NewAuditEntry:
    return NewAuditEntry(
        occurred_at=now,
        actor=host_actor() if actor is None else actor,
        action=action,
        target_kind=TargetKind.OPERATOR,
        target=name,
        details=details,
    )


def register_operator(
    store: OperatorStore, name: str, *, role: Role = Role.VIEWER, actor: Actor | None = None
) -> str:
    """Register an operator with a role and return their new token (shown once).

    Raises:
        ValueError: If the name is invalid.
        OperatorExistsError: If the name is already registered.
    """
    validate_operator_name(name)
    token = new_operator_token()
    now = datetime.now(UTC)
    store.add_operator(
        name,
        hash_device_token(token),
        now,
        role=role,
        audit=_entry(AuditAction.OPERATOR_REGISTER, name, actor, now, role=role.value),
    )
    return token


def rotate_operator_token(store: OperatorStore, name: str, *, actor: Actor | None = None) -> str:
    """Issue a new token for an operator; the old token stops working immediately.

    Rotation also re-enables a revoked operator.

    Raises:
        UnknownOperatorError: If the operator is not registered.
    """
    token = new_operator_token()
    now = datetime.now(UTC)
    store.replace_operator_token(
        name,
        hash_device_token(token),
        now,
        audit=_entry(AuditAction.OPERATOR_ROTATE_TOKEN, name, actor, now),
    )
    return token


def revoke_operator(store: OperatorStore, name: str, *, actor: Actor | None = None) -> None:
    """Disable an operator's token.

    Raises:
        UnknownOperatorError: If the operator is not registered.
    """
    now = datetime.now(UTC)
    store.revoke_operator(name, now, audit=_entry(AuditAction.OPERATOR_REVOKE, name, actor, now))


def set_operator_role(
    store: OperatorStore, name: str, role: Role, *, actor: Actor | None = None
) -> Role:
    """Give an operator another role, from their next request on; return their previous role.

    Nothing is changed or recorded if they already have ``role``.

    Raises:
        UnknownOperatorError: If the operator is not registered.
    """
    return store.set_operator_role(
        name,
        role,
        audit=_entry(
            AuditAction.OPERATOR_SET_ROLE, name, actor, datetime.now(UTC), role=role.value
        ),
    )


def authenticate_operator(store: OperatorStore, token: str) -> Operator | None:
    """Return the active operator who holds ``token``, or None."""
    if not is_well_formed_operator_token(token):
        return None
    return store.find_active_operator(hash_device_token(token))
