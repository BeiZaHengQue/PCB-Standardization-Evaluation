from __future__ import annotations

import time
from collections.abc import Iterator
from uuid import UUID, uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.main import create_app
from backend.tests.helpers import (
    add_confirmed_annotation,
    encode_image,
    make_board_scene,
    mark_kit_published,
    upload_detection_image,
    upload_standard_image,
)
from backend.tests.test_camera import FakeCameraBackend, make_frame, open_session


@pytest.fixture()
def processing_client(tmp_path) -> Iterator[TestClient]:
    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        max_upload_bytes=5_000_000,
        max_image_pixels=2_000_000,
    )
    with TestClient(create_app(settings)) as client:
        yield client


def create_kit(client: TestClient, name: str = "全流程测试套件") -> dict:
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


def submit_processing_job(
    client: TestClient, kit_id: str, payload: dict
) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/processing-jobs", json=payload
    )
    assert response.status_code == 202, response.text
    return response.json()["data"]


def wait_for_job(
    client: TestClient,
    path: str,
    job_id: str,
    timeout: float = 30.0,
) -> dict:
    deadline = time.monotonic() + timeout
    last: dict | None = None
    while time.monotonic() < deadline:
        response = client.get(f"{path}/{job_id}")
        assert response.status_code == 200, response.text
        last = response.json()["data"]
        if last["status"] in ("succeeded", "failed", "cancelled"):
            return last
        time.sleep(0.05)
    raise AssertionError(f"等待任务超时: {last}")


def freeze_template(
    client: TestClient, kit_id: str, preparation_id: str
) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/standard-template",
        json={"preparation_id": preparation_id},
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def submit_detection_job(
    client: TestClient, kit_id: str, payload: dict
) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/detection-jobs", json=payload
    )
    assert response.status_code == 202, response.text
    return response.json()["data"]


def submit_stitching_job(
    client: TestClient, kit_id: str, payload: dict
) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/stitching-jobs", json=payload
    )
    assert response.status_code == 202, response.text
    return response.json()["data"]


def make_overlapping_tiles() -> list[np.ndarray]:
    """把一块 800×600 的板放在 1100×900 画布上，切成四张有重叠的 500×400。"""

    scene, _ = make_board_scene(
        board_width=800,
        board_height=600,
        canvas_width=1100,
        canvas_height=900,
    )
    return [
        scene[y : y + 400, x : x + 500].copy()
        for x, y in ((0, 0), (400, 0), (400, 300), (0, 300))
    ]


def capture_tiles(
    client: TestClient,
    camera_backend: FakeCameraBackend,
    session_id: str,
    tiles: list[np.ndarray],
) -> list[str]:
    capture_ids = []
    for tile in tiles:
        camera_backend.camera.set_frame(tile)
        time.sleep(0.08)
        response = client.post(
            f"/api/v1/camera/sessions/{session_id}/captures", json={}
        )
        assert response.status_code == 201, response.text
        capture_ids.append(response.json()["data"]["capture_id"])
    return capture_ids


