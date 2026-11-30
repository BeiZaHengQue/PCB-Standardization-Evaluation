"""把逐框评估结果画成可溯源的证据图。

两类图：

- 总览：在标准模板矫正图上画出每个标注框，颜色表示状态，标签带分数；
- 逐项：参考 patch 与待测 patch 左右并排，附状态、分数与位移。

OpenCV 自带字体不支持中文，图中标签统一用英文缩写，避免乱码。
"""

from __future__ import annotations

from collections import Counter
from typing import Any

import cv2
import numpy as np

from backend.vision.region_evaluator import (
    STATUS_CHANGED,
    STATUS_PASS,
    STATUS_SHIFTED,
    STATUS_UNKNOWN,
    RegionEvaluation,
)

_BGR = {
    STATUS_PASS: (60, 175, 60),
    STATUS_SHIFTED: (0, 200, 255),
    STATUS_CHANGED: (0, 90, 255),
    STATUS_UNKNOWN: (150, 150, 150),
    # 2026-11-30 判定链最终状态（评分层改写后绘制用）。
    "wrong": (0, 90, 255),
    "missing": (0, 0, 255),
    "reversed": (255, 0, 255),
    "needs_review": (0, 200, 255),
}
_SHORT = {
    STATUS_PASS: "PASS",
    STATUS_SHIFTED: "SHIFT",
    STATUS_CHANGED: "CHANGED",
    STATUS_UNKNOWN: "UNKNOWN",
    "wrong": "WRONG",
    "missing": "MISSING",
    "reversed": "REVERSED",
    "needs_review": "REVIEW",
}
_REASON_SHORT = {
    "reference_region_has_low_detail": "low_detail",
    "region_too_small": "too_small",
    "shift_exceeds_threshold": "shift",
    "appearance_differs": "diff",
}
_FONT = cv2.FONT_HERSHEY_SIMPLEX
_SUMMARY_HEIGHT = 28


def draw_overlay(
    reference: np.ndarray,
    records: list[dict[str, Any]],
    results: list[RegionEvaluation],
) -> np.ndarray:
    """在模板矫正图上画全部评估框；统计条放在图外顶栏，避免遮挡标注。"""

    body = _to_bgr(reference).copy()
    for record, result in zip(records, results, strict=True):
        color = _BGR.get(result.status, _BGR[STATUS_UNKNOWN])
        x, y, width, height = result.bbox_px
        cv2.rectangle(body, (x, y), (x + width, y + height), color, 2)
        _put_label(
            body,
            _box_label(record, result),
            x,
            y,
            color,
        )

    header = np.full((_SUMMARY_HEIGHT, body.shape[1], 3), 24, dtype=np.uint8)
    _put_summary(header, _summary_text(results))
    return np.vstack([header, body])


def draw_evidence(
    reference: np.ndarray,
    moving: np.ndarray,
    record: dict[str, Any],
    result: RegionEvaluation,
) -> np.ndarray:
    """生成单项证据图：参考 patch | 待测最佳匹配 patch。"""

    reference_bgr = _to_bgr(reference)
    moving_bgr = _to_bgr(moving)
    x, y, width, height = result.bbox_px
    reference_patch = _safe_crop(reference_bgr, x, y, width, height)
    moving_patch = _safe_crop(
        moving_bgr, x + result.dx, y + result.dy, width, height
    )

    scale = _zoom_scale(width, height)
    if scale > 1:
        size = (width * scale, height * scale)
        reference_patch = cv2.resize(
            reference_patch, size, interpolation=cv2.INTER_NEAREST
        )
        moving_patch = cv2.resize(
            moving_patch, size, interpolation=cv2.INTER_NEAREST
        )

    separator = 8
    header = 26
    footer = 20
    content_width = reference_patch.shape[1] * 2 + separator
    # 小框放大后仍可能很窄，给画布一个下限，避免文字挤成一团。
    width_px = max(content_width, 200)
    height_px = header + reference_patch.shape[0] + footer
    canvas = np.full((height_px, width_px, 3), 24, dtype=np.uint8)
    left_x = (width_px - content_width) // 2
    right_x = left_x + reference_patch.shape[1] + separator
    canvas[
        header : header + reference_patch.shape[0],
        left_x : left_x + reference_patch.shape[1],
    ] = reference_patch
    canvas[
        header : header + moving_patch.shape[0],
        right_x : right_x + moving_patch.shape[1],
    ] = moving_patch

    color = _BGR.get(result.status, _BGR[STATUS_UNKNOWN])
    _put_fitted_text(
        canvas,
        _evidence_text(record, result),
        (4, 17),
        max_width=width_px - 8,
        preferred=0.42,
        minimum=0.28,
    )
    footer_scale = 0.38 if content_width >= width_px else 0.28
    cv2.putText(
        canvas,
        "REFERENCE",
        (left_x, header + reference_patch.shape[0] + 14),
        _FONT,
        footer_scale,
        (200, 200, 200),
        1,
        cv2.LINE_AA,
    )
    cv2.putText(
        canvas,
        "ALIGNED",
        (right_x, header + reference_patch.shape[0] + 14),
        _FONT,
        footer_scale,
        (200, 200, 200),
        1,
        cv2.LINE_AA,
    )
    cv2.rectangle(canvas, (0, 0), (width_px - 1, height_px - 1), color, 1)
    return canvas


