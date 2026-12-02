"""标注 CRUD 与自动标注。

标注坐标统一使用归一化 ``bbox_norm``，相对 ``image_id`` 对应的图片。
自动标注默认在冻结模板的矫正图上推理，这样标注坐标系与待测板对齐后的
坐标系一致，可直接用于后续逐元件评估。
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

from backend.core.errors import (
    ANNOTATION_LOCKED,
    ANNOTATION_NOT_FOUND,
    DUPLICATE_REFERENCE_DESIGNATOR,
    FILE_NOT_FOUND,
    INFERENCE_FAILED,
    KIT_NOT_READY,
    MODEL_NOT_READY,
    VALIDATION_ERROR,
    AppError,
)
from backend.schemas.annotation import AnnotationCreate, AnnotationPatch
from backend.schemas.common import Issue
from backend.services.annotation_checks import (
    OVERLAPPING_ANNOTATION,
    duplicate_issue,
    find_conflicts,
    find_overlaps,
    overlap_issue,
)
from backend.services.box_overlap import dedupe_boxes, match_boxes
from backend.services.image_service import (
    IMAGE_ORIGIN_CAMERA,
    IMAGE_ORIGIN_UPLOAD,
    ImageService,
)
from backend.services.kit_service import KitService
from backend.services.model_result_service import ModelResultService
from backend.storage.kit_store import KitStore
from backend.utils.time import now_iso
from backend.vision.detector import DetectorAdapter, DetectorError

logger = logging.getLogger(__name__)

_REVIEW_ACTIONS = {
    "confirm": "confirmed",
    "reject": "rejected",
    "needs_review": "needs_review",
}


class AnnotationService:
    def __init__(
        self,
        kit_service: KitService,
        kit_store: KitStore,
        image_service: ImageService,
        detector: DetectorAdapter | None,
        model_result_service: ModelResultService | None = None,
        *,
        detector_alt: DetectorAdapter | None = None,
        route_by_origin: bool = False,
    ) -> None:
        self.kit_service = kit_service
        self.kit_store = kit_store
        self.image_service = image_service
        # 默认模型是 B 组（正常环境）；detector_alt 是 A 路由（电脑摄像头/小板，默认 X 组）。
        self.detector = detector
        self.detector_alt = detector_alt
        self.route_by_origin = route_by_origin
        self.model_result_service = model_result_service

    def list(
        self,
        kit_id: str,
        *,
        image_id: str | None = None,
        status: str | None = None,
        source: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        kit = self.kit_service.get(kit_id)
        records = self.kit_store.list_annotations(kit["id"])
        filtered = [
            record
            for record in records
            if (image_id is None or record.get("image_id") == image_id)
            and (status is None or record.get("status") == status)
            and (source is None or record.get("source") == source)
        ]
        return filtered[offset : offset + limit], len(filtered)

    def create(self, kit_id: str, payload: AnnotationCreate) -> dict[str, Any]:
        kit = self.kit_service.get(kit_id)
        self.kit_service.assert_editable(kit, action="修改标注")
        image_id = str(payload.image_id)
        self._require_kit_image(kit["id"], image_id)

        timestamp = now_iso()
        record = {
            "id": str(uuid4()),
            "kit_id": kit["id"],
            "image_id": image_id,
            "component_name": payload.component_name,
            "reference_designator": payload.reference_designator,
            "value": payload.value,
            "package": payload.package,
            "bbox_norm": payload.bbox_norm.model_dump(),
            "source": "manual",
            "status": payload.status,
            "confidence": None,
            "class_id": None,
            "bom_match": None,
            "review_notes": [],
            "created_at": timestamp,
            "updated_at": timestamp,
        }
        records = self.kit_store.list_annotations(kit["id"])
        warnings: list[Issue] = []
        if record["status"] == "confirmed":
            self._assert_designator_unique(records, record, persisted=False)
            warnings = self._overlap_issues(records, record)
        records.append(record)
        self.kit_store.save_annotations(kit["id"], records)
        self._touch_kit(kit)
        # 重叠只是提示，不落库：只在本次确认响应里带出，避免列表长期挂着旧警告。
        return {**record, "warnings": [issue.model_dump() for issue in warnings]}

    def update(
        self, kit_id: str, annotation_id: str, payload: AnnotationPatch
    ) -> dict[str, Any]:
        kit = self.kit_service.get(kit_id)
        self.kit_service.assert_editable(kit, action="修改标注")
        records = self.kit_store.list_annotations(kit["id"])
        record = next(
            (item for item in records if item.get("id") == annotation_id), None
        )
        if record is None:
            raise AppError(404, ANNOTATION_NOT_FOUND, "未找到该标注")

        fields = payload.model_fields_set
        # 已确认的框位置冻结：改 bbox 必须先取消确认（同一次 PATCH 把 status
        # 改为 candidate 也放行）。位号、名称、值、封装仍可直接改。
        new_status = payload.status if "status" in fields else record.get("status")
        if (
            record.get("status") == "confirmed"
            and new_status == "confirmed"
            and "bbox_norm" in fields
        ):
            raise AppError(
                409,
                ANNOTATION_LOCKED,
                "已确认的标注位置已冻结，请先取消确认再移动",
            )
        for name in (
            "component_name",
            "reference_designator",
            "value",
            "package",
            "status",
        ):
            if name in fields:
                record[name] = getattr(payload, name)
        if "review_notes" in fields:
            # 显式 null 归一化为空列表，避免存储里出现 null 破坏读取模型。
            record["review_notes"] = list(payload.review_notes or [])
        if "bbox_norm" in fields:
            assert payload.bbox_norm is not None
            record["bbox_norm"] = payload.bbox_norm.model_dump()
        # 只在「确认」或「改位号」时校验：只挪框/改名称不拦，避免历史重复
        # 数据卡住正常编辑。
        if record.get("status") == "confirmed" and (
            "status" in fields or "reference_designator" in fields
        ):
            self._assert_designator_unique(
                records, record, exclude_id=annotation_id
            )
        # 位置重叠只在「这次把它确认」时提示：已确认的框位置冻结，不会重复告警。
        warnings: list[Issue] = []
        if "status" in fields and payload.status == "confirmed":
            warnings = self._overlap_issues(
                records, record, exclude_id=annotation_id
            )
        record["updated_at"] = now_iso()
        self.kit_store.save_annotations(kit["id"], records)
        self._touch_kit(kit)
        return {**record, "warnings": [issue.model_dump() for issue in warnings]}

    def delete(self, kit_id: str, annotation_id: str) -> dict[str, Any]:
        kit = self.kit_service.get(kit_id)
        self.kit_service.assert_editable(kit, action="修改标注")
        records = self.kit_store.list_annotations(kit["id"])
        remaining = [
            item for item in records if item.get("id") != annotation_id
        ]
        if len(remaining) == len(records):
            raise AppError(404, ANNOTATION_NOT_FOUND, "未找到该标注")
        self.kit_store.save_annotations(kit["id"], remaining)
        self._touch_kit(kit)
        return {"deleted": True, "annotation_id": annotation_id}

    def bulk_review(
        self, kit_id: str, annotation_ids: list[str], action: str
    ) -> dict[str, Any]:
        status = _REVIEW_ACTIONS.get(action)
        if status is None:
            raise AppError(
                422, VALIDATION_ERROR, "action 只支持 confirm/reject/needs_review"
            )
        kit = self.kit_service.get(kit_id)
        self.kit_service.assert_editable(kit, action="修改标注")
        records = self.kit_store.list_annotations(kit["id"])
        by_id = {str(item.get("id")): item for item in records}
        updated = 0
        failed: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        for annotation_id in annotation_ids:
            record = by_id.get(annotation_id)
            if record is None:
                failed.append(
                    {"annotation_id": annotation_id, "reason": "not_found"}
                )
                continue
            # 一键确认只跳过冲突项：无冲突的照常确认，冲突项留在原状态
            # 并返回位号与冲突框，前端提示用户先改。
            if status == "confirmed":
                conflicts = find_conflicts(
                    records,
                    record.get("reference_designator"),
                    exclude_id=annotation_id,
                )
                if conflicts:
                    issue = duplicate_issue(
                        str(record.get("reference_designator")),
                        conflicts + [record],
                    )
                    failed.append(
                        {
                            "annotation_id": annotation_id,
                            "reason": DUPLICATE_REFERENCE_DESIGNATOR,
                            "message": issue.message,
                            "details": issue.details,
                        }
                    )
                    continue
                # 位置重叠只警告：照常确认，把这些提示单独放进 warnings。
                # 批次内先确认的框会立刻参与后续框的重叠判断。
                for issue in self._overlap_issues(
                    records, record, exclude_id=annotation_id
                ):
                    warnings.append(
                        {
                            "annotation_id": annotation_id,
                            "reason": OVERLAPPING_ANNOTATION,
                            "message": issue.message,
                            "details": issue.details,
                        }
                    )
            record["status"] = status
            record["updated_at"] = now_iso()
            updated += 1
        if updated:
            self.kit_store.save_annotations(kit["id"], records)
            self._touch_kit(kit)
        return {"updated": updated, "failed": failed, "warnings": warnings}

    def resolve_target_image(
        self, kit_id: str, image_id: str | None = None
    ) -> str:
        """返回本次自动标注实际使用的图片 ID，并校验归属。"""

        kit = self.kit_service.get(kit_id)
        return self._resolve_auto_image(kit, image_id)

    def auto_annotate(
        self,
        kit_id: str,
        *,
        image_id: str | None = None,
        use_bom: bool = False,
        replace_existing_candidates: bool = False,
    ) -> dict[str, Any]:
        """在标准侧图片上跑检测器，把结果写成 candidate 标注。

        confirmed 标注永不覆盖；默认只替换旧的检测器候选，保留人工草稿和
        用户已拒绝的记录。``use_bom`` 暂未接入 BOM，传 True 只记录告警，
        不伪造关联结果。
        """

        kit = self.kit_service.get(kit_id)
        self.kit_service.assert_editable(kit, action="修改标注")

        resolved_image_id = self._resolve_auto_image(kit, image_id)
        origin = self._origin_for_image(kit, resolved_image_id)
        detector = self._detector_for(origin)
        if detector is None or not detector.available():
            raise AppError(
                503,
                MODEL_NOT_READY,
                "检测模型不可用：请检查权重与推理依赖",
            )

        image = self.image_service.load_image(resolved_image_id)
        height, width = image.shape[:2]
        if width <= 0 or height <= 0:
            raise AppError(422, VALIDATION_ERROR, "标注图片尺寸非法")

        boxes, detector = self._detect_with_fallback(
            detector, image, kit["id"]
        )
        logger.info(
            "自动标注选模型 kit_id=%s image_id=%s origin=%s detector=%s",
            kit["id"],
            resolved_image_id,
            origin,
            detector.name,
        )

        timestamp = now_iso()
        detected: list[dict[str, Any]] = []
        for box in boxes:
            bbox = _bbox_norm(box.x1, box.y1, box.x2, box.y2, width, height)
            if bbox is None:
                continue
            detected.append(
                {
                    "id": str(uuid4()),
                    "kit_id": kit["id"],
                    "image_id": resolved_image_id,
                    "component_name": box.class_name,
                    "reference_designator": None,
                    "value": None,
                    "package": None,
                    "bbox_norm": bbox,
                    "source": "detector",
                    "status": "candidate",
                    "confidence": round(float(box.confidence), 4),
                    "class_id": int(box.class_id),
                    "bom_match": None,
                    "review_notes": [],
                    "created_at": timestamp,
                    "updated_at": timestamp,
                }
            )

        # 模型自身会在同一位置输出多个框（多为跨类别），写库前先去重。
        detected = dedupe_boxes(detected)

        existing = self.kit_store.list_annotations(kit["id"])
        if replace_existing_candidates:
            # 显式整批替换：沿用旧行为，删除全部未确认候选。
            kept = self._keep_after_auto(existing, True)
            created = detected
            reused = 0
            replaced = len(existing) - len(kept)
        else:
            kept, created, reused, replaced = self._merge_after_auto(
                existing, detected, resolved_image_id, timestamp
            )
        self.kit_store.save_annotations(kit["id"], kept + created)
        self._touch_kit(kit)

        # 快照是旁路产物：生成失败不影响已经写入的标注，只留日志。
        if self.model_result_service is not None:
            try:
                self.model_result_service.save(
                    kit["id"],
                    resolved_image_id,
                    image,
                    detected,
                    detector.name,
                )
            except Exception:
                logger.exception(
                    "保存模型结果图失败 kit_id=%s image_id=%s",
                    kit["id"],
                    resolved_image_id,
                )

        result: dict[str, Any] = {
            "image_id": resolved_image_id,
            "detector": detector.name,
            "created": len(created),
            "kept": len(kept),
            "replaced": replaced,
            "reused": reused,
        }
        if use_bom:
            result["bom_warning"] = "BOM 关联尚未接入，本次未做位号匹配"
        return result

    @staticmethod
    def _merge_after_auto(
        existing: list[dict[str, Any]],
        detected: list[dict[str, Any]],
        image_id: str,
        timestamp: str,
    ) -> tuple[
        list[dict[str, Any]], list[dict[str, Any]], int, int
    ]:
        """重跑时按位置复用旧检测框。

        只匹配本次图片上的已有标注：同一元件优先保留已有记录（人工框优先，
        已确认的不会因重跑丢失位号），检测框的位置与类别/置信度换成新结果；
        这次没检出的检测框删除，新出现的框按 candidate 新增。人工框不会因
        重跑删除；已拒绝的记录保留，且同一位置不会再生出新框。
        """

        matchable = [
            record
            for record in existing
            if record.get("image_id") == image_id
            and record.get("source") in ("detector", "manual")
        ]
        matchable_ids = {record.get("id") for record in matchable}
        kept = [
            record
            for record in existing
            if record.get("id") not in matchable_ids
        ]
        pairs, unmatched_old, unmatched_new = match_boxes(matchable, detected)
        for old, new in pairs:
            if old.get("source") == "detector":
                if old.get("status") in ("confirmed", "needs_review"):
                    # 人工确认/待复核的框位置与类别冻结，重跑只刷新置信度，
                    # 避免自动标注悄悄改掉人工确认的结果。
                    old["confidence"] = new["confidence"]
                    old["updated_at"] = timestamp
                elif old.get("status") != "rejected":
                    old.update(
                        {
                            "bbox_norm": new["bbox_norm"],
                            "component_name": new["component_name"],
                            "class_id": new["class_id"],
                            "confidence": new["confidence"],
                            "updated_at": timestamp,
                        }
                    )
            kept.append(old)
        # 人工框和拒绝记录不随重跑删除；其余未匹配的检测框视为本次没检出。
        surviving = [
            record
            for record in unmatched_old
            if record.get("source") == "manual"
            or record.get("status") == "rejected"
        ]
        kept.extend(surviving)
        return (
            kept,
            list(unmatched_new),
            len(pairs),
            len(unmatched_old) - len(surviving),
        )

    @staticmethod
    def _keep_after_auto(
        existing: list[dict[str, Any]], replace_existing_candidates: bool
    ) -> list[dict[str, Any]]:
        """整批替换模式：保留 confirmed/rejected 与人工草稿，其余丢弃。"""

        kept: list[dict[str, Any]] = []
        for record in existing:
            if record.get("status") == "confirmed":
                kept.append(record)
                continue
            if record.get("status") == "rejected":
                kept.append(record)
                continue
            if not replace_existing_candidates:
                if record.get("source") != "detector":
                    kept.append(record)
                # 旧检测器候选由本次结果替换
            # replace_existing_candidates=True：所有未确认候选都被替换
        return kept

    def _origin_for_image(self, kit: dict[str, Any], image_id: str) -> str:
        """本次自动标注图片的来源。

        原图直接读 asset；矫正图（预处理/冻结模板产物）读记录里继承的
        ``source_origin``；历史数据没有标记，一律按本地上传（走 B 组）。
        """

        asset = self.image_service.get_image_asset(kit["id"], image_id)
        if asset is not None:
            return str(asset.get("origin") or IMAGE_ORIGIN_UPLOAD)
        # kit 里的 standard_preparation 是精简指针，不保证带 source_origin；
        # 以 source_image_id 查原图记录为准，缺失时再看记录字段。
        for record in (
            kit.get("standard_preparation") or {},
            kit.get("standard_template") or {},
        ):
            if record.get("rectified_image_id") == image_id:
                source_id = record.get("source_image_id")
                if source_id:
                    source_asset = self.image_service.get_image_asset(
                        kit["id"], str(source_id)
                    )
                    if source_asset is not None:
                        return str(
                            source_asset.get("origin") or IMAGE_ORIGIN_UPLOAD
                        )
                return str(record.get("source_origin") or IMAGE_ORIGIN_UPLOAD)
        return IMAGE_ORIGIN_UPLOAD

    def _detector_for(self, origin: str) -> DetectorAdapter | None:
        """按来源选模型；A 路由（X 组）缺失或不可用时回退默认 B 组。"""

        if (
            self.route_by_origin
            and origin == IMAGE_ORIGIN_CAMERA
            and self.detector_alt is not None
        ):
            if self.detector_alt.available():
                return self.detector_alt
            logger.warning(
                "A 路由模型不可用（%s），回退 B 组",
                getattr(self.detector_alt, "config_path", "unknown"),
            )
        return self.detector

    def _detect_with_fallback(
        self,
        detector: DetectorAdapter,
        image: Any,
        kit_id: str,
    ) -> tuple[list[Any], DetectorAdapter]:
        """推理；A 组推理失败时回退 B 组重试一次，返回实际使用的模型。"""

        try:
            return detector.detect(image), detector
        except DetectorError as exc:
            if (
                detector is not self.detector
                and self.detector is not None
                and self.detector.available()
            ):
                logger.warning(
                    "A 组推理失败，回退 B 组重试 kit_id=%s reason=%s",
                    kit_id,
                    exc,
                )
                try:
                    return self.detector.detect(image), self.detector
                except DetectorError as fallback_exc:
                    logger.exception(
                        "自动标注推理失败（回退 B 后仍失败）kit_id=%s", kit_id
                    )
                    raise AppError(
                        500, INFERENCE_FAILED, str(fallback_exc)
                    ) from fallback_exc
            logger.exception("自动标注推理失败 kit_id=%s", kit_id)
            raise AppError(500, INFERENCE_FAILED, str(exc)) from exc

    def _resolve_auto_image(
        self, kit: dict[str, Any], image_id: str | None
    ) -> str:
        if image_id:
            self._require_kit_image(kit["id"], image_id)
            return image_id
        # 标注落在标准图最近一次矫正的结果上；冻结模板（发布后）同样有效。
        for record in (
            kit.get("standard_preparation") or {},
            kit.get("standard_template") or {},
        ):
            rectified_id = record.get("rectified_image_id")
            if isinstance(rectified_id, str) and rectified_id:
                return rectified_id
        standard = kit.get("standard_image") or {}
        standard_id = standard.get("id")
        if isinstance(standard_id, str) and standard_id:
            return standard_id
        raise AppError(409, KIT_NOT_READY, "套件尚未准备标准图或标准模板")

    def _require_kit_image(self, kit_id: str, image_id: str) -> None:
        asset = self.image_service.get_image_asset(kit_id, image_id)
        if asset is not None:
            return
        # 矫正图不在 images.json 中，但仍是本套件的登记产物：处理结果（标注用）
        # 与冻结模板的矫正图都认。
        kit = self.kit_service.get(kit_id)
        for record in (
            kit.get("standard_preparation") or {},
            kit.get("standard_template") or {},
        ):
            if record.get("rectified_image_id") == image_id:
                return
        raise AppError(404, FILE_NOT_FOUND, "图片不属于该套件")

    def _assert_designator_unique(
        self,
        records: list[dict[str, Any]],
        candidate: dict[str, Any],
        *,
        exclude_id: str | None = None,
        persisted: bool = True,
    ) -> None:
        """确认前校验位号；未知位号直接放行，冲突时带定位信息抛 409。"""

        designator = candidate.get("reference_designator")
        conflicts = find_conflicts(
            records,
            designator,
            exclude_id=exclude_id or candidate.get("id"),
        )
        if not conflicts:
            return
        # 新建但还没保存的框没有可回查的 id，details 里置空，前端靠 bbox 定位。
        location = candidate if persisted else {**candidate, "id": None}
        issue = duplicate_issue(str(designator), conflicts + [location])
        raise AppError(
            409,
            DUPLICATE_REFERENCE_DESIGNATOR,
            issue.message,
            issue.details,
        )

    def _overlap_issues(
        self,
        records: list[dict[str, Any]],
        record: dict[str, Any],
        *,
        exclude_id: str | None = None,
    ) -> list[Issue]:
        """确认框与同图已确认框位置重叠时的提示，无重叠返回空列表。

        只提示不拦截：是否重复标注由人工判断，模型自身可能对同一元件给出
        多个候选框。
        """

        bbox = record.get("bbox_norm")
        if not isinstance(bbox, dict):
            return []
        overlaps = find_overlaps(
            records,
            bbox,
            image_id=record.get("image_id"),
            exclude_id=exclude_id or record.get("id"),
        )
        return [overlap_issue(overlaps)] if overlaps else []

    def _touch_kit(self, kit: dict[str, Any]) -> None:
        if kit.get("status") == "draft":
            kit["status"] = "annotating"
        kit["updated_at"] = now_iso()
        self.kit_store.save(kit)


def _bbox_norm(
    x1: float, y1: float, x2: float, y2: float, width: int, height: int
) -> dict[str, float] | None:
    left = min(max(x1, 0.0), float(width))
    top = min(max(y1, 0.0), float(height))
    right = min(max(x2, 0.0), float(width))
    bottom = min(max(y2, 0.0), float(height))
    if right <= left or bottom <= top:
        return None
    return {
        "x": round(left / width, 6),
        "y": round(top / height, 6),
        "width": round((right - left) / width, 6),
        "height": round((bottom - top) / height, 6),
    }
