"""元件评估编排：把已确认标注映射到模板坐标系并逐框比对。

MVP 只评估“标注坐标系就是模板矫正图”的 ``confirmed`` 标注；坐标不在模板
矫正图坐标系里的会跳过，并在 ``skipped`` 里计数。报告只出逐项状态与分数，
不出总分。
"""

from __future__ import annotations

import logging
from typing import Any

from backend.services.annotation_service import AnnotationService
from backend.services.detection_service import DetectionOutcome
from backend.vision.region_evaluator import (
    STATUS_CHANGED,
    STATUS_PASS,
    STATUS_SHIFTED,
    STATUS_UNKNOWN,
    RegionEvalOptions,
    RegionEvaluation,
    evaluate_regions,
)

logger = logging.getLogger(__name__)

EVALUATION_AVAILABLE = "available"
EVALUATION_NO_ANNOTATIONS = "no_annotations"
EVALUATION_NOT_AVAILABLE = "not_available"
ENGINE_TEMPLATE_COMPARE = "template_compare"

_STATUS_ORDER = (STATUS_PASS, STATUS_SHIFTED, STATUS_CHANGED, STATUS_UNKNOWN)


class EvaluationService:
    def __init__(
        self,
        annotation_service: AnnotationService,
        *,
        enabled: bool,
        options: RegionEvalOptions | None = None,
    ) -> None:
        self.annotation_service = annotation_service
        self.enabled = enabled
        self.options = options or RegionEvalOptions()

    def evaluate(self, kit_id: str, outcome: DetectionOutcome) -> dict[str, Any]:
        empty = _empty_evaluation()
        if not self.enabled:
            return {
                **empty,
                "status": EVALUATION_NOT_AVAILABLE,
                "reason": "region_evaluation_disabled",
                "message": "元件评估已关闭。",
            }

        template = outcome.template
        if not template.rectified_image_id:
            return {
                **empty,
                "status": EVALUATION_NOT_AVAILABLE,
                "reason": "template_has_no_rectified_image",
                "message": "标准模板没有矫正图，无法确定标注坐标系。",
            }

        records, _ = self.annotation_service.list(
            kit_id, status="confirmed", limit=100_000
        )
        if not records:
            return {
                **empty,
                "status": EVALUATION_NO_ANNOTATIONS,
                "reason": "no_confirmed_annotations",
                "message": "没有已确认的标注，本次不输出元件结论。",
            }

        target_image_id = str(template.rectified_image_id)
        evaluable = [
            record
            for record in records
            if str(record.get("image_id") or "") == target_image_id
        ]
        skipped = len(records) - len(evaluable)
        if not evaluable:
            return {
                **empty,
                "status": EVALUATION_NO_ANNOTATIONS,
                "reason": "annotations_not_in_template_coordinates",
                "message": (
                    "已确认标注不在模板矫正图坐标系里，本次不输出元件结论。"
                ),
                "skipped": skipped,
            }

        results = evaluate_regions(
            template.image,
            outcome.aligned_image,
            evaluable,
            self.options,
        )
        items = [
            _item(record, result)
            for record, result in zip(evaluable, results, strict=True)
        ]
        summary = _summary(items)
        logger.info(
            "元件评估完成 kit_id=%s template=%s total=%s pass=%s shifted=%s "
            "changed=%s unknown=%s skipped=%s",
            kit_id,
            template.template_id,
            summary["total"],
            summary["pass"],
            summary["shifted"],
            summary["changed"],
            summary["unknown"],
            skipped,
        )
        return {
            "status": EVALUATION_AVAILABLE,
            "engine": ENGINE_TEMPLATE_COMPARE,
            "reason": None,
            "message": "按已确认标注逐框比对；只输出状态与分数，不计算总分。",
            "summary": summary,
            "items": items,
            "skipped": skipped,
        }

    def failure(self, message: str) -> dict[str, Any]:
        return {
            **_empty_evaluation(),
            "status": "error",
            "engine": ENGINE_TEMPLATE_COMPARE,
            "reason": "evaluation_failed",
            "message": message,
        }


def _item(record: dict[str, Any], result: RegionEvaluation) -> dict[str, Any]:
    return {
        "annotation_id": result.annotation_id,
        "reference_designator": record.get("reference_designator"),
        "component_name": record.get("component_name"),
        "bbox_norm": record.get("bbox_norm"),
        "bbox_px": result.bbox_px,
        "status": result.status,
        "score": result.score,
        "offset_px": result.offset_px,
        "reason": result.reason,
    }


def _summary(items: list[dict[str, Any]]) -> dict[str, int]:
    summary = {"total": len(items)}
    for status in _STATUS_ORDER:
        summary[status] = sum(1 for item in items if item["status"] == status)
    return summary


def _empty_evaluation() -> dict[str, Any]:
    return {
        "status": EVALUATION_NOT_AVAILABLE,
        "engine": None,
        "reason": None,
        "message": None,
        "summary": {"total": 0},
        "items": [],
        "skipped": 0,
    }
