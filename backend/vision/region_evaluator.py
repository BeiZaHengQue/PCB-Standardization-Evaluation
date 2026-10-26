"""按标准模板逐框比对待测板区域（元件评估 MVP）。

不做元件识别，只回答“这个已确认标注框里的画面，和标准板同一位置还像不像”：

- 先在小窗口内做归一化互相关，找最佳位移；
- 再在最佳位移处算灰度 SSIM，作为外观相似度；
- 外观够像且位移小 → ``pass``；外观像但位移大 → ``shifted``；
  外观对不上 → ``changed``；框太小、纹理太少或落在板外 → ``unknown``。

阈值分两档：默认 ``pass_score`` 与按元件类别覆盖的 ``category_pass_scores``。
真实同板样本显示焊点高光与金属件反光会把 SSIM 压到 0.8 以下；而把参考框和
别的位置（相当于元件缺失/错件）比对时 SSIM 最高只有 0.69，因此按类别放宽
仍保留大变化的检出。``shift_px`` 按全局重投影误差（实测 1~1.5px）与局部
形变余量取 5px。板外区域（矫正图黑边）不参与结论，一律 ``unknown``。

阈值来自两块真实板的同板重拍（138 个框、无已知缺陷），只能算初步标定：
真实缺陷样本与更多板型仍需补测；未知一律 ``unknown``，不把“看不清”写成“通过”。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np

STATUS_PASS = "pass"
STATUS_SHIFTED = "shifted"
STATUS_CHANGED = "changed"
STATUS_UNKNOWN = "unknown"


@dataclass(slots=True, frozen=True)
class RegionEvalOptions:
    """阈值与搜索范围。

    ``pass_score`` 是灰度 SSIM 门槛；``category_pass_scores`` 按
    ``component_name`` 覆盖默认门槛（未命中的类别用 ``pass_score``）。
    ``shift_px`` 是允许的位移。

    搜索窗口按框尺寸的 ``search_padding_ratio`` 外扩，并夹在
    ``search_min_px`` / ``search_max_px`` 之间，避免大框搜到远处同名结构。

    参考图里近黑像素（``< dark_pixel_level``）占比达到
    ``outside_dark_ratio`` 时判为板外区域：矫正图的黑边没有可比对的板面，
    不参与通过/不通过结论。
    """

    pass_score: float = 0.85
    category_pass_scores: Mapping[str, float] = field(default_factory=dict)
    shift_px: float = 5.0
    min_region_px: int = 8
    min_detail_std: float = 6.0
    search_padding_ratio: float = 0.15
    search_min_px: int = 6
    search_max_px: int = 24
    dark_pixel_level: int = 25
    outside_dark_ratio: float = 0.3


@dataclass(slots=True)
class RegionEvaluation:
    annotation_id: str
    status: str
    score: float | None
    offset_px: float | None
    bbox_px: list[int]
    reason: str | None
    # 最佳匹配相对原框的像素平移；证据图用它定位待测 patch。
    dx: int = 0
    dy: int = 0


def evaluate_regions(
    reference: np.ndarray,
    moving: np.ndarray,
    annotations: list[dict[str, Any]],
    options: RegionEvalOptions | None = None,
) -> list[RegionEvaluation]:
    """逐框比较标准模板图与对齐后的待测图。

    ``annotations`` 的 ``bbox_norm`` 必须相对 ``reference`` 坐标系
    （即模板矫正图）；坐标系不符的标注应由调用方过滤掉。
    """

    opts = options or RegionEvalOptions()
    reference_gray = _to_gray(reference)
    moving_gray = _to_gray(moving)
    if reference_gray.shape != moving_gray.shape:
        moving_gray = cv2.resize(
            moving_gray,
            (reference_gray.shape[1], reference_gray.shape[0]),
            interpolation=cv2.INTER_AREA,
        )

    return [
        _evaluate_one(reference_gray, moving_gray, record, opts)
        for record in annotations
    ]


def _evaluate_one(
    reference: np.ndarray,
    moving: np.ndarray,
    record: dict[str, Any],
    options: RegionEvalOptions,
) -> RegionEvaluation:
    annotation_id = str(record.get("id") or "")
    bbox = record.get("bbox_norm") or {}
    height, width = reference.shape[:2]
    x0, y0, x1, y1 = _pixel_box(bbox, width, height)
    bbox_px = [x0, y0, x1 - x0, y1 - y0]

    if x1 - x0 < options.min_region_px or y1 - y0 < options.min_region_px:
        return _unknown(
            annotation_id, bbox_px, None, "region_too_small"
        )

    reference_patch = reference[y0:y1, x0:x1]
    dark_ratio = float(
        (reference_patch < options.dark_pixel_level).mean()
    )
    if dark_ratio >= options.outside_dark_ratio:
        return _unknown(annotation_id, bbox_px, None, "region_outside_board")
    if float(reference_patch.std()) < options.min_detail_std:
        return _unknown(
            annotation_id, bbox_px, None, "reference_region_has_low_detail"
        )

    padding = int(
        round(max(x1 - x0, y1 - y0) * options.search_padding_ratio)
    )
    padding = max(options.search_min_px, min(options.search_max_px, padding))
    search_x0 = max(0, x0 - padding)
    search_y0 = max(0, y0 - padding)
    search_x1 = min(width, x1 + padding)
    search_y1 = min(height, y1 + padding)
    search = moving[search_y0:search_y1, search_x0:search_x1]

    if (
        search.shape[0] < reference_patch.shape[0]
        or search.shape[1] < reference_patch.shape[1]
    ):
        # 框贴边导致搜索窗装不下模板：退化为原位比较，位移记 0。
        moving_patch = moving[y0:y1, x0:x1]
        offset_x = offset_y = 0
    else:
        scores = cv2.matchTemplate(
            search, reference_patch, cv2.TM_CCOEFF_NORMED
        )
        _, _, _, best = cv2.minMaxLoc(scores)
        best_x = search_x0 + best[0]
        best_y = search_y0 + best[1]
        offset_x = best_x - x0
        offset_y = best_y - y0
        moving_patch = moving[
            best_y : best_y + reference_patch.shape[0],
            best_x : best_x + reference_patch.shape[1],
        ]

    score = _ssim(reference_patch, moving_patch)
    offset = float(np.hypot(offset_x, offset_y))
    category = str(record.get("component_name") or "")
    pass_score = float(
        options.category_pass_scores.get(category, options.pass_score)
    )
    if score >= pass_score:
        if offset > options.shift_px:
            return RegionEvaluation(
                annotation_id=annotation_id,
                status=STATUS_SHIFTED,
                score=round(score, 4),
                offset_px=round(offset, 2),
                bbox_px=bbox_px,
                reason="shift_exceeds_threshold",
                dx=int(offset_x),
                dy=int(offset_y),
            )
        return RegionEvaluation(
            annotation_id=annotation_id,
            status=STATUS_PASS,
            score=round(score, 4),
            offset_px=round(offset, 2),
            bbox_px=bbox_px,
            reason=None,
            dx=int(offset_x),
            dy=int(offset_y),
        )

    return RegionEvaluation(
        annotation_id=annotation_id,
        status=STATUS_CHANGED,
        score=round(score, 4),
        offset_px=round(offset, 2),
        bbox_px=bbox_px,
        reason="appearance_differs",
        dx=int(offset_x),
        dy=int(offset_y),
    )


def _unknown(
    annotation_id: str,
    bbox_px: list[int],
    score: float | None,
    reason: str,
) -> RegionEvaluation:
    return RegionEvaluation(
        annotation_id=annotation_id,
        status=STATUS_UNKNOWN,
        score=score,
        offset_px=None,
        bbox_px=bbox_px,
        reason=reason,
    )


def _pixel_box(
    bbox: dict[str, Any], width: int, height: int
) -> tuple[int, int, int, int]:
    x = float(bbox.get("x", 0.0))
    y = float(bbox.get("y", 0.0))
    box_width = float(bbox.get("width", 0.0))
    box_height = float(bbox.get("height", 0.0))
    x0 = int(round(x * width))
    y0 = int(round(y * height))
    x1 = int(round((x + box_width) * width))
    y1 = int(round((y + box_height) * height))
    x0 = max(0, min(width - 1, x0))
    y0 = max(0, min(height - 1, y0))
    x1 = max(x0 + 1, min(width, x1))
    y1 = max(y0 + 1, min(height, y1))
    return x0, y0, x1, y1


def _to_gray(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return image
    if image.shape[2] == 4:
        image = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def _ssim(left: np.ndarray, right: np.ndarray) -> float:
    """灰度 SSIM；不引入 scikit-image，避免新增依赖。"""

    a = left.astype(np.float64)
    b = right.astype(np.float64)
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    kernel = (7, 7)
    sigma = 1.5
    mu_a = cv2.GaussianBlur(a, kernel, sigma)
    mu_b = cv2.GaussianBlur(b, kernel, sigma)
    mu_a2 = mu_a * mu_a
    mu_b2 = mu_b * mu_b
    mu_ab = mu_a * mu_b
    sigma_a2 = cv2.GaussianBlur(a * a, kernel, sigma) - mu_a2
    sigma_b2 = cv2.GaussianBlur(b * b, kernel, sigma) - mu_b2
    sigma_ab = cv2.GaussianBlur(a * b, kernel, sigma) - mu_ab
    numerator = (2.0 * mu_ab + c1) * (2.0 * sigma_ab + c2)
    denominator = (mu_a2 + mu_b2 + c1) * (sigma_a2 + sigma_b2 + c2)
    ssim_map = numerator / np.maximum(denominator, 1e-12)
    return float(np.clip(ssim_map, -1.0, 1.0).mean())
