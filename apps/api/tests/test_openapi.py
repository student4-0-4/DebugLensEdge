"""Interactive API documentation is a development convenience only."""

from fastapi.testclient import TestClient

from debuglens_api.app import create_app
from debuglens_api.config import Settings


def test_openapi_document_is_served_in_development(client: TestClient) -> None:
    response = client.get("/api/openapi.json")

    assert response.status_code == 200
    document = response.json()
    assert document["info"]["title"] == "DebugLens Edge API"
    assert "/api/v1/health/live" in document["paths"]
    assert client.get("/api/docs").status_code == 200


def test_documentation_is_disabled_in_production_by_default() -> None:
    with TestClient(create_app(Settings(environment="production"))) as client:
        assert client.get("/api/openapi.json").status_code == 404
        assert client.get("/api/docs").status_code == 404


def test_liveness_schema_documents_the_contract(client: TestClient) -> None:
    schema = client.get("/api/openapi.json").json()["components"]["schemas"]["LivenessResponse"]

    assert schema["required"] == ["status", "service", "version"]
    assert schema["properties"]["status"]["const"] == "ok"
    assert schema["properties"]["service"]["const"] == "debuglens-api"
