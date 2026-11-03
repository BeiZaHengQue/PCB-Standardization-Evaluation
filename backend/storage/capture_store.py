from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from backend.config.settings import Settings
from backend.core.errors import StorageError
from backend.storage.json_store import JsonFile


class CaptureStore:
    """扫码直传会话的索引，按 token 存取。

    单机单用户，一个 JSON 文件即可；读写仍走 ``JsonFile`` 的进程内互斥与
    原子替换，避免服务与临时工具同时写入时读到半截文件。
    """

    def __init__(self, settings: Settings) -> None:
        self._file = JsonFile(settings.capture_sessions_path)
        self._lock = threading.RLock()

    def _read_all(self) -> dict[str, dict[str, Any]]:
        data = self._file.read({})
        if not isinstance(data, dict):
            raise StorageError("扫码直传会话索引格式错误")
        return data

    def get(self, token: str) -> dict[str, Any] | None:
        with self._lock:
            return self._read_all().get(token)

    def add(self, record: dict[str, Any]) -> None:
        with self._lock:
            records = self._read_all()
            records[record["token"]] = record
            self._file.write(records)

    def replace(self, record: dict[str, Any]) -> None:
        """整体覆盖一条会话记录；token 是主键，不存在的记录直接补上。"""

        self.add(record)

    def remove(self, token: str) -> dict[str, Any] | None:
        with self._lock:
            records = self._read_all()
            removed = records.pop(token, None)
            if removed is not None:
                self._file.write(records)
            return removed

    def list_all(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._read_all().values())

    def purge_expired(
        self, predicate: Callable[[dict[str, Any]], bool]
    ) -> list[dict[str, Any]]:
        """删除满足条件的会话，返回被删记录；只写一次盘。"""

        with self._lock:
            records = self._read_all()
            removed = [r for r in records.values() if predicate(r)]
            if not removed:
                return []
            for record in removed:
                records.pop(record["token"], None)
            self._file.write(records)
            return removed
