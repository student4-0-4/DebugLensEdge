"""ASGI middleware for the API service."""

import logging
import time
from collections.abc import Sequence
from http import HTTPStatus
from typing import Final

from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("debuglens_api.http")

_MAX_LOGGED_PATH_LENGTH: Final = 256
_CORS_MAX_AGE_SECONDS: Final = 600
_INCIDENTS_PREFIX: Final = "/api/v1/incidents/"
_ANALYSES_SUFFIX: Final = "/analyses"


def accepts_browser_posts(path: str) -> bool:
    """Whether browsers may POST to ``path``: only to request AI analyses (ADR-015).

    That is ``/api/v1/incidents/{incident_id}/analyses``; every other endpoint
    stays read-only for browsers, so a web page can never send events.
    """
    if not (path.startswith(_INCIDENTS_PREFIX) and path.endswith(_ANALYSES_SUFFIX)):
        return False
    incident_id = path[len(_INCIDENTS_PREFIX) : -len(_ANALYSES_SUFFIX)]
    return bool(incident_id) and "/" not in incident_id


class ApiCorsMiddleware:
    """CORS for an explicit allowlist of origins, never with credentials.

    Browsers may use ``GET`` with an ``Authorization`` header everywhere, and
    ``POST`` with a ``Content-Type`` header only where
    :func:`accepts_browser_posts` allows it.
    """

    def __init__(self, app: ASGIApp, *, origins: Sequence[str]) -> None:
        # The dashboard sends operator tokens as bearer headers (ADR-010); no
        # cookies, so credentials stay disallowed.
        self._read_only = CORSMiddleware(
            app,
            allow_origins=list(origins),
            allow_methods=["GET"],
            allow_headers=["Authorization"],
            allow_credentials=False,
            max_age=_CORS_MAX_AGE_SECONDS,
        )
        self._posting = CORSMiddleware(
            app,
            allow_origins=list(origins),
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type"],
            allow_credentials=False,
            max_age=_CORS_MAX_AGE_SECONDS,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Apply the policy of the request's path."""
        if scope["type"] == "http" and accepts_browser_posts(str(scope["path"])):
            await self._posting(scope, receive, send)
        else:
            await self._read_only(scope, receive, send)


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
