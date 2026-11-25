"""Aggregate router for version 1 of the HTTP API."""

from fastapi import APIRouter

from debuglens_api.api.v1 import events, health

router = APIRouter(prefix="/api/v1")
router.include_router(health.router)
router.include_router(events.router)
