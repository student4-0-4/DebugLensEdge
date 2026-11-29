"""End-to-end checks against real ``debuglens-api`` processes."""

import hashlib
import http.client
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from ai_testing import FakeProviderServer, answer, anthropic_reply, ollama_reply
from postgresql_testing import PostgresqlDatabase

from debuglens import (
    DeliveryError,
    DeliveryErrorKind,
    DeliveryStatus,
    Event,
    EventSender,
    HttpTransport,
    LogPayload,
    SecurityCategory,
    SecurityOutcome,
    SecurityPayload,
    Severity,
    Source,
    TelemetryPayload,
)
from debuglens_api.storage.sqlite import SqliteStore

_STARTUP_TIMEOUT_SECONDS = 20.0


@dataclass
class ServerRun:
    """A server process started by :func:`_server`; ``output`` is set once it has stopped."""

    port: int
    output: str = ""

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def records(self) -> list[dict[str, object]]:
        records: list[dict[str, object]] = [
            json.loads(line) for line in self.output.splitlines() if line.startswith("{")
        ]
        return records


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def _wait_until_serving(process: subprocess.Popen[bytes], port: int) -> None:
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


@contextmanager
def _server(**environment: str) -> Iterator[ServerRun]:
    """Run ``python -m debuglens_api`` in the working directory with JSON logs."""
    run = ServerRun(port=_free_port())
    # Logs go to a file, not a pipe: nobody reads a pipe while the test runs,
    # and once its small buffer (4 KiB on Windows) is full, every log call
    # in the server would block.
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "debuglens_api"],
            stdout=log,
            stderr=subprocess.STDOUT,
            env={
                **os.environ,
                "DEBUGLENS_API_PORT": str(run.port),
                "DEBUGLENS_API_LOG_FORMAT": "json",
                **environment,
            },
        )
        try:
            _wait_until_serving(process, run.port)
            yield run
        finally:
            process.terminate()
            process.wait(timeout=30)
            log.seek(0)
            run.output = log.read()


def _get(port: int, path: str) -> int:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def _register(name: str, kind: str = "devices", *options: str) -> str:
    """Register a device (or operator) with the CLI, as an operator would; return the token."""
    completed = subprocess.run(
        [sys.executable, "-m", "debuglens_api", kind, "add", name, *options],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.strip()


def _get_json(port: int, path: str, token: str | None) -> tuple[int, dict[str, object]]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        headers = {} if token is None else {"Authorization": f"Bearer {token}"}
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        body: dict[str, object] = json.loads(response.read())
        return response.status, body
    finally:
        connection.close()


def _reading(device_id: str, value: float) -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id=device_id),
        payload=TelemetryPayload(metric="temperature", value=value, unit="Cel"),
    )


def test_server_serves_liveness_and_logs_without_addresses_or_query_strings() -> None:
    with _server() as server:
        status = _get(server.port, "/api/v1/health/live?token=do-not-log-this")

    assert status == 200
    records = server.records()
    request_records = [r for r in records if r["logger"] == "debuglens_api.http"]
    assert [(r["method"], r["path"], r["status_code"]) for r in request_records] == [
        ("GET", "/api/v1/health/live", 200)
    ]
    assert not [r for r in records if r["logger"] == "uvicorn.access"]
    assert "do-not-log-this" not in server.output
    assert all("color_message" not in r for r in records)


