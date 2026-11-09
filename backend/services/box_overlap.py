"""检测框位置判断：检测结果去重与重跑匹配。

自动标注在位置层面有两个问题：

1. YOLO 默认按类别做 NMS，同一位置不同类别的框会同时保留；
2. 重跑自动标注时，旧检测框若已确认会原样保留，与新结果叠加。

这里只回答「两个框是不是同一个元件」：IoU 达到阈值即视为同一元件。
位号重复由 ``annotation_checks`` 负责，两者互不替代。
"""

from __future__ import annotations

from typing import Any

# 重跑自动标注：新旧框 IoU ≥ 该值视为同一元件，复用旧记录。
MATCH_IOU = 0.5
# 检测结果去重：同类别 IoU ≥ 该值只保留置信度最高的框。
SAME_CLASS_DEDUPE_IOU = 0.6
# 检测结果去重：不同类别 IoU ≥ 该值只保留置信度最高的框（几乎完全重合）。
CROSS_CLASS_DEDUPE_IOU = 0.9


def bbox_iou(a: dict[str, Any], b: dict[str, Any]) -> float:
    """两个归一化 bbox（x/y/width/height）的交并比，0~1，1 为完全重合。"""

    ax1, ay1 = float(a["x"]), float(a["y"])
    ax2, ay2 = ax1 + float(a["width"]), ay1 + float(a["height"])
    bx1, by1 = float(b["x"]), float(b["y"])
    bx2, by2 = bx1 + float(b["width"]), by1 + float(b["height"])
    inter_w = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    inter_h = max(0.0, min(ay2, by2) - max(ay1, by1))
    intersection = inter_w * inter_h
    union = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - intersection
    return intersection / union if union > 0 else 0.0


def dedupe_boxes(
    boxes: list[dict[str, Any]],
    *,
    same_class_iou: float = SAME_CLASS_DEDUPE_IOU,
    cross_class_iou: float = CROSS_CLASS_DEDUPE_IOU,
) -> list[dict[str, Any]]:
    """按置信度从高到低保留框，丢掉与已保留框位置重复的低分框。

    输入项需带 ``bbox_norm``、``class_id``、``confidence``；返回保持置信度
    降序。同类别用较严的阈值；跨类别要求几乎完全重合才合并，避免把焊点与
    引脚这类天然相邻的框误删。
    """

    ordered = sorted(
        boxes,
        key=lambda box: float(box.get("confidence") or 0.0),
        reverse=True,
    )
    kept: list[dict[str, Any]] = []
    for box in ordered:
        duplicate = False
        for kept_box in kept:
            limit = (
                same_class_iou
                if box.get("class_id") == kept_box.get("class_id")
                else cross_class_iou
            )
            if bbox_iou(box["bbox_norm"], kept_box["bbox_norm"]) >= limit:
                duplicate = True
                break
        if not duplicate:
            kept.append(box)
    return kept


def match_boxes(
    old_boxes: list[dict[str, Any]],
    new_boxes: list[dict[str, Any]],
    *,
    threshold: float = MATCH_IOU,
) -> tuple[
    list[tuple[dict[str, Any], dict[str, Any]]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    """贪心匹配新旧框，返回 (匹配对, 未匹配旧框, 未匹配新框)。

    候选对按 IoU 从高到低匹配，旧框和新框各只用一次；IoU 低于 ``threshold``
    不匹配。匹配上的旧框保留 id、位号与状态，只更新位置和检测结果。
    """

    candidates = sorted(
        (
            (bbox_iou(old["bbox_norm"], new["bbox_norm"]), old_index, new_index)
            for old_index, old in enumerate(old_boxes)
            for new_index, new in enumerate(new_boxes)
        ),
        key=lambda item: item[0],
        reverse=True,
    )
    matched_old: set[int] = set()
    matched_new: set[int] = set()
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for value, old_index, new_index in candidates:
        if value < threshold:
            break
        if old_index in matched_old or new_index in matched_new:
            continue
        matched_old.add(old_index)
        matched_new.add(new_index)
        pairs.append((old_boxes[old_index], new_boxes[new_index]))
    unmatched_old = [
        box for index, box in enumerate(old_boxes) if index not in matched_old
    ]
    unmatched_new = [
        box for index, box in enumerate(new_boxes) if index not in matched_new
    ]
    return pairs, unmatched_old, unmatched_new
