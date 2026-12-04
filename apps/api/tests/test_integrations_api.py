"""GET /api/v1/integrations: each integration's state, from checks and observed traffic."""

import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from otlp_testing import log_record, logs_request, protobuf_body

from debuglens import Event, HttpTransport, Source, TelemetryPayload, encode_batch
from debuglens_api.activity import (
    MAX_TRACKED_DEVICES,
    Channel,
    IngestionActivity,
    channel_of,
)
from debuglens_api.ai.provider import AnalysisProvider
from debuglens_api.api.v1.integrations import IntegrationState, _ai
from debuglens_api.app import create_app
from debuglens_api.config import Settings
from debuglens_api.devices import register_device
from debuglens_api.operators import register_operator
from debuglens_api.storage.base import Analysis, AnalysisStatus, StoreError
from debuglens_api.storage.sqlite import SqliteStore

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
SDK_AGENT = "debuglens-python/0.1.0"
BRIDGE_AGENT = "debuglens-mqtt-bridge/0.1.0 debuglens-python/0.1.0"


@pytest.fixture
def app() -> FastAPI:
    return create_app(Settings())


@pytest.fixture
def api(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client


@pytest.fixture
def operator(store: SqliteStore) -> str:
    return register_operator(store, "alice")


def report(client: TestClient, token: str) -> dict[str, dict[str, object]]:
    response = client.get("/api/v1/integrations", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["window_seconds"] == 900
    return {item["integration"]: item for item in body["integrations"]}


def send(client: TestClient, token: str, user_agent: str, device_id: str = "node-1") -> None:
    event = Event(
        name="sensor.temperature",
        source=Source(device_id=device_id),
        payload=TelemetryPayload(metric="temperature", value=21.5, unit="Cel"),
    )
    response = client.post(
        "/api/v1/events",
        content=encode_batch([event]),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": user_agent,
        },
    )
    assert response.status_code == 200, response.text


def states(items: dict[str, dict[str, object]]) -> dict[str, object]:
    return {name: item["state"] for name, item in items.items()}


# -- states -------------------------------------------------------------------------


def test_a_fresh_installation_reports_what_is_and_is_not_set_up(
    api: TestClient, operator: str
) -> None:
    items = report(api, operator)

    assert states(items) == {
        "database": "connected",
        "http_ingestion": "not_configured",
        "sdk": "not_configured",
        "mqtt_bridge": "not_configured",
        "opentelemetry_logs": "not_configured",
        "opentelemetry_traces_metrics": "unsupported",
        "ai_analysis": "disabled",
    }
    assert items["database"]["name"] == "Database (SQLite)"
    assert "debuglens-api devices add" in str(items["http_ingestion"]["summary"])


def test_registered_devices_alone_are_configured_not_connected(
    api: TestClient, store: SqliteStore, operator: str
) -> None:
    register_device(store, "node-1")

    items = report(api, operator)

    assert states(items)["http_ingestion"] == "configured"
    assert states(items)["sdk"] == "configured"
    assert states(items)["opentelemetry_logs"] == "configured"
    assert items["http_ingestion"]["summary"] == (
        "One device is registered, but none has sent events since the API started."
    )
    assert items["http_ingestion"]["last_activity_at"] is None


def test_sdk_batches_connect_ingestion_and_the_sdk(
    api: TestClient, store: SqliteStore, operator: str
) -> None:
    token = register_device(store, "node-1")

    send(api, token, SDK_AGENT)
    items = report(api, operator)

    assert states(items)["http_ingestion"] == "connected"
    assert states(items)["sdk"] == "connected"
    assert states(items)["mqtt_bridge"] == "not_configured"
    sdk = items["sdk"]
    assert (sdk["requests"], sdk["events"], sdk["devices"]) == (1, 1, 1)
    assert sdk["last_activity_at"] is not None


def test_bridge_batches_connect_the_bridge(
    api: TestClient, store: SqliteStore, operator: str
) -> None:
    token = register_device(store, "node-1")

    send(api, token, BRIDGE_AGENT)
    items = report(api, operator)

    assert states(items)["mqtt_bridge"] == "connected"
    assert states(items)["sdk"] == "configured"  # the bridge's batches are not the SDK's own
    assert states(items)["http_ingestion"] == "connected"


def test_other_clients_count_as_http_ingestion_only(
    api: TestClient, store: SqliteStore, operator: str
) -> None:
    token = register_device(store, "node-1")

    send(api, token, "curl/8.9.1")
    items = report(api, operator)

    assert (states(items)["http_ingestion"], states(items)["sdk"]) == ("connected", "configured")


def test_otlp_exports_connect_the_receiver(
    api: TestClient, store: SqliteStore, operator: str
) -> None:
    token = register_device(store, "node-1")
    response = api.post(
        "/api/v1/otlp/v1/logs",
        content=protobuf_body(logs_request(log_record(), log_record("second"))),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/x-protobuf"},
    )
    assert response.status_code == 200

    items = report(api, operator)

    otlp = items["opentelemetry_logs"]
    assert otlp["state"] == "connected"
    assert (otlp["requests"], otlp["events"], otlp["devices"]) == (1, 2, 1)
    assert states(items)["http_ingestion"] == "configured"  # OTLP is not POST /api/v1/events


def test_traffic_older_than_the_window_is_disconnected(
    app: FastAPI, api: TestClient, store: SqliteStore, operator: str
) -> None:
    register_device(store, "node-1")
    activity: IngestionActivity = app.state.activity
    activity.record(Channel.SDK, "node-1", 3, datetime.now(UTC) - timedelta(minutes=20))

    items = report(api, operator)

    assert states(items)["sdk"] == "disconnected"
    assert "none within the last 15 minutes" in str(items["sdk"]["summary"])


def test_a_switched_off_receiver_is_disabled(operator: str) -> None:
    with TestClient(create_app(Settings(otlp_enabled=False))) as client:
        items = report(client, operator)

    assert states(items)["opentelemetry_logs"] == "disabled"


def test_a_failing_database_is_disconnected(
    app: FastAPI, api: TestClient, operator: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> None:
        raise StoreError("database error: disk I/O error")

    monkeypatch.setattr(app.state.store, "check", broken)

    items = report(api, operator)

    assert items["database"]["state"] == "disconnected"
    assert "disk I/O" not in json.dumps(items)


def test_only_signed_in_operators_see_the_report(api: TestClient, store: SqliteStore) -> None:
    device_token = register_device(store, "node-1")

    anonymous = api.get("/api/v1/integrations")
    as_device = api.get("/api/v1/integrations", headers={"Authorization": f"Bearer {device_token}"})

    assert (anonymous.status_code, as_device.status_code) == (401, 401)


def test_the_report_never_shows_user_agents_or_tokens(
    api: TestClient, store: SqliteStore, operator: str
) -> None:
    token = register_device(store, "node-1")
    send(api, token, "canary-agent/1.0")

    text = json.dumps(report(api, operator))

    assert "canary-agent" not in text
    assert token not in text


# -- AI analysis ----------------------------------------------------------------------


class FakeProvider:
    name = "ollama"
    model = "llama3.2"
    url = "http://127.0.0.1:11434/api/chat"


def analysis(*, answered_by: str | None, error: str | None = None) -> Analysis:
    return Analysis(
        analysis_id="0194a1b2-0000-7000-8000-000000000001",
        incident_id="0194a1b2-0000-7000-8000-000000000002",
        status=AnalysisStatus.COMPLETED if error is None else AnalysisStatus.FAILED,
        provider="ollama",
        model="llama3.2",
        url=FakeProvider.url,
        requested_by="alice",
        requested_at=NOW,
        incident_updated_at=NOW,
        request_sha256="a" * 64,
        request_bytes=10,
        started_at=NOW,
        completed_at=NOW + timedelta(seconds=30),
        answered_by=answered_by,
        result=None,
        error=error,
    )


def test_ai_analysis_states_follow_the_latest_finished_analysis() -> None:
    # Only the name, model, and url are used; the provider is never called.
    provider = cast("AnalysisProvider", FakeProvider())

    configured = _ai(provider, None)
    answered = _ai(provider, analysis(answered_by="llama3.2:latest"))
    refused = _ai(
        provider,
        replace(analysis(answered_by="llama3.2:latest"), error="No statement passed the checks."),
    )
    unreachable = _ai(
        provider, analysis(answered_by=None, error="The provider could not be reached.")
    )

    assert configured.state is IntegrationState.CONFIGURED
    assert answered.state is IntegrationState.CONNECTED
    assert refused.state is IntegrationState.CONNECTED  # the provider answered
    assert unreachable.state is IntegrationState.DISCONNECTED
    assert unreachable.summary.endswith("The provider could not be reached.")
    assert answered.name == "AI analysis (ollama, llama3.2)"
    assert _ai(None, None).state is IntegrationState.DISABLED


# -- the activity counters and the SDK's product -------------------------------------------


@pytest.mark.parametrize(
    ("agent", "channel"),
    [
        (SDK_AGENT, Channel.SDK),
        (BRIDGE_AGENT, Channel.MQTT_BRIDGE),
        ("debuglens-simulator/0.1.0 debuglens-python/0.1.0", Channel.SDK),
        ("DebugLens-MQTT-Bridge/2.0", Channel.MQTT_BRIDGE),
        ("python-requests/2.34", Channel.HTTP),
        ("", Channel.HTTP),
    ],
)
def test_requests_are_told_apart_by_their_user_agent(agent: str, channel: Channel) -> None:
    assert channel_of(agent) is channel


def test_activity_combines_channels_and_bounds_its_devices() -> None:
    activity = IngestionActivity(started_at=NOW)
    activity.record(Channel.SDK, "node-1", 2, NOW + timedelta(seconds=1))
    activity.record(Channel.HTTP, "node-2", 3, NOW + timedelta(seconds=2))
    activity.record(Channel.SDK, "node-1", 1, NOW + timedelta(seconds=3))

    combined = activity.of(Channel.SDK, Channel.HTTP)
    sdk = activity.of(Channel.SDK)

    assert (combined.requests, combined.events, combined.devices) == (3, 6, 2)
    assert (combined.first_at, combined.last_at) == (
        NOW + timedelta(seconds=1),
        NOW + timedelta(seconds=3),
    )
    assert (sdk.requests, sdk.events, sdk.devices) == (2, 3, 1)
    assert activity.of(Channel.OTLP).last_at is None
    for index in range(MAX_TRACKED_DEVICES + 5):
        activity.record(Channel.OTLP, f"d{index}", 0, NOW)
    assert activity.of(Channel.OTLP).devices == MAX_TRACKED_DEVICES


def test_the_sdk_names_the_sending_application_first() -> None:
    transport = HttpTransport(
        "http://127.0.0.1:8000", "dlt_" + "a" * 43, user_agent="my-gateway/1.2"
    )

    assert transport._user_agent.startswith("my-gateway/1.2 debuglens-python/")
    for invalid in ("my gateway/1.2", "gateway", "a/b\r\nX-Evil: 1", "/1.0"):
        with pytest.raises(ValueError, match="user_agent must be a product"):
            HttpTransport("http://127.0.0.1:8000", "dlt_" + "a" * 43, user_agent=invalid)


# -- next steps ---------------------------------------------------------------------


def next_steps(items: dict[str, dict[str, object]]) -> dict[str, object]:
    return {name: item["next_step"] for name, item in items.items()}


def test_every_state_but_connected_says_what_to_do_next(
    api: TestClient, store: SqliteStore, operator: str
) -> None:
    fresh = report(api, operator)
    token = register_device(store, "node-1")
    send(api, token, SDK_AGENT)
    busy = report(api, operator)

    for items in (fresh, busy):
        for name, item in items.items():
            if item["state"] == "connected":
                assert item["next_step"] is None, name
            else:
                assert isinstance(item["next_step"], str), name
                assert item["next_step"], name


def test_a_fresh_installation_says_where_to_start(api: TestClient, operator: str) -> None:
    steps = next_steps(report(api, operator))

    assert steps["database"] is None
    assert steps["http_ingestion"] == (
        "Once a device is registered, send events with its token, for example simulated "
        "ones with 'debuglens-simulator run'."
    )
    assert str(steps["mqtt_bridge"]).startswith("Optional: ")
    assert "debuglens-mqtt-bridge" in str(steps["mqtt_bridge"])
    assert str(steps["opentelemetry_logs"]).startswith("Optional: ")
    assert str(steps["opentelemetry_traces_metrics"]).startswith("Nothing to do: ")
    assert "DEBUGLENS_API_AI_PROVIDER" in str(steps["ai_analysis"])


def test_registered_devices_are_told_to_send(
    api: TestClient, store: SqliteStore, operator: str
) -> None:
    register_device(store, "node-1")

    steps = next_steps(report(api, operator))

    assert steps["http_ingestion"] == (
        "Send events with a registered device's token, for example simulated ones with "
        "'debuglens-simulator run'."
    )
    assert "examples/sdk" in str(steps["sdk"])
    assert "docs/opentelemetry.md" in str(steps["opentelemetry_logs"])


def test_a_quiet_channel_is_told_to_check_its_senders(
    app: FastAPI, api: TestClient, store: SqliteStore, operator: str
) -> None:
    register_device(store, "node-1")
    activity: IngestionActivity = app.state.activity
    activity.record(Channel.MQTT_BRIDGE, "node-1", 3, datetime.now(UTC) - timedelta(minutes=20))

    steps = next_steps(report(api, operator))

    assert steps["mqtt_bridge"] == (
        "Read the bridge's log, which says whether it is connected to the broker, and check "
        "that devices still publish."
    )
    assert str(steps["http_ingestion"]).startswith("Check that the devices still run")


def test_a_switched_off_receiver_says_how_to_switch_it_on(operator: str) -> None:
    with TestClient(create_app(Settings(otlp_enabled=False))) as client:
        steps = next_steps(report(client, operator))

    assert steps["opentelemetry_logs"] == (
        "Optional: to receive OpenTelemetry logs, set DEBUGLENS_API_OTLP_ENABLED=true and "
        "restart the API."
    )


def test_a_failing_database_points_to_the_log_and_the_data_directory(
    app: FastAPI, api: TestClient, operator: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> None:
        raise StoreError("database error: disk I/O error")

    monkeypatch.setattr(app.state.store, "check", broken)

    step = str(report(api, operator)["database"]["next_step"])

    assert step.startswith("Read the API's log for the database error")
    assert "DEBUGLENS_API_DATA_DIR" in step


def test_ai_next_steps_name_the_provider_and_its_model() -> None:
    ollama = cast("AnalysisProvider", FakeProvider())
    anthropic = cast("AnalysisProvider", AnthropicProvider())
    unreachable = analysis(answered_by=None, error="The provider could not be reached.")

    assert _ai(ollama, None).next_step == (
        "Before requesting an analysis on an incident's page, check on the Ollama host that "
        "Ollama runs and has the model: 'ollama list' lists llama3.2."
    )
    assert "'ollama pull llama3.2'" in str(_ai(ollama, unreachable).next_step)
    assert _ai(anthropic, None).next_step == (
        "Request an analysis on an incident's page; the state changes when it finishes."
    )
    assert "the API key" in str(_ai(anthropic, unreachable).next_step)
    assert _ai(ollama, analysis(answered_by="llama3.2:latest")).next_step is None


class AnthropicProvider:
    name = "anthropic"
    model = "claude-opus-5-5"
    url = "https://api.anthropic.com"
