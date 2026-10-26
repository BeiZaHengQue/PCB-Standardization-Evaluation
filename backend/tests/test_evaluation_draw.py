from __future__ import annotations

import numpy as np

from backend.tests.helpers import make_pcb_canvas
from backend.vision.evaluation_draw import draw_evidence, draw_overlay
from backend.vision.region_evaluator import RegionEvaluation

RECORD = {
    "id": "annotation-1",
    "reference_designator": "R1",
    "component_name": "resistor",
}


def _result(
    status: str,
    *,
    bbox: tuple[int, int, int, int] = (10, 10, 40, 30),
    score: float | None = 0.9,
    offset_px: float | None = 0.0,
    dx: int = 0,
    dy: int = 0,
    reason: str | None = None,
) -> RegionEvaluation:
    return RegionEvaluation(
        annotation_id="annotation-1",
        status=status,
        score=score,
        offset_px=offset_px,
        bbox_px=list(bbox),
        reason=reason,
        dx=dx,
        dy=dy,
    )


def test_overlay_keeps_reference_size_and_marks_box() -> None:
    reference = make_pcb_canvas(200, 150)

    overlay = draw_overlay(reference, [RECORD], [_result("changed")])

    # 顶栏 28px 放统计，图像本体不被遮挡。
    assert overlay.shape == (150 + 28, 200, 3)
    # 框线用 changed 的橙色 (B, G, R) = (0, 90, 255)。
    # 左上角会被标签遮住，取框的底边两角。
    assert tuple(overlay[40 + 28, 10]) == (0, 90, 255)
    assert tuple(overlay[40 + 28, 50]) == (0, 90, 255)


def test_overlay_accepts_gray_reference() -> None:
    reference = make_pcb_canvas(160, 120)

    overlay = draw_overlay(
        reference[:, :, 0].copy(), [RECORD], [_result("pass")]
    )

    assert overlay.ndim == 3
    assert overlay.shape == (120 + 28, 160, 3)


def test_evidence_places_reference_and_aligned_side_by_side() -> None:
    reference = make_pcb_canvas(200, 150)
    moving = np.zeros_like(reference)
    result = _result(
        "shifted", bbox=(20, 20, 40, 30), score=0.92, offset_px=5.0, dx=5, dy=4
    )

    evidence = draw_evidence(reference, moving, RECORD, result)

    # 40x30 的框放大 2 倍 -> 每侧 80x60；画布宽度下限为 200，两侧居中。
    assert evidence.shape == (26 + 60 + 20, 200, 3)
    left = evidence[26:86, 16:96]
    right = evidence[26:86, 104:184]
    assert left.shape == right.shape
    assert left.any()
    # 待测图全黑，右侧 patch 应来自它。
    assert not right.any()


def test_evidence_zooms_small_boxes() -> None:
    reference = make_pcb_canvas(200, 150)
    result = _result("unknown", bbox=(10, 10, 8, 8), score=None, offset_px=None)

    evidence = draw_evidence(reference, reference.copy(), RECORD, result)

    # 8x8 放大到 6 倍 -> 48x48；画布宽度下限为 200。
    assert evidence.shape == (26 + 48 + 20, 200, 3)


def test_evidence_handles_crop_outside_image() -> None:
    reference = make_pcb_canvas(200, 150)
    result = _result(
        "changed", bbox=(180, 130, 40, 30), score=0.2, offset_px=12.0, dx=10, dy=10
    )

    evidence = draw_evidence(reference, reference.copy(), RECORD, result)

    assert evidence.shape[0] > 0 and evidence.shape[1] > 0
    # 整体边框仍按 changed 着色，越界裁切填黑不抛异常。
    assert tuple(evidence[0, 0]) == (0, 90, 255)
