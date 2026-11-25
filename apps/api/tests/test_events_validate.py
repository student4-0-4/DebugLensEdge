"""POST /api/v1/events/validate: the API checks events with the SDK's model."""

import importlib.metadata
import json
import logging
from collections.abc import Iterator
from http import HTTPStatus
from typing import Any

import pytest
from fastapi.testclient import TestClient

from debuglens import MAX_EVENT_BYTES, Event, Source, TelemetryPayload
from debuglens_api.logging_config import JsonFormatter
from debuglens_api.problems import PROBLEM_MEDIA_TYPE

VALIDATE_PATH = "/api/v1/events/validate"
JSON_HEADERS = {"Content-Type": "application/json"}


def make_event(**attributes: str) -> Event:
    return Event(
        name="sensor.temperature",
        source=Source(device_id="greenhouse-node-07"),
        payload=TelemetryPayload(metric="temperature", value=21.7, unit="Cel"),
        attributes=attributes,
    )


def post(client: TestClient, content: bytes | str, **headers: str) -> Any:
    return client.post(VALIDATE_PATH, content=content, headers={**JSON_HEADERS, **headers})


def test_the_api_depends_on_the_sdk() -> None:
    requirements = importlib.metadata.requires("debuglens-api") or []

    assert any(requirement.startswith("debuglens>=") for requirement in requirements)


def test_a_valid_event_is_confirmed(client: TestClient) -> None:
    event = make_event(zone="north")

    response = post(client, event.to_json())

    assert response.status_code == 200
    assert response.json() == {
        "valid": True,
        "schema_version": "1.0",
        "event_id": str(event.event_id),
        "kind": "telemetry",
        "issues": [],
    }


def test_every_issue_of_an_invalid_event_is_reported(client: TestClient) -> None:
    document = make_event().to_dict()
    document["name"] = "Sensor Temperature"
    source = document["source"]
    assert isinstance(source, dict)
    del source["device_id"]

    response = post(client, json.dumps(document))

    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is False
    assert body["event_id"] is None
    assert body["kind"] is None
    assert {issue["path"] for issue in body["issues"]} == {"/name", "/source/device_id"}


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"{not json", "is not valid JSON"),
        (b"[]", "an event must be a JSON object"),
        (b'{"a": 1, "a": 2}', "duplicate member names"),
        (b"", "is not valid JSON"),
    ],
)
def test_malformed_documents_are_reported_as_invalid(
    client: TestClient, content: bytes, message: str
) -> None:
    response = post(client, content)

    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is False
    assert body["issues"][0]["path"] == ""
    assert message in body["issues"][0]["message"]


def test_media_type_parameters_are_accepted(client: TestClient) -> None:
    response = client.post(
        VALIDATE_PATH,
        content=make_event().to_json(),
        headers={"Content-Type": "application/json; charset=utf-8"},
    )

    assert response.json()["valid"] is True


def test_bodies_over_the_size_limit_are_refused(client: TestClient) -> None:
    response = post(client, b" " * (MAX_EVENT_BYTES + 1))

    assert response.status_code == 413
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    assert response.json() == {
        "type": "about:blank",
        "title": HTTPStatus(413).phrase,
        "status": 413,
        "detail": f"An event must not exceed {MAX_EVENT_BYTES} bytes.",
    }


def test_streamed_bodies_are_limited_while_reading(client: TestClient) -> None:
    def chunks() -> Iterator[bytes]:
        for _ in range(MAX_EVENT_BYTES // 1024 + 2):
            yield b" " * 1024

    response = client.post(VALIDATE_PATH, content=chunks(), headers=JSON_HEADERS)

    assert response.status_code == 413


@pytest.mark.parametrize("content_type", ["text/plain", "application/x-www-form-urlencoded", ""])
def test_non_json_bodies_are_refused(client: TestClient, content_type: str) -> None:
    response = client.post(
        VALIDATE_PATH, content=make_event().to_json(), headers={"Content-Type": content_type}
    )

    assert response.status_code == 415
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE


def test_only_post_is_allowed(client: TestClient) -> None:
    response = client.get(VALIDATE_PATH)

    assert response.status_code == 405
    assert response.headers["allow"] == "POST"


def test_event_content_is_never_logged(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        post(client, make_event(note="canary-content-value").to_json())

    server_records = [r for r in caplog.records if r.name.startswith("debuglens_api")]
    rendered = "\n".join(JsonFormatter().format(record) for record in server_records)
    assert "canary-content-value" not in rendered
    validated = [r for r in server_records if r.getMessage() == "event validated"]
    assert len(validated) == 1
    assert vars(validated[0])["valid"] is True
    assert vars(validated[0])["issue_count"] == 0


def test_the_endpoint_is_documented(client: TestClient) -> None:
    operation = client.get("/api/openapi.json").json()["paths"][VALIDATE_PATH]["post"]

    assert operation["requestBody"]["required"] is True
    assert {"200", "413", "415"} <= set(operation["responses"])
