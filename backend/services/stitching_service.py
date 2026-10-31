from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from backend.config.settings import Settings
from backend.core.errors import (
    CAPTURE_LIMIT_EXCEEDED,
    STITCHING_FAILED,
    STITCHING_INSUFFICIENT_IMAGES,
    VALIDATION_ERROR,
    AppError,
)
from backend.services.artifact_service import ArtifactService, ArtifactWriteError
from backend.services.camera_service import CameraService
from backend.services.image_service import ImageService
from backend.services.kit_service import KitService
from backend.services.pipeline_errors import PipelineError
from backend.services.run_workspace import RunWorkspace
from backend.storage.kit_store import KitStore
from backend.vision.image_ops import load_bgr_image
from backend.vision.stitcher import StitchOptions, StitchResult, stitch_frames

logger = logging.getLogger(__name__)

_STITCHED_JPEG_QUALITY = 95
_DIAGNOSTIC_JPEG_QUALITY = 90
_STITCH_OPTIONS = StitchOptions()

ProgressCallback = Callable[[float, str, str], None]


@dataclass(slots=True)
class StitchArtifact:
    asset: dict[str, Any]
    image: np.ndarray
    quality: dict[str, Any]
    diagnostic_url: str | None
    quality_report_url: str | None
    warnings: list[dict[str, Any]]

    @property
    def image_id(self) -> str:
        return str(self.asset["id"])

    @property
    def relative_url(self) -> str:
        return str(self.asset["relative_url"])


