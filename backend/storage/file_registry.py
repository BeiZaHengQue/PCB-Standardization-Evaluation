from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from backend.storage.json_store import JsonFile


class FileRegistry:
    """登记已落盘文件，使前端只能通过 file_id 访问，不能传任意路径。"""

    def __init__(self, path: Path) -> None:
        self._file = JsonFile(path)
        self._lock = threading.RLock()

    def _read_all(self) -> dict[str, dict[str, Any]]:
        data = self._file.read({})
        if not isinstance(data, dict):
            raise ValueError("文件登记表格式错误")
        return data

    def register(self, record: dict[str, Any]) -> None:
        with self._lock:
            records = self._read_all()
            records[record["file_id"]] = record
            self._file.write(records)

    def get(self, file_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._read_all().get(file_id)

    def remove(self, file_id: str) -> None:
        with self._lock:
            records = self._read_all()
            if records.pop(file_id, None) is not None:
                self._file.write(records)

    def remove_by_kit(self, kit_id: str) -> None:
        with self._lock:
            records = self._read_all()
            remaining = {
                file_id: record
                for file_id, record in records.items()
                if record.get("kit_id") != kit_id
            }
            if len(remaining) != len(records):
                self._file.write(remaining)

    def remove_under(self, relative_prefix: str) -> list[str]:
        """删除相对路径落在 ``relative_prefix`` 目录下的登记，返回被删的 file_id。

        只改登记表，磁盘文件由调用方按目录整体清理，避免这里再维护一份路径规则。
        """

        return [
            record["file_id"] for record in self.detach_under(relative_prefix)
        ]

    def detach_under(self, relative_prefix: str) -> list[dict[str, Any]]:
        """移出并返回落在 ``relative_prefix`` 目录下的登记项。

        与 ``remove_under`` 相同，但保留被删登记的内容，供回收站还原时写回。
        """

        prefix = relative_prefix.replace("\\", "/").strip("/") + "/"
        with self._lock:
            records = self._read_all()
            removed = [
                record
                for record in records.values()
                if str(record.get("relative_path", ""))
                .replace("\\", "/")
                .strip("/")
                .startswith(prefix)
            ]
            if removed:
                for record in removed:
                    records.pop(record["file_id"], None)
                self._file.write(records)
            return removed
