"""Aggregate router for version 1 of the HTTP API."""

from fastapi import APIRouter

from debuglens_api.api.v1 import (
    analyses,
    audit_log,
    devices,
    events,
    findings,
    health,
    incidents,
    integrations,
    operators,
    rules,
)

router = APIRouter(prefix="/api/v1")
router.include_router(health.router)
router.include_router(events.router)
router.include_router(devices.router)
router.include_router(operators.router)
router.include_router(rules.router)
router.include_router(findings.router)
router.include_router(incidents.router)
router.include_router(analyses.router)
router.include_router(audit_log.router)
router.include_router(integrations.router)