def test_devices_deliver_events_with_the_sdk_exactly_once(tmp_path: Path) -> None:
    token = _register("e2e-node")
    limited_token = _register("e2e-limited")
    readings = [_reading("e2e-node", value) for value in (20.5, 21.0, 21.5)]
    canary = Event(
        name="app.log",
        source=Source(device_id="e2e-node"),
        payload=LogPayload(message="canary-content-never-logged"),
    )

    with _server(DEBUGLENS_API_INGEST_RATE_LIMIT_PER_MINUTE="30") as server:
        transport = HttpTransport(server.url, token)
        first = transport.send(readings)
        retried = transport.send(readings)  # as after a lost response

        with EventSender(transport) as sender:
            sender.submit(canary)
            flushed = sender.flush()

        with pytest.raises(DeliveryError) as refused:
            HttpTransport(server.url, "dlt_" + "x" * 43).send(readings)

        limited_transport = HttpTransport(server.url, limited_token)
        accepted_before_limit = 0
        for _ in range(100):
            try:
                limited_transport.send([_reading("e2e-limited", 19.0)])
            except DeliveryError as error:
                limited = error
                break
            accepted_before_limit += 1
        else:
            pytest.fail("the ingestion rate limit never applied")

    assert [result.status for result in first] == [DeliveryStatus.STORED] * 3
    assert [result.status for result in retried] == [DeliveryStatus.DUPLICATE] * 3
    assert [result.event_id for result in first] == [event.event_id for event in readings]
    assert (flushed.delivered, flushed.dropped, flushed.remaining) == (1, (), 0)
    assert refused.value.kind is DeliveryErrorKind.MISCONFIGURED
    assert refused.value.status == 401
    assert limited.kind is DeliveryErrorKind.UNAVAILABLE
    assert limited.status == 429
    assert limited.retry_after is not None
    assert 1 <= limited.retry_after <= 2  # ceil(1 / 0.5 requests per second)
    assert accepted_before_limit >= 5  # the burst allowance: a sixth of 30 per minute

    # Everything acknowledged was durably stored, even though the server was
    # stopped without a chance to close the database on Windows.
    store = SqliteStore.open(tmp_path / "data" / "debuglens.sqlite3")
    try:
        assert store.count_events("e2e-node") == 4
        assert store.count_events("e2e-limited") == accepted_before_limit
    finally:
        store.close()

    records = server.records()
    ingested = [
        (r["stored"], r["duplicate"])
        for r in records
        if r["message"] == "events ingested" and r["device_id"] == "e2e-node"
    ]
    assert ingested == [(3, 0), (0, 3), (1, 0)]
    messages = {r["message"] for r in records}
    assert "ingestion refused: invalid or revoked device token" in messages
    assert "ingestion refused: rate limit exceeded" in messages
    assert token not in server.output
    assert limited_token not in server.output
    assert "canary-content-never-logged" not in server.output


EXAMPLE_SEND = Path(__file__).resolve().parents[3] / "examples" / "sdk" / "send_events.py"


