from __future__ import annotations

import cv2
import numpy as np

from backend.tests.helpers import make_pcb_canvas
from backend.vision.stitch_render import (
    SeamOptions,
    WarpedFrames,
    apply_seam_correction,
    ownership,
    photometric_gains,
    seam_samples,
    warp_frames,
)


def test_photometric_gains_normalize_brightness_to_fused_reference() -> None:
    # 两帧只差整体亮度；参考是加权融合后的亮度，补偿后应把两帧拉回同一水平。
    dark = np.full((128, 128, 3), 60, dtype=np.uint8)
    bright = np.full((128, 128, 3), 75, dtype=np.uint8)
    weights = [np.ones((128, 128), dtype=np.float32) for _ in range(2)]

    fields, size = photometric_gains([dark, bright], weights, 128, 128, blur_sigma=1.5)

    assert size == (16, 16)
    assert float(fields[0].mean()) > 1.05
    assert float(fields[1].mean()) < 0.95
    # 两帧补偿后的亮度应接近参考值（60 与 75 的均值 67.5）。
    assert abs(60 * float(fields[0].mean()) - 67.5) < 2.0
    assert abs(75 * float(fields[1].mean()) - 67.5) < 2.0


def _synthetic_misaligned_pair(shift: int = 2):
    """两帧内容相差 ``shift`` 像素，但变换认为它们已对齐。"""

    canvas = make_pcb_canvas(width=900, height=500)
    frame_a = canvas[0:400, 0:500].copy()
    # 第二帧真实内容比变换声称的位置向右多偏了 shift 像素。
    frame_b = canvas[0:400, 200 + shift : 700 + shift].copy()
    transform_b = np.array(
        [[1.0, 0.0, 200.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64
    )
    return [frame_a, frame_b], [np.eye(3), transform_b]


def _median_residual(warped: WarpedFrames) -> float:
    labels = ownership(warped.weights, warped.masks)
    samples = seam_samples(warped, labels, SeamOptions())
    assert samples
    return float(np.median([abs(item[4]) + abs(item[5]) for item in samples]))


def test_seam_correction_reduces_synthetic_translation() -> None:
    frames, transforms = _synthetic_misaligned_pair(shift=2)
    warped = warp_frames(frames, transforms, 700, 400)

    before = _median_residual(warped)
    corrected, info = apply_seam_correction(frames, transforms, warped, SeamOptions())
    after_warped = WarpedFrames(
        corrected, warped.masks, warped.weights, warped.width, warped.height
    )
    after = _median_residual(after_warped)

    assert before > 1.0
    assert after < 0.6
    assert info["samples"] > 0
    assert info["max_displacement_px"] > 0.5


def test_seam_correction_is_noop_when_frames_already_aligned() -> None:
    frames, transforms = _synthetic_misaligned_pair(shift=0)
    warped = warp_frames(frames, transforms, 700, 400)

    corrected, info = apply_seam_correction(frames, transforms, warped, SeamOptions())

    assert info["max_displacement_px"] < 1.0
    # 没有可修的接缝时直接复用已 warp 的图，不做额外的重采样。
    assert all(a is b for a, b in zip(corrected, warped.images))


def test_warp_frames_weights_follow_distance_to_frame_border() -> None:
    canvas = make_pcb_canvas()
    tile = canvas[0:400, 0:500].copy()
    # 画布必须比单帧大，掩码外才有零像素；否则 distanceTransform 无边界可测。
    transform = np.array(
        [[1.0, 0.0, 100.0], [0.0, 1.0, 50.0], [0.0, 0.0, 1.0]], dtype=np.float64
    )
    warped = warp_frames([tile], [transform], 700, 500)

    weight = warped.weights[0]
    assert weight[250, 350] > 0.99  # 画面中心（帧内坐标 250,200）
    assert weight[250, 102] < 0.05  # 左边缘内 2px
    assert weight[0, 0] == 0.0  # 画幅外
    assert warped.masks[0][250, 350]
    assert not warped.masks[0][0, 0]
    assert int(warped.images[0].sum()) > 0
