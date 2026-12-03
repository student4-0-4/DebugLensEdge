"""Optional AI analysis of incidents, for signed-in operators (ADR-015).

``GET /api/v1/ai/provider`` says whether AI analysis is on and where requests
go; ``GET /api/v1/incidents/{incident_id}/analysis-request`` shows exactly what
the provider would receive; ``POST /api/v1/incidents/{incident_id}/analyses``
requests an analysis by quoting that request's SHA-256 digest;
``GET /api/v1/incidents/{incident_id}/analyses`` lists an incident's analyses;
and ``GET /api/v1/analyses/{analysis_id}`` returns one with its exact request
and the provider's raw answer. Analyses are AI-generated advice: nothing acts
on them. Reviewing and requesting need the responder or admin role, and every
request is recorded in the audit log (ADR-016).
"""

import asyncio
import json
import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, HTTPException, Path, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from debuglens import EventKind, Severity, new_event_id
from debuglens_api.access import Permission
from debuglens_api.ai.brief import build_brief
from debuglens_api.ai.provider import PROVIDER_LOCATIONS, AnalysisProvider, Location
from debuglens_api.ai.request import PreparedRequest, prepare_request
from debuglens_api.api.v1.dependencies import (
    FORBIDDEN_RESPONSE,
    OPERATOR_RESPONSES,
    SignedInOperator,
    require_permission,
    store_of,
    store_unavailable,
)
from debuglens_api.api.v1.events import read_bounded_body, require_json
from debuglens_api.api.v1.findings import is_uuid_text
from debuglens_api.api.v1.incidents import HypothesisModel
from debuglens_api.audit import operator_actor
from debuglens_api.config import ENV_PREFIX, Settings
from debuglens_api.problems import Problem, ProblemError, ValidationProblem
from debuglens_api.rules.model import RuleSet
from debuglens_api.storage.base import (
    MAX_KEPT_ANALYSES,
    Analysis,
    AnalysisRefusal,
    AnalysisRefusedError,
    AnalysisStatus,
    AuditAction,
    NewAnalysis,
    NewAuditEntry,
    StoreError,
    TargetKind,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["ai analysis"])

_NOT_FOUND: Final = 404
_CONFLICT: Final = 409
_UNPROCESSABLE: Final = 422
_TOO_MANY: Final = 429
_RETRY_AFTER_SECONDS: Final = 60
_MAX_APPROVAL_BYTES: Final = 1024
_NO_INCIDENT: Final = "There is no incident with this id."
_INCIDENT_ID = Annotated[str, Path(max_length=36, description="The incident's id.")]


class AiProviderInfo(BaseModel):
    """Whether AI analysis is on, and where its requests go."""

    model_config = ConfigDict(frozen=True)

    enabled: bool = Field(description="Whether an AI provider is configured.")
    provider: str | None = Field(
        description="The provider (`ollama` or `anthropic`), or null while AI analysis is off."
    )
    location: Location | None = Field(
        description="`local`: a model server that the operator runs. `remote`: a third-party "
        "service, so the brief leaves the installation."
    )
    model: str | None = Field(description="The model that is asked.")
    url: str | None = Field(description="Where requests are sent.")


class BriefCounts(BaseModel):
    """What a brief holds, and what it leaves out."""

    model_config = ConfigDict(frozen=True)

    findings: int = Field(description="Findings in the brief.")
    hypotheses: int = Field(description="Hypotheses in the brief.")
    events: int = Field(description="Events in the brief.")
    omitted_findings: int = Field(description="Findings of the incident left out.")
    omitted_events: int = Field(description="Selected events left out by the brief's limits.")


