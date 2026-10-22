from __future__ import annotations

import time
from collections.abc import Iterator
from uuid import uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.main import create_app
from backend.tests.helpers import (
    encode_image,
    make_board_scene,
    upload_standard_image,
)


@pytest.fixture()
def detection_client(tmp_path) -> Iterator[TestClient]:
    # 检测用合成板面约 1100x900，需要比默认测试夹具更宽松的上传限制。
    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        max_upload_bytes=5_000_000,
        max_image_pixels=2_000_000,
    )
    with TestClient(create_app(settings)) as client:
        yield client


def create_kit(client: TestClient, name: str = "检测测试套件") -> dict:
    response = client.post("/api/v1/kits", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["data"]


def upload_scene(
    client: TestClient,
    kit_id: str,
    scene: np.ndarray,
    filename: str,
) -> dict:
    return upload_standard_image(
        client,
        kit_id,
        data=encode_image(scene),
        filename=filename,
        auto_annotate=False,
    )


def submit_detection_job(client: TestClient, kit_id: str, image_id: str) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/detection-jobs",
        json={"image_id": image_id},
    )
    assert response.status_code == 202, response.text
    return response.json()["data"]


def wait_for_detection_job(
    client: TestClient, job_id: str, timeout: float = 30.0
) -> dict:
    deadline = time.monotonic() + timeout
    last: dict | None = None
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/detection-jobs/{job_id}")
        assert response.status_code == 200, response.text
        last = response.json()["data"]
        if last["status"] in ("succeeded", "failed", "cancelled"):
            return last
        time.sleep(0.05)
    raise AssertionError(f"等待检测任务超时: {last}")


def test_detection_job_normalizes_and_reuses_standard_cache(
    detection_client: TestClient,
) -> None:
    client = detection_client
    kit = create_kit(client)
    moving = upload_scene(
        client,
        kit["id"],
        make_board_scene(angle=9.0, offset=(90, -40))[0],
        "moving.png",
    )
    standard = upload_scene(
        client,
        kit["id"],
        make_board_scene(offset=(-188, 0))[0],
        "standard.png",
    )

    created = submit_detection_job(client, kit["id"], moving["image"]["id"])
    job = wait_for_detection_job(client, created["job_id"])

    assert job["type"] == "detection"
    assert job["status"] == "succeeded", job
    assert job["progress"] == 1.0
    assert job["error"] is None
    result = job["result"]
    assert result["image_id"] == moving["image"]["id"]
    assert result["standard_image_id"] == standard["image"]["id"]
    assert result["reference_cache_hit"] is False
    assert result["width"] > 600
    assert result["height"] > 400
    assert result["quality"]["passed"] is True
    warnings = result["quality"]["warnings"]
    assert [warning["stage"] for warning in warnings] == ["reference_board"]
    assert [warning["code"] for warning in warnings] == ["board_touches_edge"]
    assert result["quality"]["alignment"]["passed"] is True
    assert result["quality"]["alignment"]["overlap_ratio"] > 0.9

    aligned = client.get(result["aligned_image_url"])
    assert aligned.status_code == 200
    assert aligned.headers["content-type"] == "image/jpeg"
    assert len(aligned.content) > 10_000
    overlay = client.get(result["overlay_image_url"])
    assert overlay.status_code == 200
    assert overlay.headers["content-type"] == "image/jpeg"

    # 归一化派生图只供本次结果使用，不进入套件图片列表。
    listing = client.get(f"/api/v1/kits/{kit['id']}/images").json()["data"]
    assert {image["id"] for image in listing} == {
        moving["image"]["id"],
        standard["image"]["id"],
    }

    # 同一标准图的第二张待测图应直接复用缓存的板面与特征。
    second = wait_for_detection_job(
        client, submit_detection_job(client, kit["id"], moving["image"]["id"])["job_id"]
    )
    assert second["status"] == "succeeded", second
    assert second["result"]["reference_cache_hit"] is True

    # 更换标准图后缓存键变化，必须重新准备。
    replacement = upload_scene(
        client,
        kit["id"],
        make_board_scene(offset=(10, 5))[0],
        "standard-v2.png",
    )
    third = wait_for_detection_job(
        client, submit_detection_job(client, kit["id"], moving["image"]["id"])["job_id"]
    )
    assert third["status"] == "succeeded", third
    assert third["result"]["reference_cache_hit"] is False
    assert third["result"]["standard_image_id"] == replacement["image"]["id"]

    generic = client.get(f"/api/v1/jobs/{created['job_id']}")
    assert generic.status_code == 200
    assert generic.json()["data"]["type"] == "detection"


