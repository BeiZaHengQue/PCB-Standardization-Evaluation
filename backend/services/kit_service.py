from __future__ import annotations

import logging
import math
from typing import Any
from uuid import uuid4

from backend.core.errors import KIT_NOT_PUBLISHABLE, KIT_PUBLISHED_LOCKED, AppError
from backend.schemas.common import Issue
from backend.schemas.kit import KitCreate, KitPatch
from backend.storage.file_registry import FileRegistry
from backend.storage.kit_store import KitStore
from backend.utils.time import now_iso

logger = logging.getLogger(__name__)

_ANNOTATION_STATUSES = ("confirmed", "candidate", "needs_review", "rejected")


class KitService:
    def __init__(self, store: KitStore, registry: FileRegistry) -> None:
        self.store = store
        self.registry = registry

    def create(self, payload: KitCreate) -> dict[str, Any]:
        timestamp = now_iso()
        kit = {
            "id": str(uuid4()),
            "name": payload.name,
            "description": payload.description,
            "status": "draft",
            "standard_image": None,
            "standard_template": None,
            "bom": None,
            "enabled_checks": {
                "assembly": True,
                "orientation": False,
                "solder": False,
                "cleanliness": False,
            },
            "created_at": timestamp,
            "updated_at": timestamp,
        }
        self.store.create(kit)
        logger.info("创建套件 kit_id=%s name=%s", kit["id"], kit["name"])
        return kit

    def list(
        self,
        *,
        limit: int,
        offset: int,
        status: str | None = None,
        q: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        kits = self.store.list_all()
        if status:
            kits = [kit for kit in kits if kit.get("status") == status]
        if q and q.strip():
            needle = q.strip().casefold()
            kits = [kit for kit in kits if needle in kit.get("name", "").casefold()]
        kits.sort(key=lambda kit: (kit.get("created_at", ""), kit.get("id", "")), reverse=True)
        total = len(kits)
        return kits[offset : offset + limit], total

    def get(self, kit_id: str) -> dict[str, Any]:
        return self.store.require(kit_id)

    def patch(self, kit_id: str, payload: KitPatch) -> dict[str, Any]:
        kit = self.store.require(kit_id)
        self.assert_editable(kit, action="修改套件")
        fields_set = payload.model_fields_set

        if "name" in fields_set and payload.name is not None:
            kit["name"] = payload.name
        if "description" in fields_set and payload.description is not None:
            kit["description"] = payload.description
        if payload.enabled_checks is not None:
            checks = dict(kit.get("enabled_checks") or {})
            checks.update(
                payload.enabled_checks.model_dump(exclude_unset=True, exclude_none=True)
            )
            kit["enabled_checks"] = checks

        kit["updated_at"] = now_iso()
        self.store.save(kit)
        logger.info("修改套件 kit_id=%s fields=%s", kit["id"], sorted(fields_set))
        return kit

    def assert_editable(self, kit: dict[str, Any], *, action: str) -> None:
        """已发布套件必须先下线才能改动标准图、图片或删除自身。"""

        if kit.get("status") == "ready":
            raise AppError(
                409,
                KIT_PUBLISHED_LOCKED,
                f"套件已发布，请先下线再{action}",
                details={"status": "ready"},
            )

    def publish(self, kit_id: str) -> dict[str, Any]:
        """把通过发布检查的套件置为 ready；重复发布幂等。"""

        kit = self.store.require(kit_id)
        if kit.get("status") == "ready":
            return kit

        annotations = self.store.list_annotations(kit["id"])
        check = self.publish_check(kit, annotations)
        if not check["publishable"]:
            raise AppError(
                409,
                KIT_NOT_PUBLISHABLE,
                "套件未通过发布检查",
                details={
                    "blocking_issues": check["blocking_issues"],
                    "warnings": check["warnings"],
                },
            )

        kit["status"] = "ready"
        kit["updated_at"] = now_iso()
        self.store.save(kit)
        logger.info("发布套件 kit_id=%s", kit["id"])
        return kit

    def unpublish(self, kit_id: str) -> dict[str, Any]:
        """下线回 annotating，保留标准图、模板和标注；重复下线幂等。"""

        kit = self.store.require(kit_id)
        if kit.get("status") == "ready":
            kit["status"] = "annotating"
            kit["updated_at"] = now_iso()
            self.store.save(kit)
            logger.info("下线套件 kit_id=%s", kit["id"])
        return kit

    def delete(self, kit_id: str) -> dict[str, Any]:
        kit = self.store.require(kit_id)
        self.assert_editable(kit, action="删除套件")
        canonical = kit["id"]
        self.store.delete(canonical)
        self.registry.remove_by_kit(canonical)
        logger.info("删除套件 kit_id=%s", canonical)
        return {"deleted": True, "kit_id": canonical}

    def set_standard_image(
        self,
        kit: dict[str, Any],
        asset: dict[str, Any],
        *,
        preserve_template: bool = False,
    ) -> None:
        kit["standard_image"] = asset
        if not preserve_template:
            # 标准图一变，旧模板和基于旧模板的标注都不再可信。
            kit["standard_template"] = None
        if kit.get("status") in ("draft", "ready"):
            # ready 套件更换模板图后必须重新发布，不能继续冒充已验证模板。
            kit["status"] = "annotating"
        kit["updated_at"] = now_iso()
        self.store.save(kit)

    def set_standard_template(
        self,
        kit: dict[str, Any],
        template: dict[str, Any],
        source_asset: dict[str, Any] | None,
    ) -> None:
        """冻结标准模板，并让标准图指向模板来源图。"""

        kit["standard_template"] = template
        if source_asset is not None:
            kit["standard_image"] = source_asset
        if kit.get("status") in ("draft", "ready"):
            kit["status"] = "annotating"
        kit["updated_at"] = now_iso()
        self.store.save(kit)

    def annotation_summary(self, kit_id: str) -> dict[str, int]:
        annotations = self.store.list_annotations(kit_id)
        summary = {"total": len(annotations), "confirmed": 0, "candidate": 0,
                   "needs_review": 0, "rejected": 0}
        for annotation in annotations:
            status = annotation.get("status")
            if status in _ANNOTATION_STATUSES:
                summary[status] += 1
        return summary

    def summary_view(self, kit: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": kit["id"],
            "name": kit["name"],
            "description": kit.get("description", ""),
            "status": kit["status"],
            "standard_image": kit.get("standard_image"),
            "standard_template": kit.get("standard_template"),
            "bom": kit.get("bom"),
            "annotation_summary": self.annotation_summary(kit["id"]),
            "created_at": kit["created_at"],
            "updated_at": kit["updated_at"],
        }

    def detail_view(self, kit: dict[str, Any]) -> dict[str, Any]:
        annotations = self.store.list_annotations(kit["id"])
        view = self.summary_view(kit)
        view.update(
            {
                "enabled_checks": kit.get("enabled_checks") or {},
                "images_count": len(self.store.list_images(kit["id"])),
                "publish_check": self.publish_check(kit, annotations),
            }
        )
        return view

    def publish_check(
        self, kit: dict[str, Any], annotations: list[dict[str, Any]]
    ) -> dict[str, Any]:
        blocking: list[Issue] = []
        warnings: list[Issue] = []

        if not kit.get("standard_image"):
            blocking.append(Issue(code="standard_image_missing", message="套件尚未设置标准图"))

        confirmed = [
            annotation
            for annotation in annotations
            if annotation.get("status") == "confirmed"
        ]
        if not confirmed:
            blocking.append(
                Issue(
                    code="no_confirmed_annotations",
                    message="至少需要一个已确认的元器件标注",
                )
            )

        # 位号未知（None / 空串 / 纯空白）的框不参与重复校验：自动标注还没做
        # 位号关联时全是 None，不能让它们互相判重。
        designator_groups: dict[str, list[dict[str, Any]]] = {}
        for annotation in confirmed:
            raw = annotation.get("reference_designator")
            if not isinstance(raw, str):
                continue
            key = raw.strip().casefold()
            if not key:
                continue
            designator_groups.setdefault(key, []).append(annotation)

        for group in designator_groups.values():
            if len(group) < 2:
                continue
            designator = group[0]["reference_designator"].strip()
            blocking.append(
                Issue(
                    code="duplicate_reference_designator",
                    message=(
                        f"位号 {designator} 重复：{len(group)} 个已确认标注共用该位号，"
                        "请修改或删除冲突标注"
                    ),
                    details={
                        "designator": designator,
                        # 定位信息：前端可据此跳到图片并高亮冲突框。
                        "annotations": [
                            {
                                "annotation_id": annotation.get("id"),
                                "image_id": annotation.get("image_id"),
                                "component_name": annotation.get("component_name"),
                                "reference_designator": annotation.get(
                                    "reference_designator"
                                ),
                                "bbox_norm": annotation.get("bbox_norm"),
                            }
                            for annotation in group
                        ],
                    },
                )
            )

        if any(not _is_valid_bbox(annotation.get("bbox_norm")) for annotation in confirmed):
            blocking.append(Issue(code="invalid_bbox", message="存在坐标不合法的标注框"))

        unconfirmed = sum(
            1
            for annotation in annotations
            if annotation.get("status") in ("candidate", "needs_review")
        )
        if unconfirmed:
            warnings.append(
                Issue(
                    code="unconfirmed_candidates",
                    message=f"仍有 {unconfirmed} 个未确认候选标注",
                )
            )

        return {
            "publishable": not blocking,
            "blocking_issues": [issue.model_dump() for issue in blocking],
            "warnings": [issue.model_dump() for issue in warnings],
        }


def _is_valid_bbox(bbox: Any) -> bool:
    if not isinstance(bbox, dict):
        return False
    values = []
    for key in ("x", "y", "width", "height"):
        value = bbox.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        if not math.isfinite(value):
            return False
        values.append(float(value))
    x, y, width, height = values
    return (
        x >= 0
        and y >= 0
        and width > 0
        and height > 0
        and x + width <= 1.000001
        and y + height <= 1.000001
    )
