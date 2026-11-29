"""The audit log, for operators whose role may read it (ADR-016); read-only.

``GET /api/v1/audit-log`` lists audit entries, newest first: who administered
devices and operators, what retention deleted, which capsules were exported,
which AI analyses were requested, and which requests were refused for the
operator's role. Entries cannot be changed or deleted over HTTP.
"""

import base64
import json
import logging
from datetime import datetime
from typing import Annotated, Final

from fastapi import APIRouter, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from debuglens_api.access import Permission
from debuglens_api.api.v1.dependencies import (
    FORBIDDEN_RESPONSE,
    MAX_CURSOR_CHARS,
    OPERATOR_RESPONSES,
    SignedInOperator,
    require_permission,
    store_of,
    store_unavailable,
)
from debuglens_api.audit import entry_document
from debuglens_api.problems import ProblemError, ValidationProblem
from debuglens_api.storage.base import (
    AuditAction,
    AuditOutcome,
    AuditQuery,
    StoreError,
    TargetKind,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/audit-log", tags=["audit log"])

_UNPROCESSABLE: Final = 422
_DEFAULT_PAGE_SIZE: Final = 50
_MAX_PAGE_SIZE: Final = 100
_MAX_CURSOR_LENGTH: Final = 200
_MAX_FILTER_LENGTH: Final = 128


class AuditFilters(BaseModel):
    """Query parameters of ``GET /api/v1/audit-log``; unknown parameters are refused."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action: AuditAction | None = Field(default=None, description="Only entries of this action.")
    actor: str | None = Field(
        default=None, max_length=_MAX_FILTER_LENGTH, description="Only entries of this actor name."
    )
    target: str | None = Field(
        default=None,
        max_length=_MAX_FILTER_LENGTH,
        description="Only entries about this device id, operator name, or incident id.",
    )
    outcome: AuditOutcome | None = Field(
        default=None, description="Only entries with this outcome."
    )
    limit: int = Field(
        default=_DEFAULT_PAGE_SIZE, ge=1, le=_MAX_PAGE_SIZE, description="Entries per page."
    )
    cursor: str | None = Field(
        default=None,
        max_length=_MAX_CURSOR_LENGTH,
        description="`next_cursor` of the previous page.",
    )


class AuditActorModel(BaseModel):
    """Who acted."""

    model_config = ConfigDict(frozen=True)

    kind: str = Field(
        description="`operator` (signed in with a token), `host` (a command on the API host, "
        "named by its operating system account), or `system` (DebugLens itself)."
    )
    name: str = Field(description="The operator, the host account, or the part of DebugLens.")


class AuditTargetModel(BaseModel):
    """What the action was about."""

    model_config = ConfigDict(frozen=True)

    kind: str = Field(description="`device`, `operator`, `incident`, `events`, or `audit_log`.")
    id: str | None = Field(description="The device id, operator name, or incident id.")


class AuditEntryModel(BaseModel):
    """One audit entry."""

    model_config = ConfigDict(frozen=True)

    sequence: int = Field(description="Grows with every entry and is never reused.")
    occurred_at: datetime = Field(description="When it happened.")
    actor: AuditActorModel
    action: str = Field(description="What happened, such as `capsule.export`.")
    outcome: str = Field(
        description="`succeeded`, or `denied` when the operator's role did not permit it."
    )
    target: AuditTargetModel | None = Field(description="What it was about, if anything.")
    details: dict[str, bool | int | str] = Field(
        description="Counts, roles, and other facts of the action; never tokens or event content."
    )


class AuditLog(BaseModel):
    """One page of the audit log."""

    model_config = ConfigDict(frozen=True)

    entries: list[AuditEntryModel] = Field(description="Newest entry first.")
    next_cursor: str | None = Field(
        description="Pass as `cursor` to get the next, older page; null on the last page."
    )


def encode_cursor(sequence: int) -> str:
    """The opaque cursor that continues before the entry ``sequence``."""
    raw = json.dumps([sequence], separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode("ascii")).decode("ascii").rstrip("=")


def decode_cursor(value: str) -> int | None:
    """The sequence number a cursor encodes, or None if it is not one of ours."""
    if len(value) > MAX_CURSOR_CHARS:
        return None
    try:
        data: object = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
    except (ValueError, UnicodeError, RecursionError):
        return None
    if not isinstance(data, list) or len(data) != 1:
        return None
    [sequence] = data
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
        return None
    return sequence


@router.get(
    "",
    summary="The audit log, newest first",
    responses={
        **OPERATOR_RESPONSES,
        **FORBIDDEN_RESPONSE,
        _UNPROCESSABLE: {
            "model": ValidationProblem,
            "description": "A query parameter or the cursor is invalid.",
        },
    },
)
async def list_audit_entries(
    request: Request,
    operator: SignedInOperator,
    filters: Annotated[AuditFilters, Query()],
) -> AuditLog:
    """List audit entries, newest first, for operators whose role permits it."""
    await require_permission(
        request,
        operator,
        Permission.READ_AUDIT_LOG,
        action=AuditAction.AUDIT_LOG_READ,
        target_kind=TargetKind.AUDIT_LOG,
    )
    before = None
    if filters.cursor is not None:
        before = decode_cursor(filters.cursor)
        if before is None:
            raise ProblemError(
                _UNPROCESSABLE,
                "The request does not match the API contract.",
                extensions={
                    "errors": [
                        {"path": "/query/cursor", "message": "is not a cursor from this API"}
                    ]
                },
            )
    query = AuditQuery(
        limit=filters.limit,
        before=before,
        action=filters.action,
        actor=filters.actor,
        target=filters.target,
        outcome=filters.outcome,
    )
    try:
        page = await run_in_threadpool(store_of(request).audit_entries, query)
    except StoreError as error:
        raise store_unavailable(error) from error
    logger.info("audit log read", extra={"operator": operator.name, "count": len(page.entries)})
    last = page.entries[-1].sequence if page.entries else None
    return AuditLog(
        entries=[AuditEntryModel.model_validate(entry_document(entry)) for entry in page.entries],
        next_cursor=encode_cursor(last) if page.has_more and last is not None else None,
    )
