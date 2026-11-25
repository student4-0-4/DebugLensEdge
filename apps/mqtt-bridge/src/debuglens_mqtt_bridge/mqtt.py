"""The connection to the MQTT broker (paho-mqtt) and the bridge's main loop.

paho's network thread receives messages and hands them to the
:class:`~debuglens_mqtt_bridge.forwarder.Forwarder`; the thread that calls
:meth:`MqttBridge.run` forwards them to the API and sends the acknowledgements.
"""

import functools
import logging
import threading
from typing import Any, Final

from paho.mqtt.client import Client, ConnectFlags, DisconnectFlags, MQTTMessage
from paho.mqtt.enums import CallbackAPIVersion, MQTTErrorCode, MQTTProtocolVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

from debuglens_mqtt_bridge.config import BridgeSettings
from debuglens_mqtt_bridge.forwarder import Forwarder

logger = logging.getLogger(__name__)

SUBSCRIPTION_QOS: Final = 1
_KEEPALIVE_SECONDS: Final = 60
_RECONNECT_MIN_SECONDS: Final = 1
_RECONNECT_MAX_SECONDS: Final = 60
_MAX_IDLE_SECONDS: Final = 1.0


def create_client(settings: BridgeSettings) -> Client:
    """Create a paho client for a persistent QoS 1 session with manual acknowledgements."""
    client = Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        client_id=settings.mqtt_client_id,
        clean_session=False,  # the broker keeps undelivered messages for this client id
        protocol=MQTTProtocolVersion.MQTTv311,
        manual_ack=True,  # acknowledge only once the API has answered (ADR-009)
    )
    if settings.resolved_mqtt_tls:
        # Verifies the certificate chain and the host name.
        client.tls_set(ca_certs=str(settings.mqtt_ca_file) if settings.mqtt_ca_file else None)
    if settings.mqtt_username is not None:
        password = settings.mqtt_password.get_secret_value() if settings.mqtt_password else None
        client.username_pw_set(settings.mqtt_username, password)
    client.reconnect_delay_set(_RECONNECT_MIN_SECONDS, _RECONNECT_MAX_SECONDS)
    return client


class MqttBridge:
    """Subscribes to the broker and forwards messages until stopped.

    Args:
        settings: Broker connection and topic settings.
        forwarder: Decides what happens to each message.
        client: The paho client; created from ``settings`` by default.
    """

    def __init__(
        self, settings: BridgeSettings, forwarder: Forwarder, client: Client | None = None
    ) -> None:
        self._settings = settings
        self._forwarder = forwarder
        self._client = client or create_client(settings)
        self._closing = threading.Event()
        self._client.on_connect = self._on_connect
        self._client.on_connect_fail = self._on_connect_fail
        self._client.on_disconnect = self._on_disconnect
        self._client.on_subscribe = self._on_subscribe
        self._client.on_message = self._on_message

    def run(self, stop: threading.Event) -> None:
        """Connect, then forward messages until ``stop`` is set.

        Connection failures are retried in the background; messages that are
        not acknowledged when the bridge stops are delivered again by the
        broker on the next start.
        """
        self._client.connect_async(
            self._settings.mqtt_host, self._settings.resolved_mqtt_port, _KEEPALIVE_SECONDS
        )
        self._client.loop_start()
        try:
            while not stop.is_set():
                self._forward_and_acknowledge()
                due = self._forwarder.seconds_until_due()
                timeout = _MAX_IDLE_SECONDS if due is None else min(due, _MAX_IDLE_SECONDS)
                self._forwarder.wait_for_work(timeout)
        finally:
            self._forward_and_acknowledge()  # a last attempt for what has arrived
            self._closing.set()
            self._client.disconnect()
            self._client.loop_stop()

    def _forward_and_acknowledge(self) -> None:
        self._forwarder.forward()
        for ack in self._forwarder.take_acks():
            ack()

    # -- paho callbacks (network thread) ------------------------------------

    def _on_connect(
        self,
        client: Client,
        _userdata: Any,
        flags: ConnectFlags,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if reason_code.is_failure:
            logger.error(
                "the MQTT broker refused the connection; retrying",
                extra={"reason": str(reason_code)},
            )
            return
        logger.info(
            "connected to the MQTT broker", extra={"session_present": flags.session_present}
        )
        result, _ = client.subscribe(self._settings.topic_filter, qos=SUBSCRIPTION_QOS)
        if result is not MQTTErrorCode.MQTT_ERR_SUCCESS:
            logger.error("could not request the subscription", extra={"error": result.name})

    def _on_connect_fail(self, _client: Client, _userdata: Any) -> None:
        logger.warning(
            "cannot reach the MQTT broker; retrying",
            extra={
                "host": self._settings.mqtt_host,
                "port": self._settings.resolved_mqtt_port,
            },
        )

    def _on_subscribe(
        self,
        _client: Client,
        _userdata: Any,
        _mid: int,
        reason_codes: list[ReasonCode],
        _properties: Properties | None,
    ) -> None:
        topic_filter = self._settings.topic_filter
        if any(code.is_failure for code in reason_codes):
            logger.error(
                "the MQTT broker refused the subscription", extra={"topic_filter": topic_filter}
            )
        elif all(code.value < SUBSCRIPTION_QOS for code in reason_codes):
            logger.warning(
                "the MQTT broker granted QoS 0 only; messages can be lost while the bridge "
                "or the API is unavailable",
                extra={"topic_filter": topic_filter},
            )
        else:
            logger.info("subscribed", extra={"topic_filter": topic_filter})

    def _on_disconnect(
        self,
        _client: Client,
        _userdata: Any,
        _flags: DisconnectFlags,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        # Unacknowledged messages are delivered again after reconnecting.
        self._forwarder.reset()
        if self._closing.is_set():
            logger.info("disconnected from the MQTT broker")
        else:
            logger.warning(
                "lost the connection to the MQTT broker; reconnecting",
                extra={"reason": str(reason_code)},
            )

    def _on_message(
        self,
        client: Client,
        _userdata: Any,
        message: MQTTMessage,
    ) -> None:
        try:
            try:
                topic = message.topic
            except UnicodeDecodeError:
                topic = ""  # not UTF-8: ignored, but still acknowledged
            ack = functools.partial(client.ack, message.mid, message.qos) if message.qos else None
            self._forwarder.accept(topic, message.payload, ack)
        except Exception:  # paho's network thread must survive any failure
            logger.exception("unexpected error while receiving an MQTT message")
