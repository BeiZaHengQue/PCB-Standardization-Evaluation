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

META_FILE = "meta.json"
THUMBNAIL_FILE = "thumbnail.jpg"
# 与检测记录回收站同根：``data/trash/images/{kit_id}/{entry_id}/``。
IMAGES_SUBDIR = "images"


class ImageTrashStore:
    """图片回收站：删除的待测图、被替换的标准图暂存到保留期结束。

    每个条目目录含 ``meta.json``、原图 ``image.<ext>`` 与列表用的缩略图。
    与检测记录回收站（``data/trash/{kit_id}/``）共用同一保留期配置，但目录
    独立放在 ``data/trash/images/``，清理逻辑也独立。
    """

    def __init__(self, settings: Settings) -> None:
        self._root = settings.trash_dir / IMAGES_SUBDIR
        self._lock = threading.RLock()

    @property
    def root(self) -> Path:
        return self._root

    def entry_dir(self, kit_id: str, entry_id: str) -> Path:
        return self._root / _canonical(kit_id) / _canonical(entry_id)

    def store(
        self,
        *,
        kit_id: str,
        entry_id: str,
        source_path: Path,
        asset: dict[str, Any],
        registry_record: dict[str, Any] | None,
        kind: str,
        source: str,
        deleted_at: str,
        expires_at: str,
        thumbnail_bytes: bytes | None,
    ) -> dict[str, Any]:
        """把原图移入回收站并写元数据；失败时把文件移回并清掉半成品目录。"""

        kit_key = _canonical(kit_id)
        entry_key = _canonical(entry_id)
        entry = self._root / kit_key / entry_key
        suffix = source_path.suffix or ".jpg"
        stored_name = f"image{suffix}"
        destination = entry / stored_name
        meta = {
            "entry_id": entry_key,
            "kit_id": kit_key,
            "kind": kind,
            "image_id": asset.get("id"),
            "asset": asset,
            "registry_record": registry_record,
            "original_filename": asset.get("original_filename"),
            "content_type": asset.get("content_type"),
            "width": asset.get("width"),
            "height": asset.get("height"),
            "size_bytes": asset.get("size_bytes"),
            "source_format": asset.get("source_format"),
            "source": source,
            "stored_name": stored_name,
            "deleted_at": deleted_at,
            "expires_at": expires_at,
        }
        with self._lock:
            if entry.exists():
                raise StorageError(f"图片回收站条目已存在: {kit_key}/{entry_key}")
            entry.mkdir(parents=True)
            moved = False
            try:
                shutil.move(str(source_path), str(destination))
                moved = True
                if thumbnail_bytes is not None:
                    (entry / THUMBNAIL_FILE).write_bytes(thumbnail_bytes)
                JsonFile(entry / META_FILE).write(meta)
            except Exception:
                if moved and destination.is_file():
                    try:
                        source_path.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(destination), str(source_path))
                    except Exception:
                        logger.exception(
                            "图片回收站回滚失败 kit_id=%s entry_id=%s",
                            kit_key,
                            entry_key,
                        )
                shutil.rmtree(entry, ignore_errors=True)
                raise
        return meta

    def read_entry(self, kit_id: str, entry_id: str) -> dict[str, Any]:
        entry = self.entry_dir(kit_id, entry_id)
        meta = JsonFile(entry / META_FILE).read({})
        if not isinstance(meta, dict) or not meta.get("entry_id"):
            raise StorageError(f"图片回收站条目损坏: {entry}")
        return meta

    def has_entry(self, kit_id: str, entry_id: str) -> bool:
        return (self.entry_dir(kit_id, entry_id) / META_FILE).is_file()

    def image_path(self, kit_id: str, entry_id: str) -> Path:
        meta = self.read_entry(kit_id, entry_id)
        return self.entry_dir(kit_id, entry_id) / str(meta["stored_name"])

    def thumbnail_path(self, kit_id: str, entry_id: str) -> Path | None:
        path = self.entry_dir(kit_id, entry_id) / THUMBNAIL_FILE
        return path if path.is_file() else None

    def list_entries(
        self, kit_id: str, *, kind: str | None = None
    ) -> list[dict[str, Any]]:
        """按删除时间倒序列出某套件回收站条目；读不到元数据的跳过。"""

        kit_dir = self._root / _canonical(kit_id)
        if not kit_dir.is_dir():
            return []
        entries: list[dict[str, Any]] = []
        for entry in kit_dir.iterdir():
            if not entry.is_dir():
                continue
            try:
                meta = JsonFile(entry / META_FILE).read({})
            except StorageError:
                logger.exception("跳过损坏的图片回收站条目 path=%s", entry)
                continue
            if not isinstance(meta, dict) or not meta.get("entry_id"):
                continue
            if kind is not None and meta.get("kind") != kind:
                continue
            entries.append(meta)
        entries.sort(
            key=lambda item: (item.get("deleted_at", ""), item.get("entry_id", "")),
            reverse=True,
        )
        return entries

    def remove_entry(self, kit_id: str, entry_id: str) -> bool:
        entry = self.entry_dir(kit_id, entry_id)
        with self._lock:
            if not entry.is_dir():
                return False
            shutil.rmtree(entry, ignore_errors=True)
            self._prune_empty_kit_dir(entry.parent)
        return True

    def clear_kit(self, kit_id: str) -> int:
        """删除某套件的全部图片回收站条目，返回删除数量。"""

        kit_dir = self._root / _canonical(kit_id)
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
                if not kit_dir.is_dir():
                    continue
                for entry in kit_dir.iterdir():
                    if not entry.is_dir():
                        continue
                    if _entry_time(entry) > cutoff:
                        continue
                    shutil.rmtree(entry, ignore_errors=True)
                    removed += 1
                self._prune_empty_kit_dir(kit_dir)
        return removed

    @staticmethod
    def _prune_empty_kit_dir(kit_dir: Path) -> None:
        try:
            if kit_dir.is_dir() and not any(kit_dir.iterdir()):
                kit_dir.rmdir()
        except OSError:
            logger.warning("图片回收站空目录清理失败 path=%s", kit_dir)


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


def _canonical(value: Any) -> str:
    if not isinstance(value, str):
        raise StorageError("回收站 ID 缺失")
    try:
        return str(UUID(value))
    except ValueError as exc:
        raise StorageError(f"回收站 ID 非法: {value}") from exc
