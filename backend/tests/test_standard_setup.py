"""标准图主流程：直传 → 板面处理 → 冻结模板 → 自动标注。

直传不会自动跑后三步（见 ``POST /kits/{id}/standard-image`` 的约定），
由前端显式串起来；这里按同样的顺序走一遍，覆盖每一步与换图清理。
"""

from __future__ import annotations

import time
from collections.abc import Iterator

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.main import create_app
from backend.tests.helpers import (
    create_kit,
    encode_image,
    make_board_scene,
    upload_standard_image,
)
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


def upload_standard(
    client: TestClient, kit_id: str, *, angle: float = 0.0
) -> dict:
    """直传标准图；自动标注关掉，三步由下面的 helper 显式串。"""

    return upload_standard_image(
        client,
        kit_id,
        data=encode_image(make_board_scene(angle=angle)[0]),
        auto_annotate=False,
    )["image"]


def run_processing(
    client: TestClient, kit_id: str, image_id: str
) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/processing-jobs", json={"image_id": image_id}
    )
    assert response.status_code == 202, response.text
    return wait_for_job(client, response.json()["data"]["job_id"])


def freeze_template(
    client: TestClient, kit_id: str, preparation_id: str
) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/standard-template",
        json={"preparation_id": preparation_id},
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def start_auto_annotation(client: TestClient, kit_id: str) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/annotations/auto", json={}
    )
    assert response.status_code == 202, response.text
    return wait_for_job(client, response.json()["data"]["job_id"])


def test_standard_setup_runs_processing_template_and_annotation(
    client: TestClient,
) -> None:
    client.app.state.container.annotation_service.detector = FakeDetector(
        make_boxes(2)
    )
    kit = create_kit(client)

    image = upload_standard(client, kit["id"])
    processing = run_processing(client, kit["id"], image["id"])
    assert processing["status"] == "succeeded", processing

    frozen = freeze_template(
        client, kit["id"], processing["result"]["preparation_id"]
    )
    template = frozen["template"]
    assert template["id"]
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_template"]["id"] == template["id"]

    annotation = start_auto_annotation(client, kit["id"])
    assert annotation["status"] == "succeeded", annotation
    assert annotation["result"]["created"] == 2
    # 自动标注默认落在模板矫正图上，评估才认这些框。
    assert annotation["result"]["image_id"] == detail["standard_template"][
        "rectified_image_id"
    ]


def test_replacing_standard_image_purges_old_derivatives(
    client: TestClient,
) -> None:
    """换标准图：旧模板的矫正图、标注、模型结果一并清掉，旧图进回收站。"""

    client.app.state.container.annotation_service.detector = FakeDetector(
        make_boxes(2)
    )
    kit = create_kit(client)
    container = client.app.state.container

    first_image = upload_standard(client, kit["id"])
    first_job = run_processing(client, kit["id"], first_image["id"])
    freeze_template(client, kit["id"], first_job["result"]["preparation_id"])
    assert start_auto_annotation(client, kit["id"])["status"] == "succeeded"

    old_source_id = first_job["result"]["source_image_id"]
    old_rectified_id = first_job["result"]["rectified_image_id"]
    old_preparations = {
        record["id"] for record in container.kit_store.list_preparations(kit["id"])
    }
    assert old_preparations
    assert container.kit_store.list_annotations(kit["id"])
    assert container.registry.get(old_rectified_id) is not None

    second_image = upload_standard(client, kit["id"], angle=6.0)
    second_job = run_processing(client, kit["id"], second_image["id"])
    assert second_job["status"] == "succeeded", second_job
    freeze_template(client, kit["id"], second_job["result"]["preparation_id"])
    assert start_auto_annotation(client, kit["id"])["status"] == "succeeded"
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


def test_template_freezes_when_model_unavailable(
    client: TestClient,
) -> None:
    client.app.state.container.annotation_service.detector = FakeDetector(
        available=False
    )
    kit = create_kit(client)

    image = upload_standard(client, kit["id"])
    processing = run_processing(client, kit["id"], image["id"])
    assert processing["status"] == "succeeded", processing

    # 板面处理已经成功，模板照常冻结；只有自动标注这一步报模型不可用。
    frozen = freeze_template(
        client, kit["id"], processing["result"]["preparation_id"]
    )
    assert frozen["template"]["id"]

    response = client.post(
        f"/api/v1/kits/{kit['id']}/annotations/auto", json={}
    )
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "model_not_ready"


def test_processing_failure_leaves_no_template(
    client: TestClient,
) -> None:
    client.app.state.container.annotation_service.detector = FakeDetector(
        make_boxes(1)
    )
    kit = create_kit(client)

    # 纯色图提不出板面，第一步就失败，不该留下模板。
    image = upload_standard_image(
        client,
        kit["id"],
        data=encode_image(np.zeros((900, 1100, 3), dtype="uint8")),
        filename="blank.png",
        auto_annotate=False,
    )["image"]

    job = run_processing(client, kit["id"], image["id"])
    assert job["status"] == "failed", job

    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_template"] is None