def test_events_wait_in_a_buffer_file_until_the_api_is_back(tmp_path: Path) -> None:
    token = _register("greenhouse-node-07")
    environment = {
        **os.environ,
        "DEBUGLENS_TOKEN": token,
        "DEBUGLENS_BUFFER_FILE": str(tmp_path / "spool" / "events.sqlite3"),
    }
    offline = subprocess.run(
        [sys.executable, str(EXAMPLE_SEND)],
        env={**environment, "DEBUGLENS_API_URL": f"http://127.0.0.1:{_free_port()}"},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert offline.returncode == 1, offline.stderr
    assert "Delivery failed, 4 events kept in" in offline.stderr

    with _server() as server:
        online = subprocess.run(
            [sys.executable, str(EXAMPLE_SEND)],
            env={**environment, "DEBUGLENS_API_URL": server.url},
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    assert online.returncode == 0, online.stderr
    assert "4 events from an earlier run are waiting" in online.stdout
    assert "Delivered: 8, not accepted: 0" in online.stdout
    store = SqliteStore.open(tmp_path / "data" / "debuglens.sqlite3")
    try:
        assert store.count_events("greenhouse-node-07") == 8
    finally:
        store.close()
    assert token not in server.output


def test_operators_read_stored_events_over_http() -> None:
    device_token = _register("e2e-node")
    operator_token = _register("alice", "operators")
    readings = [_reading("e2e-node", value) for value in (20.5, 21.0, 21.5)]

    with _server() as server:
        HttpTransport(server.url, device_token).send(readings)
        events_status, events = _get_json(server.port, "/api/v1/events?limit=2", operator_token)
        devices_status, devices = _get_json(server.port, "/api/v1/devices", operator_token)
        refused_status, _ = _get_json(server.port, "/api/v1/events", device_token)
        ready_status, ready = _get_json(server.port, "/api/v1/health/ready", None)

    assert events_status == 200
    page = events["events"]
    assert isinstance(page, list)
    assert len(page) == 2
    assert {item["event"]["event_id"] for item in page} <= {str(e.event_id) for e in readings}
    assert events["next_cursor"] is not None
    assert devices_status == 200
    device_list = devices["devices"]
    assert isinstance(device_list, list)
    [device] = device_list
    assert (device["device_id"], device["status"], device["event_count"]) == (
        "e2e-node",
        "active",
        3,
    )
    assert refused_status == 401  # a device token cannot read stored data
    assert (ready_status, ready) == (200, {"status": "ready", "checks": {"database": "ok"}})
    assert operator_token not in server.output
    assert device_token not in server.output


def test_a_server_on_postgresql_stores_and_serves_events(
    postgresql: PostgresqlDatabase, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The CLI and the server both inherit these, as they would from a .env file.
    monkeypatch.setenv("DEBUGLENS_API_POSTGRESQL_URL", postgresql.url)
    if postgresql.password is not None:
        monkeypatch.setenv("DEBUGLENS_API_POSTGRESQL_PASSWORD", postgresql.password)
    device_token = _register("e2e-node")
    operator_token = _register("alice", "operators")
    readings = [_reading("e2e-node", value) for value in (20.5, 21.0, 21.5)]

    with _server() as server:
        transport = HttpTransport(server.url, device_token)
        first = transport.send(readings)
        retried = transport.send(readings)
        events_status, events = _get_json(server.port, "/api/v1/events?limit=10", operator_token)
        ready_status, ready = _get_json(server.port, "/api/v1/health/ready", None)

    assert [result.status for result in first] == [DeliveryStatus.STORED] * 3
    assert [result.status for result in retried] == [DeliveryStatus.DUPLICATE] * 3
    assert events_status == 200
    page = events["events"]
    assert isinstance(page, list)
    assert sorted(item["event"]["event_id"] for item in page) == sorted(
        str(event.event_id) for event in readings
    )
    assert (ready_status, ready) == (200, {"status": "ready", "checks": {"database": "ok"}})
    assert not (tmp_path / "data").exists()  # nothing went to SQLite
    [opened] = [r for r in server.records() if r["message"] == "event store opened"]
    assert (opened["backend"], opened["database"]) == ("postgresql", postgresql.url)
    for secret in (device_token, operator_token, postgresql.password):
        if secret is not None:
            assert secret not in server.output


EXAMPLE_RULES = Path(__file__).resolve().parents[3] / "examples" / "rules"


def _login_failure(device_id: str) -> Event:
    return Event(
        name="auth.login_failed",
        source=Source(device_id=device_id, component="sshd"),
        payload=SecurityPayload(
            category=SecurityCategory.AUTHENTICATION,
            action="login",
            outcome=SecurityOutcome.FAILURE,
            actor="principal:canary-actor",
        ),
        severity=Severity.WARNING,
    )


def test_a_server_with_rules_turns_events_into_findings(tmp_path: Path) -> None:
    rules = tmp_path / "rules"
    rules.mkdir()
    shutil.copy(EXAMPLE_RULES / "authentication.toml", rules)
    device_token = _register("e2e-node")
    operator_token = _register("alice", "operators")
    failures = [_login_failure("e2e-node") for _ in range(5)]

    with _server(DEBUGLENS_API_RULES_DIR=str(rules)) as server:
        HttpTransport(server.url, device_token).send(failures)
        deadline = time.monotonic() + 20
        findings: list[dict[str, object]] = []
        while time.monotonic() < deadline and not findings:
            _, body = _get_json(server.port, "/api/v1/findings", operator_token)
            page = body["findings"]
            assert isinstance(page, list)
            findings = page
            time.sleep(0.2)
        _, rule_list = _get_json(server.port, "/api/v1/rules", operator_token)

    [finding] = findings
    assert (finding["rule_id"], finding["device_id"], finding["event_count"]) == (
        "auth.repeated-failures",
        "e2e-node",
        5,
    )
    listed = rule_list["rules"]
    assert isinstance(listed, list)
    assert [(rule["rule_id"], rule["finding_count"]) for rule in listed] == [
        ("auth.repeated-failures", 1),
        ("auth.password-login-success", 0),
    ]
    records = server.records()
    [loaded] = [r for r in records if r["message"] == "detection rules loaded"]
    assert (loaded["rules"], loaded["enabled"], loaded["files"]) == (2, 1, 1)
    [created] = [r for r in records if r["message"] == "finding created"]
    assert (created["rule_id"], created["device_id"], created["event_count"]) == (
        "auth.repeated-failures",
        "e2e-node",
        5,
    )
    assert device_token not in server.output
    assert operator_token not in server.output
    assert "canary-actor" not in server.output


EXAMPLE_OTEL = Path(__file__).resolve().parents[3] / "examples" / "otel" / "send_logs.py"


def _wait_for_findings(port: int, token: str) -> list[dict[str, object]]:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        _, body = _get_json(port, "/api/v1/findings", token)
        page = body["findings"]
        assert isinstance(page, list)
        if page:
            return page
        time.sleep(0.2)
    pytest.fail("no finding appeared")


def test_a_server_stores_opentelemetry_logs_from_the_official_exporter(tmp_path: Path) -> None:
    rules = tmp_path / "rules"
    rules.mkdir()
    shutil.copy(EXAMPLE_RULES / "device-health.toml", rules)
    device_token = _register("otel-node")
    operator_token = _register("alice", "operators")

    def run_example(token: str, url: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(EXAMPLE_OTEL), "--errors", "10"],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
            env={**os.environ, "DEBUGLENS_TOKEN": token, "DEBUGLENS_API_URL": url},
        )

    with _server(DEBUGLENS_API_RULES_DIR=str(rules)) as server:
        sent = run_example(device_token, server.url)
        refused = run_example("dlt_" + "A" * 43, server.url)
        findings = _wait_for_findings(server.port, operator_token)
        _, errors = _get_json(
            server.port, "/api/v1/events?kind=log&min_severity=error&limit=1", operator_token
        )

    assert sent.returncode == 0, sent.stderr
    assert sent.stdout.strip() == f"Exported 12 log records to {server.url}."
    assert refused.returncode == 1
    assert "12 could not be delivered" in refused.stderr
    [finding] = findings
    assert (finding["rule_id"], finding["device_id"], finding["event_count"]) == (
        "health.error-burst",
        "otel-node",
        10,
    )
    events = errors["events"]
    assert isinstance(events, list)
    event = events[0]["event"]
    assert event["source"]["device_id"] == "otel-node"
    assert event["source"]["component"] == "telemetry-uplink"
    assert event["payload"]["message"] == "MQTT keep-alive failed"
    assert event["payload"]["exception"]["type"] == "TimeoutError"
    assert len(event["correlation"]["trace_id"]) == 32
    ingested = [r for r in server.records() if r["message"] == "otlp logs ingested"]
    assert sum(int(str(r["stored"])) for r in ingested) == 12
    assert device_token not in server.output
    assert operator_token not in server.output
    assert "PINGRESP" not in server.output


EXAMPLE_INCIDENT = (
    Path(__file__).resolve().parents[3] / "examples" / "sdk" / "send_overheating_incident.py"
)


def _wait_for_incident(
    port: int, token: str, *, findings: int = 2, hypotheses: int = 2
) -> dict[str, object]:
    """The first incident once it holds this many findings and hypotheses."""
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        _, body = _get_json(port, "/api/v1/incidents", token)
        page = body["incidents"]
        assert isinstance(page, list)
        if page and (page[0]["finding_count"], page[0]["hypothesis_count"]) == (
            findings,
            hypotheses,
        ):
            incident: dict[str, object] = page[0]
            return incident
        time.sleep(0.2)
    pytest.fail(f"no incident with {findings} findings and {hypotheses} hypotheses appeared")


def _simulator(*arguments: str, token: str | None = None) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    if token is not None:
        environment["DEBUGLENS_TOKEN"] = token
    return subprocess.run(
        [sys.executable, "-m", "debuglens_simulator", *arguments],
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
        env=environment,
    )


def test_simulated_devices_register_run_and_tell_their_story(tmp_path: Path) -> None:
    rules = tmp_path / "rules"
    shutil.copytree(EXAMPLE_RULES, rules)
    tokens = tmp_path / "simulator-tokens.toml"
    registered = _simulator("register", "--devices", "2", "--tokens-file", str(tokens))
    story_token = _register("gateway-01")
    operator_token = _register("alice", "operators")

    with _server(DEBUGLENS_API_RULES_DIR=str(rules)) as server:
        ran = _simulator(
            "run",
            "--devices",
            "2",
            "--ticks",
            "3",
            "--interval",
            "0.2",
            "--api-url",
            server.url,
            "--tokens-file",
            str(tokens),
        )
        told = _simulator("story", "--api-url", server.url, token=story_token)
        incident = _wait_for_incident(server.port, operator_token, findings=3, hypotheses=3)
        _, detail = _get_json(
            server.port, f"/api/v1/incidents/{incident['incident_id']}", operator_token
        )
        _, devices = _get_json(server.port, "/api/v1/devices", operator_token)

    assert registered.returncode == 0, registered.stderr
    assert "Registered 2 devices; their tokens are in" in registered.stderr
    assert ran.returncode == 0, ran.stderr
    assert ran.stderr.splitlines()[-1] == (
        "Stopped after 3 intervals: 30 events (0 warnings or worse), 30 delivered."
    )
    assert told.returncode == 0, told.stderr
    assert "66 events over the last 30 minutes; delivered 66." in told.stderr
    findings = detail["findings"]
    assert isinstance(findings, list)
    assert sorted((f["rule_id"], f["kind"], f["event_count"]) for f in findings) == [
        ("health.error-burst", "rule", 10),
        ("health.overheating", "rule", 2),
        ("health.temperature-anomaly", "anomaly", 6),
    ]
    hypotheses = detail["hypotheses"]
    assert isinstance(hypotheses, list)
    assert [h["basis"] for h in hypotheses] == ["declared", "trace", "time"]
    assert hypotheses[0]["relation"]["rule_id"] == "health.heat-causes-errors"
    assert hypotheses[1]["cause_event"]["name"] == "fan.stalled"
    listed = devices["devices"]
    assert isinstance(listed, list)
    counts = {device["device_id"]: device["event_count"] for device in listed}
    assert counts == {"gateway-01": 66, "sim-node-01": 15, "sim-node-02": 15}
    secret_tokens = [story_token, operator_token, *_tokens_in(tokens)]
    for secret in secret_tokens:
        assert secret not in server.output
        assert secret not in registered.stdout + registered.stderr
        assert secret not in ran.stdout + ran.stderr


def _tokens_in(path: Path) -> list[str]:
    document = tomllib.loads(path.read_text(encoding="utf-8"))
    tokens: dict[str, str] = document["tokens"]
    return list(tokens.values())


def _get_bytes(port: int, path: str, token: str) -> tuple[int, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request("GET", path, headers={"Authorization": f"Bearer {token}"})
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _check_capsule(data: bytes, incident_id: str) -> None:
    """The capsule holds the story, and its checksums match its files."""
    archive = zipfile.ZipFile(io.BytesIO(data))
    folder = f"debuglens-capsule-{incident_id}"
    files = {name.removeprefix(folder + "/"): archive.read(name) for name in archive.namelist()}
    for line in files.pop("SHA256SUMS").decode("ascii").splitlines():
        digest, name = line.split("  ")
        assert hashlib.sha256(files[name]).hexdigest() == digest, name
    manifest = json.loads(files["capsule.json"])
    assert manifest["contents"] == {
        "findings": 2,
        "hypotheses": 2,
        "events": 12,
        "evidence_events": 11,
        "trace_events": 1,
    }
    assert manifest["complete"] is True
    assert "fan.stalled" in files["report.html"].decode("utf-8")


def test_a_server_correlates_the_example_story_into_an_incident(tmp_path: Path) -> None:
    rules = tmp_path / "rules"
    shutil.copytree(EXAMPLE_RULES, rules)
    device_token = _register("gateway-01")
    operator_token = _register("alice", "operators", "--role", "responder")

    with _server(DEBUGLENS_API_RULES_DIR=str(rules)) as server:
        sent = subprocess.run(
            [sys.executable, str(EXAMPLE_INCIDENT)],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
            env={**os.environ, "DEBUGLENS_TOKEN": device_token, "DEBUGLENS_API_URL": server.url},
        )
        assert sent.returncode == 0, sent.stderr
        assert "Delivered: 12, not accepted: 0" in sent.stdout
        incident = _wait_for_incident(server.port, operator_token)
        _, detail = _get_json(
            server.port, f"/api/v1/incidents/{incident['incident_id']}", operator_token
        )
        capsule_status, capsule = _get_bytes(
            server.port, f"/api/v1/incidents/{incident['incident_id']}/capsule", operator_token
        )

    assert incident["titles"] == ["Device overheating", "Burst of application errors"]
    assert (incident["severity"], incident["device_ids"]) == ("error", ["gateway-01"])
    findings = detail["findings"]
    assert isinstance(findings, list)
    overheating, burst = (finding["finding_id"] for finding in findings)
    hypotheses = detail["hypotheses"]
    assert isinstance(hypotheses, list)
    declared, traced = hypotheses
    assert declared["basis"] == "declared"
    assert declared["relation"]["rule_id"] == "health.heat-causes-errors"
    assert (declared["cause_finding_id"], declared["effect_finding_ids"]) == (overheating, [burst])
    assert (traced["basis"], traced["cause_finding_id"]) == ("trace", None)
    assert traced["cause_event"]["name"] == "fan.stalled"
    assert traced["effect_finding_ids"] == [overheating, burst]
    trace_events = detail["trace_events"]
    assert isinstance(trace_events, list)
    names = [item["event"]["name"] for item in trace_events]
    assert names == ["fan.stalled", "sensor.temperature", *["storage.write_failed"] * 10]
    assert capsule_status == 200
    _check_capsule(capsule, str(incident["incident_id"]))
    records = server.records()
    [loaded] = [r for r in records if r["message"] == "detection rules loaded"]
    assert (loaded["rules"], loaded["hypothesis_rules"]) == (8, 3)
    assert [r for r in records if r["message"] == "incident created"]
    [exported] = [r for r in records if r["message"] == "capsule exported"]
    assert (exported["operator"], exported["events"], exported["complete"]) == ("alice", 12, True)
    assert device_token not in server.output
    assert operator_token not in server.output
    audit = subprocess.run(
        [sys.executable, "-m", "debuglens_api", "audit", "list", "--json"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert audit.returncode == 0, audit.stderr
    export, operator, device = (json.loads(line) for line in audit.stdout.splitlines())
    assert (export["action"], export["actor"]) == (
        "capsule.export",
        {"kind": "operator", "name": "alice"},
    )
    assert export["target"] == {"kind": "incident", "id": incident["incident_id"]}
    assert export["details"]["events"] == 12
    assert (operator["action"], operator["details"]) == ("operator.register", {"role": "responder"})
    assert (device["action"], device["actor"]["kind"]) == ("device.register", "host")
    for secret in (device_token, operator_token):
        assert secret not in audit.stdout


def _post_json(
    port: int, path: str, token: str, body: dict[str, object]
) -> tuple[int, dict[str, object]]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request(
            "POST",
            path,
            body=json.dumps(body),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        response = connection.getresponse()
        answered: dict[str, object] = json.loads(response.read())
        return response.status, answered
    finally:
        connection.close()


STORY_ANSWER = answer(
    [("A stalled fan preceded the overheating and the storage errors.", ["E1", "F1", "F2"])],
    [("H2", "The stalled fan came first in the trace.", ["E1"]), ("H1", "Heat fits.", ["F1"])],
)


@dataclass
class StoryAnalysis:
    """What an operator saw while having the example story analyzed."""

    reviewed: dict[str, Any]
    analysis: dict[str, Any]
    integrations_before: dict[str, dict[str, Any]]
    integrations_after: dict[str, dict[str, Any]]


def _integrations(port: int, token: str) -> dict[str, dict[str, Any]]:
    _, body = _get_json(port, "/api/v1/integrations", token)
    items = body["integrations"]
    assert isinstance(items, list)
    return {item["integration"]: item for item in items}


def _analyze_example_story(
    server: ServerRun, provider: FakeProviderServer, device_token: str, operator_token: str
) -> StoryAnalysis:
    """Send the example incident, review its analysis request, approve it, and wait."""
    sent = subprocess.run(
        [sys.executable, str(EXAMPLE_INCIDENT)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
        env={**os.environ, "DEBUGLENS_TOKEN": device_token, "DEBUGLENS_API_URL": server.url},
    )
    assert sent.returncode == 0, sent.stderr
    incident_id = _wait_for_incident(server.port, operator_token)["incident_id"]
    before = _integrations(server.port, operator_token)
    _, reviewed = _get_json(
        server.port, f"/api/v1/incidents/{incident_id}/analysis-request", operator_token
    )
    assert provider.requests == []  # nothing leaves before an operator approves it
    status, requested = _post_json(
        server.port,
        f"/api/v1/incidents/{incident_id}/analyses",
        operator_token,
        {"request_sha256": reviewed["sha256"]},
    )
    assert status == 202, requested
    deadline = time.monotonic() + 30
    while True:
        _, listed = _get_json(
            server.port, f"/api/v1/incidents/{incident_id}/analyses", operator_token
        )
        analyses = listed["analyses"]
        assert isinstance(analyses, list)
        if analyses[0]["status"] in {"completed", "failed"} or time.monotonic() > deadline:
            break
        time.sleep(0.2)
    return StoryAnalysis(
        reviewed=reviewed,
        analysis=analyses[0],
        integrations_before=before,
        integrations_after=_integrations(server.port, operator_token),
    )


def _check_story_analysis(story: StoryAnalysis, name: str) -> None:
    """The analysis of the example story, as STORY_ANSWER phrases it."""
    done = story.analysis
    assert done["status"] == "completed", done
    assert [statement["text"] for statement in done["summary"]] == [
        "A stalled fan preceded the overheating and the storage errors."
    ]
    assert [ranked["hypothesis"]["basis"] for ranked in done["ranking"]] == ["trace", "declared"]
    assert [event["name"] for event in done["cited_events"]] == ["fan.stalled"]
    brief = story.reviewed["brief"]
    assert [event["name"] for event in brief["events"]][:2] == ["fan.stalled", "sensor.temperature"]
    before = story.integrations_before["ai_analysis"]
    after = story.integrations_after["ai_analysis"]
    assert (before["state"], after["state"]) == ("configured", "connected")
    assert after["name"] == name
    assert after["last_activity_at"] == done["completed_at"]


def test_a_server_analyzes_the_example_story_with_a_local_model(tmp_path: Path) -> None:
    rules = tmp_path / "rules"
    shutil.copytree(EXAMPLE_RULES, rules)
    device_token = _register("gateway-01")
    operator_token = _register("alice", "operators", "--role", "responder")

    with (
        FakeProviderServer(default=ollama_reply(STORY_ANSWER)) as ollama,
        _server(
            DEBUGLENS_API_RULES_DIR=str(rules),
            DEBUGLENS_API_AI_PROVIDER="ollama",
            DEBUGLENS_API_AI_MODEL="llama3.2",
            DEBUGLENS_API_AI_OLLAMA_URL=ollama.url,
        ) as server,
    ):
        story = _analyze_example_story(server, ollama, device_token, operator_token)

    [received] = ollama.requests
    assert received.body == json.dumps(
        story.reviewed["body"], ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    _check_story_analysis(story, "AI analysis (ollama, llama3.2)")
    messages = [r["message"] for r in server.records()]
    assert "AI analysis enabled" in messages
    assert "AI analysis requested" in messages
    assert "AI analysis completed" in messages
    assert "stalled fan came first" not in server.output
    assert operator_token not in server.output


# A made-up key in Anthropic's format, as in test_ai_providers.py: it reaches the
# fake server on this machine only, never Anthropic.
FAKE_ANTHROPIC_KEY = "sk-ant-test-0123456789"


def test_a_server_analyzes_the_example_story_with_claude_through_the_sdk(
    tmp_path: Path,
) -> None:
    rules = tmp_path / "rules"
    shutil.copytree(EXAMPLE_RULES, rules)
    device_token = _register("gateway-01")
    operator_token = _register("alice", "operators", "--role", "responder")

    with (
        FakeProviderServer(default=anthropic_reply(STORY_ANSWER)) as claude,
        _server(
            DEBUGLENS_API_RULES_DIR=str(rules),
            DEBUGLENS_API_AI_PROVIDER="anthropic",
            DEBUGLENS_API_AI_ANTHROPIC_URL=claude.url,
            DEBUGLENS_API_AI_ANTHROPIC_API_KEY=FAKE_ANTHROPIC_KEY,
        ) as server,
    ):
        story = _analyze_example_story(server, claude, device_token, operator_token)

    [received] = claude.requests
    assert received.path.startswith("/v1/messages")
    assert received.headers["authorization"] == f"Bearer {FAKE_ANTHROPIC_KEY}"
    assert received.json() == story.reviewed["body"]
    assert story.reviewed["body"]["model"] == "claude-opus-5-5"
    done = story.analysis
    assert (done["provider"], done["location"], done["model"], done["answered_by"]) == (
        "anthropic",
        "remote",
        "claude-opus-5-5",
        "claude-opus-5-5",
    )
    _check_story_analysis(story, "AI analysis (anthropic, claude-opus-5-5)")
    assert "AI analysis completed" in [r["message"] for r in server.records()]
    for secret in (FAKE_ANTHROPIC_KEY, operator_token, device_token, "stalled fan came first"):
        assert secret not in server.output
