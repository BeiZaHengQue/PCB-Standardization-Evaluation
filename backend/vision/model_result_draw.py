"""把模型原始检测框画到整图上，作为标注查看页的模型结果快照。

只画模型自己的输出（类别名 + 置信度），人工确认/拒绝状态不参与，便于和
当前标注列表对照。OpenCV 自带字体不支持中文，标签里的非 ASCII 字符替换成
``?``，避免出现乱码方块。
"""

from __future__ import annotations

from typing import Any

import math

import cv2
import numpy as np

# 按 class_id 取色，相邻类别区分明显；类别多于色板时循环使用。
_PALETTE = (
    (60, 175, 60),
    (0, 200, 255),
    (0, 90, 255),
    (200, 120, 255),
    (255, 180, 60),
    (120, 220, 220),
)
_FONT = cv2.FONT_HERSHEY_SIMPLEX


def draw_detector_boxes(
    image: np.ndarray, records: list[dict[str, Any]]
) -> np.ndarray:
    """在 BGR 图像上画出检测框；坐标来自标注记录的 ``bbox_norm``。"""

    canvas = _to_bgr(image).copy()
    height, width = canvas.shape[:2]
    for record in records:
        box = _bbox_px(record.get("bbox_norm"), width, height)
        if box is None:
            continue
        x1, y1, x2, y2 = box
        color = _color_for(record.get("class_id"))
        cv2.rectangle(canvas, (x1, y1), (x2, y2), color, 2)
        _put_label(canvas, _label(record), x1, y1, color)
    return canvas


def _to_bgr(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if image.shape[2] == 4:
        return cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
    return image


def _bbox_px(
    bbox: Any, width: int, height: int
) -> tuple[int, int, int, int] | None:
    if not isinstance(bbox, dict):
        return None
    try:
        x = float(bbox["x"])
        y = float(bbox["y"])
        box_width = float(bbox["width"])
        box_height = float(bbox["height"])
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(value) for value in (x, y, box_width, box_height)):
        return None
    if width <= 0 or height <= 0:
        return None
    x1 = max(0, min(width - 1, int(round(x * width))))
    y1 = max(0, min(height - 1, int(round(y * height))))
    x2 = max(0, min(width - 1, int(round((x + box_width) * width))))
    y2 = max(0, min(height - 1, int(round((y + box_height) * height))))
    if x2 <= x1 or y2 <= y1:
        return None
    return x1, y1, x2, y2


def _color_for(class_id: Any) -> tuple[int, int, int]:
    if isinstance(class_id, bool) or not isinstance(class_id, int):
        return _PALETTE[0]
    return _PALETTE[class_id % len(_PALETTE)]


def _label(record: dict[str, Any]) -> str:
    class_id = record.get("class_id")
    name = record.get("component_name") or (
        f"class_{class_id}" if class_id is not None else "component"
    )
    text = _ascii_text(name)
    confidence = record.get("confidence")
    if isinstance(confidence, (int, float)):
        return f"{text} {float(confidence):.2f}"
    return text


def _ascii_text(value: Any) -> str:
    return "".join(char if char.isascii() else "?" for char in str(value))


def _put_label(
    canvas: np.ndarray, text: str, x: int, y: int, color: tuple[int, int, int]
) -> None:
    (text_width, text_height), baseline = cv2.getTextSize(text, _FONT, 0.42, 1)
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
