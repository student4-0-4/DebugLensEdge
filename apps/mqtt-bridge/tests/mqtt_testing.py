"""Test helpers: a minimal MQTT 3.1.1 broker and a transport that behaves like the API.

The broker implements what the bridge relies on: CONNECT with credentials and
persistent sessions, SUBSCRIBE with wildcards, PUBLISH and PUBACK for QoS 0
and 1 with an in-flight window, redelivery of unacknowledged messages after a
reconnect, PINGREQ, and DISCONNECT. It records every acknowledgement in order.
"""

import contextlib
import socket
import socketserver
import ssl
import struct
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final
from uuid import UUID

from paho.mqtt.client import topic_matches_sub

from debuglens import DeliveryError, DeliveryResult, DeliveryStatus, Event, Source, TelemetryPayload

_CONNECT: Final = 1
_PUBLISH: Final = 3
_PUBACK: Final = 4
_SUBSCRIBE: Final = 8
_UNSUBSCRIBE: Final = 10
_PINGREQ: Final = 12
_DISCONNECT: Final = 14
_NOT_AUTHORIZED: Final = 5


def make_event(device_id: str = "node-1", value: float = 21.5) -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id=device_id),
        payload=TelemetryPayload(metric="temperature", value=value, unit="Cel"),
    )


def events_topic(device_id: str) -> str:
    return f"debuglens/v1/{device_id}/events"


class RecordingTransport:
    """Stores events once per id, like the API, and fails on request."""

    def __init__(self) -> None:
        self.batches: list[list[Event]] = []
        self.failures: deque[DeliveryError] = deque()
        self.rejected_ids: set[UUID] = set()
        self._stored: dict[UUID, str] = {}
        self._lock = threading.Lock()

    @property
    def stored_ids(self) -> list[UUID]:
        with self._lock:
            return list(self._stored)

    def send(self, events: Sequence[Event], /) -> list[DeliveryResult]:
        with self._lock:
            self.batches.append(list(events))
            if self.failures:
                raise self.failures.popleft()
            results: list[DeliveryResult] = []
            for event in events:
                document = event.to_json()
                previous = self._stored.get(event.event_id)
                if event.event_id in self.rejected_ids:
                    status = DeliveryStatus.REJECTED
                elif previous is None:
                    self._stored[event.event_id] = document
                    status = DeliveryStatus.STORED
                elif previous == document:
                    status = DeliveryStatus.DUPLICATE
                else:
                    status = DeliveryStatus.CONFLICT
                results.append(DeliveryResult(event.event_id, status))
            return results


# -- MQTT 3.1.1 wire format -------------------------------------------------


def _encode_length(length: int) -> bytes:
    encoded = bytearray()
    while True:
        byte, length = length % 128, length // 128
        encoded.append(byte | (0x80 if length else 0))
        if not length:
            return bytes(encoded)


def _packet(first_byte: int, body: bytes = b"") -> bytes:
    return bytes([first_byte]) + _encode_length(len(body)) + body


def _string(value: str) -> bytes:
    raw = value.encode("utf-8")
    return struct.pack("!H", len(raw)) + raw


