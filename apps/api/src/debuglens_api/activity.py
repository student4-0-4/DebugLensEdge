"""What this API process has received since it started, per ingestion channel.

``GET /api/v1/integrations`` reports from it whether devices actually reach
the API, instead of inferring it from configuration. Requests to
``POST /api/v1/events`` are told apart by their ``User-Agent``: the MQTT
bridge and the DebugLens SDK name themselves, everything else counts as
another HTTP client. The header is read for that classification only; it is
never logged or stored, and nothing here survives a restart.
"""

import threading
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final

MAX_TRACKED_DEVICES: Final = 10_000
"""Distinct devices counted per channel at most, so a flood stays bounded."""

BRIDGE_PRODUCT: Final = "debuglens-mqtt-bridge/"
SDK_PRODUCT: Final = "debuglens-python/"


class Channel(StrEnum):
    """How events reached the API."""

    SDK = "sdk"
    """``POST /api/v1/events`` from the DebugLens SDK, directly."""

    MQTT_BRIDGE = "mqtt_bridge"
    """``POST /api/v1/events`` forwarded by the MQTT bridge."""

    HTTP = "http"
    """``POST /api/v1/events`` from any other client."""

    OTLP = "otlp"
    """``POST /api/v1/otlp/v1/logs`` from an OpenTelemetry exporter."""


@dataclass(frozen=True, slots=True)
class ChannelActivity:
    """One channel's traffic since the API started.

    Attributes:
        first_at: When the first accepted request arrived; None without one.
        last_at: When the latest accepted request arrived.
        requests: Accepted requests (authenticated and read).
        events: Events in them that are stored (newly or before).
        devices: Distinct devices that sent them (at most
            :data:`MAX_TRACKED_DEVICES`).
    """

    first_at: datetime | None = None
    last_at: datetime | None = None
    requests: int = 0
    events: int = 0
    devices: int = 0


def channel_of(user_agent: str) -> Channel:
    """The channel of a ``POST /api/v1/events`` request, from its ``User-Agent``."""
    agent = user_agent.lower()
    if BRIDGE_PRODUCT in agent:
        return Channel.MQTT_BRIDGE
    if SDK_PRODUCT in agent:
        return Channel.SDK
    return Channel.HTTP


class IngestionActivity:
    """Counts accepted ingestion requests per channel; safe to use from any thread."""

    def __init__(self, started_at: datetime) -> None:
        """Start counting; ``started_at`` is when the API started."""
        self._started_at = started_at
        self._lock = threading.Lock()
        self._activity: dict[Channel, ChannelActivity] = {}
        self._devices: dict[Channel, set[str]] = {}

    @property
    def started_at(self) -> datetime:
        """When counting started: the start of this API process."""
        return self._started_at

    def record(self, channel: Channel, device_id: str, events: int, at: datetime) -> None:
        """Count one accepted request of ``device_id`` with ``events`` stored events."""
        with self._lock:
            seen = self._devices.setdefault(channel, set())
            if len(seen) < MAX_TRACKED_DEVICES:
                seen.add(device_id)
            before = self._activity.get(channel, ChannelActivity())
            self._activity[channel] = ChannelActivity(
                first_at=before.first_at or at,
                last_at=at,
                requests=before.requests + 1,
                events=before.events + events,
                devices=len(seen),
            )

    def of(self, *channels: Channel) -> ChannelActivity:
        """The combined activity of ``channels``."""
        with self._lock:
            parts = [self._activity.get(channel, ChannelActivity()) for channel in channels]
            devices: set[str] = set()
            for channel in channels:
                devices |= self._devices.get(channel, set())
        firsts = [part.first_at for part in parts if part.first_at is not None]
        lasts = [part.last_at for part in parts if part.last_at is not None]
        return ChannelActivity(
            first_at=min(firsts) if firsts else None,
            last_at=max(lasts) if lasts else None,
            requests=sum(part.requests for part in parts),
            events=sum(part.events for part in parts),
            devices=min(len(devices), MAX_TRACKED_DEVICES),
        )
