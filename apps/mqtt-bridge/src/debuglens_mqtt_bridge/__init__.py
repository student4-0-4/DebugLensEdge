"""DebugLens Edge MQTT bridge.

Subscribes to an MQTT broker and forwards v1 events that devices publish to
``<prefix>/<device-id>/events`` to the DebugLens API, with each device's own
token (ADR-009). Run it with the ``debuglens-mqtt-bridge`` command
(:mod:`debuglens_mqtt_bridge.cli`). Importing this package has no side effects.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
