from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

from backend.core.errors import (
    FILE_NOT_FOUND,
    PROCESSING_BOARD_FAILED,
    VALIDATION_ERROR,
    AppError,
)
from backend.services.artifact_service import ArtifactWriteError
from backend.services.detection_service import (
    CODE_MOVING_BOARD_FAILED,
    STAGE_MOVING_BOARD,
    DetectionOutcome,
    DetectionService,
)
from backend.services.image_service import ImageService
from backend.services.kit_service import KitService
from backend.services.pipeline_errors import PipelineError, PreparationError
from backend.services.preparation_service import (
    PreparationArtifact,
    PreparationService,
)
from backend.services.run_workspace import RunWorkspace
from backend.services.stitching_service import StitchArtifact, StitchingService
from backend.services.template_service import PreparedTemplate
from backend.services.warning_tags import with_stage

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[float, str, str], None]


# 检测记录目录里的来源图：只登记在文件表，不属于套件图片列表。
RECORD_SOURCE_KIND = "detection_record_source"


@dataclass(frozen=True, slots=True)
class ProcessingSource:
    """一次流程的输入来源；四选一。

    ``file_id`` 用于检测入口从未分配池进图：图片先复制进记录目录再登记成
    文件，不挂到套件 ``images.json``，所以只能按文件表加载。
    """

    capture_ids: tuple[str, ...] = ()
    image_id: str | None = None
    preparation_id: str | None = None
    file_id: str | None = None

    @property
    def kind(self) -> str:
        if self.capture_ids:
            return "captures"
        if self.preparation_id:
            return "preparation"
        if self.file_id:
            return "file"
        return "image"


@dataclass(slots=True)
class StandardProcessingOutcome:
    kit_id: str
    source_image: dict[str, Any]
    preparation: PreparationArtifact
    stitched: StitchArtifact | None = None

    @property
    def source_image_id(self) -> str:
        return str(self.source_image["id"])


@dataclass(slots=True)
class DetectionFlowOutcome:
    kit_id: str
    source_image: dict[str, Any] | None
    preparation: PreparationArtifact
    detection: DetectionOutcome
    stitched: StitchArtifact | None = None
    template: PreparedTemplate | None = None


