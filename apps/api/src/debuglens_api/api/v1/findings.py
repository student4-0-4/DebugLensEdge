"""Findings of the detection rules, for signed-in operators; read-only (ADR-012).

``GET /api/v1/findings`` lists findings, newest first;
``GET /api/v1/findings/{finding_id}`` returns one finding with its evidence.
Findings cannot be changed over HTTP.
"""

import base64
import json
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Final

from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from debuglens import Severity
from debuglens_api.api.v1.dependencies import (
    OPERATOR_RESPONSES,
    SignedInOperator,
    store_of,
    store_unavailable,
)
from debuglens_api.api.v1.events import StoredEventModel
from debuglens_api.problems import Problem, ProblemError, ValidationProblem
from debuglens_api.storage.base import Finding, FindingQuery, StoreError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/findings", tags=["findings"])

MAX_EVIDENCE: Final = 100
"""Evidence events returned with one finding at most."""

_NOT_FOUND: Final = 404
_UNPROCESSABLE: Final = 422
_UUID_TEXT: Final = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_SEVERITY_ORDER: Final = tuple(Severity)
_DEFAULT_PAGE_SIZE: Final = 50
_MAX_PAGE_SIZE: Final = 100
_MAX_CURSOR_LENGTH: Final = 200
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)


class FindingFilters(BaseModel):
    """Query parameters of ``GET /api/v1/findings``; unknown parameters are refused."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_id: str | None = Field(
        default=None, max_length=64, description="Only this rule's findings."
    )
    device_id: str | None = Field(
        default=None, max_length=128, description="Only findings of this device."
    )
    min_severity: Severity | None = Field(
        default=None, description="Only findings at least this severe."
    )
    limit: int = Field(
        default=_DEFAULT_PAGE_SIZE, ge=1, le=_MAX_PAGE_SIZE, description="Findings per page."
    )
    cursor: str | None = Field(
        default=None,
        max_length=_MAX_CURSOR_LENGTH,
        description="`next_cursor` of the previous page.",
    )


class FindingModel(BaseModel):
    """What a rule detected on one device."""

    model_config = ConfigDict(frozen=True)

    finding_id: str = Field(description="The finding's id (a UUID that grows with time).")
    rule_id: str = Field(description="The rule that produced the finding.")
    title: str = Field(description="The rule's title when the finding was created.")
    severity: Severity = Field(description="The rule's severity when the finding was created.")
    device_id: str = Field(description="The device whose events are the evidence.")
    first_seen_at: datetime = Field(description="`occurred_at` of the earliest evidence event.")
    last_seen_at: datetime = Field(description="`occurred_at` of the latest evidence event.")
    event_count: int = Field(description="Evidence events that are still stored.")
    created_at: datetime = Field(description="When the finding was created.")
    updated_at: datetime = Field(description="When evidence was last added.")


class FindingList(BaseModel):
    """One page of findings."""

    model_config = ConfigDict(frozen=True)

    findings: list[FindingModel] = Field(description="Newest finding first.")
    next_cursor: str | None = Field(
        description="Pass as `cursor` to get the next page; null on the last page."
    )


class FindingDetail(FindingModel):
    """A finding with its evidence."""

    evidence: list[StoredEventModel] = Field(
        description=f"Up to {MAX_EVIDENCE} evidence events that are still stored, oldest first."
    )


def _time(microseconds: int) -> datetime:
    return _EPOCH + timedelta(microseconds=microseconds)


def finding_fields(finding: Finding) -> dict[str, object]:
    """The fields of :class:`FindingModel` for ``finding``."""
    return {
        "finding_id": finding.finding_id,
        "rule_id": finding.rule_id,
        "title": finding.title,
        "severity": finding.severity,
        "device_id": finding.device_id,
        "first_seen_at": _time(finding.first_seen_us),
        "last_seen_at": _time(finding.last_seen_us),
        "event_count": finding.event_count,
        "created_at": finding.created_at,
        "updated_at": finding.updated_at,
    }


def is_uuid_text(value: str) -> bool:
    """Whether ``value`` is a UUID in its canonical lowercase text form."""
    return _UUID_TEXT.fullmatch(value) is not None


def encode_cursor(finding_id: str) -> str:
    """The opaque cursor that continues after the finding ``finding_id``."""
    raw = json.dumps([finding_id], separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode("ascii")).decode("ascii").rstrip("=")


def decode_cursor(value: str) -> str | None:
    """The finding id a cursor encodes, or None if it is not one of ours."""
    try:
        data: object = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
    except (ValueError, UnicodeError):
        return None
    if not isinstance(data, list) or len(data) != 1:
        return None
    [finding_id] = data
    if not isinstance(finding_id, str) or not is_uuid_text(finding_id):
        return None
    return finding_id


@router.get(
    "",
    summary="List findings, newest first",
    responses={
        **OPERATOR_RESPONSES,
        _UNPROCESSABLE: {
            "model": ValidationProblem,
            "description": "A query parameter or the cursor is invalid.",
        },
    },
)
async def list_findings(
    request: Request,
    operator: SignedInOperator,
    filters: Annotated[FindingFilters, Query()],
) -> FindingList:
    """List the findings of the detection rules, newest first, for signed-in operators."""
    after = None
    if filters.cursor is not None:
        after = decode_cursor(filters.cursor)
        if after is None:
            raise ProblemError(
                _UNPROCESSABLE,
                "The request does not match the API contract.",
                extensions={
                    "errors": [
                        {"path": "/query/cursor", "message": "is not a cursor from this API"}
                    ]
                },
            )
    severities = (
        None
        if filters.min_severity is None
        else frozenset(_SEVERITY_ORDER[_SEVERITY_ORDER.index(filters.min_severity) :])
    )
    query = FindingQuery(
        limit=filters.limit,
        rule_id=filters.rule_id,
        device_id=filters.device_id,
        severities=severities,
        after=after,
    )
    try:
        page = await run_in_threadpool(store_of(request).query_findings, query)
    except StoreError as error:
        raise store_unavailable(error) from error
    logger.info("findings listed", extra={"operator": operator.name, "count": len(page.findings)})
    last = page.findings[-1].finding_id if page.findings else None
    return FindingList(
        findings=[
            FindingModel.model_validate(finding_fields(finding)) for finding in page.findings
        ],
        next_cursor=encode_cursor(last) if page.has_more and last is not None else None,
    )


@router.get(
    "/{finding_id}",
    summary="One finding with its evidence",
    responses={
        **OPERATOR_RESPONSES,
        _NOT_FOUND: {"model": Problem, "description": "There is no finding with this id."},
    },
)
async def get_finding(
    request: Request,
    operator: SignedInOperator,
    finding_id: Annotated[str, Path(max_length=36, description="The finding's id.")],
) -> FindingDetail:
    """Return one finding and the evidence events that are still stored."""
    if not is_uuid_text(finding_id):
        raise HTTPException(_NOT_FOUND, "There is no finding with this id.")
    store = store_of(request)
    try:
        finding = await run_in_threadpool(store.get_finding, finding_id)
        evidence = (
            []
            if finding is None
            else await run_in_threadpool(store.finding_evidence, finding_id, MAX_EVIDENCE)
        )
    except StoreError as error:
        raise store_unavailable(error) from error
    if finding is None:
        raise HTTPException(_NOT_FOUND, "There is no finding with this id.")
    logger.info("finding read", extra={"operator": operator.name, "finding_id": finding_id})
    return FindingDetail.model_validate(
        {
            **finding_fields(finding),
            "evidence": [
                StoredEventModel(received_at=stored.received_at, event=json.loads(stored.document))
                for stored in evidence
            ],
        }
    )
