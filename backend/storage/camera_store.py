from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any
from uuid import UUID

from backend.config.settings import Settings
from backend.core.errors import StorageError
from backend.storage.json_store import JsonFile
from backend.utils.time import timestamp_slug

logger = logging.getLogger(__name__)


class CameraStore:
    """相机会话与采集帧的本地持久化。

    目录结构：
    data/camera/sessions/{时间}_{会话短ID}/session.json
    data/camera/sessions/{时间}_{会话短ID}/frames/{序号}_{采集短ID}.jpg

    旧版数据仍是 ``sessions/{session_id}/captures/{capture_id}.jpg``，
    读取时通过 ``session.json`` 里的 ``session_id`` 定位目录，两种布局都能工作。
    """

    def __init__(self, settings: Settings) -> None:
        self._root = settings.camera_sessions_dir
        self._lock = threading.RLock()
        self._dir_names: dict[str, str] | None = None

    def create(self, session: dict[str, Any]) -> None:
        session_id = self._canonical_id(session.get("session_id"))
        with self._lock:
            directory = self._session_dir(session_id, session=session)
            (directory / "frames").mkdir(parents=True, exist_ok=True)
            JsonFile(directory / "session.json").write(session)

    def get(self, session_id: str) -> dict[str, Any] | None:
        canonical = self._canonical_id(session_id)
        with self._lock:
            directory = self._existing_dir(canonical)
            if directory is None:
                return None
            data = JsonFile(directory / "session.json").read({})
        if not isinstance(data, dict) or not data:
            raise StorageError(f"会话文件格式错误: {canonical}")
        return data

    def save(self, session: dict[str, Any]) -> None:
        session_id = self._canonical_id(session.get("session_id"))
        with self._lock:
            directory = self._session_dir(session_id, session=session)
            JsonFile(directory / "session.json").write(session)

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
                try:
                    data = JsonFile(path).read({})
                except StorageError:
                    # 单个会话文件损坏不能让相机服务起不来，跳过它。
                    logger.exception("跳过损坏的会话文件 path=%s", path)
                    continue
                if isinstance(data, dict) and data:
                    sessions.append(data)
        return sessions

    def write_capture(
        self, session_id: str, sequence: int, capture_id: str, data: bytes
    ) -> Path:
        canonical = self._canonical_id(session_id)
        capture = self._canonical_id(capture_id)
        with self._lock:
            directory = self._session_dir(canonical) / "frames"
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / _capture_filename(sequence, capture)
            temporary = directory / f".{path.name}.tmp"
            temporary.write_bytes(data)
            os.replace(temporary, path)
            return path

    def relative_capture_path(
        self, session_id: str, sequence: int, capture_id: str
    ) -> str:
        canonical = self._canonical_id(session_id)
        capture = self._canonical_id(capture_id)
        with self._lock:
            name = self._session_dir(canonical).name
        return f"camera/sessions/{name}/frames/{_capture_filename(sequence, capture)}"

    def remove_capture_file(self, session_id: str, capture_id: str) -> None:
        canonical = self._canonical_id(session_id)
        capture = self._canonical_id(capture_id)
        short = capture[:8]
        with self._lock:
            directory = self._existing_dir(canonical)
            if directory is None:
                return
            patterns = (f"frames/*_{short}.jpg", f"frames/{short}.jpg")
            paths = [path for pattern in patterns for path in directory.glob(pattern)]
            paths.append(directory / "captures" / f"{capture}.jpg")
            for path in paths:
                path.unlink(missing_ok=True)

    def _existing_dir(self, session_id: str) -> Path | None:
        with self._lock:
            name = self._dir_name_index().get(session_id)
        if name is None:
            return None
        directory = self._root / name
        return directory if directory.is_dir() else None

    def _session_dir(
        self, session_id: str, *, session: dict[str, Any] | None = None
    ) -> Path:
        """返回该会话的目录；不存在的目录按新命名规则创建。"""

        with self._lock:
            index = self._dir_name_index()
            name = index.get(session_id)
            if name is None:
                name = _session_dir_name(session_id, (session or {}).get("created_at"))
                index[session_id] = name
            return self._root / name

    def _dir_name_index(self) -> dict[str, str]:
        if self._dir_names is None:
            self._dir_names = self._scan_dir_names()
        return self._dir_names

    def _scan_dir_names(self) -> dict[str, str]:
        names: dict[str, str] = {}
        if not self._root.is_dir():
            return names
        for directory in sorted(self._root.iterdir()):
            path = directory / "session.json"
            if not directory.is_dir() or not path.is_file():
                continue
            try:
                data = JsonFile(path).read({})
            except StorageError:
                # 坏文件不能让会话索引整体不可用（写/查接口都会 500）。
                logger.exception("跳过损坏的会话文件 path=%s", path)
                continue
            session_id = data.get("session_id") if isinstance(data, dict) else None
            if isinstance(session_id, str):
                names[session_id] = directory.name
        return names

    @staticmethod
    def _canonical_id(value: Any) -> str:
        if not isinstance(value, str):
            raise StorageError("会话或采集 ID 缺失")
        try:
            return str(UUID(value))
        except ValueError as exc:
            raise StorageError(f"会话或采集 ID 非法: {value}") from exc


def _session_dir_name(session_id: str, created_at: Any) -> str:
    return f"{timestamp_slug(str(created_at or ''))}_{session_id[:8]}"


def _capture_filename(sequence: int, capture_id: str) -> str:
    return f"{sequence:03d}_{capture_id[:8]}.jpg"
