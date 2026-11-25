"""Device endpoints for operators (contract: docs/api/contracts.md, ADR-010)."""

import logging
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from debuglens_api.api.v1.dependencies import (
    OPERATOR_RESPONSES,
    SignedInOperator,
    store_of,
    store_unavailable,
)
from debuglens_api.storage.base import DeviceSummary, StoreError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/devices", tags=["devices"])


class DeviceModel(BaseModel):
    """A registered device and what is stored for it."""

    model_config = ConfigDict(frozen=True)

    device_id: str = Field(examples=["greenhouse-node-07"])
    status: Literal["active", "revoked"] = Field(
        description="active: the device's token is accepted. revoked: it is not."
    )
    registered_at: datetime = Field(description="When the device was registered.")
    token_issued_at: datetime = Field(description="When the current token was issued.")
    revoked_at: datetime | None = Field(description="When the token was revoked, if it was.")
    event_count: int = Field(description="Events stored for the device.")
    last_received_at: datetime | None = Field(
        description="When the latest stored event of the device was received."
    )


class DeviceList(BaseModel):
    """All registered devices, ordered by id."""

    model_config = ConfigDict(frozen=True)

    devices: list[DeviceModel]


def _device_model(summary: DeviceSummary) -> DeviceModel:
    device = summary.device
    return DeviceModel(
        device_id=device.device_id,
        status="active" if device.active else "revoked",
        registered_at=device.created_at,
        token_issued_at=device.token_rotated_at or device.created_at,
        revoked_at=device.revoked_at,
        event_count=summary.event_count,
        last_received_at=summary.last_received_at,
    )


@router.get("", summary="List registered devices", responses=OPERATOR_RESPONSES)
async def list_devices(request: Request, operator: SignedInOperator) -> DeviceList:
    """List every registered device with its status and stored event count."""
    try:
        summaries = await run_in_threadpool(store_of(request).device_summaries)
    except StoreError as error:
        raise store_unavailable(error) from error
    logger.info("devices listed", extra={"operator": operator.name, "count": len(summaries)})
    return DeviceList(devices=[_device_model(summary) for summary in summaries])
