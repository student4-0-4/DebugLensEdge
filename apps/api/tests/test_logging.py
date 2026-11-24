"""Structured logging: formatters, handler installation, request logging."""

import json
import logging
import sys

import pytest
from fastapi.testclient import TestClient

from debuglens_api.logging_config import (
    HANDLER_NAME,
    UVICORN_ACCESS_LOGGER,
    ConsoleFormatter,
    JsonFormatter,
    configure_logging,
)


def _record(**extra: object) -> logging.LogRecord:
    return logging.makeLogRecord(
        {
            "name": "debuglens_api.test",
            "levelno": logging.INFO,
            "levelname": "INFO",
            "msg": "hello %s",
            "args": ("world",),
            **extra,
        }
    )


def test_json_formatter_emits_one_json_object_with_context() -> None:
    output = JsonFormatter().format(_record(path="/api/v1/health/live", status_code=200))

    assert "\n" not in output
    payload = json.loads(output)
    assert payload["message"] == "hello world"
    assert payload["level"] == "INFO"
    assert payload["logger"] == "debuglens_api.test"
    assert payload["timestamp"].endswith("Z")
    assert payload["path"] == "/api/v1/health/live"
    assert payload["status_code"] == 200


def test_json_formatter_keeps_core_fields_authoritative() -> None:
    payload = json.loads(JsonFormatter().format(_record(level="spoofed", logger="spoofed")))

    assert payload["level"] == "INFO"
    assert payload["logger"] == "debuglens_api.test"


def test_json_formatter_includes_exception_details() -> None:
    try:
        raise ValueError("boom")  # noqa: TRY301
    except ValueError:
        record = _record(exc_info=sys.exc_info())

    payload = json.loads(JsonFormatter().format(record))

    assert "ValueError: boom" in payload["exception"]


def test_json_formatter_omits_uvicorn_color_duplicates() -> None:
    payload = json.loads(JsonFormatter().format(_record(color_message="\x1b[36mhello\x1b[0m")))

    assert "color_message" not in payload


def test_uvicorn_access_log_is_disabled() -> None:
    # uvicorn's access log records client addresses and full query strings.
    configure_logging(level="DEBUG", log_format="json")

    access_logger = logging.getLogger(UVICORN_ACCESS_LOGGER)
    assert access_logger.hasHandlers() is False
    assert access_logger.disabled is True


def test_console_formatter_keeps_untrusted_context_on_one_line() -> None:
    output = ConsoleFormatter().format(_record(path="/injected\nFAKE LOG LINE"))

    assert "\n" not in output
    assert "path='/injected\\nFAKE LOG LINE'" in output


def test_configure_logging_is_idempotent() -> None:
    configure_logging(level="INFO", log_format="json")
    configure_logging(level="WARNING", log_format="console")

    ours = [h for h in logging.getLogger().handlers if h.get_name() == HANDLER_NAME]
    assert len(ours) == 1
    assert isinstance(ours[0].formatter, ConsoleFormatter)
    assert ours[0].level == logging.WARNING


def test_configured_handler_writes_json_lines_to_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging(level="INFO", log_format="json")

    logging.getLogger("debuglens_api.test").info("ready", extra={"port": 8000})

    line = capsys.readouterr().out.strip().splitlines()[-1]
    assert json.loads(line)["port"] == 8000


def test_requests_are_logged_without_query_strings_or_client_addresses(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="debuglens_api.http"):
        client.get("/api/v1/health/live?token=should-not-be-logged")

    # Only the server's own records matter here; the test client (httpx2) logs
    # the full request URL on its side.
    records = [r for r in caplog.records if r.name == "debuglens_api.http"]
    assert len(records) == 1
    context = vars(records[0])
    assert context["method"] == "GET"
    assert context["path"] == "/api/v1/health/live"
    assert context["status_code"] == 200
    assert isinstance(context["duration_ms"], float)

    rendered = JsonFormatter().format(records[0])
    assert "should-not-be-logged" not in rendered
    assert "testclient" not in rendered  # the client's address
