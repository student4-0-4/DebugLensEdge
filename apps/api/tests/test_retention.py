"""Retention: settings, deleting expired events, and the hourly task (ADR-010)."""

import asyncio
import logging
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from debuglens import Event, EventKind, LogPayload, Source, TelemetryPayload
from debuglens_api.app import create_app
from debuglens_api.config import Settings
from debuglens_api.devices import register_device
from debuglens_api.retention import delete_expired_events, run_retention
from debuglens_api.storage.base import StoreError
from debuglens_api.storage.sqlite import SqliteStore

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)


def telemetry() -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id="node-1"),
        payload=TelemetryPayload(metric="temperature", value=21.5),
    )


def log_entry() -> Event:
    return Event(name="app.log", source=Source(device_id="node-1"), payload=LogPayload(message="x"))


def test_retention_is_off_unless_configured() -> None:
    assert Settings().retention_days == {}


def test_retention_is_configured_per_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEBUGLENS_API_RETENTION_DAYS_TELEMETRY", "30")
    monkeypatch.setenv("DEBUGLENS_API_RETENTION_DAYS_SECURITY", "365")

    assert Settings().retention_days == {EventKind.TELEMETRY: 30, EventKind.SECURITY: 365}


@pytest.mark.parametrize("days", ["0", "-1", "36501", "a month"])
def test_retention_days_must_be_sensible(monkeypatch: pytest.MonkeyPatch, days: str) -> None:
    monkeypatch.setenv("DEBUGLENS_API_RETENTION_DAYS_LOG", days)

    with pytest.raises(ValidationError):
        Settings()


def test_only_expired_events_of_configured_kinds_are_deleted(
    store: SqliteStore, caplog: pytest.LogCaptureFixture
) -> None:
    register_device(store, "node-1")
    store.store_events("node-1", [telemetry(), log_entry()], NOW - timedelta(days=40))
    store.store_events("node-1", [telemetry()], NOW - timedelta(days=5))

    with caplog.at_level(logging.INFO):
        deleted = delete_expired_events(store, {EventKind.TELEMETRY: 30}, NOW)

    assert deleted == {EventKind.TELEMETRY: 1}
    assert store.count_events() == 2  # the recent telemetry and the old log event
    [record] = [r for r in caplog.records if r.getMessage() == "expired events deleted"]
    assert (vars(record)["kind"], vars(record)["deleted"]) == ("telemetry", 1)


def test_nothing_is_logged_when_nothing_expired(
    store: SqliteStore, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        assert delete_expired_events(store, {EventKind.LOG: 1}, NOW) == {EventKind.LOG: 0}

    assert not [r for r in caplog.records if r.getMessage() == "expired events deleted"]


class CountingStore:
    """Counts deletions, fails the first one, and signals the third."""

    def __init__(self) -> None:
        self.calls = 0
        self.third_call = threading.Event()

    def delete_events_received_before(self, _kind: EventKind, _cutoff: datetime) -> int:
        self.calls += 1
        if self.calls == 1:
            raise StoreError("database error: locked")
        if self.calls == 3:
            self.third_call.set()
        return 0


def test_the_task_runs_at_once_repeats_and_survives_failures(
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = CountingStore()

    async def run_briefly() -> None:
        task = asyncio.create_task(run_retention(store, {EventKind.TELEMETRY: 1}, interval=0.01))
        assert await asyncio.to_thread(store.third_call.wait, 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with caplog.at_level(logging.ERROR):
        asyncio.run(run_briefly())

    assert store.calls >= 3
    assert any("deleting expired events failed" in r.getMessage() for r in caplog.records)


def test_the_api_deletes_expired_events_at_startup(store: SqliteStore) -> None:
    register_device(store, "node-1")
    store.store_events("node-1", [telemetry()], datetime.now(UTC) - timedelta(days=3))
    store.store_events("node-1", [telemetry()], datetime.now(UTC))

    with TestClient(create_app(Settings(retention_days_telemetry=2))):
        deadline = time.monotonic() + 10
        while store.count_events() != 1 and time.monotonic() < deadline:
            time.sleep(0.05)

    assert store.count_events() == 1
