"""FastAPI application factory."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Final

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool
from fastapi.telemetry import TelemetryConfig

from debuglens_api import __version__
from debuglens_api.activity import IngestionActivity
from debuglens_api.ai.factory import open_provider
from debuglens_api.ai.provider import AnalysisProvider
from debuglens_api.ai.worker import SWITCHED_OFF, run_analyses
from debuglens_api.api.v1.otlp import router as otlp_router
from debuglens_api.api.v1.router import router as api_v1_router
from debuglens_api.config import Settings, get_settings
from debuglens_api.correlation.engine import run_correlation
from debuglens_api.logging_config import configure_logging
from debuglens_api.middleware import ApiCorsMiddleware, RequestLoggingMiddleware
from debuglens_api.problems import install_problem_handlers
from debuglens_api.retention import run_retention
from debuglens_api.rules.engine import run_rule_evaluation
from debuglens_api.rules.loader import load_rules
from debuglens_api.rules.model import RuleSet
from debuglens_api.security.rate_limit import TokenBucketLimiter
from debuglens_api.storage.base import Store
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
    analysis_wake = asyncio.Event()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Opened at startup so that an unusable database, or an AI provider
        # that is not installed, stops the server instead of failing requests.
        store = open_store(settings)
        app.state.store = store
        tasks: list[asyncio.Task[None]] = []
        provider: AnalysisProvider | None = None
        try:
            logger.info(
                "event store opened",
                extra={"backend": settings.storage_backend, "database": describe_store(settings)},
            )
            _log_rules(rules)
            # Both always run, also without rules, so that their queues drain.
            tasks.append(
                asyncio.create_task(
                    run_rule_evaluation(store, rules.active, anomalies=rules.active_anomalies)
                )
            )
            tasks.append(
                asyncio.create_task(
                    run_correlation(
                        store,
                        rules.hypotheses,
                        window_seconds=settings.correlation_window_seconds,
                    )
                )
            )
            if retention_days:
                logger.info(
                    "event retention enabled",
                    extra={f"{kind.value}_days": days for kind, days in retention_days.items()},
                )
            if settings.audit_retention_days is not None:
                logger.info(
                    "audit log retention enabled",
                    extra={"days": settings.audit_retention_days},
                )
            if retention_days or settings.audit_retention_days is not None:
                tasks.append(
                    asyncio.create_task(
                        run_retention(
                            store,
                            retention_days,
                            audit_retention_days=settings.audit_retention_days,
                        )
                    )
                )
            provider = open_provider(settings)
            app.state.ai_provider = provider
            await _start_analyses(store, provider, settings, analysis_wake, tasks)
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            if provider is not None:
                provider.close()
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
    app.state.ai_provider = None  # opened at startup
    app.state.analysis_wake = analysis_wake
    app.state.ingest_limiter = TokenBucketLimiter(per_minute=settings.ingest_rate_limit_per_minute)
    app.state.activity = IngestionActivity(started_at=datetime.now(UTC))
    install_problem_handlers(app)
    _include_routers(app, settings)

    cors_origins = settings.resolved_cors_allowed_origins
    if cors_origins:
        # GET everywhere; POST only to request AI analyses (ADR-015).
        app.add_middleware(ApiCorsMiddleware, origins=cors_origins)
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
            "otlp_enabled": settings.otlp_enabled,
        },
    )
    return app


def _include_routers(app: FastAPI, settings: Settings) -> None:
    app.include_router(api_v1_router)
    if settings.otlp_enabled:  # OTLP/HTTP log ingestion (ADR-018)
        app.include_router(otlp_router, prefix="/api/v1")


async def _start_analyses(
    store: Store,
    provider: AnalysisProvider | None,
    settings: Settings,
    wake: asyncio.Event,
    tasks: list[asyncio.Task[None]],
) -> None:
    """Start the AI analysis worker, or fail the analyses that wait while AI is off."""
    if provider is None:
        failed = await run_in_threadpool(
            store.fail_waiting_analyses, SWITCHED_OFF, datetime.now(UTC)
        )
        if failed:
            logger.warning(
                "AI analysis is off; waiting analyses failed", extra={"analyses": failed}
            )
        return
    logger.info(
        "AI analysis enabled",
        extra={
            "provider": provider.name,
            "location": provider.location.value,
            "model": provider.model,
            "url": provider.url,
            "timeout_seconds": settings.ai_timeout_seconds,
        },
    )
    tasks.append(
        asyncio.create_task(
            run_analyses(store, provider, timeout_seconds=settings.ai_timeout_seconds, wake=wake)
        )
    )


def _log_rules(rules: RuleSet) -> None:
    if rules.directory is None:
        logger.info(
            "detection rules not configured; no rules are evaluated. Set "
            "DEBUGLENS_API_RULES_DIR to a directory of rule files, for example examples/rules"
        )
        return
    logger.info(
        "detection rules loaded",
        extra={
            "rules_dir": str(rules.directory.resolve()),
            "files": len(rules.files),
            "rules": len(rules.rules),
            "enabled": len(rules.active),
            "hypothesis_rules": len(rules.hypotheses),
            "anomaly_detectors": len(rules.anomalies),
            "anomaly_detectors_enabled": len(rules.active_anomalies),
        },
    )
