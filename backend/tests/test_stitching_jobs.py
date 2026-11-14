from __future__ import annotations

import json
import time
from uuid import UUID, uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.main import create_app
from backend.storage.job_store import JobStore
from backend.tests.test_camera import (
    FakeCameraBackend,
    make_frame,
    open_session,
)
from backend.tests.test_stitcher import make_pcb_canvas, make_serpentine_tiles
from backend.utils.time import now_iso

pytestmark = pytest.mark.skip(
    reason=(
        "拼接已从产品流程摘除（2026-11-14），实现保留在 "
        "backend/services/stitching_jobs.py 与 backend/api/v1/stitching.py；"
        "重新启用后移除本标记"
    )
)


@pytest.fixture()
def camera_backend() -> FakeCameraBackend:
    return FakeCameraBackend(make_frame(width=500, height=400))


@pytest.fixture()
def stitching_client(settings: Settings, camera_backend: FakeCameraBackend):
    with TestClient(create_app(settings, camera_backend=camera_backend)) as client:
        yield client


def create_kit(client: TestClient, name: str = "拼接测试套件") -> dict:
    response = client.post("/api/v1/kits", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["data"]


def capture_frame(
    client: TestClient,
    backend: FakeCameraBackend,
    session_id: str,
    frame: np.ndarray,
) -> str:
    backend.camera.set_frame(frame)
    # 采集线程每 10ms 抓一帧，留出时间确保 latest_frame 已换成新画面。
    time.sleep(0.08)
    response = client.post(
        f"/api/v1/camera/sessions/{session_id}/captures", json={}
    )
    assert response.status_code == 201, response.text
    capture_id = response.json()["data"]["capture_id"]
    UUID(capture_id)
    return capture_id


def submit_stitching_job(
    client: TestClient,
    kit_id: str,
    capture_ids: list[str],
    *,
    set_as_standard: bool = False,
) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/stitching-jobs",
        json={
            "capture_ids": capture_ids,
            "set_as_standard": set_as_standard,
        },
    )
    assert response.status_code == 202, response.text
    return response.json()["data"]


def wait_for_job(client: TestClient, job_id: str, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    last: dict | None = None
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/stitching-jobs/{job_id}")
        assert response.status_code == 200, response.text
        last = response.json()["data"]
        if last["status"] in ("succeeded", "failed", "cancelled"):
            return last
        time.sleep(0.05)
    raise AssertionError(f"等待拼接任务超时: {last}")


def capture_tiles(
    client: TestClient,
    backend: FakeCameraBackend,
    session_id: str,
    tiles: list[np.ndarray],
) -> list[str]:
    return [capture_frame(client, backend, session_id, tile) for tile in tiles]


def test_stitching_job_succeeds_and_result_can_become_standard_image(
    stitching_client: TestClient, camera_backend: FakeCameraBackend
) -> None:
    client = stitching_client
    kit = create_kit(client)
    session_id = open_session(client)["session_id"]
    tiles = make_serpentine_tiles(make_pcb_canvas())
    capture_ids = capture_tiles(client, camera_backend, session_id, tiles)

    created = submit_stitching_job(client, kit["id"], capture_ids)
    assert created["status"] == "queued"
    UUID(created["job_id"])

    job = wait_for_job(client, created["job_id"])
    assert job["status"] == "succeeded", job
    assert job["progress"] == 1.0
    assert job["type"] == "stitching"
    assert job["error"] is None
    result = job["result"]
    assert result is not None
    assert result["width"] >= 850
    assert result["height"] >= 650
    assert result["quality"]["passed"] is True
    assert result["quality"]["review_required"] is False
    assert result["quality"]["score"] is None
    assert "warnings" in result["quality"]
    assert "max_chain_residual_px" in result["quality"]
    assert result["diagnostic_image_url"] is not None

    stitched_file = client.get(result["relative_url"])
    assert stitched_file.status_code == 200
    assert stitched_file.headers["content-type"] == "image/jpeg"
    assert len(stitched_file.content) > 10_000

    diagnostic = client.get(result["diagnostic_image_url"])
    assert diagnostic.status_code == 200
    assert diagnostic.headers["content-type"] == "image/jpeg"

    quality_response = client.get(result["quality_report_url"])
    assert quality_response.status_code == 200
    assert quality_response.headers["content-type"] == "application/json"
    quality_report = quality_response.json()
    assert quality_report["passed"] is True
    assert quality_report["capture_ids"] == capture_ids
    assert quality_report["options"]["min_inliers"] == 12
    assert len(quality_report["frames"]) == 4
    assert len(quality_report["pairs"]) == 3
    first_pair = quality_report["pairs"][0]
    assert set(first_pair) >= {
        "matches",
        "inliers",
        "inlier_ratio",
        "overlap_ratio",
        "overlap_correlation",
        "reprojection_error",
    }
    assert first_pair["inliers"] > 0

    listing = client.get(f"/api/v1/kits/{kit['id']}/images").json()["data"]
    stitched = next(image for image in listing if image["id"] == result["image_id"])
    assert stitched["kind"] == "standard_stitched"
    assert stitched["width"] == result["width"]
    assert stitched["height"] == result["height"]

    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_image"] is None
    assert detail["status"] == "draft"

    response = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image/from-stitch",
        json={"image_id": result["image_id"]},
    )
    assert response.status_code == 201, response.text
    uploaded = response.json()["data"]
    assert uploaded["image"]["id"] == result["image_id"]
    assert uploaded["image"]["kind"] == "standard_stitched"
    assert uploaded["annotation_job"] is None
    assert [warning["code"] for warning in uploaded["warnings"]] == [
        "model_not_ready"
    ]

    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_image"]["id"] == result["image_id"]
    assert detail["status"] == "annotating"

    again = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image/from-stitch",
        json={"image_id": result["image_id"], "auto_annotate": False},
    )
    assert again.status_code == 201
    assert again.json()["data"]["warnings"] == []

    generic = client.get(f"/api/v1/jobs/{created['job_id']}")
    assert generic.status_code == 200
    assert generic.json()["data"]["status"] == "succeeded"


