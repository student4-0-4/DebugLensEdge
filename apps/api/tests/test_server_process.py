"""End-to-end checks against a real ``debuglens-api`` server process."""

import http.client
import json
import os
import socket
import subprocess
import sys
import time

import pytest

_STARTUP_TIMEOUT_SECONDS = 20.0


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def _wait_until_serving(process: subprocess.Popen[str], port: int) -> None:
    deadline = time.monotonic() + _STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            pytest.fail(f"the server exited early with code {process.returncode}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.1)
    pytest.fail(f"the server did not start listening within {_STARTUP_TIMEOUT_SECONDS} s")


def _get(port: int, path: str) -> int:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def test_server_serves_liveness_and_logs_without_addresses_or_query_strings() -> None:
    port = _free_port()
    environment = {
        **os.environ,
        "DEBUGLENS_API_PORT": str(port),
        "DEBUGLENS_API_LOG_FORMAT": "json",
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "debuglens_api"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=environment,
        text=True,
    )
    try:
        _wait_until_serving(process, port)
        status = _get(port, "/api/v1/health/live?token=do-not-log-this")
    finally:
        process.terminate()
        output, _ = process.communicate(timeout=30)

    assert status == 200
    records = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    request_records = [r for r in records if r["logger"] == "debuglens_api.http"]
    assert [(r["method"], r["path"], r["status_code"]) for r in request_records] == [
        ("GET", "/api/v1/health/live", 200)
    ]
    assert not [r for r in records if r["logger"] == "uvicorn.access"]
    assert "do-not-log-this" not in output
    assert all("color_message" not in r for r in records)
