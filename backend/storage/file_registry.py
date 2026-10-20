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