def _receive_exactly(sock: socket.socket, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError("connection closed")
        data.extend(chunk)
    return bytes(data)


def _receive_packet(sock: socket.socket) -> tuple[int, int, bytes]:
    first = _receive_exactly(sock, 1)[0]
    length, multiplier = 0, 1
    while True:
        byte = _receive_exactly(sock, 1)[0]
        length += (byte & 0x7F) * multiplier
        multiplier *= 128
        if not byte & 0x80:
            break
    return first >> 4, first & 0x0F, _receive_exactly(sock, length) if length else b""


class _Reader:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self._position = 0

    def take(self, size: int) -> bytes:
        chunk = self._data[self._position : self._position + size]
        self._position += size
        return chunk

    def uint16(self) -> int:
        value: int = struct.unpack("!H", self.take(2))[0]
        return value

    def string(self) -> str:
        return self.take(self.uint16()).decode("utf-8")

    def rest(self) -> bytes:
        return self.take(len(self._data) - self._position)


# -- broker -----------------------------------------------------------------


@dataclass(frozen=True)
class ConnectRecord:
    client_id: str
    clean_session: bool
    username: str | None
    password: str | None


@dataclass(frozen=True)
class Acknowledged:
    """A message that a subscriber acknowledged (PUBACK), in acknowledgement order."""

    client_id: str
    topic: str
    payload: bytes


@dataclass(frozen=True)
class _Message:
    topic: str
    payload: bytes
    qos: int


@dataclass
class _Session:
    client_id: str
    persistent: bool
    subscriptions: dict[str, int] = field(default_factory=dict)
    inflight: dict[int, _Message] = field(default_factory=dict)
    queue: deque[_Message] = field(default_factory=deque)
    connection: "_Connection | None" = None
    next_mid: int = 1


class FakeBroker:
    """A minimal MQTT 3.1.1 broker for tests; see the module docstring."""

    def __init__(
        self,
        *,
        credentials: tuple[str, str] | None = None,
        max_inflight: int = 20,
        ssl_context: ssl.SSLContext | None = None,
        port: int = 0,
    ) -> None:
        self.credentials = credentials
        self.max_inflight = max_inflight
        self.ssl_context = ssl_context
        self.connects: list[ConnectRecord] = []
        self.acknowledged: list[Acknowledged] = []
        self._sessions: dict[str, _Session] = {}
        self._connections: set[_Connection] = set()
        self._condition = threading.Condition()
        self._server = _Server(self, port)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        port: int = self._server.server_address[1]
        return port

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        with self._condition:
            connections = list(self._connections)
        for connection in connections:
            connection.close()
        self._thread.join(timeout=5)

    def publish(self, topic: str, payload: bytes, qos: int = 1) -> None:
        """Route a message as if a device had published it."""
        with self._condition:
            self._route(_Message(topic, payload, qos))
            self._condition.notify_all()

    def wait_until(self, predicate: Callable[[], bool], timeout: float = 10.0) -> bool:
        """Wait until ``predicate`` (evaluated under the broker's lock) holds.

        The predicate is checked whenever the broker's state changes and at
        least every 50 ms, so it may also depend on state outside the broker.
        """
        deadline = time.monotonic() + timeout
        with self._condition:
            while not predicate():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(min(remaining, 0.05))
            return True

    def is_connected(self, client_id: str) -> bool:
        session = self._sessions.get(client_id)
        return session is not None and session.connection is not None

    def subscriptions(self, client_id: str) -> dict[str, int]:
        with self._condition:
            session = self._sessions.get(client_id)
            return dict(session.subscriptions) if session else {}

    def unacknowledged(self, client_id: str) -> int:
        """Messages for ``client_id`` that are in flight or still queued."""
        session = self._sessions.get(client_id)
        return 0 if session is None else len(session.inflight) + len(session.queue)

    def in_flight(self, client_id: str) -> int:
        session = self._sessions.get(client_id)
        return 0 if session is None else len(session.inflight)

    def drop_connection(self, client_id: str) -> None:
        """Close a client's connection from the broker side."""
        with self._condition:
            session = self._sessions.get(client_id)
            connection = session.connection if session else None
        if connection is not None:
            connection.close()

    # -- called by connections, under no lock ---------------------------------

    def _attach(self, connection: "_Connection", record: ConnectRecord) -> bool:
        with self._condition:
            self.connects.append(record)
            if self.credentials is not None and (record.username, record.password) != (
                self.credentials
            ):
                connection.send(_packet(0x20, bytes([0, _NOT_AUTHORIZED])))
                self._condition.notify_all()
                return False
            existing = self._sessions.get(record.client_id)
            if existing is not None and existing.connection is not None:
                existing.connection.close()
            if record.clean_session or existing is None:
                existing_present = False
                session = _Session(record.client_id, persistent=not record.clean_session)
                self._sessions[record.client_id] = session
            else:
                existing_present = True
                session = existing
            session.connection = connection
            connection.session = session
            connection.send(_packet(0x20, bytes([1 if existing_present else 0, 0])))
            for mid, message in session.inflight.items():  # redeliver, in the original order
                connection.send_publish(message, mid, duplicate=True)
            self._pump(session)
            self._condition.notify_all()
            return True

    def _detach(self, connection: "_Connection") -> None:
        with self._condition:
            self._connections.discard(connection)
            session = connection.session
            if session is not None and session.connection is connection:
                session.connection = None
                if not session.persistent:
                    del self._sessions[session.client_id]
            self._condition.notify_all()

    def _subscribe(self, session: _Session, filters: list[tuple[str, int]]) -> list[int]:
        with self._condition:
            granted = [min(qos, 1) for _, qos in filters]
            for (topic_filter, _), qos in zip(filters, granted, strict=True):
                session.subscriptions[topic_filter] = qos
            self._condition.notify_all()
            return granted

    def _acknowledge(self, session: _Session, mid: int) -> None:
        with self._condition:
            message = session.inflight.pop(mid, None)
            if message is not None:
                self.acknowledged.append(
                    Acknowledged(session.client_id, message.topic, message.payload)
                )
                self._pump(session)
            self._condition.notify_all()

    # -- routing, under the lock -----------------------------------------------

    def _route(self, message: _Message) -> None:
        for session in self._sessions.values():
            granted = [
                qos
                for topic_filter, qos in session.subscriptions.items()
                if topic_matches_sub(topic_filter, message.topic)
            ]
            if not granted:
                continue
            qos = min(max(granted), message.qos)
            delivery = _Message(message.topic, message.payload, qos)
            if qos == 0:
                if session.connection is not None:
                    session.connection.send_publish(delivery, None, duplicate=False)
                continue
            session.queue.append(delivery)
            self._pump(session)

    def _pump(self, session: _Session) -> None:
        while (
            session.connection is not None
            and session.queue
            and len(session.inflight) < self.max_inflight
        ):
            message = session.queue.popleft()
            mid = session.next_mid
            session.next_mid = mid % 65535 + 1
            session.inflight[mid] = message
            session.connection.send_publish(message, mid, duplicate=False)


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False
    block_on_close = False

    def __init__(self, broker: FakeBroker, port: int) -> None:
        self.broker = broker
        super().__init__(("127.0.0.1", port), _Connection)

    def get_request(self) -> tuple[socket.socket, object]:
        sock, address = super().get_request()
        if self.broker.ssl_context is not None:
            try:
                sock = self.broker.ssl_context.wrap_socket(sock, server_side=True)
            except (ssl.SSLError, OSError):
                sock.close()
                raise
        return sock, address


class _Connection(socketserver.BaseRequestHandler):
    server: _Server
    request: socket.socket

    def setup(self) -> None:
        self.session: _Session | None = None
        self._send_lock = threading.Lock()
        self._closed = False
        with self.server.broker._condition:
            self.server.broker._connections.add(self)

    def handle(self) -> None:
        broker = self.server.broker
        try:
            while True:
                kind, flags, body = _receive_packet(self.request)
                if kind == _CONNECT:
                    if not broker._attach(self, _parse_connect(body)):
                        return
                elif kind == _PUBLISH:
                    self._handle_publish(flags, body)
                elif kind == _PUBACK and self.session is not None:
                    broker._acknowledge(self.session, _Reader(body).uint16())
                elif kind == _SUBSCRIBE and self.session is not None:
                    self._handle_subscribe(body)
                elif kind == _UNSUBSCRIBE:
                    self.send(_packet(0xB0, body[:2]))
                elif kind == _PINGREQ:
                    self.send(_packet(0xD0))
                elif kind == _DISCONNECT:
                    return
        except (ConnectionError, OSError, ssl.SSLError):
            return
        finally:
            broker._detach(self)

    def finish(self) -> None:
        self.close()

    def send(self, data: bytes) -> None:
        with self._send_lock:
            if not self._closed:
                try:
                    self.request.sendall(data)
                except OSError:
                    self._closed = True

    def send_publish(self, message: _Message, mid: int | None, *, duplicate: bool) -> None:
        first = 0x30 | (message.qos << 1) | (0x08 if duplicate else 0)
        body = _string(message.topic)
        if mid is not None:
            body += struct.pack("!H", mid)
        self.send(_packet(first, body + message.payload))

    def close(self) -> None:
        with self._send_lock:
            if self._closed:
                return
            self._closed = True
        with contextlib.suppress(OSError):
            self.request.shutdown(socket.SHUT_RDWR)
        self.request.close()

    def _handle_publish(self, flags: int, body: bytes) -> None:
        qos = (flags >> 1) & 0x03
        reader = _Reader(body)
        topic = reader.string()
        if qos:
            mid = reader.uint16()
            self.send(_packet(0x40, struct.pack("!H", mid)))
        self.server.broker.publish(topic, reader.rest(), min(qos, 1))

    def _handle_subscribe(self, body: bytes) -> None:
        reader = _Reader(body)
        packet_id = reader.uint16()
        filters: list[tuple[str, int]] = []
        while True:
            try:
                topic_filter = reader.string()
            except struct.error:
                break
            filters.append((topic_filter, reader.take(1)[0]))
        assert self.session is not None
        granted = self.server.broker._subscribe(self.session, filters)
        self.send(_packet(0x90, struct.pack("!H", packet_id) + bytes(granted)))


def _parse_connect(body: bytes) -> ConnectRecord:
    reader = _Reader(body)
    reader.string()  # protocol name
    reader.take(1)  # protocol level
    flags = reader.take(1)[0]
    reader.uint16()  # keep-alive
    client_id = reader.string()
    if flags & 0x04:  # will topic and message
        reader.string()
        reader.take(reader.uint16())
    username = reader.string() if flags & 0x80 else None
    password = reader.take(reader.uint16()).decode("utf-8") if flags & 0x40 else None
    return ConnectRecord(client_id, bool(flags & 0x02), username, password)
