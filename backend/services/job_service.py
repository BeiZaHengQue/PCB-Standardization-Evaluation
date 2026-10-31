from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from backend.config.settings import Settings
from backend.core.errors import (
    DETECTION_FAILED,
    DETECTION_JOB_RUNNING,
    FILE_NOT_FOUND,
    IMAGE_QUALITY_REJECTED,
    INFERENCE_FAILED,
    INTERNAL_ERROR,
    JOB_INTERRUPTED,
    JOB_NOT_CANCELLABLE,
    JOB_NOT_FOUND,
    KIT_HAS_RUNNING_JOBS,
    KIT_NOT_READY,
    MODEL_NOT_READY,
    PROCESSING_FAILED,
    REPORT_NOT_FOUND,
    VALIDATION_ERROR,
    AppError,
)
from backend.services.annotation_service import AnnotationService
from backend.services.artifact_service import ArtifactService, ArtifactWriteError
from backend.services.detection_record_service import DetectionRecordService
from backend.services.evaluation_service import EvaluationOutcome, EvaluationService
from backend.services.image_service import ImageService
from backend.services.inbox_service import InboxService
from backend.services.kit_service import KitService
from backend.services.pipeline_errors import PipelineError
from backend.services.preparation_service import PreparationService
from backend.services.processing_pipeline import ProcessingPipeline, ProcessingSource
from backend.services.quality_review import apply_review_required, needs_review
from backend.services.report_service import DetectionArtifacts, ReportService
from backend.services.run_workspace import RunKind, RunWorkspace
from backend.services.stitching_service import StitchingService
from backend.services.template_service import TemplateService
from backend.services.warning_tags import with_stage
from backend.storage.file_registry import FileRegistry
from backend.storage.job_store import JobStore
from backend.storage.kit_store import KitStore
from backend.utils.time import now_iso

logger = logging.getLogger(__name__)

_ALIGNED_JPEG_QUALITY = 95
_DIAGNOSTIC_JPEG_QUALITY = 90
# 任务终态；此时 run.json 需要与任务状态同步落盘。
_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled"})
# 还在占用工作线程的活跃状态，套件删除时据此拦截。
_ACTIVE_STATUSES = frozenset({"queued", "running"})
# 互斥标记没有对应任务时，这段时间内仍视为活跃：文件刚建好、任务尚未落盘。
_CLAIM_GRACE_SECONDS = 5.0


class _JobCancelled(Exception):
    """用户取消任务；只在进度回调的检查点抛出，由任务线程自行收尾。"""


