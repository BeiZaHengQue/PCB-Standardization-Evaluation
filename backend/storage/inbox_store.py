from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from backend.config.settings import Settings
from backend.core.errors import StorageError
from backend.storage.json_store import JsonFile


class InboxStore:
    """未分配池索引与文件落盘。

    未分配图不属于任何套件，文件放 ``data/inbox/`` 下；索引单独存
    ``index.json``，``file_registry.json`` 仍负责按 file_id 统一取文件。
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._file = JsonFile(settings.inbox_index_path)
        self._lock = threading.RLock()

    def _read_all(self) -> dict[str, dict[str, Any]]:
        data = self._file.read({})
        if not isinstance(data, dict):
            raise StorageError("未分配池索引格式错误")
        return data

    def list_all(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return self._read_all()

    def get(self, file_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._read_all().get(file_id)

    def add(self, record: dict[str, Any]) -> None:
        with self._lock:
            records = self._read_all()
            records[record["file_id"]] = record
            self._file.write(records)

    def find_by_content_hash(self, content_sha256: str) -> dict[str, Any] | None:
        """按内容哈希找池里的同一张图，返回上传时间最新的一条。

        2026-10-30 之前写入的记录没有 ``content_sha256``，自然不参与去重；
        同一哈希存在多条时取最新，符合“刚传的这份就是它”的直觉。
        """

        if not content_sha256:
            return None
        with self._lock:
            records = self._read_all()
        matches = [
            record
            for record in records.values()
            if record.get("content_sha256") == content_sha256
        ]
        if not matches:
            return None
        return max(matches, key=lambda record: record.get("uploaded_at", ""))

    def remove(self, file_id: str) -> dict[str, Any] | None:
        with self._lock:
            records = self._read_all()
            removed = records.pop(file_id, None)
            if removed is not None:
                self._file.write(records)
            return removed

    def keep_only(self, file_ids: set[str]) -> int:
        """批量删除索引记录，返回删除条数；用于超期清理，只写一次盘。"""

        with self._lock:
            records = self._read_all()
            remaining = {
                file_id: record
                for file_id, record in records.items()
                if file_id in file_ids
            }
            removed = len(records) - len(remaining)
            if removed:
                self._file.write(remaining)
            return removed

    def image_path(self, stored_name: str) -> Path:
        return self._safe_path(self.settings.inbox_dir / "images" / stored_name)

    def thumbnail_path(self, file_id: str) -> Path:
        return self._safe_path(
            self.settings.inbox_dir / "thumbnails" / f"{file_id}.jpg"
        )

    def write_image(self, stored_name: str, data: bytes) -> Path:
        path = self.image_path(stored_name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def write_thumbnail(self, file_id: str, data: bytes) -> Path:
        path = self.thumbnail_path(file_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def _safe_path(self, path: Path) -> Path:
        root = self.settings.inbox_dir.resolve()
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            raise StorageError("未分配池路径越界")
        return resolved