def test_stitching_job_can_set_standard_automatically(
    stitching_client: TestClient, camera_backend: FakeCameraBackend
) -> None:
    client = stitching_client
    kit = create_kit(client)
    session_id = open_session(client)["session_id"]
    capture_ids = capture_tiles(
        client, camera_backend, session_id, make_serpentine_tiles(make_pcb_canvas())
    )

    created = submit_stitching_job(
        client, kit["id"], capture_ids, set_as_standard=True
    )
    job = wait_for_job(client, created["job_id"])

    assert job["status"] == "succeeded", job
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_image"]["id"] == job["result"]["image_id"]
    assert detail["standard_image"]["kind"] == "standard_stitched"
    assert detail["status"] == "annotating"


def test_stitching_job_writes_products_into_a_readable_run_folder(
    stitching_client: TestClient,
    camera_backend: FakeCameraBackend,
    settings: Settings,
) -> None:
    client = stitching_client
    kit = create_kit(client)
    session_id = open_session(client)["session_id"]
    capture_ids = capture_tiles(
        client, camera_backend, session_id, make_serpentine_tiles(make_pcb_canvas())
    )

    created = submit_stitching_job(client, kit["id"], capture_ids)
    job = wait_for_job(client, created["job_id"])
    assert job["status"] == "succeeded", job

    # 标准侧产物按任务归档：standard/runs/{时间}_{短ID}/{类别}/。
    runs_root = settings.data_dir / "kits" / kit["id"] / "standard" / "runs"
    run_dirs = [path for path in runs_root.iterdir() if path.is_dir()]
    assert len(run_dirs) == 1
    run_dir = run_dirs[0]
    assert run_dir.name.endswith(created["job_id"][:8])

    stitched_dir = run_dir / "stitched"
    assert any(stitched_dir.glob("stitched_*.jpg"))
    assert any(stitched_dir.glob("stitching_quality_*.json"))

    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert manifest["job_id"] == created["job_id"]
    assert manifest["status"] == "succeeded"
    assert manifest["payload"]["capture_ids"] == capture_ids
    assert manifest["result"]["image_id"] == job["result"]["image_id"]