def test_processing_records_preparation_and_publish_freezes_template(
    processing_client: TestClient,
) -> None:
    """处理只出矫正结果；模板在发布这一步才冻结，随后才检测。"""

    client = processing_client
    kit = create_kit(client)
    standard = upload_scene(
        client, kit["id"], make_board_scene()[0], "standard.png"
    )

    processing = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit["id"], {"image_id": standard["image"]["id"]}
        )["job_id"],
    )

    assert processing["type"] == "processing"
    assert processing["status"] == "succeeded", processing
    result = processing["result"]
    assert result["source_image_id"] == standard["image"]["id"]
    assert result["width"] > 600
    assert result["height"] > 400
    assert result["board"]["bbox"]
    assert len(result["board"]["contour"]) >= 4
    assert result["quality"]["passed"] is True
    assert result["quality"]["review_required"] is False
    for warning in result["quality"]["warnings"]:
        assert warning["stage"] == "preparation"
    UUID(result["preparation_id"])
    assert client.get(result["rectified_image_url"]).status_code == 200

    # 派生图不进入套件图片列表。
    listing = client.get(f"/api/v1/kits/{kit['id']}/images").json()["data"]
    assert [image["id"] for image in listing] == [standard["image"]["id"]]

    # 处理只记录矫正结果，供标注使用；模板还没冻结。
    preparation = result["standard_preparation"]
    assert preparation["preparation_id"] == result["preparation_id"]
    assert preparation["rectified_image_id"] == result["rectified_image_id"]
    assert preparation["source_image_id"] == standard["image"]["id"]

    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["status"] == "annotating"
    assert detail["standard_image"]["id"] == standard["image"]["id"]
    assert detail["standard_preparation"]["rectified_image_id"] == result["rectified_image_id"]
    assert detail["standard_template"] is None

    # 标注落在矫正图上，然后发布：发布 = 检查 + 冻结 + 转发布态。
    add_confirmed_annotation(client, kit["id"], result["rectified_image_id"])
    published = client.post(f"/api/v1/kits/{kit['id']}/publish")
    assert published.status_code == 200, published.text
    published_detail = published.json()["data"]
    assert published_detail["status"] == "ready"
    template = published_detail["standard_template"]
    assert template["version"] == 1
    assert template["preparation_id"] == result["preparation_id"]
    assert template["source_image_id"] == standard["image"]["id"]
    assert template["rectified_image_id"] == result["rectified_image_id"]

    detection = wait_for_job(
        client,
        "/api/v1/detection-jobs",
        submit_detection_job(
            client,
            kit["id"],
            {"preparation_id": result["preparation_id"]},
        )["job_id"],
    )

    assert detection["status"] == "succeeded", detection
    detected = detection["result"]
    assert detected["template_id"] == template["id"]
    assert detected["preparation_id"] == result["preparation_id"]
    assert detected["rectified_image_id"] == result["rectified_image_id"]
    assert detected["report_file_id"]
    # 标注已确认，评估按模板坐标系逐框比对。
    assert detected["evaluation"]["status"] == "available"
    assert detected["evaluation"]["summary"]["total"] == 1
    assert detected["quality"]["passed"] is True
    assert detected["quality"]["review_required"] is False
    for warning in detected["quality"]["warnings"]:
        assert set(warning) >= {"code", "message", "stage"}
    assert client.get(detected["aligned_image_url"]).status_code == 200
    assert client.get(detected["report_url"]).status_code == 200

    report_response = client.get(
        f"/api/v1/detection-jobs/{detection['id']}/report"
    )
    assert report_response.status_code == 200, report_response.text
    report = report_response.json()["data"]["report"]
    assert report["report_version"] == 1
    assert report["standard_template"]["template_id"] == template["id"]
    assert report["detection"]["job_id"] == detection["id"]
    assert report["evaluation"]["reason"] is None
    assert report["review_required"] is False
    assert report["warnings"] == detected["quality"]["warnings"]
    assert report["artifacts"]["rectified_image_url"] == result["rectified_image_url"]

    # 同一模板再次检测应复用标准板特征；这里用套件内的标准图作为第二张输入。
    fresh = wait_for_job(
        client,
        "/api/v1/detection-jobs",
        submit_detection_job(
            client, kit["id"], {"image_id": standard["image"]["id"]}
        )["job_id"],
    )
    assert fresh["status"] == "succeeded", fresh
    assert fresh["result"]["reference_cache_hit"] is True
    assert fresh["result"]["image_id"] == standard["image"]["id"]


