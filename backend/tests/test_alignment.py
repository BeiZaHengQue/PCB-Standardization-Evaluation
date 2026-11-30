from __future__ import annotations

import cv2
import numpy as np
import pytest

from backend.tests.helpers import make_pcb_canvas
from backend.vision import alignment as alignment_module
from backend.vision.alignment import (
    CODE_INSUFFICIENT_FEATURES,
    CODE_INVALID_IMAGE,
    CODE_TOO_FEW_MATCHES,
    WARNING_MARGINAL_STABILITY,
    AlignOptions,
    align_to_reference,
    build_overlay,
)


def rotate_with_border(image: np.ndarray, angle: float, scale: float = 1.0) -> np.ndarray:
    """模拟手持拍摄：绕中心旋转/缩放并放大画布，四周填充黑色背景。"""

    height, width = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, scale)
    cos, sin = abs(matrix[0, 0]), abs(matrix[0, 1])
    new_width = int(round(height * sin + width * cos))
    new_height = int(round(height * cos + width * sin))
    matrix[0, 2] += new_width / 2 - width / 2
    matrix[1, 2] += new_height / 2 - height / 2
    return cv2.warpAffine(
        image, matrix, (new_width, new_height), borderValue=(0, 0, 0)
    )


def mean_difference_on_board(reference: np.ndarray, aligned: np.ndarray) -> float:
    """只在标准图上真实存在板面内容的区域比较，忽略对齐后不可避免的黑色边界。"""

    gray = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY)
    mask = (gray > 10).astype(np.uint8)
    mask = cv2.erode(mask, np.ones((9, 9), np.uint8))
    difference = cv2.absdiff(reference, aligned).mean(axis=2)
    return float(difference[mask > 0].mean())


def test_aligns_rotated_and_shifted_capture_into_reference_frame() -> None:
    reference = make_pcb_canvas()
    moving = rotate_with_border(reference, angle=-7.0, scale=0.92)

    result = align_to_reference(reference, moving)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.image is not None
    assert result.image.shape == reference.shape
    assert result.homography is not None
    assert result.homography.shape == (3, 3)
    assert np.all(np.isfinite(result.homography))
    assert result.quality.inliers >= 30
    assert result.quality.inlier_ratio >= 0.3
    assert result.quality.reprojection_error is not None
    assert result.quality.reprojection_error < 2.0
    assert result.quality.overlap_ratio is not None
    assert result.quality.overlap_ratio > 0.6
    assert mean_difference_on_board(reference, result.image) < 20.0


def test_identity_alignment_reports_full_overlap() -> None:
    reference = make_pcb_canvas()

    result = align_to_reference(reference, reference.copy())

    assert result.quality.passed is True, result.quality.failure_message
    assert result.image is not None
    assert result.quality.overlap_ratio == pytest.approx(1.0, abs=1e-4)


def test_stable_alignment_has_no_review_warning() -> None:
    reference = make_pcb_canvas()

    result = align_to_reference(reference, reference.copy())

    assert result.quality.passed is True
    assert result.quality.warnings == []


def test_alignment_below_review_ratio_requires_manual_review() -> None:
    reference = make_pcb_canvas()
    moving = rotate_with_border(reference, angle=-7.0, scale=0.92)

    # 把稳定线抬到不可达，任何通过的对齐都会落进灰区。
    result = align_to_reference(reference, moving, AlignOptions(review_inlier_ratio=1.01))

    assert result.quality.passed is True, result.quality.failure_message
    assert [warning["code"] for warning in result.quality.warnings] == [
        WARNING_MARGINAL_STABILITY
    ]
    assert result.quality.to_dict()["warnings"][0]["code"] == WARNING_MARGINAL_STABILITY


def test_repeated_matching_keeps_best_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    reference = make_pcb_canvas()
    moving = rotate_with_border(reference, angle=-7.0, scale=0.92)
    original_find = alignment_module._find_homography
    calls = {"count": 0}

    def fake_find(source_points, target_points, ransac_threshold):
        calls["count"] += 1
        homography, mask = original_find(source_points, target_points, ransac_threshold)
        # 第一次只保留少量内点，制造一次明显更差的结果。
        if calls["count"] == 1 and mask is not None:
            sparse = np.zeros_like(mask)
            sparse[:8] = mask[:8]
            return homography, sparse
        return homography, mask

    monkeypatch.setattr(alignment_module, "_find_homography", fake_find)

    result = align_to_reference(reference, moving, AlignOptions(stability_runs=2))

    assert result.quality.passed is True, result.quality.failure_message
    assert result.quality.stability_runs == 2
    assert result.quality.inliers > 8
    assert result.quality.inlier_ratio == pytest.approx(result.quality.inlier_ratio_max)
    assert result.quality.inlier_ratio_min < result.quality.inlier_ratio_max


