from __future__ import annotations

import cv2
import numpy as np
import pytest

from backend.tests.helpers import make_board_scene, make_perspective_board_scene
from backend.vision.alignment import AlignOptions
from backend.vision.board import CODE_INVALID_IMAGE, CODE_NOT_FOUND
from backend.vision.normalization import (
    CODE_ALIGNMENT_FAILED,
    CODE_MOVING_BOARD_FAILED,
    CODE_REFERENCE_BOARD_FAILED,
    STAGE_ALIGNMENT,
    STAGE_MOVING_BOARD,
    STAGE_REFERENCE_BOARD,
    NormalizeOptions,
    normalize_pair,
)


def mean_difference(reference: np.ndarray, aligned: np.ndarray) -> float:
    return float(cv2.absdiff(reference, aligned).mean())


def test_normalizes_rotated_capture_into_reference_frame() -> None:
    reference_scene, _ = make_board_scene()
    moving_scene, _ = make_board_scene(angle=9.0, offset=(90, -40))

    result = normalize_pair(reference_scene, moving_scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.reference_image is not None
    assert result.aligned_image is not None
    assert result.reference_image.ndim == 3
    assert result.reference_image.shape[2] == 3
    assert result.aligned_image.shape == result.reference_image.shape
    assert result.quality.stage is None
    assert result.quality.failure_code is None
    assert result.quality.reference_board.passed is True
    assert result.quality.moving_board is not None
    assert result.quality.moving_board.passed is True
    assert result.quality.alignment is not None
    assert result.quality.alignment.passed is True
    assert result.quality.alignment.overlap_ratio is not None
    assert result.quality.alignment.overlap_ratio > 0.9
    assert mean_difference(result.reference_image, result.aligned_image) < 15.0


def test_normalizes_perspective_capture_into_reference_frame() -> None:
    reference_scene, _ = make_board_scene()
    moving_scene, _ = make_perspective_board_scene()

    result = normalize_pair(reference_scene, moving_scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.reference_image is not None
    assert result.aligned_image is not None
    assert result.aligned_image.shape == result.reference_image.shape
    assert mean_difference(result.reference_image, result.aligned_image) < 15.0


def test_accepts_grayscale_scenes() -> None:
    reference_scene = cv2.cvtColor(make_board_scene()[0], cv2.COLOR_BGR2GRAY)
    moving_scene = cv2.cvtColor(
        make_board_scene(angle=-8.0, offset=(-60, 25))[0], cv2.COLOR_BGR2GRAY
    )

    result = normalize_pair(reference_scene, moving_scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.reference_image is not None
    assert result.reference_image.shape[2] == 3
    assert result.aligned_image is not None


def test_reference_board_failure_skips_moving_stage() -> None:
    blank = np.full((600, 800, 3), (20, 20, 20), dtype=np.uint8)
    moving_scene, _ = make_board_scene()

    result = normalize_pair(blank, moving_scene)

    assert result.quality.passed is False
    assert result.quality.stage == STAGE_REFERENCE_BOARD
    assert result.quality.failure_code == CODE_REFERENCE_BOARD_FAILED
    assert result.quality.cause_code == CODE_NOT_FOUND
    assert result.quality.failure_message is not None
    assert "标准图" in result.quality.failure_message
    assert result.quality.reference_board.passed is False
    assert result.quality.moving_board is None
    assert result.quality.alignment is None
    assert result.reference_board is not None
    assert result.moving_board is None
    assert result.alignment is None
    assert result.reference_image is None
    assert result.aligned_image is None


def test_cropped_reference_without_background_fails_explicitly() -> None:
    cropped, _ = make_board_scene(
        board_width=720,
        board_height=520,
        canvas_width=720,
        canvas_height=520,
    )
    moving_scene, _ = make_board_scene()

    result = normalize_pair(cropped, moving_scene)

    assert result.quality.passed is False
    assert result.quality.stage == STAGE_REFERENCE_BOARD
    assert result.quality.failure_code == CODE_REFERENCE_BOARD_FAILED
    assert result.quality.moving_board is None
    assert result.reference_image is None


def test_moving_board_failure_keeps_reference_diagnostics() -> None:
    reference_scene, _ = make_board_scene()
    blank = np.full((600, 800, 3), (20, 20, 20), dtype=np.uint8)

    result = normalize_pair(reference_scene, blank)

    assert result.quality.passed is False
    assert result.quality.stage == STAGE_MOVING_BOARD
    assert result.quality.failure_code == CODE_MOVING_BOARD_FAILED
    assert result.quality.cause_code == CODE_NOT_FOUND
    assert "待测图" in result.quality.failure_message
    assert result.quality.reference_board.passed is True
    assert result.quality.moving_board is not None
    assert result.quality.moving_board.passed is False
    assert result.quality.alignment is None
    assert result.reference_image is None
    assert result.aligned_image is None


def test_invalid_reference_reports_board_invalid_image() -> None:
    result = normalize_pair(None, make_board_scene()[0])

    assert result.quality.passed is False
    assert result.quality.failure_code == CODE_REFERENCE_BOARD_FAILED
    assert result.quality.cause_code == CODE_INVALID_IMAGE
    assert result.aligned_image is None


def test_alignment_failure_reports_stage_and_cause() -> None:
    reference_scene, _ = make_board_scene()
    moving_scene, _ = make_board_scene(angle=6.0)
    options = NormalizeOptions(align=AlignOptions(min_matches=100_000))

    result = normalize_pair(reference_scene, moving_scene, options)

    assert result.quality.passed is False
    assert result.quality.stage == STAGE_ALIGNMENT
    assert result.quality.failure_code == CODE_ALIGNMENT_FAILED
    assert result.quality.cause_code == "align_too_few_matches"
    assert result.quality.reference_board.passed is True
    assert result.quality.moving_board is not None
    assert result.quality.moving_board.passed is True
    assert result.quality.alignment is not None
    assert result.quality.alignment.passed is False
    assert result.reference_image is None
    assert result.aligned_image is None


def test_board_warnings_are_tagged_by_stage() -> None:
    reference_scene, _ = make_board_scene(offset=(-188, 0))
    moving_scene, _ = make_board_scene(angle=6.0, offset=(60, 30))

    result = normalize_pair(reference_scene, moving_scene)

    assert result.quality.passed is True, result.quality.failure_message
    tagged = {(warning["stage"], warning["code"]) for warning in result.quality.warnings}
    assert ("reference_board", "board_touches_edge") in tagged
    assert all("stage" in warning for warning in result.quality.warnings)


def test_quality_to_dict_hides_internals_by_default() -> None:
    result = normalize_pair(make_board_scene()[0], make_board_scene(angle=5.0)[0])

    summary = result.quality.to_dict()
    assert set(summary) == {"passed", "warnings"}

    detail = result.quality.to_dict(include_internal=True)
    assert detail["passed"] is True
    assert detail["stage"] is None
    assert detail["reference_board"]["passed"] is True
    assert detail["moving_board"]["passed"] is True
    assert detail["alignment"]["passed"] is True
    assert detail["failure_code"] is None
    assert detail["cause_code"] is None


@pytest.mark.parametrize("bad_value", [None, np.zeros((0, 0, 3), dtype=np.uint8)])
def test_invalid_both_images_returns_failure(bad_value: np.ndarray | None) -> None:
    result = normalize_pair(bad_value, bad_value)

    assert result.quality.passed is False
    assert result.quality.failure_code == CODE_REFERENCE_BOARD_FAILED
    assert result.quality.cause_code == CODE_INVALID_IMAGE
