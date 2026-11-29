"""Command-line entry point: ``debuglens-mqtt-bridge`` (or ``python -m debuglens_mqtt_bridge``)."""

import argparse
import logging
import signal
import sys
import threading
from collections.abc import Sequence
from types import FrameType

from pydantic import ValidationError

from debuglens import HttpTransport, Transport
from debuglens_mqtt_bridge import __version__
from debuglens_mqtt_bridge.config import format_validation_error, get_settings, is_loopback_host
from debuglens_mqtt_bridge.forwarder import Forwarder
from debuglens_mqtt_bridge.logging_config import configure_logging
from debuglens_mqtt_bridge.mqtt import MqttBridge
from debuglens_mqtt_bridge.tokens import TokenFileError, load_device_tokens

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser for the ``debuglens-mqtt-bridge`` command."""
    parser = argparse.ArgumentParser(
        prog="debuglens-mqtt-bridge",
        description=(
            "Forward DebugLens v1 events that devices publish to an MQTT broker "
            "(<prefix>/<device-id>/events) to the DebugLens API, with each device's own "
            "token. Configuration is read from DEBUGLENS_BRIDGE_* environment variables "
            "(see .env.example)."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the bridge until it receives SIGINT or SIGTERM.

    Returns:
        The process exit code: ``0`` after a clean shutdown, ``2`` when the
        configuration or the token file is invalid.
    """
    build_parser().parse_args(argv)
    try:
        settings = get_settings()
    except ValidationError as error:
        sys.stderr.write(format_validation_error(error) + "\n")
        return 2
    configure_logging(level=settings.log_level, log_format=settings.log_format)

    try:
        tokens = load_device_tokens(settings.tokens_file)
        transports: dict[str, Transport] = {
            device_id: HttpTransport(
                settings.api_url,
                token,
                allow_insecure_http=settings.api_allow_insecure_http,
                # The API's integrations report tells the bridge's batches apart by it.
                user_agent=f"debuglens-mqtt-bridge/{__version__}",
            )
            for device_id, token in tokens.items()
        }
    except (TokenFileError, ValueError) as error:
        sys.stderr.write(f"error: {error}\n")
        return 2

    if not settings.resolved_mqtt_tls and not is_loopback_host(settings.mqtt_host):
        logger.warning(
            "the connection to the MQTT broker is not encrypted; broker credentials and "
            "events travel in clear text"
        )
    logger.info(
        "starting MQTT bridge",
        extra={
            "version": __version__,
            "broker": f"{settings.mqtt_host}:{settings.resolved_mqtt_port}",
            "tls": settings.resolved_mqtt_tls,
            "topic_filter": settings.topic_filter,
            "api_url": settings.api_url,
            "devices": len(transports),
        },
    )

    forwarder = Forwarder(transports, topic_prefix=settings.mqtt_topic_prefix)
    stop = threading.Event()

    def request_stop(_signum: int, _frame: FrameType | None) -> None:
        stop.set()
        forwarder.wake()

    for name in ("SIGINT", "SIGTERM"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), request_stop)

    MqttBridge(settings, forwarder).run(stop)
    logger.info("MQTT bridge stopped", extra={"unacknowledged": forwarder.unacknowledged})
    return 0