def test_detection_upload_cannot_become_standard_template(
    processing_client: TestClient,
) -> None:
    client = processing_client
    kit = create_kit(client)
    scene, _ = make_board_scene()
    standard = upload_scene(client, kit["id"], scene, "standard.png")
    standard_processing = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit["id"], {"image_id": standard["image"]["id"]}
        )["job_id"],
    )
    assert standard_processing["status"] == "succeeded", standard_processing
    template = freeze_template(
        client, kit["id"], standard_processing["result"]["preparation_id"]
    )["template"]

    detection = upload_detection_image(
        client, kit["id"], data=encode_image(scene), filename="board.png"
    )["image"]
    assert detection["kind"] == "detection_uploaded"

    board_processing = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit["id"], {"image_id": detection["id"]}
        )["job_id"],
    )
    assert board_processing["status"] == "succeeded", board_processing
    # 待测图的处理只是准备检测输入，不记录标准板的处理结果。
    assert board_processing["result"]["standard_preparation"] is None

    rejected = client.post(
        f"/api/v1/kits/{kit['id']}/standard-template",
        json={
            "preparation_id": board_processing["result"]["preparation_id"]
        },
    )
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "standard_source_invalid"

    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_template"]["id"] == template["id"]
    assert detail["standard_image"]["id"] == standard["image"]["id"]

    # 待测上传图仍可作为检测输入（2026-11-15 起检测要求套件已发布）。
    mark_kit_published(client, kit["id"])
    detection_job = wait_for_job(
        client,
        "/api/v1/detection-jobs",
        submit_detection_job(
            client, kit["id"], {"image_id": detection["id"]}
        )["job_id"],
    )
    assert detection_job["status"] == "succeeded", detection_job
    assert detection_job["result"]["image_id"] == detection["id"]


def test_publish_blocks_annotations_outside_rectified_image(
    processing_client: TestClient,
) -> None:
    """标注必须落在冻结基准的坐标系里，否则评测会整批跳过。

    旧前端流程（先标注、发布时才冻结模板）正好会踩到这里，所以发布检查
    要把它拦下来，并提示先完成板面处理。
    """

    client = processing_client
    kit = create_kit(client)
    standard = upload_scene(
        client, kit["id"], make_board_scene()[0], "standard.png"
    )
    processing = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit["id"], {"image_id": standard["image"]["id"]}
        )["job_id"],
    )
    assert processing["status"] == "succeeded", processing
    rectified_image_id = processing["result"]["rectified_image_id"]

    # 在标准原图（而不是矫正图）上标注，坐标系对不上。
    misplaced = add_confirmed_annotation(
        client, kit["id"], standard["image"]["id"]
    )

    blocked = client.post(f"/api/v1/kits/{kit['id']}/publish")
    assert blocked.status_code == 409
    blocking = {
        issue["code"]
        for issue in blocked.json()["error"]["details"]["blocking_issues"]
    }
    assert blocking == {"annotations_not_in_template_coordinates"}

    # 删掉错位标注、改在矫正图上标注后即可发布。
    deleted = client.delete(
        f"/api/v1/kits/{kit['id']}/annotations/{misplaced['id']}"
    )
    assert deleted.status_code == 200, deleted.text
    add_confirmed_annotation(client, kit["id"], rectified_image_id)

    published = client.post(f"/api/v1/kits/{kit['id']}/publish")
    assert published.status_code == 200, published.text
    assert published.json()["data"]["status"] == "ready"


def test_auto_annotation_uses_preparation_before_publish(
    processing_client: TestClient,
) -> None:
    """未发布时自动标注必须落在 standard_preparation 的矫正图上。"""

    from backend.tests.test_standard_setup import FakeDetector, make_boxes

    client = processing_client
    client.app.state.container.annotation_service.detector = FakeDetector(
        make_boxes(2)
    )
    kit = create_kit(client)
    standard = upload_scene(
        client, kit["id"], make_board_scene()[0], "standard.png"
    )
    processing = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit["id"], {"image_id": standard["image"]["id"]}
        )["job_id"],
    )
    assert processing["status"] == "succeeded", processing
    rectified_image_id = processing["result"]["standard_preparation"][
        "rectified_image_id"
    ]

    created = client.post(f"/api/v1/kits/{kit['id']}/annotations/auto", json={})
    assert created.status_code == 202, created.text
    annotation = wait_for_job(
        client, "/api/v1/jobs", created.json()["data"]["job_id"]
    )

    assert annotation["status"] == "succeeded", annotation
    assert annotation["result"]["image_id"] == rectified_image_id
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_template"] is None


