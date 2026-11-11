"""标注确认校验：重复位号（阻断）与位置重叠（仅警告）。

位号未知（``None`` / 空串 / 纯空白）不参与重复校验——自动标注尚未做 BOM
位号关联，产出全是 ``None``，不能互相判重。发布检查与标注确认共用这里的
规则，保证两处口径一致。

位置重叠只与**同图已确认**框比较：不同图片的归一化坐标不可比，未确认的
候选框本来就允许重叠（同一元件模型会给出多个候选），只有确认动作才需要
提示「这两个框是不是同一个元件」。重叠只警告不拦截，由人工判断。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from backend.schemas.common import Issue
from backend.services.box_overlap import bbox_iou

DUPLICATE_REFERENCE_DESIGNATOR = "duplicate_reference_designator"
OVERLAPPING_ANNOTATION = "overlapping_annotation"
# 确认框与同图已确认框的 IoU 达到该值时提示重叠；只警告，不阻止确认。
OVERLAP_WARN_IOU = 0.6


def designator_key(value: Any) -> str | None:
    """位号的比较键：去空白 + 大小写不敏感；未知位号返回 ``None``。"""

    if not isinstance(value, str):
        return None
    key = value.strip().casefold()
    return key or None


def _location(annotation: dict[str, Any]) -> dict[str, Any]:
    """冲突框的定位信息，前端据此跳到图片并高亮。"""

    return {
        "annotation_id": annotation.get("id"),
        "image_id": annotation.get("image_id"),
        "component_name": annotation.get("component_name"),
        "reference_designator": annotation.get("reference_designator"),
        "bbox_norm": annotation.get("bbox_norm"),
    }


def find_conflicts(
    annotations: Iterable[dict[str, Any]],
    designator: Any,
    *,
    exclude_id: str | None = None,
) -> list[dict[str, Any]]:
    """返回与 ``designator`` 冲突的已确认标注，按输入顺序。"""

    key = designator_key(designator)
    if key is None:
        return []
    return [
        annotation
        for annotation in annotations
        if annotation.get("status") == "confirmed"
        and annotation.get("id") != exclude_id
        and designator_key(annotation.get("reference_designator")) == key
    ]


def duplicate_issue(
    designator: str, group: list[dict[str, Any]]
) -> Issue:
    """一条冲突位号的提示：带位号本身和所有冲突框。"""

    display = designator.strip()
    return Issue(
        code=DUPLICATE_REFERENCE_DESIGNATOR,
        message=(
            f"位号 {display} 重复：{len(group)} 个已确认标注共用该位号，"
            "请修改或删除冲突标注"
        ),
        details={
            "designator": display,
            "annotations": [_location(annotation) for annotation in group],
        },
    )


def duplicate_issues(annotations: Iterable[dict[str, Any]]) -> list[Issue]:
    """已确认标注里每个重复位号一条 Issue，无重复时返回空列表。"""

    groups: dict[str, list[dict[str, Any]]] = {}
    for annotation in annotations:
        if annotation.get("status") != "confirmed":
            continue
        key = designator_key(annotation.get("reference_designator"))
        if key is None:
            continue
        groups.setdefault(key, []).append(annotation)
    return [
        duplicate_issue(str(group[0]["reference_designator"]), group)
        for group in groups.values()
        if len(group) > 1
    ]


def find_overlaps(
    annotations: Iterable[dict[str, Any]],
    bbox: dict[str, Any],
    *,
    image_id: Any,
    exclude_id: str | None = None,
    threshold: float = OVERLAP_WARN_IOU,
) -> list[tuple[dict[str, Any], float]]:
    """返回与 ``bbox`` 在**同一张图**上位置重叠的已确认标注及 IoU，按 IoU 降序。

    只和 confirmed 比；未确认候选与不同图片不参与。
    """

    overlaps: list[tuple[dict[str, Any], float]] = []
    for annotation in annotations:
        if annotation.get("status") != "confirmed":
            continue
        if annotation.get("image_id") != image_id:
            continue
        if exclude_id is not None and annotation.get("id") == exclude_id:
            continue
        other = annotation.get("bbox_norm")
        if not isinstance(other, dict):
            continue
        iou = bbox_iou(bbox, other)
        if iou >= threshold:
            overlaps.append((annotation, iou))
    overlaps.sort(key=lambda item: item[1], reverse=True)
    return overlaps


def overlap_issue(overlaps: list[tuple[dict[str, Any], float]]) -> Issue:
    """一条重叠提示：带所有重叠框与各自 IoU，按 IoU 降序。"""

    highest = overlaps[0][1]
    annotations = []
    for annotation, iou in overlaps:
        annotations.append({**_location(annotation), "iou": round(iou, 4)})
    return Issue(
        code=OVERLAPPING_ANNOTATION,
        message=(
            f"与 {len(overlaps)} 个已确认标注位置重叠（最高 IoU {highest:.2f}），"
            "请确认是否重复标注"
        ),
        details={
            "iou_threshold": OVERLAP_WARN_IOU,
            "annotations": annotations,
        },
    )
