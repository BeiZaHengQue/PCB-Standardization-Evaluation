from __future__ import annotations

import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any

from backend.core.errors import StorageError

_locks_guard = threading.Lock()
_locks: dict[str, threading.RLock] = {}


def _lock_for(path: Path) -> threading.RLock:
    key = str(path.resolve())
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.RLock()
            _locks[key] = lock
        return lock


class JsonFile:
    """带进程内互斥和原子替换的 JSON 文件。

    读取失败不静默回退为空数据，避免把损坏文件伪装成“没有数据”。
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = _lock_for(path)

    def read(self, default: Any) -> Any:
        with self._lock:
            if not self.path.exists():
                return default
            try:
                with self.path.open("r", encoding="utf-8") as handle:
                    return json.load(handle)
            except (OSError, json.JSONDecodeError) as exc:
                raise StorageError(f"读取 JSON 失败: {self.path}") from exc

    def write(self, value: Any) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = self.path.with_name(
                f".{self.path.name}.{uuid.uuid4().hex}.tmp"
            )
            try:
                with temp_path.open("w", encoding="utf-8") as handle:
                    json.dump(value, handle, ensure_ascii=False, indent=2)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp_path, self.path)
            except OSError as exc:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise StorageError(f"写入 JSON 失败: {self.path}") from exc
