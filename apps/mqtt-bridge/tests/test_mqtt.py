"""The bridge's MQTT side: the real paho client against a minimal test broker."""

import logging
import shutil
import ssl
import subprocess
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from mqtt_testing import FakeBroker, RecordingTransport, events_topic, make_event

from debuglens import DeliveryError, DeliveryErrorKind, Transport
from debuglens_mqtt_bridge.config import BridgeSettings
from debuglens_mqtt_bridge.forwarder import Forwarder
from debuglens_mqtt_bridge.mqtt import MqttBridge

CLIENT_ID = "bridge-under-test"
TOPIC_FILTER = "debuglens/v1/#"


def bridge_settings(broker: FakeBroker, **values: object) -> BridgeSettings:
    return BridgeSettings.model_validate(
        {
            "tokens_file": Path("unused.toml"),
            "mqtt_host": "127.0.0.1",
            "mqtt_port": broker.port,
            "mqtt_client_id": CLIENT_ID,
            **values,
        }
    )


def fast_forwarder(**transports: Transport) -> Forwarder:
    return Forwarder(
        {device_id.replace("_", "-"): transport for device_id, transport in transports.items()},
        topic_prefix="debuglens/v1",
        initial_backoff=0.05,
        max_backoff=0.2,
    )


@contextmanager
def running_bridge(settings: BridgeSettings, forwarder: Forwarder) -> Iterator[threading.Event]:
    stop = threading.Event()
    thread = threading.Thread(target=MqttBridge(settings, forwarder).run, args=(stop,))
    thread.start()
    try:
        yield stop
    finally:
        stop.set()
        forwarder.wake()
        thread.join(timeout=15)
        assert not thread.is_alive()


def unavailable() -> DeliveryError:
    return DeliveryError("unavailable", kind=DeliveryErrorKind.UNAVAILABLE, status=503)


def subscribed(broker: FakeBroker) -> bool:
    return broker.subscriptions(CLIENT_ID) == {TOPIC_FILTER: 1}


def test_the_bridge_subscribes_with_qos1_in_a_persistent_session(broker: FakeBroker) -> None:
    with running_bridge(bridge_settings(broker), fast_forwarder(node_1=RecordingTransport())):
        assert broker.wait_until(lambda: subscribed(broker))

    [connect] = broker.connects
    assert connect.client_id == CLIENT_ID
    assert connect.clean_session is False
    assert connect.username is None


def test_events_are_forwarded_and_acknowledged_in_arrival_order(broker: FakeBroker) -> None:
    first, second = RecordingTransport(), RecordingTransport()
    events = [make_event("node-1", 1.0), make_event("node-2", 2.0), make_event("node-1", 3.0)]

    with running_bridge(bridge_settings(broker), fast_forwarder(node_1=first, node_2=second)):
        assert broker.wait_until(lambda: subscribed(broker))
        for event in events:
            broker.publish(events_topic(event.source.device_id), event.to_json().encode())
        assert broker.wait_until(lambda: len(broker.acknowledged) == 3)

    assert [ack.payload for ack in broker.acknowledged] == [e.to_json().encode() for e in events]
    assert first.stored_ids == [events[0].event_id, events[2].event_id]
    assert second.stored_ids == [events[1].event_id]


def test_messages_stay_unacknowledged_while_the_api_is_unavailable(broker: FakeBroker) -> None:
    transport = RecordingTransport()
    transport.failures.extend(unavailable() for _ in range(1_000))
    event = make_event("node-1")

    with running_bridge(bridge_settings(broker), fast_forwarder(node_1=transport)):
        assert broker.wait_until(lambda: subscribed(broker))
        broker.publish(events_topic("node-1"), event.to_json().encode())
        assert broker.wait_until(lambda: len(transport.batches) >= 3)  # retried ...
        assert broker.in_flight(CLIENT_ID) == 1  # ... and still not acknowledged
        assert broker.acknowledged == []

        transport.failures.clear()  # the API is back
        assert broker.wait_until(lambda: len(broker.acknowledged) == 1)

    assert transport.stored_ids == [event.event_id]