class AnalysisRequestPreview(BaseModel):
    """Exactly what the provider would receive for an incident, and the digest that approves it."""

    model_config = ConfigDict(frozen=True)

    incident_id: str = Field(description="The incident the request describes.")
    incident_updated_at: datetime = Field(description="When the incident last changed.")
    provider: str = Field(description="The provider that would receive the request.")
    location: Location = Field(description="Where the provider's model runs.")
    model: str = Field(description="The model that would be asked.")
    url: str = Field(description="Where the request would be sent.")
    headers: dict[str, str] = Field(
        description="The headers DebugLens would set, other than credentials."
    )
    body: dict[str, Any] = Field(description="The exact request body.")
    brief: dict[str, Any] = Field(
        description="The brief that the body carries as text, as a JSON object for reading."
    )
    sha256: str = Field(
        description="SHA-256 digest of the body (compact UTF-8 JSON); quote it to approve."
    )
    bytes: int = Field(description="Size of the body in bytes.")
    counts: BriefCounts


class AnalysisApproval(BaseModel):
    """The body of ``POST /api/v1/incidents/{incident_id}/analyses``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    request_sha256: str = Field(
        pattern=r"^[0-9a-f]{64}$",
        description="The `sha256` of the analysis request the operator reviewed.",
    )


class StatementModel(BaseModel):
    """A statement of the summary, with the findings and events it cites."""

    model_config = ConfigDict(frozen=True)

    text: str
    finding_ids: list[str]
    event_ids: list[str]


class RankedHypothesisModel(BaseModel):
    """A hypothesis in the model's ranking, as the brief stated it."""

    model_config = ConfigDict(frozen=True)

    rank: int = Field(description="1 for the cause the model considers most likely.")
    hypothesis: HypothesisModel = Field(
        description="The hypothesis as it was when the analysis was requested."
    )
    reason: str
    finding_ids: list[str]
    event_ids: list[str]


class RejectionModel(BaseModel):
    """A part of the answer that was left out, and why."""

    model_config = ConfigDict(frozen=True)

    part: Literal["summary", "ranking"]
    reason: str


class CitedFindingModel(BaseModel):
    """A finding that the analysis cites, as the brief stated it."""

    model_config = ConfigDict(frozen=True)

    finding_id: str
    title: str
    rule_id: str
    device_id: str


class CitedEventModel(BaseModel):
    """An event that the analysis cites, as the brief stated it."""

    model_config = ConfigDict(frozen=True)

    event_id: str
    name: str
    kind: EventKind
    severity: Severity
    device_id: str
    occurred_at: datetime
    stored: bool = Field(description="Whether the event was still stored when the brief was made.")


class AnalysisModel(BaseModel):
    """An AI analysis of an incident: advice that cites its evidence, never a verdict."""

    model_config = ConfigDict(frozen=True)

    analysis_id: str = Field(description="The analysis's id (a UUID that grows with time).")
    incident_id: str = Field(description="The analyzed incident.")
    ai_generated: Literal[True] = Field(
        default=True, description="Always true: the content was written by an AI model."
    )
    status: AnalysisStatus = Field(
        description="`pending`, `running`, `completed`, or `failed` (see `error`)."
    )
    provider: str
    location: Location | None
    model: str = Field(description="The model asked.")
    answered_by: str | None = Field(
        description="The model that answered, as the provider reported it."
    )
    requested_by: str = Field(description="The operator who requested the analysis.")
    requested_at: datetime
    incident_updated_at: datetime = Field(
        description="When the incident had last changed when the analysis was requested."
    )
    started_at: datetime | None
    completed_at: datetime | None
    request_sha256: str = Field(description="SHA-256 digest of the exact request body.")
    request_bytes: int
    summary: list[StatementModel] = Field(description="The checked statements of the summary.")
    ranking: list[RankedHypothesisModel] = Field(
        description="The checked ranking of the hypotheses, most likely cause first."
    )
    rejected: list[RejectionModel] = Field(description="Parts of the answer left out, and why.")
    cited_findings: list[CitedFindingModel]
    cited_events: list[CitedEventModel]
    error: str | None = Field(description="Why a failed analysis failed.")


class AnalysisList(BaseModel):
    """An incident's analyses."""

    model_config = ConfigDict(frozen=True)

    analyses: list[AnalysisModel] = Field(
        description=f"The newest first; the {MAX_KEPT_ANALYSES} newest are kept."
    )


class RequestRecord(BaseModel):
    """The exact request that was approved and sent."""

    model_config = ConfigDict(frozen=True)

    url: str
    body: dict[str, Any]