def test_manual_freeze_syncs_standard_preparation(
    processing_client: TestClient,
) -> None:
    """手动重冻结后，套件坐标系必须跟模板一致，不能留着旧的 preparation。"""

    client = processing_client
    kit = create_kit(client)
    standard = upload_scene(
        client, kit["id"], make_board_scene()[0], "standard.png"
    )

    first = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit["id"], {"image_id": standard["image"]["id"]}
        )["job_id"],
    )
    assert first["status"] == "succeeded", first
    first_preparation = first["result"]["preparation_id"]
    frozen = client.post(
        f"/api/v1/kits/{kit['id']}/standard-template",
        json={"preparation_id": first_preparation},
    )
    assert frozen.status_code == 201, frozen.text

    second = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit["id"], {"image_id": standard["image"]["id"]}
        )["job_id"],
    )
    assert second["status"] == "succeeded", second
    second_preparation = second["result"]["preparation_id"]
    assert second_preparation != first_preparation

    # 手动切回第一份 preparation，套件坐标系必须跟着回退。
    back = client.post(
        f"/api/v1/kits/{kit['id']}/standard-template",
        json={"preparation_id": first_preparation},
    )
    assert back.status_code == 201, back.text
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_preparation"]["preparation_id"] == first_preparation
    assert detail["standard_template"]["preparation_id"] == first_preparation


def test_reprocessing_standard_invalidates_old_template(
    processing_client: TestClient,
) -> None:
    """重新处理标准图后坐标系变了，旧模板必须失效，不能静默复用。"""

    client = processing_client
    kit = create_kit(client)
    standard = upload_scene(
        client, kit["id"], make_board_scene()[0], "standard.png"
    )

    first = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit["id"], {"image_id": standard["image"]["id"]}
        )["job_id"],
    )
    assert first["status"] == "succeeded", first
    frozen = client.post(
        f"/api/v1/kits/{kit['id']}/standard-template",
        json={"preparation_id": first["result"]["preparation_id"]},
    )
    assert frozen.status_code == 201, frozen.text
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_template"] is not None

    second = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit["id"], {"image_id": standard["image"]["id"]}
        )["job_id"],
    )
    assert second["status"] == "succeeded", second

    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_template"] is None
    assert (
        detail["standard_preparation"]["preparation_id"]
        == second["result"]["preparation_id"]
    )


