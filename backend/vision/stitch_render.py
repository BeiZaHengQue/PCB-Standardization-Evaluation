"""拼接渲染：接缝网格校正 + 光度补偿 + 硬选。

渲染分三步，每一步都可以单独关闭：

1. ``warp_frames`` 把每帧变换到画布并计算距离权重；
2. ``seam_samples`` 沿归属接缝用 ECC 量残余平移，平滑成每帧的
   位移场（mesh），再直接从原帧单次重采样，避免二次插值造成模糊；
3. ``render`` 先把各帧低频亮度对齐到融合基准（消除归属色块），仍按
   距离权重硬选结构，只在归属边界窄带内做全频混合。

位移场只作用于帧内部，帧支撑边缘 8px 内收回 0，防止重采样到画幅外。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

import cv2
import numpy as np

# 帧支撑边缘的收边宽度：位移在这里逐渐收回到 0。
SUPPORT_TAPER_PX = 8.0
# 光度补偿在 1/8 尺度上估计，避免焊盘、丝印等结构被当成亮度差。
PHOTOMETRIC_SCALE = 8
PHOTOMETRIC_MEDIAN = 5
PHOTOMETRIC_GAIN_LIMIT = 0.35  # log 域最大补偿量，约 ±42%
PHOTOMETRIC_EPS = 6.0


@dataclass(frozen=True, slots=True)
class SeamOptions:
    """接缝网格校正参数；默认值来自真实会话的实测。"""

    cell: int = 16
    tile: int = 48
    stride: int = 24
    min_correlation: float = 0.65
    max_shift: float = 8.0
    max_displacement: float = 6.0
    field_sigma: float = 1.0


@dataclass(slots=True)
class WarpedFrames:
    images: list[np.ndarray]
    masks: list[np.ndarray]
    weights: list[np.ndarray]
    width: int
    height: int


def warp_frames(
    frames: Sequence[np.ndarray],
    transforms: Sequence[np.ndarray],
    width: int,
    height: int,
) -> WarpedFrames:
    """把每帧变换到画布，并算出“离自己画面边界最远”的归一化距离权重。"""

    images: list[np.ndarray] = []
    masks: list[np.ndarray] = []
    weights: list[np.ndarray] = []
    for frame, transform in zip(frames, transforms):
        image = cv2.warpPerspective(
            frame,
            transform,
            (width, height),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(0, 0, 0),
        )
        mask = cv2.warpPerspective(
            np.full(frame.shape[:2], 255, dtype=np.uint8),
            transform,
            (width, height),
            flags=cv2.INTER_NEAREST,
        )
        inside = mask > 0
        distance = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
        peak = float(distance.max())
        weight = np.zeros((height, width), dtype=np.float32)
        if peak > 0:
            weight[inside] = distance[inside] / peak
        weight[inside] = np.maximum(weight[inside], 1e-3)
        images.append(image)
        masks.append(inside)
        weights.append(weight)
    return WarpedFrames(images, masks, weights, width, height)


def ownership(weights: Sequence[np.ndarray], masks: Sequence[np.ndarray]) -> np.ndarray:
    """每个像素归哪一帧所有（距离权重最大者）。"""

    height, width = masks[0].shape
    best = np.zeros((height, width), dtype=np.float32)
    labels = np.full((height, width), -1, dtype=np.int16)
    for index, (weight, inside) in enumerate(zip(weights, masks)):
        replace = inside & ((weight > best) | (labels < 0))
        best[replace] = weight[replace]
        labels[replace] = index
    return labels


def _ecc_translation(
    a: np.ndarray,
    b: np.ndarray,
    mask: np.ndarray,
    options: SeamOptions,
) -> tuple[float, float, float] | None:
    gray_a = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gray_b = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY).astype(np.float32)
    warp = np.eye(2, 3, dtype=np.float32)
    criteria = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 50, 1e-5)
    try:
        correlation, warp = cv2.findTransformECC(
            gray_a,
            gray_b,
            warp,
            cv2.MOTION_TRANSLATION,
            criteria,
            mask,
            5,
        )
    except cv2.error:
        return None
    dx, dy = float(warp[0, 2]), float(warp[1, 2])
    if (
        abs(dx) > options.max_shift
        or abs(dy) > options.max_shift
        or correlation < options.min_correlation
    ):
        return None
    return dx, dy, float(correlation)


def seam_samples(
    warped: WarpedFrames,
    labels: np.ndarray,
    options: SeamOptions,
) -> list[tuple[int, int, int, int, float, float, float]]:
    """沿归属接缝逐块量测帧间平移。

    返回 ``(a, b, x, y, dx, dy, correlation)``；``(dx, dy)`` 是把帧 b
    对齐到帧 a 所需的平移（画布像素）。
    """

    tile, stride = options.tile, options.stride
    height, width = labels.shape
    masks = warped.masks
    samples: list[tuple[int, int, int, int, float, float, float]] = []
    for y in range(0, height - tile, stride):
        for x in range(0, width - tile, stride):
            ids = np.unique(labels[y : y + tile, x : x + tile])
            ids = [
                int(index)
                for index in ids
                if index >= 0
                and masks[index][y : y + tile, x : x + tile].mean() > 0.75
            ]
            if len(ids) < 2:
                continue
            for i in range(len(ids)):
                for j in range(i + 1, len(ids)):
                    a, b = ids[i], ids[j]
                    both = (
                        masks[a][y : y + tile, x : x + tile]
                        & masks[b][y : y + tile, x : x + tile]
                    )
                    if both.mean() < 0.6:
                        continue
                    result = _ecc_translation(
                        warped.images[a][y : y + tile, x : x + tile],
                        warped.images[b][y : y + tile, x : x + tile],
                        both.astype(np.uint8),
                        options,
                    )
                    if result is None:
                        continue
                    dx, dy, correlation = result
                    samples.append(
                        (a, b, x + tile // 2, y + tile // 2, dx, dy, correlation)
                    )
    return samples


def _fill_field(
    values: np.ndarray, valid: np.ndarray, sigma: float
) -> np.ndarray:
    """把稀疏格点按邻域填补并平滑；``values`` 形状 (gh, gw, 2)。"""

    values = values.copy()
    for _ in range(12):
        if valid.all():
            break
        blurred = cv2.GaussianBlur(values * valid[..., None], (0, 0), 1.0)
        blurred_weight = cv2.GaussianBlur(valid.astype(np.float32), (0, 0), 1.0)
        fill = (~valid) & (blurred_weight > 1e-3)
        values[fill] = blurred[fill] / blurred_weight[fill][..., None]
        valid = valid | fill
    values[~valid] = 0.0
    return cv2.GaussianBlur(values, (0, 0), sigma)


def _frame_displacement(
    samples: Sequence[tuple[int, int, int, int, float, float, float]],
    index: int,
    shape: tuple[int, int],
    options: SeamOptions,
) -> np.ndarray:
    """单帧的平滑位移场：接缝两侧各承担一半，同格取中值抑制误锁。"""

    height, width = shape
    columns = width // options.cell + 1
    rows = height // options.cell + 1
    buckets: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for a, b, x, y, dx, dy, _correlation in samples:
        if index not in (a, b):
            continue
        sign = 1.0 if index == b else -1.0
        cx = min(columns - 1, x // options.cell)
        cy = min(rows - 1, y // options.cell)
        buckets.setdefault((cy, cx), []).append(
            (sign * dx * 0.5, sign * dy * 0.5)
        )
    if not buckets:
        return np.zeros((height, width, 2), dtype=np.float32)

    values = np.zeros((rows, columns, 2), dtype=np.float32)
    valid = np.zeros((rows, columns), dtype=bool)
    for (cy, cx), items in buckets.items():
        values[cy, cx, 0] = float(np.median([item[0] for item in items]))
        values[cy, cx, 1] = float(np.median([item[1] for item in items]))
        valid[cy, cx] = True
    grid = _fill_field(values, valid, options.field_sigma)
    grid = np.clip(grid, -options.max_displacement, options.max_displacement)
    return cv2.resize(grid, (width, height), interpolation=cv2.INTER_LINEAR)


def _remap_from_source(
    frame: np.ndarray,
    transform: np.ndarray,
    displacement: np.ndarray,
    shape: tuple[int, int],
) -> np.ndarray:
    """单次插值：``canvas(x) = frame(T⁻¹ (x + disp))``。"""

    height, width = shape
    xx, yy = np.meshgrid(
        np.arange(width, dtype=np.float32), np.arange(height, dtype=np.float32)
    )
    cx = xx + displacement[..., 0]
    cy = yy + displacement[..., 1]
    inverse = np.linalg.inv(transform)
    denominator = inverse[2, 0] * cx + inverse[2, 1] * cy + inverse[2, 2]
    denominator = np.where(np.abs(denominator) < 1e-9, 1e-9, denominator)
    source_x = (inverse[0, 0] * cx + inverse[0, 1] * cy + inverse[0, 2]) / denominator
    source_y = (inverse[1, 0] * cx + inverse[1, 1] * cy + inverse[1, 2]) / denominator
    return cv2.remap(
        frame,
        source_x.astype(np.float32),
        source_y.astype(np.float32),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0),
    )


def apply_seam_correction(
    frames: Sequence[np.ndarray],
    transforms: Sequence[np.ndarray],
    warped: WarpedFrames,
    options: SeamOptions,
) -> tuple[list[np.ndarray], dict[str, Any]]:
    """把接缝残差补进每帧的平滑位移场，并直接从原帧重采样。"""

    labels = ownership(warped.weights, warped.masks)
    samples = seam_samples(warped, labels, options)
    shape = (warped.height, warped.width)
    corrected: list[np.ndarray] = []
    max_displacement = 0.0
    for index, frame in enumerate(frames):
        displacement = _frame_displacement(samples, index, shape, options)
        # 帧支撑边缘把位移收回到 0，避免重采样到画幅外产生黑边。
        inside = cv2.distanceTransform(
            warped.masks[index].astype(np.uint8), cv2.DIST_L2, 5
        )
        taper = np.clip(inside / SUPPORT_TAPER_PX, 0.0, 1.0).astype(np.float32)
        displacement = displacement * taper[..., None]
        peak = float(np.abs(displacement).max()) if displacement.size else 0.0
        max_displacement = max(max_displacement, peak)
        if peak < 1e-3:
            # 该帧没有需要修正的接缝，复用已 warp 的图，省一次重采样。
            corrected.append(warped.images[index])
            continue
        corrected.append(
            _remap_from_source(frame, transforms[index], displacement, shape)
        )
    info = {
        "samples": len(samples),
        "max_displacement_px": round(max_displacement, 2),
    }
    return corrected, info


def _downscale(image: np.ndarray, width: int, height: int) -> np.ndarray:
    return cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)


def photometric_gains(
    images: Sequence[np.ndarray],
    weights: Sequence[np.ndarray],
    width: int,
    height: int,
    blur_sigma: float,
) -> tuple[list[np.ndarray], tuple[int, int]]:
    """估计每帧的低频增益场；返回 1/8 尺度场和该尺度尺寸。

    基准是各帧按距离权重融合后的低频。逐点差值先做中值滤波压掉结构，
    再平滑并以指数还原，只在渲染时上采样到全分辨率。
    """

    small_width = max(1, width // PHOTOMETRIC_SCALE)
    small_height = max(1, height // PHOTOMETRIC_SCALE)
    small = [_downscale(image, small_width, small_height) for image in images]
    small_weights = [
        _downscale(weight, small_width, small_height) for weight in weights
    ]
    accum = np.zeros((small_height, small_width, 3), dtype=np.float32)
    total = np.zeros((small_height, small_width), dtype=np.float32)
    for image, weight in zip(small, small_weights):
        accum += image.astype(np.float32) * weight[..., None]
        total += weight
    reference = accum / np.maximum(total, 1e-6)[..., None]

    fields: list[np.ndarray] = []
    for image, weight in zip(small, small_weights):
        mask = weight > 1e-3
        difference = np.log(reference + PHOTOMETRIC_EPS) - np.log(
            image.astype(np.float32) + PHOTOMETRIC_EPS
        )
        difference = difference * mask[..., None]
        difference = cv2.medianBlur(difference.astype(np.float32), PHOTOMETRIC_MEDIAN)
        difference = np.clip(
            difference, -PHOTOMETRIC_GAIN_LIMIT, PHOTOMETRIC_GAIN_LIMIT
        )
        difference = cv2.GaussianBlur(difference, (0, 0), blur_sigma)
        fields.append(np.exp(difference).astype(np.float32))
    return fields, (small_width, small_height)


def _boundary_ramp(labels: np.ndarray, feather: int) -> np.ndarray:
    """归属边界窄带内从“完全取归属帧”过渡到“加权平均”的系数。"""

    if feather <= 0:
        return np.zeros(labels.shape, dtype=np.float32)
    blurred = cv2.GaussianBlur(labels.astype(np.float32), (0, 0), 1.0)
    boundary = (np.abs(blurred - labels.astype(np.float32)) > 0.01).astype(np.uint8)
    distance = cv2.distanceTransform(255 - boundary * 255, cv2.DIST_L2, 5)
    return np.clip(1.0 - distance / float(feather), 0.0, 1.0).astype(np.float32)


def render(
    warped: Sequence[np.ndarray],
    masks: Sequence[np.ndarray],
    weights: Sequence[np.ndarray],
    *,
    width: int,
    height: int,
    gains: tuple[list[np.ndarray], tuple[int, int]] | None = None,
    feather: int = 6,
) -> np.ndarray:
    """光度补偿后按距离权重硬选，归属边界窄带内混合。"""

    labels = ownership(weights, masks)
    ramp = _boundary_ramp(labels, feather)
    blend_indices = np.flatnonzero(ramp.ravel() > 0.0)
    ramp_flat = ramp.ravel()
    accum = np.zeros((len(blend_indices), 3), dtype=np.float32)
    total = np.zeros(len(blend_indices), dtype=np.float32)

    best = np.zeros((height, width), dtype=np.float32)
    winner = np.zeros((height, width, 3), dtype=np.uint8)
    for index, (image, weight, inside) in enumerate(zip(warped, weights, masks)):
        if gains is not None:
            small_fields, small_size = gains
            field = cv2.resize(
                small_fields[index], (width, height), interpolation=cv2.INTER_CUBIC
            )
            corrected = np.clip(
                image.astype(np.float32) * field, 0, 255
            ).astype(np.uint8)
        else:
            corrected = image

        replace = inside & ((weight > best) | (labels < 0))
        winner[replace] = corrected[replace]
        best[replace] = weight[replace]

        if len(blend_indices):
            pixels = corrected.reshape(-1, 3)[blend_indices].astype(np.float32)
            weight_flat = weight.ravel()[blend_indices]
            accum += pixels * weight_flat[:, None]
            total += weight_flat

    if len(blend_indices):
        blended = accum / np.maximum(total, 1e-6)[:, None]
        winner_flat = winner.reshape(-1, 3)
        k = ramp_flat[blend_indices][:, None]
        winner_flat[blend_indices] = np.clip(
            winner_flat[blend_indices].astype(np.float32)
            + k * (blended - winner_flat[blend_indices].astype(np.float32)),
            0,
            255,
        ).astype(np.uint8)
    return winner