class LabelModel(BaseModel):
    """What a label of the brief stands for."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["finding", "event", "hypothesis"]
    id: str | None = Field(description="The finding's or event's id.")
    rank: int | None = Field(description="The hypothesis's rank when the brief was made.")


class AnalysisDetail(AnalysisModel):
    """An analysis with its exact request, its labels, and the provider's raw answer."""

    request: RequestRecord
    labels: dict[str, LabelModel] = Field(description="What each label of the brief stands for.")
    output: str | None = Field(description="The provider's answer before the checks.")


def _provider_of(request: Request) -> AnalysisProvider | None:
    provider: AnalysisProvider | None = request.app.state.ai_provider
    return provider


def _required_provider(request: Request) -> AnalysisProvider:
    provider = _provider_of(request)
    if provider is None:
        raise ProblemError(
            _CONFLICT,
            f"AI analysis is off: no AI provider is configured ({ENV_PREFIX}AI_PROVIDER).",
            extensions={"reason": "ai_off"},
        )
    return provider


async def _prepared(
    request: Request, incident_id: str, provider: AnalysisProvider
) -> PreparedRequest:
    settings: Settings = request.app.state.settings
    rule_set: RuleSet = request.app.state.rules
    try:
        brief = await run_in_threadpool(
            build_brief,
            store_of(request),
            incident_id,
            rule_set,
            window_seconds=settings.correlation_window_seconds,
        )
    except StoreError as error:
        raise store_unavailable(error) from error
    if brief is None:
        raise HTTPException(_NOT_FOUND, _NO_INCIDENT)
    return await run_in_threadpool(prepare_request, provider, brief)


@router.get("/ai/provider", summary="Whether AI analysis is on", responses=OPERATOR_RESPONSES)
async def ai_provider(request: Request, operator: SignedInOperator) -> AiProviderInfo:  # noqa: ARG001 (signed-in operators only)
    """Say whether AI analysis is on, which provider and model it uses, and where it sends."""
    provider = _provider_of(request)
    if provider is None:
        return AiProviderInfo(enabled=False, provider=None, location=None, model=None, url=None)
    return AiProviderInfo(
        enabled=True,
        provider=provider.name,
        location=provider.location,
        model=provider.model,
        url=provider.url,
    )


@router.get(
    "/incidents/{incident_id}/analysis-request",
    summary="Exactly what the AI provider would receive for an incident",
    responses={
        **OPERATOR_RESPONSES,
        **FORBIDDEN_RESPONSE,
        _NOT_FOUND: {"model": Problem, "description": "There is no incident with this id."},
        _CONFLICT: {"model": Problem, "description": "AI analysis is off."},
    },
)
async def preview_analysis_request(
    request: Request, operator: SignedInOperator, incident_id: _INCIDENT_ID
) -> AnalysisRequestPreview:
    """Build the request an analysis of the incident would send, without sending it."""
    if not is_uuid_text(incident_id):
        raise HTTPException(_NOT_FOUND, _NO_INCIDENT)
    await require_permission(
        request,
        operator,
        Permission.REQUEST_AI_ANALYSES,
        action=AuditAction.AI_ANALYSIS_REVIEW,
        target_kind=TargetKind.INCIDENT,
        target=incident_id,
    )
    provider = _required_provider(request)
    prepared = await _prepared(request, incident_id, provider)
    brief = prepared.brief
    logger.info(
        "AI analysis request reviewed",
        extra={
            "operator": operator.name,
            "incident_id": brief.incident.incident_id,
            "provider": provider.name,
            "bytes": prepared.size,
        },
    )
    return AnalysisRequestPreview(
        incident_id=brief.incident.incident_id,
        incident_updated_at=brief.incident.updated_at,
        provider=provider.name,
        location=provider.location,
        model=provider.model,
        url=provider.url,
        headers=provider.headers(),
        body=prepared.body,
        brief=brief.document,
        sha256=prepared.sha256,
        bytes=prepared.size,
        counts=BriefCounts(
            findings=len(brief.finding_labels),
            hypotheses=len(brief.hypothesis_labels),
            events=len(brief.event_labels),
            omitted_findings=brief.omitted_findings,
            omitted_events=brief.omitted_events,
        ),
    )


