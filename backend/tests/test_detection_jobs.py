from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Iterator
from uuid import uuid4

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.main import create_app
from backend.services.pipeline_errors import PipelineError
from backend.tests.helpers import (
    encode_image,
    make_board_scene,
    make_image,
    mark_kit_published,
    set_kit_status,
    upload_detection_image,
    upload_standard_image,
)
from backend.tests.test_camera import FakeCameraBackend, make_frame, open_session
from backend.tests.test_processing_jobs import (
    capture_tiles,
    freeze_template,
    make_overlapping_tiles,
    submit_processing_job,
    submit_stitching_job,
    wait_for_job,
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


def upload_moving_scene(
    client: TestClient,
    kit_id: str,
    scene: np.ndarray,
    filename: str,
) -> dict:
    """待测图走待测图入口。

    换标准图会把上一张标准图退回未分配池，待测图要是也从标准图接口
    上传，第二张标准图一上来就把它退走了。
    """

    return upload_detection_image(
        client, kit_id, data=encode_image(scene), filename=filename
    )


def submit_detection_payload(
    client: TestClient, kit_id: str, payload: dict, *, publish: bool = True
) -> dict:
    """提交检测任务。

    2026-11-15 起只有已发布套件能检测。检测用例关心检测本身，套件在准备阶段
    需要保持可改（发布后会锁标注/标准图），所以这里只在提交前把状态置为
    ``ready``；需要验证「未发布被拒」的用例传 ``publish=False``。
    """

    if publish:
        mark_kit_published(client, kit_id)
    response = client.post(
        f"/api/v1/kits/{kit_id}/detection-jobs", json=payload
    )
    assert response.status_code == 202, response.text
    return response.json()["data"]


def submit_detection_job(client: TestClient, kit_id: str, image_id: str) -> dict:
    return submit_detection_payload(client, kit_id, {"image_id": image_id})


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
    moving = upload_moving_scene(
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

    # 更换标准图后缓存键变化，必须重新准备。已发布套件锁标准图，先下线
    # （真实流程同样要求下线后再改），下一次提交检测会重新置为 ready。
    set_kit_status(client, kit["id"], "annotating")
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


@pytest.mark.skip(
    reason="拼接已从产品流程摘除（2026-11-14），capture_ids 路径不再可用"
)
def test_detection_accepts_three_inputs_with_consistent_reports(tmp_path) -> None:
    """阶段 D：三条检测输入结果一致，报告同构。

    - ``capture_ids``：检测任务内部拼接并提取；
    - ``preparation_id``：复用已处理好的待测板（矫正图 JPEG q95）；
    - ``image_id``：以拼接产物（JPEG q95）作为待测图。

    对齐画布由标准模板决定，三条路径的 aligned 尺寸必须完全相同；内容差异
    只来自 JPEG 往返，按阶段 C 的口径用 mean_abs 判定。
    """

    camera_backend = FakeCameraBackend(make_frame(width=500, height=400))
    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        max_upload_bytes=5_000_000,
        max_image_pixels=2_000_000,
    )
    with TestClient(
        create_app(settings, camera_backend=camera_backend)
    ) as client:
        kit = create_kit(client)
        standard = upload_scene(
            client, kit["id"], make_board_scene()[0], "standard.png"
        )
        standard_job = wait_for_job(
            client,
            "/api/v1/processing-jobs",
            submit_processing_job(
                client, kit["id"], {"image_id": standard["image"]["id"]}
            )["job_id"],
        )
        assert standard_job["status"] == "succeeded", standard_job
        freeze_template(
            client, kit["id"], standard_job["result"]["preparation_id"]
        )

        session_id = open_session(client)["session_id"]
        capture_ids = capture_tiles(
            client, camera_backend, session_id, make_overlapping_tiles()
        )

        jobs: dict[str, dict] = {}
        jobs["captures"] = wait_for_detection_job(
            client,
            submit_detection_payload(
                client, kit["id"], {"capture_ids": capture_ids}
            )["job_id"],
        )
        prepared = wait_for_job(
            client,
            "/api/v1/processing-jobs",
            submit_processing_job(
                client, kit["id"], {"capture_ids": capture_ids}
            )["job_id"],
        )
        assert prepared["status"] == "succeeded", prepared
        jobs["preparation"] = wait_for_detection_job(
            client,
            submit_detection_payload(
                client,
                kit["id"],
                {"preparation_id": prepared["result"]["preparation_id"]},
            )["job_id"],
        )
        stitched = wait_for_job(
            client,
            "/api/v1/stitching-jobs",
            submit_stitching_job(
                client, kit["id"], {"capture_ids": capture_ids}
            )["job_id"],
        )
        assert stitched["status"] == "succeeded", stitched
        jobs["image"] = wait_for_detection_job(
            client,
            submit_detection_payload(
                client,
                kit["id"],
                {"image_id": stitched["result"]["image_id"]},
            )["job_id"],
        )

        for name, job in jobs.items():
            assert job["status"] == "succeeded", (name, job)
            assert job["result"]["quality"]["alignment"]["passed"] is True

        # 对齐画布由标准模板决定：三条路径尺寸必须完全一致。
        dimensions = {
            (job["result"]["width"], job["result"]["height"])
            for job in jobs.values()
        }
        assert len(dimensions) == 1, dimensions

        aligned: dict[str, np.ndarray] = {}
        for name, job in jobs.items():
            response = client.get(job["result"]["aligned_image_url"])
            assert response.status_code == 200
            image = cv2.imdecode(
                np.frombuffer(response.content, np.uint8), cv2.IMREAD_COLOR
            )
            assert image is not None
            aligned[name] = image

        baseline = aligned["captures"]
        for name, image in aligned.items():
            assert image.shape == baseline.shape, (name, image.shape)
            mean_abs = float(
                np.abs(image.astype(np.int16) - baseline.astype(np.int16)).mean()
            )
            # 阶段 C 实测 JPEG 往返 mean_abs ≤3.27/255；留余量。
            assert mean_abs <= 5.0, (name, mean_abs)

        # 报告必须同构，且没有标注时元件评估明确返回 no_annotations。
        reports: dict[str, dict] = {}
        for name, job in jobs.items():
            response = client.get(
                f"/api/v1/detection-jobs/{job['id']}/report"
            )
            assert response.status_code == 200, response.text
            reports[name] = response.json()["data"]["report"]

        key_sets = {frozenset(report) for report in reports.values()}
        assert len(key_sets) == 1, key_sets
        for name, report in reports.items():
            assert report["report_version"] == 1, name
            assert report["evaluation"]["status"] == "no_annotations", name
            assert report["evaluation"]["items"] == [], name
            assert set(report["stages"]) == {
                "stitching",
                "preparation",
                "alignment",
            }, name
            assert set(report["artifacts"]) == {
                "source_image_url",
                "stitched_image_url",
                "rectified_image_url",
                "aligned_image_url",
                "overlay_image_url",
            }, name
            for warning in report["warnings"]:
                assert set(warning) >= {"code", "message", "stage"}, name


def test_detection_accepts_preparation_and_image_inputs_with_consistent_reports(
    detection_client: TestClient,
) -> None:
    """阶段 D（拼接摘除后）：准备板与单图两条检测输入结果一致，报告同构。"""

    client = detection_client
    kit = create_kit(client)
    standard = upload_scene(
        client, kit["id"], make_board_scene()[0], "standard.png"
    )
    standard_job = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit["id"], {"image_id": standard["image"]["id"]}
        )["job_id"],
    )
    assert standard_job["status"] == "succeeded", standard_job
    freeze_template(client, kit["id"], standard_job["result"]["preparation_id"])

    moving = upload_moving_scene(
        client,
        kit["id"],
        make_board_scene(offset=(20, 10))[0],
        "moving.png",
    )
    prepared = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit["id"], {"image_id": moving["image"]["id"]}
        )["job_id"],
    )
    assert prepared["status"] == "succeeded", prepared

    jobs: dict[str, dict] = {}
    jobs["preparation"] = wait_for_detection_job(
        client,
        submit_detection_payload(
            client,
            kit["id"],
            {"preparation_id": prepared["result"]["preparation_id"]},
        )["job_id"],
    )
    jobs["image"] = wait_for_detection_job(
        client,
        submit_detection_job(client, kit["id"], moving["image"]["id"])["job_id"],
    )

    for name, job in jobs.items():
        assert job["status"] == "succeeded", (name, job)
        assert job["result"]["quality"]["alignment"]["passed"] is True

    # 对齐画布由标准模板决定：两条路径尺寸必须完全一致。
    dimensions = {
        (job["result"]["width"], job["result"]["height"])
        for job in jobs.values()
    }
    assert len(dimensions) == 1, dimensions

    aligned: dict[str, np.ndarray] = {}
    for name, job in jobs.items():
        response = client.get(job["result"]["aligned_image_url"])
        assert response.status_code == 200
        image = cv2.imdecode(
            np.frombuffer(response.content, np.uint8), cv2.IMREAD_COLOR
        )
        assert image is not None
        aligned[name] = image

    baseline = aligned["preparation"]
    for name, image in aligned.items():
        assert image.shape == baseline.shape, (name, image.shape)
        mean_abs = float(
            np.abs(image.astype(np.int16) - baseline.astype(np.int16)).mean()
        )
        # 阶段 C 实测 JPEG 往返 mean_abs ≤3.27/255；留余量。
        assert mean_abs <= 5.0, (name, mean_abs)

    reports: dict[str, dict] = {}
    for name, job in jobs.items():
        response = client.get(f"/api/v1/detection-jobs/{job['id']}/report")
        assert response.status_code == 200, response.text
        reports[name] = response.json()["data"]["report"]

    key_sets = {frozenset(report) for report in reports.values()}
    assert len(key_sets) == 1, key_sets
    for name, report in reports.items():
        assert report["report_version"] == 1, name
        assert report["evaluation"]["status"] == "no_annotations", name
        assert report["evaluation"]["items"] == [], name
        assert set(report["stages"]) == {"preparation", "alignment"}, name
        assert set(report["artifacts"]) == {
            "source_image_url",
            "rectified_image_url",
            "aligned_image_url",
            "overlay_image_url",
        }, name
        for warning in report["warnings"]:
            assert set(warning) >= {"code", "message", "stage"}, name

    # 检测记录来源：两条路径各自记录 kind 与来源 id（2026-11-14 改动点）。
    records = list_detection_records(client, kit["id"])["data"]
    by_kind = {record["source"]["kind"]: record for record in records}
    assert set(by_kind) == {"preparation", "image"}
    assert (
        by_kind["preparation"]["source"]["preparation_id"]
        == prepared["result"]["preparation_id"]
    )
    assert by_kind["image"]["source"]["image_id"] == moving["image"]["id"]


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

    # 2026-11-15 拍板：有标准图但未发布（annotating）仍然不能检测。
    unpublished = client.post(
        f"/api/v1/kits/{kit['id']}/detection-jobs", json={"image_id": image_id}
    )
    assert unpublished.status_code == 409
    assert unpublished.json()["error"]["code"] == "kit_not_ready"
    assert unpublished.json()["error"]["details"]["status"] == "annotating"

    mark_kit_published(client, kit["id"])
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


