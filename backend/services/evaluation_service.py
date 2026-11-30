"""元件评估编排：把已确认标注映射到模板坐标系并逐框比对。

MVP 只评估“标注坐标系就是模板矫正图”的 ``confirmed`` 标注；坐标不在模板
矫正图坐标系里的会跳过，并在 ``skipped`` 里计数。逐框结果之外，按
``backend.vision.scoring`` 的口径输出四维分数、缺陷列表与总分。

``evaluate`` 同时产出证据图（总览 + 非 pass 项的参考/待测对比），由任务层
负责落盘并把 URL 填回数据；绘制失败只丢图，不影响结论。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from backend.services.annotation_service import AnnotationService
from backend.services.detection_service import DetectionOutcome
from backend.vision.evaluation_draw import draw_evidence, draw_overlay
from backend.vision.region_evaluator import (
    STATUS_CHANGED,
    STATUS_PASS,
    STATUS_SHIFTED,
    STATUS_UNKNOWN,
    WARNING_SOLDER_JOINT_UNRELIABLE,
    RegionEvalOptions,
    RegionEvaluation,
    evaluate_regions,
)
from backend.vision.scoring import (
    DIMENSION_STATUS_NOT_APPLICABLE,
    ScoringOptions,
    score_evaluation,
)

logger = logging.getLogger(__name__)

EVALUATION_AVAILABLE = "available"
EVALUATION_NO_ANNOTATIONS = "no_annotations"
EVALUATION_NOT_AVAILABLE = "not_available"
ENGINE_TEMPLATE_COMPARE = "template_compare"
STAGE_EVALUATION = "evaluation"

_STATUS_ORDER = (
    STATUS_PASS,
    STATUS_SHIFTED,
    "wrong",
    "missing",
    "reversed",
    "needs_review",
    STATUS_UNKNOWN,
)


@dataclass(slots=True)
class EvaluationOutcome:
    """评估结论数据与证据图；图由任务层保存后回填 URL。"""

    data: dict[str, Any]
    overlay: np.ndarray | None = None
    evidence: dict[str, np.ndarray] = field(default_factory=dict)


class EvaluationService:
    def __init__(
        self,
        annotation_service: AnnotationService,
        *,
        enabled: bool,
        options: RegionEvalOptions | None = None,
        scoring_options: ScoringOptions | None = None,
    ) -> None:
        self.annotation_service = annotation_service
        self.enabled = enabled
        self.options = options or RegionEvalOptions()
        self.scoring_options = scoring_options or ScoringOptions()

    def evaluate(self, kit_id: str, outcome: DetectionOutcome) -> EvaluationOutcome:
        empty = _empty_evaluation()
        if not self.enabled:
            return EvaluationOutcome(
                {
                    **empty,
                    "status": EVALUATION_NOT_AVAILABLE,
                    "reason": "region_evaluation_disabled",
                    "message": "元件评估已关闭。",
                }
            )

        template = outcome.template
        if not template.rectified_image_id:
            return EvaluationOutcome(
                {
                    **empty,
                    "status": EVALUATION_NOT_AVAILABLE,
                    "reason": "template_has_no_rectified_image",
                    "message": "标准模板没有矫正图，无法确定标注坐标系。",
                }
            )

        records, _ = self.annotation_service.list(
            kit_id, status="confirmed", limit=100_000
        )
        if not records:
            return EvaluationOutcome(
                {
                    **empty,
                    "status": EVALUATION_NO_ANNOTATIONS,
                    "reason": "no_confirmed_annotations",
                    "message": "没有已确认的标注，本次不输出元件结论。",
                }
            )

        target_image_id = str(template.rectified_image_id)
        evaluable = [
            record
            for record in records
            if str(record.get("image_id") or "") == target_image_id
        ]
        skipped = len(records) - len(evaluable)
        if not evaluable:
            return EvaluationOutcome(
                {
                    **empty,
                    "status": EVALUATION_NO_ANNOTATIONS,
                    "reason": "annotations_not_in_template_coordinates",
                    "message": (
                        "已确认标注不在模板矫正图坐标系里，本次不输出元件结论。"
                    ),
                    "skipped": skipped,
                }
            )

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
        warnings = _warnings(items)
        scoring = score_evaluation(items, self.scoring_options)
        # 用评分层的最终判定覆盖报告逐项状态（通过/偏移/装反/错装/漏装/待审核）。
        for item, status in zip(
            items, scoring.get("item_status") or [], strict=False
        ):
            item["status"] = status
        summary = _summary(items)
        warnings = _warnings(items)
        logger.info(
            "元件评估完成 kit_id=%s template=%s total=%s pass=%s shifted=%s "
            "wrong=%s missing=%s reversed=%s pending=%s unknown=%s skipped=%s",
            kit_id,
            template.template_id,
            summary["total"],
            summary.get("pass", 0),
            summary.get("shifted", 0),
            summary.get("wrong", 0),
            summary.get("missing", 0),
            summary.get("reversed", 0),
            summary.get("needs_review", 0),
            summary.get("unknown", 0),
            skipped,
        )
        # 把评分层的最终状态写回评估结果，证据图/总览图与报告保持一致。
        for result, status in zip(
            results, scoring.get("item_status") or [], strict=False
        ):
            result.status = status
        overlay, evidence = _render(
            template.image, outcome.aligned_image, evaluable, results
        )
        return EvaluationOutcome(
            data={
                "status": EVALUATION_AVAILABLE,
                "engine": ENGINE_TEMPLATE_COMPARE,
                "reason": None,
                "message": "按已确认标注逐框比对，输出扣分制总分与分项评分。",
                "summary": summary,
                "items": items,
                "skipped": skipped,
                "overlay_image_url": None,
                "warnings": warnings,
                "review_required": bool(warnings)
                or scoring["review_required"],
                "scoring": scoring,
            },
            overlay=overlay,
            evidence=evidence,
        )

    def failure(self, message: str) -> EvaluationOutcome:
        return EvaluationOutcome(
            {
                **_empty_evaluation(),
                "status": "error",
                "engine": ENGINE_TEMPLATE_COMPARE,
                "reason": "evaluation_failed",
                "message": message,
            }
        )


def _render(
    reference: np.ndarray,
    moving: np.ndarray,
    records: list[dict[str, Any]],
    results: list[RegionEvaluation],
) -> tuple[np.ndarray | None, dict[str, np.ndarray]]:
    """绘制证据图；失败只记日志，不影响评估结论。"""

    try:
        overlay = draw_overlay(reference, records, results)
    except Exception:
        logger.exception("绘制评估总览图失败")
        overlay = None

    evidence: dict[str, np.ndarray] = {}
    for record, result in zip(records, results, strict=True):
        if result.status == STATUS_PASS:
            continue
        try:
            evidence[result.annotation_id] = draw_evidence(
                reference, moving, record, result
            )
        except Exception:
            logger.exception(
                "绘制评估证据图失败 annotation_id=%s", result.annotation_id
            )
    return overlay, evidence


def _item(record: dict[str, Any], result: RegionEvaluation) -> dict[str, Any]:
    return {
        "annotation_id": result.annotation_id,
        "reference_designator": record.get("reference_designator"),
        "component_name": record.get("component_name"),
        "bbox_norm": record.get("bbox_norm"),
        "bbox_px": result.bbox_px,
        "status": result.status,
        "score": result.score,
        # 180° 匹配分与细节比只作为评分依据，前端可忽略。
        "flipped_score": result.flipped_score,
        "detail_ratio": result.detail_ratio,
        "offset_px": result.offset_px,
        # 电解电容白条纹极角判装反；判不了时为 None。
        "polarity_mismatch": result.polarity_mismatch,
        # 错装识别与漏装证据，供评分判定链使用。
        "wrong_as": result.wrong_as,
        "wrong_score": result.wrong_score,
        "wrong_gap": result.wrong_gap,
        "center_delta": result.center_delta,
        "reason": result.reason,
        "evidence_image_url": None,
    }


def _summary(items: list[dict[str, Any]]) -> dict[str, int]:
    summary = {"total": len(items)}
    for status in _STATUS_ORDER:
        summary[status] = sum(1 for item in items if item["status"] == status)
    return summary


def _warnings(items: list[dict[str, Any]]) -> list[dict[str, str]]:
    """把“算得出来但不可信”的情况显式告知上层。

    焊点在跨板比对中与错件分布完全重叠（实测真实 0.225~0.498、错件
    0.091~0.512），状态仍按阈值输出，但必须带上复核要求，不能当成确定结论。
    """

    solder_joints = [
        item for item in items if item.get("component_name") == "SolderJoint"
    ]
    if not solder_joints:
        return []
    return [
        {
            "code": WARNING_SOLDER_JOINT_UNRELIABLE,
            "message": (
                f"{len(solder_joints)} 个焊点框在跨板比对中区分度不足，"
                "焊点的 pass/changed 结论需人工复核。"
            ),
        }
    ]


def _empty_evaluation() -> dict[str, Any]:
    return {
        "status": EVALUATION_NOT_AVAILABLE,
        "engine": None,
        "reason": None,
        "message": None,
        "summary": {"total": 0},
        "items": [],
        "skipped": 0,
        "overlay_image_url": None,
        "warnings": [],
        "review_required": False,
        "scoring": _empty_scoring(),
    }


def _empty_scoring() -> dict[str, Any]:
    return {
        "status": DIMENSION_STATUS_NOT_APPLICABLE,
        "score": None,
        "pass_threshold": None,
        "passed": None,
        "review_required": False,
        "dimensions": {},
        "defects": [],
        "deductions": [],
        "total_deduction": 0.0,
        "component_count": 0,
        "component_points": 0.0,
        "max_score": 100.0,
        "score_ceiling": 98.0,
        "severity": {},
    }
