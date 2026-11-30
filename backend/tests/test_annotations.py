from __future__ import annotations

import time
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.tests.helpers import (
    create_kit,
    upload_detection_image,
    upload_standard_image,
)
from backend.vision.detector import DetectedBox


class FakeDetector:
    """不加载真实权重；测试只关心接口契约与坐标换算。"""

    name = "fake"

    def __init__(
        self,
        boxes: list[DetectedBox] | None = None,
        *,
        available: bool = True,
    ) -> None:
        self.boxes = boxes or []
        self._available = available
        self.calls = 0

    def available(self) -> bool:
        return self._available

    def detect(self, image) -> list[DetectedBox]:
        self.calls += 1
        assert image is not None
        return list(self.boxes)


def bbox(x: float, y: float, width: float, height: float) -> dict[str, float]:
    return {"x": x, "y": y, "width": width, "height": height}


def create_annotation(
    client: TestClient,
    kit_id: str,
    image_id: str,
    *,
    component_name: str = "电阻",
    bbox_norm: dict[str, float] | None = None,
    status: str = "confirmed",
    reference_designator: str | None = None,
) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/annotations",
        json={
            "image_id": image_id,
            "component_name": component_name,
            "reference_designator": reference_designator,
            "value": None,
            "package": None,
            "bbox_norm": bbox_norm or bbox(0.1, 0.1, 0.2, 0.2),
            "status": status,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def wait_for_annotation_job(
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


def submit_auto_annotation(
    client: TestClient,
    kit_id: str,
    *,
    image_id: str,
    replace_existing_candidates: bool = False,
) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/annotations/auto",
        json={
            "image_id": image_id,
            "replace_existing_candidates": replace_existing_candidates,
        },
    )
    assert response.status_code == 202, response.text
    return response.json()["data"]


def list_annotations(client: TestClient, kit_id: str) -> list[dict]:
    response = client.get(f"/api/v1/kits/{kit_id}/annotations")
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_annotation_crud_and_pagination(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]

    first = create_annotation(client, kit["id"], image["id"])
    assert first["source"] == "manual"
    assert first["status"] == "confirmed"
    assert first["confidence"] is None
    assert first["bbox_norm"] == bbox(0.1, 0.1, 0.2, 0.2)

    second = create_annotation(
        client, kit["id"], image["id"], component_name="电容"
    )

    listing = client.get(
        f"/api/v1/kits/{kit['id']}/annotations", params={"limit": 1}
    ).json()
    assert listing["meta"] == {"total": 2, "limit": 1, "offset": 0}
    assert [item["id"] for item in listing["data"]] == [first["id"]]

    filtered = client.get(
        f"/api/v1/kits/{kit['id']}/annotations",
        params={"source": "manual", "status": "confirmed"},
    ).json()
    assert {item["id"] for item in filtered["data"]} == {
        first["id"],
        second["id"],
    }

    by_image = client.get(
        f"/api/v1/kits/{kit['id']}/annotations",
        params={"image_id": image["id"]},
    ).json()
    assert by_image["meta"]["total"] == 2
    other_image = client.get(
        f"/api/v1/kits/{kit['id']}/annotations",
        params={"image_id": str(uuid4())},
    ).json()
    assert other_image["meta"]["total"] == 0
    assert other_image["data"] == []

    patched = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{first['id']}",
        json={"component_name": "色环电阻", "reference_designator": "R1"},
    )
    assert patched.status_code == 200, patched.text
    updated = patched.json()["data"]
    assert updated["component_name"] == "色环电阻"
    assert updated["reference_designator"] == "R1"
    # 未提交字段保持原值。
    assert updated["bbox_norm"] == first["bbox_norm"]
    assert updated["status"] == "confirmed"

    deleted = client.delete(
        f"/api/v1/kits/{kit['id']}/annotations/{second['id']}"
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["data"] == {
        "deleted": True,
        "annotation_id": second["id"],
    }
    assert [item["id"] for item in list_annotations(client, kit["id"])] == [
        first["id"]
    ]

    missing = client.delete(
        f"/api/v1/kits/{kit['id']}/annotations/{second['id']}"
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "annotation_not_found"


def test_annotation_rejects_bbox_outside_image(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]

    response = client.post(
        f"/api/v1/kits/{kit['id']}/annotations",
        json={
            "image_id": image["id"],
            "component_name": "电阻",
            "bbox_norm": bbox(0.9, 0.1, 0.2, 0.1),
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"

    empty = client.post(
        f"/api/v1/kits/{kit['id']}/annotations",
        json={
            "image_id": image["id"],
            "component_name": "电阻",
            "bbox_norm": bbox(0.1, 0.1, 0.0, 0.1),
        },
    )
    assert empty.status_code == 422


def test_annotation_patch_rejects_empty_and_null_fields(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    annotation = create_annotation(client, kit["id"], image["id"])

    empty = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{annotation['id']}", json={}
    )
    assert empty.status_code == 422

    null_name = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{annotation['id']}",
        json={"component_name": None},
    )
    assert null_name.status_code == 422


def test_patch_review_notes_null_normalizes_to_empty(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    annotation = create_annotation(client, kit["id"], image["id"])

    response = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{annotation['id']}",
        json={"review_notes": None},
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["review_notes"] == []


def test_annotation_requires_image_of_same_kit(client: TestClient) -> None:
    kit = create_kit(client)
    other = create_kit(client, name="另一个套件")
    image = upload_standard_image(
        client, other["id"], auto_annotate=False
    )["image"]

    response = client.post(
        f"/api/v1/kits/{kit['id']}/annotations",
        json={
            "image_id": image["id"],
            "component_name": "电阻",
            "bbox_norm": bbox(0.1, 0.1, 0.2, 0.2),
        },
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "file_not_found"

    unknown = client.post(
        f"/api/v1/kits/{kit['id']}/annotations",
        json={
            "image_id": str(uuid4()),
            "component_name": "电阻",
            "bbox_norm": bbox(0.1, 0.1, 0.2, 0.2),
        },
    )
    assert unknown.status_code == 404


def test_bulk_review_updates_statuses(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    first = create_annotation(
        client, kit["id"], image["id"], status="candidate"
    )
    second = create_annotation(
        client, kit["id"], image["id"], status="candidate"
    )

    response = client.post(
        f"/api/v1/kits/{kit['id']}/annotations/bulk-review",
        json={
            "annotation_ids": [first["id"], second["id"], str(uuid4())],
            "action": "confirm",
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()["data"]
    assert result["updated"] == 2
    assert len(result["failed"]) == 1
    assert result["failed"][0]["reason"] == "not_found"

    statuses = {
        item["id"]: item["status"]
        for item in list_annotations(client, kit["id"])
    }
    assert statuses == {first["id"]: "confirmed", second["id"]: "confirmed"}


def test_confirming_duplicate_designator_is_rejected(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    existing = create_annotation(
        client, kit["id"], image["id"], reference_designator="R1"
    )

    response = client.post(
        f"/api/v1/kits/{kit['id']}/annotations",
        json={
            "image_id": image["id"],
            "component_name": "电阻",
            "reference_designator": "r1",
            "bbox_norm": bbox(0.4, 0.4, 0.2, 0.2),
            "status": "confirmed",
        },
    )

    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "duplicate_reference_designator"
    assert "r1" in error["message"]
    assert error["details"]["designator"] == "r1"
    conflicts = error["details"]["annotations"]
    assert len(conflicts) == 2
    assert conflicts[0]["annotation_id"] == existing["id"]
    # 新框还没保存，没有 id，但仍给出图与框位置供前端高亮。
    assert conflicts[1]["annotation_id"] is None
    assert conflicts[1]["image_id"] == image["id"]
    assert conflicts[1]["bbox_norm"] == bbox(0.4, 0.4, 0.2, 0.2)

    # 未确认的候选不参与校验。
    create_annotation(
        client,
        kit["id"],
        image["id"],
        reference_designator="R1",
        status="candidate",
    )


def test_unknown_designators_never_conflict(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    # None 与空白位号都算未知，自动标注产物就是这种状态。
    create_annotation(client, kit["id"], image["id"])
    create_annotation(
        client,
        kit["id"],
        image["id"],
        bbox_norm=bbox(0.4, 0.4, 0.2, 0.2),
        reference_designator="   ",
    )

    assert len(list_annotations(client, kit["id"])) == 2


def test_patch_to_confirmed_checks_designator(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    create_annotation(
        client, kit["id"], image["id"], reference_designator="R1"
    )
    candidate = create_annotation(
        client,
        kit["id"],
        image["id"],
        bbox_norm=bbox(0.4, 0.4, 0.2, 0.2),
        status="candidate",
        reference_designator="R1",
    )

    rejected = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{candidate['id']}",
        json={"status": "confirmed"},
    )
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["code"] == "duplicate_reference_designator"

    # 改成不冲突的位号后可以确认。
    accepted = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{candidate['id']}",
        json={"status": "confirmed", "reference_designator": "R2"},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["data"]["status"] == "confirmed"


def test_patch_bbox_after_unconfirm_skips_designator_check(
    client: TestClient,
) -> None:
    """历史重复位号的确认框要先取消确认才能挪；解冻时不做位号校验。"""

    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    first = create_annotation(
        client, kit["id"], image["id"], reference_designator="R1"
    )
    create_annotation(
        client,
        kit["id"],
        image["id"],
        bbox_norm=bbox(0.4, 0.4, 0.2, 0.2),
        reference_designator="R1",
        status="candidate",
    )

    # 已确认的框位置冻结。
    response = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{first['id']}",
        json={"bbox_norm": bbox(0.2, 0.2, 0.2, 0.2)},
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "annotation_locked"

    # 同一次请求取消确认并挪框：只挪框不碰位号，不因历史重复数据被拦。
    response = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{first['id']}",
        json={"status": "candidate", "bbox_norm": bbox(0.2, 0.2, 0.2, 0.2)},
    )
    assert response.status_code == 200, response.text


def test_bulk_confirm_skips_conflicting_designators(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    existing = create_annotation(
        client, kit["id"], image["id"], reference_designator="R1"
    )
    conflicting = create_annotation(
        client,
        kit["id"],
        image["id"],
        bbox_norm=bbox(0.4, 0.4, 0.2, 0.2),
        status="candidate",
        reference_designator="R1",
    )
    free = create_annotation(
        client,
        kit["id"],
        image["id"],
        bbox_norm=bbox(0.6, 0.6, 0.2, 0.2),
        status="candidate",
        reference_designator="R2",
    )
    unknown = create_annotation(
        client,
        kit["id"],
        image["id"],
        bbox_norm=bbox(0.3, 0.3, 0.2, 0.2),
        status="candidate",
    )

    response = client.post(
        f"/api/v1/kits/{kit['id']}/annotations/bulk-review",
        json={
            "annotation_ids": [conflicting["id"], free["id"], unknown["id"]],
            "action": "confirm",
        },
    )

    assert response.status_code == 200, response.text
    result = response.json()["data"]
    assert result["updated"] == 2
    assert len(result["failed"]) == 1
    failure = result["failed"][0]
    assert failure["annotation_id"] == conflicting["id"]
    assert failure["reason"] == "duplicate_reference_designator"
    assert failure["details"]["designator"] == "R1"
    conflict_ids = {
        item["annotation_id"] for item in failure["details"]["annotations"]
    }
    assert conflict_ids == {existing["id"], conflicting["id"]}

    statuses = {
        item["id"]: item["status"]
        for item in list_annotations(client, kit["id"])
    }
    assert statuses[conflicting["id"]] == "candidate"
    assert statuses[free["id"]] == "confirmed"
    assert statuses[unknown["id"]] == "confirmed"


def test_bulk_confirm_duplicates_within_batch(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    first = create_annotation(
        client,
        kit["id"],
        image["id"],
        status="candidate",
        reference_designator="R3",
    )
    second = create_annotation(
        client,
        kit["id"],
        image["id"],
        bbox_norm=bbox(0.4, 0.4, 0.2, 0.2),
        status="candidate",
        reference_designator="R3",
    )

    response = client.post(
        f"/api/v1/kits/{kit['id']}/annotations/bulk-review",
        json={"annotation_ids": [first["id"], second["id"]], "action": "confirm"},
    )

    result = response.json()["data"]
    # 先到先得：第一条确认成功后，第二条与它冲突被跳过。
    assert result["updated"] == 1
    assert result["failed"][0]["annotation_id"] == second["id"]
    statuses = {
        item["id"]: item["status"]
        for item in list_annotations(client, kit["id"])
    }
    assert statuses == {first["id"]: "confirmed", second["id"]: "candidate"}


def test_auto_annotation_requires_available_detector(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]

    # 测试环境的 project_root 下没有权重，检测器不可用。
    response = client.post(
        f"/api/v1/kits/{kit['id']}/annotations/auto",
        json={"image_id": image["id"]},
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "model_not_ready"
    assert list_annotations(client, kit["id"]) == []


def test_auto_annotation_writes_candidates_and_keeps_confirmed(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    assert (image["width"], image["height"]) == (64, 48)

    manual = create_annotation(client, kit["id"], image["id"])

    detector = FakeDetector(
        [
            DetectedBox(
                class_id=1,
                class_name="ComponentBody",
                confidence=0.91,
                x1=8,
                y1=6,
                x2=32,
                y2=24,
            ),
            DetectedBox(
                class_id=0,
                class_name="MountingHole",
                confidence=0.42,
                x1=-4,
                y1=-4,
                x2=16,
                y2=12,
            ),
        ]
    )
    client.app.state.container.annotation_service.detector = detector

    created = submit_auto_annotation(
        client, kit["id"], image_id=image["id"]
    )
    job = wait_for_annotation_job(client, created["job_id"])
    assert job["status"] == "succeeded", job
    assert job["result"]["created"] == 2
    assert job["result"]["kept"] == 1
    assert job["result"]["detector"] == "fake"

    records = list_annotations(client, kit["id"])
    assert detector.calls == 1
    by_name = {item["component_name"]: item for item in records}
    body = by_name["ComponentBody"]
    assert body["source"] == "detector"
    assert body["status"] == "candidate"
    assert body["confidence"] == 0.91
    assert body["class_id"] == 1
    assert body["image_id"] == image["id"]
    # 像素框 (8,6)-(32,24) 换算成 64x48 的归一化坐标。
    assert body["bbox_norm"] == bbox(0.125, 0.125, 0.375, 0.375)
    # 越界框被裁到图片内，不产生非法 bbox_norm。
    hole = by_name["MountingHole"]
    assert hole["bbox_norm"] == bbox(0.0, 0.0, 0.25, 0.25)

    # 确认人工标注后重跑：同位置检测框复用旧记录，不重复堆积、位号不丢。
    client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{body['id']}",
        json={"status": "confirmed", "reference_designator": "U1"},
    )
    again = submit_auto_annotation(
        client, kit["id"], image_id=image["id"]
    )
    rerun = wait_for_annotation_job(client, again["job_id"])
    assert rerun["status"] == "succeeded", rerun
    assert rerun["result"]["created"] == 0
    assert rerun["result"]["reused"] == 2
    assert rerun["result"]["replaced"] == 0

    records = list_annotations(client, kit["id"])
    assert len(records) == 3
    assert detector.calls == 2
    confirmed = [item for item in records if item["status"] == "confirmed"]
    assert {item["id"] for item in confirmed} == {manual["id"], body["id"]}
    body_after = next(item for item in records if item["id"] == body["id"])
    assert body_after["reference_designator"] == "U1"
    candidates = [item for item in records if item["status"] == "candidate"]
    assert len(candidates) == 1
    assert candidates[0]["id"] == hole["id"]


def test_auto_annotation_replace_all_candidates(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    manual = create_annotation(
        client, kit["id"], image["id"], status="candidate"
    )
    confirmed = create_annotation(client, kit["id"], image["id"])

    client.app.state.container.annotation_service.detector = FakeDetector(
        [
            DetectedBox(
                class_id=2,
                class_name="SolderJoint",
                confidence=0.55,
                x1=1,
                y1=1,
                x2=5,
                y2=5,
            )
        ]
    )
    created = submit_auto_annotation(
        client,
        kit["id"],
        image_id=image["id"],
        replace_existing_candidates=True,
    )
    job = wait_for_annotation_job(client, created["job_id"])
    assert job["status"] == "succeeded", job
    assert job["result"]["replaced"] == 1

    records = list_annotations(client, kit["id"])
    ids = {item["id"] for item in records}
    assert len(records) == 2
    assert confirmed["id"] in ids
    assert manual["id"] not in ids
    assert any(
        item["component_name"] == "SolderJoint" for item in records
    )


def test_auto_annotation_reuses_box_by_position(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    detector = FakeDetector(
        [
            DetectedBox(
                class_id=0,
                class_name="ComponentBody",
                confidence=0.9,
                x1=8,
                y1=6,
                x2=24,
                y2=18,
            ),
            DetectedBox(
                class_id=1,
                class_name="SolderJoint",
                confidence=0.8,
                x1=32,
                y1=24,
                x2=40,
                y2=32,
            ),
        ]
    )
    client.app.state.container.annotation_service.detector = detector
    created = submit_auto_annotation(client, kit["id"], image_id=image["id"])
    wait_for_annotation_job(client, created["job_id"])
    records = list_annotations(client, kit["id"])
    body = next(item for item in records if item["component_name"] == "ComponentBody")
    joint = next(item for item in records if item["component_name"] == "SolderJoint")

    response = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{body['id']}",
        json={"status": "confirmed", "reference_designator": "U2"},
    )
    assert response.status_code == 200, response.text
    # 已确认框的位置冻结，重跑只能刷新置信度（2026-11-30 审计修复）。
    original_bbox = body["bbox_norm"]

    # 重跑：body 位置微移（IoU≈0.75）复用，joint 消失，新增 MountingHole。
    detector.boxes = [
        DetectedBox(
            class_id=0,
            class_name="ComponentBody",
            confidence=0.95,
            x1=9,
            y1=7,
            x2=25,
            y2=19,
        ),
        DetectedBox(
            class_id=2,
            class_name="MountingHole",
            confidence=0.7,
            x1=48,
            y1=36,
            x2=60,
            y2=46,
        ),
    ]
    again = submit_auto_annotation(client, kit["id"], image_id=image["id"])
    rerun = wait_for_annotation_job(client, again["job_id"])
    assert rerun["status"] == "succeeded", rerun
    assert rerun["result"]["created"] == 1
    assert rerun["result"]["reused"] == 1
    assert rerun["result"]["replaced"] == 1

    records = list_annotations(client, kit["id"])
    assert len(records) == 2
    ids = {item["id"] for item in records}
    assert body["id"] in ids
    assert joint["id"] not in ids
    body_after = next(item for item in records if item["id"] == body["id"])
    assert body_after["reference_designator"] == "U2"
    assert body_after["status"] == "confirmed"
    assert body_after["confidence"] == 0.95
    # 位置不被自动标注覆盖，保留人工确认时的框。
    assert body_after["bbox_norm"] == original_bbox
    assert any(item["component_name"] == "MountingHole" for item in records)


def test_auto_annotation_dedupes_same_class_overlap(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    client.app.state.container.annotation_service.detector = FakeDetector(
        [
            DetectedBox(
                class_id=0,
                class_name="SolderJoint",
                confidence=0.9,
                x1=10,
                y1=10,
                x2=30,
                y2=30,
            ),
            DetectedBox(
                class_id=0,
                class_name="SolderJoint",
                confidence=0.5,
                x1=12,
                y1=12,
                x2=32,
                y2=32,
            ),
        ]
    )
    created = submit_auto_annotation(client, kit["id"], image_id=image["id"])
    job = wait_for_annotation_job(client, created["job_id"])
    assert job["status"] == "succeeded", job
    assert job["result"]["created"] == 1
    records = list_annotations(client, kit["id"])
    assert len(records) == 1
    assert records[0]["confidence"] == 0.9


def test_auto_annotation_dedupes_cross_class_near_identical(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    client.app.state.container.annotation_service.detector = FakeDetector(
        [
            DetectedBox(
                class_id=0,
                class_name="LED",
                confidence=0.9,
                x1=10,
                y1=10,
                x2=30,
                y2=30,
            ),
            DetectedBox(
                class_id=1,
                class_name="Capacitor",
                confidence=0.3,
                x1=10.5,
                y1=10.5,
                x2=29.5,
                y2=29.5,
            ),
        ]
    )
    created = submit_auto_annotation(client, kit["id"], image_id=image["id"])
    job = wait_for_annotation_job(client, created["job_id"])
    assert job["status"] == "succeeded", job
    assert job["result"]["created"] == 1
    records = list_annotations(client, kit["id"])
    assert [item["component_name"] for item in records] == ["LED"]


def test_auto_annotation_keeps_adjacent_cross_class_boxes(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    client.app.state.container.annotation_service.detector = FakeDetector(
        [
            DetectedBox(
                class_id=0,
                class_name="SolderJoint",
                confidence=0.9,
                x1=10,
                y1=10,
                x2=30,
                y2=30,
            ),
            DetectedBox(
                class_id=1,
                class_name="Lead",
                confidence=0.8,
                x1=12,
                y1=12,
                x2=32,
                y2=32,
            ),
        ]
    )
    created = submit_auto_annotation(client, kit["id"], image_id=image["id"])
    job = wait_for_annotation_job(client, created["job_id"])
    assert job["status"] == "succeeded", job
    assert job["result"]["created"] == 2
    records = list_annotations(client, kit["id"])
    assert len(records) == 2


def test_auto_annotation_manual_box_wins_over_detected_box(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    manual = create_annotation(
        client,
        kit["id"],
        image["id"],
        bbox_norm=bbox(0.125, 0.125, 0.25, 0.25),
    )
    client.app.state.container.annotation_service.detector = FakeDetector(
        [
            DetectedBox(
                class_id=0,
                class_name="ComponentBody",
                confidence=0.9,
                x1=8,
                y1=6,
                x2=24,
                y2=18,
            )
        ]
    )
    created = submit_auto_annotation(client, kit["id"], image_id=image["id"])
    job = wait_for_annotation_job(client, created["job_id"])
    assert job["status"] == "succeeded", job
    assert job["result"]["created"] == 0
    assert job["result"]["reused"] == 1
    records = list_annotations(client, kit["id"])
    assert len(records) == 1
    assert records[0]["id"] == manual["id"]
    assert records[0]["component_name"] == "电阻"


def test_auto_annotation_does_not_revive_rejected_box(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    detector = FakeDetector(
        [
            DetectedBox(
                class_id=0,
                class_name="ComponentBody",
                confidence=0.9,
                x1=8,
                y1=6,
                x2=24,
                y2=18,
            )
        ]
    )
    client.app.state.container.annotation_service.detector = detector
    created = submit_auto_annotation(client, kit["id"], image_id=image["id"])
    wait_for_annotation_job(client, created["job_id"])
    record = list_annotations(client, kit["id"])[0]
    response = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{record['id']}",
        json={"status": "rejected"},
    )
    assert response.status_code == 200, response.text

    again = submit_auto_annotation(client, kit["id"], image_id=image["id"])
    rerun = wait_for_annotation_job(client, again["job_id"])
    assert rerun["status"] == "succeeded", rerun
    assert rerun["result"]["created"] == 0
    assert rerun["result"]["reused"] == 1
    records = list_annotations(client, kit["id"])
    assert len(records) == 1
    assert records[0]["id"] == record["id"]
    assert records[0]["status"] == "rejected"


def test_confirmed_annotation_cannot_move(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    record = create_annotation(client, kit["id"], image["id"])
    assert record["status"] == "confirmed"

    response = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{record['id']}",
        json={"bbox_norm": bbox(0.2, 0.2, 0.2, 0.2)},
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "annotation_locked"

    # 数据保持原样，没有被悄悄改掉。
    records = list_annotations(client, kit["id"])
    assert records[0]["bbox_norm"] == bbox(0.1, 0.1, 0.2, 0.2)


def test_confirmed_annotation_can_move_after_unconfirm(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    record = create_annotation(client, kit["id"], image["id"])

    # 同一次请求取消确认并移动位置。
    response = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{record['id']}",
        json={"status": "candidate", "bbox_norm": bbox(0.2, 0.2, 0.2, 0.2)},
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["status"] == "candidate"
    assert data["bbox_norm"] == bbox(0.2, 0.2, 0.2, 0.2)

    # 取消确认后可以继续移动。
    response = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{record['id']}",
        json={"bbox_norm": bbox(0.3, 0.3, 0.2, 0.2)},
    )
    assert response.status_code == 200, response.text


def test_confirmed_annotation_keeps_editable_fields(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    record = create_annotation(client, kit["id"], image["id"])

    response = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{record['id']}",
        json={
            "component_name": "电容",
            "reference_designator": "C1",
            "value": "100nF",
            "package": "0603",
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["component_name"] == "电容"
    assert data["reference_designator"] == "C1"
    assert data["value"] == "100nF"
    assert data["package"] == "0603"

    # 已确认的框仍可直接删除。
    response = client.delete(
        f"/api/v1/kits/{kit['id']}/annotations/{record['id']}"
    )
    assert response.status_code == 200, response.text


def test_confirming_overlapping_annotation_returns_warning(
    client: TestClient,
) -> None:
    """确认框与同图已确认框位置重叠时只警告，不拦截确认。"""

    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    existing = create_annotation(
        client, kit["id"], image["id"], reference_designator="R1"
    )

    # 与已有框 IoU≈0.82，超过 0.6 阈值；位号不同，不触发位号冲突。
    response = client.post(
        f"/api/v1/kits/{kit['id']}/annotations",
        json={
            "image_id": image["id"],
            "component_name": "电容",
            "reference_designator": "C1",
            "bbox_norm": bbox(0.12, 0.1, 0.2, 0.2),
            "status": "confirmed",
        },
    )
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["status"] == "confirmed"
    assert len(data["warnings"]) == 1
    warning = data["warnings"][0]
    assert warning["code"] == "overlapping_annotation"
    assert warning["details"]["iou_threshold"] == 0.6
    overlaps = warning["details"]["annotations"]
    assert [item["annotation_id"] for item in overlaps] == [existing["id"]]
    assert abs(overlaps[0]["iou"] - 0.8182) < 1e-3
    assert overlaps[0]["bbox_norm"] == bbox(0.1, 0.1, 0.2, 0.2)

    # 警告是确认时的瞬时提示，不落库：列表里不会一直挂着旧警告。
    assert all(
        item["warnings"] == [] for item in list_annotations(client, kit["id"])
    )


def test_overlap_warning_ignores_low_iou_other_image_and_candidates(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    create_annotation(
        client, kit["id"], image["id"], reference_designator="R1"
    )

    # 同图 IoU≈0.54，低于阈值：不提示。
    close = create_annotation(
        client,
        kit["id"],
        image["id"],
        bbox_norm=bbox(0.16, 0.1, 0.2, 0.2),
        reference_designator="R2",
    )
    assert close["warnings"] == []

    # 同图完全重合但只是候选：确认前允许重叠，不提示。
    candidate = create_annotation(
        client,
        kit["id"],
        image["id"],
        bbox_norm=bbox(0.1, 0.1, 0.2, 0.2),
        status="candidate",
        reference_designator="R3",
    )
    assert candidate["warnings"] == []

    # 不同图片的归一化坐标不可比，完全重合也不提示。
    other_image = upload_detection_image(client, kit["id"])["image"]
    other = create_annotation(
        client,
        kit["id"],
        other_image["id"],
        bbox_norm=bbox(0.1, 0.1, 0.2, 0.2),
        reference_designator="R4",
    )
    assert other["warnings"] == []


def test_patch_to_confirmed_returns_overlap_warning(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    existing = create_annotation(
        client, kit["id"], image["id"], reference_designator="R1"
    )
    candidate = create_annotation(
        client,
        kit["id"],
        image["id"],
        bbox_norm=bbox(0.12, 0.1, 0.2, 0.2),
        status="candidate",
        reference_designator="R2",
    )

    response = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{candidate['id']}",
        json={"status": "confirmed"},
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["status"] == "confirmed"
    assert data["warnings"][0]["code"] == "overlapping_annotation"
    assert (
        data["warnings"][0]["details"]["annotations"][0]["annotation_id"]
        == existing["id"]
    )

    # 已确认的框改位号/名称不重复告警：位置没变，不是新的确认动作。
    again = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{candidate['id']}",
        json={"reference_designator": "C9"},
    )
    assert again.status_code == 200, again.text
    assert again.json()["data"]["warnings"] == []


def test_bulk_confirm_collects_overlap_warnings(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    first = create_annotation(
        client,
        kit["id"],
        image["id"],
        bbox_norm=bbox(0.1, 0.1, 0.2, 0.2),
        status="candidate",
        reference_designator="R1",
    )
    second = create_annotation(
        client,
        kit["id"],
        image["id"],
        bbox_norm=bbox(0.12, 0.1, 0.2, 0.2),
        status="candidate",
        reference_designator="R2",
    )
    free = create_annotation(
        client,
        kit["id"],
        image["id"],
        bbox_norm=bbox(0.6, 0.6, 0.2, 0.2),
        status="candidate",
        reference_designator="R3",
    )

    response = client.post(
        f"/api/v1/kits/{kit['id']}/annotations/bulk-review",
        json={
            "annotation_ids": [first["id"], second["id"], free["id"]],
            "action": "confirm",
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()["data"]
    # 重叠不阻断：三条都确认成功，提示单独放在 warnings。
    assert result["updated"] == 3
    assert result["failed"] == []
    assert len(result["warnings"]) == 1
    warning = result["warnings"][0]
    assert warning["annotation_id"] == second["id"]
    assert warning["reason"] == "overlapping_annotation"
    assert (
        warning["details"]["annotations"][0]["annotation_id"] == first["id"]
    )

    statuses = {
        item["id"]: item["status"]
        for item in list_annotations(client, kit["id"])
    }
    assert statuses == {
        first["id"]: "confirmed",
        second["id"]: "confirmed",
        free["id"]: "confirmed",
    }
