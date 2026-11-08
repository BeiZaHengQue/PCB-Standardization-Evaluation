"""标注位号校验：重复位号检测。

位号未知（``None`` / 空串 / 纯空白）不参与重复校验——自动标注尚未做 BOM
位号关联，产出全是 ``None``，不能互相判重。发布检查与标注确认共用这里的
规则，保证两处口径一致。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from backend.schemas.common import Issue

DUPLICATE_REFERENCE_DESIGNATOR = "duplicate_reference_designator"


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
