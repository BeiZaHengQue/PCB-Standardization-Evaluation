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

    纯背景框（紧裁后填的白/黑背景）纹理极低，由 ``min_detail_std`` 判为
    ``reference_region_has_low_detail``，不参与结论；不再按颜色占比猜板外，
    避免黑色元件（接口、数码管）被误伤。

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
    # 平面旋转搜索范围与步长（2026-12-01）：相机没摆平会让元件整体转动，
    # 只比平移会把旋转件误判成偏移。0 关闭多角度匹配。
    max_rotation_deg: float = 10.0
    rotation_step_deg: float = 2.0
    # 匹配前把搜索窗直方图匹配到模板。实测对光照差异大的图反而更差
    # （窗口含背景，直方图不匹配），默认关闭，留作实验开关。
    match_histograms: bool = False
    enhance_contrast: bool = True
    enhance_contrast_std: float = 35.0
    enhance_clip_limit: float = 1.5
    mirror_check: bool = True
    # 电解电容极性（白条纹极角）；只对配置的类别计算，判不了返回 None。
    polarity: PolarityOptions = field(default_factory=PolarityOptions)
    # 错装识别（2026-11-30）：主模板不合格时，用标准板上其他类别的代表模板
    # 多尺度匹配；某类别过它自己的阈值且与次高分差够大，就认为错装成了它。
    wrong_check: bool = True
    wrong_scales: tuple[float, ...] = (0.8, 1.0, 1.25)
    wrong_gap: float = 0.05
    wrong_representatives: int = 3
    # 漏装证据：框中心与板面背景的 Lab 色差；中心露出板面时色差很小。
    missing_center_delta: float = 20.0
    # 按类别的偏移合格线；未命中的类别用 shift_px。
    category_shift_px: Mapping[str, float] = field(default_factory=dict)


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
    # 最佳匹配的平面旋转角（度）；2026-12-01 起多角度匹配输出，暂只记录。
    rotation_deg: float | None = None
    # 模板旋转 180° 后的最高匹配分；用于判定装反，不参与本模块状态。
    flipped_score: float | None = None
    # 待测 patch 与标准 patch 的细节强度比（Laplacian 方差之比）。
    # 漏装时该位置只剩焊盘/板面，比值通常远低于 1。
    detail_ratio: float | None = None
    # 电解电容白条纹极角判装反：True 判装反、False 方向一致、None 判不了。
    polarity_mismatch: bool | None = None
    # 错装识别结果：最像的其他类别、它的分数、与次高分的差。
    wrong_as: str | None = None
    wrong_score: float | None = None
    wrong_gap: float | None = None
    # 漏装证据：框中心区域与板面背景色的 Lab 色差。
    center_delta: float | None = None
    # 中心区域亮度差（标准 L 中位 - 待测 L 中位）；漏装后本体被板面替换，
    # 黑色电阻会大幅变亮（-45）、白色 LED 会大幅变暗（+17~+52）。
    center_luma_delta: float | None = None
    # 焊点连通域数量（标准 patch / 待测 patch）；漏焊时待测明显少于标准。
    solder_points_ref: int | None = None
    solder_points_moving: int | None = None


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
    # 错装识别用的候选模板库：标准板上每个类别的代表 patch（最多 3 个）。
    templates = (
        _candidate_templates(reference_gray, annotations, opts.wrong_representatives)
        if opts.wrong_check
        else {}
    )
    background_lab = _board_background_lab(reference, annotations)
    return [
        _evaluate_one(
            reference,
            moving,
            reference_gray,
            moving_gray,
            record,
            opts,
            clahe,
            templates,
            background_lab,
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
    templates: dict[str, list[np.ndarray]],
    background_lab: np.ndarray | None,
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
    rotation_deg: float | None = None
    if (
        search.shape[0] < reference_patch.shape[0]
        or search.shape[1] < reference_patch.shape[1]
    ):
        # 框贴边导致搜索窗装不下模板：退化为原位比较，位移记 0。
        moving_patch = moving[y0:y1, x0:x1]
        match_x, match_y = x0, y0
        offset_x = offset_y = 0
        score = 0.0
        rotation_deg = 0.0
    else:
        template = _maybe_enhance(reference_patch, options, clahe)
        window = _maybe_enhance(search, options, clahe)
        if options.match_histograms:
            window = _match_histograms(window, template)
        score, best, rotation_deg = _best_rotated_match(
            window, template, reference_patch, options, clahe
        )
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
    center_luma_delta = _center_luma_delta(reference_color, moving_color, box)
    solder_ref = _solder_points(reference_patch)
    solder_moving = _solder_points(moving_patch)
    offset = float(np.hypot(offset_x, offset_y))
    pass_score = float(
        options.category_pass_scores.get(component_name, options.pass_score)
    )
    shift_threshold = float(
        options.category_shift_px.get(component_name, options.shift_px)
    )
    if score >= pass_score:
        if offset > shift_threshold:
            return RegionEvaluation(
                annotation_id=annotation_id,
                status=STATUS_SHIFTED,
                score=round(score, 4),
                offset_px=round(offset, 2),
                bbox_px=bbox_px,
                reason="shift_exceeds_threshold",
                dx=int(offset_x),
                dy=int(offset_y),
                rotation_deg=rotation_deg,
                flipped_score=flipped_score,
                detail_ratio=detail_ratio,
                polarity_mismatch=polarity,
                center_luma_delta=center_luma_delta,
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
            rotation_deg=rotation_deg,
            flipped_score=flipped_score,
            detail_ratio=detail_ratio,
            polarity_mismatch=polarity,
            center_luma_delta=center_luma_delta,
        )

    # 主模板不合格：做错装识别（其他类别模板）并记录漏装证据（中心色差）。
    component_name = str(record.get("component_name") or "")
    wrong_as, wrong_score, wrong_gap = (None, None, None)
    if options.wrong_check and templates:
        wrong_as, wrong_score, wrong_gap = _identify_wrong(
            moving, box, component_name, templates, options
        )
    center_delta = _center_delta(moving_color, box, background_lab)
    return RegionEvaluation(
        annotation_id=annotation_id,
        status=STATUS_CHANGED,
        score=round(score, 4),
        offset_px=round(offset, 2),
        bbox_px=bbox_px,
        reason="appearance_differs",
        dx=int(offset_x),
        dy=int(offset_y),
        rotation_deg=rotation_deg,
        flipped_score=flipped_score,
        detail_ratio=detail_ratio,
        polarity_mismatch=polarity,
        wrong_as=wrong_as,
        wrong_score=wrong_score,
        wrong_gap=wrong_gap,
        center_delta=center_delta,
        center_luma_delta=center_luma_delta,
        solder_points_ref=solder_ref,
        solder_points_moving=solder_moving,
    )


def _candidate_templates(
    reference_gray: np.ndarray,
    annotations: list[dict[str, Any]],
    limit: int,
) -> dict[str, list[np.ndarray]]:
    """按类别收集标准板上的代表模板（尺寸 10/50/90 分位，最多 ``limit`` 个）。"""

    by_class: dict[str, list[np.ndarray]] = {}
    height, width = reference_gray.shape[:2]
    for record in annotations:
        name = str(record.get("component_name") or "")
        box = _pixel_box(record.get("bbox_norm") or {}, width, height)
        if not name or box is None:
            continue
        x0, y0, x1, y1 = box
        patch = reference_gray[y0:y1, x0:x1]
        if patch.size:
            by_class.setdefault(name, []).append(patch)
    templates: dict[str, list[np.ndarray]] = {}
    for name, patches in by_class.items():
        patches.sort(key=lambda patch: patch.shape[0] * patch.shape[1])
        count = len(patches)
        picks = sorted(
            {min(count - 1, max(0, round(count * ratio))) for ratio in (0.1, 0.5, 0.9)}
        )
        templates[name] = [patches[index] for index in picks[: max(1, limit)]]
    return templates


def _board_background_lab(
    reference_color: np.ndarray, annotations: list[dict[str, Any]]
) -> np.ndarray | None:
    """采样标准板上没有被标注覆盖的区域，作为板面背景色（Lab）。"""

    if getattr(reference_color, "ndim", 0) < 3:
        return None
    height, width = reference_color.shape[:2]
    covered = np.zeros((height, width), dtype=bool)
    for record in annotations:
        box = _pixel_box(record.get("bbox_norm") or {}, width, height)
        if box is None:
            continue
        x0, y0, x1, y1 = box
        covered[
            max(0, y0 - 4):min(height, y1 + 4),
            max(0, x0 - 4):min(width, x1 + 4),
        ] = True
    lab = cv2.cvtColor(reference_color, cv2.COLOR_BGR2LAB)
    pixels = lab[~covered]
    if pixels.size == 0:
        return None
    return np.median(pixels, axis=0).astype(np.float32)


def _identify_wrong(
    moving_gray: np.ndarray,
    box: tuple[int, int, int, int],
    own_name: str,
    templates: dict[str, list[np.ndarray]],
    options: RegionEvalOptions,
) -> tuple[str | None, float | None, float | None]:
    """主模板不合格时，找最像的其他类别；返回（类别、分数、与次高分差）。"""

    x0, y0, x1, y1 = box
    height, width = moving_gray.shape[:2]
    bw, bh = max(1, x1 - x0), max(1, y1 - y0)
    # 搜索窗限制在目标框外侧一圈，避免大模板滑到相邻元件上。
    pad_x = max(4, int(round(bw * 0.5)))
    pad_y = max(4, int(round(bh * 0.5)))
    sx0 = max(0, x0 - pad_x)
    sy0 = max(0, y0 - pad_y)
    sx1 = min(width, x1 + pad_x)
    sy1 = min(height, y1 + pad_y)
    search = moving_gray[sy0:sy1, sx0:sx1]
    scores: list[tuple[str, float]] = []
    for name, patches in templates.items():
        if name == own_name:
            continue
        best = -1.0
        for template in patches:
            for scale in options.wrong_scales:
                tw = max(4, int(round(template.shape[1] * scale)))
                th = max(4, int(round(template.shape[0] * scale)))
                # 模板远大于目标框时跳过：那是相邻元件的尺寸，不是这个位置的。
                if tw > bw * 1.6 or th > bh * 1.6:
                    continue
                if search.shape[0] < th or search.shape[1] < tw:
                    continue
                resized = cv2.resize(template, (tw, th), interpolation=cv2.INTER_AREA)
                result = cv2.matchTemplate(
                    search, resized, cv2.TM_CCOEFF_NORMED
                )
                value = float(
                    np.nan_to_num(
                        result, nan=-1.0, posinf=-1.0, neginf=-1.0
                    ).max()
                )
                best = max(best, value)
        scores.append((name, best))
    # 至少两个有效候选类别才谈得上「更像谁」，否则分差没有意义。
    if len(scores) < 2 or any(score < 0 for _name, score in scores):
        return None, None, None
    scores.sort(key=lambda item: item[1], reverse=True)
    top1 = scores[0]
    top2 = scores[1]
    return top1[0], round(top1[1], 4), round(top1[1] - top2[1], 4)


def _center_delta(
    moving_color: np.ndarray,
    box: tuple[int, int, int, int],
    background_lab: np.ndarray | None,
) -> float | None:
    """框中心区域与板面背景色的 Lab 色差；漏装时中心露出板面，色差很小。"""

    if background_lab is None or getattr(moving_color, "ndim", 0) < 3:
        return None
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    if bw < 6 or bh < 6:
        return None
    patch = moving_color[y0 + bh // 4:y1 - bh // 4, x0 + bw // 4:x1 - bw // 4]
    if patch.size == 0:
        return None
    lab = cv2.cvtColor(patch, cv2.COLOR_BGR2LAB)
    center = np.median(lab.reshape(-1, 3), axis=0)
    return round(
        float(np.linalg.norm(center.astype(np.float32) - background_lab)), 1
    )


def _center_luma_delta(
    reference_color: np.ndarray,
    moving_color: np.ndarray,
    box: tuple[int, int, int, int],
) -> float | None:
    """框中心区域 Lab L 中位数差（标准 - 待测），用于漏装/错装证据。

    漏装后本体被板面替换：黑色电阻大幅变亮（约 -45），白色 LED 大幅变暗
    （约 +17~+52）。正常件因光照差异通常在小范围内波动。
    """

    if (
        getattr(reference_color, "ndim", 0) < 3
        or getattr(moving_color, "ndim", 0) < 3
    ):
        return None
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    if bw < 6 or bh < 6:
        return None
    ref_patch = reference_color[
        y0 + bh // 4:y1 - bh // 4, x0 + bw // 4:x1 - bw // 4
    ]
    mov_patch = moving_color[
        y0 + bh // 4:y1 - bh // 4, x0 + bw // 4:x1 - bw // 4
    ]
    if ref_patch.size == 0 or mov_patch.size == 0:
        return None
    ref_l = np.median(
        cv2.cvtColor(ref_patch, cv2.COLOR_BGR2LAB).reshape(-1, 3)[:, 0]
    )
    mov_l = np.median(
        cv2.cvtColor(mov_patch, cv2.COLOR_BGR2LAB).reshape(-1, 3)[:, 0]
    )
    return round(float(ref_l) - float(mov_l), 1)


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


def _match_histograms(
    source: np.ndarray, reference: np.ndarray
) -> np.ndarray:
    """把 source 的灰度直方图映射到 reference，压掉曝光/色调差异。"""

    if source.ndim != 2 or reference.ndim != 2:
        return source
    source_hist = cv2.calcHist([source], [0], None, [256], [0, 256])
    reference_hist = cv2.calcHist([reference], [0], None, [256], [0, 256])
    source_cdf = np.cumsum(source_hist) / max(1.0, float(source_hist.sum()))
    reference_cdf = np.cumsum(reference_hist) / max(
        1.0, float(reference_hist.sum())
    )
    lut = np.interp(source_cdf, reference_cdf, np.arange(256))
    return cv2.LUT(source, lut.astype(np.uint8))


def _rotate_patch(patch: np.ndarray, angle_deg: float) -> np.ndarray:
    """围绕 patch 中心旋转，尺寸不变；边缘用复制填充避免黑边干扰。"""

    height, width = patch.shape[:2]
    matrix = cv2.getRotationMatrix2D(
        (width / 2.0, height / 2.0), angle_deg, 1.0
    )
    return cv2.warpAffine(
        patch,
        matrix,
        (width, height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )


def _best_rotated_match(
    window: np.ndarray,
    template: np.ndarray,
    raw_patch: np.ndarray,
    options: RegionEvalOptions,
    clahe: cv2.CLAHE | None,
) -> tuple[float, tuple[int, int], float]:
    """在 ±max_rotation_deg 内找最佳旋转角。

    0° 直接用增强后的原模板，避免插值造成分数下降；其余角度旋转原始
    patch 后再增强。返回 (最高分, 最佳位置, 角度)。
    """

    best_score = -1.0
    best_pos = (0, 0)
    best_angle = 0.0
    angles = [0.0]
    if options.max_rotation_deg > 0 and options.rotation_step_deg > 0:
        steps = int(
            round(options.max_rotation_deg / options.rotation_step_deg)
        )
        angles = [
            index * options.rotation_step_deg
            for index in range(-steps, steps + 1)
        ]
    for angle in angles:
        if angle == 0.0:
            candidate = template
        else:
            candidate = _maybe_enhance(
                _rotate_patch(raw_patch, angle), options, clahe
            )
        scores = cv2.matchTemplate(window, candidate, cv2.TM_CCOEFF_NORMED)
        scores = np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)
        _, max_score, _, best = cv2.minMaxLoc(scores)
        if float(max_score) > best_score:
            best_score = float(max_score)
            best_pos = best
            best_angle = angle
    return best_score, best_pos, best_angle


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


def _solder_points(patch: np.ndarray) -> int | None:
    """统计 patch 内亮银色焊点的连通域数量。

    焊锡在 HSV 里是「亮度高、饱和度低」的区域；两块焊盘正常会是 2 个
    连通域，漏焊一端只剩 1 个（或连成长条）。判不了时返回 None，由上层
    退回纹理判据。
    """

    if patch is None or patch.size == 0:
        return None
    if patch.ndim == 2:
        gray = patch
        bright = (gray >= 140).astype(np.uint8) * 255
    else:
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
        bright = (
            (hsv[:, :, 2] >= 140) & (hsv[:, :, 1] <= 90)
        ).astype(np.uint8) * 255
    kernel = np.ones((3, 3), np.uint8)
    bright = cv2.morphologyEx(bright, cv2.MORPH_OPEN, kernel)
    count, _labels, stats, _centroids = cv2.connectedComponentsWithStats(
        bright, 8
    )
    min_area = max(10, int(patch.shape[0] * patch.shape[1] * 0.008))
    return int(
        sum(
            1
            for index in range(1, count)
            if stats[index, cv2.CC_STAT_AREA] >= min_area
        )
    )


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
