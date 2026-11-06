from __future__ import annotations

import time

from fastapi.testclient import TestClient

from backend.tests.helpers import create_kit, make_image, upload_standard_image
from backend.vision.detector import DetectedBox


class FakeDetector:
    """不加载真实权重；只验证快照内容与接口契约。"""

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
            class_name="SolderJoint" if index % 2 == 0 else "ComponentBody",
            confidence=0.9 - index * 0.1,
            x1=4 + index * 12,
            y1=4,
            x2=24 + index * 12,
            y2=20,
        )
        for index in range(count)
    ]


def wait_for_job(
    client: TestClient, job_id: str, timeout: float = 10.0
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
    raise AssertionError(f"等待自动标注任务超时: {last}")


def run_auto_annotation(client: TestClient, kit_id: str, image_id: str) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/annotations/auto",
        json={"image_id": image_id, "replace_existing_candidates": False},
    )
    assert response.status_code == 202, response.text
    job = wait_for_job(client, response.json()["data"]["job_id"])
    assert job["status"] == "succeeded", job
    return job


def get_model_result(client: TestClient, kit_id: str, image_id: str):
    return client.get(
        f"/api/v1/kits/{kit_id}/model-result", params={"image_id": image_id}
    )


def test_model_result_saved_after_auto_annotation(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    client.app.state.container.annotation_service.detector = FakeDetector(make_boxes(2))

    run_auto_annotation(client, kit["id"], image["id"])

    response = get_model_result(client, kit["id"], image["id"])
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["image_id"] == image["id"]
    assert data["annotations_count"] == 2
    assert data["model"] == {"name": "fake", "class_count": 2}
    assert data["generated_at"]

    image_response = client.get(data["image_url"])
    assert image_response.status_code == 200, image_response.text
    assert image_response.headers["content-type"] == "image/jpeg"
    assert len(image_response.content) > 0


def test_model_result_not_found_before_auto_annotation(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    client.app.state.container.annotation_service.detector = FakeDetector(make_boxes())

    response = get_model_result(client, kit["id"], image["id"])
    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "model_result_not_found"


def test_model_result_requires_available_detector(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    client.app.state.container.annotation_service.detector = FakeDetector(
        make_boxes(), available=False
    )

    response = get_model_result(client, kit["id"], image["id"])
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "model_not_ready"


def test_model_result_overwrites_previous_snapshot(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    container = client.app.state.container
    container.annotation_service.detector = FakeDetector(make_boxes(1))

    run_auto_annotation(client, kit["id"], image["id"])
    first = get_model_result(client, kit["id"], image["id"]).json()["data"]
    first_file_id = container.kit_store.list_model_results(kit["id"])[image["id"]][
        "file_id"
    ]

    container.annotation_service.detector = FakeDetector(make_boxes(3))
    run_auto_annotation(client, kit["id"], image["id"])
    second = get_model_result(client, kit["id"], image["id"]).json()["data"]

    assert second["annotations_count"] == 3
    assert second["image_url"] != first["image_url"]
    assert client.get(first["image_url"]).status_code == 404
    assert container.registry.get(first_file_id) is None

    entries = container.kit_store.list_model_results(kit["id"])
    assert list(entries) == [image["id"]]


def test_model_result_rejects_image_from_other_kit(client: TestClient) -> None:
    kit = create_kit(client)
    other = create_kit(client, name="另一个套件")
    upload_standard_image(client, kit["id"], auto_annotate=False)
    foreign = upload_standard_image(client, other["id"], auto_annotate=False)["image"]

    response = get_model_result(client, kit["id"], foreign["id"])
    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "file_not_found"


def test_model_result_removed_when_image_detached(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    container = client.app.state.container
    container.annotation_service.detector = FakeDetector(make_boxes(2))

    run_auto_annotation(client, kit["id"], image["id"])
    file_id = container.kit_store.list_model_results(kit["id"])[image["id"]][
        "file_id"
    ]

    # 标准图不能直接删，换图时旧图的模型结果随 detach 一起清掉。
    upload_standard_image(
        client,
        kit["id"],
        data=make_image(color=(20, 20, 200)),
        auto_annotate=False,
    )

    assert container.kit_store.list_model_results(kit["id"]) == {}
    assert container.registry.get(file_id) is None
