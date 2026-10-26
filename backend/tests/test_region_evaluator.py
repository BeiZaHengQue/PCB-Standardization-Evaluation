from __future__ import annotations

import cv2
import numpy as np

from backend.tests.helpers import make_pcb_canvas
from backend.vision.region_evaluator import (
    STATUS_CHANGED,
    STATUS_PASS,
    STATUS_SHIFTED,
    STATUS_UNKNOWN,
    RegionEvalOptions,
    evaluate_regions,
)

BBOX = {"x": 0.3, "y": 0.3, "width": 0.2, "height": 0.2}


def _annotation(
    bbox: dict | None = None,
    annotation_id: str = "annotation-1",
    component_name: str | None = None,
) -> dict:
    record = {"id": annotation_id, "bbox_norm": bbox or BBOX}
    if component_name is not None:
        record["component_name"] = component_name
    return record


def test_identical_region_passes() -> None:
    image = make_pcb_canvas(320, 240)

    [result] = evaluate_regions(image, image.copy(), [_annotation()])

    assert result.status == STATUS_PASS
    assert result.score is not None and result.score > 0.99
    assert result.offset_px == 0.0
    assert result.reason is None


def test_shifted_board_is_reported_as_shifted() -> None:
    image = make_pcb_canvas(320, 240)
    matrix = np.float32([[1.0, 0.0, 5.0], [0.0, 1.0, 4.0]])
    moved = cv2.warpAffine(
        image, matrix, (320, 240), borderMode=cv2.BORDER_REFLECT
    )

    [result] = evaluate_regions(image, moved, [_annotation()])

    assert result.status == STATUS_SHIFTED
    assert result.offset_px is not None
    assert result.offset_px > 6.0
    assert result.reason == "shift_exceeds_threshold"


def test_changed_region_is_reported() -> None:
    image = make_pcb_canvas(320, 240)
    changed = image.copy()
    # 把框内涂成板面底色，模拟元件缺失或错件。
    height, width = image.shape[:2]
    changed[
        int(BBOX["y"] * height) : int((BBOX["y"] + BBOX["height"]) * height),
        int(BBOX["x"] * width) : int((BBOX["x"] + BBOX["width"]) * width),
    ] = (28, 52, 34)

    [result] = evaluate_regions(image, changed, [_annotation()])

    assert result.status == STATUS_CHANGED
    assert result.score is not None and result.score < 0.85
    assert result.reason == "appearance_differs"


def test_flat_reference_region_is_unknown() -> None:
    image = np.full((200, 200, 3), 120, dtype=np.uint8)
    bbox = {"x": 0.25, "y": 0.25, "width": 0.5, "height": 0.5}

    [result] = evaluate_regions(image, image.copy(), [_annotation(bbox)])

    assert result.status == STATUS_UNKNOWN
    assert result.reason == "reference_region_has_low_detail"


def test_tiny_region_is_unknown() -> None:
    image = make_pcb_canvas(200, 200)
    bbox = {"x": 0.5, "y": 0.5, "width": 0.01, "height": 0.01}

    [result] = evaluate_regions(image, image.copy(), [_annotation(bbox)])

    assert result.status == STATUS_UNKNOWN
    assert result.reason == "region_too_small"


def test_region_outside_board_is_unknown() -> None:
    image = make_pcb_canvas(320, 240)
    height, width = image.shape[:2]
    y0 = int(BBOX["y"] * height)
    y1 = int((BBOX["y"] + BBOX["height"]) * height)
    x0 = int(BBOX["x"] * width)
    x1 = int((BBOX["x"] + BBOX["width"]) * width)
    image[y0:y1, x0:x1] = 0

    [result] = evaluate_regions(image, image.copy(), [_annotation()])

    assert result.status == STATUS_UNKNOWN
    assert result.reason == "region_outside_board"


def test_category_pass_score_relaxes_solder_joint() -> None:
    image = make_pcb_canvas(320, 240)
    blurred = cv2.GaussianBlur(image, (3, 3), 0)
    options = RegionEvalOptions(
        pass_score=0.85, category_pass_scores={"SolderJoint": 0.72}
    )

    [solder_joint] = evaluate_regions(
        image,
        blurred,
        [_annotation(component_name="SolderJoint")],
        options,
    )
    assert solder_joint.status == STATUS_PASS
    assert solder_joint.score is not None
    assert 0.72 <= solder_joint.score < 0.85

    # 未配置的类别（以及没有 component_name 的标注）仍用默认门槛。
    [other] = evaluate_regions(
        image, blurred, [_annotation(component_name="Resistor")], options
    )
    assert other.status == STATUS_CHANGED
    [unnamed] = evaluate_regions(image, blurred, [_annotation()], options)
    assert unnamed.status == STATUS_CHANGED


def test_moving_image_is_resized_to_reference() -> None:
    # 尺寸差取几个像素：阶段 C 实测两条路径的矫正尺寸差就在这个量级，
    # 大倍率缩放会真实丢失细纹理，不能用来判断尺寸对齐分支。
    image = make_pcb_canvas(320, 240)
    moving = cv2.resize(image, (318, 238))
    assert moving.shape != image.shape

    [result] = evaluate_regions(image, moving, [_annotation()])

    assert result.status == STATUS_PASS
    assert result.score is not None and result.score >= 0.85
    assert result.offset_px is not None and result.offset_px < 1.0
