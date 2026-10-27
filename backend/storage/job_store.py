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


class JobStore:
    """每个任务一个 JSON 文件，避免长任务写同一个大文件。"""

    def __init__(self, settings: Settings) -> None:
        self._root = settings.jobs_dir
        self._archive_root = settings.jobs_archive_dir
        self._lock = threading.RLock()

    def create(self, job: dict[str, Any]) -> None:
        job_id = self._canonical_id(job.get("id"))
        with self._lock:
            self._root.mkdir(parents=True, exist_ok=True)
            JsonFile(self._path(job_id)).write(job)

    def get(self, job_id: str) -> dict[str, Any] | None:
        canonical = self._canonical_id(job_id)
        with self._lock:
            path = self._path(canonical)
            if not path.is_file():
                return None
            data = JsonFile(path).read({})
        if not isinstance(data, dict) or not data:
            raise StorageError(f"任务文件格式错误: {canonical}")
        return data

    def save(self, job: dict[str, Any]) -> None:
        job_id = self._canonical_id(job.get("id"))
        with self._lock:
            JsonFile(self._path(job_id)).write(job)

    def delete(self, job_id: str) -> None:
        canonical = self._canonical_id(job_id)
        with self._lock:
            self._path(canonical).unlink(missing_ok=True)

    def list_jobs(self) -> list[dict[str, Any]]:
        jobs: list[dict[str, Any]] = []
        with self._lock:
            if not self._root.is_dir():
                return jobs
            for path in sorted(self._root.glob("*.json")):
                try:
                    data = JsonFile(path).read({})
                except StorageError:
                    logger.exception("跳过损坏的任务文件 path=%s", path)
                    continue
                if isinstance(data, dict) and data.get("id"):
                    jobs.append(data)
        return jobs

    def archive_kit(self, kit_id: str, *, archived_at: str) -> int:
        """把某套件的任务文件移到归档目录，返回移动数量。

        套件删除后任务不再可查，但保留几天便于排查；归档按套件分组，
        ``meta.json`` 记录归档时间，供到期清理使用。
        """

        canonical = self._canonical_id(kit_id)
        with self._lock:
            jobs = [
                job
                for job in self.list_jobs()
                if job.get("kit_id") == canonical
            ]
            if not jobs:
                return 0
            target = self._archive_root / canonical
            target.mkdir(parents=True, exist_ok=True)
            for job in jobs:
                job_id = self._canonical_id(job["id"])
                self._path(job_id).replace(target / f"{job_id}.json")
            JsonFile(target / "meta.json").write(
                {
                    "kit_id": canonical,
                    "archived_at": archived_at,
                    "job_count": len(jobs),
                }
            )
        return len(jobs)

    def purge_expired_archives(self, *, retention_days: int) -> int:
        """删除归档超过保留期的套件任务目录，返回清理的套件数。"""

        if retention_days <= 0:
            return 0
        cutoff = datetime.now().astimezone() - timedelta(days=retention_days)
        removed = 0
        with self._lock:
            if not self._archive_root.is_dir():
                return 0
            for entry in self._archive_root.iterdir():
                if not entry.is_dir():
                    continue
                archived_at = self._archive_time(entry)
                # 读不到归档时间就按目录修改时间判断，避免归档目录永不清理。
                if archived_at > cutoff:
                    continue
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        return removed

    @staticmethod
    def _archive_time(directory: Path) -> datetime:
        try:
            data = JsonFile(directory / "meta.json").read({})
            raw = data.get("archived_at") if isinstance(data, dict) else None
            if isinstance(raw, str) and raw:
                return datetime.fromisoformat(raw).astimezone()
        except (StorageError, ValueError, TypeError):
            pass
        try:
            return datetime.fromtimestamp(directory.stat().st_mtime).astimezone()
        except OSError:
            return datetime.now().astimezone()

    def _path(self, job_id: str) -> Path:
        return self._root / f"{job_id}.json"

    @staticmethod
    def _canonical_id(value: Any) -> str:
        if not isinstance(value, str):
            raise StorageError("任务 ID 缺失")
        try:
            return str(UUID(value))
        except ValueError as exc:
            raise StorageError(f"任务 ID 非法: {value}") from exc