def test_unpublished_kit_with_template_cannot_be_detected(
    detection_client: TestClient,
) -> None:
    """2026-11-15 拍板：有模板但未发布的套件也不能检测。"""

    client = detection_client
    kit = create_kit(client)
    freeze_standard_template(client, kit["id"], make_board_scene()[0])
    moving = upload_moving_scene(
        client, kit["id"], make_board_scene(angle=6.0)[0], "moving.png"
    )

    response = client.post(
        f"/api/v1/kits/{kit['id']}/detection-jobs",
        json={"image_id": moving["image"]["id"]},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "kit_not_ready"
    assert response.json()["error"]["details"]["status"] == "annotating"


def test_detection_reports_moving_board_failure(detection_client: TestClient) -> None:
    client = detection_client
    kit = create_kit(client)
    blank = np.full((600, 800, 3), (20, 20, 20), dtype=np.uint8)
    moving = upload_moving_scene(client, kit["id"], blank, "blank.png")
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
    moving = upload_moving_scene(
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


def freeze_standard_template(
    client: TestClient, kit_id: str, scene: np.ndarray
) -> dict:
    """上传标准图、跑一次处理任务并冻结模板，返回模板记录。

    套件保持 ``annotating`` 以便用例继续建标注/换标准图；``ready`` 状态由
    ``submit_detection_payload`` 在提交检测前构造。
    """

    standard = upload_scene(client, kit_id, scene, "standard.png")
    prepared = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit_id, {"image_id": standard["image"]["id"]}
        )["job_id"],
    )
    assert prepared["status"] == "succeeded", prepared
    return freeze_template(
        client, kit_id, prepared["result"]["preparation_id"]
    )["template"]


