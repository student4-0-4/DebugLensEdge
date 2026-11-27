"""FastAPI application factory."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.telemetry import TelemetryConfig

from debuglens_api import __version__
from debuglens_api.api.v1.router import router as api_v1_router
from debuglens_api.config import Settings, get_settings
from debuglens_api.correlation.engine import run_correlation
from debuglens_api.logging_config import configure_logging
from debuglens_api.middleware import RequestLoggingMiddleware
from debuglens_api.problems import install_problem_handlers
from debuglens_api.retention import run_retention
from debuglens_api.rules.engine import run_rule_evaluation
from debuglens_api.rules.loader import load_rules
from debuglens_api.rules.model import RuleSet
from debuglens_api.security.rate_limit import TokenBucketLimiter
from debuglens_api.storage.factory import describe_store, open_store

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

    Raises:
        RuleError: If the rule files in ``DEBUGLENS_API_RULES_DIR`` are invalid.
    """
    if settings is None:
        settings = get_settings()
    configure_logging(level=settings.log_level, log_format=settings.log_format)
    retention_days = settings.retention_days
    rules = load_rules(settings.rules_dir)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Opened at startup so that an unusable database stops the server
        # instead of failing requests later.
        store = open_store(settings)
        app.state.store = store
        logger.info(
            "event store opened",
            extra={"backend": settings.storage_backend, "database": describe_store(settings)},
        )
        _log_rules(rules)
        # Both always run, also without rules, so that their queues drain.
        tasks = [
            asyncio.create_task(run_rule_evaluation(store, rules.active)),
            asyncio.create_task(
                run_correlation(
                    store, rules.hypotheses, window_seconds=settings.correlation_window_seconds
                )
            ),
        ]
        if retention_days:
            logger.info(
                "event retention enabled",
                extra={f"{kind.value}_days": days for kind, days in retention_days.items()},
            )
            tasks.append(asyncio.create_task(run_retention(store, retention_days)))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            store.close()

    docs_enabled = settings.resolved_api_docs_enabled
    app = FastAPI(
        title=API_TITLE,
        version=__version__,
        summary="Local-first IoT diagnostics and security intelligence API.",
        docs_url="/api/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs_enabled else None,
        telemetry=NATIVE_TELEMETRY_DISABLED,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.rules = rules
    app.state.ingest_limiter = TokenBucketLimiter(per_minute=settings.ingest_rate_limit_per_minute)
    install_problem_handlers(app)
    app.include_router(api_v1_router)

    cors_origins = settings.resolved_cors_allowed_origins
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cors_origins),
            allow_methods=["GET"],
            # The dashboard sends operator tokens as bearer headers (ADR-010);
            # no cookies, so credentials stay disallowed.
            allow_headers=["Authorization"],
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


def _log_rules(rules: RuleSet) -> None:
    if rules.directory is None:
        logger.info("detection rules not configured; no rules are evaluated")
        return
    logger.info(
        "detection rules loaded",
        extra={
            "rules_dir": str(rules.directory.resolve()),
            "files": len(rules.files),
            "rules": len(rules.rules),
            "enabled": len(rules.active),
            "hypothesis_rules": len(rules.hypotheses),
        },
    )