class JobService:
    """任务生命周期与结果持久化；具体图像流程委托给 ProcessingPipeline。"""

    def __init__(
        self,
        settings: Settings,
        store: JobStore,
        kit_store: KitStore,
        kit_service: KitService,
        image_service: ImageService,
        preparation_service: PreparationService,
        stitching_service: StitchingService,
        pipeline: ProcessingPipeline,
        template_service: TemplateService,
        report_service: ReportService,
        artifact_service: ArtifactService,
        annotation_service: AnnotationService,
        evaluation_service: EvaluationService,
        detection_record_service: DetectionRecordService,
        registry: FileRegistry,
        inbox_service: InboxService,
    ) -> None:
        self.settings = settings
        self.store = store
        self.kit_store = kit_store
        self.kit_service = kit_service
        self.image_service = image_service
        self.preparation_service = preparation_service
        self.stitching_service = stitching_service
        self.pipeline = pipeline
        self.template_service = template_service
        self.report_service = report_service
        self.artifact_service = artifact_service
        self.annotation_service = annotation_service
        self.evaluation_service = evaluation_service
        self.detection_record_service = detection_record_service
        self.registry = registry
        self.inbox_service = inbox_service
        self._lock = threading.RLock()
        # 运行中任务的取消标记；排队任务直接删记录，不走这里。
        self._cancel_events: dict[str, threading.Event] = {}
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, settings.job_worker_count),
            thread_name_prefix="pcb-job",
        )
        self._reconcile_interrupted_jobs()

    def create_stitching_job(
        self, kit_id: str, capture_ids: list[str], set_as_standard: bool
    ) -> dict[str, Any]:
        canonical_kit = self.stitching_service.validate_captures(
            kit_id, capture_ids
        )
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

    def create_processing_job(
        self,
        kit_id: str,
        *,
        capture_ids: list[str] | None = None,
        image_id: str | None = None,
    ) -> dict[str, Any]:
        kit = self.kit_service.get(kit_id)
        captures = list(capture_ids or [])
        if captures:
            canonical_kit = self.stitching_service.validate_captures(
                kit["id"], captures
            )
        else:
            canonical_kit = kit["id"]
            if not image_id:
                raise AppError(
                    422, VALIDATION_ERROR, "必须提供采集帧或图片"
                )
            canonical_image = self._require_uuid(image_id, "image_id")
            asset = self.image_service.get_image_asset(canonical_kit, canonical_image)
            if asset is None:
                raise AppError(404, FILE_NOT_FOUND, "未找到该套件的图片")
            self.image_service.resolve_file(canonical_image)
            image_id = canonical_image

        created = self._create_job(
            job_type="processing",
            kit_id=canonical_kit,
            payload={"capture_ids": captures, "image_id": image_id},
            runner=self._run_processing,
        )
        logger.info(
            "%s job_id=%s kit_id=%s captures=%s image_id=%s",
            _create_action(created, "板面处理任务"),
            created["job_id"],
            canonical_kit,
            len(captures),
            image_id,
        )
        return created

    def start_standard_setup(self, kit_id: str, image_id: str) -> dict[str, Any]:
        """标准图就位后的自动链：板面处理 → 冻结模板 → 自动标注。

        由分配标准图的入口调用。三步在同一条任务链里推进：板面处理成功后
        立刻冻结模板，再按模板矫正图跑自动标注，前端不需要再来点按钮。
        后两步的结果记在任务结果的 ``auto_setup`` 上，失败也不会让已经
        完成的板面处理作废。
        """

        kit = self.kit_service.get(kit_id)
        canonical_image = self._require_uuid(image_id, "image_id")
        asset = self.image_service.get_image_asset(kit["id"], canonical_image)
        if asset is None:
            raise AppError(404, FILE_NOT_FOUND, "未找到该套件的图片")
        self.image_service.resolve_file(canonical_image)

        created = self._create_job(
            job_type="processing",
            kit_id=kit["id"],
            payload={"capture_ids": [], "image_id": canonical_image},
            runner=self._run_processing,
            auto_setup=True,
        )
        logger.info(
            "%s job_id=%s kit_id=%s image_id=%s 自动链=矫正→冻结模板→自动标注",
            _create_action(created, "标准图自动处理"),
            created["job_id"],
            kit["id"],
            canonical_image,
        )
        return created

    def create_detection_job(
        self,
        kit_id: str,
        *,
        image_id: str | None = None,
        preparation_id: str | None = None,
        capture_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        kit = self._require_detectable_kit(kit_id)

        captures = list(capture_ids or [])
        if captures:
            canonical_kit = self.stitching_service.validate_captures(
                kit["id"], captures
            )
        else:
            canonical_kit = kit["id"]
            if preparation_id:
                preparation_id = self._require_uuid(
                    preparation_id, "preparation_id"
                )
                self.preparation_service.get_record(
                    canonical_kit, preparation_id
                )
            elif image_id:
                image_id = self._require_uuid(image_id, "image_id")
                asset = self.image_service.get_image_asset(
                    canonical_kit, image_id
                )
                if asset is None:
                    raise AppError(404, FILE_NOT_FOUND, "未找到该套件的图片")
                self.image_service.resolve_file(image_id)
            else:
                raise AppError(
                    422, VALIDATION_ERROR, "必须提供检测图片来源"
                )

        created = self._create_job(
            job_type="detection",
            kit_id=canonical_kit,
            payload={
                "image_id": image_id,
                "preparation_id": preparation_id,
                "capture_ids": captures,
            },
            runner=self._run_detection,
        )
        logger.info(
            "%s job_id=%s kit_id=%s source=%s",
            _create_action(created, "检测任务"),
            created["job_id"],
            canonical_kit,
            "captures" if captures else ("preparation" if preparation_id else "image"),
        )
        return created

    def create_detection_jobs_from_inbox(
        self, kit_id: str, *, image_ids: list[str]
    ) -> list[dict[str, Any]]:
        """检测入口从未分配池选图：一张图一条记录，任务按提交顺序串行执行。

        每张图先把副本复制进自己的记录目录，原图留在待测池；检测成功后
        才删池里那张，失败则保留可重新提交。单线程由
        ``settings.job_worker_count`` 控制，这里不写死。

        整批先做一次轻校验再建任务：图在整个池里找不到、或者文件已丢失，
        都在动手之前整批拒绝，不会留下一半已排队的任务。
        """

        kit = self._require_detectable_kit(kit_id)
        unique_ids = list(dict.fromkeys(image_ids))
        if not unique_ids:
            raise AppError(422, VALIDATION_ERROR, "至少选择一张待测图片")
        self.inbox_service.assert_detectable(unique_ids)
        created = [
            self._create_detection_job_from_inbox(kit["id"], file_id)
            for file_id in unique_ids
        ]
        logger.info(
            "提交待测池批量检测 kit_id=%s images=%s 新建=%s",
            kit["id"],
            len(unique_ids),
            sum(1 for item in created if not item.get("deduplicated")),
        )
        return created

    def _create_detection_job_from_inbox(
        self, kit_id: str, inbox_file_id: str
    ) -> dict[str, Any]:
        record_id = str(uuid4())
        staged = self.inbox_service.stage_for_detection(
            kit_id=kit_id, record_id=record_id, file_id=inbox_file_id
        )
        try:
            created = self._create_job(
                job_type="detection",
                kit_id=kit_id,
                payload={
                    "image_id": None,
                    "preparation_id": None,
                    "capture_ids": [],
                    "inbox_file_id": inbox_file_id,
                    "source_file_id": staged["file_id"],
                },
                runner=self._run_detection,
                record_id=record_id,
                intake_key=f"inbox:{inbox_file_id}",
            )
        except Exception:
            self.inbox_service.discard_staged(staged)
            raise
        if created.get("deduplicated"):
            # 同一张池图已经在排队/检测，本次副本用不上，删掉避免留孤立文件。
            self.inbox_service.discard_staged(staged)
        logger.info(
            "%s job_id=%s kit_id=%s inbox_file_id=%s",
            _create_action(created, "检测任务"),
            created["job_id"],
            kit_id,
            inbox_file_id,
        )
        return {**created, "inbox_file_id": inbox_file_id}

    def create_auto_annotation_job(
        self,
        kit_id: str,
        *,
        image_id: str | None = None,
        use_bom: bool = False,
        replace_existing_candidates: bool = False,
    ) -> dict[str, Any]:
        kit = self.kit_service.get(kit_id)
        self.kit_service.assert_editable(kit, action="修改标注")
        detector = self.annotation_service.detector
        if detector is None or not detector.available():
            raise AppError(
                503,
                MODEL_NOT_READY,
                "检测模型不可用：请检查权重与推理依赖",
            )
        target_image_id = self.annotation_service.resolve_target_image(
            kit["id"], image_id
        )

        created = self._create_job(
            job_type="auto_annotation",
            kit_id=kit["id"],
            payload={
                "image_id": target_image_id,
                "use_bom": bool(use_bom),
                "replace_existing_candidates": bool(
                    replace_existing_candidates
                ),
            },
            runner=self._run_auto_annotation,
        )
        logger.info(
            "%s job_id=%s kit_id=%s image_id=%s",
            _create_action(created, "自动标注任务"),
            created["job_id"],
            kit["id"],
            target_image_id,
        )
        return created

    def _require_detectable_kit(self, kit_id: str) -> dict[str, Any]:
        """检测前置条件：套件存在，且有可用的标准模板或标准图。"""

        kit = self.kit_service.get(kit_id)
        if not kit.get("standard_template") and not kit.get("standard_image"):
            raise AppError(
                409,
                KIT_NOT_READY,
                "套件尚未设置标准模板或标准图，无法进行检测",
            )
        return kit

    def _create_job(
        self,
        *,
        job_type: str,
        kit_id: str,
        payload: dict[str, Any],
        runner: Callable[[str], None],
        record_id: str | None = None,
        intake_key: str | None = None,
        auto_setup: bool = False,
    ) -> dict[str, Any]:
        # 检查与落盘在同一把锁里完成，避免两个并发请求各建一个任务。
        with self._lock:
            existing = self._find_active_job(
                job_type, kit_id, payload, intake_key=intake_key
            )
            if existing is not None:
                # 复用的任务可能是手动提交的，补上标记让它继续跑后面的自动链。
                if auto_setup and not existing.get("auto_setup"):
                    self._update(existing["id"], auto_setup=True)
                logger.info(
                    "复用进行中的任务 job_id=%s type=%s kit_id=%s status=%s",
                    existing["id"],
                    job_type,
                    kit_id,
                    existing.get("status"),
                )
                return {
                    "job_id": existing["id"],
                    "status": existing.get("status", "queued"),
                    "deduplicated": True,
                }

            job_id = str(uuid4())
            timestamp = now_iso()
            # 检测一次一个记录目录：目录名用记录 id，删除记录时整个目录进回收站。
            if job_type == "detection":
                record_id = record_id or str(uuid4())
                run = RunWorkspace.for_detection_record(
                    kit_id=kit_id, record_id=record_id
                )
            else:
                record_id = None
                run = RunWorkspace.create(
                    kind=_run_kind(job_type),
                    kit_id=kit_id,
                    run_id=job_id,
                    created_at=timestamp,
                )
            job = {
                "id": job_id,
                "type": job_type,
                "status": "queued",
                "progress": 0.0,
                "stage": "queued",
                "message": "任务已排队",
                "result": None,
                "error": None,
                "kit_id": kit_id,
                "record_id": record_id,
                "intake_key": intake_key,
                # 标准图就位后的自动链标记：处理完成后继续冻结模板、自动标注。
                "auto_setup": bool(auto_setup),
                "payload": payload,
                "run_dir": run.relative_dir,
                "created_at": timestamp,
                "updated_at": timestamp,
            }
            self.store.create(job)
            self._write_run_manifest(job_id)
        try:
            self._executor.submit(runner, job_id)
        except RuntimeError:
            logger.exception("提交任务失败 type=%s job_id=%s", job_type, job_id)
            self._fail(job_id, INTERNAL_ERROR, "任务执行器不可用，请重启服务后重试")
            raise AppError(503, INTERNAL_ERROR, "任务执行器不可用")
        return {"job_id": job_id, "status": "queued", "deduplicated": False}

    def _find_active_job(
        self,
        job_type: str,
        kit_id: str,
        payload: dict[str, Any],
        *,
        intake_key: str | None = None,
    ) -> dict[str, Any] | None:
        """同套件、同类型、同输入且仍未结束的任务；任务结束后允许重新提交。

        未分配池入口的 payload 带随机副本 id，不能按 payload 比对；改为比较
        稳定的 ``intake_key``（池里的原图 id）。
        """

        target = None if intake_key is not None else _payload_fingerprint(payload)
        for job in self.store.list_jobs():
            if job.get("status") not in _ACTIVE_STATUSES:
                continue
            if job.get("type") != job_type or job.get("kit_id") != kit_id:
                continue
            if intake_key is not None:
                if job.get("intake_key") == intake_key:
                    return job
                continue
            if _payload_fingerprint(job.get("payload") or {}) == target:
                return job
        return None

    def _claim_path(self, kit_id: str) -> Path:
        return self.kit_store.kit_dir(kit_id) / "detection.claim"

    def _acquire_detection_claim(self, kit_id: str, job_id: str) -> None:
        """用 ``O_CREAT|O_EXCL`` 抢套件检测权；文件即锁，跨进程有效。

        检测权在任务真正开跑时抢：一批待测图会排成多个任务，只在执行期间
        独占同一套件的模板缓存。同一个任务重复调用视为已持有。
        """

        path = self._claim_path(kit_id)
        if self._claim_job_id(path) == job_id:
            return
        payload = json.dumps(
            {"job_id": job_id, "acquired_at": now_iso()}, ensure_ascii=False
        ).encode("utf-8")
        for attempt in (0, 1):
            try:
                handle = os.fdopen(
                    os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644),
                    "wb",
                )
            except FileExistsError:
                if attempt == 0 and self._claim_is_stale(path):
                    # 上次进程被杀等异常留下的标记：清理后重试一次。
                    logger.info(
                        "清理陈旧检测互斥标记 kit_id=%s path=%s", kit_id, path
                    )
                    path.unlink(missing_ok=True)
                    continue
                holder = self._claim_job_id(path)
                raise AppError(
                    409,
                    DETECTION_JOB_RUNNING,
                    "该套件已有排队或运行中的检测任务，请等待完成",
                    details={
                        "job_id": holder,
                        "status": self._claim_holder_status(holder),
                    },
                ) from None
            try:
                with handle:
                    handle.write(payload)
            except OSError:
                # 写不进去就别占坑，让后续请求还能正常提交。
                path.unlink(missing_ok=True)
                raise
            return

    def _release_detection_claim(self, kit_id: str, job_id: str) -> None:
        """只删除属于本任务的标记，避免误删别人的锁。"""

        path = self._claim_path(kit_id)
        if self._claim_job_id(path) != job_id:
            return
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.exception(
                "释放检测互斥标记失败 kit_id=%s path=%s", kit_id, path
            )

    def _claim_job_id(self, path: Path) -> str | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        value = data.get("job_id") if isinstance(data, dict) else None
        return str(value) if value else None

    def _claim_holder_status(self, holder: str | None) -> str | None:
        if not holder:
            return None
        try:
            job = self.store.get(holder)
        except Exception:
            return None
        return job.get("status") if job is not None else None

    def _claim_is_stale(self, path: Path) -> bool:
        holder = self._claim_job_id(path)
        status = self._claim_holder_status(holder)
        if status is not None:
            return status not in _ACTIVE_STATUSES
        # 没有可核对的任务（内容损坏或写入与落盘之间）：按文件年龄判断。
        try:
            age = time.time() - path.stat().st_mtime
        except OSError:
            return True
        return age > _CLAIM_GRACE_SECONDS

    def get_job(self, job_id: str) -> dict[str, Any]:
        canonical = self._canonical_id(job_id)
        job = self.store.get(canonical)
        if job is None:
            raise AppError(404, JOB_NOT_FOUND, "未找到该任务")
        return self._view(job)

    def list_jobs(
        self,
        *,
        limit: int,
        offset: int,
        kit_id: str | None = None,
        job_type: str | None = None,
        status: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        jobs = self.store.list_jobs()
        if kit_id:
            try:
                canonical_kit = str(UUID(kit_id))
            except (ValueError, TypeError) as exc:
                raise AppError(
                    422, VALIDATION_ERROR, "kit_id 必须是 UUID"
                ) from exc
            jobs = [job for job in jobs if job.get("kit_id") == canonical_kit]
        if job_type:
            jobs = [job for job in jobs if job.get("type") == job_type]
        if status:
            jobs = [job for job in jobs if job.get("status") == status]
        # 新建的任务排前面，同一时间戳时用 id 兜底保证顺序稳定。
        jobs.sort(
            key=lambda job: (job.get("created_at", ""), job.get("id", "")),
            reverse=True,
        )
        total = len(jobs)
        return jobs[offset : offset + limit], total

    def summary_view(self, job: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": job["id"],
            "type": job.get("type", ""),
            "status": job.get("status", "failed"),
            "progress": float(job.get("progress", 0.0)),
            "stage": job.get("stage", ""),
            "message": job.get("message", ""),
            "kit_id": job.get("kit_id", ""),
            "created_at": job.get("created_at", ""),
            "updated_at": job.get("updated_at", ""),
            "error": _error_summary(job.get("error")),
        }

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        """取消任务并删除任务记录。

        排队中：直接删除任务与 run 目录，返回 ``deleted=True``。
        运行中：只置取消标记（线程无法强杀），任务在下一个阶段检查点自行
        收尾删除，返回 ``deleted=False``。已结束的任务仍然返回 409。
        """

        canonical = self._canonical_id(job_id)
        with self._lock:
            job = self.store.get(canonical)
            if job is None:
                raise AppError(404, JOB_NOT_FOUND, "未找到该任务")
            status = job.get("status")
            if status in _TERMINAL_STATUSES:
                raise AppError(409, JOB_NOT_CANCELLABLE, "任务已结束，无法取消")
            if status == "running":
                self._cancel_events.setdefault(
                    canonical, threading.Event()
                ).set()
                logger.info(
                    "请求取消运行中任务 job_id=%s type=%s",
                    canonical,
                    job.get("type"),
                )
                return {
                    "job_id": canonical,
                    "cancelled": True,
                    "deleted": False,
                }

            self.store.delete(canonical)
        # 排队任务的取消标记可一并清掉，避免 worker 稍后误读。
        self._cancel_events.pop(canonical, None)
        if job.get("type") == "detection" and job.get("kit_id"):
            self._release_detection_claim(str(job["kit_id"]), canonical)
        self._purge_job_artifacts(job)
        logger.info(
            "取消排队任务并删除 job_id=%s type=%s", canonical, job.get("type")
        )
        return {"job_id": canonical, "cancelled": True, "deleted": True}

    def assert_kit_idle(
        self, kit_id: str, *, ignore_job_id: str | None = None
    ) -> None:
        """套件忙碌检查：有排队或运行中的任务就不允许改。

        ``ignore_job_id`` 给标准图自动链用：链在板面处理任务还没置终态时
        就往下走，不能把它自己算成"别人家的任务"。
        """

        try:
            canonical_kit = str(UUID(kit_id))
        except (ValueError, TypeError):
            # 非法 kit_id 交给 kit_service 报 kit_not_found，避免抢错误语义。
            return
        ignore = str(ignore_job_id) if ignore_job_id else None
        active = [
            {
                "job_id": job.get("id"),
                "type": job.get("type"),
                "status": job.get("status"),
            }
            for job in self.store.list_jobs()
            if job.get("kit_id") == canonical_kit
            and job.get("status") in _ACTIVE_STATUSES
            and job.get("id") != ignore
        ]
        if not active:
            return
        raise AppError(
            409,
            KIT_HAS_RUNNING_JOBS,
            "套件存在排队或运行中的任务，请等待完成或取消后再删除",
            details={"count": len(active), "jobs": active[:5]},
        )

    def get_stitching_job(self, job_id: str) -> dict[str, Any]:
        job = self.get_job(job_id)
        if job.get("type") != "stitching":
            raise AppError(404, JOB_NOT_FOUND, "未找到该拼接任务")
        return job

    def get_processing_job(self, job_id: str) -> dict[str, Any]:
        job = self.get_job(job_id)
        if job.get("type") != "processing":
            raise AppError(404, JOB_NOT_FOUND, "未找到该板面处理任务")
        return job

    def get_detection_job(self, job_id: str) -> dict[str, Any]:
        job = self.get_job(job_id)
        if job.get("type") != "detection":
            raise AppError(404, JOB_NOT_FOUND, "未找到该检测任务")
        return job

    def get_detection_report(self, job_id: str) -> dict[str, Any]:
        job = self.get_detection_job(job_id)
        if job.get("status") != "succeeded":
            raise AppError(
                409, REPORT_NOT_FOUND, "检测任务尚未成功完成，暂无报告"
            )
        report_file_id = (job.get("result") or {}).get("report_file_id")
        if not report_file_id:
            raise AppError(404, REPORT_NOT_FOUND, "该检测任务没有报告")
        _, path = self.image_service.resolve_file(str(report_file_id))
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.exception("读取检测报告失败 job_id=%s", job_id)
            raise AppError(500, INTERNAL_ERROR, "检测报告读取失败") from exc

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

    def freeze_standard_template(
        self,
        kit_id: str,
        preparation_id: str,
        *,
        ignore_job_id: str | None = None,
    ) -> dict[str, Any]:
        kit = self.kit_service.get(kit_id)
        self.kit_service.assert_editable(kit, action="冻结标准模板")
        self.assert_kit_idle(kit["id"], ignore_job_id=ignore_job_id)
        template = self.template_service.freeze(kit_id, preparation_id)
        source_image_id = template.get("source_image_id")
        image = (
            self.image_service.get_image_asset(kit["id"], str(source_image_id))
            if source_image_id
            else None
        )
        warnings = []
        if image is None:
            warnings.append(
                {
                    "code": "standard_source_image_missing",
                    "message": "标准模板已保存，但来源图片不在套件图片列表中",
                }
            )
        return {"template": template, "image": image, "warnings": warnings}

    def delete_kit_jobs(self, kit_id: str) -> int:
        """套件删除后删除其任务文件；失败只记日志，不影响删除结果。"""

        try:
            removed = self.store.delete_by_kit(kit_id)
        except Exception:
            logger.exception("删除套件任务失败 kit_id=%s", kit_id)
            return 0
        if removed:
            logger.info("删除套件任务 kit_id=%s count=%s", kit_id, removed)
        return removed

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _begin_run(
        self, job_id: str, *, progress: float, stage: str, message: str
    ) -> dict[str, Any] | None:
        """把排队任务切到 running；已被取消则返回 None，调用方直接退出。

        检查和切换在同一把锁里完成，避免取消与开跑交错时把 cancelled 覆盖回 running。
        """

        with self._lock:
            job = self.store.get(job_id)
            if job is None:
                # 排队期间被取消删除的任务会走到这里，属于正常路径。
                logger.info("任务已删除，跳过执行 job_id=%s", job_id)
                return None
            if job.get("status") == "cancelled":
                logger.info("任务已取消，跳过执行 job_id=%s", job_id)
                return None
            self._update(
                job_id,
                status="running",
                progress=progress,
                stage=stage,
                message=message,
            )
            return self.store.get(job_id)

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
        except PipelineError as exc:
            self._fail(job_id, exc.code, exc.message, exc.details)
        except AppError as exc:
            self._fail(job_id, exc.code, exc.message, exc.details)
        except Exception:
            logger.exception("拼接任务异常 job_id=%s", job_id)
            self._fail(job_id, INTERNAL_ERROR, "拼接任务异常，请查看服务日志")

    def _run_processing(self, job_id: str) -> None:
        job = self._begin_run(
            job_id, progress=0.05, stage="loading", message="加载输入图片"
        )
        if job is None:
            return
        try:
            source = ProcessingSource(
                capture_ids=tuple(job["payload"].get("capture_ids") or []),
                image_id=job["payload"].get("image_id"),
            )
            outcome = self.pipeline.run_standard(
                job["kit_id"],
                source,
                run=_job_run(job),
                progress=self._progress_callback(job_id),
            )
            preparation = outcome.preparation
            stitching = outcome.stitched
            stitching_quality = (
                dict(stitching.quality) if stitching is not None else None
            )
            if stitching_quality is not None:
                stitching_quality["warnings"] = with_stage(
                    list(stitching_quality.get("warnings") or []), "stitching"
                )
                apply_review_required(
                    stitching_quality,
                    self.settings.review_warning_codes,
                    chain_drift_px=self.settings.chain_drift_review_px,
                )
            quality = {
                "passed": True,
                "warnings": with_stage(
                    list(preparation.warnings), "preparation"
                ),
                "board": preparation.board.get("quality"),
                "stitching": stitching_quality,
            }
            quality["review_required"] = needs_review(
                quality,
                self.settings.review_warning_codes,
                chain_drift_px=self.settings.chain_drift_review_px,
            ) or bool(
                stitching_quality and stitching_quality["review_required"]
            )
            result = {
                "preparation_id": preparation.id,
                "source_image_id": outcome.source_image_id,
                "source_image_url": outcome.source_image.get("relative_url"),
                "rectified_image_id": preparation.rectified_image_id,
                "rectified_image_url": preparation.rectified_image_url,
                "stitched_image_id": (
                    stitching.image_id if stitching is not None else None
                ),
                "stitched_image_url": (
                    stitching.relative_url if stitching is not None else None
                ),
                "diagnostic_image_url": (
                    stitching.diagnostic_url if stitching is not None else None
                ),
                "stitching_quality_report_url": (
                    stitching.quality_report_url if stitching is not None else None
                ),
                "width": preparation.record.get("width"),
                "height": preparation.record.get("height"),
                "board": preparation.board,
                "quality": quality,
            }
            message = "板面处理完成，可确认标准模板"
            # 标准图自动链在置终态之前跑完：前端轮询到 succeeded 时
            # result.auto_setup 一定已经写好，不用再多等一轮。
            if job.get("auto_setup"):
                result["auto_setup"] = self._continue_standard_setup(
                    job["kit_id"], preparation.id, job_id
                )
                if result["auto_setup"].get("annotation_job_id"):
                    message = "标准图已矫正并冻结模板，自动标注已开始"
            self._update(
                job_id,
                status="succeeded",
                progress=1.0,
                stage="completed",
                message=message,
                result=result,
                error=None,
            )
        except PipelineError as exc:
            self._fail(job_id, exc.code, exc.message, exc.details)
        except AppError as exc:
            self._fail(job_id, exc.code, exc.message, exc.details)
        except Exception:
            logger.exception("板面处理任务异常 job_id=%s", job_id)
            self._fail(job_id, PROCESSING_FAILED, "板面处理任务异常，请查看服务日志")

    def _continue_standard_setup(
        self, kit_id: str, preparation_id: str, job_id: str
    ) -> dict[str, Any]:
        """自动链后两步：冻结标准模板 → 按模板矫正图跑自动标注。

        调用时板面处理任务还没置 succeeded，``job_id`` 要传下去让忙碌检查
        放自己一马。这里的失败只回报在 ``error`` 上，不抛给调用方：
        板面处理已经成功，不能因为模板没冻结上就把那次矫正结果一起作废。
        """

        setup: dict[str, Any] = {
            "template_id": None,
            "template_version": None,
            "annotation_job_id": None,
            "annotation_deduplicated": False,
            "error": None,
        }
        try:
            frozen = self.freeze_standard_template(
                kit_id, preparation_id, ignore_job_id=job_id
            )
        except AppError as exc:
            logger.warning(
                "标准图自动冻结模板失败 kit_id=%s code=%s", kit_id, exc.code
            )
            setup["error"] = {"code": exc.code, "message": exc.message}
            return setup
        except Exception:
            logger.exception("标准图自动冻结模板异常 kit_id=%s", kit_id)
            setup["error"] = {
                "code": INTERNAL_ERROR,
                "message": "自动冻结标准模板时发生异常",
            }
            return setup

        template = frozen.get("template") or {}
        setup["template_id"] = template.get("id")
        setup["template_version"] = template.get("version")
        try:
            created = self.create_auto_annotation_job(kit_id)
        except AppError as exc:
            logger.warning(
                "标准图自动标注失败 kit_id=%s code=%s", kit_id, exc.code
            )
            setup["error"] = {"code": exc.code, "message": exc.message}
            return setup
        except Exception:
            logger.exception("标准图自动标注异常 kit_id=%s", kit_id)
            setup["error"] = {
                "code": INTERNAL_ERROR,
                "message": "自动标注时发生异常",
            }
            return setup

        setup["annotation_job_id"] = created.get("job_id")
        setup["annotation_deduplicated"] = bool(created.get("deduplicated"))
        logger.info(
            "标准图自动链完成 kit_id=%s template_id=%s annotation_job_id=%s",
            kit_id,
            setup["template_id"],
            setup["annotation_job_id"],
        )
        return setup

    def _run_detection(self, job_id: str) -> None:
        job = self._begin_run(
            job_id, progress=0.05, stage="loading", message="准备检测输入"
        )
        if job is None:
            return
        try:
            # 执行期间独占该套件：待测池批量检测会排多个任务，逐个抢锁、
            # 做完即释放，模板缓存不会被两张板同时使用。
            self._acquire_detection_claim(str(job["kit_id"]), job_id)
            payload = job["payload"]
            source = ProcessingSource(
                capture_ids=tuple(payload.get("capture_ids") or []),
                image_id=payload.get("image_id"),
                preparation_id=payload.get("preparation_id"),
                file_id=payload.get("source_file_id"),
            )
            run = _job_run(job)
            outcome = self.pipeline.run_detection(
                job["kit_id"],
                source,
                run=run,
                progress=self._progress_callback(job_id),
            )
            detection = outcome.detection
            apply_review_required(
                detection.quality,
                self.settings.review_warning_codes,
                chain_drift_px=self.settings.chain_drift_review_px,
            )
            if outcome.stitched is not None:
                stitching_quality = dict(outcome.stitched.quality)
                stitching_quality["warnings"] = with_stage(
                    list(stitching_quality.get("warnings") or []), "stitching"
                )
                apply_review_required(
                    stitching_quality,
                    self.settings.review_warning_codes,
                    chain_drift_px=self.settings.chain_drift_review_px,
                )
                detection.quality["stitching"] = stitching_quality
                detection.quality["review_required"] = (
                    detection.quality["review_required"]
                    or stitching_quality["review_required"]
                )
            self._update(
                job_id,
                progress=0.95,
                stage="saving",
                message="保存对齐结果",
            )
            aligned = self.artifact_service.write_jpeg(
                job["kit_id"],
                detection.aligned_image,
                filename_prefix="detection_aligned",
                quality=_ALIGNED_JPEG_QUALITY,
                subdir="images",
                directory=_run_category(run, "processed"),
            )
            try:
                overlay = self.artifact_service.write_jpeg(
                    job["kit_id"],
                    detection.overlay_image,
                    filename_prefix="detection_overlay",
                    quality=_DIAGNOSTIC_JPEG_QUALITY,
                    subdir="images",
                    directory=_run_category(run, "processed"),
                )
            except ArtifactWriteError:
                logger.exception("保存叠加图失败 job_id=%s", job_id)
                overlay = None

            artifacts = DetectionArtifacts(
                aligned_image_id=aligned.file_id,
                aligned_image_url=aligned.relative_url,
                overlay_image_id=overlay.file_id if overlay is not None else None,
                overlay_image_url=overlay.relative_url if overlay is not None else None,
            )
            kit = self.kit_service.get(job["kit_id"])
            try:
                evaluation_outcome = self.evaluation_service.evaluate(
                    kit["id"], outcome.detection
                )
            except Exception:
                # 评估失败不能拖垮检测结果；报告里明确标记 error，不伪造结论。
                logger.exception("元件评估失败 job_id=%s", job_id)
                evaluation_outcome = self.evaluation_service.failure(
                    "元件评估异常，本次未输出逐项结论。"
                )
            self._save_evaluation_evidence(
                job["kit_id"], run, evaluation_outcome
            )
            report = self.report_service.build_detection_report(
                job_id=job_id,
                kit=kit,
                outcome=outcome,
                artifacts=artifacts,
                evaluation=evaluation_outcome.data,
            )
            saved_report = self.report_service.save_detection_report(
                job["kit_id"], job_id, report, run=run
            )

            image_id = (
                outcome.source_image.get("id")
                if isinstance(outcome.source_image, dict)
                else outcome.preparation.source_image_id
            ) or outcome.preparation.id
            result = {
                "image_id": str(image_id),
                "standard_image_id": detection.standard_image_id,
                "template_id": detection.template.template_id,
                "preparation_id": outcome.preparation.id,
                "rectified_image_id": outcome.preparation.rectified_image_id,
                "rectified_image_url": outcome.preparation.rectified_image_url,
                "stitched_image_url": (
                    outcome.stitched.relative_url
                    if outcome.stitched is not None
                    else None
                ),
                "stitching_quality_report_url": (
                    outcome.stitched.quality_report_url
                    if outcome.stitched is not None
                    else None
                ),
                "aligned_image_id": aligned.file_id,
                "aligned_image_url": aligned.relative_url,
                "overlay_image_url": artifacts.overlay_image_url,
                "report_file_id": saved_report.file_id,
                "report_url": saved_report.relative_url,
                "width": int(detection.aligned_image.shape[1]),
                "height": int(detection.aligned_image.shape[0]),
                "reference_cache_hit": detection.reference_cache_hit,
                "evaluation": report["evaluation"],
                "quality": detection.quality,
            }
            self._raise_if_cancelled(job_id)
            # 先落记录再改任务状态：成功的检测必须留得下一条记录，即使随后
            # 任务落盘失败也不会出现"检测完成但查不到记录"。
            self._record_detection_success(job, result, report)
            # 检测已经成功落到记录里，池里那张备份才删得掉；失败时保留，
            # 用户可以原样重新提交。
            self._release_inbox_source(job, str(image_id))
            self._update(
                job_id,
                status="succeeded",
                progress=1.0,
                stage="completed",
                message=_detection_message(report["evaluation"]),
                result=result,
                error=None,
            )
            logger.info(
                "检测任务完成 job_id=%s image_id=%s template=%s size=%sx%s cache_hit=%s",
                job_id,
                image_id,
                detection.template.template_id,
                detection.aligned_image.shape[1],
                detection.aligned_image.shape[0],
                detection.reference_cache_hit,
            )
        except _JobCancelled:
            logger.info("检测任务被取消，删除任务与产物 job_id=%s", job_id)
            self._discard_job(job_id)
        except PipelineError as exc:
            self._fail_detection(job_id, exc.code, exc.message, exc.details)
        except AppError as exc:
            self._fail_detection(job_id, exc.code, exc.message, exc.details)
        except ArtifactWriteError:
            logger.exception("检测结果保存失败 job_id=%s", job_id)
            self._fail_detection(
                job_id,
                DETECTION_FAILED,
                "检测结果保存失败",
                {"reason": "artifact_save_failed"},
            )
        except Exception:
            # 未知原因中断（含服务内异常）按北子的规则直接删除任务，避免留下
            # 半成品记录；排查线索写在服务日志里。
            logger.exception("检测任务异常，删除任务 job_id=%s", job_id)
            self._discard_job(job_id)

    def _save_evaluation_evidence(
        self,
        kit_id: str,
        run: RunWorkspace | None,
        evaluation: EvaluationOutcome,
    ) -> None:
        """保存评估证据图并回填 URL；图保存失败不影响任务成功。"""

        subdir = _run_category(run, "processed")
        if evaluation.overlay is not None:
            try:
                saved = self.artifact_service.write_jpeg(
                    kit_id,
                    evaluation.overlay,
                    filename_prefix="evaluation_overlay",
                    quality=_DIAGNOSTIC_JPEG_QUALITY,
                    subdir="images",
                    directory=subdir,
                )
                evaluation.data["overlay_image_url"] = saved.relative_url
            except ArtifactWriteError:
                logger.exception("保存评估总览图失败 kit_id=%s", kit_id)

        for item in evaluation.data.get("items") or []:
            annotation_id = str(item.get("annotation_id") or "")
            image = evaluation.evidence.get(annotation_id)
            if image is None:
                continue
            try:
                saved = self.artifact_service.write_jpeg(
                    kit_id,
                    image,
                    filename_prefix=f"evaluation_{annotation_id[:8]}",
                    quality=_DIAGNOSTIC_JPEG_QUALITY,
                    subdir="images",
                    directory=subdir,
                )
                item["evidence_image_url"] = saved.relative_url
            except ArtifactWriteError:
                logger.exception(
                    "保存评估证据图失败 kit_id=%s annotation_id=%s",
                    kit_id,
                    annotation_id,
                )

    def _run_auto_annotation(self, job_id: str) -> None:
        job = self._begin_run(
            job_id, progress=0.2, stage="detecting", message="检测元器件"
        )
        if job is None:
            return
        try:
            result = self.annotation_service.auto_annotate(
                job["kit_id"],
                image_id=job["payload"].get("image_id"),
                use_bom=bool(job["payload"].get("use_bom")),
                replace_existing_candidates=bool(
                    job["payload"].get("replace_existing_candidates")
                ),
            )
            self._update(
                job_id,
                status="succeeded",
                progress=1.0,
                stage="completed",
                message=f"自动标注完成，新增 {result['created']} 个候选框",
                result=result,
                error=None,
            )
            logger.info(
                "自动标注任务完成 job_id=%s kit_id=%s created=%s replaced=%s",
                job_id,
                job["kit_id"],
                result["created"],
                result["replaced"],
            )
        except AppError as exc:
            self._fail(job_id, exc.code, exc.message, exc.details)
        except Exception:
            logger.exception("自动标注任务异常 job_id=%s", job_id)
            self._fail(job_id, INFERENCE_FAILED, "自动标注任务异常，请查看服务日志")

    def _progress_callback(
        self, job_id: str
    ) -> Callable[[float, str, str], None]:
        def report(value: float, stage: str, message: str) -> None:
            self._raise_if_cancelled(job_id)
            self._update(
                job_id,
                status="running",
                progress=max(0.0, min(1.0, value)),
                stage=stage,
                message=message,
            )

        return report

    def _raise_if_cancelled(self, job_id: str) -> None:
        event = self._cancel_events.get(job_id)
        if event is not None and event.is_set():
            raise _JobCancelled()

    def _discard_job(self, job_id: str) -> None:
        """删除任务记录及其 run 目录产物；未知原因中断与用户取消都走这里。"""

        with self._lock:
            self._cancel_events.pop(job_id, None)
            job = self.store.get(job_id)
            if job is None:
                return
            try:
                self._purge_job_artifacts(job)
                self.store.delete(job_id)
            finally:
                if job.get("type") == "detection" and job.get("kit_id"):
                    self._release_detection_claim(str(job["kit_id"]), job_id)
        logger.info(
            "删除任务及产物 job_id=%s type=%s", job_id, job.get("type")
        )

    def _purge_job_artifacts(self, job: dict[str, Any]) -> None:
        """清掉一次任务产生的文件登记、板面处理记录和 run 目录。

        失败只记日志：任务记录已经不可用，清理不完整也不应阻挡取消操作。
        """

        kit_id = job.get("kit_id")
        run_dir = job.get("run_dir")
        if not kit_id or not run_dir:
            return
        prefix = f"{run_dir}/"
        try:
            removed_ids = set(self.registry.remove_under(prefix))
        except Exception:
            logger.exception("清理任务文件登记失败 job_id=%s", job.get("id"))
            removed_ids = set()
        if removed_ids:
            try:
                records = self.kit_store.list_preparations(kit_id)
                kept = [
                    record
                    for record in records
                    if record.get("rectified_image_id") not in removed_ids
                ]
                if len(kept) != len(records):
                    self.kit_store.save_preparations(kit_id, kept)
            except Exception:
                logger.exception(
                    "清理任务板面处理记录失败 job_id=%s", job.get("id")
                )
        target = self.settings.data_dir / str(run_dir)
        try:
            shutil.rmtree(target, ignore_errors=True)
        except Exception:
            logger.exception("删除任务目录失败 job_id=%s path=%s", job.get("id"), target)

    def _update(self, job_id: str, **changes: Any) -> None:
        with self._lock:
            job = self.store.get(job_id)
            if job is None:
                logger.error("更新任务时未找到 job_id=%s", job_id)
                return
            job.update(changes)
            job["updated_at"] = now_iso()
            # 终态先落 run.json 再发布任务状态：外部看到 succeeded/failed 时，
            # 磁盘上的任务摘要一定已是同一状态，不会读到滞后的 queued/running。
            if changes.get("status") in _TERMINAL_STATUSES:
                self._write_run_manifest(job_id, job=job)
            self.store.save(job)
            # 检测任务结束即释放套件检测权，后续检测才能提交。
            if (
                changes.get("status") in _TERMINAL_STATUSES
                and job.get("type") == "detection"
                and job.get("kit_id")
            ):
                self._release_detection_claim(str(job["kit_id"]), job_id)

    def _fail(
        self,
        job_id: str,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        logger.info("任务失败 job_id=%s code=%s message=%s", job_id, code, message)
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

    def _record_detection_success(
        self,
        job: dict[str, Any],
        result: dict[str, Any],
        report: dict[str, Any],
    ) -> None:
        """写检测记录；记录失败只记日志，不影响检测任务本身。"""

        try:
            self.detection_record_service.record_success(
                job=job, result=result, report=report
            )
        except Exception:
            logger.exception("写入检测记录失败 job_id=%s", job.get("id"))

    def _release_inbox_source(self, job: dict[str, Any], image_id: str) -> None:
        """检测成功后删掉待测池里的原图；失败只记日志，不影响任务结果。

        池图在检测开始前就已经复制进记录目录，删池图不会让记录失效。
        """

        inbox_file_id = (job.get("payload") or {}).get("inbox_file_id")
        if not inbox_file_id:
            return
        try:
            self.inbox_service.delete(str(inbox_file_id))
        except Exception:
            logger.exception(
                "检测成功后删除待测池图片失败 job_id=%s record_id=%s image_id=%s",
                job.get("id"),
                job.get("record_id"),
                image_id,
            )
            return
        logger.info(
            "检测成功，已删除待测池原图 job_id=%s inbox_file_id=%s",
            job.get("id"),
            inbox_file_id,
        )

    def _fail_detection(
        self,
        job_id: str,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        """业务失败也要留一条检测记录；取消与未知中断走删除路径，不记录。"""

        try:
            job = self.store.get(job_id)
            if job is not None:
                self.detection_record_service.record_failure(
                    job=job,
                    error={
                        "code": code,
                        "message": message,
                        "details": details or {},
                    },
                )
        except Exception:
            logger.exception("写入检测失败记录失败 job_id=%s", job_id)
        self._fail(job_id, code, message, details)

    def _write_run_manifest(
        self, job_id: str, *, job: dict[str, Any] | None = None
    ) -> None:
        """把任务摘要写到 run 目录的 ``run.json``；失败只记录日志。

        ``job`` 用于传入尚未写入 store 的最新状态（终态更新时先写盘）。
        """

        job = job if job is not None else self.store.get(job_id)
        if job is None:
            return
        run = _job_run(job)
        if run is None:
            return
        self.artifact_service.write_run_manifest(
            str(job["kit_id"]),
            run,
            {
                "job_id": job["id"],
                "type": job.get("type"),
                "status": job.get("status"),
                "stage": job.get("stage"),
                "message": job.get("message"),
                "kit_id": job.get("kit_id"),
                "created_at": job.get("created_at"),
                "updated_at": job.get("updated_at"),
                "payload": job.get("payload"),
                "result": job.get("result"),
                "error": job.get("error"),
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

    @staticmethod
    def _require_uuid(value: str, field: str) -> str:
        try:
            return str(UUID(value))
        except (ValueError, TypeError, AttributeError) as exc:
            raise AppError(
                422, VALIDATION_ERROR, f"{field} 必须是 UUID"
            ) from exc

    def _reconcile_interrupted_jobs(self) -> None:
        for job in self.store.list_jobs():
            if job.get("status") not in ("queued", "running"):
                continue
            if job.get("type") == "detection":
                # 重启属于未知原因中断：检测任务按规则直接删除，不留半成品记录。
                try:
                    self._discard_job(job["id"])
                    logger.info(
                        "重启后删除遗留检测任务 job_id=%s status=%s",
                        job.get("id"),
                        job.get("status"),
                    )
                except Exception:
                    logger.exception(
                        "重启后删除遗留检测任务失败 job_id=%s", job.get("id")
                    )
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


def _run_kind(job_type: str) -> RunKind:
    """检测任务写 ``detection/``，其余（拼接、板面处理）都写 ``standard/``。"""

    return "detection" if job_type == "detection" else "standard"


def _job_run(job: dict[str, Any]) -> RunWorkspace | None:
    run_dir = job.get("run_dir")
    return RunWorkspace(str(run_dir)) if run_dir else None


def _run_category(run: RunWorkspace | None, name: str) -> str | None:
    """任务工作区里按类别归档的目录（相对 data）；没有工作区时用默认 subdir。"""

    return run.category(name) if run is not None else None


def _error_summary(error: Any) -> dict[str, Any] | None:
    """列表项只保留 code/message：失败任务的 details 可能带完整质量指标。"""

    if not isinstance(error, dict):
        return None
    return {"code": error.get("code"), "message": error.get("message")}


def _payload_fingerprint(payload: dict[str, Any]) -> str:
    """payload 的稳定指纹：键排序，数组保持原顺序（采集帧顺序有意义）。"""

    return json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)


def _create_action(created: dict[str, Any], label: str) -> str:
    return f"复用进行中的{label}" if created.get("deduplicated") else f"创建{label}"


def _detection_message(evaluation: dict[str, Any]) -> str:
    """成功消息如实反映本次是否输出了元件结论。"""

    if evaluation.get("status") == "available":
        total = int((evaluation.get("summary") or {}).get("total", 0))
        return f"检测完成；已按 {total} 个已确认标注输出逐框结论，未计算总分。"
    return "检测完成；本次未输出元件结论。"
