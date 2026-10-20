from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any
from uuid import UUID

from backend.config.settings import Settings
from backend.core.errors import StorageError
from backend.storage.json_store import JsonFile


class CameraStore:
    """相机会话与采集帧的本地持久化。

    目录结构：
    data/camera/sessions/{session_id}/session.json
    data/camera/sessions/{session_id}/captures/{capture_id}.jpg
    """

    def __init__(self, settings: Settings) -> None:
        self._root = settings.camera_sessions_dir
        self._lock = threading.RLock()

    def create(self, session: dict[str, Any]) -> None:
        session_id = self._canonical_id(session.get("session_id"))
        with self._lock:
            directory = self._root / session_id
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "captures").mkdir(parents=True, exist_ok=True)
            JsonFile(self._session_file(session_id)).write(session)

    def get(self, session_id: str) -> dict[str, Any] | None:
        canonical = self._canonical_id(session_id)
        with self._lock:
            path = self._session_file(canonical)
            if not path.is_file():
                return None
            data = JsonFile(path).read({})
        if not isinstance(data, dict) or not data:
            raise StorageError(f"会话文件格式错误: {canonical}")
        return data

    def save(self, session: dict[str, Any]) -> None:
        session_id = self._canonical_id(session.get("session_id"))
        with self._lock:
            JsonFile(self._session_file(session_id)).write(session)

    def list_sessions(self) -> list[dict[str, Any]]:
        sessions: list[dict[str, Any]] = []
        with self._lock:
            if not self._root.is_dir():
                return sessions
            for directory in sorted(self._root.iterdir()):
                if not directory.is_dir():
                    continue
                path = directory / "session.json"
                if not path.is_file():
                    continue
                data = JsonFile(path).read({})
                if isinstance(data, dict) and data:
                    sessions.append(data)
        return sessions

    def write_capture(self, session_id: str, capture_id: str, data: bytes) -> Path:
        canonical = self._canonical_id(session_id)
        capture = self._canonical_id(capture_id)
        with self._lock:
            directory = self._root / canonical / "captures"
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / f"{capture}.jpg"
            temporary = directory / f".{capture}.tmp"
            temporary.write_bytes(data)
            os.replace(temporary, path)
            return path

    def relative_capture_path(self, session_id: str, capture_id: str) -> str:
        canonical = self._canonical_id(session_id)
        capture = self._canonical_id(capture_id)
        return f"camera/sessions/{canonical}/captures/{capture}.jpg"

    def remove_capture_file(self, session_id: str, capture_id: str) -> None:
        canonical = self._canonical_id(session_id)
        capture = self._canonical_id(capture_id)
        with self._lock:
            path = self._root / canonical / "captures" / f"{capture}.jpg"
            path.unlink(missing_ok=True)

    def _session_file(self, session_id: str) -> Path:
        return self._root / session_id / "session.json"

    @staticmethod
    def _canonical_id(value: Any) -> str:
        if not isinstance(value, str):
            raise StorageError("会话或采集 ID 缺失")
        try:
            return str(UUID(value))
        except ValueError as exc:
            raise StorageError(f"会话或采集 ID 非法: {value}") from exc
