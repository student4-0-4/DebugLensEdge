"""Event endpoints (contract: docs/api/contracts.md).

``POST /api/v1/events`` stores batches of events sent by authenticated
devices. ``POST /api/v1/events/validate`` checks one event without storing it.
Event content is never logged.
"""

import logging
import math
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from debuglens import (
    MAX_BATCH_BYTES,
    MAX_BATCH_EVENTS,
    MAX_EVENT_BYTES,
    SCHEMA_VERSION,
    DeliveryStatus,
    Event,
    EventKind,
    EventValidationError,
    ValidationIssue,
    decode_batch,
)
from debuglens_api.devices import authenticate_device
from debuglens_api.problems import Problem, ProblemError, ValidationProblem
from debuglens_api.security.rate_limit import TokenBucketLimiter
from debuglens_api.storage.base import Device, Store, StoreError, StoreOutcome

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/events", tags=["events"])

_BAD_REQUEST: Final = 400
_UNAUTHORIZED: Final = 401
_TOO_LARGE: Final = 413
_UNSUPPORTED_MEDIA_TYPE: Final = 415
_UNPROCESSABLE: Final = 422
_TOO_MANY_REQUESTS: Final = 429
_UNAVAILABLE: Final = 503

_CHALLENGE: Final = 'Bearer realm="debuglens"'
"""``WWW-Authenticate`` challenge of the ingestion endpoint (RFC 6750)."""

_EVENT_EXAMPLE: Final[dict[str, Any]] = {
    "schema_version": "1.0",
    "event_id": "0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11",
    "kind": "telemetry",
    "name": "sensor.temperature",
    "occurred_at": "2026-11-24T10:15:30.120Z",
    "severity": "info",
    "source": {"device_id": "greenhouse-node-07", "component": "sensor-reader"},
    "attributes": {"zone": "north"},
    "payload": {"metric": "temperature", "value": 21.7, "unit": "Cel"},
}

_device_token = HTTPBearer(
    auto_error=False,
    scheme_name="DeviceToken",
    description="Device token issued by `debuglens-api devices add <device-id>`.",
)


class ValidationIssueModel(BaseModel):
    """One reason why an event is invalid."""

    model_config = ConfigDict(frozen=True)

    path: str = Field(
        description="JSON Pointer (RFC 6901) to the offending value; empty for the whole event.",
        examples=["/source/device_id"],
    )
    message: str = Field(
        description="The rule that was violated. Never repeats the offending value.",
        examples=["is required"],
    )


def _issue_models(issues: Iterable[ValidationIssue]) -> list[ValidationIssueModel]:
    return [ValidationIssueModel(path=issue.path, message=issue.message) for issue in issues]


class EventValidationReport(BaseModel):
    """Result of validating one event against the event contract."""

    model_config = ConfigDict(frozen=True)

    valid: bool = Field(description="Whether the event conforms to the contract.")
    schema_version: Literal["1.0"] = Field(
        description="Version of the event contract the event was validated against."
    )
    event_id: str | None = Field(default=None, description="The event's id, if it is valid.")
    kind: EventKind | None = Field(default=None, description="The event's kind, if it is valid.")
    issues: list[ValidationIssueModel] = Field(
        default_factory=list, description="Every problem found; empty if the event is valid."
    )


class IngestResult(BaseModel):
    """What the API did with one event of a batch."""

    model_config = ConfigDict(frozen=True)

    event_id: str | None = Field(
        description="The event's id; null if the event could not be read.",
        examples=["0193f0c2-6c4e-7a1b-9b2f-2d4c6e8f0a11"],
    )
    status: DeliveryStatus = Field(
        description=(
            "stored: stored now. duplicate: already stored with identical content "
            "(a retry), nothing changed. rejected: invalid, or not from the "
            "authenticated device; not stored. conflict: a different event with "
            "this id is already stored; not stored."
        )
    )
    issues: list[ValidationIssueModel] = Field(
        default_factory=list,
        description=(
            "Why the event was rejected or conflicts, with JSON Pointers into the "
            "request body (for example /events/2/name); empty otherwise."
        ),
    )


class IngestReport(BaseModel):
    """Result of ingesting one batch."""

    model_config = ConfigDict(frozen=True)

    stored: int = Field(description="Events stored by this request.")
    duplicate: int = Field(description="Events that were already stored (retries).")
    rejected: int = Field(description="Events refused as invalid or sent for another device.")
    conflict: int = Field(description="Events whose id belongs to a different stored event.")
    results: list[IngestResult] = Field(
        description="One result per submitted event, in request order."
    )


