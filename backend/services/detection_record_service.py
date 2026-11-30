from __future__ import annotations

import json
import logging
import shutil
import threading
from typing import Any
from uuid import UUID, uuid4

from backend.config.settings import Settings
from backend.core.errors import (
    DETECTION_RECORD_NOT_FOUND,
    DETECTION_RECORD_RESTORE_CONFLICT,
    TRASH_RECORD_NOT_FOUND,
    VALIDATION_ERROR,
    AppError,
    StorageError,
)
from backend.services.image_service import ImageService
from backend.storage.file_registry import FileRegistry
from backend.storage.job_store import JobStore
from backend.storage.kit_store import KitStore
from backend.storage.trash_store import TrashStore
from backend.utils.time import now_iso
from backend.vision.scoring import ScoringOptions, score_evaluation

logger = logging.getLogger(__name__)

# 人工审核缺陷类型 → 扣分系数（与 scoring 的严重度口径一致）。
_REVIEW_DEFECT_FACTORS = {
    "missing": 1.0,
    "wrong": 1.0,
    "reversed": 0.8,
    "shifted_obvious": 0.5,
    "shifted_slight": 0.3,
}
# 人工缺陷类型 → 报告状态。
_REVIEW_STATUS = {
    "missing": "missing",
    "wrong": "wrong",
    "reversed": "reversed",
    "shifted_obvious": "shifted",
    "shifted_slight": "shifted",
}


