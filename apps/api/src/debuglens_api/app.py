"""FastAPI application factory."""

import logging
from typing import Final

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.telemetry import TelemetryConfig

from debuglens_api import __version__
from debuglens_api.api.v1.router import router as api_v1_router
from debuglens_api.config import Settings, get_settings
from debuglens_api.logging_config import configure_logging
from debuglens_api.middleware import RequestLoggingMiddleware
from debuglens_api.problems import install_problem_handlers

logger = logging.getLogger(__name__)

API_TITLE: Final = "DebugLens Edge API"

NATIVE_TELEMETRY_DISABLED: Final[TelemetryConfig] = {
    "tracing": False,
    "metrics": False,
    "logs": False,
    "operation_spans": False,
    "auto_configure": False,
}
"""FastAPI's built-in OpenTelemetry instrumentation, switched off explicitly.

FastAPI instruments requests against the global OpenTelemetry providers by
default and can add OTLP exporters when ``FASTAPI_OTEL_AUTO_CONFIGURE=true`` is
set. DebugLens sends no telemetry anywhere, so both are disabled here rather
than left to the environment (docs/security/baseline.md). Observability export,
if ever added, will be an explicit opt-in setting.
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build a fully configured FastAPI application.

    Args:
        settings: Settings to use. Defaults to settings loaded from the
            ``DEBUGLENS_API_*`` environment variables.

    Returns:
        The configured application, ready to be served by an ASGI server.
    """
    if settings is None:
        settings = get_settings()
    configure_logging(level=settings.log_level, log_format=settings.log_format)

    docs_enabled = settings.resolved_api_docs_enabled
    app = FastAPI(
        title=API_TITLE,
        version=__version__,
        summary="Local-first IoT diagnostics and security intelligence API.",
        docs_url="/api/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs_enabled else None,
        telemetry=NATIVE_TELEMETRY_DISABLED,
    )
    app.state.settings = settings
    install_problem_handlers(app)
    app.include_router(api_v1_router)

    cors_origins = settings.resolved_cors_allowed_origins
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cors_origins),
            allow_methods=["GET"],
            allow_headers=[],
            allow_credentials=False,
            max_age=600,
        )
    # Added last, so it is the outermost middleware and also observes CORS
    # preflight responses.
    app.add_middleware(RequestLoggingMiddleware)

    logger.info(
        "application configured",
        extra={
            "version": __version__,
            "environment": settings.environment,
            "cors_allowed_origins": list(cors_origins),
            "api_docs_enabled": docs_enabled,
        },
    )
    return app