def create_confirmed_annotation(
    client: TestClient,
    kit_id: str,
    image_id: str,
    bbox: dict,
    component_name: str = "R1",
) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/annotations",
        json={
            "image_id": image_id,
            "component_name": component_name,
            "bbox_norm": bbox,
            "status": "confirmed",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def run_detection_report(
    client: TestClient, kit_id: str, image_id: str
) -> dict:
    job = wait_for_detection_job(
        client, submit_detection_job(client, kit_id, image_id)["job_id"]
    )
    assert job["status"] == "succeeded", job
    response = client.get(f"/api/v1/detection-jobs/{job['id']}/report")
    assert response.status_code == 200, response.text
    return response.json()["data"]["report"]


BOX = {"x": 0.3, "y": 0.3, "width": 0.2, "height": 0.2}


def test_detection_report_evaluates_confirmed_annotations(
    detection_client: TestClient,
) -> None:
    """模板坐标系里的 confirmed 标注逐框产出状态与分数。"""

    client = detection_client
    kit = create_kit(client)
    template = freeze_standard_template(client, kit["id"], make_board_scene()[0])
    annotation = create_confirmed_annotation(
        client, kit["id"], template["rectified_image_id"], BOX
    )
    moving = upload_detection_image(
        client,
        kit["id"],
        data=encode_image(make_board_scene(angle=9.0, offset=(90, -40))[0]),
        filename="moving.png",
    )

    report = run_detection_report(client, kit["id"], moving["image"]["id"])

    evaluation = report["evaluation"]
    assert evaluation["status"] == "available", evaluation
    assert evaluation["engine"] == "template_compare"
    assert evaluation["skipped"] == 0
    assert evaluation["summary"]["total"] == 1
    assert evaluation["summary"].get("pass", 0) + evaluation["summary"].get(
        "shifted", 0
    ) + evaluation["summary"].get("changed", 0) + evaluation["summary"].get(
        "unknown", 0
    ) == 1

    [item] = evaluation["items"]
    assert item["annotation_id"] == annotation["id"]
    assert item["component_name"] == "R1"
    assert item["bbox_px"][2] > 0 and item["bbox_px"][3] > 0
    assert item["status"] in {"pass", "shifted", "changed", "unknown"}
    if item["status"] != "unknown":
        assert item["score"] is not None
        assert item["offset_px"] is not None

    scoring = evaluation["scoring"]
    assert scoring["pass_threshold"] == 60.0
    assert set(scoring["dimensions"]) == {
        "completeness",
        "correctness",
        "orientation",
        "position",
    }
    assert scoring["review_required"] == (
        scoring["status"] == "not_evaluable"
    )
    if scoring["score"] is None:
        assert scoring["review_required"] is True
    else:
        assert 0.0 <= scoring["score"] <= 100.0

    # 总览证据图必须可下载；pass 项不单独生成逐项对比图。
    overlay_url = evaluation["overlay_image_url"]
    assert overlay_url, evaluation
    overlay = client.get(overlay_url)
    assert overlay.status_code == 200
    assert overlay.headers["content-type"] == "image/jpeg"
    assert len(overlay.content) > 5_000
    if item["status"] == "pass":
        assert item["evidence_image_url"] is None


def test_detection_report_flags_modified_region(
    detection_client: TestClient,
) -> None:
    """待测板对应区域被涂掉时，逐框结论应为 changed。"""

    client = detection_client
    kit = create_kit(client)
    template = freeze_standard_template(client, kit["id"], make_board_scene()[0])
    create_confirmed_annotation(
        client, kit["id"], template["rectified_image_id"], BOX
    )

    # 场景里板面位于 (190, 190)，把标注框覆盖的板面区域涂成底色。
    scene = make_board_scene()[0]
    board_x, board_y = 190, 190
    height, width = scene.shape[:2]
    x0 = board_x + int(BOX["x"] * 720)
    y0 = board_y + int(BOX["y"] * 520)
    x1 = board_x + int((BOX["x"] + BOX["width"]) * 720)
    y1 = board_y + int((BOX["y"] + BOX["height"]) * 520)
    assert x1 < width and y1 < height
    scene[y0:y1, x0:x1] = (28, 52, 34)
    moving = upload_detection_image(
        client, kit["id"], data=encode_image(scene), filename="moving-modified.png"
    )

    report = run_detection_report(client, kit["id"], moving["image"]["id"])

    evaluation = report["evaluation"]
    assert evaluation["status"] == "available", evaluation
    [item] = evaluation["items"]
    assert item["status"] == "changed", item
    assert item["score"] is not None and item["score"] < 0.45

    # changed 项必须带逐项证据图，且图能下载。
    evidence_url = item["evidence_image_url"]
    assert evidence_url, item
    evidence = client.get(evidence_url)
    assert evidence.status_code == 200
    assert evidence.headers["content-type"] == "image/jpeg"
    assert len(evidence.content) > 1_000


def test_detection_report_flags_solder_joint_review(
    detection_client: TestClient,
) -> None:
    """含焊点标注时，评估要显式要求人工复核焊点结论。"""

    client = detection_client
    kit = create_kit(client)
    template = freeze_standard_template(client, kit["id"], make_board_scene()[0])
    create_confirmed_annotation(
        client,
        kit["id"],
        template["rectified_image_id"],
        BOX,
        component_name="SolderJoint",
    )
    moving = upload_detection_image(
        client,
        kit["id"],
        data=encode_image(make_board_scene(angle=6.0)[0]),
        filename="moving-solder.png",
    )

    report = run_detection_report(client, kit["id"], moving["image"]["id"])

    evaluation = report["evaluation"]
    assert evaluation["status"] == "available", evaluation
    codes = {warning["code"] for warning in evaluation["warnings"]}
    assert "region_solder_joint_unreliable" in codes, evaluation["warnings"]
    assert evaluation["review_required"] is True

    # 顶层报告同样汇总这条告警，并把整个报告标记为需复核。
    assert any(
        warning.get("code") == "region_solder_joint_unreliable"
        and warning.get("stage") == "evaluation"
        for warning in report["warnings"]
    ), report["warnings"]
    assert report["review_required"] is True


def test_detection_report_skips_annotations_outside_template_frame(
    detection_client: TestClient,
) -> None:
    """标在标准原图坐标系上的标注无法映射到模板，只计数不评估。"""

    client = detection_client
    kit = create_kit(client)
    standard = upload_scene(
        client, kit["id"], make_board_scene()[0], "standard.png"
    )
    prepared = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit["id"], {"image_id": standard["image"]["id"]}
        )["job_id"],
    )
    assert prepared["status"] == "succeeded", prepared
    freeze_template(client, kit["id"], prepared["result"]["preparation_id"])
    create_confirmed_annotation(
        client, kit["id"], standard["image"]["id"], BOX
    )
    moving = upload_detection_image(
        client,
        kit["id"],
        data=encode_image(make_board_scene(angle=9.0, offset=(90, -40))[0]),
        filename="moving.png",
    )

    report = run_detection_report(client, kit["id"], moving["image"]["id"])

    evaluation = report["evaluation"]
    assert evaluation["status"] == "no_annotations", evaluation
    assert evaluation["reason"] == "annotations_not_in_template_coordinates"
    assert evaluation["skipped"] == 1
    assert evaluation["items"] == []


