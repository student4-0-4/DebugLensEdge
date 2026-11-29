"""Simulated devices and what they report, scenario by scenario.

A :class:`Device` keeps its own state (temperature, CPU and memory levels,
radio, firmware, connection) and its own random generator, seeded from the
run's seed and the device id, so each device reports the same story in every
run with that seed, whatever the other devices do. :meth:`Device.tick`
advances the device by one interval and returns the events it delivers now.
"""

import math
import random
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

from debuglens import (
    AttributeValue,
    Correlation,
    Event,
    ExceptionInfo,
    LogPayload,
    Payload,
    SecurityCategory,
    SecurityOutcome,
    SecurityPayload,
    Severity,
    Source,
    TelemetryPayload,
)


class Scenario(StrEnum):
    """What simulated devices report; each can be switched on or off."""

    HEARTBEAT = "heartbeat"
    """Uptime, every interval."""

    TEMPERATURE = "temperature"
    """Temperature readings around each device's own level."""

    RESOURCES = "resources"
    """CPU and memory usage; memory slowly grows until the application restarts."""

    NETWORK = "network"
    """Wi-Fi signal strength, and outages after which buffered events arrive late."""

    APPLICATION = "application"
    """Application errors with exceptions, now and then in bursts."""

    AUTHENTICATION = "authentication"
    """Successful and failed logins, now and then a guessing attack."""

    FIRMWARE = "firmware"
    """Firmware updates, which change the firmware version the events carry."""

    ANOMALIES = "anomalies"
    """Abnormal temperature spikes and CPU bursts."""


ALL_SCENARIOS: Final = frozenset(Scenario)

FIRST_FIRMWARE: Final = (2, 4, 0)
SIMULATED: Final = "simulated"
"""Attribute that marks every event of the simulator."""

# Chances per device and interval; with the default interval of 5 seconds a
# device has, for example, an outage about every 20 minutes.
_OUTAGE_CHANCE: Final = 0.004
_ERROR_CHANCE: Final = 0.02
_ERROR_BURST_CHANCE: Final = 0.002
_ERROR_BURST: Final = 12
_LOGIN_SUCCESS_CHANCE: Final = 0.01
_LOGIN_FAILURE_CHANCE: Final = 0.01
_ATTACK_CHANCE: Final = 0.002
_ATTACK_ATTEMPTS: Final = 6
_FIRMWARE_CHANCE: Final = 0.001
_SPIKE_CHANCE: Final = 0.01
_CPU_BURST_CHANCE: Final = 0.01
_CPU_BURST_TICKS: Final = 3
_MEMORY_LIMIT: Final = 90.0
_MEMORY_GROWTH: Final = 0.05
_WEAK_SIGNAL_TICKS: Final = 2
_ATTACKER_ADDRESS: Final = "198.51.100.23"  # TEST-NET-2: documentation only (RFC 5737)


