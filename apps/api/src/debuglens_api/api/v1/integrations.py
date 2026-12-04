"""The state of each integration, for signed-in operators: ``GET /api/v1/integrations``.

Every state rests on something observed, never on configuration alone:

- the database answers a check made for this request;
- ingestion channels count the requests this API process accepted since it
  started (:mod:`debuglens_api.activity`): ``connected`` when one arrived
  within the last 15 minutes, ``disconnected`` when one arrived earlier but
  none since, and ``configured`` or ``not_configured`` when none arrived;
- AI analysis is ``connected`` when the configured provider answered its
  latest finished analysis, ``disconnected`` when it did not, and
  ``configured`` before any analysis finished; the provider is never
  contacted to fill this page.
"""

import logging
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Final

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from debuglens_api.activity import Channel, ChannelActivity, IngestionActivity
from debuglens_api.ai.provider import AnalysisProvider
from debuglens_api.api.v1.dependencies import (
    OPERATOR_RESPONSES,
    SignedInOperator,
    store_of,
    store_unavailable,
)
from debuglens_api.config import Settings
from debuglens_api.storage.base import Analysis, StoreError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/integrations", tags=["integrations"])

WINDOW: Final = timedelta(minutes=15)
"""Traffic within this window makes a channel ``connected``."""


class IntegrationState(StrEnum):
    """What an integration's state is, from what the API observed."""

    CONNECTED = "connected"
    """Working now: traffic within the window, or a check that succeeded."""

    DISCONNECTED = "disconnected"
    """Worked before, but not now: no traffic within the window, or a failed check."""

    CONFIGURED = "configured"
    """Set up, but nothing has shown yet that it works."""

    NOT_CONFIGURED = "not_configured"
    """Not set up, as far as the API can tell."""

    DISABLED = "disabled"
    """Switched off in the API's settings."""

    UNSUPPORTED = "unsupported"
    """Not available in this version of DebugLens Edge."""


class IntegrationStatus(BaseModel):
    """One integration and its state."""

    model_config = ConfigDict(frozen=True)

    integration: str = Field(description="A stable id, such as mqtt_bridge.")
    name: str = Field(description="The integration's name.")
    state: IntegrationState
    summary: str = Field(description="Why the integration is in this state, in one sentence.")
    next_step: str | None = Field(
        default=None,
        description="What to do next, in one sentence; null when the integration is connected.",
    )
    last_activity_at: datetime | None = Field(
        default=None, description="The latest observed activity; null if there was none."
    )
    requests: int | None = Field(
        default=None, description="Requests accepted since the API started, for ingestion."
    )
    events: int | None = Field(
        default=None, description="Events in those requests that are stored, for ingestion."
    )
    devices: int | None = Field(
        default=None, description="Devices that sent those requests, for ingestion."
    )


class IntegrationReport(BaseModel):
    """The state of every integration."""

    model_config = ConfigDict(frozen=True)

    checked_at: datetime = Field(description="When this report was made.")
    api_started_at: datetime = Field(
        description="When the API process started: traffic is counted from then on."
    )
    window_seconds: int = Field(description="Traffic within this window counts as connected.")
    integrations: list[IntegrationStatus]


@router.get("", summary="The state of each integration", responses=OPERATOR_RESPONSES)
async def list_integrations(request: Request, operator: SignedInOperator) -> IntegrationReport:
    """Report each integration's state from checks and observed traffic."""
    settings: Settings = request.app.state.settings
    activity: IngestionActivity = request.app.state.activity
    provider: AnalysisProvider | None = request.app.state.ai_provider
    store = store_of(request)
    now = datetime.now(UTC)
    database = await _database(request, settings)
    try:
        devices = await run_in_threadpool(store.list_devices)
        latest = (
            None
            if provider is None
            else await run_in_threadpool(
                store.latest_finished_analysis, provider.name, provider.url
            )
        )
    except StoreError as error:
        raise store_unavailable(error) from error
    registered = sum(1 for device in devices if device.active)
    logger.info("integrations listed", extra={"operator": operator.name})
    return IntegrationReport(
        checked_at=now,
        api_started_at=activity.started_at,
        window_seconds=int(WINDOW.total_seconds()),
        integrations=[
            database,
            _http_ingestion(activity, registered, now),
            _sdk(activity, registered, now),
            _mqtt_bridge(activity, now),
            _otlp(activity, settings, registered, now),
            IntegrationStatus(
                integration="opentelemetry_traces_metrics",
                name="OpenTelemetry traces and metrics",
                state=IntegrationState.UNSUPPORTED,
                summary="The API receives OpenTelemetry logs only, over OTLP/HTTP; traces, "
                "metrics, and OTLP/gRPC are not supported.",
                next_step="Nothing to do: this version cannot receive them, and no setting "
                "changes that; export logs over OTLP/HTTP instead.",
            ),
            _ai(provider, latest),
        ],
    )