def test_set_standard_failure_keeps_result_and_adds_warning(
    stitching_client: TestClient,
    camera_backend: FakeCameraBackend,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = stitching_client
    kit = create_kit(client)
    session_id = open_session(client)["session_id"]
    capture_ids = capture_tiles(
        client, camera_backend, session_id, make_serpentine_tiles(make_pcb_canvas())
    )

    def fail_set_standard(self, kit_data, asset) -> None:
        raise RuntimeError("模拟写盘失败")

    monkeypatch.setattr(
        "backend.services.kit_service.KitService.set_standard_image",
        fail_set_standard,
    )
    created = submit_stitching_job(
        client, kit["id"], capture_ids, set_as_standard=True
    )
    job = wait_for_job(client, created["job_id"])

    # 拼接图已生成时不能因为切换标准图失败而丢弃结果。
    assert job["status"] == "succeeded", job
    assert job["result"]["image_id"]
    assert job["error"] is None
    warnings = job["result"]["quality"]["warnings"]
    assert [warning["code"] for warning in warnings] == ["set_standard_failed"]
    assert warnings[0]["stage"] == "saving"
    assert "设为标准图失败" in job["message"]
    assert client.get(job["result"]["relative_url"]).status_code == 200
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_image"] is None
    assert detail["status"] == "draft"


def test_stitching_failure_returns_reason_and_diagnostic(
    stitching_client: TestClient, camera_backend: FakeCameraBackend
) -> None:
    client = stitching_client
    kit = create_kit(client)
    session_id = open_session(client)["session_id"]
    blank = np.full((400, 500, 3), 120, dtype=np.uint8)
    capture_ids = capture_tiles(client, camera_backend, session_id, [blank, blank])

    created = submit_stitching_job(client, kit["id"], capture_ids)
    job = wait_for_job(client, created["job_id"])

    assert job["status"] == "failed"
    assert job["progress"] == 1.0
    assert job["result"] is None
    error = job["error"]
    assert error["code"] == "stitching_failed"
    assert error["details"]["reason"] == "blur"
    assert error["details"]["quality"]["passed"] is False
    diagnostic_url = error["details"]["diagnostic_image_url"]
    assert diagnostic_url
    assert client.get(diagnostic_url).status_code == 200

    quality_url = error["details"]["quality_report_url"]
    assert quality_url
    quality_report = client.get(quality_url).json()
    assert quality_report["passed"] is False
    assert quality_report["failure_reason"] == "blur"
    assert quality_report["capture_ids"] == capture_ids
    # 第 0 帧模糊时在配准前就失败，frames 只记录已经检查的帧。
    assert len(quality_report["frames"]) == 1

    for bad_image_id in (str(uuid4()), capture_ids[0], "not-a-uuid"):
        response = client.post(
            f"/api/v1/kits/{kit['id']}/standard-image/from-stitch",
            json={"image_id": bad_image_id},
        )
        assert response.status_code == 422, response.text
        assert response.json()["error"]["code"] == "image_quality_rejected"


def test_invalid_stitching_requests_are_rejected(
    stitching_client: TestClient, camera_backend: FakeCameraBackend
) -> None:
    client = stitching_client
    kit = create_kit(client)
    session_id = open_session(client)["session_id"]
    tile = make_serpentine_tiles(make_pcb_canvas())[0]
    capture_id = capture_frame(client, camera_backend, session_id, tile)

    insufficient = client.post(
        f"/api/v1/kits/{kit['id']}/stitching-jobs",
        json={"capture_ids": [capture_id]},
    )
    assert insufficient.status_code == 422
    assert (
        insufficient.json()["error"]["code"] == "stitching_insufficient_images"
    )
    assert insufficient.json()["error"]["details"]["minimum"] == 2

    limit = client.app.state.container.settings.max_capture_frames
    too_many = client.post(
        f"/api/v1/kits/{kit['id']}/stitching-jobs",
        json={"capture_ids": [str(uuid4()) for _ in range(limit + 1)]},
    )
    assert too_many.status_code == 422
    assert too_many.json()["error"]["code"] == "capture_limit_exceeded"
    assert too_many.json()["error"]["details"] == {
        "provided": limit + 1,
        "maximum": limit,
    }

    duplicates = client.post(
        f"/api/v1/kits/{kit['id']}/stitching-jobs",
        json={"capture_ids": [capture_id, capture_id]},
    )
    assert duplicates.status_code == 422
    assert duplicates.json()["error"]["code"] == "validation_error"
    assert duplicates.json()["error"]["details"]["duplicates"] == [capture_id]

    missing_capture = client.post(
        f"/api/v1/kits/{kit['id']}/stitching-jobs",
        json={"capture_ids": [capture_id, str(uuid4())]},
    )
    assert missing_capture.status_code == 422
    assert missing_capture.json()["error"]["code"] == "validation_error"

    malformed = client.post(
        f"/api/v1/kits/{kit['id']}/stitching-jobs",
        json={"capture_ids": [capture_id, "not-a-uuid"]},
    )
    assert malformed.status_code == 422
    assert malformed.json()["error"]["code"] == "validation_error"

    unknown_kit = client.post(
        f"/api/v1/kits/{uuid4()}/stitching-jobs",
        json={"capture_ids": [capture_id, str(uuid4())]},
    )
    assert unknown_kit.status_code == 404
    assert unknown_kit.json()["error"]["code"] == "kit_not_found"

    extra_field = client.post(
        f"/api/v1/kits/{kit['id']}/stitching-jobs",
        json={"capture_ids": [capture_id], "unexpected": True},
    )
    assert extra_field.status_code == 422
    assert extra_field.json()["error"]["code"] == "validation_error"

    assert client.get(f"/api/v1/kits/{kit['id']}").json()["data"][
        "standard_image"
    ] is None


def test_unknown_jobs_use_stable_errors(stitching_client: TestClient) -> None:
    missing = str(uuid4())

    generic = stitching_client.get(f"/api/v1/jobs/{missing}")
    assert generic.status_code == 404
    assert generic.json()["error"]["code"] == "job_not_found"

    stitching = stitching_client.get(f"/api/v1/stitching-jobs/{missing}")
    assert stitching.status_code == 404
    assert stitching.json()["error"]["code"] == "job_not_found"

    malformed = stitching_client.get("/api/v1/stitching-jobs/not-a-uuid")
    assert malformed.status_code == 422
    assert malformed.json()["error"]["code"] == "validation_error"


@pytest.mark.parametrize("status", ["queued", "running"])
def test_jobs_left_by_restart_are_marked_interrupted(
    settings: Settings, status: str
) -> None:
    job_id = str(uuid4())
    timestamp = now_iso()
    JobStore(settings).create(
        {
            "id": job_id,
            "type": "stitching",
            "status": status,
            "progress": 0.4,
            "stage": "matching",
            "message": "正在配准相邻帧",
            "result": None,
            "error": None,
            "kit_id": str(uuid4()),
            "payload": {"capture_ids": [], "set_as_standard": False},
            "created_at": timestamp,
            "updated_at": timestamp,
        }
    )

    with TestClient(create_app(settings)) as client:
        job = client.get(f"/api/v1/jobs/{job_id}").json()["data"]

    assert job["status"] == "failed"
    assert job["progress"] == 1.0
    assert job["error"]["code"] == "job_interrupted"
    assert job["result"] is None


def test_stitching_warnings_are_tagged_with_stage(
    stitching_client: TestClient, camera_backend: FakeCameraBackend
) -> None:
    client = stitching_client
    kit = create_kit(client)
    session_id = open_session(client)["session_id"]
    tile = make_serpentine_tiles(make_pcb_canvas())[0]
    capture_ids = capture_tiles(
        client, camera_backend, session_id, [tile, tile.copy()]
    )

    job = wait_for_job(
        client, submit_stitching_job(client, kit["id"], capture_ids)["job_id"]
    )

    assert job["status"] == "succeeded", job
    warnings = job["result"]["quality"]["warnings"]
    assert any(warning["code"] == "duplicate_capture" for warning in warnings)
    assert all(warning["stage"] == "stitching" for warning in warnings)


def test_stitching_set_standard_rejected_for_published_kit(
    stitching_client: TestClient, camera_backend: FakeCameraBackend
) -> None:
    """已发布套件带 set_as_standard 的拼接任务在创建时就拒绝，不白跑拼接。"""

    client = stitching_client
    kit = create_kit(client)
    session_id = open_session(client)["session_id"]
    capture_ids = capture_tiles(
        client, camera_backend, session_id, make_serpentine_tiles(make_pcb_canvas())
    )
    # 直接构造已发布状态：这里只验证发布保护分支，不重复走发布流程。
    store = client.app.state.container.kit_store
    stored = store.require(kit["id"])
    stored["status"] = "ready"
    store.save(stored)

    response = client.post(
        f"/api/v1/kits/{kit['id']}/stitching-jobs",
        json={"capture_ids": capture_ids, "set_as_standard": True},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "kit_published_locked"