def test_detection_jobs_run_serially_per_kit(
    detection_client: TestClient, monkeypatch
) -> None:
    """检测权在执行时独占：不同输入的任务排队，前一个结束才开始跑。"""

    client = detection_client
    kit = create_kit(client)
    upload_standard_image(client, kit["id"], auto_annotate=False)
    first_image = upload_detection_image(client, kit["id"])["image"]
    second_image = upload_detection_image(
        client, kit["id"], data=make_image(color=(10, 200, 10))
    )["image"]

    started = threading.Event()
    release = threading.Event()
    calls: list[float] = []

    def slow_run(kit_id, source, *, run=None, progress=None):
        # 第一个任务卡在流程里：它持有检测权，占着唯一的工作线程。
        calls.append(time.monotonic())
        if len(calls) == 1:
            started.set()
            release.wait(timeout=10)
        raise PipelineError("board_extract_failed", "模拟失败", stage="preparing")

    container = client.app.state.container
    monkeypatch.setattr(
        container.job_service.pipeline, "run_detection", slow_run
    )
    try:
        first = submit_detection_job(client, kit["id"], first_image["id"])
        assert started.wait(timeout=5), "检测任务没有进入执行"

        # 同输入的重复提交仍是幂等复用，不算第二个任务。
        duplicate = submit_detection_job(client, kit["id"], first_image["id"])
        assert duplicate["job_id"] == first["job_id"]
        assert duplicate["deduplicated"] is True

        # 不同输入不再在提交时被拒，而是排队等前一个跑完。
        second = submit_detection_job(client, kit["id"], second_image["id"])
        assert second["deduplicated"] is False
        assert second["job_id"] != first["job_id"]
        assert len(calls) == 1, "两个检测任务不能同时执行"
    finally:
        release.set()

    # 第二个任务等第一个释放检测权后才开跑，报的失败是流程失败而不是互斥冲突。
    first_done = wait_for_detection_job(client, first["job_id"])
    second_done = wait_for_detection_job(client, second["job_id"])
    for job in (first_done, second_done):
        assert job["status"] == "failed", job
        assert job["error"]["code"] == "board_extract_failed", job
    assert len(calls) == 2
    assert not detection_claim_path(client, kit["id"]).exists()