def test_published_kit_rejects_standard_reprocessing(
    processing_client: TestClient,
) -> None:
    """已发布套件不能重新处理标准图：会改写标注坐标系，必须先下线。"""

    client = processing_client
    kit = create_kit(client)
    standard = upload_scene(
        client, kit["id"], make_board_scene()[0], "standard.png"
    )
    processing = wait_for_job(
        client,
        "/api/v1/processing-jobs",
        submit_processing_job(
            client, kit["id"], {"image_id": standard["image"]["id"]}
        )["job_id"],
    )
    assert processing["status"] == "succeeded", processing
    add_confirmed_annotation(
        client, kit["id"], processing["result"]["rectified_image_id"]
    )
    assert client.post(f"/api/v1/kits/{kit['id']}/publish").status_code == 200

    response = client.post(
        f"/api/v1/kits/{kit['id']}/processing-jobs",
        json={"image_id": standard["image"]["id"]},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "kit_published_locked"


@pytest.mark.skip(
    reason="拼接已从产品流程摘除（2026-11-14），拼接实现保留在 stitching_jobs.py"
)
def test_processing_from_captures_stitches_before_extracting(
    tmp_path,
) -> None:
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
        session_id = open_session(client)["session_id"]

        capture_ids = capture_tiles(
            client, camera_backend, session_id, make_overlapping_tiles()
        )

        processing = wait_for_job(
            client,
            "/api/v1/processing-jobs",
            submit_processing_job(
                client, kit["id"], {"capture_ids": capture_ids}
            )["job_id"],
        )

        assert processing["status"] == "succeeded", processing
        result = processing["result"]
        assert result["standard_preparation"] is None
        assert result["stitched_image_id"]
        assert result["stitched_image_url"]
        assert client.get(result["stitched_image_url"]).status_code == 200
        assert result["stitching_quality_report_url"]
        for warning in result["quality"]["stitching"]["warnings"]:
            assert warning["stage"] == "stitching"
        quality_report = client.get(
            result["stitching_quality_report_url"]
        ).json()
        assert quality_report["capture_ids"] == capture_ids
        assert len(quality_report["pairs"]) == 3

        listing = client.get(f"/api/v1/kits/{kit['id']}/images").json()["data"]
        assert [image["kind"] for image in listing] == ["standard_stitched"]
        assert listing[0]["id"] == result["stitched_image_id"]

        frozen = freeze_template(client, kit["id"], result["preparation_id"])
        assert frozen["template"]["source_image_id"] == result["stitched_image_id"]
        assert frozen["image"]["kind"] == "standard_stitched"


@pytest.mark.skip(
    reason="拼接已从产品流程摘除（2026-11-14），拼接实现保留在 stitching_jobs.py"
)
def test_processing_from_stitched_image_matches_capture_path(tmp_path) -> None:
    """阶段 C：image_id（先拼接）与 capture_ids（拼接+处理一步）结果必须一致。

    两条路径最终都调用 ``PreparationService.prepare``，唯一差别是前者读取
    拼接产物（JPEG q95）再提取，后者直接用内存拼接图。JPEG 往返会改变边缘
    像素，因此验收口径是“语义一致”而不是像素相同：

    - 拼接图本身逐字节一致（拼接是确定性的）；
    - 矫正尺寸、角度、分割通道、面积比、实心度、quad 在实测容差内。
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
        session_id = open_session(client)["session_id"]
        capture_ids = capture_tiles(
            client, camera_backend, session_id, make_overlapping_tiles()
        )

        stitching = wait_for_job(
            client,
            "/api/v1/stitching-jobs",
            submit_stitching_job(
                client, kit["id"], {"capture_ids": capture_ids}
            )["job_id"],
        )
        assert stitching["status"] == "succeeded", stitching
        stitched_image_id = stitching["result"]["image_id"]

        via_image = wait_for_job(
            client,
            "/api/v1/processing-jobs",
            submit_processing_job(
                client, kit["id"], {"image_id": stitched_image_id}
            )["job_id"],
        )
        via_captures = wait_for_job(
            client,
            "/api/v1/processing-jobs",
            submit_processing_job(
                client, kit["id"], {"capture_ids": capture_ids}
            )["job_id"],
        )

        assert via_image["status"] == "succeeded", via_image
        assert via_captures["status"] == "succeeded", via_captures
        image_result = via_image["result"]
        capture_result = via_captures["result"]

        assert image_result["source_image_id"] == stitched_image_id
        assert image_result["stitched_image_id"] is None
        assert capture_result["stitched_image_id"]
        assert capture_result["stitched_image_id"] != stitched_image_id

        # 拼接确定性：两次独立拼接的输出逐字节一致。
        first = client.get(image_result["source_image_url"])
        second = client.get(capture_result["stitched_image_url"])
        assert first.status_code == 200
        assert second.status_code == 200
        assert first.content == second.content

        # 合成锐边场景实测：尺寸差 ≤5px、角度差 0、实心度差 0.0069；
        # 真实六会话实测：角度差 ≤0.16°、quad 差 ≤5.41px、面积比差 ≤0.0003。
        # 下面门槛在实测基础上留余量，不放宽到失去判别力。
        assert abs(image_result["width"] - capture_result["width"]) <= 8
        assert abs(image_result["height"] - capture_result["height"]) <= 8
        board_image = image_result["board"]
        board_capture = capture_result["board"]
        assert (
            abs(board_image["angle"] - board_capture["angle"]) <= 0.3
        )
        quality_image = board_image["quality"]
        quality_capture = board_capture["quality"]
        assert (
            quality_image["segmentation_channel"]
            == quality_capture["segmentation_channel"]
        )
        assert (
            abs(quality_image["area_ratio"] - quality_capture["area_ratio"])
            <= 0.01
        )
        assert (
            abs(quality_image["solidity"] - quality_capture["solidity"])
            <= 0.01
        )
        quad_delta = np.abs(
            np.asarray(board_image["quad"], dtype=np.float32)
            - np.asarray(board_capture["quad"], dtype=np.float32)
        )
        assert float(quad_delta.max()) <= 8.0
        assert image_result["quality"]["passed"] is True
        assert capture_result["quality"]["passed"] is True
        for url in (
            image_result["rectified_image_url"],
            capture_result["rectified_image_url"],
        ):
            assert client.get(url).status_code == 200


def test_processing_and_detection_requests_are_validated(
    processing_client: TestClient,
) -> None:
    client = processing_client
    kit = create_kit(client)
    standard = upload_scene(client, kit["id"], make_board_scene()[0], "standard.png")

    both = client.post(
        f"/api/v1/kits/{kit['id']}/processing-jobs",
        json={
            "image_id": standard["image"]["id"],
            "capture_ids": [str(uuid4()), str(uuid4())],
        },
    )
    assert both.status_code == 422
    assert both.json()["error"]["code"] == "validation_error"

    neither = client.post(
        f"/api/v1/kits/{kit['id']}/processing-jobs", json={}
    )
    assert neither.status_code == 422
    assert neither.json()["error"]["code"] == "validation_error"

    malformed = client.post(
        f"/api/v1/kits/{kit['id']}/processing-jobs",
        json={"image_id": "not-a-uuid"},
    )
    assert malformed.status_code == 422
    assert malformed.json()["error"]["code"] == "validation_error"

    hidden = client.post(
        f"/api/v1/kits/{kit['id']}/processing-jobs",
        json={"image_id": str(uuid4())},
    )
    assert hidden.status_code == 404
    assert hidden.json()["error"]["code"] == "file_not_found"

    missing_preparation = client.post(
        f"/api/v1/kits/{kit['id']}/standard-template",
        json={"preparation_id": str(uuid4())},
    )
    assert missing_preparation.status_code == 404
    assert missing_preparation.json()["error"]["code"] == "preparation_not_found"

    no_source = client.post(
        f"/api/v1/kits/{kit['id']}/detection-jobs", json={}
    )
    assert no_source.status_code == 422
    assert no_source.json()["error"]["code"] == "validation_error"

    missing_job = client.get(f"/api/v1/processing-jobs/{uuid4()}")
    assert missing_job.status_code == 404
    assert missing_job.json()["error"]["code"] == "job_not_found"

    unknown_report = client.get(
        f"/api/v1/detection-jobs/{uuid4()}/report"
    )
    assert unknown_report.status_code == 404
    assert unknown_report.json()["error"]["code"] == "job_not_found"


def test_marginal_alignment_marks_detection_for_manual_review(tmp_path) -> None:
    """内点比例落在通过线与稳定线之间时，结果仍可用但必须标记人工复核。"""

    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        max_upload_bytes=5_000_000,
        max_image_pixels=2_000_000,
        # 把稳定线抬到不可达，让正常对齐落进灰区。
        align_review_inlier_ratio=1.01,
    )
    with TestClient(create_app(settings)) as client:
        kit = create_kit(client)
        standard = upload_scene(
            client, kit["id"], make_board_scene()[0], "standard.png"
        )
        processing = wait_for_job(
            client,
            "/api/v1/processing-jobs",
            submit_processing_job(
                client, kit["id"], {"image_id": standard["image"]["id"]}
            )["job_id"],
        )
        assert processing["status"] == "succeeded", processing
        freeze_template(client, kit["id"], processing["result"]["preparation_id"])

        # 2026-11-15 起检测要求套件已发布。
        mark_kit_published(client, kit["id"])
        detection = wait_for_job(
            client,
            "/api/v1/detection-jobs",
            submit_detection_job(
                client,
                kit["id"],
                {"preparation_id": processing["result"]["preparation_id"]},
            )["job_id"],
        )

        assert detection["status"] == "succeeded", detection
        quality = detection["result"]["quality"]
        assert quality["passed"] is True
        assert quality["review_required"] is True
        warning = next(
            item
            for item in quality["warnings"]
            if item["code"] == "align_marginally_stable"
        )
        assert warning["stage"] == "alignment"
        assert quality["alignment"]["stability_runs"] == 3

        report = client.get(
            f"/api/v1/detection-jobs/{detection['id']}/report"
        ).json()["data"]["report"]
        assert report["review_required"] is True
