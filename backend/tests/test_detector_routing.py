"""自动标注按图片来源路由 A/B 组模型的测试。

规则：电脑摄像头拍照 → A 组；本地/扫码 → B 组；A 不可用回退 B。
来源只写内部记录，不进 API 响应，前端无感。
"""

from __future__ import annotations

import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.main import create_app
from backend.services.image_service import (
    IMAGE_ORIGIN_CAMERA,
    IMAGE_ORIGIN_QR,
    IMAGE_ORIGIN_UPLOAD,
)
from backend.tests.helpers import (
    create_kit,
    encode_image,
    make_board_scene,
    make_image,
    upload_standard_image,
)
from backend.utils.time import now_iso
from backend.vision.detector import DetectedBox, DetectorError


class FakeDetector:
    name = "fake"

    def __init__(
        self,
        name: str = "fake",
        boxes: list[DetectedBox] | None = None,
        *,
        available: bool = True,
        error: Exception | None = None,
    ) -> None:
        self.name = name
        self.boxes = boxes or []
        self._available = available
        self.error = error
        self.calls = 0

    def available(self) -> bool:
        return self._available

    def detect(self, image) -> list[DetectedBox]:
        self.calls += 1
        assert image is not None
        if self.error is not None:
            raise self.error
        return list(self.boxes)


@pytest.fixture()
def big_client(tmp_path) -> TestClient:
    """板面提取测试需要更大的分辨率上限。"""

    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        max_upload_bytes=5_000_000,
        max_image_pixels=2_000_000,
        job_worker_count=1,
    )
    with TestClient(create_app(settings)) as client:
        yield client


def _images(client: TestClient, kit_id: str) -> list[dict]:
    """读内部记录：origin 不进 API 响应，前端看不到。"""

    return client.app.state.container.kit_store.list_images(kit_id)


def _register_file(client: TestClient, data: bytes) -> str:
    """模拟电脑摄像头拍照后的 file_registry 登记。"""

    container = client.app.state.container
    file_id = str(uuid4())
    relative = f"tmp/{file_id}.png"
    path = container.settings.data_dir / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    container.registry.register(
        {
            "file_id": file_id,
            "kit_id": None,
            "relative_path": relative,
            "content_type": "image/png",
            "original_filename": "capture.png",
            "created_at": now_iso(),
        }
    )
    return file_id


def _wait_job(client: TestClient, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    last: dict | None = None
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/jobs/{job_id}")
        assert response.status_code == 200, response.text
        last = response.json()["data"]
        if last["status"] in ("succeeded", "failed", "cancelled"):
            return last
        time.sleep(0.02)
    raise AssertionError(f"等待自动标注任务超时: {last}")


def _run_auto(client: TestClient, kit_id: str, image_id: str) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/annotations/auto",
        json={"image_id": image_id, "replace_existing_candidates": False},
    )
    assert response.status_code == 202, response.text
    return _wait_job(client, response.json()["data"]["job_id"])


def _route(
    client: TestClient,
    *,
    detector_a: FakeDetector,
    detector_b: FakeDetector,
) -> None:
    service = client.app.state.container.annotation_service
    service.detector = detector_b
    service.detector_alt = detector_a
    service.route_by_origin = True


# ---------------- 来源标记 ----------------

def test_local_upload_records_upload_origin(client: TestClient) -> None:
    kit = create_kit(client)
    upload_standard_image(client, kit["id"], auto_annotate=False)

    assert _images(client, kit["id"])[0]["origin"] == IMAGE_ORIGIN_UPLOAD


def test_qr_upload_records_qr_origin(client: TestClient) -> None:
    kit = create_kit(client)
    session = client.post(
        f"/api/v1/kits/{kit['id']}/capture-sessions",
        json={"role": "standard"},
    )
    assert session.status_code == 201, session.text
    token = session.json()["data"]["token"]

    response = client.post(
        f"/api/v1/capture/{token}/images",
        files={"file": ("scan.png", make_image(), "image/png")},
    )
    assert response.status_code == 201, response.text

    assert _images(client, kit["id"])[0]["origin"] == IMAGE_ORIGIN_QR


def test_camera_from_file_records_camera_origin(client: TestClient) -> None:
    kit = create_kit(client)
    file_id = _register_file(client, make_image())

    response = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image/from-file",
        json={"file_id": file_id, "auto_annotate": False},
    )
    assert response.status_code == 201, response.text

    assert _images(client, kit["id"])[0]["origin"] == IMAGE_ORIGIN_CAMERA


# ---------------- 矫正图继承来源 ----------------

