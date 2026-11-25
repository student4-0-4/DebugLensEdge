"""Request dependencies shared by the version 1 routers: storage and operator sign-in."""

import logging
from typing import Annotated, Any, Final

from fastapi import Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from debuglens_api.operators import authenticate_operator
from debuglens_api.problems import Problem
from debuglens_api.storage.base import Operator, Store, StoreError

logger = logging.getLogger(__name__)

UNAUTHORIZED: Final = 401
UNAVAILABLE: Final = 503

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
