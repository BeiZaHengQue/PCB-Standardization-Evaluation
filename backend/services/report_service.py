from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.config.settings import Settings
from backend.services.artifact_service import ArtifactService, SavedArtifact
from backend.services.processing_pipeline import DetectionFlowOutcome
from backend.services.run_workspace import RunWorkspace
from backend.services.warning_tags import with_stage
from backend.utils.time import now_iso

EVALUATION_NOT_AVAILABLE = "not_available"
EVALUATION_NOT_PROVIDED = "evaluation_not_provided"


def _default_evaluation() -> dict[str, Any]:
    """调用方未提供评估结果时的兜底；正常路径由 EvaluationService 覆盖。"""

    return {
        "status": EVALUATION_NOT_AVAILABLE,
        "engine": None,
        "reason": EVALUATION_NOT_PROVIDED,
        "message": "本次未产出元件评估结果。",
        "summary": {"total": 0},
        "items": [],
        "skipped": 0,
        "warnings": [],
        "review_required": False,
        "scoring": {
            "status": "not_applicable",
            "score": None,
            "pass_threshold": None,
            "passed": None,
            "review_required": False,
            "dimensions": {},
            "defects": [],
        },
    }


def aggregate_report_warnings(
    stitching_quality: dict[str, Any] | None,
    detection_warnings: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """报告顶层按阶段汇总告警：先拼接，再标准板/待测板/对齐。

    板面告警已在检测质量里按 ``reference_board`` / ``moving_board`` 标记，
    这里只补充检测质量没有覆盖的拼接阶段，避免重复。
    """

    warnings: list[dict[str, Any]] = []
    if stitching_quality:
        warnings.extend(
            with_stage(
                list(stitching_quality.get("warnings") or []), "stitching"
            )
        )
    warnings.extend(detection_warnings or [])
    return warnings


@dataclass(frozen=True, slots=True)
class DetectionArtifacts:
    aligned_image_id: str
    aligned_image_url: str
    overlay_image_id: str | None
    overlay_image_url: str | None


class ReportService:
    """生成可追溯的检测报告：阶段质量、产物与逐框评估结论。"""

    def __init__(self, settings: Settings, artifact_service: ArtifactService) -> None:
        self.settings = settings
        self.artifact_service = artifact_service

    def build_detection_report(
        self,
        *,
        job_id: str,
        kit: dict[str, Any],
        outcome: DetectionFlowOutcome,
        artifacts: DetectionArtifacts,
        evaluation: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        detection = outcome.detection
        template = detection.template
        source_image = outcome.source_image
        evaluation = evaluation or _default_evaluation()
        return {
            "report_version": 1,
            "generated_at": now_iso(),
            "app_version": self.settings.app_version,
            "kit": {
                "id": kit["id"],
                "name": kit.get("name", ""),
                "status": kit.get("status"),
            },
            "standard_template": {
                "template_id": template.template_id,
                "version": template.template_version,
                "legacy": template.legacy,
                "source_image_id": template.source_image_id,
                "preparation_id": template.preparation_id,
                "rectified_image_url": template.rectified_image_url,
            },
            "detection": {
                "job_id": job_id,
                "image_id": (
                    source_image.get("id") if isinstance(source_image, dict) else None
                ),
                "preparation_id": outcome.preparation.id,
                "rectified_image_id": outcome.preparation.rectified_image_id,
                "stitched_image_id": (
                    outcome.stitched.image_id if outcome.stitched is not None else None
                ),
            },
            "stages": {
                "stitching": (
                    outcome.stitched.quality if outcome.stitched is not None else None
                ),
                "preparation": {
                    "preparation_id": outcome.preparation.id,
                    "source_image_id": outcome.preparation.source_image_id,
                    "width": outcome.preparation.record.get("width"),
                    "height": outcome.preparation.record.get("height"),
                    "board": outcome.preparation.board,
                },
                "alignment": detection.alignment.quality.to_dict(),
            },
            "artifacts": {
                "source_image_url": (
                    source_image.get("relative_url")
                    if isinstance(source_image, dict)
                    else None
                ),
                "stitched_image_url": (
                    outcome.stitched.relative_url if outcome.stitched is not None else None
                ),
                "rectified_image_url": outcome.preparation.rectified_image_url,
                "aligned_image_url": artifacts.aligned_image_url,
                "overlay_image_url": artifacts.overlay_image_url,
            },
            "evaluation": evaluation,
            "review_required": bool(
                detection.quality.get("review_required", False)
                or evaluation.get("review_required", False)
            ),
            "warnings": [
                *aggregate_report_warnings(
                    outcome.stitched.quality
                    if outcome.stitched is not None
                    else None,
                    detection.quality.get("warnings"),
                ),
                *with_stage(
                    list(evaluation.get("warnings") or []), "evaluation"
                ),
            ],
        }

    def save_detection_report(
        self,
        kit_id: str,
        job_id: str,
        report: dict[str, Any],
        *,
        run: RunWorkspace | None = None,
    ) -> SavedArtifact:
        return self.artifact_service.write_json(
            kit_id,
            report,
            filename_prefix=f"detection_report_{job_id[:8]}",
            subdir="reports",
            directory=run.category("report") if run is not None else None,
        )