def test_unacknowledged_messages_are_delivered_again_after_a_lost_connection(
    broker: FakeBroker, caplog: pytest.LogCaptureFixture
) -> None:
    transport = RecordingTransport()
    transport.failures.extend(unavailable() for _ in range(1_000))
    events = [make_event("node-1", value) for value in (1.0, 2.0)]

    with (
        caplog.at_level(logging.INFO),
        running_bridge(bridge_settings(broker), fast_forwarder(node_1=transport)),
    ):
        assert broker.wait_until(lambda: subscribed(broker))
        for event in events:
            broker.publish(events_topic("node-1"), event.to_json().encode())
        assert broker.wait_until(lambda: broker.in_flight(CLIENT_ID) == 2)

        broker.drop_connection(CLIENT_ID)
        assert broker.wait_until(lambda: len(broker.connects) == 2, timeout=15)
        transport.failures.clear()
        assert broker.wait_until(lambda: len(broker.acknowledged) == 2, timeout=15)

    assert sorted(transport.stored_ids) == sorted(event.event_id for event in events)
    messages = [record.getMessage() for record in caplog.records]
    assert "lost the connection to the MQTT broker; reconnecting" in messages


def test_messages_published_while_the_bridge_was_down_are_delivered_later(
    broker: FakeBroker,
) -> None:
    transport = RecordingTransport()
    with running_bridge(bridge_settings(broker), fast_forwarder(node_1=transport)):
        assert broker.wait_until(lambda: subscribed(broker))
    assert broker.wait_until(lambda: not broker.is_connected(CLIENT_ID))

    offline = [make_event("node-1", value) for value in (1.0, 2.0, 3.0)]
    for event in offline:
        broker.publish(events_topic("node-1"), event.to_json().encode())
    assert broker.unacknowledged(CLIENT_ID) == 3

    with running_bridge(bridge_settings(broker), fast_forwarder(node_1=transport)):
        assert broker.wait_until(lambda: len(broker.acknowledged) == 3)

    assert transport.stored_ids == [event.event_id for event in offline]


def test_the_broker_holds_back_messages_beyond_its_in_flight_window() -> None:
    broker = FakeBroker(max_inflight=5)
    broker.start()
    try:
        transport = RecordingTransport()
        transport.failures.extend(unavailable() for _ in range(1_000))
        forwarder = fast_forwarder(node_1=transport)
        events = [make_event("node-1", float(value)) for value in range(20)]

        with running_bridge(bridge_settings(broker), forwarder):
            assert broker.wait_until(lambda: subscribed(broker))
            for event in events:
                broker.publish(events_topic("node-1"), event.to_json().encode())
            assert broker.wait_until(lambda: forwarder.unacknowledged == 5)
            assert broker.unacknowledged(CLIENT_ID) == 20  # the rest waits in the broker

            transport.failures.clear()
            assert broker.wait_until(lambda: len(broker.acknowledged) == 20)

        assert [ack.payload for ack in broker.acknowledged] == [
            event.to_json().encode() for event in events
        ]
    finally:
        broker.stop()


def test_invalid_messages_are_acknowledged_and_dropped(broker: FakeBroker) -> None:
    transport = RecordingTransport()

    with running_bridge(bridge_settings(broker), fast_forwarder(node_1=transport)):
        assert broker.wait_until(lambda: subscribed(broker))
        broker.publish(events_topic("node-1"), b"not an event")
        broker.publish(events_topic("node-9"), make_event("node-9").to_json().encode())
        broker.publish("debuglens/v1/node-1/status", b"online")
        assert broker.wait_until(lambda: len(broker.acknowledged) == 3)

    assert transport.batches == []