def _require_json(request: Request, message: str) -> None:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(_UNSUPPORTED_MEDIA_TYPE, message)


async def _read_bounded_body(request: Request, limit: int, too_large: str) -> bytes:
    """Read the request body, refusing anything larger than ``limit`` bytes."""
    declared = request.headers.get("content-length")
    if declared is not None:
        if not (declared.isascii() and declared.isdigit()):
            raise HTTPException(_BAD_REQUEST, "The Content-Length header is invalid.")
        if int(declared) > limit:
            raise HTTPException(_TOO_LARGE, too_large)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise HTTPException(_TOO_LARGE, too_large)
    return bytes(body)


def _store_unavailable(error: StoreError) -> HTTPException:
    logger.error("event store unavailable", exc_info=error)
    return HTTPException(_UNAVAILABLE, "The event store is unavailable. Retry later.")


async def _authenticated_device(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_device_token)],
) -> Device:
    """Identify the device from its bearer token, or answer 401."""
    if credentials is None:
        logger.warning("ingestion refused: no device token")
        raise HTTPException(
            _UNAUTHORIZED,
            "Send the device token as 'Authorization: Bearer <token>'.",
            headers={"WWW-Authenticate": _CHALLENGE},
        )
    store: Store = request.app.state.store
    try:
        device = await run_in_threadpool(authenticate_device, store, credentials.credentials)
    except StoreError as error:
        raise _store_unavailable(error) from error
    if device is None:
        logger.warning("ingestion refused: invalid or revoked device token")
        raise HTTPException(
            _UNAUTHORIZED,
            "The device token is not valid; it may have been rotated or revoked.",
            headers={"WWW-Authenticate": f'{_CHALLENGE}, error="invalid_token"'},
        )
    return device


def _enforce_rate_limit(request: Request, device: Device) -> None:
    limiter: TokenBucketLimiter = request.app.state.ingest_limiter
    wait = limiter.acquire(device.device_id)
    if wait is None:
        return
    seconds = max(1, math.ceil(wait))
    logger.warning(
        "ingestion refused: rate limit exceeded",
        extra={"device_id": device.device_id, "retry_after": seconds},
    )
    raise HTTPException(
        _TOO_MANY_REQUESTS,
        f"This device sent too many requests. Retry in {seconds} seconds.",
        headers={"Retry-After": str(seconds)},
    )


def _result(
    index: int, item: Event | EventValidationError, outcome: StoreOutcome | None
) -> IngestResult:
    if isinstance(item, EventValidationError):
        return IngestResult(
            event_id=None, status=DeliveryStatus.REJECTED, issues=_issue_models(item.issues)
        )
    event_id = str(item.event_id)
    if outcome is None:  # a valid event, but not from the authenticated device
        return IngestResult(
            event_id=event_id,
            status=DeliveryStatus.REJECTED,
            issues=[
                ValidationIssueModel(
                    path=f"/events/{index}/source/device_id",
                    message="must be the device that the token was issued to",
                )
            ],
        )
    if outcome is StoreOutcome.CONFLICT:
        return IngestResult(
            event_id=event_id,
            status=DeliveryStatus.CONFLICT,
            issues=[
                ValidationIssueModel(
                    path=f"/events/{index}/event_id",
                    message="is already used by a different event",
                )
            ],
        )
    status = DeliveryStatus.STORED if outcome is StoreOutcome.STORED else DeliveryStatus.DUPLICATE
    return IngestResult(event_id=event_id, status=status)


