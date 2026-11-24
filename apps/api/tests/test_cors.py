"""CORS policy: only explicitly approved origins, never wildcards or credentials."""

import pytest
from fastapi.testclient import TestClient

from debuglens_api.app import create_app
from debuglens_api.config import DEVELOPMENT_CORS_ALLOWED_ORIGINS, Settings

LIVENESS_PATH = "/api/v1/health/live"
UNAPPROVED_ORIGIN = "http://attacker.example"


@pytest.mark.parametrize("origin", DEVELOPMENT_CORS_ALLOWED_ORIGINS)
def test_development_allows_the_vite_dev_server(client: TestClient, origin: str) -> None:
    response = client.get(LIVENESS_PATH, headers={"Origin": origin})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "access-control-allow-credentials" not in response.headers


def test_unapproved_origins_receive_no_cors_headers(client: TestClient) -> None:
    response = client.get(LIVENESS_PATH, headers={"Origin": UNAPPROVED_ORIGIN})

    assert "access-control-allow-origin" not in response.headers


def test_preflight_from_an_approved_origin_is_accepted(client: TestClient) -> None:
    origin = DEVELOPMENT_CORS_ALLOWED_ORIGINS[0]
    response = client.options(
        LIVENESS_PATH,
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "GET" in response.headers["access-control-allow-methods"]


def test_preflight_from_an_unapproved_origin_is_rejected(client: TestClient) -> None:
    response = client.options(
        LIVENESS_PATH,
        headers={"Origin": UNAPPROVED_ORIGIN, "Access-Control-Request-Method": "GET"},
    )

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_preflight_for_unsupported_methods_is_rejected(client: TestClient) -> None:
    response = client.options(
        LIVENESS_PATH,
        headers={
            "Origin": DEVELOPMENT_CORS_ALLOWED_ORIGINS[0],
            "Access-Control-Request-Method": "DELETE",
        },
    )

    assert response.status_code == 400


def test_production_disables_cors_unless_configured() -> None:
    with TestClient(create_app(Settings(environment="production"))) as client:
        response = client.get(
            LIVENESS_PATH, headers={"Origin": DEVELOPMENT_CORS_ALLOWED_ORIGINS[0]}
        )

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


def test_explicit_origins_replace_the_development_defaults() -> None:
    approved = "https://dashboard.example"
    settings = Settings(cors_allowed_origins=(approved,))

    with TestClient(create_app(settings)) as client:
        approved_response = client.get(LIVENESS_PATH, headers={"Origin": approved})
        default_response = client.get(
            LIVENESS_PATH, headers={"Origin": DEVELOPMENT_CORS_ALLOWED_ORIGINS[0]}
        )

    assert approved_response.headers["access-control-allow-origin"] == approved
    assert "access-control-allow-origin" not in default_response.headers
