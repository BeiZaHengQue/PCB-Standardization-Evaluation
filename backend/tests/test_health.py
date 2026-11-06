from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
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
        "/api/v1/kits/{kit_id}/images/{image_id}",
        "/api/v1/kits/{kit_id}/images/trash",
        "/api/v1/kits/{kit_id}/images/trash/{entry_id}",
        "/api/v1/kits/{kit_id}/images/trash/{entry_id}/restore",
        "/api/v1/kits/{kit_id}/images/trash/{entry_id}/thumbnail",
        "/api/v1/kits/{kit_id}/publish",
        "/api/v1/kits/{kit_id}/unpublish",
        "/api/v1/kits/{kit_id}/standard-image",
        "/api/v1/files/{file_id}",
        "/api/v1/camera/devices",
        "/api/v1/camera/sessions",
        "/api/v1/camera/sessions/{session_id}",
        "/api/v1/camera/sessions/{session_id}/captures",
        "/api/v1/camera/sessions/{session_id}/captures/{capture_id}",
        "/api/v1/camera/sessions/{session_id}/preview",
        "/api/v1/jobs",
        "/api/v1/jobs/{job_id}",
        "/api/v1/jobs/{job_id}/cancel",
        "/api/v1/kits/{kit_id}/stitching-jobs",
        "/api/v1/stitching-jobs/{job_id}",
        "/api/v1/kits/{kit_id}/standard-image/from-stitch",
        "/api/v1/kits/{kit_id}/processing-jobs",
        "/api/v1/processing-jobs/{job_id}",
        "/api/v1/kits/{kit_id}/standard-template",
        "/api/v1/kits/{kit_id}/detection-jobs",
        "/api/v1/kits/{kit_id}/detection-jobs/from-inbox",
        "/api/v1/detection-jobs/{job_id}",
        "/api/v1/detection-jobs/{job_id}/report",
        "/api/v1/kits/{kit_id}/detection-records",
        "/api/v1/kits/{kit_id}/detection-records/{record_id}",
        "/api/v1/kits/{kit_id}/detection-records/bulk-delete",
        "/api/v1/kits/{kit_id}/detection-records/trash",
        "/api/v1/kits/{kit_id}/detection-records/trash/{record_id}",
        "/api/v1/kits/{kit_id}/detection-records/trash/{record_id}/restore",
        "/api/v1/kits/{kit_id}/annotations",
        "/api/v1/kits/{kit_id}/annotations/auto",
        "/api/v1/kits/{kit_id}/annotations/bulk-review",
        "/api/v1/kits/{kit_id}/annotations/{annotation_id}",
        "/api/v1/kits/{kit_id}/model-result",
        "/api/v1/inbox/images",
        "/api/v1/inbox/images/{file_id}",
        "/api/v1/inbox/images/{file_id}/thumbnail",
        "/api/v1/kits/{kit_id}/inbox-images",
        "/api/v1/kits/{kit_id}/capture-sessions",
        "/api/v1/capture-sessions/{token}",
        "/api/v1/capture/{token}",
        "/api/v1/capture/{token}/images",
        "/api/v1/capture/{token}/qr.png",
    }


def test_importing_main_does_not_touch_runtime_directories(tmp_path) -> None:
    # 模块级 app 必须惰性创建；仅导入不能被测试收集触发数据/日志目录初始化。
    env = os.environ.copy()
    env["PCB_DATA_DIR"] = str(tmp_path / "data")
    env["PCB_LOGS_DIR"] = str(tmp_path / "logs")
    project_root = Path(__file__).resolve().parents[2]

    result = subprocess.run(
        [sys.executable, "-c", "import backend.main"],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "data").exists()
    assert not (tmp_path / "logs").exists()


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


def test_frontend_mount_serves_index_without_shadowing_api(tmp_path) -> None:
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "index.html").write_text("<h1>mvp</h1>", encoding="utf-8")
    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        frontend_dir=frontend,
    )

    with TestClient(create_app(settings)) as client:
        page = client.get("/")
        health = client.get("/api/v1/health")

    assert page.status_code == 200
    assert "mvp" in page.text
    # 静态挂载在根路径，API 路由必须先匹配，不能被静态目录吃掉。
    assert health.status_code == 200
    assert health.json()["data"]["status"] == "ok"


def test_frontend_mount_skipped_when_dir_missing(tmp_path) -> None:
    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        frontend_dir=tmp_path / "missing",
    )

    with TestClient(create_app(settings)) as client:
        response = client.get("/")

    assert response.status_code == 404