@router.post(
    "",
    summary="Store a batch of events sent by a device",
    responses={
        _UNAUTHORIZED: {
            "model": Problem,
            "description": "The device token is missing, invalid, rotated, or revoked.",
            "headers": {
                "WWW-Authenticate": {
                    "description": "The bearer authentication challenge (RFC 6750).",
                    "schema": {"type": "string"},
                }
            },
        },
        _TOO_LARGE: {"model": Problem, "description": "The body exceeds the batch size limit."},
        _UNSUPPORTED_MEDIA_TYPE: {"model": Problem, "description": "The body is not JSON."},
        _UNPROCESSABLE: {
            "model": ValidationProblem,
            "description": (
                "The body is not an event batch. Invalid events inside a valid batch "
                "are reported per event in a 200 response instead."
            ),
        },
        _TOO_MANY_REQUESTS: {
            "model": Problem,
            "description": "The device exceeded its rate limit.",
            "headers": {
                "Retry-After": {
                    "description": "Seconds to wait before the next request.",
                    "schema": {"type": "integer"},
                }
            },
        },
        _UNAVAILABLE: {"model": Problem, "description": "The event store is unavailable."},
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "description": (
                f"A batch: a JSON object whose only member, events, holds 1 to "
                f"{MAX_BATCH_EVENTS} events as defined by the event contract v1.0 "
                f"(schemas/event-v1.schema.json). At most {MAX_BATCH_BYTES} bytes in "
                f"total and {MAX_EVENT_BYTES} bytes per event. Every event's "
                "source.device_id must be the authenticated device."
            ),
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "required": ["events"],
                        "additionalProperties": False,
                        "properties": {
                            "events": {
                                "type": "array",
                                "minItems": 1,
                                "maxItems": MAX_BATCH_EVENTS,
                                "items": {"type": "object"},
                            }
                        },
                    },
                    "example": {"events": [_EVENT_EXAMPLE]},
                }
            },
        }
    },
)
async def ingest_events(
    request: Request, device: Annotated[Device, Depends(_authenticated_device)]
) -> IngestReport:
    """Store the valid events of a batch sent by the authenticated device.

    Each event is validated with the SDK and stored at most once per event id,
    so retrying a batch is safe. A batch can be accepted partially: the
    response reports what happened to each event. Events whose
    ``source.device_id`` differs from the authenticated device are rejected.
    """
    _enforce_rate_limit(request, device)
    _require_json(request, "Send the batch as application/json.")
    body = await _read_bounded_body(
        request, MAX_BATCH_BYTES, f"A batch must not exceed {MAX_BATCH_BYTES} bytes."
    )
    try:
        items = decode_batch(body)
    except EventValidationError as error:
        logger.info(
            "batch refused", extra={"device_id": device.device_id, "issue_count": len(error.issues)}
        )
        raise ProblemError(
            _UNPROCESSABLE,
            "The request body is not a valid event batch.",
            extensions={
                "errors": [{"path": issue.path, "message": issue.message} for issue in error.issues]
            },
        ) from None

    accepted = {
        index: item
        for index, item in enumerate(items)
        if isinstance(item, Event) and item.source.device_id == device.device_id
    }
    outcomes: dict[int, StoreOutcome] = {}
    if accepted:
        store: Store = request.app.state.store
        try:
            stored = await run_in_threadpool(
                store.store_events, device.device_id, list(accepted.values()), datetime.now(UTC)
            )
        except StoreError as error:
            raise _store_unavailable(error) from error
        outcomes = dict(zip(accepted, stored, strict=True))

    results = [_result(index, item, outcomes.get(index)) for index, item in enumerate(items)]
    counts = Counter(result.status for result in results)
    report = IngestReport(
        stored=counts[DeliveryStatus.STORED],
        duplicate=counts[DeliveryStatus.DUPLICATE],
        rejected=counts[DeliveryStatus.REJECTED],
        conflict=counts[DeliveryStatus.CONFLICT],
        results=results,
    )
    logger.info(
        "events ingested",
        extra={
            "device_id": device.device_id,
            "stored": report.stored,
            "duplicate": report.duplicate,
            "rejected": report.rejected,
            "conflict": report.conflict,
        },
    )
    return report


@router.post(
    "/validate",
    summary="Validate an event without storing it",
    responses={
        _TOO_LARGE: {"model": Problem, "description": "The body exceeds the event size limit."},
        _UNSUPPORTED_MEDIA_TYPE: {"model": Problem, "description": "The body is not JSON."},
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "description": (
                "One event as defined by the event contract v1.0 "
                f"(schemas/event-v1.schema.json), at most {MAX_EVENT_BYTES} bytes."
            ),
            "content": {
                "application/json": {
                    "schema": {"type": "object"},
                    "example": _EVENT_EXAMPLE,
                }
            },
        }
    },
)
async def validate_event(request: Request) -> EventValidationReport:
    """Check one event against the event contract v1.0, using the SDK.

    Invalid events are a normal outcome and are answered with ``200`` and
    ``valid: false`` plus every issue found. Nothing is stored, and the event
    content is never logged.
    """
    _require_json(request, "Send the event as application/json.")
    body = await _read_bounded_body(
        request, MAX_EVENT_BYTES, f"An event must not exceed {MAX_EVENT_BYTES} bytes."
    )
    try:
        event = Event.from_json(body)
    except EventValidationError as error:
        report = EventValidationReport(
            valid=False, schema_version=SCHEMA_VERSION, issues=_issue_models(error.issues)
        )
    else:
        report = EventValidationReport(
            valid=True,
            schema_version=SCHEMA_VERSION,
            event_id=str(event.event_id),
            kind=event.kind,
        )
    logger.info("event validated", extra={"valid": report.valid, "issue_count": len(report.issues)})
    return report
