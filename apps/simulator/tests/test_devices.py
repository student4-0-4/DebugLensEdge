"""Simulated devices: seeded, independent, and faithful to their scenarios."""

from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from debuglens import Event, EventKind, LogPayload, SecurityPayload, Severity, TelemetryPayload
from debuglens_simulator.devices import ALL_SCENARIOS, Device, Scenario, device_ids

START = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def simulate(
    device: Device, ticks: int, scenarios: frozenset[Scenario] = ALL_SCENARIOS
) -> list[Event]:
    events: list[Event] = []
    for tick in range(ticks):
        events.extend(device.tick(START + timedelta(seconds=5 * tick), 5.0, scenarios))
    return events


def content(events: list[Event]) -> list[dict[str, object]]:
    """Events without their ids, which are new in every run."""
    documents: list[dict[str, object]] = []
    for event in events:
        document: dict[str, object] = dict(event.to_dict())
        del document["event_id"]
        documents.append(document)
    return documents


def test_the_same_seed_tells_the_same_story() -> None:
    first = simulate(Device.create("sim-node-01", seed=7), 500)
    second = simulate(Device.create("sim-node-01", seed=7), 500)
    other = simulate(Device.create("sim-node-01", seed=8), 500)

    assert content(first) == content(second)
    assert content(first) != content(other)
    assert len({event.event_id for event in first + second}) == len(first) * 2


def test_devices_do_not_influence_each_other() -> None:
    alone = simulate(Device.create("sim-node-02", seed=1), 200)
    neighbour = Device.create("sim-node-01", seed=1)
    together = Device.create("sim-node-02", seed=1)
    events: list[Event] = []
    for tick in range(200):
        at = START + timedelta(seconds=5 * tick)
        neighbour.tick(at, 5.0, ALL_SCENARIOS)
        events.extend(together.tick(at, 5.0, ALL_SCENARIOS))

    assert content(events) == content(alone)


def test_every_event_is_marked_as_simulated_and_names_its_device() -> None:
    events = simulate(Device.create("sim-node-01", seed=1), 300)

    assert events
    assert all(event.attributes["simulated"] is True for event in events)
    assert {event.source.device_id for event in events} == {"sim-node-01"}
    assert all(event.attributes["firmware.version"] for event in events)


def test_a_long_run_covers_every_scenario() -> None:
    events = simulate(Device.create("sim-node-01", seed=3), 4000)
    names = Counter(event.name for event in events)

    for name in (
        "device.heartbeat",
        "sensor.temperature",
        "system.cpu",
        "system.memory",
        "radio.signal",
        "app.mqtt.connection_lost",
        "app.mqtt.connection_restored",
        "app.sensor_read_failed",
        "auth.login_failed",
        "auth.login_succeeded",
        "firmware.updated",
        "config.firmware_changed",
        "app.restarted",
    ):
        assert names[name] > 0, name
    kinds = Counter(event.kind for event in events)
    assert set(kinds) == {EventKind.TELEMETRY, EventKind.LOG, EventKind.SECURITY}


@pytest.mark.parametrize("scenario", list(Scenario))
def test_scenarios_can_be_switched_off(scenario: Scenario) -> None:
    names = {
        event.name
        for event in simulate(
            Device.create("sim-node-01", seed=3), 4000, ALL_SCENARIOS - {scenario}
        )
    }

    expected_absent = {
        Scenario.HEARTBEAT: {"device.heartbeat"},
        Scenario.TEMPERATURE: {"sensor.temperature"},
        Scenario.RESOURCES: {"system.cpu", "system.memory", "app.restarted"},
        Scenario.NETWORK: {"radio.signal", "app.mqtt.connection_lost"},
        Scenario.APPLICATION: {"app.sensor_read_failed"},
        Scenario.AUTHENTICATION: {"auth.login_failed", "auth.login_succeeded"},
        Scenario.FIRMWARE: {"firmware.updated", "config.firmware_changed"},
        Scenario.ANOMALIES: set(),
    }[scenario]
    assert not names & expected_absent


def test_only_the_heartbeat_when_asked_for() -> None:
    events = simulate(Device.create("sim-node-01", seed=1), 10, frozenset({Scenario.HEARTBEAT}))

    assert [event.name for event in events] == ["device.heartbeat"] * 10
    values = []
    for event in events:
        assert isinstance(event.payload, TelemetryPayload)
        values.append(event.payload.value)
    assert values == [5 * tick for tick in range(1, 11)]


def test_an_outage_holds_events_and_delivers_them_late() -> None:
    device = Device.create("sim-node-01", seed=3)
    delivered: list[tuple[int, list[Event]]] = []
    for tick in range(4000):
        batch = device.tick(START + timedelta(seconds=5 * tick), 5.0, ALL_SCENARIOS)
        delivered.append((tick, batch))
        if any(event.name == "app.mqtt.connection_restored" for event in batch):
            break

    tick, batch = delivered[-1]
    silent = 0
    for _, earlier in reversed(delivered[:-1]):
        if earlier:
            break
        silent += 1
    assert silent >= 2  # the device delivered nothing while it was offline
    now = START + timedelta(seconds=5 * tick)
    late = [event for event in batch if event.occurred_at < now]
    assert late  # events from the outage, with their original times
    lost = next(event for event in batch if event.name == "app.mqtt.connection_lost")
    assert lost.severity is Severity.WARNING
    restored = batch[-1]
    assert restored.name == "app.mqtt.connection_restored"
    assert isinstance(restored.payload, LogPayload)
    assert restored.attributes["outage.buffered_events"] == len(batch) - 1
    weak = [
        event.payload.value
        for event in batch
        if isinstance(event.payload, TelemetryPayload) and event.payload.metric == "wifi.rssi"
    ]
    assert min(weak) < -80  # the signal faded before the connection dropped


def test_firmware_updates_change_the_version_of_later_events() -> None:
    events = simulate(Device.create("sim-node-01", seed=3), 4000)
    update = next(event for event in events if event.name == "firmware.updated")
    index = events.index(update)

    assert update.attributes["firmware.previous_version"] == "2.4.0"
    assert update.attributes["firmware.version"] == "2.4.1"
    assert all(event.attributes["firmware.version"] == "2.4.0" for event in events[:index])
    change = events[index + 1]
    assert isinstance(change.payload, SecurityPayload)
    assert change.payload.action == "firmware.update"


def test_guessing_attacks_fail_six_times_in_a_row() -> None:
    events = simulate(Device.create("sim-node-01", seed=3), 4000)
    failures = [event for event in events if event.name == "auth.login_failed"]
    attacks = [event for event in failures if event.attributes.get("client.address")]

    assert len(attacks) >= 6
    assert {event.attributes["client.address"] for event in attacks} == {"198.51.100.23"}


def test_device_ids_are_numbered_with_their_prefix() -> None:
    assert device_ids(3, "sim-node") == ["sim-node-01", "sim-node-02", "sim-node-03"]
    assert device_ids(100, "x")[-1] == "x-100"
    assert device_ids(100, "x")[0] == "x-001"
