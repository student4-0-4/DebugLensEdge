"""CORS policy: only explicitly approved origins, never wildcards or credentials."""

import pytest
from fastapi.testclient import TestClient

from debuglens_api.app import create_app
from debuglens_api.config import DEVELOPMENT_CORS_ALLOWED_ORIGINS, Settings
from debuglens_api.middleware import accepts_browser_posts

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


ANALYSES_PATH = "/api/v1/incidents/0193f0c2-8e21-7f40-a1b2-c3d4e5f6a7b8/analyses"


def test_browsers_may_post_only_to_request_ai_analyses(client: TestClient) -> None:
    origin = DEVELOPMENT_CORS_ALLOWED_ORIGINS[0]
    preflight = {
        "Origin": origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization,content-type",
    }

    allowed = client.options(ANALYSES_PATH, headers=preflight)
    elsewhere = client.options(
        "/api/v1/incidents/0193f0c2-8e21-7f40-a1b2-c3d4e5f6a7b8", headers=preflight
    )

    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == origin
    assert "POST" in allowed.headers["access-control-allow-methods"]
    assert "content-type" in allowed.headers["access-control-allow-headers"].lower()
    assert "access-control-allow-credentials" not in allowed.headers
    assert elsewhere.status_code == 400
    assert "POST" not in elsewhere.headers.get("access-control-allow-methods", "")


def test_unapproved_origins_may_not_request_ai_analyses(client: TestClient) -> None:
    response = client.options(
        ANALYSES_PATH,
        headers={"Origin": UNAPPROVED_ORIGIN, "Access-Control-Request-Method": "POST"},
    )

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize(
    ("path", "accepted"),
    [
        (ANALYSES_PATH, True),
        ("/api/v1/incidents/x/analyses", True),
        ("/api/v1/incidents//analyses", False),
        ("/api/v1/incidents/a/b/analyses", False),
        ("/api/v1/incidents/x/analyses/y", False),
        ("/api/v1/events", False),
        ("/api/v1/events/validate", False),
        ("/api/v1/incidents/x/capsule", False),
    ],
)
def test_only_the_analysis_request_path_accepts_browser_posts(path: str, accepted: bool) -> None:
    assert accepts_browser_posts(path) is accepted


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
