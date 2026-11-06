"""标准图自动链：分配成功后自动跑「板面处理 → 冻结模板 → 自动标注」。"""

from __future__ import annotations

import time
from collections.abc import Iterator

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.main import create_app
from backend.tests.helpers import create_kit, encode_image, make_board_scene
from backend.vision.detector import DetectedBox


class FakeDetector:
    name = "fake"

    def __init__(
        self, boxes: list[DetectedBox] | None = None, *, available: bool = True
    ) -> None:
        self.boxes = boxes or []
        self._available = available

    def available(self) -> bool:
        return self._available

    def detect(self, image) -> list[DetectedBox]:
        assert image is not None
        return list(self.boxes)


def make_boxes(count: int = 2) -> list[DetectedBox]:
    return [
        DetectedBox(
            class_id=index,
            class_name="ComponentBody",
            confidence=0.9 - index * 0.1,
            x1=20 + index * 40,
            y1=20,
            x2=60 + index * 40,
            y2=60,
        )
        for index in range(count)
    ]


@pytest.fixture()
def client(tmp_path) -> Iterator[TestClient]:
    # 板面提取需要够大的合成板图，默认 fixture 的像素上限放不下。
    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        max_upload_bytes=5_000_000,
        max_image_pixels=2_000_000,
    )
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def wait_for_job(
    client: TestClient, job_id: str, timeout: float = 30.0
) -> dict:
    deadline = time.monotonic() + timeout
    last: dict | None = None
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/jobs/{job_id}")
        assert response.status_code == 200, response.text
        last = response.json()["data"]
        if last["status"] in ("succeeded", "failed", "cancelled"):
            return last
        time.sleep(0.02)
    raise AssertionError(f"等待任务超时: {last}")


def upload_to_pool(
    client: TestClient, data: bytes, *, filename: str = "standard.png"
) -> str:
    uploaded = client.post(
        "/api/v1/inbox/images",
        files={"file": (filename, data, "image/png")},
        data={"intended_role": "standard"},
    )
    assert uploaded.status_code == 201, uploaded.text
    return uploaded.json()["data"]["image"]["file_id"]


def assign_standard_image(
    client: TestClient, kit_id: str, *, angle: float = 0.0
) -> dict:
    """走产品主流程：先传进标准池，再分配给套件。"""

    file_id = upload_to_pool(
        client, encode_image(make_board_scene(angle=angle)[0])
    )
    assigned = client.post(
        f"/api/v1/kits/{kit_id}/inbox-images",
        json={"image_ids": [file_id], "role": "standard"},
    )
    assert assigned.status_code == 201, assigned.text
    return assigned.json()["data"]


def test_assigning_standard_image_runs_full_auto_chain(
    client: TestClient,
) -> None:
    client.app.state.container.annotation_service.detector = FakeDetector(
        make_boxes(2)
    )
    kit = create_kit(client)

    assigned = assign_standard_image(client, kit["id"])

    setup = assigned["auto_setup"]
    assert setup["error"] is None, setup
    assert setup["processing_job_id"]

    processing = wait_for_job(client, setup["processing_job_id"])
    assert processing["status"] == "succeeded", processing
    chain = processing["result"]["auto_setup"]
    assert chain["error"] is None, chain
    assert chain["template_id"]
    assert chain["annotation_job_id"]

    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_template"]["id"] == chain["template_id"]

    annotation = wait_for_job(client, chain["annotation_job_id"])
    assert annotation["status"] == "succeeded", annotation
    assert annotation["result"]["created"] == 2
    # 自动标注落在模板矫正图上，评估才认这些框。
    assert annotation["result"]["image_id"] == detail["standard_template"][
        "rectified_image_id"
    ]


def test_replacing_standard_image_purges_old_derivatives(
    client: TestClient,
) -> None:
    """换标准图：旧模板的矫正图、标注、模型结果一并清掉，旧图本身留下。"""

    client.app.state.container.annotation_service.detector = FakeDetector(
        make_boxes(2)
    )
    kit = create_kit(client)
    container = client.app.state.container

    first = assign_standard_image(client, kit["id"])
    first_job = wait_for_job(client, first["auto_setup"]["processing_job_id"])
    first_chain = first_job["result"]["auto_setup"]
    assert wait_for_job(client, first_chain["annotation_job_id"])[
        "status"
    ] == "succeeded"

    old_source_id = first_job["result"]["source_image_id"]
    old_rectified_id = first_job["result"]["rectified_image_id"]
    old_preparations = {
        record["id"] for record in container.kit_store.list_preparations(kit["id"])
    }
    assert old_preparations
    assert container.kit_store.list_annotations(kit["id"])
    assert container.registry.get(old_rectified_id) is not None

    second = assign_standard_image(client, kit["id"], angle=6.0)
    second_job = wait_for_job(client, second["auto_setup"]["processing_job_id"])
    assert second_job["status"] == "succeeded", second_job
    second_chain = second_job["result"]["auto_setup"]
    assert wait_for_job(client, second_chain["annotation_job_id"])[
        "status"
    ] == "succeeded"
    new_rectified_id = second_job["result"]["rectified_image_id"]

    # 旧板面处理记录与旧矫正图都没了，磁盘文件也登记注销。
    preparations = container.kit_store.list_preparations(kit["id"])
    assert {
        record["id"] for record in preparations
    }.isdisjoint(old_preparations)
    assert container.registry.get(old_rectified_id) is None

    # 标注只剩新模板矫正图上的那批。
    annotations = container.kit_store.list_annotations(kit["id"])
    assert annotations
    assert {record["image_id"] for record in annotations} == {new_rectified_id}

    # 旧标准图不算派生数据，也不在套件里堆着：进图片回收站等保留期。
    image_ids = {
        image["id"] for image in container.kit_store.list_images(kit["id"])
    }
    assert old_source_id not in image_ids
    trash = client.get(
        f"/api/v1/kits/{kit['id']}/images/trash",
        params={"kind": "standard"},
    ).json()["data"]
    assert old_source_id in {entry["image_id"] for entry in trash}


def test_auto_chain_keeps_template_when_model_unavailable(
    client: TestClient,
) -> None:
    client.app.state.container.annotation_service.detector = FakeDetector(
        available=False
    )
    kit = create_kit(client)

    assigned = assign_standard_image(client, kit["id"])
    processing = wait_for_job(client, assigned["auto_setup"]["processing_job_id"])

    assert processing["status"] == "succeeded", processing
    chain = processing["result"]["auto_setup"]
    # 板面处理已经成功，模板照常冻结，只是标注这一步跳过并回报原因。
    assert chain["template_id"]
    assert chain["annotation_job_id"] is None
    assert chain["error"]["code"] == "model_not_ready"


def test_auto_chain_stops_when_board_processing_fails(
    client: TestClient,
) -> None:
    client.app.state.container.annotation_service.detector = FakeDetector(
        make_boxes(1)
    )
    kit = create_kit(client)

    # 纯色图提不出板面，自动链在第一环就失败，不该留下模板。
    file_id = upload_to_pool(
        client,
        encode_image(np.zeros((900, 1100, 3), dtype="uint8")),
        filename="blank.png",
    )
    assigned = client.post(
        f"/api/v1/kits/{kit['id']}/inbox-images",
        json={"image_ids": [file_id], "role": "standard"},
    )
    assert assigned.status_code == 201, assigned.text

    job = wait_for_job(client, assigned.json()["data"]["auto_setup"]["processing_job_id"])
    assert job["status"] == "failed", job

    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_template"] is None
