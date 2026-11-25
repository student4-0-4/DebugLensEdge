"""Health endpoints (contract: docs/api/contracts.md)."""

import logging
from typing import Final, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from debuglens_api import __version__
from debuglens_api.api.v1.dependencies import UNAVAILABLE, store_of
from debuglens_api.problems import Problem
from debuglens_api.storage.base import StoreError

logger = logging.getLogger(__name__)

SERVICE_NAME: Final = "debuglens-api"

router = APIRouter(prefix="/health", tags=["health"])


class LivenessResponse(BaseModel):
    """Payload of the liveness probe."""

    model_config = ConfigDict(frozen=True)

    status: Literal["ok"] = Field(
        description="Always 'ok' when the process is able to serve requests."
    )
    service: Literal["debuglens-api"] = Field(description="Identifier of the responding service.")
    version: str = Field(description="Version of the API service (PEP 440).", examples=["0.1.0"])


class ReadinessResponse(BaseModel):
    """Payload of the readiness probe."""

    model_config = ConfigDict(frozen=True)

    status: Literal["ready"] = Field(description="Always 'ready' with HTTP 200.")
    checks: dict[str, Literal["ok"]] = Field(
        description="Each dependency that was checked.", examples=[{"database": "ok"}]
    )


@router.get("/live", summary="Liveness probe")
async def get_liveness(response: Response) -> LivenessResponse:
    """Report that the API process is alive and serving requests.

    The probe performs no dependency checks; see the readiness probe.
    """
    response.headers["Cache-Control"] = "no-store"
    return LivenessResponse(status="ok", service=SERVICE_NAME, version=__version__)


@router.get(
    "/ready",
    summary="Readiness probe",
    responses={UNAVAILABLE: {"model": Problem, "description": "The database cannot be used."}},
)
async def get_readiness(request: Request, response: Response) -> ReadinessResponse:
    """Report whether the API can serve requests that need the database."""
    response.headers["Cache-Control"] = "no-store"
    try:
        await run_in_threadpool(store_of(request).check)
    except StoreError as error:
        logger.warning("readiness check failed", extra={"error": str(error)})
        raise HTTPException(
            UNAVAILABLE,
            "The event store is unavailable.",
            headers={"Cache-Control": "no-store"},
        ) from error
    return ReadinessResponse(status="ready", checks={"database": "ok"})