def _wait_until_missing(client: TestClient, job_id: str, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if client.get(f"/api/v1/jobs/{job_id}").status_code == 404:
            return
        time.sleep(0.02)
    pytest.fail("任务没有被删除")


def test_cancel_running_detection_job_deletes_job_and_artifacts(
    detection_client: TestClient, monkeypatch
) -> None:
    client = detection_client
    kit = create_kit(client)
    upload_standard_image(client, kit["id"], auto_annotate=False)
    image = upload_detection_image(client, kit["id"])["image"]

    started = threading.Event()
    release = threading.Event()

    def slow_run(kit_id, source, *, run=None, progress=None):
        progress(0.2, "preparing", "提取待测板面")
        started.set()
        release.wait(timeout=10)
        # 取消标记在这里生效，抛内部取消异常。
        progress(0.4, "aligning", "配准到标准模板")
        pytest.fail("取消后不应继续执行")

    container = client.app.state.container
    monkeypatch.setattr(
        container.job_service.pipeline, "run_detection", slow_run
    )
    job = submit_detection_job(client, kit["id"], image["id"])
    assert started.wait(timeout=5), "检测任务没有进入执行"
    raw = container.job_service.store.get(job["job_id"])
    # run_dir 现在相对 data/：检测一次一个记录目录，目录名就是记录 id。
    run_dir = container.settings.data_dir / raw["run_dir"]
    assert run_dir.is_dir()
    assert run_dir.name == raw["record_id"]

    try:
        response = client.post(f"/api/v1/jobs/{job['job_id']}/cancel")
        assert response.status_code == 200, response.text
        assert response.json()["data"]["deleted"] is False
    finally:
        release.set()

    _wait_until_missing(client, job["job_id"])
    assert not run_dir.exists()
    listed = client.get("/api/v1/jobs", params={"kit_id": kit["id"]}).json()
    assert listed["meta"]["total"] == 0
    # 取消不写检测记录，套件检测权也已释放。
    assert list_detection_records(client, kit["id"])["meta"]["total"] == 0
    assert not detection_claim_path(client, kit["id"]).exists()


def test_unknown_detection_error_deletes_job(
    detection_client: TestClient, monkeypatch
) -> None:
    client = detection_client
    kit = create_kit(client)
    upload_standard_image(client, kit["id"], auto_annotate=False)
    image = upload_detection_image(client, kit["id"])["image"]

    def boom(kit_id, source, *, run=None, progress=None):
        raise RuntimeError("意外崩溃")

    container = client.app.state.container
    monkeypatch.setattr(container.job_service.pipeline, "run_detection", boom)
    job = submit_detection_job(client, kit["id"], image["id"])

    _wait_until_missing(client, job["job_id"])
    assert client.get("/api/v1/jobs").json()["meta"]["total"] == 0
    # 未知中断同样不写记录，且不能让套件一直卡在"检测中"。
    assert list_detection_records(client, kit["id"])["meta"]["total"] == 0
    assert not detection_claim_path(client, kit["id"]).exists()


def test_business_detection_failure_keeps_job(
    detection_client: TestClient, monkeypatch
) -> None:
    client = detection_client
    kit = create_kit(client)
    upload_standard_image(client, kit["id"], auto_annotate=False)
    image = upload_detection_image(client, kit["id"])["image"]

    def fail(kit_id, source, *, run=None, progress=None):
        raise PipelineError(
            "detection_failed", "待测板面提取失败", stage="preparing"
        )

    container = client.app.state.container
    monkeypatch.setattr(container.job_service.pipeline, "run_detection", fail)
    job = submit_detection_job(client, kit["id"], image["id"])

    detail = wait_for_detection_job(client, job["job_id"])
    assert detail["status"] == "failed"
    assert detail["error"]["code"] == "detection_failed"


def list_detection_records(
    client: TestClient, kit_id: str, **params
) -> dict:
    response = client.get(
        f"/api/v1/kits/{kit_id}/detection-records", params=params
    )
    assert response.status_code == 200, response.text
    return response.json()


def get_detection_record(
    client: TestClient, kit_id: str, record_id: str
) -> dict:
    response = client.get(
        f"/api/v1/kits/{kit_id}/detection-records/{record_id}"
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def detection_claim_path(client: TestClient, kit_id: str):
    data_dir = client.app.state.container.settings.data_dir
    return data_dir / "kits" / kit_id / "detection.claim"


def test_detection_records_one_entry_per_run(detection_client: TestClient) -> None:
    """每次检测成功各留一条记录，详情能回读当时的完整报告。"""

    client = detection_client
    kit = create_kit(client)
    other = create_kit(client, "另一个套件")
    moving = upload_moving_scene(
        client,
        kit["id"],
        make_board_scene(angle=9.0, offset=(90, -40))[0],
        "moving.png",
    )
    upload_scene(client, kit["id"], make_board_scene(offset=(-188, 0))[0], "standard.png")

    first = wait_for_detection_job(
        client,
        submit_detection_job(client, kit["id"], moving["image"]["id"])["job_id"],
    )
    second = wait_for_detection_job(
        client,
        submit_detection_job(client, kit["id"], moving["image"]["id"])["job_id"],
    )
    assert first["status"] == "succeeded", first
    assert second["status"] == "succeeded", second

    listing = list_detection_records(client, kit["id"])
    assert listing["meta"] == {"total": 2, "limit": 20, "offset": 0}
    newest, oldest = listing["data"]
    assert newest["job_id"] == second["id"]
    assert oldest["job_id"] == first["id"]
    assert newest["status"] == "succeeded"
    assert newest["source"] == {
        "kind": "image",
        "image_id": moving["image"]["id"],
        "preparation_id": None,
        "capture_count": 0,
    }
    assert newest["report_url"] == second["result"]["report_url"]
    assert newest["aligned_image_url"] == second["result"]["aligned_image_url"]
    assert (
        newest["evaluation"]["status"]
        == second["result"]["evaluation"]["status"]
    )
    assert newest["evaluation"]["summary"] == second["result"]["evaluation"]["summary"]
    assert newest["error"] is None
    assert newest["finished_at"] >= newest["created_at"]
    assert newest["warnings_count"] == len(second["result"]["quality"]["warnings"])

    detail = get_detection_record(client, kit["id"], newest["id"])
    assert detail["record"]["id"] == newest["id"]
    report = detail["report"]
    assert report["report_version"] == 1
    assert report["detection"]["job_id"] == second["id"]
    assert report["evaluation"] == second["result"]["evaluation"]

    # 分页：limit=1 时只回最新一条，total 保持全量。
    page = list_detection_records(client, kit["id"], limit=1, offset=1)
    assert page["meta"]["total"] == 2
    assert [record["id"] for record in page["data"]] == [oldest["id"]]

    # 记录按套件隔离。
    assert list_detection_records(client, other["id"])["meta"]["total"] == 0


def test_failed_detection_writes_record_without_report(
    detection_client: TestClient,
) -> None:
    """业务失败也记一条，记录里保留错误码与原因，不生成报告。"""

    client = detection_client
    kit = create_kit(client)
    blank = np.full((600, 800, 3), (20, 20, 20), dtype=np.uint8)
    moving = upload_moving_scene(client, kit["id"], blank, "blank.png")
    upload_scene(client, kit["id"], make_board_scene()[0], "standard.png")

    job = wait_for_detection_job(
        client,
        submit_detection_job(client, kit["id"], moving["image"]["id"])["job_id"],
    )
    assert job["status"] == "failed", job

    listing = list_detection_records(client, kit["id"])
    assert listing["meta"]["total"] == 1
    [record] = listing["data"]
    assert record["status"] == "failed"
    assert record["job_id"] == job["id"]
    assert record["report_url"] is None
    assert record["evaluation"] is None
    assert record["error"]["code"] == "normalize_moving_board_failed"
    assert record["error"]["details"]["reason"] == "moving_board"

    detail = get_detection_record(client, kit["id"], record["id"])
    assert detail["report"] is None
    # 失败任务结束同样释放套件检测权。
    assert not detection_claim_path(client, kit["id"]).exists()


def test_delete_detection_records_single_and_bulk(
    detection_client: TestClient,
) -> None:
    """删记录连同任务与 run 产物移入回收站，接口里不再可见。"""

    client = detection_client
    kit = create_kit(client)
    moving = upload_moving_scene(
        client,
        kit["id"],
        make_board_scene(angle=9.0, offset=(90, -40))[0],
        "moving.png",
    )
    upload_scene(client, kit["id"], make_board_scene(offset=(-188, 0))[0], "standard.png")

    jobs = [
        wait_for_detection_job(
            client,
            submit_detection_job(client, kit["id"], moving["image"]["id"])["job_id"],
        )
        for _ in range(3)
    ]
    records = list_detection_records(client, kit["id"])["data"]
    assert len(records) == 3
    assert {record["job_id"] for record in records} == {job["id"] for job in jobs}

    deleted = client.delete(
        f"/api/v1/kits/{kit['id']}/detection-records/{records[0]['id']}"
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["data"] == {
        "deleted": True,
        "record_id": records[0]["id"],
        "trashed": True,
    }
    assert list_detection_records(client, kit["id"])["meta"]["total"] == 2
    # 任务与产物一起进了回收站，任务接口与报告都不再可读。
    job_id = records[0]["job_id"]
    assert client.get(f"/api/v1/detection-jobs/{job_id}").status_code == 404
    assert (
        client.get(f"/api/v1/detection-jobs/{job_id}/report").status_code == 404
    )
    trash = client.get(f"/api/v1/kits/{kit['id']}/detection-records/trash")
    assert trash.status_code == 200, trash.text
    assert trash.json()["meta"]["total"] == 1
    [entry] = trash.json()["data"]
    assert entry["record_id"] == records[0]["id"]
    assert entry["job_id"] == job_id
    assert entry["status"] == "succeeded"

    again = client.delete(
        f"/api/v1/kits/{kit['id']}/detection-records/{records[0]['id']}"
    )
    assert again.status_code == 404
    assert again.json()["error"]["code"] == "detection_record_not_found"

    unknown = str(uuid4())
    remaining = [record["id"] for record in records[1:]]
    bulk = client.post(
        f"/api/v1/kits/{kit['id']}/detection-records/bulk-delete",
        json={"record_ids": [*remaining, unknown]},
    )
    assert bulk.status_code == 200, bulk.text
    assert bulk.json()["data"] == {
        "deleted": 2,
        "missing": [unknown],
        "trashed": 2,
    }
    assert list_detection_records(client, kit["id"])["meta"]["total"] == 0
    assert (
        client.get(
            f"/api/v1/kits/{kit['id']}/detection-records/trash"
        ).json()["meta"]["total"]
        == 3
    )

    empty = client.post(
        f"/api/v1/kits/{kit['id']}/detection-records/bulk-delete",
        json={"record_ids": []},
    )
    assert empty.status_code == 422
    assert empty.json()["error"]["code"] == "validation_error"

    malformed = client.post(
        f"/api/v1/kits/{kit['id']}/detection-records/bulk-delete",
        json={"record_ids": ["not-a-uuid"]},
    )
    assert malformed.status_code == 422
    assert malformed.json()["error"]["code"] == "validation_error"


def test_detection_record_trash_restore_and_purge(
    detection_client: TestClient,
) -> None:
    """回收站里的记录能还原成完整可用的记录，也能立即彻底删除。"""

    client = detection_client
    kit = create_kit(client)
    moving = upload_moving_scene(
        client,
        kit["id"],
        make_board_scene(angle=9.0, offset=(90, -40))[0],
        "moving.png",
    )
    upload_scene(client, kit["id"], make_board_scene(offset=(-188, 0))[0], "standard.png")

    job = wait_for_detection_job(
        client,
        submit_detection_job(client, kit["id"], moving["image"]["id"])["job_id"],
    )
    [record] = list_detection_records(client, kit["id"])["data"]
    overlay_url = record["overlay_image_url"]
    assert overlay_url
    assert client.get(overlay_url).status_code == 200

    deleted = client.delete(
        f"/api/v1/kits/{kit['id']}/detection-records/{record['id']}"
    )
    assert deleted.status_code == 200, deleted.text
    # 产物随 run 目录移走，原链接失效。
    assert client.get(overlay_url).status_code == 404

    restored = client.post(
        f"/api/v1/kits/{kit['id']}/detection-records/trash/{record['id']}/restore"
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["data"] == {
        "restored": True,
        "record_id": record["id"],
    }
    # 记录、任务、报告与产物一起回来。
    assert list_detection_records(client, kit["id"])["meta"]["total"] == 1
    detail = get_detection_record(client, kit["id"], record["id"])
    assert detail["report"] is not None
    assert client.get(f"/api/v1/detection-jobs/{job['id']}").status_code == 200
    assert client.get(overlay_url).status_code == 200
    assert (
        client.get(
            f"/api/v1/kits/{kit['id']}/detection-records/trash"
        ).json()["meta"]["total"]
        == 0
    )

    # 条目已离开回收站，重复还原返回 404。
    again = client.post(
        f"/api/v1/kits/{kit['id']}/detection-records/trash/{record['id']}/restore"
    )
    assert again.status_code == 404
    assert again.json()["error"]["code"] == "trash_record_not_found"

    # 再删一次后立即彻底删：记录不会回来。
    assert (
        client.delete(
            f"/api/v1/kits/{kit['id']}/detection-records/{record['id']}"
        ).status_code
        == 200
    )
    purged = client.delete(
        f"/api/v1/kits/{kit['id']}/detection-records/trash/{record['id']}"
    )
    assert purged.status_code == 200, purged.text
    assert purged.json()["data"] == {"deleted": True, "record_id": record["id"]}
    assert (
        client.post(
            f"/api/v1/kits/{kit['id']}/detection-records/trash/{record['id']}/restore"
        ).status_code
        == 404
    )
    assert list_detection_records(client, kit["id"])["meta"]["total"] == 0


def test_restore_conflict_returns_dedicated_code(
    detection_client: TestClient,
) -> None:
    """回收站条目还在、同 id 记录已存在时，还原返回 409 专用错误码。"""

    client = detection_client
    kit = create_kit(client)
    moving = upload_moving_scene(
        client,
        kit["id"],
        make_board_scene(angle=9.0, offset=(90, -40))[0],
        "moving.png",
    )
    upload_scene(
        client, kit["id"], make_board_scene(offset=(-188, 0))[0], "standard.png"
    )
    wait_for_detection_job(
        client,
        submit_detection_job(client, kit["id"], moving["image"]["id"])["job_id"],
    )
    [record] = list_detection_records(client, kit["id"])["data"]

    deleted = client.delete(
        f"/api/v1/kits/{kit['id']}/detection-records/{record['id']}"
    )
    assert deleted.status_code == 200, deleted.text
    # 模拟记录在回收站期间又被写回（例如同一 job 落了新记录）。
    store = client.app.state.container.kit_store
    store.save_detection_records(kit["id"], [record])

    response = client.post(
        f"/api/v1/kits/{kit['id']}/detection-records/trash/{record['id']}/restore"
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "detection_record_restore_conflict"


def test_detection_record_trash_bulk_all_and_clear(
    detection_client: TestClient,
) -> None:
    """``all=true`` 删除全部记录，清空回收站立即物理删除。"""

    client = detection_client
    kit = create_kit(client)
    moving = upload_moving_scene(
        client,
        kit["id"],
        make_board_scene(angle=9.0, offset=(90, -40))[0],
        "moving.png",
    )
    upload_scene(client, kit["id"], make_board_scene(offset=(-188, 0))[0], "standard.png")

    for _ in range(2):
        wait_for_detection_job(
            client,
            submit_detection_job(client, kit["id"], moving["image"]["id"])["job_id"],
        )

    bulk = client.post(
        f"/api/v1/kits/{kit['id']}/detection-records/bulk-delete",
        json={"all": True},
    )
    assert bulk.status_code == 200, bulk.text
    assert bulk.json()["data"] == {"deleted": 2, "missing": [], "trashed": 2}
    assert list_detection_records(client, kit["id"])["meta"]["total"] == 0
    assert (
        client.get(
            f"/api/v1/kits/{kit['id']}/detection-records/trash"
        ).json()["meta"]["total"]
        == 2
    )

    cleared = client.delete(f"/api/v1/kits/{kit['id']}/detection-records/trash")
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["data"] == {"deleted": 2}
    assert (
        client.get(
            f"/api/v1/kits/{kit['id']}/detection-records/trash"
        ).json()["meta"]["total"]
        == 0
    )


def test_expired_trash_entries_are_purged(
    detection_client: TestClient,
) -> None:
    """超过保留期的回收站条目物理删除，不等手动清空。"""

    client = detection_client
    container = client.app.state.container
    kit = create_kit(client)
    moving = upload_moving_scene(
        client,
        kit["id"],
        make_board_scene(angle=9.0, offset=(90, -40))[0],
        "moving.png",
    )
    upload_scene(client, kit["id"], make_board_scene(offset=(-188, 0))[0], "standard.png")

    wait_for_detection_job(
        client,
        submit_detection_job(client, kit["id"], moving["image"]["id"])["job_id"],
    )
    [record] = list_detection_records(client, kit["id"])["data"]
    assert (
        client.delete(
            f"/api/v1/kits/{kit['id']}/detection-records/{record['id']}"
        ).status_code
        == 200
    )

    entry = container.trash_store.entry_dir(kit["id"], record["id"])
    assert entry.is_dir()
    meta_path = entry / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["deleted_at"] = "2020-01-01T00:00:00+08:00"
    meta_path.write_text(json.dumps(meta), encoding="utf-8")

    assert container.trash_store.purge_expired(retention_days=0) == 0
    assert container.detection_record_service.purge_expired_trash() == 1
    assert not entry.exists()


def test_detection_records_are_validated(detection_client: TestClient) -> None:
    client = detection_client
    kit = create_kit(client)

    assert list_detection_records(client, kit["id"])["meta"]["total"] == 0

    unknown_kit = client.get(
        f"/api/v1/kits/{uuid4()}/detection-records"
    )
    assert unknown_kit.status_code == 404
    assert unknown_kit.json()["error"]["code"] == "kit_not_found"

    missing = client.get(
        f"/api/v1/kits/{kit['id']}/detection-records/{uuid4()}"
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "detection_record_not_found"

    malformed = client.get(
        f"/api/v1/kits/{kit['id']}/detection-records/not-a-uuid"
    )
    assert malformed.status_code == 422
    assert malformed.json()["error"]["code"] == "validation_error"


@pytest.fixture()
def concurrent_detection_client(tmp_path) -> Iterator[TestClient]:
    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        max_upload_bytes=5_000_000,
        max_image_pixels=2_000_000,
        job_worker_count=4,
    )
    with TestClient(create_app(settings)) as client:
        yield client


def test_concurrent_detection_jobs_on_same_kit_all_succeed(
    concurrent_detection_client: TestClient,
) -> None:
    """同一套件的多个检测任务并行执行：不再互斥失败，记录一条不少。"""

    client = concurrent_detection_client
    kit = create_kit(client)
    standard = upload_scene(client, kit["id"], make_board_scene()[0], "standard.png")
    processing = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit["id"], {"image_id": standard["image"]["id"]}
        )["job_id"],
    )
    assert processing["status"] == "succeeded", processing
    freeze_template(client, kit["id"], processing["result"]["preparation_id"])
    mark_kit_published(client, kit["id"])

    moving = [
        upload_moving_scene(
            client, kit["id"], make_board_scene(angle=4.0 + index)[0], f"m{index}.png"
        )
        for index in range(4)
    ]
    job_ids = [
        submit_detection_job(client, kit["id"], item["image"]["id"])["job_id"]
        for item in moving
    ]
    jobs = [wait_for_detection_job(client, job_id) for job_id in job_ids]

    assert all(job["status"] == "succeeded" for job in jobs), jobs
    records = client.get(
        f"/api/v1/kits/{kit['id']}/detection-records"
    ).json()["data"]
    assert len(records) == 4
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["status"] == "ready"


def test_detection_record_rolled_back_when_job_status_write_fails(
    detection_client: TestClient,
) -> None:
    """检测记录先写、任务状态后写；状态落盘失败时记录必须一起撤掉。"""

    client = detection_client
    kit = create_kit(client)
    standard = upload_scene(client, kit["id"], make_board_scene()[0], "standard.png")
    processing = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit["id"], {"image_id": standard["image"]["id"]}
        )["job_id"],
    )
    assert processing["status"] == "succeeded", processing
    freeze_template(
        client, kit["id"], processing["result"]["preparation_id"]
    )
    mark_kit_published(client, kit["id"])
    moving = upload_moving_scene(
        client, kit["id"], make_board_scene(angle=6.0)[0], "moving.png"
    )

    container = client.app.state.container
    original_update = container.job_service._update

    def failing_update(job_id: str, **changes) -> None:
        if changes.get("status") == "succeeded":
            raise RuntimeError("simulated job status write failure")
        original_update(job_id, **changes)

    container.job_service._update = failing_update

    created = submit_detection_job(
        client, kit["id"], moving["image"]["id"]
    )
    job_id = created["job_id"]

    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/detection-jobs/{job_id}")
        if response.status_code == 404:
            break
        time.sleep(0.05)
    else:
        raise AssertionError("任务状态写入失败后任务未被丢弃")

    assert container.kit_store.list_detection_records(kit["id"]) == []
