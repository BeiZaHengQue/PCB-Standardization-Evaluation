from __future__ import annotations

import logging
import shutil
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from backend.config.settings import Settings
from backend.core.errors import StorageError
from backend.storage.json_store import JsonFile

logger = logging.getLogger(__name__)

RECORD_FILE = "record.json"
JOB_FILE = "job.json"
FILES_FILE = "files.json"
PREPARATIONS_FILE = "preparations.json"
META_FILE = "meta.json"
RUN_DIR = "run"


class TrashStore:
    """检测记录回收站：删除的记录连同任务与产物暂存，到期清理或还原。

    目录形如 ``data/trash/{kit_id}/{record_id}/``，内含记录原文、任务 JSON、
    被摘除的文件登记、元数据与从套件目录移入的 run 目录。不设容量上限，
    只按保留天数清理：启动时与每次删除/还原后各跑一次。
    """

    def __init__(self, settings: Settings) -> None:
        self._root = settings.trash_dir
        self._data_dir = settings.data_dir
        self._lock = threading.RLock()

    def entry_dir(self, kit_id: str, record_id: str) -> Path:
        return self._root / self._canonical(kit_id) / self._canonical(record_id)

    def store(
        self,
        *,
        kit_id: str,
        record_id: str,
        record: dict[str, Any],
        job: dict[str, Any] | None,
        files: list[dict[str, Any]],
        preparations: list[dict[str, Any]],
        run_dir: str | None,
        deleted_at: str,
    ) -> None:
        """把一条记录及其产物写入回收站；失败时尽量回滚已移动的文件。"""

        kit_key = self._canonical(kit_id)
        record_key = self._canonical(record_id)
        entry = self._root / kit_key / record_key
        with self._lock:
            if entry.exists():
                raise StorageError(f"回收站条目已存在: {kit_key}/{record_key}")
            entry.mkdir(parents=True)
            moved_from: Path | None = None
            try:
                if run_dir:
                    source = self._run_source(kit_key, run_dir)
                    if source.is_dir():
                        shutil.move(str(source), str(entry / RUN_DIR))
                        moved_from = source
                JsonFile(entry / RECORD_FILE).write(record)
                if job is not None:
                    JsonFile(entry / JOB_FILE).write(job)
                JsonFile(entry / FILES_FILE).write(files)
                JsonFile(entry / PREPARATIONS_FILE).write(preparations)
                JsonFile(entry / META_FILE).write(
                    {
                        "record_id": record_key,
                        "kit_id": kit_key,
                        "job_id": record.get("job_id"),
                        "run_dir": run_dir,
                        "deleted_at": deleted_at,
                        "status": record.get("status"),
                        "source": record.get("source"),
                        "finished_at": record.get("finished_at"),
                        "evaluation": record.get("evaluation"),
                        "warnings_count": record.get("warnings_count"),
                        "review_required": record.get("review_required"),
                        "error": record.get("error"),
                    }
                )
            except Exception:
                if moved_from is not None and (entry / RUN_DIR).is_dir():
                    try:
                        moved_from.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(entry / RUN_DIR), str(moved_from))
                    except Exception:
                        logger.exception(
                            "回收站回滚：run 目录移回失败 kit_id=%s", kit_key
                        )
                shutil.rmtree(entry, ignore_errors=True)
                raise

    def read_entry(self, kit_id: str, record_id: str) -> dict[str, Any]:
        """读取回收站条目；记录文件缺失视为条目损坏。"""

        entry = self.entry_dir(kit_id, record_id)
        record = JsonFile(entry / RECORD_FILE).read({})
        if not isinstance(record, dict) or not record:
            raise StorageError(f"回收站条目损坏: {entry}")
        meta = JsonFile(entry / META_FILE).read({})
        job = JsonFile(entry / JOB_FILE).read({})
        files = JsonFile(entry / FILES_FILE).read([])
        preparations = JsonFile(entry / PREPARATIONS_FILE).read([])
        return {
            "record": record,
            "meta": meta if isinstance(meta, dict) else {},
            "job": job if isinstance(job, dict) and job else None,
            "files": files if isinstance(files, list) else [],
            "preparations": preparations if isinstance(preparations, list) else [],
        }

    def has_entry(self, kit_id: str, record_id: str) -> bool:
        return (self.entry_dir(kit_id, record_id) / RECORD_FILE).is_file()

    def restore_run(self, kit_id: str, record_id: str, run_dir: str | None) -> None:
        """把暂存的 run 目录移回套件目录；不存在时无动作。"""

        if not run_dir:
            return
        source = self.entry_dir(kit_id, record_id) / RUN_DIR
        if not source.is_dir():
            return
        destination = self._run_source(self._canonical(kit_id), run_dir)
        if destination.exists():
            raise StorageError(f"还原目标已存在: {destination}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(destination))

    def _run_source(self, kit_id: str, run_dir: str) -> Path:
        """解析记录产物的原位置。

        新任务 ``run_dir`` 是相对 ``data/`` 的完整路径（检测记录目录形如
        ``detection_records/{kit}/{record}``）；旧任务存的是相对
        ``kits/{kit_id}/`` 的路径，这里做兼容。
        """

        normalized = run_dir.replace("\\", "/").strip("/")
        if normalized.startswith(("kits/", "detection_records/")):
            return self._data_dir / normalized
        return self._data_dir / "kits" / kit_id / normalized

    def remove_entry(self, kit_id: str, record_id: str) -> bool:
        entry = self.entry_dir(kit_id, record_id)
        with self._lock:
            if not entry.is_dir():
                return False
            shutil.rmtree(entry, ignore_errors=True)
            self._prune_empty_kit_dir(entry.parent)
        return True

    def clear_kit(self, kit_id: str) -> int:
        """删除某套件的全部回收站条目，返回删除数量。"""

        kit_dir = self._root / self._canonical(kit_id)
        with self._lock:
            if not kit_dir.is_dir():
                return 0
            removed = 0
            for entry in kit_dir.iterdir():
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                    removed += 1
            self._prune_empty_kit_dir(kit_dir)
            return removed

    def list_entries(self, kit_id: str) -> list[dict[str, Any]]:
        """按删除时间倒序列出某套件的回收站条目；读不到元数据的跳过。"""

        kit_dir = self._root / self._canonical(kit_id)
        if not kit_dir.is_dir():
            return []
        entries: list[dict[str, Any]] = []
        for entry in kit_dir.iterdir():
            if not entry.is_dir():
                continue
            try:
                meta = JsonFile(entry / META_FILE).read({})
            except StorageError:
                logger.exception("跳过损坏的回收站条目 path=%s", entry)
                continue
            if isinstance(meta, dict) and meta.get("record_id"):
                entries.append(meta)
        entries.sort(
            key=lambda item: (item.get("deleted_at", ""), item.get("record_id", "")),
            reverse=True,
        )
        return entries

    def purge_expired(self, *, retention_days: int) -> int:
        """物理删除超过保留期的条目，返回清理数量。"""

        if retention_days <= 0:
            return 0
        cutoff = datetime.now().astimezone() - timedelta(days=retention_days)
        removed = 0
        with self._lock:
            if not self._root.is_dir():
                return 0
            for kit_dir in self._root.iterdir():
                # ``data/trash/images/`` 是图片回收站，条目结构与本回收站不同，
                # 由 ImageTrashStore 按自己的保留期清理，这里跳过。
                if not kit_dir.is_dir() or kit_dir.name == "images":
                    continue
                for entry in kit_dir.iterdir():
                    if not entry.is_dir():
                        continue
                    if self._entry_time(entry) > cutoff:
                        continue
                    shutil.rmtree(entry, ignore_errors=True)
                    removed += 1
                self._prune_empty_kit_dir(kit_dir)
        return removed

    @staticmethod
    def _entry_time(entry: Path) -> datetime:
        try:
            meta = JsonFile(entry / META_FILE).read({})
            raw = meta.get("deleted_at") if isinstance(meta, dict) else None
            if isinstance(raw, str) and raw:
                return datetime.fromisoformat(raw).astimezone()
        except (StorageError, ValueError, TypeError):
            pass
        # 读不到删除时间就按目录修改时间判断，避免条目永不清理。
        try:
            return datetime.fromtimestamp(entry.stat().st_mtime).astimezone()
        except OSError:
            return datetime.now().astimezone()

    @staticmethod
    def _prune_empty_kit_dir(kit_dir: Path) -> None:
        try:
            if kit_dir.is_dir() and not any(kit_dir.iterdir()):
                kit_dir.rmdir()
        except OSError:
            logger.warning("回收站空目录清理失败 path=%s", kit_dir)

    @staticmethod
    def _canonical(value: Any) -> str:
        if not isinstance(value, str):
            raise StorageError("回收站 ID 缺失")
        try:
            return str(UUID(value))
        except ValueError as exc:
            raise StorageError(f"回收站 ID 非法: {value}") from exc
