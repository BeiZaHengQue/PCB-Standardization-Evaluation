from __future__ import annotations

import logging
import threading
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
