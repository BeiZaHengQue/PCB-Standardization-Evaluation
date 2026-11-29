from __future__ import annotations

import cv2
import numpy as np

from backend.vision.polarity import (
    PolarityOptions,
    is_cylindrical_cap,
    polarity_mismatch,
    stripe_angle,
)
from backend.vision.region_evaluator import RegionEvalOptions, evaluate_regions


def _cap_patch(angle_deg: float, *, cylindrical: bool = True) -> np.ndarray:
    """100×100 的合成元件：圆顶（或矩形）+ 一条朝 ``angle_deg`` 的白条纹。"""

    image = np.full((100, 100, 3), 60, np.uint8)
    if cylindrical:
        cv2.circle(image, (50, 50), 34, (150, 150, 150), -1)
        cv2.circle(image, (50, 50), 34, (120, 120, 120), 2)
    else:
        cv2.rectangle(image, (18, 28), (82, 72), (150, 150, 150), -1)
    theta = np.radians(angle_deg)
    x = int(round(50 + 30 * np.cos(theta)))
    y = int(round(50 - 30 * np.sin(theta)))
    cv2.line(image, (50, 50), (x, y), (255, 255, 255), 10)
    return image


def test_stripe_angle_and_cylindrical_detection() -> None:
    options = PolarityOptions()

    assert is_cylindrical_cap(_cap_patch(0.0)) is True
    assert is_cylindrical_cap(_cap_patch(0.0, cylindrical=False)) is False
    assert stripe_angle(_cap_patch(0.0), options) == 5.0
    assert stripe_angle(_cap_patch(180.0), options) == 185.0


def test_polarity_mismatch_detects_reversed_cap() -> None:
    options = PolarityOptions()

    assert (
        polarity_mismatch(
            _cap_patch(0.0), _cap_patch(180.0), "电容", options
        )
        is True
    )
    assert (
        polarity_mismatch(
            _cap_patch(0.0), _cap_patch(10.0), "电容", options
        )
        is False
    )


def test_polarity_skips_other_categories_and_shapes() -> None:
    options = PolarityOptions()

    # 非电容类别不进入极角分支。
    assert (
        polarity_mismatch(
            _cap_patch(0.0), _cap_patch(180.0), "贴片电阻", options
        )
        is None
    )
    # 矩形件没有圆顶，不判。
    assert (
        polarity_mismatch(
            _cap_patch(0.0, cylindrical=False),
            _cap_patch(180.0, cylindrical=False),
            "电容",
            options,
        )
        is None
    )
    # 没有白条纹时判不了。
    blank = np.full((100, 100, 3), 60, np.uint8)
    cv2.circle(blank, (50, 50), 34, (150, 150, 150), -1)
    assert polarity_mismatch(blank, blank, "电容", options) is None


def test_region_evaluation_carries_polarity_result() -> None:
    reference = _cap_patch(0.0)
    moving = _cap_patch(180.0)
    annotation = {
        "id": "cap-1",
        "component_name": "电容",
        "bbox_norm": {"x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0},
    }

    evaluations = evaluate_regions(
        reference, moving, [annotation], RegionEvalOptions()
    )

    assert len(evaluations) == 1
    assert evaluations[0].status == "pass"
    assert evaluations[0].polarity_mismatch is True


def test_region_evaluation_without_polarity_is_none() -> None:
    reference = _cap_patch(0.0, cylindrical=False)
    moving = _cap_patch(180.0, cylindrical=False)
    annotation = {
        "id": "cap-2",
        "component_name": "电容",
        "bbox_norm": {"x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0},
    }

    evaluations = evaluate_regions(
        reference, moving, [annotation], RegionEvalOptions()
    )

    assert evaluations[0].polarity_mismatch is None