def test_detection_requests_are_validated(detection_client: TestClient) -> None:
    client = detection_client
    kit = create_kit(client)
    image_id = str(uuid4())

    not_ready = client.post(
        f"/api/v1/kits/{kit['id']}/detection-jobs", json={"image_id": image_id}
    )
    assert not_ready.status_code == 409
    assert not_ready.json()["error"]["code"] == "kit_not_ready"

    upload_scene(client, kit["id"], make_board_scene()[0], "standard.png")

    missing = client.post(
        f"/api/v1/kits/{kit['id']}/detection-jobs", json={"image_id": image_id}
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "file_not_found"

    malformed = client.post(
        f"/api/v1/kits/{kit['id']}/detection-jobs", json={"image_id": "not-a-uuid"}
    )
    assert malformed.status_code == 422
    assert malformed.json()["error"]["code"] == "validation_error"

    extra_field = client.post(
        f"/api/v1/kits/{kit['id']}/detection-jobs",
        json={"image_id": image_id, "unexpected": True},
    )
    assert extra_field.status_code == 422
    assert extra_field.json()["error"]["code"] == "validation_error"

    unknown_kit = client.post(
        f"/api/v1/kits/{uuid4()}/detection-jobs", json={"image_id": image_id}
    )
    assert unknown_kit.status_code == 404
    assert unknown_kit.json()["error"]["code"] == "kit_not_found"

    unknown_job = client.get(f"/api/v1/detection-jobs/{uuid4()}")
    assert unknown_job.status_code == 404
    assert unknown_job.json()["error"]["code"] == "job_not_found"

    malformed_job = client.get("/api/v1/detection-jobs/not-a-uuid")
    assert malformed_job.status_code == 422
    assert malformed_job.json()["error"]["code"] == "validation_error"


def test_detection_reports_moving_board_failure(detection_client: TestClient) -> None:
    client = detection_client
    kit = create_kit(client)
    blank = np.full((600, 800, 3), (20, 20, 20), dtype=np.uint8)
    moving = upload_scene(client, kit["id"], blank, "blank.png")
    upload_scene(client, kit["id"], make_board_scene()[0], "standard.png")

    job = wait_for_detection_job(
        client, submit_detection_job(client, kit["id"], moving["image"]["id"])["job_id"]
    )

    assert job["status"] == "failed"
    assert job["progress"] == 1.0
    assert job["result"] is None
    error = job["error"]
    assert error["code"] == "normalize_moving_board_failed"
    assert error["details"]["reason"] == "moving_board"
    assert error["details"]["cause_code"]
    quality = error["details"]["quality"]
    assert quality["passed"] is False
    assert quality["stage"] == "moving_board"
    assert quality["reference_board"]["passed"] is True
    assert quality["moving_board"]["passed"] is False


def test_detection_reports_reference_board_failure(
    detection_client: TestClient,
) -> None:
    client = detection_client
    kit = create_kit(client)
    moving = upload_scene(
        client, kit["id"], make_board_scene(angle=5.0)[0], "moving.png"
    )
    blank = np.full((600, 800, 3), (20, 20, 20), dtype=np.uint8)
    upload_scene(client, kit["id"], blank, "blank-standard.png")

    job = wait_for_detection_job(
        client, submit_detection_job(client, kit["id"], moving["image"]["id"])["job_id"]
    )

    assert job["status"] == "failed"
    assert job["result"] is None
    error = job["error"]
    assert error["code"] == "normalize_reference_board_failed"
    assert error["details"]["reason"] == "reference_board"
    assert "标准图" in error["message"]
    quality = error["details"]["quality"]
    assert quality["stage"] == "reference_board"
    assert quality["reference_board"]["passed"] is False
    assert quality["moving_board"] is None
    assert quality["alignment"] is None
