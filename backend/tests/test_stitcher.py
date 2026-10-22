from __future__ import annotations

import cv2
import numpy as np
import pytest

from backend.tests.helpers import make_pcb_canvas, make_repetitive_pcb_canvas
from backend.vision.stitcher import StitchOptions, stitch_frames


def crop(
    canvas: np.ndarray, x: int, y: int, width: int = 500, height: int = 400, gain: float = 1.0
) -> np.ndarray:
    tile = canvas[y : y + height, x : x + width].copy()
    rng = np.random.default_rng(x * 31 + y * 17 + 3)
    noise = rng.normal(0, 1.2, tile.shape)
    return np.clip(tile.astype(np.float32) * gain + noise, 0, 255).astype(np.uint8)


def make_serpentine_tiles(canvas: np.ndarray, *, gain: float = 1.0) -> list[np.ndarray]:
    # 0→1 横向，1→3 纵向，3→2 横向；顺序符合相邻帧必须重叠的约束。
    return [
        crop(canvas, 0, 0, gain=gain),
        crop(canvas, 400, 0, gain=gain),
        crop(canvas, 400, 300, gain=gain),
        crop(canvas, 0, 300, gain=gain),
    ]


def test_stitches_four_overlapping_tiles_in_capture_order() -> None:
    canvas = make_pcb_canvas()
    tiles = make_serpentine_tiles(canvas)

    result = stitch_frames(tiles)

    assert result.quality.passed is True
    assert result.quality.failure_code is None
    assert result.quality.score is None
    assert result.image is not None
    assert result.image.dtype == np.uint8
    assert result.image.shape[1] >= 850
    assert result.image.shape[0] >= 650
    assert result.quality.coverage_ratio is not None
    assert result.quality.coverage_ratio > 0.5
    assert len(result.quality.pairs) == 3
    assert all(pair.ok for pair in result.quality.pairs)
    assert all(pair.inliers >= 30 for pair in result.quality.pairs)
    assert all(pair.reprojection_error <= 4.0 for pair in result.quality.pairs)
    assert result.diagnostic_image is not None


def test_six_jpeg_tiles_stitch_with_accumulated_homographies() -> None:
    canvas = make_pcb_canvas(width=1300, height=700)
    positions = [
        (0, 0),
        (400, 0),
        (800, 0),
        (800, 300),
        (400, 300),
        (0, 300),
    ]
    tiles = []
    for x, y in positions:
        tile = crop(canvas, x, y)
        ok, encoded = cv2.imencode(
            ".jpg", tile, [int(cv2.IMWRITE_JPEG_QUALITY), 95]
        )
        assert ok
        tiles.append(cv2.imdecode(encoded, cv2.IMREAD_COLOR))

    result = stitch_frames(tiles)

    assert result.quality.passed is True
    assert result.image is not None
    assert result.image.shape[1] >= 1250
    assert result.image.shape[0] >= 650
    assert len(result.quality.pairs) == 5
    assert all(pair.ok for pair in result.quality.pairs)
    assert result.quality.coverage_ratio is not None
    assert result.quality.coverage_ratio > 0.5


def test_nine_jpeg_tiles_cover_three_by_three_pcb() -> None:
    canvas = make_pcb_canvas(width=1300, height=1000)
    positions = [
        (0, 0),
        (400, 0),
        (800, 0),
        (800, 300),
        (400, 300),
        (0, 300),
        (0, 600),
        (400, 600),
        (800, 600),
    ]
    tiles = []
    for x, y in positions:
        tile = crop(canvas, x, y)
        ok, encoded = cv2.imencode(
            ".jpg", tile, [int(cv2.IMWRITE_JPEG_QUALITY), 90]
        )
        assert ok
        tiles.append(cv2.imdecode(encoded, cv2.IMREAD_COLOR))

    result = stitch_frames(tiles)

    assert result.quality.passed is True
    assert result.image is not None
    assert result.image.shape[1] >= 1250
    assert result.image.shape[0] >= 950
    assert len(result.quality.pairs) == 8
    assert all(pair.ok for pair in result.quality.pairs)
    assert result.quality.coverage_ratio is not None
    assert result.quality.coverage_ratio > 0.6


def test_repetitive_low_texture_board_still_stitches() -> None:
    # 重复焊盘让 Lowe ratio 过滤后只剩少量稳定匹配，内点数可能低于 30；
    # 只要几何、重叠和纹理相关性成立，就应接受而不是直接判失败。
    canvas = make_repetitive_pcb_canvas()
    tiles = [crop(canvas, 0, 0), crop(canvas, 400, 0), crop(canvas, 400, 300)]

    result = stitch_frames(tiles)

    assert result.quality.passed is True
    assert result.image is not None
    assert len(result.quality.pairs) == 2
    assert all(pair.ok for pair in result.quality.pairs)
    assert all(pair.overlap_correlation > 0.5 for pair in result.quality.pairs)