@router.post(
    "/incidents/{incident_id}/analyses",
    status_code=202,
    summary="Request an AI analysis of an incident",
    responses={
        **OPERATOR_RESPONSES,
        **FORBIDDEN_RESPONSE,
        _NOT_FOUND: {"model": Problem, "description": "There is no incident with this id."},
        _CONFLICT: {
            "model": Problem,
            "description": "AI analysis is off (`reason: ai_off`), the incident changed since "
            "the request was reviewed (`request_changed`), or an analysis of it has not ended "
            "(`analysis_in_progress`).",
        },
        _UNPROCESSABLE: {"model": ValidationProblem, "description": "The body is invalid."},
        _TOO_MANY: {"model": Problem, "description": "Too many analyses are waiting."},
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "description": "The SHA-256 digest of the reviewed analysis request.",
            "content": {
                "application/json": {
                    "schema": AnalysisApproval.model_json_schema(),
                    "example": {"request_sha256": "0" * 64},
                }
            },
        }
    },
)
async def request_analysis(
    request: Request, operator: SignedInOperator, incident_id: _INCIDENT_ID
) -> AnalysisModel:
    """Queue an AI analysis of the incident, with the request the operator reviewed.

    The request is built again; if it differs from the reviewed one (the
    incident changed), nothing is queued. The analysis runs in the background.
    It is queued together with its audit entry.
    """
    if not is_uuid_text(incident_id):
        raise HTTPException(_NOT_FOUND, _NO_INCIDENT)
    await require_permission(
        request,
        operator,
        Permission.REQUEST_AI_ANALYSES,
        action=AuditAction.AI_ANALYSIS_REQUEST,
        target_kind=TargetKind.INCIDENT,
        target=incident_id,
    )
    provider = _required_provider(request)
    approved = await _approval(request)
    prepared = await _prepared(request, incident_id, provider)
    if prepared.sha256 != approved:
        raise ProblemError(
            _CONFLICT,
            "The incident changed since you reviewed what would be sent: review the new request "
            "and approve it.",
            extensions={"reason": "request_changed"},
        )
    brief = prepared.brief
    now = datetime.now(UTC)
    analysis = NewAnalysis(
        analysis_id=str(new_event_id()),
        incident_id=brief.incident.incident_id,
        provider=provider.name,
        model=provider.model,
        url=provider.url,
        requested_by=operator.name,
        requested_at=now,
        incident_updated_at=brief.incident.updated_at,
        request=prepared.text,
        request_sha256=prepared.sha256,
        labels=prepared.labels_json(),
        event_ids=brief.event_ids,
    )
    entry = NewAuditEntry(
        occurred_at=now,
        actor=operator_actor(operator.name),
        action=AuditAction.AI_ANALYSIS_REQUEST,
        target_kind=TargetKind.INCIDENT,
        target=analysis.incident_id,
        details={
            "analysis_id": analysis.analysis_id,
            "provider": provider.name,
            "location": provider.location.value,
            "model": provider.model,
            "url": provider.url,
            "request_sha256": prepared.sha256,
            "bytes": prepared.size,
        },
    )
    try:
        await run_in_threadpool(store_of(request).add_analysis, analysis, audit=entry)
    except AnalysisRefusedError as error:
        raise _refusal(error.reason) from None
    except StoreError as error:
        raise store_unavailable(error) from error
    wake: asyncio.Event = request.app.state.analysis_wake
    wake.set()
    logger.info(
        "AI analysis requested",
        extra={
            "operator": operator.name,
            "incident_id": analysis.incident_id,
            "analysis_id": analysis.analysis_id,
            "provider": provider.name,
            "location": provider.location.value,
            "model": provider.model,
            "bytes": prepared.size,
        },
    )
    return _model(
        Analysis(
            analysis_id=analysis.analysis_id,
            incident_id=analysis.incident_id,
            status=AnalysisStatus.PENDING,
            provider=analysis.provider,
            model=analysis.model,
            url=analysis.url,
            requested_by=analysis.requested_by,
            requested_at=now,
            incident_updated_at=analysis.incident_updated_at,
            request_sha256=analysis.request_sha256,
            request_bytes=prepared.size,
            started_at=None,
            completed_at=None,
            answered_by=None,
            result=None,
            error=None,
        )
    )


