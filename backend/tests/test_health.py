from __future__ import annotations

from uuid import UUID

from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.main import create_app
from backend.services.kit_service import KitService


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
        "/api/v1/system/capabilities",
        "/api/v1/kits",
        "/api/v1/kits/{kit_id}",
        "/api/v1/kits/{kit_id}/images",
        "/api/v1/kits/{kit_id}/standard-image",
        "/api/v1/files/{file_id}",
        "/api/v1/camera/devices",
        "/api/v1/camera/sessions",
        "/api/v1/camera/sessions/{session_id}",
        "/api/v1/camera/sessions/{session_id}/captures",
        "/api/v1/camera/sessions/{session_id}/captures/{capture_id}",
        "/api/v1/camera/sessions/{session_id}/preview",
        "/api/v1/jobs/{job_id}",
        "/api/v1/kits/{kit_id}/stitching-jobs",
        "/api/v1/stitching-jobs/{job_id}",
        "/api/v1/kits/{kit_id}/standard-image/from-stitch",
    }


def test_unexpected_error_hides_exception_details(
    settings: Settings, monkeypatch
) -> None:
    def boom(self, **kwargs):
        raise RuntimeError("C:\\secret\\path\\should-not-leak")

    monkeypatch.setattr(KitService, "list", boom)
    app = create_app(settings)

    with TestClient(app, raise_server_exceptions=False) as test_client:
        response = test_client.get("/api/v1/kits")

    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "internal_error"
    assert error["message"] == "服务器内部错误"
    assert error["request_id"]
    assert "secret" not in response.text
    assert "Traceback" not in response.text
