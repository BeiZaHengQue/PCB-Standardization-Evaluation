from __future__ import annotations

import json
import logging
import threading
from typing import Any
from uuid import UUID, uuid4

from backend.core.errors import (
    DETECTION_RECORD_NOT_FOUND,
    VALIDATION_ERROR,
    AppError,
)
from backend.services.image_service import ImageService
from backend.storage.kit_store import KitStore
from backend.utils.time import now_iso

logger = logging.getLogger(__name__)


class DetectionRecordService:
    """套件检测记录：一次检测一条记录，详情按需回读报告快照。

    ``detection_records.json`` 只存摘要（评估计数、报告链接、错误），完整
    报告仍留在 run 目录，由 ``report_file_id`` 回读，避免列表接口被大 JSON
    撑大。记录独立于任务记录：任务被删除时，已产出的检测记录仍然保留。
    """

    def __init__(self, kit_store: KitStore, image_service: ImageService) -> None:
        self.kit_store = kit_store
        self.image_service = image_service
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
            "id": str(uuid4()),
            "kit_id": str(job["kit_id"]),
            "job_id": str(job["id"]),
            "status": "succeeded",
            "created_at": job.get("created_at") or finished_at,
            "finished_at": finished_at,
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
            "error": None,
        }
        return self._upsert(str(job["kit_id"]), record)

    def record_failure(
        self, *, job: dict[str, Any], error: dict[str, Any]
    ) -> dict[str, Any]:
        """业务失败也记一条；取消与未知中断不写记录（任务会被删除）。"""

        finished_at = now_iso()
        record = {
            "id": str(uuid4()),
            "kit_id": str(job["kit_id"]),
            "job_id": str(job["id"]),
            "status": "failed",
            "created_at": job.get("created_at") or finished_at,
            "finished_at": finished_at,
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

    def delete_record(self, kit_id: str, record_id: str) -> dict[str, Any]:
        """删除一条记录；只删记录条目，报告与图片仍归任务 run 目录管理。"""

        kit = self.kit_store.require(kit_id)
        canonical = self._canonical_record_id(record_id)
        with self._lock:
            records = self.kit_store.list_detection_records(kit["id"])
            kept = [
                record
                for record in records
                if record.get("id") != canonical
            ]
            if len(kept) == len(records):
                raise AppError(
                    404, DETECTION_RECORD_NOT_FOUND, "未找到该检测记录"
                )
            self.kit_store.save_detection_records(kit["id"], kept)
        logger.info("删除检测记录 kit_id=%s record_id=%s", kit["id"], canonical)
        return {"deleted": True, "record_id": canonical}

    def delete_records(
        self, kit_id: str, record_ids: list[str]
    ) -> dict[str, Any]:
        """批量删除；不存在的 id 不报错，放在 ``missing`` 里由前端提示。"""

        kit = self.kit_store.require(kit_id)
        targets = {
            self._canonical_record_id(record_id) for record_id in record_ids
        }
        with self._lock:
            records = self.kit_store.list_detection_records(kit["id"])
            removed = {
                str(record.get("id"))
                for record in records
                if record.get("id") in targets
            }
            if removed:
                self.kit_store.save_detection_records(
                    kit["id"],
                    [
                        record
                        for record in records
                        if record.get("id") not in removed
                    ],
                )
        missing = sorted(targets - removed)
        logger.info(
            "批量删除检测记录 kit_id=%s deleted=%s missing=%s",
            kit["id"],
            len(removed),
            len(missing),
        )
        return {"deleted": len(removed), "missing": missing}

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


def _source_summary(
    payload: dict[str, Any], image_id: str | None
) -> dict[str, Any]:
    captures = list(payload.get("capture_ids") or [])
    if captures:
        kind = "captures"
    elif payload.get("preparation_id"):
        kind = "preparation"
    else:
        kind = "image"
    return {
        "kind": kind,
        "image_id": image_id or payload.get("image_id"),
        "preparation_id": payload.get("preparation_id"),
        "capture_count": len(captures),
    }
