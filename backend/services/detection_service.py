from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import numpy as np

from backend.core.errors import KIT_NOT_READY, AppError
from backend.services.kit_service import KitService
from backend.services.pipeline_errors import PipelineError, TemplateError
from backend.services.preparation_service import PreparationArtifact, PreparationService
from backend.services.template_service import PreparedTemplate, TemplateService
from backend.services.warning_tags import with_stage
from backend.vision.alignment import AlignOptions, AlignResult, align_to_reference, build_overlay

logger = logging.getLogger(__name__)

CODE_REFERENCE_BOARD_FAILED = "normalize_reference_board_failed"
CODE_MOVING_BOARD_FAILED = "normalize_moving_board_failed"
CODE_ALIGNMENT_FAILED = "normalize_alignment_failed"

STAGE_REFERENCE_BOARD = "reference_board"
STAGE_MOVING_BOARD = "moving_board"
STAGE_ALIGNMENT = "alignment"


@dataclass(slots=True)
class DetectionOutcome:
    kit_id: str
    standard_image: dict[str, Any] | None
    template: PreparedTemplate
    moving: PreparationArtifact
    alignment: AlignResult
    aligned_image: np.ndarray
    overlay_image: np.ndarray
    quality: dict[str, Any]

    @property
    def standard_image_id(self) -> str | None:
        if self.standard_image and self.standard_image.get("id"):
            return str(self.standard_image["id"])
        return self.template.source_image_id

    @property
    def reference_cache_hit(self) -> bool:
        return self.template.cache_hit


class DetectionService:
    """把已准备的待测板对齐到标准模板；不负责拼接和板面提取。"""

    def __init__(
        self,
        kit_service: KitService,
        template_service: TemplateService,
        preparation_service: PreparationService,
        *,
        options: AlignOptions | None = None,
    ) -> None:
        self.kit_service = kit_service
        self.template_service = template_service
        self.preparation_service = preparation_service
        self.options = options or AlignOptions()

    def ensure_ready(self, kit_id: str) -> dict[str, Any]:
        kit = self.kit_service.get(kit_id)
        # 2026-11-15 拍板：只有已发布套件能检测。
        if kit.get("status") != "ready":
            raise AppError(
                409,
                KIT_NOT_READY,
                "套件尚未发布，无法进行检测",
                details={"status": kit.get("status")},
            )
        if not kit.get("standard_template") and not kit.get("standard_image"):
            raise AppError(
                409,
                KIT_NOT_READY,
                "套件尚未设置标准模板或标准图，无法进行检测",
            )
        return kit

    def load_template(
        self, kit_id: str
    ) -> tuple[dict[str, Any], PreparedTemplate]:
        """提前准备标准模板，让待测板失败时仍能返回标准侧质量。"""

        kit = self.ensure_ready(kit_id)
        return kit, self._load_template(kit)

    def detect(self, kit_id: str, preparation_id: str) -> DetectionOutcome:
        moving = self.preparation_service.load(kit_id, preparation_id)
        return self.detect_prepared(kit_id, moving)

    def detect_prepared(
        self,
        kit_id: str,
        moving: PreparationArtifact,
        *,
        template: PreparedTemplate | None = None,
    ) -> DetectionOutcome:
        kit = self.ensure_ready(kit_id)
        if template is None:
            template = self._load_template(kit)

        alignment = align_to_reference(
            template.image,
            moving.image,
            self.options,
            reference_features=template.features,
        )
        warnings = [
            *with_stage(template.warnings, STAGE_REFERENCE_BOARD),
            *with_stage(moving.warnings, STAGE_MOVING_BOARD),
            *with_stage(alignment.quality.warnings, STAGE_ALIGNMENT),
        ]
        if not alignment.quality.passed or alignment.image is None:
            quality = self._failure_quality(
                template=template,
                moving=moving,
                alignment=alignment,
                warnings=warnings,
            )
            raise PipelineError(
                CODE_ALIGNMENT_FAILED,
                f"板面对齐失败：{alignment.quality.failure_message or '未知原因'}",
                stage=STAGE_ALIGNMENT,
                details={
                    "reason": STAGE_ALIGNMENT,
                    "cause_code": alignment.quality.failure_code,
                    "quality": quality,
                },
            )

        quality = {
            "passed": True,
            "warnings": warnings,
            "reference_board": template.board.get("quality"),
            "moving_board": moving.board.get("quality"),
            "alignment": alignment.quality.to_dict(),
        }
        overlay = build_overlay(template.image, alignment.image)
        logger.info(
            "检测对齐完成 kit_id=%s template=%s moving_preparation=%s size=%sx%s",
            kit["id"],
            template.template_id,
            moving.id,
            alignment.image.shape[1],
            alignment.image.shape[0],
        )
        return DetectionOutcome(
            kit_id=kit["id"],
            standard_image=kit.get("standard_image"),
            template=template,
            moving=moving,
            alignment=alignment,
            aligned_image=alignment.image,
            overlay_image=overlay,
            quality=quality,
        )

    def _load_template(self, kit: dict[str, Any]) -> PreparedTemplate:
        try:
            return self.template_service.load_reference(
                kit["id"], align_options=self.options
            )
        except TemplateError as exc:
            raise PipelineError(
                exc.code,
                exc.message,
                stage=STAGE_REFERENCE_BOARD,
                details=exc.details or {"reason": STAGE_REFERENCE_BOARD},
            ) from exc

    @staticmethod
    def _failure_quality(
        *,
        template: PreparedTemplate,
        moving: PreparationArtifact,
        alignment: AlignResult,
        warnings: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return {
            "passed": False,
            "review_required": True,
            "warnings": warnings,
            "reference_board": template.board.get("quality"),
            "moving_board": moving.board.get("quality"),
            "alignment": alignment.quality.to_dict(),
            "stage": STAGE_ALIGNMENT,
            "failure_code": CODE_ALIGNMENT_FAILED,
            "failure_message": alignment.quality.failure_message,
            "cause_code": alignment.quality.failure_code,
        }

