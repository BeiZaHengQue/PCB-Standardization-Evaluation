"""按标准模板逐框比对待测板区域（元件评估 MVP）。

不做元件识别，只回答“这个已确认标注框里的画面，和标准板同一位置还像不像”：

- 在框短边 1/3 的外扩窗口内做归一化互相关（``TM_CCOEFF_NORMED``），
  取最高分与对应位移；
- 低对比度区域先做 CLAHE，避免归一化互相关在平坦区域失真；
- 分数够高且位移小 → ``pass``；分数够高但位移大 → ``shifted``；
  分数不够 → ``changed``；框太小、纹理太少或落在板外 → ``unknown``。

相似度用归一化互相关而不是灰度 SSIM：归一化互相关对整体亮度与对比度差异
不敏感，换板/换光照时分数漂移更小。默认阈值 ``pass_score=0.63`` 来自
2026-10-30 的阈值分布实测（1946 个样本、7 个套件）：

- 同板真实框 p05 = 0.870、最低 0.791；同板错件位置 p95 = 0.395、最高 0.533。
  取 0.63 时真实误判 0/80、错件漏检 0/230（取 0.45 时真实 0/80、漏检 3/230）。
- 跨板真实 p05 = 0.285、错件 p95 = 0.440，两者**完全重叠**，任何单阈值都分不开：
  跨板场景本就不该纳入逐框比对，靠对齐内点比例告警要求人工复核。
- 按类阈值目前不可行：488 个真实框里 192 个（39%）模型框不到（IoU < 0.30），
  部分类别真实样本为 0。``category_pass_scores`` 里的旧四类条目是上一版权重
  标定的，对 14 类新模型不命中，全部回退到 ``pass_score``，需按新类别重标。

``shift_px`` 取 15：跨板时拼接与单应残差实测 0~14.32px（中位 5.1、p90 13.89），
小于该量的位移分不清是形变还是元件偏移，一律不报 ``shifted``；同板重拍实测
3~4px，远低于该线，不会误报。代价是小于 15px 的真实元件偏移在跨板场景检不出。
板外区域（矫正图黑边）不参与结论，一律 ``unknown``。

标定局限：只有两块板、零真实缺陷样本，错件分布是用板面其他位置模拟的乐观估计，
真实缺陷（错件、虚焊、立碑）可能比模拟更容易与正常件混淆；未知一律 ``unknown``，
不把“看不清”写成“通过”。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import math

import cv2
import numpy as np

from backend.vision.polarity import PolarityOptions, polarity_mismatch

STATUS_PASS = "pass"
STATUS_SHIFTED = "shifted"
STATUS_CHANGED = "changed"
STATUS_UNKNOWN = "unknown"

# 焊点跨板时区分度不足，单独留一个标记供上层提示人工复核。
WARNING_SOLDER_JOINT_UNRELIABLE = "region_solder_joint_unreliable"


@dataclass(slots=True, frozen=True)
class RegionEvalOptions:
    """阈值与搜索范围。

    ``pass_score`` 是归一化互相关的门槛；``category_pass_scores`` 按
    ``component_name`` 覆盖默认门槛（未命中的类别用 ``pass_score``）。
    ``shift_px`` 是允许的位移。

    搜索窗口按框**短边**的 ``search_padding_ratio`` 外扩，下限 ``search_min_px``、
    上限 ``search_max_px``。旧 PyQt 实现用的是 ``max(10, min(w//3, h//3))``，
    这里保留同一口径：窄长框按短边外扩，避免搜到相邻元件。

    参考图里近黑像素（``< dark_pixel_level``）或近白像素（``> bright_pixel_level``）
    占比达到 ``outside_dark_ratio`` 时判为板外区域：矫正图的背景没有可比对的
    板面，不参与通过/不通过结论。背景色可配（默认白），所以两侧都要判。

    ``enhance_contrast`` 为真时，模板或搜索区域的灰度标准差低于
    ``enhance_contrast_std`` 就做一次 CLAHE，抑制反光不均导致的假低分。

    ``mirror_check`` 为真时额外把模板旋转 180° 再匹配一次，结果放进
    ``RegionEvaluation.flipped_score``，供评分判定“装反”；不改变本模块
    对 pass/shifted/changed 的结论。
    """

    pass_score: float = 0.63
    category_pass_scores: Mapping[str, float] = field(default_factory=dict)
    shift_px: float = 15.0
    min_region_px: int = 8
    min_detail_std: float = 6.0
    search_padding_ratio: float = 1.0 / 3.0
    search_min_px: int = 10
    search_max_px: int = 240
    dark_pixel_level: int = 25
    bright_pixel_level: int = 245
    outside_dark_ratio: float = 0.3
    enhance_contrast: bool = True
    enhance_contrast_std: float = 35.0
    enhance_clip_limit: float = 1.5
    mirror_check: bool = True
    # 电解电容极性（白条纹极角）；只对配置的类别计算，判不了返回 None。
    polarity: PolarityOptions = field(default_factory=PolarityOptions)


@dataclass(slots=True)
class RegionEvaluation:
    annotation_id: str
    status: str
    # 归一化互相关最高分（-1~1），不再是对称的灰度 SSIM。
    score: float | None
    offset_px: float | None
    bbox_px: list[int]
    reason: str | None
    # 最佳匹配相对原框的像素平移；证据图用它定位待测 patch。
    dx: int = 0
    dy: int = 0
    # 模板旋转 180° 后的最高匹配分；用于判定装反，不参与本模块状态。
    flipped_score: float | None = None
    # 待测 patch 与标准 patch 的细节强度比（Laplacian 方差之比）。
    # 漏装时该位置只剩焊盘/板面，比值通常远低于 1。
    detail_ratio: float | None = None
    # 电解电容白条纹极角判装反：True 判装反、False 方向一致、None 判不了。
    polarity_mismatch: bool | None = None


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

    clahe = (
        cv2.createCLAHE(
            clipLimit=opts.enhance_clip_limit, tileGridSize=(4, 4)
        )
        if opts.enhance_contrast
        else None
    )
    return [
        _evaluate_one(
            reference,
            moving,
            reference_gray,
            moving_gray,
            record,
            opts,
            clahe,
        )
        for record in annotations
    ]


def _evaluate_one(
    reference_color: np.ndarray,
    moving_color: np.ndarray,
    reference: np.ndarray,
    moving: np.ndarray,
    record: dict[str, Any],
    options: RegionEvalOptions,
    clahe: cv2.CLAHE | None,
) -> RegionEvaluation:
    annotation_id = str(record.get("id") or "")
    bbox = record.get("bbox_norm") or {}
    height, width = reference.shape[:2]
    box = _pixel_box(bbox, width, height)
    if box is None:
        return _unknown(annotation_id, [0, 0, 0, 0], None, "invalid_bbox")
    x0, y0, x1, y1 = box
    bbox_px = [x0, y0, x1 - x0, y1 - y0]

    if x1 - x0 < options.min_region_px or y1 - y0 < options.min_region_px:
        return _unknown(
            annotation_id, bbox_px, None, "region_too_small"
        )

    reference_patch = reference[y0:y1, x0:x1]
    dark_ratio = float(
        (reference_patch < options.dark_pixel_level).mean()
    )
    brightest = (
        reference_patch
        if reference_patch.ndim == 2
        else reference_patch.min(axis=2)
    )
    bright_ratio = float((brightest > options.bright_pixel_level).mean())
    if max(dark_ratio, bright_ratio) >= options.outside_dark_ratio:
        return _unknown(annotation_id, bbox_px, None, "region_outside_board")
    if float(reference_patch.std()) < options.min_detail_std:
        return _unknown(
            annotation_id, bbox_px, None, "reference_region_has_low_detail"
        )

    short_edge = min(x1 - x0, y1 - y0)
    padding = int(round(short_edge * options.search_padding_ratio))
    padding = max(options.search_min_px, min(options.search_max_px, padding))
    search_x0 = max(0, x0 - padding)
    search_y0 = max(0, y0 - padding)
    search_x1 = min(width, x1 + padding)
    search_y1 = min(height, y1 + padding)
    search = moving[search_y0:search_y1, search_x0:search_x1]

    flipped_score: float | None = None
    if (
        search.shape[0] < reference_patch.shape[0]
        or search.shape[1] < reference_patch.shape[1]
    ):
        # 框贴边导致搜索窗装不下模板：退化为原位比较，位移记 0。
        moving_patch = moving[y0:y1, x0:x1]
        match_x, match_y = x0, y0
        offset_x = offset_y = 0
        score = 0.0
    else:
        template = _maybe_enhance(reference_patch, options, clahe)
        window = _maybe_enhance(search, options, clahe)
        scores = cv2.matchTemplate(
            window, template, cv2.TM_CCOEFF_NORMED
        )
        # 平坦区域可能产生 NaN/inf，统一压成“不可信”的低分。
        scores = np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)
        _, max_score, _, best = cv2.minMaxLoc(scores)
        score = float(max_score)
        best_x = search_x0 + best[0]
        best_y = search_y0 + best[1]
        match_x, match_y = best_x, best_y
        offset_x = best_x - x0
        offset_y = best_y - y0
        moving_patch = moving[
            best_y : best_y + reference_patch.shape[0],
            best_x : best_x + reference_patch.shape[1],
        ]
        flipped_score = _peak_flipped_score(window, template, options)

    component_name = str(record.get("component_name") or "")
    polarity = _polarity_result(
        reference_color,
        moving_color,
        x0,
        y0,
        x1,
        y1,
        match_x,
        match_y,
        component_name,
        options,
    )

    detail_ratio = _detail_ratio(reference_patch, moving_patch)
    offset = float(np.hypot(offset_x, offset_y))
    pass_score = float(
        options.category_pass_scores.get(component_name, options.pass_score)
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
                flipped_score=flipped_score,
                detail_ratio=detail_ratio,
                polarity_mismatch=polarity,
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
            flipped_score=flipped_score,
            detail_ratio=detail_ratio,
            polarity_mismatch=polarity,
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
        flipped_score=flipped_score,
        detail_ratio=detail_ratio,
        polarity_mismatch=polarity,
    )


def _polarity_result(
    reference_color: np.ndarray,
    moving_color: np.ndarray,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    match_x: int,
    match_y: int,
    component_name: str,
    options: RegionEvalOptions,
) -> bool | None:
    """切出标准/待测彩色 patch 做极角判定；非电容类别直接跳过。"""

    if component_name not in options.polarity.categories:
        return None
    height = y1 - y0
    width = x1 - x0
    reference_patch = reference_color[y0:y1, x0:x1]
    moving_patch = moving_color[
        match_y : match_y + height,
        match_x : match_x + width,
    ]
    if (
        moving_patch.shape[0] != reference_patch.shape[0]
        or moving_patch.shape[1] != reference_patch.shape[1]
    ):
        return None
    return polarity_mismatch(
        reference_patch,
        moving_patch,
        component_name,
        options.polarity,
    )


def _peak_flipped_score(
    window: np.ndarray,
    template: np.ndarray,
    options: RegionEvalOptions,
) -> float | None:
    """模板旋转 180° 后在搜索窗内的最高匹配分；用于判定装反。"""

    if not options.mirror_check:
        return None
    flipped = cv2.rotate(template, cv2.ROTATE_180)
    scores = cv2.matchTemplate(window, flipped, cv2.TM_CCOEFF_NORMED)
    scores = np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)
    return round(float(np.max(scores)), 4)


def _detail_ratio(
    reference_patch: np.ndarray, moving_patch: np.ndarray
) -> float | None:
    """待测与标准 patch 的细节强度比（Laplacian 方差之比）。

    漏装时待测位置只剩焊盘或板面，纹理远少于标准元件，比值明显小于 1；
    标准 patch 本身平坦（方差为 0）时无从比较，返回 None。
    """

    reference_detail = float(cv2.Laplacian(reference_patch, cv2.CV_64F).var())
    if reference_detail <= 0.0:
        return None
    moving_detail = float(cv2.Laplacian(moving_patch, cv2.CV_64F).var())
    return round(moving_detail / reference_detail, 4)


def _maybe_enhance(
    patch: np.ndarray,
    options: RegionEvalOptions,
    clahe: cv2.CLAHE | None,
) -> np.ndarray:
    """低对比度区域做 CLAHE；否则原样返回。"""

    if clahe is None:
        return patch
    if float(np.std(patch)) >= options.enhance_contrast_std:
        return patch
    return clahe.apply(patch)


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
) -> tuple[int, int, int, int] | None:
    try:
        x = float(bbox.get("x", 0.0))
        y = float(bbox.get("y", 0.0))
        box_width = float(bbox.get("width", 0.0))
        box_height = float(bbox.get("height", 0.0))
    except (TypeError, ValueError):
        return None
    # 损坏/手改的 JSON 可能带 NaN/inf，int(round(...)) 会直接抛异常。
    if not all(math.isfinite(value) for value in (x, y, box_width, box_height)):
        return None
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