def test_low_first_inlier_ratio_triggers_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """首次内点低于 0.45 时补跑完整轮次，取最优结果。"""

    reference = make_pcb_canvas()
    moving = rotate_with_border(reference, angle=-7.0, scale=0.92)
    original_find = alignment_module._find_homography
    calls = {"count": 0}

    def fake_find(source_points, target_points, ransac_threshold):
        calls["count"] += 1
        homography, mask = original_find(source_points, target_points, ransac_threshold)
        if calls["count"] == 1 and mask is not None:
            sparse = np.zeros_like(mask)
            sparse[:2] = mask[:2]
            return homography, sparse
        return homography, mask

    monkeypatch.setattr(alignment_module, "_find_homography", fake_find)

    result = align_to_reference(reference, moving, AlignOptions())

    assert result.quality.passed is True, result.quality.failure_message
    # 实际尝试次数 = 首次 1 轮 + 重试 3 轮。
    assert result.quality.stability_runs == 4
    assert calls["count"] == 4
    assert result.quality.inliers > 2


def test_feature_scaling_keeps_full_resolution_output_accurate() -> None:
    reference = make_pcb_canvas(width=1600, height=1200, seed=11)
    moving = rotate_with_border(reference, angle=5.0, scale=1.05)

    result = align_to_reference(
        reference,
        moving,
        AlignOptions(max_working_dimension=400),
    )

    assert result.quality.passed is True, result.quality.failure_message
    assert result.image is not None
    assert result.image.shape == reference.shape
    assert mean_difference_on_board(reference, result.image) < 20.0


def test_reports_insufficient_features_for_flat_image() -> None:
    reference = make_pcb_canvas()
    flat = np.full((600, 800, 3), 128, dtype=np.uint8)

    result = align_to_reference(reference, flat)

    assert result.quality.passed is False
    assert result.quality.failure_code == CODE_INSUFFICIENT_FEATURES
    assert result.image is None
    assert result.homography is None


def test_reports_too_few_matches_when_threshold_is_unreachable() -> None:
    reference = make_pcb_canvas()
    moving = rotate_with_border(reference, angle=3.0)

    result = align_to_reference(reference, moving, AlignOptions(min_matches=100_000))

    assert result.quality.passed is False
    assert result.quality.failure_code == CODE_TOO_FEW_MATCHES
    assert result.quality.matches > 0
    assert result.image is None


@pytest.mark.parametrize(
    "bad_image",
    [
        None,
        np.zeros((0, 0, 3), dtype=np.uint8),
        np.zeros((120, 160, 3), dtype=np.float32),
        np.zeros((120, 160, 2), dtype=np.uint8),
    ],
)
def test_rejects_invalid_moving_image(bad_image: np.ndarray | None) -> None:
    result = align_to_reference(make_pcb_canvas(), bad_image)

    assert result.quality.passed is False
    assert result.quality.failure_code == CODE_INVALID_IMAGE
    assert result.image is None


def test_accepts_grayscale_images_and_returns_bgr() -> None:
    reference = make_pcb_canvas()
    moving = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY)

    result = align_to_reference(reference, moving)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.image is not None
    assert result.image.shape == reference.shape


def test_build_overlay_encodes_reference_and_aligned_in_separate_channels() -> None:
    reference = make_pcb_canvas()
    aligned = align_to_reference(reference, rotate_with_border(reference, angle=2.0)).image
    assert aligned is not None

    overlay = build_overlay(reference, aligned)

    assert overlay.shape == reference.shape
    assert overlay[:, :, 0].any()
    assert overlay[:, :, 1].any()
    assert not overlay[:, :, 2].any()


def test_build_overlay_rejects_shape_mismatch() -> None:
    with pytest.raises(ValueError, match="尺寸必须一致"):
        build_overlay(make_pcb_canvas(), make_pcb_canvas(width=400, height=300))
