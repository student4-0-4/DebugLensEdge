"""Contract tests for GET /api/v1/health/live."""

import importlib.metadata

from fastapi.testclient import TestClient

import debuglens_api

LIVENESS_PATH = "/api/v1/health/live"


def test_liveness_returns_the_documented_payload(client: TestClient) -> None:
    response = client.get(LIVENESS_PATH)

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "debuglens-api",
        "version": debuglens_api.__version__,
    }


def test_liveness_responds_with_json(client: TestClient) -> None:
    response = client.get(LIVENESS_PATH)

    assert response.headers["content-type"].startswith("application/json")


def test_liveness_responses_are_not_cacheable(client: TestClient) -> None:
    response = client.get(LIVENESS_PATH)

    assert response.headers["cache-control"] == "no-store"


def test_liveness_rejects_unsupported_methods(client: TestClient) -> None:
    response = client.post(LIVENESS_PATH)

    assert response.status_code == 405


def test_unknown_routes_return_404(client: TestClient) -> None:
    assert client.get("/api/v1/health/unknown").status_code == 404
    assert client.get("/").status_code == 404


def test_server_header_is_not_set_by_the_application(client: TestClient) -> None:
    response = client.get(LIVENESS_PATH)

    assert "server" not in response.headers


def test_reported_version_matches_distribution_metadata() -> None:
    assert debuglens_api.__version__ == importlib.metadata.version("debuglens-api")
