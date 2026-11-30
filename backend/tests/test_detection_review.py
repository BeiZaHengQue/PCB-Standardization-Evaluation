from __future__ import annotations

import numpy as np
from fastapi.testclient import TestClient

from backend.tests.helpers import (
    encode_image,
    make_board_scene,
    upload_detection_image,
)
from backend.tests.test_detection_jobs import (
    BOX,
    create_confirmed_annotation,
    create_kit,
    detection_client,
    freeze_standard_template,
    run_detection_report,
)


def _make_unclear_region() -> np.ndarray:
    """在标注区域填高细节噪声：不像原元件、也不像空位，转人工审核。"""

    scene = make_board_scene()[0]
    board_x, board_y = 190, 190
    rng = np.random.default_rng(3)
    x0 = board_x + int(BOX["x"] * 720)
    y0 = board_y + int(BOX["y"] * 520)
    x1 = board_x + int((BOX["x"] + BOX["width"]) * 720)
    y1 = board_y + int((BOX["y"] + BOX["height"]) * 520)
    noise = rng.integers(0, 255, (y1 - y0, x1 - x0, 3), dtype=np.uint8)
    scene[y0:y1, x0:x1] = noise
    return scene


def test_high_pending_ratio_marks_environment_unreliable(
    detection_client: TestClient,
) -> None:
    """待审比例超过一半（且元件数够多）时整张标环境不可靠，不进逐项审核。"""

    client = detection_client
    kit = create_kit(client)
    template = freeze_standard_template(client, kit["id"], make_board_scene()[0])
    noisy_boxes = [
        BOX,
        {"x": 0.6, "y": 0.6, "width": 0.12, "height": 0.12},
        {"x": 0.6, "y": 0.3, "width": 0.12, "height": 0.12},
        {"x": 0.3, "y": 0.6, "width": 0.12, "height": 0.12},
    ]
    normal_boxes = [
        {"x": 0.12, "y": 0.12, "width": 0.08, "height": 0.08},
        {"x": 0.78, "y": 0.12, "width": 0.08, "height": 0.08},
    ]
    for index, box in enumerate(noisy_boxes + normal_boxes):
        create_confirmed_annotation(
            client, kit["id"], template["rectified_image_id"], box,
            component_name=f"C{index}",
        )
    scene = make_board_scene()[0]
    rng = np.random.default_rng(5)
    board_x, board_y = 190, 190
    for box in noisy_boxes:
        x0 = board_x + int(box["x"] * 720)
        y0 = board_y + int(box["y"] * 520)
        x1 = board_x + int((box["x"] + box["width"]) * 720)
        y1 = board_y + int((box["y"] + box["height"]) * 520)
        scene[y0:y1, x0:x1] = rng.integers(
            0, 255, (y1 - y0, x1 - x0, 3), dtype=np.uint8
        )
    moving = upload_detection_image(
        client, kit["id"], data=encode_image(scene), filename="moving-noisy.png"
    )
    report = run_detection_report(client, kit["id"], moving["image"]["id"])

    scoring = report["evaluation"]["scoring"]
    assert scoring["pending_review"] >= 4, scoring
    assert scoring["status"] == "environment_unreliable"
    assert scoring["environment_unreliable"] is True
    assert scoring["score"] is None

    records = client.get(
        f"/api/v1/kits/{kit['id']}/detection-records"
    ).json()["data"]
    record_id = next(
        entry["id"] for entry in records if entry["status"] == "succeeded"
    )
    review = client.get(
        f"/api/v1/kits/{kit['id']}/detection-records/{record_id}/review"
    ).json()["data"]
    assert review["review"]["status"] == "not_required"

    response = client.post(
        f"/api/v1/kits/{kit['id']}/detection-records/{record_id}/review",
        json={"items": []},
    )
    assert response.status_code == 409


def test_review_completes_and_recalculates_score(
    detection_client: TestClient,
) -> None:
    client = detection_client
    kit = create_kit(client)
    template = freeze_standard_template(client, kit["id"], make_board_scene()[0])
    create_confirmed_annotation(
        client, kit["id"], template["rectified_image_id"], BOX
    )
    moving = upload_detection_image(
        client, kit["id"], data=encode_image(_make_unclear_region()),
        filename="moving-unclear.png",
    )
    report = run_detection_report(client, kit["id"], moving["image"]["id"])

    evaluation = report["evaluation"]
    [item] = evaluation["items"]
    assert item["status"] == "needs_review", item
    assert evaluation["scoring"]["status"] == "pending_review"
    assert evaluation["scoring"]["score"] is None
    assert evaluation["scoring"]["pending_review"] == 1

    records = client.get(
        f"/api/v1/kits/{kit['id']}/detection-records"
    ).json()["data"]
    record = next(entry for entry in records if entry["status"] == "succeeded")
    record_id = record["id"]

    review = client.get(
        f"/api/v1/kits/{kit['id']}/detection-records/{record_id}/review"
    ).json()["data"]
    assert review["review"]["status"] == "pending"
    assert len(review["items"]) == 1
    annotation_id = review["items"][0]["annotation_id"]

    response = client.post(
        f"/api/v1/kits/{kit['id']}/detection-records/{record_id}/review",
        json={
            "items": [
                {
                    "annotation_id": annotation_id,
                    "result": "defect",
                    "defect_type": "wrong",
                }
            ]
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["review"]["status"] == "completed"
    assert data["review"]["score"] is not None
    # 1 件满分 100，错装扣 1.0 份 → 0 分。
    assert data["review"]["score"] == 0.0

    # 审完不可重审。
    again = client.post(
        f"/api/v1/kits/{kit['id']}/detection-records/{record_id}/review",
        json={
            "items": [
                {
                    "annotation_id": annotation_id,
                    "result": "pass",
                }
            ]
        },
    )
    assert again.status_code == 409

    # 报告快照同步更新。
    detail = client.get(
        f"/api/v1/kits/{kit['id']}/detection-records/{record_id}"
    ).json()["data"]
    scoring = detail["report"]["evaluation"]["scoring"]
    assert scoring["score"] == 0.0
    assert scoring["pending_review"] == 0
    assert scoring["defects"][0]["types"] == ["wrong"]
    # 审核后四维、汇总、逐项状态一起重算，不能只改总分。
    assert scoring["status"] == "applicable"
    assert scoring["dimensions"]["correctness"]["status"] == "applicable"
    assert scoring["dimensions"]["correctness"]["score"] == 0.0
    assert "needs_review" not in scoring["item_status"]
    assert detail["report"]["evaluation"]["summary"]["needs_review"] == 0
