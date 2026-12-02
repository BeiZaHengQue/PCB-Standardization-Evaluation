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


def test_non_finite_bbox_is_unknown() -> None:
    """损坏/手改的 JSON 可能带 NaN，不能让它把评估整批打崩。"""

    image = make_pcb_canvas(320, 240)
    bbox = {"x": float("nan"), "y": 0.1, "width": 0.2, "height": 0.2}

    [result] = evaluate_regions(image, image.copy(), [_annotation(bbox)])

    assert result.status == STATUS_UNKNOWN
    assert result.reason == "invalid_bbox"


def test_shifted_board_is_reported_as_shifted() -> None:
    image = make_pcb_canvas(320, 240)
    matrix = np.float32([[1.0, 0.0, 5.0], [0.0, 1.0, 4.0]])
    moved = cv2.warpAffine(
        image, matrix, (320, 240), borderMode=cv2.BORDER_REFLECT
    )
    # 这里只验证 shifted 机制，显式用小容差，不受产品默认值（15px）影响。
    options = RegionEvalOptions(shift_px=5.0)

    [result] = evaluate_regions(image, moved, [_annotation()], options)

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
    assert result.score is not None and result.score < 0.45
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


def test_pure_background_region_falls_back_to_low_detail() -> None:
    """纯白/纯黑背景没有可比对纹理，由低细节判据转 unknown。"""

    for fill in (0, 255):
        image = make_pcb_canvas(320, 240)
        height, width = image.shape[:2]
        y0 = int(BBOX["y"] * height)
        y1 = int((BBOX["y"] + BBOX["height"]) * height)
        x0 = int(BBOX["x"] * width)
        x1 = int((BBOX["x"] + BBOX["width"]) * width)
        image[y0:y1, x0:x1] = fill

        [result] = evaluate_regions(image, image.copy(), [_annotation()])

        assert result.status == STATUS_UNKNOWN
        assert result.reason == "reference_region_has_low_detail"


def test_dark_component_with_texture_is_evaluated() -> None:
    """黑色接口/数码管有细节，不能因为颜色接近背景就被判板外。"""

    image = make_pcb_canvas(320, 240)
    height, width = image.shape[:2]
    y0 = int(BBOX["y"] * height)
    y1 = int((BBOX["y"] + BBOX["height"]) * height)
    x0 = int(BBOX["x"] * width)
    x1 = int((BBOX["x"] + BBOX["width"]) * width)
    image[y0:y1, x0:x1] = 0
    # 白色丝印/触点，让区域内有足够纹理。
    for offset in range(8, x1 - x0, 16):
        image[y0 + 8 : y1 - 8, x0 + offset] = 200

    [result] = evaluate_regions(image, image.copy(), [_annotation()])

    assert result.status == STATUS_PASS


def test_category_pass_score_relaxes_solder_joint() -> None:
    image = make_pcb_canvas(320, 240)
    # 3x3 模糊保留结构、削掉细节，归一化互相关落在 0.85~0.95 之间，
    # 刚好用来验证“按类别覆盖门槛”的分流。
    blurred = cv2.GaussianBlur(image, (3, 3), 0)
    options = RegionEvalOptions(
        pass_score=0.95, category_pass_scores={"SolderJoint": 0.85}
    )

    [solder_joint] = evaluate_regions(
        image,
        blurred,
        [_annotation(component_name="SolderJoint")],
        options,
    )
    assert solder_joint.status == STATUS_PASS
    assert solder_joint.score is not None
    assert 0.85 <= solder_joint.score < 0.95

    # 未配置的类别（以及没有 component_name 的标注）仍用默认门槛。
    [other] = evaluate_regions(
        image, blurred, [_annotation(component_name="Resistor")], options
    )
    assert other.status == STATUS_CHANGED
    [unnamed] = evaluate_regions(image, blurred, [_annotation()], options)
    assert unnamed.status == STATUS_CHANGED


def test_brightness_and_contrast_shift_keep_score_high() -> None:
    # 归一化互相关对整体亮度/对比度线性变化不敏感，这是跨板/换光照下
    # 比灰度 SSIM 稳的原因。
    image = make_pcb_canvas(320, 240)
    brighter = np.clip(image.astype(np.int16) + 40, 0, 255).astype(np.uint8)
    scaled = np.clip(image.astype(np.float32) * 1.2, 0, 255).astype(np.uint8)

    [bright_result] = evaluate_regions(image, brighter, [_annotation()])
    [scaled_result] = evaluate_regions(image, scaled, [_annotation()])

    assert bright_result.status == STATUS_PASS
    assert bright_result.score is not None and bright_result.score > 0.99
    assert scaled_result.status == STATUS_PASS
    assert scaled_result.score is not None and scaled_result.score > 0.99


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


def test_flipped_score_exceeds_score_when_region_is_rotated() -> None:
    """方向性图案旋转 180° 后，翻转分应明显高于正向分，供评分判装反。"""

    image = np.full((240, 320, 3), (28, 52, 34), dtype=np.uint8)
    height, width = image.shape[:2]
    x0 = int(BBOX["x"] * width)
    y0 = int(BBOX["y"] * height)
    x1 = int((BBOX["x"] + BBOX["width"]) * width)
    y1 = int((BBOX["y"] + BBOX["height"]) * height)
    mid = (x0 + x1) // 2
    image[y0:y1, x0:mid] = 200
    image[y0:y1, mid:x1] = 40
    rotated = image.copy()
    rotated[y0:y1, x0:x1] = cv2.rotate(image[y0:y1, x0:x1], cv2.ROTATE_180)

    [result] = evaluate_regions(image, rotated, [_annotation()])

    assert result.status == STATUS_CHANGED
    assert result.flipped_score is not None
    assert result.flipped_score > (result.score or -1.0) + 0.5


def test_detail_ratio_is_low_when_region_is_blanked() -> None:
    """把参考区域涂平模拟漏装：细节强度比应远低于 1。"""

    image = make_pcb_canvas(320, 240)
    height, width = image.shape[:2]
    y0 = int(BBOX["y"] * height)
    y1 = int((BBOX["y"] + BBOX["height"]) * height)
    x0 = int(BBOX["x"] * width)
    x1 = int((BBOX["x"] + BBOX["width"]) * width)
    blanked = image.copy()
    blanked[y0:y1, x0:x1] = (28, 52, 34)

    [result] = evaluate_regions(image, blanked, [_annotation()])

    assert result.status == STATUS_CHANGED
    assert result.detail_ratio is not None
    assert result.detail_ratio < 0.35
