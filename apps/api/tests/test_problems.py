"""Every error is answered with RFC 9457 problem details."""

from http import HTTPStatus

from fastapi.testclient import TestClient

from debuglens_api.app import create_app
from debuglens_api.config import Settings
from debuglens_api.problems import PROBLEM_MEDIA_TYPE


def test_unknown_routes_return_problem_details(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    assert response.json() == {"type": "about:blank", "title": "Not Found", "status": 404}


def test_unsupported_methods_keep_the_allow_header(client: TestClient) -> None:
    response = client.delete("/api/v1/health/live")

    assert response.status_code == 405
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    assert response.headers["allow"] == "GET"
    assert response.json()["title"] == HTTPStatus(405).phrase


def test_unexpected_errors_reveal_nothing_internal() -> None:
    app = create_app(Settings())

    async def fail() -> None:
        raise RuntimeError("internal detail: /etc/secret.conf")

    app.add_api_route("/fail", fail)

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/fail")

    assert response.status_code == 500
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    assert response.json() == {
        "type": "about:blank",
        "title": "Internal Server Error",
        "status": 500,
    }


def test_invalid_requests_list_errors_without_echoing_input() -> None:
    app = create_app(Settings())

    async def count(limit: int) -> dict[str, int]:
        return {"limit": limit}

    app.add_api_route("/count", count)

    with TestClient(app) as client:
        response = client.get("/count", params={"limit": "canary-value"})

    assert response.status_code == 422
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    body = response.json()
    assert body["status"] == 422
    assert [error["path"] for error in body["errors"]] == ["/query/limit"]
    assert "canary-value" not in response.text
