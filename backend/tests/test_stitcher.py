from __future__ import annotations

import cv2
import numpy as np
import pytest

from backend.vision.stitcher import StitchOptions, stitch_frames


def make_pcb_canvas(width: int = 900, height: int = 700, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    image = np.full((height, width, 3), (28, 52, 34), dtype=np.uint8)

    # 焊盘、走线、器件和丝印，外加全图纹理，保证裁切后仍有足够特征点。
    for _ in range(160):
        x1, y1 = int(rng.integers(0, width)), int(rng.integers(0, height))
        x2, y2 = int(rng.integers(0, width)), int(rng.integers(0, height))
        cv2.line(image, (x1, y1), (x2, y2), (60, 170, 90), 1, cv2.LINE_AA)
    for _ in range(70):
        x, y = int(rng.integers(0, width - 40)), int(rng.integers(0, height - 30))
        w, h = int(rng.integers(8, 40)), int(rng.integers(8, 30))
        cv2.rectangle(image, (x, y), (x + w, y + h), (25, 25, 190), -1)
        cv2.rectangle(image, (x + 2, y + 2), (x + w - 2, y + h - 2), (110, 110, 110), -1)
    for _ in range(90):
        x, y = int(rng.integers(0, width)), int(rng.integers(0, height))
        cv2.circle(image, (x, y), int(rng.integers(2, 7)), (210, 190, 40), -1)
    for index in range(50):
        x, y = int(rng.integers(0, width - 60)), int(rng.integers(20, height - 10))
        cv2.putText(
            image,
            f"R{index + 1}",
            (x, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (230, 230, 230),
            1,
            cv2.LINE_AA,
        )
    texture = rng.normal(0, 5, image.shape).astype(np.float32)
    return np.clip(image.astype(np.float32) + texture, 0, 255).astype(np.uint8)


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