@dataclass(slots=True)
class Device:
    """One simulated device.

    Attributes:
        device_id: The DebugLens device id it sends as.
        rng: Its random generator; everything it reports follows from it.
        firmware: Its firmware version, as major, minor, patch.
        base_temperature: Its usual temperature, in °C.
        base_cpu: Its usual CPU usage, in percent.
        base_memory: Its memory usage after a start, in percent.
        base_rssi: Its usual Wi-Fi signal strength, in dBm.
    """

    device_id: str
    rng: random.Random
    firmware: tuple[int, int, int]
    base_temperature: float
    base_cpu: float
    base_memory: float
    base_rssi: float
    ticks: int = 0
    uptime_seconds: float = 0.0
    memory: float = 0.0
    cpu_burst: int = 0
    weak_signal: int = 0
    offline: int = 0
    offline_since: datetime | None = None
    backlog: list[Event] = field(default_factory=list)

    @classmethod
    def create(cls, device_id: str, seed: int) -> "Device":
        """A device whose behavior follows from ``seed`` and its id."""
        rng = random.Random(f"{seed}:{device_id}")
        device = cls(
            device_id=device_id,
            rng=rng,
            firmware=FIRST_FIRMWARE,
            base_temperature=round(rng.uniform(19.0, 24.0), 1),
            base_cpu=round(rng.uniform(5.0, 20.0), 1),
            base_memory=round(rng.uniform(30.0, 50.0), 1),
            base_rssi=round(rng.uniform(-70.0, -50.0), 1),
        )
        device.memory = device.base_memory
        return device

    @property
    def firmware_version(self) -> str:
        """The firmware version as text, such as ``2.4.0``."""
        return ".".join(str(part) for part in self.firmware)

    def tick(self, now: datetime, interval: float, scenarios: Collection[Scenario]) -> list[Event]:
        """Advance one interval; return the events the device delivers now.

        While the device is offline, its events wait in its backlog; when it
        reconnects, they are delivered with their original times.
        """
        self.ticks += 1
        self.uptime_seconds += interval
        events: list[Event] = []
        if Scenario.HEARTBEAT in scenarios:
            events.append(self._heartbeat(now))
        if Scenario.TEMPERATURE in scenarios:
            events.append(self._temperature(now, abnormal=Scenario.ANOMALIES in scenarios))
        if Scenario.RESOURCES in scenarios:
            events.extend(self._resources(now, abnormal=Scenario.ANOMALIES in scenarios))
        if Scenario.APPLICATION in scenarios:
            events.extend(self._application(now))
        if Scenario.AUTHENTICATION in scenarios:
            events.extend(self._authentication(now))
        if Scenario.FIRMWARE in scenarios:
            events.extend(self._firmware(now))
        if Scenario.NETWORK in scenarios:
            return self._network(now, interval, events)
        return events

    # -- scenarios ----------------------------------------------------------------

    def _heartbeat(self, now: datetime) -> Event:
        return self._event(
            now,
            "device.heartbeat",
            TelemetryPayload(metric="uptime", value=round(self.uptime_seconds), unit="s"),
            component="agent",
        )

    def _temperature(self, now: datetime, *, abnormal: bool) -> Event:
        value = self.base_temperature + 0.3 * math.sin(self.ticks / 20) + self.rng.gauss(0.0, 0.15)
        if abnormal and self.rng.random() < _SPIKE_CHANCE:
            value += self.rng.uniform(6.0, 10.0)
        return self._event(
            now,
            "sensor.temperature",
            TelemetryPayload(metric="temperature", value=round(value, 2), unit="Cel"),
            component="sensor-reader",
        )

    def _resources(self, now: datetime, *, abnormal: bool) -> list[Event]:
        events: list[Event] = []
        if abnormal and not self.cpu_burst and self.rng.random() < _CPU_BURST_CHANCE:
            self.cpu_burst = _CPU_BURST_TICKS
        if self.cpu_burst:
            self.cpu_burst -= 1
            cpu = self.rng.uniform(85.0, 97.0)
        else:
            cpu = self.base_cpu + self.rng.gauss(0.0, 2.0)
        self.memory += _MEMORY_GROWTH + self.rng.gauss(0.0, 0.02)
        if self.memory >= _MEMORY_LIMIT:
            events.append(
                self._event(
                    now,
                    "app.restarted",
                    LogPayload(
                        message=f"Application restarted after memory use reached "
                        f"{_MEMORY_LIMIT:.0f} %",
                        logger="app.supervisor",
                    ),
                    severity=Severity.NOTICE,
                    component="app",
                )
            )
            self.memory = self.base_memory
            self.uptime_seconds = 0.0
        events.append(
            self._event(
                now,
                "system.cpu",
                TelemetryPayload(metric="cpu.usage", value=round(_clamp(cpu), 1), unit="%"),
                component="agent",
            )
        )
        events.append(
            self._event(
                now,
                "system.memory",
                TelemetryPayload(
                    metric="memory.usage", value=round(_clamp(self.memory), 1), unit="%"
                ),
                component="agent",
            )
        )
        return events

    def _application(self, now: datetime) -> list[Event]:
        if self.rng.random() < _ERROR_BURST_CHANCE:
            trace = Correlation(trace_id=self._hex(32))
            return [
                self._error(now - timedelta(seconds=0.2 * index), trace)
                for index in range(_ERROR_BURST)
            ]
        if self.rng.random() < _ERROR_CHANCE:
            return [self._error(now, None)]
        return []

    def _error(self, at: datetime, trace: Correlation | None) -> Event:
        return self._event(
            at,
            "app.sensor_read_failed",
            LogPayload(
                message="Sensor bus read timed out",
                logger="app.sensors",
                exception=ExceptionInfo(
                    type="TimeoutError", message="no response from 0x48 within 500 ms"
                ),
            ),
            severity=Severity.ERROR,
            component="app",
            correlation=trace,
        )

    def _authentication(self, now: datetime) -> list[Event]:
        if self.rng.random() < _ATTACK_CHANCE:
            return [
                self._login(now - timedelta(seconds=2 * index), "admin", success=False)
                for index in range(_ATTACK_ATTEMPTS)
            ]
        events: list[Event] = []
        if self.rng.random() < _LOGIN_FAILURE_CHANCE:
            events.append(self._login(now, "operator", success=False))
        if self.rng.random() < _LOGIN_SUCCESS_CHANCE:
            events.append(self._login(now, "operator", success=True))
        return events

    def _login(self, at: datetime, actor: str, *, success: bool) -> Event:
        attributes: dict[str, AttributeValue] = {"auth.method": "password"}
        if actor == "admin":
            attributes["client.address"] = _ATTACKER_ADDRESS
        return self._event(
            at,
            "auth.login_succeeded" if success else "auth.login_failed",
            SecurityPayload(
                category=SecurityCategory.AUTHENTICATION,
                action="login",
                outcome=SecurityOutcome.SUCCESS if success else SecurityOutcome.FAILURE,
                actor=actor,
                target="ssh",
            ),
            severity=Severity.INFO if success else Severity.WARNING,
            component="sshd",
            extra=attributes,
        )

    def _firmware(self, now: datetime) -> list[Event]:
        if self.rng.random() >= _FIRMWARE_CHANCE:
            return []
        previous = self.firmware_version
        major, minor, patch = self.firmware
        self.firmware = (major, minor, patch + 1)
        current = self.firmware_version
        return [
            self._event(
                now,
                "firmware.updated",
                LogPayload(
                    message=f"Firmware updated from {previous} to {current}",
                    logger="updater",
                ),
                severity=Severity.NOTICE,
                component="updater",
                extra={"firmware.previous_version": previous},
            ),
            self._event(
                now,
                "config.firmware_changed",
                SecurityPayload(
                    category=SecurityCategory.CONFIGURATION,
                    action="firmware.update",
                    outcome=SecurityOutcome.SUCCESS,
                    actor="updater",
                    target="firmware",
                ),
                severity=Severity.NOTICE,
                component="updater",
                extra={"firmware.previous_version": previous},
            ),
        ]

    def _network(self, now: datetime, interval: float, events: list[Event]) -> list[Event]:
        if self.offline:
            self.offline -= 1
            self.backlog.extend(events)
            if self.offline:
                return []
            return self._reconnect(now)
        if not self.weak_signal and self.rng.random() < _OUTAGE_CHANCE:
            self.weak_signal = _WEAK_SIGNAL_TICKS + 1
        rssi = self.base_rssi + self.rng.gauss(0.0, 2.0)
        if self.weak_signal:
            self.weak_signal -= 1
            rssi = self.rng.uniform(-90.0, -83.0)
            if not self.weak_signal:  # the signal fades out: the outage begins
                return self._disconnect(now, interval, events, rssi)
        events.append(self._rssi(now, rssi))
        return events

    def _rssi(self, at: datetime, rssi: float) -> Event:
        return self._event(
            at,
            "radio.signal",
            TelemetryPayload(metric="wifi.rssi", value=round(rssi, 1), unit="dBm"),
            component="uplink",
        )

    def _disconnect(
        self, now: datetime, interval: float, events: list[Event], rssi: float
    ) -> list[Event]:
        self.offline = self.rng.randint(3, 12)
        self.offline_since = now
        lost = self._event(
            now,
            "app.mqtt.connection_lost",
            LogPayload(message="MQTT connection lost; buffering events", logger="app.mqtt"),
            severity=Severity.WARNING,
            component="uplink",
            extra={"outage.expected_seconds": round(self.offline * interval)},
        )
        self.backlog = [*events, self._rssi(now, rssi), lost]
        return []

    def _reconnect(self, now: datetime) -> list[Event]:
        since = self.offline_since or now
        buffered = self.backlog
        self.backlog = []
        self.offline_since = None
        seconds = round((now - since).total_seconds())
        restored = self._event(
            now,
            "app.mqtt.connection_restored",
            LogPayload(
                message=f"MQTT connection restored after {seconds} s; "
                f"sending {len(buffered)} buffered events",
                logger="app.mqtt",
            ),
            component="uplink",
            extra={"outage.seconds": seconds, "outage.buffered_events": len(buffered)},
        )
        return [*buffered, restored]

    # -- helpers ----------------------------------------------------------------

    def _event(
        self,
        at: datetime,
        name: str,
        payload: Payload,
        *,
        component: str,
        severity: Severity = Severity.INFO,
        correlation: Correlation | None = None,
        extra: dict[str, AttributeValue] | None = None,
    ) -> Event:
        attributes: dict[str, AttributeValue] = {
            SIMULATED: True,
            "firmware.version": self.firmware_version,
            **(extra or {}),
        }
        return Event(
            name=name,
            source=Source(device_id=self.device_id, component=component),
            payload=payload,
            severity=severity,
            occurred_at=at,
            attributes=attributes,
            correlation=correlation,
        )

    def _hex(self, digits: int) -> str:
        return f"{self.rng.getrandbits(4 * digits):0{digits}x}"


def _clamp(value: float) -> float:
    return min(100.0, max(0.0, value))


def device_ids(count: int, prefix: str) -> list[str]:
    """The ids of ``count`` simulated devices: ``<prefix>-01``, ``<prefix>-02``, ..."""
    width = max(2, len(str(count)))
    return [f"{prefix}-{index:0{width}d}" for index in range(1, count + 1)]
