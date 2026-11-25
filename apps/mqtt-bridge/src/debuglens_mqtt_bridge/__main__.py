"""Allow ``python -m debuglens_mqtt_bridge`` as an alternative to ``debuglens-mqtt-bridge``."""

from debuglens_mqtt_bridge.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