async def _database(request: Request, settings: Settings) -> IntegrationStatus:
    backend = "SQLite" if settings.postgresql_url is None else "PostgreSQL"
    try:
        await run_in_threadpool(store_of(request).check)
    except StoreError:
        logger.warning("database check failed", exc_info=True)
        return IntegrationStatus(
            integration="database",
            name=f"Database ({backend})",
            state=IntegrationState.DISCONNECTED,
            summary="The database did not answer a check just now; stored data cannot be read "
            "or written.",
            next_step=(
                "Read the API's log for the database error, and check that the data directory "
                "(DEBUGLENS_API_DATA_DIR) is writable and its disk is not full."
                if settings.postgresql_url is None
                else "Read the API's log for the database error, and check that the PostgreSQL "
                "server runs and that the API host can reach it."
            ),
        )
    return IntegrationStatus(
        integration="database",
        name=f"Database ({backend})",
        state=IntegrationState.CONNECTED,
        summary=f"The {backend} database answered a check just now.",
        last_activity_at=datetime.now(UTC),
    )


def _traffic(
    integration: str,
    name: str,
    seen: ChannelActivity,
    now: datetime,
    *,
    idle: tuple[IntegrationState, str, str],
    what: str,
    when_disconnected: str,
) -> IntegrationStatus:
    """A channel's state from its traffic; ``idle`` (state, summary, next step) when none."""
    if seen.last_at is None:
        state, summary, next_step = idle
        return IntegrationStatus(
            integration=integration,
            name=name,
            state=state,
            summary=summary,
            next_step=next_step,
            requests=seen.requests,
            events=seen.events,
            devices=seen.devices,
        )
    next_step_now: str | None
    if now - seen.last_at <= WINDOW:
        state = IntegrationState.CONNECTED
        summary = f"{what} arrived within the last 15 minutes."
        next_step_now = None
    else:
        state = IntegrationState.DISCONNECTED
        summary = f"{what} arrived since the API started, but none within the last 15 minutes."
        next_step_now = when_disconnected
    return IntegrationStatus(
        integration=integration,
        name=name,
        state=state,
        summary=summary,
        next_step=next_step_now,
        last_activity_at=seen.last_at,
        requests=seen.requests,
        events=seen.events,
        devices=seen.devices,
    )


def _devices_registered(
    registered: int, how: str, *, send: str, register_first: str
) -> tuple[IntegrationState, str, str]:
    """The idle state of a channel that registered devices use.

    Args:
        registered: The number of active devices.
        how: What the devices send, for the summary.
        send: The next step when devices are registered.
        register_first: The next step when no device is registered.
    """
    if registered:
        devices = "One device is" if registered == 1 else f"{registered} devices are"
        return (
            IntegrationState.CONFIGURED,
            f"{devices} registered, but none has sent {how} since the API started.",
            send,
        )
    return (
        IntegrationState.NOT_CONFIGURED,
        "No device is registered: register one on the API host with "
        "'debuglens-api devices add <device-id>'.",
        register_first,
    )


def _http_ingestion(
    activity: IngestionActivity, registered: int, now: datetime
) -> IntegrationStatus:
    return _traffic(
        "http_ingestion",
        "HTTP ingestion (POST /api/v1/events)",
        activity.of(Channel.SDK, Channel.MQTT_BRIDGE, Channel.HTTP),
        now,
        idle=_devices_registered(
            registered,
            "events",
            send="Send events with a registered device's token, for example simulated ones "
            "with 'debuglens-simulator run'.",
            register_first="Once a device is registered, send events with its token, for "
            "example simulated ones with 'debuglens-simulator run'.",
        ),
        what="Event batches",
        when_disconnected="Check that the devices still run and can reach this API's "
        "address; traffic is counted again from each restart of the API.",
    )


def _sdk(activity: IngestionActivity, registered: int, now: datetime) -> IntegrationStatus:
    return _traffic(
        "sdk",
        "DebugLens SDK",
        activity.of(Channel.SDK),
        now,
        idle=_devices_registered(
            registered,
            "events with the DebugLens SDK",
            send="Send events with the DebugLens SDK and a registered device's token "
            "(examples/sdk), or simulate devices with 'debuglens-simulator run'.",
            register_first="Once a device is registered, send events with the DebugLens "
            "SDK and its token (examples/sdk), or simulate devices with "
            "'debuglens-simulator run'.",
        ),
        what="Batches from the DebugLens SDK",
        when_disconnected="Check that the applications that use the SDK still run and can "
        "reach this API; the SDK keeps undelivered events and retries.",
    )