def test_repetitive_boards_from_different_scenes_are_rejected() -> None:
    first = crop(make_repetitive_pcb_canvas(seed=3), 0, 0)
    second = crop(make_repetitive_pcb_canvas(seed=99), 400, 0)

    result = stitch_frames([first, second])

    assert result.quality.passed is False
    assert result.image is None


def test_overlap_keeps_one_frame_instead_of_averaging_misaligned_content() -> None:
    # 重叠区里两帧内容一致但亮度不同；加权平均会得到中间亮度（重影/发灰），
    # 正确做法是每个像素只保留离自身画面边界最远的那一帧。
    canvas = make_pcb_canvas()
    first = canvas[0:400, 0:500].copy()
    second = np.clip(
        canvas[0:400, 300:800].astype(np.float32) * 1.25, 0, 255
    ).astype(np.uint8)

    result = stitch_frames([first, second])

    assert result.quality.passed is True
    image = result.image
    assert image is not None
    # second 相对 first 右移 300 像素，重叠区为 x∈[300, 500)。
    # 接缝左侧应完全是 first 的像素，右侧应完全是 second（含 1.25 增益）的像素。
    left = image[200, 340].astype(np.int16)
    right = image[200, 460].astype(np.int16)
    assert np.abs(left - first[200, 340].astype(np.int16)).max() <= 2
    assert np.abs(right - second[200, 160].astype(np.int16)).max() <= 3


def test_insufficient_images_fails_with_stable_code() -> None:
    result = stitch_frames([make_serpentine_tiles(make_pcb_canvas())[0]])

    assert result.quality.passed is False
    assert result.quality.failure_code == "stitching_insufficient_images"
    assert result.quality.failure_reason == "insufficient_images"
    assert result.image is None


def test_blurred_frames_are_rejected_before_matching() -> None:
    blank = np.full((400, 500, 3), 120, dtype=np.uint8)

    result = stitch_frames([blank, blank.copy()])

    assert result.quality.passed is False
    assert result.quality.failure_code == "stitching_failed"
    assert result.quality.failure_reason == "blur"
    assert result.diagnostic_image is not None


def test_unrelated_frames_fail_instead_of_producing_fake_mosaic() -> None:
    first = crop(make_pcb_canvas(seed=7), 0, 0, width=350, height=280)
    second = crop(make_pcb_canvas(seed=99), 550, 420, width=350, height=280)

    result = stitch_frames([first, second])

    assert result.quality.passed is False
    assert result.quality.failure_code == "stitching_failed"
    assert result.quality.failure_reason in {
        "feature_insufficient",
        "homography_failed",
        "geometry_inconsistent",
        "overlap_insufficient",
    }
    assert result.image is None


def test_low_overlap_is_reported() -> None:
    canvas = make_pcb_canvas()
    first = crop(canvas, 0, 0, width=240, height=180)
    second = crop(canvas, 660, 520, width=240, height=180)

    result = stitch_frames([first, second])

    assert result.quality.passed is False
    assert result.quality.failure_reason in {
        "overlap_insufficient",
        "feature_insufficient",
        "geometry_inconsistent",
    }


def test_overlap_brightness_difference_is_rejected() -> None:
    canvas = make_pcb_canvas()
    tiles = make_serpentine_tiles(canvas)
    darker = np.clip(tiles[1].astype(np.float32) * 0.65, 0, 255).astype(np.uint8)

    result = stitch_frames([tiles[0], darker], options=StitchOptions(max_exposure_delta=10.0))

    assert result.quality.passed is False
    assert result.quality.failure_reason == "exposure_mismatch"


def test_identical_capture_is_stitched_with_duplicate_warning() -> None:
    tile = make_serpentine_tiles(make_pcb_canvas())[0]

    result = stitch_frames([tile, tile.copy()])

    assert result.quality.passed is True
    assert any(
        warning["code"] == "duplicate_capture" for warning in result.quality.warnings
    )


def test_output_is_downscaled_when_pixel_limit_is_exceeded() -> None:
    tiles = make_serpentine_tiles(make_pcb_canvas())

    result = stitch_frames(
        tiles,
        options=StitchOptions(max_output_pixels=120_000, max_output_dimension=10_000),
    )

    assert result.quality.passed is True
    assert result.image is not None
    assert result.image.shape[0] * result.image.shape[1] <= 130_000
    assert any(
        warning["code"] == "downscaled_output" for warning in result.quality.warnings
    )


def test_quality_diagnostics_are_serializable() -> None:
    result = stitch_frames(make_serpentine_tiles(make_pcb_canvas()))

    payload = result.quality.to_dict(include_internal=True)

    assert payload["passed"] is True
    assert payload["pairs"][0]["inliers"] > 0
    assert payload["frames"][0]["width"] == 500
    assert payload["frames"][0]["height"] == 400


def test_non_bgr_input_is_normalized() -> None:
    canvas = make_pcb_canvas()
    tiles = make_serpentine_tiles(canvas)
    gray_tiles = [cv2.cvtColor(tile, cv2.COLOR_BGR2GRAY) for tile in tiles]

    result = stitch_frames(gray_tiles)

    assert result.quality.passed is True
    assert result.image is not None
    assert result.image.shape[2] == 3
