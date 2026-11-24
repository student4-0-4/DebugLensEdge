"""Health endpoints (contract: docs/api/contracts.md)."""

from typing import Final, Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field

from debuglens_api import __version__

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


@router.get("/live", summary="Liveness probe")
async def get_liveness(response: Response) -> LivenessResponse:
    """Report that the API process is alive and serving requests.

    The probe performs no dependency checks because the service has no
    dependencies yet. A separate readiness probe will be added together with
    the first dependency (for example a database).
    """
    response.headers["Cache-Control"] = "no-store"
    return LivenessResponse(status="ok", service=SERVICE_NAME, version=__version__)
