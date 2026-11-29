"""The incident story: one device, one trace, about half an hour of events."""

from datetime import UTC, datetime, timedelta

from debuglens import Event, LogPayload, Severity, TelemetryPayload
from debuglens_simulator.story import ERRORS, HEATING, ORDINARY_READINGS, incident_story

END = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def readings(events: list[Event], metric: str) -> list[float]:
    return [
        float(event.payload.value)
        for event in events
        if isinstance(event.payload, TelemetryPayload) and event.payload.metric == metric
    ]


def test_the_story_heats_up_and_fails() -> None:
    events = incident_story(END)

    assert len(events) == 2 * ORDINARY_READINGS + 2 + len(HEATING) + ERRORS
    temperatures = readings(events, "temperature")
    assert all(20 < value < 22 for value in temperatures[:ORDINARY_READINGS])
    assert temperatures[ORDINARY_READINGS:] == list(HEATING)
    assert readings(events, "fan.rpm")[-1] == 0
    errors = [event for event in events if event.severity is Severity.ERROR]
    failures = [event for event in errors if isinstance(event.payload, LogPayload)]
    assert len(failures) == ERRORS
    assert {event.source.device_id for event in events} == {"gateway-01"}


def test_the_story_is_one_trace_after_the_fan_stalls() -> None:
    events = incident_story(END)
    stalled = next(event for event in events if event.name == "fan.stalled")
    traced = [event for event in events if event.correlation is not None]

    assert traced[0].occurred_at == stalled.occurred_at
    assert len({event.correlation.trace_id for event in traced if event.correlation}) == 1
    assert len(traced) == 1 + len(HEATING) + ERRORS


def test_the_story_ends_just_before_its_end_in_time_order() -> None:
    events = incident_story(END)
    times = [event.occurred_at for event in events]

    assert times == sorted(times)
    assert END - timedelta(minutes=30) <= times[0]
    assert times[-1] < END


def test_the_story_follows_its_seed() -> None:
    def text(seed: int) -> list[str]:
        return [event.to_json().split('"kind"', 1)[1] for event in incident_story(END, seed=seed)]

    assert text(1) == text(1)
    assert text(1) != text(2)


def test_another_device_can_tell_the_story() -> None:
    events = incident_story(END, device_id="edge-07")

    assert {event.source.device_id for event in events} == {"edge-07"}
