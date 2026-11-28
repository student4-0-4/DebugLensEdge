"""Structured logging for the API service.

Records are written to standard output, one record per line, either as JSON
objects (``json``, the default, for log pipelines) or as readable text with
``key=value`` context (``console``, for local development). Structured context
is attached with the standard ``extra=`` mechanism::

    logger.info("request completed", extra={"status_code": 200})
"""

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Final, TextIO

from debuglens_api.config import LogFormat, LogLevel

HANDLER_NAME: Final = "debuglens-api"
"""Name of the handler installed by :func:`configure_logging`."""

UVICORN_ACCESS_LOGGER: Final = "uvicorn.access"
"""uvicorn's access log: always disabled, see :func:`configure_logging`."""

_UVICORN_SERVER_LOGGERS: Final = ("uvicorn", "uvicorn.error")

HTTP_CLIENT_LOGGERS: Final = ("anthropic", "httpx2", "httpcore2")
"""Loggers of the Anthropic SDK and its HTTP client: capped, see :func:`quiet_http_clients`."""

# Attributes present on every LogRecord; anything else arrived through ``extra=``.
_STANDARD_RECORD_ATTRIBUTES: Final = frozenset(vars(logging.makeLogRecord({}))) | {
    "asctime",
    "message",
    "color_message",  # uvicorn's ANSI-colored duplicate of the message
}


def _utc_timestamp(record: logging.LogRecord) -> str:
    created = datetime.fromtimestamp(record.created, tz=UTC)
    return created.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _context(record: logging.LogRecord) -> dict[str, object]:
    return {
        key: value
        for key, value in vars(record).items()
        if key not in _STANDARD_RECORD_ATTRIBUTES and not key.startswith("_")
    }


class JsonFormatter(logging.Formatter):
    """Render each record as a single-line JSON object."""

    def format(self, record: logging.LogRecord) -> str:
        """Serialize ``record`` and its ``extra`` context to JSON."""
        payload: dict[str, object] = {
            **_context(record),
            "timestamp": _utc_timestamp(record),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        if record.stack_info:
            payload["stack"] = self.formatStack(record.stack_info)
        return json.dumps(payload, default=str)


class ConsoleFormatter(logging.Formatter):
    """Render records as readable single lines for local development."""

    def format(self, record: logging.LogRecord) -> str:
        """Render ``record`` as text; context values use ``repr`` to stay on one line."""
        line = (
            f"{_utc_timestamp(record)} {record.levelname:<8} {record.name}: {record.getMessage()}"
        )
        context = _context(record)
        if context:
            line += " " + " ".join(f"{key}={value!r}" for key, value in context.items())
        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        if record.stack_info:
            line += "\n" + self.formatStack(record.stack_info)
        return line


class _StdoutHandler(logging.StreamHandler[TextIO]):
    """Stream handler that always writes to the *current* ``sys.stdout``.

    Resolving the stream at emit time keeps logging working when ``sys.stdout``
    is replaced after configuration (for example by test runners). The standard
    library's last-resort handler uses the same technique for ``sys.stderr``.
    """

    def __init__(self) -> None:
        super().__init__(sys.stdout)

    @property
    def stream(self) -> TextIO:
        return sys.stdout

    @stream.setter
    def stream(self, value: TextIO) -> None:
        """Ignore assignments; the target is always the current ``sys.stdout``."""


def configure_logging(*, level: LogLevel, log_format: LogFormat) -> None:
    """Install the service log handler on the root logger.

    Safe to call repeatedly: a handler installed by an earlier call is replaced,
    and handlers installed by other code (such as test runners) are kept.
    """
    root = logging.getLogger()
    for existing in list(root.handlers):
        if existing.get_name() == HANDLER_NAME:
            root.removeHandler(existing)

    handler = _StdoutHandler()
    handler.set_name(HANDLER_NAME)
    handler.setLevel(level)
    handler.setFormatter(JsonFormatter() if log_format == "json" else ConsoleFormatter())
    root.addHandler(handler)
    root.setLevel(level)

    # Route uvicorn's server lifecycle messages through the same handler and
    # format, regardless of how uvicorn itself was launched.
    for name in _UVICORN_SERVER_LOGGERS:
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True

    # uvicorn's access log records client addresses and full query strings,
    # which may carry tokens. It is disabled unconditionally (data
    # minimization); RequestLoggingMiddleware logs requests instead. uvicorn
    # only writes access records when this logger reaches a handler.
    access_logger = logging.getLogger(UVICORN_ACCESS_LOGGER)
    access_logger.handlers.clear()
    access_logger.propagate = False
    access_logger.disabled = True
    quiet_http_clients()


def quiet_http_clients() -> None:
    """Keep the Anthropic SDK and its HTTP client from logging below warnings.

    At debug level they log request options, which hold the request body (the
    incident brief), and at info level the requests they send. DebugLens logs
    its own records of AI analyses instead (ADR-015). The SDK raises its levels
    when ``ANTHROPIC_LOG`` is set as it is imported, so the AI provider calls
    this again after importing it.
    """
    for name in HTTP_CLIENT_LOGGERS:
        client_logger = logging.getLogger(name)
        if client_logger.getEffectiveLevel() < logging.WARNING:
            client_logger.setLevel(logging.WARNING)