def test_rectified_origin_resolved_via_source_image(
    big_client: TestClient,
) -> None:
    """kit 的 standard_preparation 是精简指针，来源要靠 source_image_id 反查。"""

    kit = create_kit(big_client)
    scene, _ = make_board_scene()
    file_id = _register_file(big_client, encode_image(scene))
    imported = big_client.post(
        f"/api/v1/kits/{kit['id']}/standard-image/from-file",
        json={"file_id": file_id, "auto_annotate": False},
    )
    assert imported.status_code == 201, imported.text
    image = imported.json()["data"]["image"]

    container = big_client.app.state.container
    preparation = container.preparation_service.prepare_from_image_id(
        kit["id"], image["id"]
    )
    kit_data = container.kit_service.get(kit["id"])
    # 与 kit_service 写入的指针一致：只有 id 字段，没有 source_origin。
    kit_data["standard_preparation"] = {
        "preparation_id": preparation.id,
        "source_image_id": image["id"],
        "rectified_image_id": preparation.record["rectified_image_id"],
    }
    origin = container.annotation_service._origin_for_image(
        kit_data, preparation.record["rectified_image_id"]
    )
    assert origin == IMAGE_ORIGIN_CAMERA


def test_rectified_and_template_keep_camera_origin(big_client: TestClient) -> None:
    kit = create_kit(big_client)
    scene, _ = make_board_scene()
    file_id = _register_file(big_client, encode_image(scene))
    imported = big_client.post(
        f"/api/v1/kits/{kit['id']}/standard-image/from-file",
        json={"file_id": file_id, "auto_annotate": False},
    )
    assert imported.status_code == 201, imported.text
    image_id = imported.json()["data"]["image"]["id"]

    container = big_client.app.state.container
    preparation = container.preparation_service.prepare_from_image_id(
        kit["id"], image_id
    )
    assert preparation.record["source_origin"] == IMAGE_ORIGIN_CAMERA

    template = container.template_service.freeze(kit["id"], preparation.id)
    assert template["source_origin"] == IMAGE_ORIGIN_CAMERA


# ---------------- 自动标注路由 ----------------

def test_auto_annotation_uses_a_for_camera_origin(client: TestClient) -> None:
    kit = create_kit(client)
    file_id = _register_file(client, make_image())
    imported = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image/from-file",
        json={"file_id": file_id, "auto_annotate": False},
    )
    assert imported.status_code == 201, imported.text
    image = imported.json()["data"]["image"]

    detector_b = FakeDetector("fake_b")
    detector_a = FakeDetector(
        "fake_a",
        boxes=[
            DetectedBox(
                class_id=1,
                class_name="ComponentBody",
                confidence=0.9,
                x1=8,
                y1=6,
                x2=32,
                y2=24,
            )
        ],
    )
    _route(client, detector_a=detector_a, detector_b=detector_b)

    job = _run_auto(client, kit["id"], image["id"])

    assert job["status"] == "succeeded", job
    assert detector_a.calls == 1
    assert detector_b.calls == 0


def test_auto_annotation_keeps_upload_origin_on_b(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]

    detector_a = FakeDetector("fake_a")
    detector_b = FakeDetector("fake_b")
    _route(client, detector_a=detector_a, detector_b=detector_b)

    job = _run_auto(client, kit["id"], image["id"])

    assert job["status"] == "succeeded", job
    assert detector_b.calls == 1
    assert detector_a.calls == 0


def test_auto_annotation_falls_back_to_b_when_a_unavailable(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    file_id = _register_file(client, make_image())
    imported = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image/from-file",
        json={"file_id": file_id, "auto_annotate": False},
    )
    assert imported.status_code == 201, imported.text
    image = imported.json()["data"]["image"]

    detector_a = FakeDetector("fake_a", available=False)
    detector_b = FakeDetector("fake_b")
    _route(client, detector_a=detector_a, detector_b=detector_b)

    job = _run_auto(client, kit["id"], image["id"])

    assert job["status"] == "succeeded", job
    assert detector_b.calls == 1
    assert detector_a.calls == 0


def test_auto_annotation_falls_back_when_a_inference_fails(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    file_id = _register_file(client, make_image())
    imported = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image/from-file",
        json={"file_id": file_id, "auto_annotate": False},
    )
    assert imported.status_code == 201, imported.text
    image = imported.json()["data"]["image"]

    detector_a = FakeDetector(
        "fake_a", error=DetectorError("A 组推理异常")
    )
    detector_b = FakeDetector("fake_b")
    _route(client, detector_a=detector_a, detector_b=detector_b)

    job = _run_auto(client, kit["id"], image["id"])

    assert job["status"] == "succeeded", job
    assert detector_a.calls == 1
    assert detector_b.calls == 1
