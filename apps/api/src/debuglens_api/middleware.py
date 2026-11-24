"""ASGI middleware for the API service."""

import logging
import time
from http import HTTPStatus
from typing import Final

from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("debuglens_api.http")

_MAX_LOGGED_PATH_LENGTH: Final = 256


class RequestLoggingMiddleware:
    """Emit one structured log record per HTTP request.

    Only the method, path, status code, and duration are recorded. Client
    addresses, query strings, headers, and bodies are deliberately not logged
    (data minimization; see docs/security/baseline.md).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Process one ASGI connection, logging HTTP requests on completion."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        # Reported when the application fails before sending a response; the
        # server error middleware then answers with HTTP 500.
        status_code = int(HTTPStatus.INTERNAL_SERVER_ERROR)

        async def send_and_capture_status(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_and_capture_status)
        finally:
            logger.log(
                logging.ERROR if status_code >= HTTPStatus.INTERNAL_SERVER_ERROR else logging.INFO,
                "request completed",
                extra={
                    "method": scope["method"],
                    "path": str(scope["path"])[:_MAX_LOGGED_PATH_LENGTH],
                    "status_code": status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            )
