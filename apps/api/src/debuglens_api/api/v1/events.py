"""Event contract endpoints (contract: docs/api/contracts.md).

Phase 2 offers validation only: nothing is ingested or stored.
"""

import logging
from typing import Any, Final, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from debuglens import MAX_EVENT_BYTES, SCHEMA_VERSION, Event, EventKind, EventValidationError
from debuglens_api.problems import Problem

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/events", tags=["events"])

_TOO_LARGE: Final = 413
_UNSUPPORTED_MEDIA_TYPE: Final = 415
_BAD_REQUEST: Final = 400

_REQUEST_EXAMPLE: Final[dict[str, Any]] = {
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


def _require_json(request: Request) -> None:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(_UNSUPPORTED_MEDIA_TYPE, "Send the event as application/json.")


async def _read_bounded_body(request: Request, limit: int) -> bytes:
    """Read the request body, refusing anything larger than ``limit`` bytes."""
    too_large = f"An event must not exceed {limit} bytes."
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
                "(schemas/event-v1.schema.json), at most 65536 bytes."
            ),
            "content": {
                "application/json": {
                    "schema": {"type": "object"},
                    "example": _REQUEST_EXAMPLE,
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
    _require_json(request)
    body = await _read_bounded_body(request, MAX_EVENT_BYTES)
    try:
        event = Event.from_json(body)
    except EventValidationError as error:
        report = EventValidationReport(
            valid=False,
            schema_version=SCHEMA_VERSION,
            issues=[
                ValidationIssueModel(path=issue.path, message=issue.message)
                for issue in error.issues
            ],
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
