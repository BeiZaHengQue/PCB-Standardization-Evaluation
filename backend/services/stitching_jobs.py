"""拼接任务与 from-stitch 入口（保留模块）。

2026-11-14 起拼接已从产品流程摘除：`container`、`router`、`job_service`、
`processing_pipeline` 都不再引用拼接服务，本模块也不被任何产品代码 import。
这里保留完整的拼接任务实现，供以后重新启用；步骤见
``docs/拼接重新启用_20261114.md``。

重新启用时：把本类的方法搬回 ``JobService``（或让容器直接实例化本类并让
``stitching`` 路由指向它），恢复 ``router`` 注册与 ``capture_ids`` 请求字段。
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from backend.core.errors import (
    FILE_NOT_FOUND,
    IMAGE_QUALITY_REJECTED,
    INTERNAL_ERROR,
    JOB_NOT_FOUND,
    AppError,
)
from backend.services.job_service import (
    JobService,
    _create_action,
    _job_run,
    _JobCancelled,
)
from backend.services.pipeline_errors import PipelineError
from backend.services.quality_review import apply_review_required
from backend.services.stitching_service import StitchingService
from backend.services.warning_tags import with_stage

logger = logging.getLogger(__name__)


class StitchingJobService(JobService):
    """在 JobService 之上补回拼接任务与 from-stitch 能力。

    产品容器不构造这个类；只有显式启用拼接时才会用到。
    """

    def __init__(
        self, *args: Any, stitching_service: StitchingService, **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        self.stitching_service = stitching_service

    def create_stitching_job(
        self, kit_id: str, capture_ids: list[str], set_as_standard: bool
    ) -> dict[str, Any]:
        canonical_kit = self.stitching_service.validate_captures(
            kit_id, capture_ids
        )
        if set_as_standard:
            # 设标准图会清空模板与标准侧标注，已发布套件必须先下线。
            kit = self.kit_service.get(canonical_kit)
            self.kit_service.assert_editable(kit, action="设置标准图")
        created = self._create_job(
            job_type="stitching",
            kit_id=canonical_kit,
            payload={
                "capture_ids": list(capture_ids),
                "set_as_standard": bool(set_as_standard),
            },
            runner=self._run_stitching,
        )
        logger.info(
            "%s job_id=%s kit_id=%s captures=%s set_as_standard=%s",
            _create_action(created, "拼接任务"),
            created["job_id"],
            canonical_kit,
            len(capture_ids),
            set_as_standard,
        )
        return created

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
        self.kit_service.assert_editable(kit, action="更换标准图")
        self.assert_kit_idle(kit["id"])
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

        self.image_service.replace_standard_image(kit, asset)
        annotation_job = None
        warnings: list[dict[str, Any]] = []
        if auto_annotate:
            try:
                annotation_job = self.create_auto_annotation_job(
                    kit["id"], image_id=canonical_image
                )
            except AppError as exc:
                # 标准图已保存成功，自动标注失败只提示，不回滚。
                warnings.append({"code": exc.code, "message": exc.message})
        logger.info(
            "拼接图设为标准图 kit_id=%s image_id=%s", kit["id"], canonical_image
        )
        return {
            "image": asset,
            "annotation_job": annotation_job,
            "warnings": warnings,
        }

    def _run_stitching(self, job_id: str) -> None:
        job = self._begin_run(
            job_id, progress=0.05, stage="loading", message="加载采集帧"
        )
        if job is None:
            return
        try:
            stitched = self.stitching_service.stitch(
                job["kit_id"],
                list(job["payload"]["capture_ids"]),
                run=_job_run(job),
                progress=self._progress_callback(job_id),
            )
            warnings = with_stage(list(stitched.warnings), "stitching")
            standard_warning = None
            if job["payload"].get("set_as_standard"):
                try:
                    kit = self.kit_service.get(job["kit_id"])
                    # 任务排队期间套件可能已被发布，执行前再校验一次。
                    self.kit_service.assert_editable(kit, action="设置标准图")
                    self.image_service.replace_standard_image(kit, stitched.asset)
                except Exception:
                    logger.exception(
                        "拼接成功但设为标准图失败 job_id=%s kit_id=%s",
                        job_id,
                        job["kit_id"],
                    )
                    standard_warning = {
                        "code": "set_standard_failed",
                        "message": "拼接成功，但设为标准图失败，请在结果中重试",
                        "stage": "saving",
                    }
                    warnings.append(standard_warning)

            quality = dict(stitched.quality)
            quality["warnings"] = warnings
            apply_review_required(
                quality,
                self.settings.review_warning_codes,
                chain_drift_px=self.settings.chain_drift_review_px,
            )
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
                    "image_id": stitched.image_id,
                    "width": stitched.asset["width"],
                    "height": stitched.asset["height"],
                    "relative_url": stitched.relative_url,
                    "quality": quality,
                    "diagnostic_image_url": stitched.diagnostic_url,
                    "quality_report_url": stitched.quality_report_url,
                },
                error=None,
            )
        except _JobCancelled:
            logger.info("拼接任务被取消，删除任务与产物 job_id=%s", job_id)
            self._discard_job(job_id)
        except PipelineError as exc:
            self._fail(job_id, exc.code, exc.message, exc.details)
        except AppError as exc:
            self._fail(job_id, exc.code, exc.message, exc.details)
        except Exception:
            logger.exception("拼接任务异常 job_id=%s", job_id)
            self._fail(job_id, INTERNAL_ERROR, "拼接任务异常，请查看服务日志")
