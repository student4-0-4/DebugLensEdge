"""HttpTransport against a real local HTTP server."""

import contextlib
import json
import socket
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import debuglens
from debuglens import (
    DeliveryError,
    DeliveryErrorKind,
    DeliveryStatus,
    Event,
    HttpTransport,
    Source,
    TelemetryPayload,
    encode_batch,
)

TOKEN = "dlt_test-token-123"
Response = tuple[int, dict[str, str], bytes]


@dataclass
class RecordedRequest:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes


def stored_for_all(request: RecordedRequest) -> Response:
    events = json.loads(request.body)["events"]
    results = [
        {"index": index, "event_id": event["event_id"], "status": "stored"}
        for index, event in enumerate(events)
    ]
    return 200, {"Content-Type": "application/json"}, json.dumps({"results": results}).encode()


@dataclass
class FakeApi:
    base_url: str = ""
    requests: list[RecordedRequest] = field(default_factory=list)
    respond: Callable[[RecordedRequest], Response] = stored_for_all


@pytest.fixture
def api() -> Iterator[FakeApi]:
    fake = FakeApi()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            request = RecordedRequest("POST", self.path, dict(self.headers.items()), body)
            fake.requests.append(request)
            status, headers, payload = fake.respond(request)
            with contextlib.suppress(OSError):  # the client may have given up already
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        def do_GET(self) -> None:
            fake.requests.append(RecordedRequest("GET", self.path, dict(self.headers.items()), b""))
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            """Keep test output quiet."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    fake.base_url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield fake
    finally:
        server.shutdown()
        server.server_close()


def make_events(count: int = 2) -> list[Event]:
    return [
        Event(
            name="sensor.temperature",
            source=Source(device_id="node-1"),
            payload=TelemetryPayload(metric="temperature", value=float(index)),
        )
        for index in range(count)
    ]


def test_batches_are_posted_with_the_device_token(api: FakeApi) -> None:
    events = make_events()

    results = HttpTransport(api.base_url, TOKEN).send(events)

    [request] = api.requests
    assert request.path == "/api/v1/events"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert request.headers["Content-Type"] == "application/json"
    assert request.headers["User-Agent"] == f"debuglens-python/{debuglens.__version__}"
    assert request.body == encode_batch(events)
    assert [result.event_id for result in results] == [event.event_id for event in events]
    assert all(result.status is DeliveryStatus.STORED for result in results)


def test_the_sending_application_can_name_itself_first(api: FakeApi) -> None:
    HttpTransport(api.base_url, TOKEN, user_agent="my-gateway/1.2").send(make_events(1))

    [request] = api.requests
    assert request.headers["User-Agent"] == (
        f"my-gateway/1.2 debuglens-python/{debuglens.__version__}"
    )


@pytest.mark.parametrize("product", ["my gateway/1.2", "gateway", "a/b\r\nX-Evil: 1", "/1.0", ""])
def test_a_product_that_is_not_one_is_refused(product: str) -> None:
    with pytest.raises(ValueError, match="user_agent must be a product"):
        HttpTransport("http://127.0.0.1:8000", TOKEN, user_agent=product)


def test_per_event_outcomes_and_issues_are_reported(api: FakeApi) -> None:
    def mixed(_request: RecordedRequest) -> Response:
        body = {
            "results": [
                {"index": 0, "status": "duplicate"},
                {
                    "index": 1,
                    "status": "rejected",
                    "issues": [{"path": "/events/1/source/device_id", "message": "mismatch"}],
                },
            ]
        }
        return 200, {}, json.dumps(body).encode()

    api.respond = mixed

    duplicate, rejected = HttpTransport(api.base_url, TOKEN).send(make_events())

    assert duplicate.status is DeliveryStatus.DUPLICATE
    assert duplicate.delivered
    assert rejected.status is DeliveryStatus.REJECTED
    assert not rejected.delivered
    assert rejected.issues[0].path == "/events/1/source/device_id"


@pytest.mark.parametrize(
    ("status", "headers", "kind", "retry_after"),
    [
        (503, {}, DeliveryErrorKind.UNAVAILABLE, None),
        (429, {"Retry-After": "7"}, DeliveryErrorKind.UNAVAILABLE, 7.0),
        (401, {"WWW-Authenticate": "Bearer"}, DeliveryErrorKind.MISCONFIGURED, None),
        (404, {}, DeliveryErrorKind.MISCONFIGURED, None),
        (422, {}, DeliveryErrorKind.REJECTED, None),
        (413, {}, DeliveryErrorKind.REJECTED, None),
    ],
)
def test_http_failures_are_classified(
    api: FakeApi,
    status: int,
    headers: dict[str, str],
    kind: DeliveryErrorKind,
    retry_after: float | None,
) -> None:
    api.respond = lambda _request: (status, headers, b"{}")

    with pytest.raises(DeliveryError) as excinfo:
        HttpTransport(api.base_url, TOKEN).send(make_events())

    assert excinfo.value.kind is kind
    assert excinfo.value.status == status
    assert excinfo.value.retry_after == retry_after


def test_redirects_are_never_followed(api: FakeApi) -> None:
    api.respond = lambda _request: (302, {"Location": f"{api.base_url}/elsewhere"}, b"")

    with pytest.raises(DeliveryError) as excinfo:
        HttpTransport(api.base_url, TOKEN).send(make_events())

    assert excinfo.value.kind is DeliveryErrorKind.MISCONFIGURED
    assert [request.path for request in api.requests] == ["/api/v1/events"]


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b'{"results": []}',
        b'{"results": [{"status": "x"}]}',
        b"[" * 30_000 + b"]" * 30_000,  # nested too deeply for any Python's JSON parser
    ],
)
def test_unexpected_responses_keep_events_for_an_operator(api: FakeApi, body: bytes) -> None:
    api.respond = lambda _request: (200, {}, body)

    with pytest.raises(DeliveryError) as excinfo:
        HttpTransport(api.base_url, TOKEN).send(make_events(1))

    assert excinfo.value.kind is DeliveryErrorKind.MISCONFIGURED


def test_unreachable_apis_are_retryable() -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]  # closed again when the block ends

    with pytest.raises(DeliveryError) as excinfo:
        HttpTransport(f"http://127.0.0.1:{port}", TOKEN, timeout=2).send(make_events(1))

    assert excinfo.value.kind is DeliveryErrorKind.UNAVAILABLE


def test_slow_apis_time_out_and_are_retryable(api: FakeApi) -> None:
    def slow(request: RecordedRequest) -> Response:
        time.sleep(1.0)
        return stored_for_all(request)

    api.respond = slow

    with pytest.raises(DeliveryError) as excinfo:
        HttpTransport(api.base_url, TOKEN, timeout=0.2).send(make_events(1))

    assert excinfo.value.kind is DeliveryErrorKind.UNAVAILABLE


@pytest.mark.parametrize(
    "url",
    ["http://gateway.example:8000", "http://192.168.1.10:8000", "http://[2001:db8::1]:8000"],
)
def test_tokens_are_not_sent_over_plain_http_to_remote_hosts(url: str) -> None:
    with pytest.raises(ValueError, match="plain HTTP"):
        HttpTransport(url, TOKEN)

    assert HttpTransport(url, TOKEN, allow_insecure_http=True).url.endswith("/api/v1/events")


@pytest.mark.parametrize(
    "url",
    ["http://localhost:8000", "http://127.0.0.1:8000/", "http://[::1]:8000", "https://x.example"],
)
def test_loopback_http_and_https_are_allowed(url: str) -> None:
    assert HttpTransport(url, TOKEN).url == url.rstrip("/") + "/api/v1/events"


@pytest.mark.parametrize(
    ("url", "token"),
    [
        ("ftp://127.0.0.1", TOKEN),
        ("127.0.0.1:8000", TOKEN),
        ("http://user:pass@127.0.0.1", TOKEN),
        ("http://127.0.0.1?x=1", TOKEN),
        ("http://127.0.0.1", ""),
        ("http://127.0.0.1", "has space"),
        ("http://127.0.0.1", "line\nbreak"),
    ],
)
def test_unusable_urls_and_tokens_are_refused(url: str, token: str) -> None:
    with pytest.raises(ValueError, match=r"base_url|token"):
        HttpTransport(url, token)


def test_the_token_never_appears_in_the_representation() -> None:
    transport = HttpTransport("http://127.0.0.1:8000", TOKEN)

    assert TOKEN not in repr(transport)
    assert transport.url == "http://127.0.0.1:8000/api/v1/events"