def _mqtt_bridge(activity: IngestionActivity, now: datetime) -> IntegrationStatus:
    return _traffic(
        "mqtt_bridge",
        "MQTT bridge",
        activity.of(Channel.MQTT_BRIDGE),
        now,
        idle=(
            IntegrationState.NOT_CONFIGURED,
            "No events from an MQTT bridge since the API started. The API sees a bridge only "
            "through the events it forwards, so a bridge with nothing to forward looks the "
            "same.",
            "Optional: to receive events that devices publish to an MQTT broker, run "
            "'debuglens-mqtt-bridge' with their tokens (apps/mqtt-bridge/README.md).",
        ),
        what="Batches forwarded by the MQTT bridge",
        when_disconnected="Read the bridge's log, which says whether it is connected to the "
        "broker, and check that devices still publish.",
    )


def _otlp(
    activity: IngestionActivity, settings: Settings, registered: int, now: datetime
) -> IntegrationStatus:
    name = "OpenTelemetry logs (OTLP/HTTP)"
    if not settings.otlp_enabled:
        return IntegrationStatus(
            integration="opentelemetry_logs",
            name=name,
            state=IntegrationState.DISABLED,
            summary="The receiver is switched off (DEBUGLENS_API_OTLP_ENABLED=false).",
            next_step="Optional: to receive OpenTelemetry logs, set "
            "DEBUGLENS_API_OTLP_ENABLED=true and restart the API.",
        )
    state, summary, next_step = _devices_registered(
        registered,
        "OpenTelemetry logs",
        send="Optional: point an OTLP/HTTP log exporter at this API with a registered "
        "device's token (docs/opentelemetry.md).",
        register_first="Optional: once a device is registered, point an OTLP/HTTP log "
        "exporter at this API with its token (docs/opentelemetry.md).",
    )
    if state is IntegrationState.CONFIGURED:
        summary += " Exporters send to /api/v1/otlp/v1/logs."
    return _traffic(
        "opentelemetry_logs",
        name,
        activity.of(Channel.OTLP),
        now,
        idle=(state, summary, next_step),
        what="OTLP log exports",
        when_disconnected="Check that the exporter or Collector still runs and can reach this API.",
    )


def _ai(provider: AnalysisProvider | None, latest: Analysis | None) -> IntegrationStatus:
    name = "AI analysis"
    if provider is None:
        return IntegrationStatus(
            integration="ai_analysis",
            name=name,
            state=IntegrationState.DISABLED,
            summary="AI analysis is off (DEBUGLENS_API_AI_PROVIDER is not set); everything "
            "else works without it.",
            next_step="Optional: to switch it on, set DEBUGLENS_API_AI_PROVIDER (ollama or "
            "anthropic) and its settings, and restart the API.",
        )
    name = f"AI analysis ({provider.name}, {provider.model})"
    ollama = provider.name == "ollama"
    if latest is None:
        return IntegrationStatus(
            integration="ai_analysis",
            name=name,
            state=IntegrationState.CONFIGURED,
            summary="Configured, but no analysis has finished yet: the API contacts the "
            "provider only when an operator requests an analysis.",
            next_step=(
                "Before requesting an analysis on an incident's page, check on the Ollama "
                f"host that Ollama runs and has the model: 'ollama list' lists {provider.model}."
                if ollama
                else "Request an analysis on an incident's page; the state changes when it "
                "finishes."
            ),
        )
    if latest.answered_by is not None:
        return IntegrationStatus(
            integration="ai_analysis",
            name=name,
            state=IntegrationState.CONNECTED,
            summary="The provider answered the latest finished analysis.",
            last_activity_at=latest.completed_at,
        )
    return IntegrationStatus(
        integration="ai_analysis",
        name=name,
        state=IntegrationState.DISCONNECTED,
        summary=f"The provider did not answer the latest finished analysis: {latest.error}",
        next_step=(
            "Start Ollama ('ollama serve') or check its URL, pull the model if it is missing "
            f"('ollama pull {provider.model}'), then request a new analysis."
            if ollama
            else "Fix what the summary names (the API key, the account, or the network), then "
            "request a new analysis."
        ),
        last_activity_at=latest.completed_at,
    )