def _to_bgr(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if image.shape[2] == 4:
        return cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
    return image


def _safe_crop(
    image: np.ndarray, x: int, y: int, width: int, height: int
) -> np.ndarray:
    """按目标尺寸裁切；越界部分填黑，保证返回尺寸固定。"""

    canvas = np.zeros((height, width, image.shape[2]), dtype=image.dtype)
    image_height, image_width = image.shape[:2]
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(image_width, x + width)
    y1 = min(image_height, y + height)
    if x1 <= x0 or y1 <= y0:
        return canvas
    canvas[y0 - y : y1 - y, x0 - x : x1 - x] = image[y0:y1, x0:x1]
    return canvas


def _zoom_scale(width: int, height: int) -> int:
    """小框放大，便于人工看清；最大 6 倍。"""

    if width <= 0 or height <= 0:
        return 1
    return max(1, min(6, 96 // max(width, height)))


def _record_label(record: dict[str, Any]) -> str:
    designator = record.get("reference_designator")
    if designator:
        return str(designator)
    name = record.get("component_name")
    if name:
        return str(name)
    return str(record.get("id") or "")[:8]


def _score_text(result: RegionEvaluation) -> str:
    if result.score is None:
        return "-"
    return f"{result.score:.3f}"


def _box_label(record: dict[str, Any], result: RegionEvaluation) -> str:
    return (
        f"{_record_label(record)} {_short_text(result.status)} "
        f"{_score_text(result)}"
    )


def _short_text(status: str) -> str:
    return _SHORT.get(status, str(status).upper())


def _evidence_text(record: dict[str, Any], result: RegionEvaluation) -> str:
    parts = [
        f"{_record_label(record)}",
        _short_text(result.status),
        f"score={_score_text(result)}",
    ]
    if result.offset_px is not None:
        parts.append(f"offset={result.offset_px:.2f}px")
    if result.reason:
        parts.append(_REASON_SHORT.get(result.reason, result.reason))
    return " | ".join(parts)


def _summary_text(results: list[RegionEvaluation]) -> str:
    counts = Counter(result.status for result in results)
    return "  ".join(
        f"{_short_text(status)}={counts.get(status, 0)}"
        for status in (STATUS_PASS, STATUS_SHIFTED, STATUS_CHANGED, STATUS_UNKNOWN)
    )


def _put_label(
    canvas: np.ndarray, text: str, x: int, y: int, color: tuple[int, int, int]
) -> None:
    (text_width, text_height), baseline = cv2.getTextSize(
        text, _FONT, 0.42, 1
    )
    top = y - text_height - baseline - 4
    if top < 0:
        top = y + 2
    right = min(canvas.shape[1] - 1, x + text_width + 6)
    cv2.rectangle(
        canvas,
        (max(0, x), top),
        (right, top + text_height + baseline + 3),
        (20, 20, 20),
        -1,
    )
    cv2.putText(
        canvas,
        text,
        (max(0, x) + 3, top + text_height + 1),
        _FONT,
        0.42,
        (235, 235, 235),
        1,
        cv2.LINE_AA,
    )
    cv2.rectangle(canvas, (max(0, x), top), (right, top + 2), color, -1)


def _put_fitted_text(
    canvas: np.ndarray,
    text: str,
    origin: tuple[int, int],
    *,
    max_width: int,
    preferred: float,
    minimum: float,
) -> None:
    """先按首选字号绘制，超宽时缩小；缩到下限仍超宽则截断。"""

    scale = preferred
    original = text
    width = cv2.getTextSize(text, _FONT, scale, 1)[0][0]
    if width > max_width > 0:
        scale = max(minimum, scale * max_width / width)
    while text and cv2.getTextSize(text, _FONT, scale, 1)[0][0] > max_width:
        text = text[:-1]
    if text != original:
        text = text.rstrip(" |") + ".."
    cv2.putText(
        canvas,
        text,
        origin,
        _FONT,
        scale,
        (235, 235, 235),
        1,
        cv2.LINE_AA,
    )


def _put_summary(canvas: np.ndarray, text: str) -> None:
    _put_fitted_text(
        canvas,
        text,
        (6, 19),
        max_width=canvas.shape[1] - 12,
        preferred=0.5,
        minimum=0.32,
    )
