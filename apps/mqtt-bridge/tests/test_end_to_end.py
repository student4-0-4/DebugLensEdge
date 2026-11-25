"""End to end: a device publishes to a broker, the bridge forwards, the real API stores.

The API and the bridge run as separate processes, as in production; the
device registers through the API's command line. The broker is the minimal
test broker. The bridge never imports the API: storage is checked through
``debuglens-api devices list``.
"""

import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

import pytest
from mqtt_testing import FakeBroker, events_topic
from paho.mqtt.client import Client
from paho.mqtt.enums import CallbackAPIVersion

from debuglens import Event, Source, TelemetryPayload

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("debuglens_api") is None, reason="the API package is not installed"
)

BRIDGE_CLIENT_ID = "e2e-bridge"
_STARTUP_TIMEOUT_SECONDS = 30.0


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def _api_command(*arguments: str) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        [sys.executable, "-m", "debuglens_api", *arguments],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    return completed


@contextmanager
def _process(arguments: list[str], environment: Mapping[str, str]) -> Iterator[list[str]]:
    """Run a process with its output in a file (pipes nobody reads would fill up).

    Yields a list that holds the process's output lines once it has stopped.
    """
    output: list[str] = []
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as log:
        process = subprocess.Popen(arguments, stdout=log, stderr=subprocess.STDOUT, env=environment)
        try:
            yield output
        finally:
            process.terminate()
            process.wait(timeout=30)
            log.seek(0)
            output.extend(log.read().splitlines())


def _wait_for_port(port: int) -> None:
    deadline = time.monotonic() + _STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.1)
    pytest.fail(f"nothing listens on port {port} after {_STARTUP_TIMEOUT_SECONDS} s")


@contextmanager
def _device(port: int) -> Iterator[Client]:
    client = Client(CallbackAPIVersion.VERSION2, client_id="device-node-1")
    client.connect("127.0.0.1", port)
    client.loop_start()
    try:
        yield client
    finally:
        client.disconnect()
        client.loop_stop()


def _publish(client: Client, topic: str, payload: bytes) -> None:
    client.publish(topic, payload, qos=1).wait_for_publish(timeout=10)


def _records(lines: list[str]) -> list[dict[str, object]]:
    records: list[dict[str, object]] = [json.loads(line) for line in lines if line.startswith("{")]
    return records


def test_events_travel_from_the_broker_to_the_api_exactly_once(
    tmp_path: Path, broker: FakeBroker
) -> None:
    token = _api_command("devices", "add", "node-1").stdout.strip()
    tokens_file = tmp_path / "mqtt-bridge-tokens.toml"
    tokens_file.write_text(f'[tokens]\n"node-1" = "{token}"\n', encoding="utf-8")
    api_port = _free_port()
    environment = {
        **os.environ,
        "DEBUGLENS_API_PORT": str(api_port),
        "DEBUGLENS_API_LOG_FORMAT": "json",
        "DEBUGLENS_BRIDGE_TOKENS_FILE": str(tokens_file),
        "DEBUGLENS_BRIDGE_API_URL": f"http://127.0.0.1:{api_port}",
        "DEBUGLENS_BRIDGE_MQTT_PORT": str(broker.port),
        "DEBUGLENS_BRIDGE_MQTT_CLIENT_ID": BRIDGE_CLIENT_ID,
        "DEBUGLENS_BRIDGE_LOG_FORMAT": "json",
    }
    events = [
        Event(
            name="sensor.temperature",
            source=Source(device_id="node-1"),
            payload=TelemetryPayload(metric="temperature", value=value, unit="Cel"),
            attributes={"note": "canary-content-never-logged"},
        )
        for value in (20.5, 21.0, 21.5)
    ]

    with (
        _process([sys.executable, "-m", "debuglens_api"], environment) as api_log,
        _process([sys.executable, "-m", "debuglens_mqtt_bridge"], environment) as bridge_log,
    ):
        _wait_for_port(api_port)
        assert broker.wait_until(
            lambda: broker.subscriptions(BRIDGE_CLIENT_ID) == {"debuglens/v1/#": 1},
            timeout=_STARTUP_TIMEOUT_SECONDS,
        )
        with _device(broker.port) as device:
            for event in events:
                _publish(device, events_topic("node-1"), event.to_json().encode())
            _publish(device, events_topic("node-1"), b"not an event")
            _publish(device, events_topic("node-9"), events[0].to_json().encode())
            assert broker.wait_until(lambda: len(broker.acknowledged) == 5, timeout=30)

            _publish(device, events_topic("node-1"), events[0].to_json().encode())  # again
            assert broker.wait_until(lambda: len(broker.acknowledged) == 6, timeout=30)

    listing = _api_command("devices", "list").stdout.splitlines()
    [row] = [line.split() for line in listing if line.startswith("node-1 ")]
    assert row[-1] == "3"  # stored once each, the repeat was a duplicate

    acknowledged = [ack.payload for ack in broker.acknowledged]
    assert acknowledged[:3] == [event.to_json().encode() for event in events]

    bridge_records = _records(bridge_log)
    forwarded = [r for r in bridge_records if r["message"] == "events forwarded"]
    assert sum(int(str(r["stored"])) for r in forwarded) == 3
    assert sum(int(str(r["duplicate"])) for r in forwarded) == 1
    reasons = {r.get("reason") for r in bridge_records}
    assert {"invalid_event", "unknown_device"} <= reasons
    api_records = _records(api_log)
    ingested = [r for r in api_records if r["message"] == "events ingested"]
    assert sum(int(str(r["stored"])) for r in ingested) == 3
    for lines in (bridge_log, api_log):
        output = "\n".join(lines)
        assert token not in output
        assert "canary-content-never-logged" not in output