class ProcessingPipeline:
    """把拼接、板面准备、检测对齐按顺序串起来。

    该层只负责顺序、进度和失败阶段映射；每一段的实现由独立服务提供，
    服务之间不互相调用。
    """

    def __init__(
        self,
        kit_service: KitService,
        image_service: ImageService,
        stitching_service: StitchingService,
        preparation_service: PreparationService,
        detection_service: DetectionService,
    ) -> None:
        self.kit_service = kit_service
        self.image_service = image_service
        self.stitching_service = stitching_service
        self.preparation_service = preparation_service
        self.detection_service = detection_service

    def run_standard(
        self,
        kit_id: str,
        source: ProcessingSource,
        *,
        run: RunWorkspace | None = None,
        progress: ProgressCallback | None = None,
    ) -> StandardProcessingOutcome:
        kit = self.kit_service.get(kit_id)
        if source.kind == "preparation":
            raise AppError(
                422,
                VALIDATION_ERROR,
                "标准板处理需要原始图片或采集帧，不能直接使用已准备结果",
            )

        source_image, image, stitched = self._load_source(
            kit["id"],
            source,
            run=run,
            progress=progress,
            stitch_fraction=0.55,
        )
        self._report(progress, 0.60, "preparing", "提取并矫正 PCB 板面")
        preparation = self._prepare(
            kit["id"],
            image,
            source_image_id=str(source_image["id"]),
            source_kind=str(source_image.get("kind") or source.kind),
            failure_code=PROCESSING_BOARD_FAILED,
            failure_message="标准图板面提取失败",
            stitched=stitched,
            run=run,
        )
        self._report(progress, 0.95, "saving", "保存板面处理结果")
        return StandardProcessingOutcome(
            kit_id=kit["id"],
            source_image=source_image,
            preparation=preparation,
            stitched=stitched,
        )

    def run_detection(
        self,
        kit_id: str,
        source: ProcessingSource,
        *,
        run: RunWorkspace | None = None,
        progress: ProgressCallback | None = None,
    ) -> DetectionFlowOutcome:
        kit = self.kit_service.get(kit_id)
        self._report(progress, 0.10, "loading_template", "加载标准模板")

        # 先准备标准模板：待测板失败时仍然可以返回标准侧质量。
        _, template = self.detection_service.load_template(kit["id"])

        stitched: StitchArtifact | None = None
        source_image: dict[str, Any] | None
        if source.kind == "preparation":
            preparation = self.preparation_service.load(
                kit["id"], str(source.preparation_id)
            )
            source_image = self._image_asset(kit["id"], preparation.source_image_id)
            self._report(progress, 0.35, "aligning", "配准到标准模板")
        else:
            source_image, image, stitched = self._load_source(
                kit["id"],
                source,
                run=run,
                progress=progress,
                stitch_fraction=0.40,
            )
            self._report(progress, 0.45, "preparing", "提取并矫正待测板面")
            preparation = self._prepare(
                kit["id"],
                image,
                source_image_id=str(source_image["id"]),
                source_kind=str(source_image.get("kind") or source.kind),
                failure_code=CODE_MOVING_BOARD_FAILED,
                failure_message="待测图板面提取失败",
                stitched=stitched,
                run=run,
                reference_board=template.board.get("quality"),
            )
            self._report(progress, 0.75, "aligning", "配准到标准模板")

        try:
            detection = self.detection_service.detect_prepared(
                kit["id"], preparation, template=template
            )
        except PipelineError as exc:
            details = dict(exc.details)
            _attach_artifacts(details, stitched=stitched, preparation=preparation)
            raise PipelineError(
                exc.code, exc.message, stage=exc.stage, details=details
            ) from exc

        self._report(progress, 0.92, "saving", "保存对齐结果")
        return DetectionFlowOutcome(
            kit_id=kit["id"],
            source_image=source_image,
            preparation=preparation,
            detection=detection,
            stitched=stitched,
            template=template,
        )

    def _load_source(
        self,
        kit_id: str,
        source: ProcessingSource,
        *,
        run: RunWorkspace | None,
        progress: ProgressCallback | None,
        stitch_fraction: float,
    ) -> tuple[dict[str, Any], np.ndarray, StitchArtifact | None]:
        if source.capture_ids:
            stitched = self.stitching_service.stitch(
                kit_id,
                list(source.capture_ids),
                run=run,
                progress=_scaled_progress(progress, stitch_fraction),
            )
            return stitched.asset, stitched.image, stitched

        if source.file_id:
            return self._load_record_file(source.file_id)

        image_id = source.image_id
        if not image_id:
            raise AppError(
                422, VALIDATION_ERROR, "必须提供采集帧或图片"
            )
        asset = self._image_asset(kit_id, image_id)
        if asset is None:
            raise AppError(404, FILE_NOT_FOUND, "未找到该套件的图片")
        image = self.image_service.load_image(image_id)
        return asset, image, None

    def _load_record_file(
        self, file_id: str
    ) -> tuple[dict[str, Any], np.ndarray, None]:
        """按文件表加载记录目录里的来源图；没有套件图片条目可查。"""

        record, _ = self.image_service.resolve_file(file_id)
        image = self.image_service.load_image(file_id)
        asset = {
            "id": file_id,
            "kind": RECORD_SOURCE_KIND,
            "original_filename": record.get("original_filename"),
            "content_type": record.get("content_type"),
            "width": int(image.shape[1]),
            "height": int(image.shape[0]),
            "relative_url": f"/api/v1/files/{file_id}",
            "created_at": record.get("created_at"),
        }
        return asset, image, None

    def _image_asset(
        self, kit_id: str, image_id: str | None
    ) -> dict[str, Any] | None:
        if not image_id:
            return None
        return self.image_service.get_image_asset(kit_id, image_id)

    def _prepare(
        self,
        kit_id: str,
        image: np.ndarray,
        *,
        source_image_id: str,
        source_kind: str,
        failure_code: str,
        failure_message: str,
        stitched: StitchArtifact | None,
        run: RunWorkspace | None = None,
        reference_board: dict[str, Any] | None = None,
    ) -> PreparationArtifact:
        try:
            return self.preparation_service.prepare(
                kit_id,
                image,
                source_image_id=source_image_id,
                source_kind=source_kind,
                run=run,
            )
        except PreparationError as exc:
            quality = _preparation_quality(
                exc.quality,
                failure_code=failure_code,
                failure_message=failure_message,
                stage=(
                    STAGE_MOVING_BOARD
                    if failure_code == CODE_MOVING_BOARD_FAILED
                    else "preparing"
                ),
                reference_board=reference_board,
            )
            details: dict[str, Any] = {
                "reason": quality["stage"],
                "cause_code": exc.quality.get("failure_code"),
                "quality": quality,
            }
            if stitched is not None:
                details["stitched_image_url"] = stitched.relative_url
                details["stitched_image_id"] = stitched.image_id
            raise PipelineError(
                failure_code,
                f"{failure_message}：{exc.quality.get('failure_message') or '未知原因'}",
                stage=quality["stage"],
                details=details,
            ) from exc
        except ArtifactWriteError as exc:
            raise PipelineError(
                failure_code,
                f"{failure_message}：矫正图保存失败",
                stage="saving",
                details={"reason": "preparation_save_failed"},
            ) from exc

    @staticmethod
    def _report(
        progress: ProgressCallback | None,
        value: float,
        stage: str,
        message: str,
    ) -> None:
        if progress is not None:
            progress(value, stage, message)


def _scaled_progress(
    progress: ProgressCallback | None, fraction: float
) -> ProgressCallback | None:
    if progress is None:
        return None

    def report(value: float, stage: str, message: str) -> None:
        progress(max(0.0, min(1.0, value * fraction)), "stitching", message)

    return report


def _preparation_quality(
    board_quality: dict[str, Any],
    *,
    failure_code: str,
    failure_message: str,
    stage: str,
    reference_board: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "passed": False,
        "review_required": True,
        "warnings": with_stage(list(board_quality.get("warnings", [])), stage),
        "reference_board": reference_board,
        "moving_board": board_quality,
        "alignment": None,
        "stage": stage,
        "failure_code": failure_code,
        "failure_message": failure_message,
        "cause_code": board_quality.get("failure_code"),
    }


def _attach_artifacts(
    details: dict[str, Any],
    *,
    stitched: StitchArtifact | None,
    preparation: PreparationArtifact,
) -> None:
    if stitched is not None:
        details.setdefault("stitched_image_url", stitched.relative_url)
        details.setdefault("stitched_image_id", stitched.image_id)
    details.setdefault("rectified_image_url", preparation.rectified_image_url)
    details.setdefault("rectified_image_id", preparation.rectified_image_id)
    details.setdefault("preparation_id", preparation.id)