@router.get(
    "/incidents/{incident_id}/analyses",
    summary="An incident's AI analyses, newest first",
    responses={
        **OPERATOR_RESPONSES,
        _NOT_FOUND: {"model": Problem, "description": "There is no incident with this id."},
    },
)
async def list_analyses(
    request: Request, operator: SignedInOperator, incident_id: _INCIDENT_ID
) -> AnalysisList:
    """List the incident's analyses; also while AI analysis is off."""
    if not is_uuid_text(incident_id):
        raise HTTPException(_NOT_FOUND, _NO_INCIDENT)
    store = store_of(request)
    try:
        incident = await run_in_threadpool(store.get_incident, incident_id)
        if incident is None:
            raise HTTPException(_NOT_FOUND, _NO_INCIDENT)
        analyses = await run_in_threadpool(
            store.analyses_of_incident, incident.incident_id, MAX_KEPT_ANALYSES
        )
    except StoreError as error:
        raise store_unavailable(error) from error
    # Debug level: the dashboard polls this while an analysis runs.
    logger.debug(
        "AI analyses listed",
        extra={"operator": operator.name, "incident_id": incident.incident_id},
    )
    return AnalysisList(analyses=[_model(analysis) for analysis in analyses])


@router.get(
    "/analyses/{analysis_id}",
    summary="One AI analysis with its exact request and the raw answer",
    responses={
        **OPERATOR_RESPONSES,
        _NOT_FOUND: {"model": Problem, "description": "There is no analysis with this id."},
    },
)
async def get_analysis(
    request: Request,
    operator: SignedInOperator,
    analysis_id: Annotated[str, Path(max_length=36, description="The analysis's id.")],
) -> AnalysisDetail:
    """Return one analysis, the request that was approved and sent, and the raw answer."""
    if not is_uuid_text(analysis_id):
        raise HTTPException(_NOT_FOUND, "There is no analysis with this id.")
    try:
        detail = await run_in_threadpool(store_of(request).get_analysis, analysis_id)
    except StoreError as error:
        raise store_unavailable(error) from error
    if detail is None:
        raise HTTPException(_NOT_FOUND, "There is no analysis with this id.")
    # The stored id, not the path parameter: nothing a client sends reaches the log.
    logger.info(
        "AI analysis read",
        extra={"operator": operator.name, "analysis_id": detail.analysis.analysis_id},
    )
    body: object = json.loads(detail.request)
    labels: object = json.loads(detail.labels)
    return AnalysisDetail.model_validate(
        {
            **_model(detail.analysis).model_dump(),
            "request": {
                "url": detail.analysis.url,
                "body": body if isinstance(body, dict) else {},
            },
            "labels": _label_models(labels if isinstance(labels, dict) else {}),
            "output": detail.output,
        }
    )


async def _approval(request: Request) -> str:
    """The digest of the request that the operator approved, from the JSON body."""
    require_json(request, "Send the approval as application/json.")
    body = await read_bounded_body(
        request,
        _MAX_APPROVAL_BYTES,
        f"The approval must not exceed {_MAX_APPROVAL_BYTES} bytes.",
    )
    try:
        approval = AnalysisApproval.model_validate_json(body)
    except ValidationError as error:
        raise ProblemError(
            _UNPROCESSABLE,
            "The request does not match the API contract.",
            extensions={
                "errors": [
                    {
                        "path": "/body" + "".join(f"/{part}" for part in issue["loc"]),
                        "message": issue["msg"],
                    }
                    for issue in error.errors(include_input=False, include_url=False)
                ]
            },
        ) from None
    return approval.request_sha256


