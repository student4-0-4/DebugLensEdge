"""Stand-ins for AI providers in tests: a local HTTP server that records requests.

:class:`FakeProviderServer` answers each request with the next queued
:class:`Reply` (or the default one) and records what it received, so tests can
check exactly what DebugLens sends to Ollama or to Anthropic's API without any
network access.
"""

import json
import socket
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Self


@dataclass(frozen=True)
class Recorded:
    """A request the server received."""

    method: str
    path: str
    headers: dict[str, str]
    body: bytes

    def json(self) -> dict[str, object]:
        """The body as a JSON object."""
        data: object = json.loads(self.body)
        assert isinstance(data, dict)
        return data


@dataclass(frozen=True)
class Reply:
    """What the server answers: a status, a body, extra headers, and a delay."""

    status: int = 200
    body: object = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    delay: float = 0.0

    def encoded(self) -> bytes:
        """The body as bytes: as given, or JSON."""
        return self.body if isinstance(self.body, bytes) else json.dumps(self.body).encode()


class FakeProviderServer:
    """A threaded HTTP server on 127.0.0.1 that plays an AI provider."""

    def __init__(self, default: Reply | None = None) -> None:
        self.requests: list[Recorded] = []
        self.default = default or Reply()
        self._replies: deque[Reply] = deque()
        self._lock = threading.Lock()
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:
                self._answer()

            def do_POST(self) -> None:
                self._answer()

            def _answer(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length) if length else b""
                reply = server._record_and_pick(
                    Recorded(
                        method=self.command,
                        path=self.path,
                        headers={name.lower(): value for name, value in self.headers.items()},
                        body=body,
                    )
                )
                if reply.delay:
                    time.sleep(reply.delay)
                data = reply.encoded()
                self.send_response(reply.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for name, value in reply.headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002 (the standard library's name)
                """Keep test output quiet."""

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        """The server's base URL."""
        host, port = self._server.server_address[:2]
        return f"http://{host!s}:{port}"

    def reply(self, *replies: Reply) -> None:
        """Answer the next requests with these replies, in order."""
        with self._lock:
            self._replies.extend(replies)

    def _record_and_pick(self, request: Recorded) -> Reply:
        with self._lock:
            self.requests.append(request)
            return self._replies.popleft() if self._replies else self.default

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


def closed_port() -> int:
    """A port on 127.0.0.1 that nothing listens on (it was free a moment ago)."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def ollama_reply(
    content: str, *, model: str = "llama3.2:latest", done_reason: str | None = "stop"
) -> Reply:
    """A non-streaming reply of Ollama's chat API."""
    body: dict[str, object] = {
        "model": model,
        "created_at": "2026-11-27T12:00:00.000000Z",
        "message": {"role": "assistant", "content": content},
        "done": True,
        "total_duration": 1_000_000,
        "prompt_eval_count": 100,
        "eval_count": 50,
    }
    if done_reason is not None:
        body["done_reason"] = done_reason
    return Reply(body=body)


def anthropic_reply(
    text: str,
    *,
    model: str = "claude-opus-5-5",
    stop_reason: str = "end_turn",
    stop_details: dict[str, object] | None = None,
) -> Reply:
    """A reply of Anthropic's Messages API."""
    return Reply(
        body={
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": text}] if text else [],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "stop_details": stop_details,
            "usage": {"input_tokens": 100, "output_tokens": 50},
        }
    )


def answer(
    summary: list[tuple[str, list[str]]],
    ranking: list[tuple[str, str, list[str]]] | None = None,
) -> str:
    """An answer in the shape the providers are asked for."""
    data: dict[str, object] = {
        "summary": [{"text": text, "evidence": evidence} for text, evidence in summary]
    }
    if ranking is not None:
        data["ranking"] = [
            {"hypothesis": label, "reason": reason, "evidence": evidence}
            for label, reason, evidence in ranking
        ]
    return json.dumps(data)
