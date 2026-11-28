"""Incidents and their root-cause hypotheses, for signed-in operators; read-only (ADR-013).

``GET /api/v1/incidents`` lists incidents, newest first;
``GET /api/v1/incidents/{incident_id}`` returns one incident with its
findings, hypotheses, cited events, and trace context; and
``GET /api/v1/incidents/{incident_id}/capsule`` exports it as an Incident
Capsule (ADR-014), for responders and admins (ADR-016). Incidents cannot be
changed over HTTP.
"""

import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from tempfile import SpooledTemporaryFile
from typing import IO, Annotated, Final

from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from debuglens import EventKind, Severity
from debuglens_api import __version__
from debuglens_api.access import Permission
from debuglens_api.api.v1.dependencies import (
    FORBIDDEN_RESPONSE,
    OPERATOR_RESPONSES,
    SignedInOperator,
    require_permission,
    store_of,
    store_unavailable,
)
from debuglens_api.api.v1.events import StoredEventModel
from debuglens_api.api.v1.findings import (
    FindingModel,
    decode_cursor,
    encode_cursor,
    finding_fields,
    is_uuid_text,
)
from debuglens_api.audit import operator_actor
from debuglens_api.capsule.builder import assemble_capsule
from debuglens_api.capsule.writer import MEDIA_TYPE, file_name, write_capsule
from debuglens_api.config import Settings
from debuglens_api.correlation.hypotheses import Basis, Hypothesis
from debuglens_api.problems import Problem, ProblemError, ValidationProblem
from debuglens_api.rules.model import RuleSet
from debuglens_api.storage.base import (
    AuditAction,
    EventSnapshot,
    Incident,
    IncidentQuery,
    NewAuditEntry,
    StoredEvent,
    StoreError,
    TargetKind,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/incidents", tags=["incidents"])

MAX_FINDINGS: Final = 200
"""Findings returned with one incident at most (the earliest)."""

MAX_CITED_EVENTS: Final = 100
"""Cited events returned with one incident at most."""

MAX_TRACES: Final = 20
"""Traces whose events are returned with one incident at most."""

MAX_TRACE_EVENTS: Final = 100
"""Trace events returned with one incident at most."""

_NOT_FOUND: Final = 404
_UNPROCESSABLE: Final = 422
_SEVERITY_ORDER: Final = tuple(Severity)
_DEFAULT_PAGE_SIZE: Final = 50
_MAX_PAGE_SIZE: Final = 100
_MAX_CURSOR_LENGTH: Final = 200
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECONDS: Final = 1_000_000


class IncidentFilters(BaseModel):
    """Query parameters of ``GET /api/v1/incidents``; unknown parameters are refused."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    device_id: str | None = Field(
        default=None, max_length=128, description="Only incidents with a finding of this device."
    )
    min_severity: Severity | None = Field(
        default=None, description="Only incidents at least this severe."
    )
    limit: int = Field(
        default=_DEFAULT_PAGE_SIZE, ge=1, le=_MAX_PAGE_SIZE, description="Incidents per page."
    )
    cursor: str | None = Field(
        default=None,
        max_length=_MAX_CURSOR_LENGTH,
        description="`next_cursor` of the previous page.",
    )


class IncidentModel(BaseModel):
    """A group of related findings."""

    model_config = ConfigDict(frozen=True)

    incident_id: str = Field(description="The incident's id (a UUID that grows with time).")
    severity: Severity = Field(description="The highest severity of its findings.")
    first_seen_at: datetime = Field(description="`occurred_at` of its earliest evidence event.")
    last_seen_at: datetime = Field(description="`occurred_at` of its latest evidence event.")
    finding_count: int = Field(description="Number of its findings.")
    device_ids: list[str] = Field(description="Devices of its findings, by id (at most 10).")
    device_count: int = Field(description="Number of devices of its findings.")
    titles: list[str] = Field(
        description="Distinct titles of its findings, earliest first (at most 5)."
    )
    hypothesis_count: int = Field(description="Number of its hypotheses.")
    created_at: datetime = Field(description="When the incident was created.")
    updated_at: datetime = Field(description="When its findings or hypotheses last changed.")


class IncidentList(BaseModel):
    """One page of incidents."""

    model_config = ConfigDict(frozen=True)

    incidents: list[IncidentModel] = Field(description="Newest incident first.")
    next_cursor: str | None = Field(
        description="Pass as `cursor` to get the next page; null on the last page."
    )


class EventSnapshotModel(BaseModel):
    """The essentials of an event, as recorded with a hypothesis."""

    model_config = ConfigDict(frozen=True)

    event_id: str
    device_id: str
    kind: EventKind
    name: str
    severity: Severity
    occurred_at: datetime


class RelationModel(BaseModel):
    """The hypothesis rule behind a declared hypothesis, as it was when proposed."""

    model_config = ConfigDict(frozen=True)

    rule_id: str
    title: str
    description: str | None


class HypothesisModel(BaseModel):
    """A suspected cause of some of the incident's findings; advice, not a conclusion."""

    model_config = ConfigDict(frozen=True)

    rank: int = Field(description="1 for the strongest hypothesis.")
    basis: Basis = Field(
        description="What the hypothesis rests on: `declared` (a hypothesis rule), `trace` "
        "(the first warning or worse in a trace), or `time` (the earliest finding)."
    )
    relation: RelationModel | None = Field(description="The hypothesis rule, for `declared`.")
    trace_id: str | None = Field(description="The trace, for `trace`.")
    cause_finding_id: str | None = Field(description="The finding suspected as the cause.")
    cause_event: EventSnapshotModel | None = Field(
        description="The event that marks the cause, as it was when the hypothesis was proposed."
    )
    effect_finding_ids: list[str] = Field(description="The findings the cause may explain.")
    evidence_event_ids: list[str] = Field(description="The events the hypothesis cites.")


class TraceEventModel(StoredEventModel):
    """A stored event of one of the incident's traces."""

    finding_ids: list[str] = Field(
        description="The incident's findings that the event is evidence of."
    )


class IncidentDetail(IncidentModel):
    """An incident with its findings, hypotheses, and evidence."""

    findings: list[FindingModel] = Field(
        description=f"Up to {MAX_FINDINGS} of its findings, earliest first."
    )
    hypotheses: list[HypothesisModel] = Field(description="Its hypotheses, strongest first.")
    cited_events: list[StoredEventModel] = Field(
        description=f"Up to {MAX_CITED_EVENTS} events that the hypotheses cite and that are "
        "still stored, oldest first."
    )
    trace_ids: list[str] = Field(
        description=f"Up to {MAX_TRACES} traces that its evidence belongs to."
    )
    trace_events: list[TraceEventModel] = Field(
        description=f"Up to {MAX_TRACE_EVENTS} stored events of those traces, from one "
        "correlation window before the incident to one after it, oldest first."
    )


def _time(microseconds: int) -> datetime:
    return _EPOCH + timedelta(microseconds=microseconds)


def _fields(incident: Incident) -> dict[str, object]:
    return {
        "incident_id": incident.incident_id,
        "severity": incident.severity,
        "first_seen_at": _time(incident.first_seen_us),
        "last_seen_at": _time(incident.last_seen_us),
        "finding_count": incident.finding_count,
        "device_ids": list(incident.device_ids),
        "device_count": incident.device_count,
        "titles": list(incident.titles),
        "hypothesis_count": incident.hypothesis_count,
        "created_at": incident.created_at,
        "updated_at": incident.updated_at,
    }


def _snapshot(event: EventSnapshot | None) -> EventSnapshotModel | None:
    if event is None:
        return None
    return EventSnapshotModel(
        event_id=event.event_id,
        device_id=event.device_id,
        kind=event.kind,
        name=event.name,
        severity=event.severity,
        occurred_at=_time(event.occurred_at_us),
    )


def _hypotheses(documents: list[str], incident_id: str) -> list[Hypothesis]:
    hypotheses: list[Hypothesis] = []
    for document in documents:
        try:
            hypotheses.append(Hypothesis.from_json(document))
        except (ValueError, KeyError):
            # Stored by this service; this guards against a database edited by hand.
            logger.warning(
                "stored hypothesis skipped: unreadable", extra={"incident_id": incident_id}
            )
    return hypotheses


def _stored(stored: StoredEvent) -> StoredEventModel:
    return StoredEventModel(received_at=stored.received_at, event=json.loads(stored.document))


@router.get(
    "",
    summary="List incidents, newest first",
    responses={
        **OPERATOR_RESPONSES,
        _UNPROCESSABLE: {
            "model": ValidationProblem,
            "description": "A query parameter or the cursor is invalid.",
        },
    },
)
async def list_incidents(
    request: Request,
    operator: SignedInOperator,
    filters: Annotated[IncidentFilters, Query()],
) -> IncidentList:
    """List incidents, newest first, for signed-in operators."""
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
    query = IncidentQuery(
        limit=filters.limit, device_id=filters.device_id, severities=severities, after=after
    )
    try:
        page = await run_in_threadpool(store_of(request).query_incidents, query)
    except StoreError as error:
        raise store_unavailable(error) from error
    logger.info("incidents listed", extra={"operator": operator.name, "count": len(page.incidents)})
    last = page.incidents[-1].incident_id if page.incidents else None
    return IncidentList(
        incidents=[IncidentModel.model_validate(_fields(incident)) for incident in page.incidents],
        next_cursor=encode_cursor(last) if page.has_more and last is not None else None,
    )


@router.get(
    "/{incident_id}",
    summary="One incident with its findings, hypotheses, and evidence",
    responses={
        **OPERATOR_RESPONSES,
        _NOT_FOUND: {"model": Problem, "description": "There is no incident with this id."},
    },
)
async def get_incident(
    request: Request,
    operator: SignedInOperator,
    incident_id: Annotated[str, Path(max_length=36, description="The incident's id.")],
) -> IncidentDetail:
    """Return one incident; an incident merged into another is returned as that one."""
    if not is_uuid_text(incident_id):
        raise HTTPException(_NOT_FOUND, "There is no incident with this id.")
    store = store_of(request)
    settings: Settings = request.app.state.settings
    window = settings.correlation_window_seconds * _MICROSECONDS
    try:
        incident = await run_in_threadpool(store.get_incident, incident_id)
        if incident is None:
            raise HTTPException(_NOT_FOUND, "There is no incident with this id.")
        found = incident.incident_id
        findings = await run_in_threadpool(store.findings_of_incident, found, MAX_FINDINGS)
        documents = await run_in_threadpool(store.hypotheses_of_incident, found)
        hypotheses = _hypotheses(documents, found)
        cited = list(dict.fromkeys(event for h in hypotheses for event in h.evidence_event_ids))[
            :MAX_CITED_EVENTS
        ]
        cited_events = await run_in_threadpool(store.stored_events, cited)
        trace_ids, trace_events = await run_in_threadpool(
            store.trace_context,
            found,
            incident.first_seen_us - window,
            incident.last_seen_us + window,
            MAX_TRACES,
            MAX_TRACE_EVENTS,
        )
    except StoreError as error:
        raise store_unavailable(error) from error
    logger.info("incident read", extra={"operator": operator.name, "incident_id": found})
    return IncidentDetail.model_validate(
        {
            **_fields(incident),
            "findings": [FindingModel.model_validate(finding_fields(f)) for f in findings],
            "hypotheses": [
                HypothesisModel(
                    rank=rank,
                    basis=hypothesis.basis,
                    relation=None
                    if hypothesis.relation is None
                    else RelationModel(
                        rule_id=hypothesis.relation.rule_id,
                        title=hypothesis.relation.title,
                        description=hypothesis.relation.description,
                    ),
                    trace_id=hypothesis.trace_id,
                    cause_finding_id=hypothesis.cause_finding_id,
                    cause_event=_snapshot(hypothesis.cause_event),
                    effect_finding_ids=list(hypothesis.effect_finding_ids),
                    evidence_event_ids=list(hypothesis.evidence_event_ids),
                )
                for rank, hypothesis in enumerate(hypotheses, start=1)
            ],
            "cited_events": [_stored(stored) for stored in cited_events],
            "trace_ids": trace_ids,
            "trace_events": [
                TraceEventModel(
                    received_at=item.event.received_at,
                    event=json.loads(item.event.document),
                    finding_ids=list(item.finding_ids),
                )
                for item in trace_events
            ],
        }
    )


_SPOOL_BYTES: Final = 16 * 1024 * 1024
_CHUNK_BYTES: Final = 64 * 1024


def _chunks(spool: IO[bytes]) -> Iterator[bytes]:
    """The spooled capsule in chunks; the spool is closed when the response ends."""
    try:
        while chunk := spool.read(_CHUNK_BYTES):
            yield chunk
    finally:
        spool.close()


@router.get(
    "/{incident_id}/capsule",
    summary="Export an incident as an Incident Capsule (ZIP)",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {MEDIA_TYPE: {}},
            "description": "The capsule: a ZIP file with the incident's manifest, documents, "
            "events, offline report, and checksums (capsule format version 1).",
        },
        **OPERATOR_RESPONSES,
        **FORBIDDEN_RESPONSE,
        _NOT_FOUND: {"model": Problem, "description": "There is no incident with this id."},
    },
)
async def export_capsule(
    request: Request,
    operator: SignedInOperator,
    incident_id: Annotated[str, Path(max_length=36, description="The incident's id.")],
) -> StreamingResponse:
    """Export one incident as an Incident Capsule (ADR-014), for responders and admins.

    The capsule holds event content as stored; share it only with people who
    may see it. An incident that was merged into another one exports as that
    one. Every export is recorded in the audit log before the capsule is
    handed out, and logged with the operator's name.
    """
    if not is_uuid_text(incident_id):
        raise HTTPException(_NOT_FOUND, "There is no incident with this id.")
    await require_permission(
        request,
        operator,
        Permission.EXPORT_CAPSULES,
        action=AuditAction.CAPSULE_EXPORT,
        target_kind=TargetKind.INCIDENT,
        target=incident_id,
    )
    settings: Settings = request.app.state.settings
    rule_set: RuleSet = request.app.state.rules
    try:
        content = await run_in_threadpool(
            assemble_capsule,
            store_of(request),
            incident_id,
            rule_set,
            exported_by=operator.name,
            now=datetime.now(UTC),
            window_seconds=settings.correlation_window_seconds,
        )
    except StoreError as error:
        raise store_unavailable(error) from error
    if content is None:
        raise HTTPException(_NOT_FOUND, "There is no incident with this id.")
    spool: IO[bytes] = SpooledTemporaryFile(max_size=_SPOOL_BYTES)  # noqa: SIM115 (closed by _chunks)
    exported = content.incident.incident_id
    try:
        await run_in_threadpool(write_capsule, content, spool, producer_version=__version__)
        size = spool.tell()
        spool.seek(0)
        # No capsule leaves without its audit entry.
        await run_in_threadpool(
            store_of(request).record_audit,
            NewAuditEntry(
                occurred_at=datetime.now(UTC),
                actor=operator_actor(operator.name),
                action=AuditAction.CAPSULE_EXPORT,
                target_kind=TargetKind.INCIDENT,
                target=exported,
                details={
                    "findings": len(content.findings),
                    "events": len(content.events),
                    "complete": content.complete,
                    "bytes": size,
                },
            ),
        )
    except StoreError as error:
        spool.close()
        raise store_unavailable(error) from error
    except BaseException:
        spool.close()
        raise
    logger.info(
        "capsule exported",
        extra={
            "operator": operator.name,
            "incident_id": exported,
            "findings": len(content.findings),
            "events": len(content.events),
            "complete": content.complete,
            "bytes": size,
        },
    )
    return StreamingResponse(
        _chunks(spool),
        media_type=MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{file_name(exported)}"',
            "Content-Length": str(size),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
