from __future__ import annotations

import logging
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import cv2
import numpy as np

from backend.config.settings import Settings
from backend.core.errors import (
    FILE_NOT_FOUND,
    IMAGE_QUALITY_REJECTED,
    INTERNAL_ERROR,
    JOB_INTERRUPTED,
    JOB_NOT_FOUND,
    STITCHING_FAILED,
    STITCHING_INSUFFICIENT_IMAGES,
    VALIDATION_ERROR,
    AppError,
)
from backend.services.camera_service import CameraService
from backend.services.image_service import AUTO_ANNOTATION_UNAVAILABLE, ImageService
from backend.services.kit_service import KitService
from backend.storage.file_registry import FileRegistry
from backend.storage.job_store import JobStore
from backend.storage.kit_store import KitStore
from backend.utils.time import now_iso
from backend.vision.camera import encode_jpeg
from backend.vision.stitcher import StitchResult, stitch_frames

logger = logging.getLogger(__name__)

_STITCHED_JPEG_QUALITY = 95
_DIAGNOSTIC_JPEG_QUALITY = 90


class _JobFailure(Exception):
    def __init__(
        self, code: str, message: str, details: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


class JobService:
    def __init__(
        self,
        settings: Settings,
        store: JobStore,
        kit_store: KitStore,
        kit_service: KitService,
        image_service: ImageService,
        camera_service: CameraService,
        registry: FileRegistry,
    ) -> None:
        self.settings = settings
        self.store = store
        self.kit_store = kit_store
        self.kit_service = kit_service
        self.image_service = image_service
        self.camera_service = camera_service
        self.registry = registry
        self._lock = threading.RLock()
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, settings.job_worker_count),
            thread_name_prefix="pcb-job",
        )
        self._reconcile_interrupted_jobs()

    def create_stitching_job(
        self, kit_id: str, capture_ids: list[str], set_as_standard: bool
    ) -> dict[str, Any]:
        kit = self.kit_service.get(kit_id)
        canonical_kit = kit["id"]

        if len(capture_ids) < 2:
            raise AppError(
                422,
                STITCHING_INSUFFICIENT_IMAGES,
                "至少需要 2 张采集帧才能拼接",
                details={"provided": len(capture_ids), "minimum": 2},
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

        job_id = str(uuid4())
        timestamp = now_iso()
        job = {
            "id": job_id,
            "type": "stitching",
            "status": "queued",
            "progress": 0.0,
            "stage": "queued",
            "message": "任务已排队",
            "result": None,
            "error": None,
            "kit_id": canonical_kit,
            "payload": {
                "capture_ids": list(capture_ids),
                "set_as_standard": bool(set_as_standard),
            },
            "created_at": timestamp,
            "updated_at": timestamp,
        }
        self.store.create(job)
        try:
            self._executor.submit(self._run_stitching, job_id)
        except RuntimeError:
            logger.exception("提交拼接任务失败 job_id=%s", job_id)
            self._fail(job_id, INTERNAL_ERROR, "任务执行器不可用，请重启服务后重试")
            raise AppError(503, INTERNAL_ERROR, "任务执行器不可用")
        logger.info(
            "创建拼接任务 job_id=%s kit_id=%s captures=%s set_as_standard=%s",
            job_id,
            canonical_kit,
            len(capture_ids),
            set_as_standard,
        )
        return {"job_id": job_id, "status": "queued"}

    def get_job(self, job_id: str) -> dict[str, Any]:
        canonical = self._canonical_id(job_id)
        job = self.store.get(canonical)
        if job is None:
            raise AppError(404, JOB_NOT_FOUND, "未找到该任务")
        return self._view(job)

    def get_stitching_job(self, job_id: str) -> dict[str, Any]:
        job = self.get_job(job_id)
        if job.get("type") != "stitching":
            raise AppError(404, JOB_NOT_FOUND, "未找到该拼接任务")
        return job

    def find_succeeded_stitching_for_image(
        self, kit_id: str, image_id: str
    ) -> dict[str, Any] | None:
        try:
            canonical_kit = str(UUID(kit_id))
            canonical_image = str(UUID(image_id))
        except (ValueError, TypeError):
            return None
        for job in self.store.list_jobs():
            if job.get("type") != "stitching" or job.get("status") != "succeeded":
                continue
            if job.get("kit_id") != canonical_kit:
                continue
            result = job.get("result") or {}
            if result.get("image_id") == canonical_image:
                return job
        return None

    def set_standard_from_stitch(
        self, kit_id: str, image_id: str, *, auto_annotate: bool
    ) -> dict[str, Any]:
        kit = self.kit_service.get(kit_id)
        try:
            canonical_image = str(UUID(image_id))
        except (ValueError, TypeError) as exc:
            raise AppError(
                422, IMAGE_QUALITY_REJECTED, "image_id 必须是 UUID"
            ) from exc

        if (
            self.find_succeeded_stitching_for_image(kit["id"], canonical_image)
            is None
        ):
            raise AppError(
                422,
                IMAGE_QUALITY_REJECTED,
                "该图片不是本套件成功的拼接结果，请先完成拼接",
            )

        asset = next(
            (
                image
                for image in self.kit_store.list_images(kit["id"])
                if image.get("id") == canonical_image
                and image.get("kind") == "standard_stitched"
            ),
            None,
        )
        if asset is None:
            raise AppError(404, FILE_NOT_FOUND, "未找到该拼接图")
        self.image_service.resolve_file(canonical_image)

        self.kit_service.set_standard_image(kit, asset)
        warnings = []
        if auto_annotate:
            warnings.append(
                {
                    "code": AUTO_ANNOTATION_UNAVAILABLE,
                    "message": "自动标注尚未接入，本次仅保存标准图",
                }
            )
        logger.info(
            "拼接图设为标准图 kit_id=%s image_id=%s", kit["id"], canonical_image
        )
        return {"image": asset, "annotation_job": None, "warnings": warnings}

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _run_stitching(self, job_id: str) -> None:
        job = self.store.get(job_id)
        if job is None:
            logger.error("拼接任务不存在 job_id=%s", job_id)
            return

        try:
            self._update(
                job_id,
                status="running",
                progress=0.05,
                stage="loading",
                message="加载采集帧",
            )
            capture_ids = list(job["payload"]["capture_ids"])
            frames: list[np.ndarray] = []
            for capture_id in capture_ids:
                try:
                    _, path = self.image_service.resolve_file(capture_id)
                except AppError as exc:
                    raise _JobFailure(
                        STITCHING_FAILED,
                        f"采集帧 {capture_id} 已被删除或不可访问",
                        {"reason": "capture_missing", "capture_id": capture_id},
                    ) from exc
                frame = _read_image(path)
                if frame is None:
                    raise _JobFailure(
                        STITCHING_FAILED,
                        f"无法解码采集帧 {capture_id}",
                        {"reason": "capture_decode_failed", "capture_id": capture_id},
                    )
                frames.append(frame)

            self._update(
                job_id,
                progress=0.2,
                stage="matching",
                message="正在配准相邻帧",
            )
            result = stitch_frames(frames)

            if not result.quality.passed:
                diagnostic_url = self._save_diagnostic(job, result)
                details: dict[str, Any] = {
                    "reason": result.quality.failure_reason,
                    "quality": result.quality.to_dict(include_internal=True),
                }
                if diagnostic_url:
                    details["diagnostic_image_url"] = diagnostic_url
                self._fail(
                    job_id,
                    result.quality.failure_code or STITCHING_FAILED,
                    result.quality.failure_message or "拼接失败",
                    details,
                )
                return

            self._update(
                job_id,
                progress=0.9,
                stage="saving",
                message="保存拼接结果",
            )
            asset, diagnostic_url, warnings = self._save_success(job, result)

            standard_warning = None
            if job["payload"].get("set_as_standard"):
                try:
                    kit = self.kit_service.get(job["kit_id"])
                    self.kit_service.set_standard_image(kit, asset)
                except Exception:
                    logger.exception(
                        "拼接成功但设为标准图失败 job_id=%s kit_id=%s",
                        job_id,
                        job["kit_id"],
                    )
                    standard_warning = {
                        "code": "set_standard_failed",
                        "message": "拼接成功，但设为标准图失败，请在结果中重试",
                    }
                    warnings.append(standard_warning)

            quality = result.quality.to_dict()
            quality["warnings"] = list(quality.get("warnings", []))
            if warnings:
                quality["warnings"].extend(warnings)
            message = "拼接完成"
            if standard_warning:
                message = "拼接完成，但设为标准图失败"
            self._update(
                job_id,
                status="succeeded",
                progress=1.0,
                stage="completed",
                message=message,
                result={
                    "image_id": asset["id"],
                    "width": asset["width"],
                    "height": asset["height"],
                    "relative_url": asset["relative_url"],
                    "quality": quality,
                    "diagnostic_image_url": diagnostic_url,
                },
                error=None,
            )
            logger.info(
                "拼接任务完成 job_id=%s image_id=%s size=%sx%s",
                job_id,
                asset["id"],
                asset["width"],
                asset["height"],
            )
        except _JobFailure as exc:
            self._fail(job_id, exc.code, exc.message, exc.details)
        except AppError as exc:
            self._fail(job_id, exc.code, exc.message, exc.details)
        except Exception:
            logger.exception("拼接任务异常 job_id=%s", job_id)
            self._fail(job_id, INTERNAL_ERROR, "拼接任务异常，请查看服务日志")

    def _save_success(
        self, job: dict[str, Any], result: StitchResult
    ) -> tuple[dict[str, Any], str | None, list[dict[str, str]]]:
        assert result.image is not None
        kit_id = job["kit_id"]
        self._require_kit_dir(kit_id)
        image_id = str(uuid4())
        timestamp = now_iso()
        filename = f"{image_id}.jpg"
        try:
            data = encode_jpeg(result.image, _STITCHED_JPEG_QUALITY)
        except ValueError as exc:
            raise _JobFailure(
                STITCHING_FAILED, "拼接图编码失败", {"reason": "encode_failed"}
            ) from exc

        self.kit_store.write_image_bytes(kit_id, filename, data)
        absolute_path = self.kit_store.kit_dir(kit_id) / "images" / filename
        asset = {
            "id": image_id,
            "kind": "standard_stitched",
            "original_filename": f"stitched_{job['id'][:8]}.jpg",
            "content_type": "image/jpeg",
            "width": int(result.image.shape[1]),
            "height": int(result.image.shape[0]),
            "relative_url": f"/api/v1/files/{image_id}",
            "created_at": timestamp,
        }
        record = {
            "file_id": image_id,
            "kit_id": kit_id,
            "relative_path": f"kits/{kit_id}/images/{filename}",
            "content_type": "image/jpeg",
            "original_filename": asset["original_filename"],
            "created_at": timestamp,
        }
        try:
            self.registry.register(record)
            self.kit_store.add_image(kit_id, asset)
        except Exception:
            self.registry.remove(image_id)
            absolute_path.unlink(missing_ok=True)
            raise

        diagnostic_url = self._save_diagnostic(job, result)
        return asset, diagnostic_url, []

    def _save_diagnostic(
        self, job: dict[str, Any], result: StitchResult
    ) -> str | None:
        if result.diagnostic_image is None:
            return None
        kit_id = job["kit_id"]
        if not self.kit_store.kit_dir(kit_id).is_dir():
            logger.warning("套件已删除，跳过拼接诊断图 job_id=%s", job["id"])
            return None
        diagnostic_id = str(uuid4())
        timestamp = now_iso()
        filename = f"{diagnostic_id}.jpg"
        absolute_path = self.kit_store.kit_dir(kit_id) / "images" / filename
        try:
            data = encode_jpeg(
                result.diagnostic_image, _DIAGNOSTIC_JPEG_QUALITY
            )
            self.kit_store.write_image_bytes(kit_id, filename, data)
            record = {
                "file_id": diagnostic_id,
                "kit_id": kit_id,
                "relative_path": f"kits/{kit_id}/images/{filename}",
                "content_type": "image/jpeg",
                "original_filename": f"stitching_diagnostic_{job['id'][:8]}.jpg",
                "created_at": timestamp,
            }
            self.registry.register(record)
            return f"/api/v1/files/{diagnostic_id}"
        except Exception:
            logger.exception(
                "保存拼接诊断图失败 job_id=%s kit_id=%s", job["id"], kit_id
            )
            try:
                self.registry.remove(diagnostic_id)
            except Exception:
                logger.exception("清理诊断图登记失败 file_id=%s", diagnostic_id)
            absolute_path.unlink(missing_ok=True)
            return None

    def _update(self, job_id: str, **changes: Any) -> None:
        with self._lock:
            job = self.store.get(job_id)
            if job is None:
                logger.error("更新任务时未找到 job_id=%s", job_id)
                return
            job.update(changes)
            job["updated_at"] = now_iso()
            self.store.save(job)

    def _fail(
        self,
        job_id: str,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        logger.info("拼接任务失败 job_id=%s code=%s message=%s", job_id, code, message)
        self._update(
            job_id,
            status="failed",
            progress=1.0,
            stage="failed",
            message=message,
            result=None,
            error={
                "code": code,
                "message": message,
                "details": details or {},
            },
        )

    def _view(self, job: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": job["id"],
            "type": job.get("type", ""),
            "status": job.get("status", "failed"),
            "progress": float(job.get("progress", 0.0)),
            "stage": job.get("stage", ""),
            "message": job.get("message", ""),
            "result": job.get("result"),
            "error": job.get("error"),
        }

    def _canonical_id(self, job_id: str) -> str:
        try:
            return str(UUID(job_id))
        except (ValueError, TypeError) as exc:
            raise AppError(404, JOB_NOT_FOUND, "未找到该任务") from exc

    def _require_kit_dir(self, kit_id: str) -> None:
        if not self.kit_store.kit_dir(kit_id).is_dir():
            raise _JobFailure(
                STITCHING_FAILED,
                "套件已删除，拼接结果无法保存",
                {"reason": "kit_deleted", "kit_id": kit_id},
            )

    def _reconcile_interrupted_jobs(self) -> None:
        for job in self.store.list_jobs():
            if job.get("status") not in ("queued", "running"):
                continue
            job["status"] = "failed"
            job["progress"] = 1.0
            job["stage"] = "failed"
            job["message"] = "服务重启，任务中断，请重新提交"
            job["error"] = {
                "code": JOB_INTERRUPTED,
                "message": "服务重启，任务中断，请重新提交",
                "details": {},
            }
            job["updated_at"] = now_iso()
            try:
                self.store.save(job)
                logger.info(
                    "重启后标记遗留任务失败 job_id=%s status=%s",
                    job.get("id"),
                    job.get("status"),
                )
            except Exception:
                logger.exception(
                    "重启后更新遗留任务失败 job_id=%s", job.get("id")
                )


def _read_image(path: Path) -> np.ndarray | None:
    try:
        data = np.fromfile(path, dtype=np.uint8)
    except OSError:
        logger.exception("读取采集帧失败 path=%s", path)
        return None
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)
