"""Request dependencies shared by the version 1 routers: storage, sign-in, and roles."""

import logging
from datetime import UTC, datetime
from typing import Annotated, Any, Final

from fastapi import Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from debuglens_api.access import PERMISSION_WORDS, Permission, allows, roles_with
from debuglens_api.audit import operator_actor
from debuglens_api.operators import authenticate_operator
from debuglens_api.problems import Problem, ProblemError
from debuglens_api.storage.base import (
    AuditAction,
    AuditOutcome,
    NewAuditEntry,
    Operator,
    Store,
    StoreError,
    TargetKind,
)

logger = logging.getLogger(__name__)

UNAUTHORIZED: Final = 401
FORBIDDEN: Final = 403
UNAVAILABLE: Final = 503

MAX_CURSOR_CHARS: Final = 256
"""Longest pagination cursor that is decoded; the cursors this API issues are far shorter."""

FORBIDDEN_RESPONSE: Final[dict[int | str, dict[str, Any]]] = {
    FORBIDDEN: {
        "model": Problem,
        "description": "The operator's role does not permit this (`reason: insufficient_role`).",
    }
}
"""OpenAPI response of the endpoints that need more than reading (ADR-016)."""

OPERATOR_CHALLENGE: Final = 'Bearer realm="debuglens-operators"'
"""``WWW-Authenticate`` challenge of the operator endpoints (RFC 6750)."""

OPERATOR_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    UNAUTHORIZED: {
        "model": Problem,
        "description": "The operator token is missing, invalid, rotated, or revoked.",
        "headers": {
            "WWW-Authenticate": {
                "description": "The bearer authentication challenge (RFC 6750).",
                "schema": {"type": "string"},
            }
        },
    },
    UNAVAILABLE: {"model": Problem, "description": "The event store is unavailable."},
}
"""OpenAPI responses shared by every operator endpoint."""

_operator_token = HTTPBearer(
    auto_error=False,
    scheme_name="OperatorToken",
    description="Operator token issued by `debuglens-api operators add <name>`.",
)


def store_of(request: Request) -> Store:
    """The store opened by the application's lifespan."""
    store: Store = request.app.state.store
    return store


def store_unavailable(error: StoreError) -> HTTPException:
    """Log a storage failure and describe it to the client without internals."""
    logger.error("event store unavailable", exc_info=error)
    return HTTPException(UNAVAILABLE, "The event store is unavailable. Retry later.")


async def authenticated_operator(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_operator_token)],
) -> Operator:
    """Identify the operator from their bearer token, or answer 401."""
    if credentials is None:
        raise HTTPException(
            UNAUTHORIZED,
            "Sign in with an operator token: 'Authorization: Bearer <token>'.",
            headers={"WWW-Authenticate": OPERATOR_CHALLENGE},
        )
    try:
        operator = await run_in_threadpool(
            authenticate_operator, store_of(request), credentials.credentials
        )
    except StoreError as error:
        raise store_unavailable(error) from error
    if operator is None:
        logger.warning("query refused: invalid or revoked operator token")
        raise HTTPException(
            UNAUTHORIZED,
            "The operator token is not valid; it may have been rotated or revoked.",
            headers={"WWW-Authenticate": f'{OPERATOR_CHALLENGE}, error="invalid_token"'},
        )
    return operator


SignedInOperator = Annotated[Operator, Depends(authenticated_operator)]
"""The operator who signed the request; answers 401 for everyone else."""


async def require_permission(
    request: Request,
    operator: Operator,
    permission: Permission,
    *,
    action: AuditAction,
    target_kind: TargetKind | None = None,
    target: str | None = None,
) -> None:
    """Answer 403 if the operator's role does not permit ``permission`` (ADR-016).

    The refusal is recorded in the audit log as ``action``, with the outcome
    ``denied``. If it cannot be recorded, the request is refused all the same.
    """
    if allows(operator.role, permission):
        return
    entry = NewAuditEntry(
        occurred_at=datetime.now(UTC),
        actor=operator_actor(operator.name),
        action=action,
        outcome=AuditOutcome.DENIED,
        target_kind=target_kind,
        target=target,
        details={"role": operator.role.value, "permission": permission.value},
    )
    try:
        await run_in_threadpool(store_of(request).record_audit, entry)
    except StoreError:
        logger.exception("refusal not recorded in the audit log: the event store is unavailable")
    logger.warning(
        "request refused: insufficient role",
        extra={
            "operator": operator.name,
            "role": operator.role.value,
            "permission": permission.value,
        },
    )
    roles = " or ".join(role.value for role in roles_with(permission))
    raise ProblemError(
        FORBIDDEN,
        f"Your role, {operator.role.value}, does not permit {PERMISSION_WORDS[permission]}: "
        f"that needs the {roles} role. Administrators change roles on the API host with "
        "'debuglens-api operators set-role'.",
        extensions={
            "reason": "insufficient_role",
            "role": operator.role.value,
            "permission": permission.value,
        },
    )