class DetectionRecordService:
    """套件检测记录：一次检测一条记录，详情按需回读报告快照。

    ``detection_records.json`` 只存摘要（评估计数、报告链接、错误），完整
    报告仍留在 run 目录，由 ``report_file_id`` 回读，避免列表接口被大 JSON
    撑大。删除记录时连同任务与产物移入回收站，保留期内可还原。
    """

    def __init__(
        self,
        kit_store: KitStore,
        image_service: ImageService,
        *,
        job_store: JobStore,
        trash_store: TrashStore,
        registry: FileRegistry,
        settings: Settings,
        scoring_options: ScoringOptions | None = None,
    ) -> None:
        self.kit_store = kit_store
        self.image_service = image_service
        self.job_store = job_store
        self.trash_store = trash_store
        self.registry = registry
        self.settings = settings
        # 审核重算沿用自动评分的扣分系数/阈值，避免两套口径。
        self.scoring_options = scoring_options or ScoringOptions()
        # 同一套件的检测任务互斥，但记录写入可能落在互斥释放之后；
        # 读改写用进程内锁串行化，避免并发覆盖整个 JSON。
        self._lock = threading.RLock()

    def record_success(
        self,
        *,
        job: dict[str, Any],
        result: dict[str, Any],
        report: dict[str, Any],
    ) -> dict[str, Any]:
        evaluation = report.get("evaluation") or {}
        finished_at = now_iso()
        record = {
            # 记录 id 在任务创建时就定好，等于记录目录名。
            "id": str(job.get("record_id") or uuid4()),
            "kit_id": str(job["kit_id"]),
            "job_id": str(job["id"]),
            "status": "succeeded",
            "created_at": job.get("created_at") or finished_at,
            "finished_at": finished_at,
            "storage_dir": job.get("run_dir"),
            "source": _source_summary(
                job.get("payload") or {}, result.get("image_id")
            ),
            "template_id": result.get("template_id"),
            "aligned_image_url": result.get("aligned_image_url"),
            "overlay_image_url": result.get("overlay_image_url"),
            "report_file_id": result.get("report_file_id"),
            "report_url": result.get("report_url"),
            "evaluation": {
                "status": evaluation.get("status"),
                "reason": evaluation.get("reason"),
                "message": evaluation.get("message"),
                "summary": evaluation.get("summary") or {},
            },
            "warnings_count": len(report.get("warnings") or []),
            "review_required": bool(report.get("review_required")),
            "review": {
                "status": _initial_review_status(evaluation),
                "items": {},
                "completed_at": None,
                "score": None,
            },
            "error": None,
        }
        return self._upsert(str(job["kit_id"]), record)

    def record_failure(
        self, *, job: dict[str, Any], error: dict[str, Any]
    ) -> dict[str, Any]:
        """业务失败也记一条；取消与未知中断不写记录（任务会被删除）。"""

        finished_at = now_iso()
        record = {
            "id": str(job.get("record_id") or uuid4()),
            "kit_id": str(job["kit_id"]),
            "job_id": str(job["id"]),
            "status": "failed",
            "created_at": job.get("created_at") or finished_at,
            "finished_at": finished_at,
            "storage_dir": job.get("run_dir"),
            "source": _source_summary(job.get("payload") or {}, None),
            "template_id": None,
            "aligned_image_url": None,
            "overlay_image_url": None,
            "report_file_id": None,
            "report_url": None,
            "evaluation": None,
            "warnings_count": 0,
            "review_required": False,
            "error": {
                "code": error.get("code"),
                "message": error.get("message"),
                "details": error.get("details") or {},
            },
        }
        return self._upsert(str(job["kit_id"]), record)

    def list_records(
        self, kit_id: str, *, limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], int]:
        kit = self.kit_store.require(kit_id)
        records = self.kit_store.list_detection_records(kit["id"])
        # 新记录排前面；同一时间戳时用 id 兜底保证顺序稳定。
        records.sort(
            key=lambda record: (
                record.get("finished_at", ""),
                record.get("id", ""),
            ),
            reverse=True,
        )
        return records[offset : offset + limit], len(records)

    def get_record(self, kit_id: str, record_id: str) -> dict[str, Any]:
        kit = self.kit_store.require(kit_id)
        canonical = self._canonical_record_id(record_id)
        record = next(
            (
                item
                for item in self.kit_store.list_detection_records(kit["id"])
                if item.get("id") == canonical
            ),
            None,
        )
        if record is None:
            raise AppError(404, DETECTION_RECORD_NOT_FOUND, "未找到该检测记录")
        return {"record": record, "report": self._load_report(record)}

    def review_items(
        self, kit_id: str, record_id: str
    ) -> dict[str, Any]:
        """返回一条检测记录的待审核项与当前审核状态。"""

        _kit, record = self._find_record(kit_id, record_id)
        review = record.get("review") or {}
        report = self._load_report(record) or {}
        evaluation = report.get("evaluation") or {}
        # 只有 pending 才返回待审项；环境不可靠/已完成/无待审时返回空，
        # 避免前端在 not_required 状态下误进审核页。
        items = (
            [
                {
                    key: item.get(key)
                    for key in (
                        "annotation_id",
                        "component_name",
                        "reference_designator",
                        "bbox_norm",
                        "bbox_px",
                        "status",
                        "score",
                        "detail_ratio",
                        "offset_px",
                        "wrong_as",
                        "wrong_score",
                        "wrong_gap",
                        "center_delta",
                        "evidence_image_url",
                    )
                }
                for item in evaluation.get("items") or []
                if item.get("status") == "needs_review"
            ]
            if review.get("status") == "pending"
            else []
        )
        return {
            "record": record,
            "review": review,
            "items": items,
        }

    def submit_review(
        self, kit_id: str, record_id: str, decisions: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """提交人工审核结论并重算总分；审核完成不可重审。"""

        kit, record = self._find_record(kit_id, record_id)
        review = record.get("review") or {}
        if review.get("status") == "completed":
            raise AppError(
                409, "review_already_completed", "该记录已完成审核，不能重审"
            )
        if review.get("status") != "pending":
            # 环境不可靠（待审比例过高）或本来就没有待审项。
            raise AppError(
                409, "review_not_required", "该记录没有待审核项"
            )
        report = self._load_report(record)
        if report is None:
            raise AppError(
                404, DETECTION_RECORD_NOT_FOUND, "检测报告缺失，无法审核"
            )
        evaluation = report.get("evaluation") or {}
        items = evaluation.get("items") or []
        pending = {
            str(item.get("annotation_id")): item
            for item in items
            if item.get("status") == "needs_review"
        }
        if not pending:
            raise AppError(409, "review_not_required", "该记录没有待审核项")
        decided = {
            str(decision.get("annotation_id")): decision
            for decision in decisions
        }
        if set(decided) != set(pending):
            raise AppError(
                422,
                VALIDATION_ERROR,
                "审核结论必须覆盖全部待审核项",
                details={
                    "missing": sorted(set(pending) - set(decided)),
                    "unknown": sorted(set(decided) - set(pending)),
                },
            )
        for decision in decided.values():
            result = decision.get("result")
            if result not in ("pass", "defect"):
                raise AppError(422, VALIDATION_ERROR, "result 必须是 pass 或 defect")
            if result == "defect" and decision.get("defect_type") not in (
                _REVIEW_DEFECT_FACTORS
            ):
                raise AppError(
                    422, VALIDATION_ERROR, "defect_type 不在允许的缺陷类型内"
                )

        # 人工结论写回逐项数据，交给评分层统一重算：扣分系数、四维、
        # 缺陷列表、汇总都与自动评分同一套口径。
        for annotation_id, item in pending.items():
            decision = decided[annotation_id]
            item["review_result"] = (
                "pass"
                if decision["result"] == "pass"
                else str(decision["defect_type"])
            )
        new_scoring = score_evaluation(items, self.scoring_options)
        for item, status in zip(
            items, new_scoring.get("item_status") or [], strict=False
        ):
            item["status"] = status
        summary = {"total": len(items)}
        for status_value in (
            "pass",
            "shifted",
            "wrong",
            "missing",
            "reversed",
            "needs_review",
            "unknown",
        ):
            summary[status_value] = sum(
                1 for item in items if item.get("status") == status_value
            )
        evaluation["summary"] = summary
        evaluation["scoring"] = new_scoring
        evaluation["review_required"] = False
        report["evaluation"] = evaluation
        report["review_required"] = False
        score = new_scoring.get("score")
        file_id = record.get("report_file_id")
        if file_id:
            _, path = self.image_service.resolve_file(str(file_id))
            # 原子写：先写临时文件再替换，避免中途失败把报告截断。
            path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = path.with_suffix(path.suffix + ".tmp")
            temp_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            temp_path.replace(path)
        record["review"] = {
            "status": "completed",
            "items": {key: dict(value) for key, value in decided.items()},
            "completed_at": now_iso(),
            "score": score,
        }
        record["review_required"] = False
        record["evaluation"] = {
            **(record.get("evaluation") or {}),
            "summary": summary,
        }
        self._upsert(kit["id"], record)
        logger.info(
            "检测记录审核完成 kit_id=%s record_id=%s score=%s",
            kit["id"],
            record.get("id"),
            score,
        )
        return {"record": record, "review": record["review"]}

    def _find_record(
        self, kit_id: str, record_id: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        kit = self.kit_store.require(kit_id)
        canonical = self._canonical_record_id(record_id)
        record = next(
            (
                item
                for item in self.kit_store.list_detection_records(kit["id"])
                if item.get("id") == canonical
            ),
            None,
        )
        if record is None:
            raise AppError(404, DETECTION_RECORD_NOT_FOUND, "未找到该检测记录")
        return kit, record

    def discard_record(self, kit_id: str, record_id: str) -> bool:
        """物理移除一条记录（不进回收站），返回是否命中。

        用于任务状态落盘失败时的回滚：检测记录先写、任务状态后更新，
        更新失败会走任务丢弃流程并删掉 run 产物；这条记录必须先移除，
        否则会留下指向已删产物的孤儿记录。
        """

        kit = self.kit_store.require(kit_id)
        canonical = self._canonical_record_id(record_id)
        if not canonical:
            return False
        with self._lock:
            records = self.kit_store.list_detection_records(kit["id"])
            kept = [item for item in records if item.get("id") != canonical]
            if len(kept) == len(records):
                return False
            self.kit_store.save_detection_records(kit["id"], kept)
        logger.info(
            "回滚检测记录移除 kit_id=%s record_id=%s", kit["id"], canonical
        )
        return True

    def delete_record(self, kit_id: str, record_id: str) -> dict[str, Any]:
        """删除一条记录：连同任务 JSON 与 run 产物移入回收站，保留期内可还原。"""

        kit = self.kit_store.require(kit_id)
        canonical = self._canonical_record_id(record_id)
        with self._lock:
            records = self.kit_store.list_detection_records(kit["id"])
            record = next(
                (item for item in records if item.get("id") == canonical), None
            )
            if record is None:
                raise AppError(
                    404, DETECTION_RECORD_NOT_FOUND, "未找到该检测记录"
                )
            self._trash_record(kit["id"], record)
            self.kit_store.save_detection_records(
                kit["id"],
                [item for item in records if item.get("id") != canonical],
            )
        self.purge_expired_trash()
        logger.info(
            "检测记录移入回收站 kit_id=%s record_id=%s", kit["id"], canonical
        )
        return {"deleted": True, "record_id": canonical, "trashed": True}

    def delete_records(
        self,
        kit_id: str,
        record_ids: list[str],
        *,
        delete_all: bool = False,
    ) -> dict[str, Any]:
        """批量删除；不存在的 id 不报错，放在 ``missing`` 里由前端提示。"""

        kit = self.kit_store.require(kit_id)
        with self._lock:
            records = self.kit_store.list_detection_records(kit["id"])
            if delete_all:
                targets = {str(item.get("id")) for item in records}
            else:
                targets = {
                    self._canonical_record_id(record_id)
                    for record_id in record_ids
                }
            removed = [
                item for item in records if item.get("id") in targets
            ]
            for record in removed:
                self._trash_record(kit["id"], record)
            kept = [
                item for item in records if item.get("id") not in targets
            ]
            if len(kept) != len(records):
                self.kit_store.save_detection_records(kit["id"], kept)
        missing = sorted(
            targets - {str(item.get("id")) for item in removed}
        )
        self.purge_expired_trash()
        logger.info(
            "批量删除检测记录 kit_id=%s deleted=%s missing=%s",
            kit["id"],
            len(removed),
            len(missing),
        )
        return {
            "deleted": len(removed),
            "missing": missing,
            "trashed": len(removed),
        }

    # ---------------- 回收站 ----------------

    def list_trash(
        self, kit_id: str, *, limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], int]:
        """回收站列表：条目元数据按删除时间倒序，含原记录摘要。"""

        kit = self.kit_store.require(kit_id)
        entries = self.trash_store.list_entries(kit["id"])
        return entries[offset : offset + limit], len(entries)

    def restore_record(self, kit_id: str, record_id: str) -> dict[str, Any]:
        """把回收站条目还原：run 目录、任务 JSON、文件登记、处理记录与记录条目。"""

        kit = self.kit_store.require(kit_id)
        canonical = self._canonical_record_id(record_id)
        if not self.trash_store.has_entry(kit["id"], canonical):
            raise AppError(
                404, TRASH_RECORD_NOT_FOUND, "回收站中没有该记录"
            )
        entry = self.trash_store.read_entry(kit["id"], canonical)
        record = entry["record"]
        run_dir = entry["meta"].get("run_dir")
        with self._lock:
            records = self.kit_store.list_detection_records(kit["id"])
            if any(item.get("id") == canonical for item in records):
                raise AppError(
                    409,
                    DETECTION_RECORD_RESTORE_CONFLICT,
                    "该记录已存在，无需还原",
                )
            # 先移 run 目录：目标冲突会在这里失败，避免后续登记写脏。
            self.trash_store.restore_run(kit["id"], canonical, run_dir)
            for item in entry["files"]:
                self.registry.register(item)
            if entry["job"] is not None:
                self.job_store.restore(entry["job"])
            preparations = self.kit_store.list_preparations(kit["id"])
            known = {
                str(item.get("rectified_image_id"))
                for item in preparations
            }
            merged = preparations + [
                item
                for item in entry["preparations"]
                if str(item.get("rectified_image_id")) not in known
            ]
            if len(merged) != len(preparations):
                self.kit_store.save_preparations(kit["id"], merged)
            records.append(record)
            self.kit_store.save_detection_records(kit["id"], records)
            self.trash_store.remove_entry(kit["id"], canonical)
        logger.info(
            "还原检测记录 kit_id=%s record_id=%s", kit["id"], canonical
        )
        return {"restored": True, "record_id": canonical}

    def purge_record(self, kit_id: str, record_id: str) -> dict[str, Any]:
        """立即彻底删除回收站条目，不等保留期。"""

        kit = self.kit_store.require(kit_id)
        canonical = self._canonical_record_id(record_id)
        if not self.trash_store.remove_entry(kit["id"], canonical):
            raise AppError(
                404, TRASH_RECORD_NOT_FOUND, "回收站中没有该记录"
            )
        logger.info(
            "彻底删除回收站条目 kit_id=%s record_id=%s",
            kit["id"],
            canonical,
        )
        return {"deleted": True, "record_id": canonical}

    def clear_trash(self, kit_id: str) -> dict[str, Any]:
        """清空该套件的回收站，返回删除条目数。"""

        kit = self.kit_store.require(kit_id)
        removed = self.trash_store.clear_kit(kit["id"])
        logger.info(
            "清空检测记录回收站 kit_id=%s count=%s", kit["id"], removed
        )
        return {"deleted": removed}

    def count_records(self, kit_id: str) -> int:
        """套件删除前先数记录：套件目录一删，记录索引就没了。"""

        kit = self.kit_store.require(kit_id)
        return len(self.kit_store.list_detection_records(kit["id"]))

    def delete_kit_storage(self, kit_id: str) -> dict[str, int]:
        """删套件后清理它散落在 ``data/`` 下的记录目录与回收站。

        检测记录目录 ``data/detection_records/{kit}`` 与回收站
        ``data/trash/{kit}`` 都不在套件目录里，删套件时必须显式清掉，
        否则会留下永远不可达的孤儿目录。
        """

        kit_key = self._canonical_kit_id(kit_id)
        records_dir = self.settings.data_dir / "detection_records" / kit_key
        record_dirs = 0
        with self._lock:
            if records_dir.is_dir():
                record_dirs = sum(
                    1 for path in records_dir.iterdir() if path.is_dir()
                )
                shutil.rmtree(records_dir, ignore_errors=True)
            trash_entries = self.trash_store.clear_kit(kit_key)
        logger.info(
            "清理套件检测记录存储 kit_id=%s record_dirs=%s trash_entries=%s",
            kit_key,
            record_dirs,
            trash_entries,
        )
        return {"record_dirs": record_dirs, "trash_entries": trash_entries}

    def purge_expired_trash(self) -> int:
        """清理超过保留期的回收站条目；启动时与每次删除/还原后各跑一次。"""

        try:
            removed = self.trash_store.purge_expired(
                retention_days=self.settings.trash_retention_days
            )
        except Exception:
            logger.exception("清理过期回收站失败")
            return 0
        if removed:
            logger.info(
                "清理过期回收站 %s 条（保留 %s 天）",
                removed,
                self.settings.trash_retention_days,
            )
        return removed

    def _trash_record(self, kit_id: str, record: dict[str, Any]) -> None:
        """把记录、任务与 run 产物移入回收站；失败时回滚已摘除的登记。"""

        record_id = str(record["id"])
        job = None
        run_dir = record.get("storage_dir")
        job_id = record.get("job_id")
        if isinstance(job_id, str):
            job = self.job_store.take(job_id)
            if job is not None:
                # 任务里的路径是权威来源；记录里的只是兜底（任务已被删时）。
                run_dir = job.get("run_dir") or run_dir
        run_dir = run_dir if isinstance(run_dir, str) and run_dir else None
        prefix = f"{run_dir}/" if run_dir else None
        files = self.registry.detach_under(prefix) if prefix else []
        removed_ids = {str(item.get("file_id")) for item in files}
        preparations = self.kit_store.list_preparations(kit_id)
        related = [
            item
            for item in preparations
            if str(item.get("rectified_image_id")) in removed_ids
        ]
        if related:
            self.kit_store.save_preparations(
                kit_id,
                [item for item in preparations if item not in related],
            )
        try:
            self.trash_store.store(
                kit_id=kit_id,
                record_id=record_id,
                record=record,
                job=job,
                files=files,
                preparations=related,
                run_dir=run_dir,
                deleted_at=now_iso(),
            )
        except Exception:
            for item in files:
                self.registry.register(item)
            if related:
                self.kit_store.save_preparations(
                    kit_id,
                    self.kit_store.list_preparations(kit_id) + related,
                )
            if job is not None:
                self.job_store.restore(job)
            raise

    def _upsert(self, kit_id: str, record: dict[str, Any]) -> dict[str, Any]:
        """同一任务重复落记录时更新原记录，保持一次检测一条记录。"""

        with self._lock:
            records = self.kit_store.list_detection_records(kit_id)
            for index, existing in enumerate(records):
                if existing.get("job_id") != record["job_id"]:
                    continue
                record["id"] = existing.get("id") or record["id"]
                records[index] = record
                break
            else:
                records.append(record)
            self.kit_store.save_detection_records(kit_id, records)
        return record

    def _load_report(self, record: dict[str, Any]) -> dict[str, Any] | None:
        file_id = record.get("report_file_id")
        if not file_id:
            return None
        try:
            _, path = self.image_service.resolve_file(str(file_id))
            data = json.loads(path.read_text(encoding="utf-8"))
        except (AppError, OSError, ValueError):
            # 报告文件缺失不阻塞记录查询，前端仍可用记录里的摘要。
            logger.exception(
                "读取检测记录报告失败 record_id=%s", record.get("id")
            )
            return None
        return data if isinstance(data, dict) else None

    @staticmethod
    def _canonical_record_id(record_id: str) -> str:
        try:
            return str(UUID(str(record_id)))
        except (ValueError, AttributeError, TypeError) as exc:
            raise AppError(
                422, VALIDATION_ERROR, "record_id 必须是 UUID"
            ) from exc

    @staticmethod
    def _canonical_kit_id(kit_id: str) -> str:
        try:
            return str(UUID(str(kit_id)))
        except (ValueError, AttributeError, TypeError) as exc:
            raise AppError(
                422, VALIDATION_ERROR, "kit_id 必须是 UUID"
            ) from exc


def _initial_review_status(evaluation: dict[str, Any]) -> str:
    """有待审项进 pending；环境不可靠或没有待审项都不进逐项审核。"""

    scoring = evaluation.get("scoring") or {}
    if scoring.get("environment_unreliable"):
        return "not_required"
    pending = int(scoring.get("pending_review", 0) or 0)
    return "pending" if pending else "not_required"


def _source_summary(
    payload: dict[str, Any], image_id: str | None
) -> dict[str, Any]:
    """本次检测的来源摘要。

    2026-11-14 起拼接已从产品流程摘除，新记录只会是 image / preparation；
    ``kind=captures`` 与 ``capture_count`` 只为读取历史记录保留。
    """

    if payload.get("preparation_id"):
        kind = "preparation"
    else:
        kind = "image"
    return {
        "kind": kind,
        "image_id": image_id or payload.get("image_id"),
        "preparation_id": payload.get("preparation_id"),
        "capture_count": 0,
    }