def test_broker_credentials_are_sent() -> None:
    broker = FakeBroker(credentials=("bridge", "broker-secret"))
    broker.start()
    try:
        settings = bridge_settings(broker, mqtt_username="bridge", mqtt_password="broker-secret")
        with running_bridge(settings, fast_forwarder(node_1=RecordingTransport())):
            assert broker.wait_until(lambda: subscribed(broker))
        assert (broker.connects[0].username, broker.connects[0].password) == (
            "bridge",
            "broker-secret",
        )
    finally:
        broker.stop()


def test_a_refused_connection_is_logged_without_the_password(
    caplog: pytest.LogCaptureFixture,
) -> None:
    broker = FakeBroker(credentials=("bridge", "right-password"))
    broker.start()
    try:
        settings = bridge_settings(broker, mqtt_username="bridge", mqtt_password="wrong-password")
        with (
            caplog.at_level(logging.INFO),
            running_bridge(settings, fast_forwarder(node_1=RecordingTransport())),
        ):
            assert broker.wait_until(lambda: len(broker.connects) >= 1)
            assert broker.wait_until(
                lambda: any("refused the connection" in r.getMessage() for r in caplog.records)
            )
        assert broker.subscriptions(CLIENT_ID) == {}
        rendered = "\n".join(f"{r.getMessage()} {vars(r)}" for r in caplog.records)
        assert "wrong-password" not in rendered
    finally:
        broker.stop()


def test_stopping_disconnects_cleanly(broker: FakeBroker, caplog: pytest.LogCaptureFixture) -> None:
    with (
        caplog.at_level(logging.INFO),
        running_bridge(bridge_settings(broker), fast_forwarder(node_1=RecordingTransport())),
    ):
        assert broker.wait_until(lambda: subscribed(broker))

    assert broker.wait_until(lambda: not broker.is_connected(CLIENT_ID))
    assert "disconnected from the MQTT broker" in [r.getMessage() for r in caplog.records]


# -- TLS --------------------------------------------------------------------


@pytest.fixture
def certificate(tmp_path: Path) -> tuple[Path, Path]:
    """A self-signed certificate for 127.0.0.1, made with the openssl command."""
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("the openssl command is not available")
    cert, key = tmp_path / "broker-cert.pem", tmp_path / "broker-private.pem"
    subprocess.run(
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
            "-subj",
            "/CN=DebugLens test broker",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )
    return cert, key


@pytest.fixture
def tls_broker(certificate: tuple[Path, Path]) -> Iterator[FakeBroker]:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(*certificate)
    broker = FakeBroker(ssl_context=context)
    broker.start()
    yield broker
    broker.stop()


def test_tls_connections_verify_the_broker_certificate(
    tls_broker: FakeBroker, certificate: tuple[Path, Path]
) -> None:
    transport = RecordingTransport()
    event = make_event("node-1")
    settings = bridge_settings(tls_broker, mqtt_ca_file=certificate[0])
    assert settings.resolved_mqtt_tls

    with running_bridge(settings, fast_forwarder(node_1=transport)):
        assert tls_broker.wait_until(lambda: subscribed(tls_broker))
        tls_broker.publish(events_topic("node-1"), event.to_json().encode())
        assert tls_broker.wait_until(lambda: len(tls_broker.acknowledged) == 1)

    assert transport.stored_ids == [event.event_id]


# paho-mqtt 2.2 leaves the socket of a failed TLS handshake to the garbage
# collector, which reports it as a ResourceWarning; the refusal itself is what
# this test checks.
@pytest.mark.filterwarnings("ignore:unclosed <ssl.SSLSocket:ResourceWarning")
def test_an_untrusted_broker_certificate_is_refused(
    tls_broker: FakeBroker, caplog: pytest.LogCaptureFixture
) -> None:
    settings = bridge_settings(tls_broker, mqtt_tls=True)  # system trust store only

    with (
        caplog.at_level(logging.WARNING),
        running_bridge(settings, fast_forwarder(node_1=RecordingTransport())),
    ):
        assert tls_broker.wait_until(
            lambda: any("cannot reach the MQTT broker" in r.getMessage() for r in caplog.records)
        )

    assert tls_broker.connects == []
