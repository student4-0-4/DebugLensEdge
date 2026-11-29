"""A realistic incident, as events of one device (``debuglens-simulator story``).

A gateway's cooling fan stalls, its temperature climbs from its usual 21 °C to
over 90 °C, and its application then fails to read its sensors ten times. The
events cover about half an hour that ends now; the fan stall, the hot
readings, and the errors share one W3C trace id. With the example rules
(``examples/rules``), the API turns them into three findings of one incident:

- ``health.temperature-anomaly`` (kind ``anomaly``): the readings far above
  the device's own baseline of 24 ordinary readings;
- ``health.overheating``: readings above 85 °C;
- ``health.error-burst``: ten errors within ten minutes;

and correlation proposes three hypotheses: that the overheating caused the
errors (the declared relation ``health.heat-causes-errors``); that the stalled
fan, the first warning in the trace, came before all three findings; and, by
time order, that the unusual temperature came first.
"""

import random
from datetime import datetime, timedelta
from typing import Final

from debuglens import (
    AttributeValue,
    Correlation,
    Event,
    ExceptionInfo,
    LogPayload,
    Payload,
    Severity,
    Source,
    TelemetryPayload,
)
from debuglens_simulator.devices import SIMULATED

STORY_DEVICE: Final = "gateway-01"
ORDINARY_READINGS: Final = 24
"""Enough readings for the example temperature detector's cold start (20)."""
HEATING: Final = (27.0, 39.0, 58.0, 77.0, 89.0, 92.0)
ERRORS: Final = 10
"""The example rule ``health.error-burst`` needs ten errors within ten minutes."""
FIRMWARE: Final = "2.4.0"
_OVERHEATED: Final = 85.0


def incident_story(end: datetime, *, device_id: str = STORY_DEVICE, seed: int = 1) -> list[Event]:
    """The story's events, oldest first; the last one occurs at ``end``.

    Args:
        end: When the story ends, usually now.
        device_id: The device that tells it.
        seed: Seeds the small variations of the ordinary readings and the
            trace id.
    """
    rng = random.Random(f"story:{seed}:{device_id}")
    trace = Correlation(trace_id=f"{rng.getrandbits(128):032x}")
    start = end - timedelta(minutes=30)
    events: list[Event] = []

    def add(
        at: datetime,
        name: str,
        payload: Payload,
        component: str,
        severity: Severity = Severity.INFO,
        correlation: Correlation | None = None,
    ) -> None:
        attributes: dict[str, AttributeValue] = {SIMULATED: True, "firmware.version": FIRMWARE}
        events.append(
            Event(
                name=name,
                source=Source(device_id=device_id, component=component),
                payload=payload,
                severity=severity,
                occurred_at=at,
                attributes=attributes,
                correlation=correlation,
            )
        )

    for minute in range(ORDINARY_READINGS):
        at = start + timedelta(minutes=minute)
        temperature = round(21.0 + rng.gauss(0.0, 0.15), 2)
        add(at, "sensor.temperature", _reading("temperature", temperature, "Cel"), "sensor-reader")
        rpm = round(2400 + rng.gauss(0.0, 20.0))
        add(at, "sensor.fan", _reading("fan.rpm", rpm, "rpm"), "fan-controller")

    stall = start + timedelta(minutes=ORDINARY_READINGS)
    # The periodic reading that shows the stall is not part of the trace; the
    # controller's stall report one second later starts it, so that it is the
    # trace's one first warning.
    add(stall, "sensor.fan", _reading("fan.rpm", 0, "rpm"), "fan-controller", Severity.WARNING)
    add(
        stall + timedelta(seconds=1),
        "fan.stalled",
        LogPayload(message="Cooling fan stalled", logger="fan.controller"),
        "fan-controller",
        Severity.WARNING,
        trace,
    )
    for index, temperature in enumerate(HEATING, start=1):
        severity = Severity.ERROR if temperature > _OVERHEATED else Severity.WARNING
        add(
            stall + timedelta(seconds=40 * index),
            "sensor.temperature",
            _reading("temperature", temperature, "Cel"),
            "sensor-reader",
            severity,
            trace,
        )
    # The errors follow the heat and end twenty seconds before ``end``.
    failing = stall + timedelta(seconds=40 * len(HEATING) + 10)
    for index in range(ERRORS):
        add(
            failing + timedelta(seconds=10 * index),
            "app.sensor_read_failed",
            LogPayload(
                message="Sensor bus read timed out",
                logger="app.sensors",
                exception=ExceptionInfo(
                    type="TimeoutError", message="no response from 0x48 within 500 ms"
                ),
            ),
            "app",
            Severity.ERROR,
            trace,
        )
    return events


def _reading(metric: str, value: float, unit: str) -> TelemetryPayload:
    return TelemetryPayload(metric=metric, value=value, unit=unit)
