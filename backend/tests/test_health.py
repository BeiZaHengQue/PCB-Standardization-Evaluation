from __future__ import annotations

from uuid import UUID

from fastapi.testclient import TestClient


def test_health_envelope_and_request_id(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()
    assert body["data"] == {"status": "ok", "app_version": "0.1.0"}
    UUID(body["request_id"])
    assert response.headers["x-request-id"] == body["request_id"]


def test_request_ids_are_unique(client: TestClient) -> None:
    first = client.get("/api/v1/health").json()["request_id"]
    second = client.get("/api/v1/health").json()["request_id"]
    assert first != second


def test_unknown_route_uses_error_contract(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "not_found"
    assert error["request_id"] == response.headers["x-request-id"]


def test_cors_allows_local_development_origin(client: TestClient) -> None:
    response = client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_openapi_only_lists_implemented_endpoints(client: TestClient) -> None:
    paths = set(client.get("/openapi.json").json()["paths"])

    assert paths == {
        "/api/v1/health",
        "/api/v1/kits",
        "/api/v1/kits/{kit_id}",
        "/api/v1/kits/{kit_id}/images",
        "/api/v1/kits/{kit_id}/standard-image",
        "/api/v1/files/{file_id}",
    }
