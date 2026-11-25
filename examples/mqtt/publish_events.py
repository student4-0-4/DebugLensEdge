"""Publish events to an MQTT broker as a device, for the DebugLens MQTT bridge.

Devices publish one v1 event per message to ``debuglens/v1/<device-id>/events``
with QoS 1. The bridge (``debuglens-mqtt-bridge``) forwards them to the API with
the device's token, so this script needs access to the broker only:

    uv run python examples/mqtt/publish_events.py

Optional: DEBUGLENS_MQTT_HOST (default 127.0.0.1), DEBUGLENS_MQTT_PORT (default
1883), and DEBUGLENS_DEVICE_ID (default greenhouse-node-07, which must be in the
bridge's token file). In production, give every device its own broker
credentials and allow it to publish to its own topic only.
"""

import os
import sys

from paho.mqtt.client import Client
from paho.mqtt.enums import CallbackAPIVersion

from debuglens import Event, Redactor, Source, TelemetryPayload


def main() -> int:
    """Publish three temperature readings and report the result."""
    host = os.environ.get("DEBUGLENS_MQTT_HOST", "127.0.0.1")
    port = int(os.environ.get("DEBUGLENS_MQTT_PORT", "1883"))
    device_id = os.environ.get("DEBUGLENS_DEVICE_ID", "greenhouse-node-07")
    source = Source(device_id=device_id, component="sensor-reader")
    redactor = Redactor()  # redact at the source, as EventSender does for HTTP

    client = Client(CallbackAPIVersion.VERSION2, client_id=f"{device_id}-example")
    try:
        client.connect(host, port)
    except OSError as error:
        print(f"Cannot reach the MQTT broker at {host}:{port}: {error}", file=sys.stderr)
        return 1
    client.loop_start()
    try:
        for value in (21.4, 21.7, 22.1):
            event = redactor.redact(
                Event(
                    name="sensor.temperature",
                    source=source,
                    payload=TelemetryPayload(metric="temperature", value=value, unit="Cel"),
                )
            )
            message = client.publish(f"debuglens/v1/{device_id}/events", event.to_json(), qos=1)
            message.wait_for_publish(timeout=10)
            if not message.is_published():
                print(f"The broker did not confirm event {event.event_id}", file=sys.stderr)
                return 1
            print(f"Published event {event.event_id}")
    finally:
        client.disconnect()
        client.loop_stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