def _refusal(reason: AnalysisRefusal) -> HTTPException | ProblemError:
    if reason is AnalysisRefusal.INCIDENT_GONE:
        return HTTPException(_NOT_FOUND, _NO_INCIDENT)
    if reason is AnalysisRefusal.EVIDENCE_GONE:
        return ProblemError(
            _CONFLICT,
            "Events of the incident were deleted since you reviewed the request: review the new "
            "request and approve it.",
            extensions={"reason": "request_changed"},
        )
    if reason is AnalysisRefusal.IN_PROGRESS:
        return ProblemError(
            _CONFLICT,
            "An analysis of this incident has not ended yet; wait for it before requesting "
            "another.",
            extensions={"reason": "analysis_in_progress"},
        )
    return ProblemError(
        _TOO_MANY,
        "Too many AI analyses are waiting; request this one again later.",
        headers={"Retry-After": str(_RETRY_AFTER_SECONDS)},
    )


def _model(analysis: Analysis) -> AnalysisModel:
    parts = _result_parts(analysis)
    return AnalysisModel.model_validate(
        {
            "analysis_id": analysis.analysis_id,
            "incident_id": analysis.incident_id,
            "status": analysis.status,
            "provider": analysis.provider,
            "location": PROVIDER_LOCATIONS.get(analysis.provider),
            "model": analysis.model,
            "answered_by": analysis.answered_by,
            "requested_by": analysis.requested_by,
            "requested_at": analysis.requested_at,
            "incident_updated_at": analysis.incident_updated_at,
            "started_at": analysis.started_at,
            "completed_at": analysis.completed_at,
            "request_sha256": analysis.request_sha256,
            "request_bytes": analysis.request_bytes,
            "error": analysis.error,
            **parts,
        }
    )


_EMPTY_PARTS: Final[Mapping[str, list[object]]] = {
    "summary": [],
    "ranking": [],
    "rejected": [],
    "cited_findings": [],
    "cited_events": [],
}


def _result_parts(analysis: Analysis) -> Mapping[str, list[object]]:
    """The checked answer of a completed analysis, in the shapes of the HTTP API."""
    if analysis.result is None:
        return _EMPTY_PARTS
    try:
        data = json.loads(analysis.result)
        parts: dict[str, list[object]] = {
            "summary": [
                StatementModel.model_validate(item).model_dump() for item in data["summary"]
            ],
            "ranking": [
                RankedHypothesisModel.model_validate(item).model_dump() for item in data["ranking"]
            ],
            "rejected": [
                RejectionModel.model_validate(item).model_dump() for item in data["rejected"]
            ],
            "cited_findings": [
                CitedFindingModel(
                    finding_id=item["id"],
                    title=item["title"],
                    rule_id=item["rule_id"],
                    device_id=item["device_id"],
                ).model_dump()
                for item in data["cited_findings"]
            ],
            "cited_events": [
                CitedEventModel(
                    event_id=item["id"],
                    name=item["name"],
                    kind=item["event_kind"],
                    severity=item["severity"],
                    device_id=item["device_id"],
                    occurred_at=item["occurred_at"],
                    stored=item["stored"],
                ).model_dump()
                for item in data["cited_events"]
            ],
        }
    except (KeyError, TypeError, ValueError):  # ValidationError is a ValueError
        # Stored by this service; this guards against a database edited by hand.
        logger.warning(
            "stored AI analysis result skipped: unreadable",
            extra={"analysis_id": analysis.analysis_id},
        )
        return _EMPTY_PARTS
    return parts


def _label_models(labels: Mapping[str, object]) -> dict[str, dict[str, object]]:
    models: dict[str, dict[str, object]] = {}
    for label, described in labels.items():
        if not isinstance(described, dict):
            continue
        kind = described.get("kind")
        if kind in {"finding", "event"}:
            models[label] = {"kind": kind, "id": described.get("id"), "rank": None}
        elif kind == "hypothesis":
            hypothesis = described.get("hypothesis")
            rank = hypothesis.get("rank") if isinstance(hypothesis, dict) else None
            models[label] = {"kind": kind, "id": None, "rank": rank}
    return models