class StitchingService:
    """加载采集帧、拼接并保存拼接图；只负责拼接这一件事。"""

    def __init__(
        self,
        settings: Settings,
        kit_store: KitStore,
        kit_service: KitService,
        image_service: ImageService,
        camera_service: CameraService,
        artifact_service: ArtifactService,
    ) -> None:
        self.settings = settings
        self.kit_store = kit_store
        self.kit_service = kit_service
        self.image_service = image_service
        self.camera_service = camera_service
        self.artifact_service = artifact_service

    def validate_captures(self, kit_id: str, capture_ids: list[str]) -> str:
        kit = self.kit_service.get(kit_id)
        if len(capture_ids) < 2:
            raise AppError(
                422,
                STITCHING_INSUFFICIENT_IMAGES,
                "至少需要 2 张采集帧才能拼接",
                details={"provided": len(capture_ids), "minimum": 2},
            )
        limit = self.settings.max_capture_frames
        if len(capture_ids) > limit:
            raise AppError(
                422,
                CAPTURE_LIMIT_EXCEEDED,
                f"单个任务最多支持 {limit} 帧采集图",
                details={"provided": len(capture_ids), "maximum": limit},
            )
        if len(set(capture_ids)) != len(capture_ids):
            counts = Counter(capture_ids)
            duplicates = sorted(
                capture_id for capture_id, count in counts.items() if count > 1
            )
            raise AppError(
                422,
                VALIDATION_ERROR,
                "capture_ids 不能重复",
                details={"duplicates": duplicates},
            )
        self.camera_service.resolve_captures(capture_ids)
        for capture_id in capture_ids:
            self.image_service.resolve_file(capture_id)
        return str(kit["id"])

    def stitch(
        self,
        kit_id: str,
        capture_ids: list[str],
        *,
        run: RunWorkspace | None = None,
        progress: ProgressCallback | None = None,
    ) -> StitchArtifact:
        self._report(progress, 0.05, "loading", "加载采集帧")
        frames = self._load_frames(capture_ids)

        self._report(progress, 0.20, "matching", "正在配准相邻帧")
        result = stitch_frames(frames, _STITCH_OPTIONS)
        quality_report_url = self._save_quality_report(
            kit_id, capture_ids, result, run
        )

        if not result.quality.passed:
            diagnostic_url = self._save_diagnostic(kit_id, result, run)
            details: dict[str, Any] = {
                "reason": result.quality.failure_reason,
                "quality": result.quality.to_dict(include_internal=True),
            }
            if diagnostic_url:
                details["diagnostic_image_url"] = diagnostic_url
            if quality_report_url:
                details["quality_report_url"] = quality_report_url
            raise PipelineError(
                result.quality.failure_code or STITCHING_FAILED,
                result.quality.failure_message or "拼接失败",
                stage="stitching",
                details=details,
            )

        self._report(progress, 0.90, "saving", "保存拼接结果")
        asset = self._save_stitched(kit_id, result, run)
        diagnostic_url = self._save_diagnostic(kit_id, result, run)
        quality = result.quality.to_dict()
        warnings = list(quality.get("warnings", []))
        return StitchArtifact(
            asset=asset,
            image=result.image,
            quality=quality,
            diagnostic_url=diagnostic_url,
            quality_report_url=quality_report_url,
            warnings=warnings,
        )

    def _load_frames(self, capture_ids: list[str]) -> list[np.ndarray]:
        frames: list[np.ndarray] = []
        for capture_id in capture_ids:
            try:
                _, path = self.image_service.resolve_file(capture_id)
            except AppError as exc:
                raise PipelineError(
                    STITCHING_FAILED,
                    f"采集帧 {capture_id} 已被删除或不可访问",
                    stage="stitching",
                    details={"reason": "capture_missing", "capture_id": capture_id},
                ) from exc
            frame = load_bgr_image(path)
            if frame is None:
                raise PipelineError(
                    STITCHING_FAILED,
                    f"无法解码采集帧 {capture_id}",
                    stage="stitching",
                    details={"reason": "capture_decode_failed", "capture_id": capture_id},
                )
            frames.append(frame)
        return frames

    def _save_stitched(
        self,
        kit_id: str,
        result: StitchResult,
        run: RunWorkspace | None,
    ) -> dict[str, Any]:
        assert result.image is not None
        try:
            return self.artifact_service.write_source_image(
                kit_id,
                result.image,
                kind="standard_stitched",
                filename_prefix="stitched",
                quality=_STITCHED_JPEG_QUALITY,
                subdir="images",
                directory=_category(run, "stitched"),
            )
        except ArtifactWriteError as exc:
            raise PipelineError(
                STITCHING_FAILED,
                "拼接结果保存失败",
                stage="stitching",
                details={"reason": "stitched_save_failed"},
            ) from exc

    def _save_quality_report(
        self,
        kit_id: str,
        capture_ids: list[str],
        result: StitchResult,
        run: RunWorkspace | None,
    ) -> str | None:
        """把逐帧/逐对匹配指标落盘，便于人工记录与复调阈值。"""

        payload = result.quality.to_dict(include_internal=True)
        payload["capture_ids"] = list(capture_ids)
        payload["options"] = asdict(_STITCH_OPTIONS)
        try:
            saved = self.artifact_service.write_json(
                kit_id,
                payload,
                filename_prefix="stitching_quality",
                subdir="quality",
                directory=_category(run, "stitched"),
            )
            return saved.relative_url
        except ArtifactWriteError:
            logger.exception("保存拼接质量指标失败 kit_id=%s", kit_id)
            return None

    def _save_diagnostic(
        self,
        kit_id: str,
        result: StitchResult,
        run: RunWorkspace | None,
    ) -> str | None:
        if result.diagnostic_image is None:
            return None
        try:
            saved = self.artifact_service.write_jpeg(
                kit_id,
                result.diagnostic_image,
                filename_prefix="stitching_diagnostic",
                quality=_DIAGNOSTIC_JPEG_QUALITY,
                subdir="images",
                directory=_category(run, "stitched"),
            )
            return saved.relative_url
        except ArtifactWriteError:
            logger.exception("保存拼接诊断图失败 kit_id=%s", kit_id)
            return None

    @staticmethod
    def _report(
        progress: ProgressCallback | None,
        value: float,
        stage: str,
        message: str,
    ) -> None:
        if progress is not None:
            progress(value, stage, message)


def _category(run: RunWorkspace | None, name: str) -> str | None:
    """有任务工作区时按类别归档；没有工作区时交给调用方的默认 subdir。"""

    return run.category(name) if run is not None else None
