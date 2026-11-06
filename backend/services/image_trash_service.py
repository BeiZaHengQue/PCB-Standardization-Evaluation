from __future__ import annotations

import logging
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from backend.config.settings import Settings
from backend.core.errors import (
    FILE_NOT_FOUND,
    IMAGE_TRASH_ENTRY_NOT_FOUND,
    IMAGE_TRASH_RESTORE_CONFLICT,
    AppError,
    StorageError,
)
from backend.services.image_service import ImageService
from backend.services.kit_service import KitService
from backend.storage.file_registry import FileRegistry
from backend.storage.image_trash_store import ImageTrashStore
from backend.storage.kit_store import KitStore
from backend.utils.images import make_thumbnail_bytes
from backend.utils.time import now_iso

logger = logging.getLogger(__name__)

KIND_STANDARD = "standard"
KIND_DETECTION = "detection"
SOURCE_DELETE = "delete"
SOURCE_REPLACE_STANDARD = "replace_standard"


class ImageTrashService:
    """图片回收站：套件删图、换标准图时旧图的暂存与还原。

    与未分配池无关：图片只在套件与 ``data/trash/images/`` 之间移动，
    保留期结束后物理删除。标准图只能通过「更换」进入回收站。
    """

    def __init__(
        self,
        settings: Settings,
        store: ImageTrashStore,
        kit_service: KitService,
        kit_store: KitStore,
        image_service: ImageService,
        registry: FileRegistry,
    ) -> None:
        self.settings = settings
        self.store = store
        self.kit_service = kit_service
        self.kit_store = kit_store
        self.image_service = image_service
        self.registry = registry

    # ---------------- 写入 ----------------

    def trash_image(
        self, kit_id: str, image_id: str, *, source: str = SOURCE_DELETE
    ) -> dict[str, Any]:
        """把套件里的一张图摘除并移入回收站。

        调用方负责：
        - 删除待测图前检查任务空闲；
        - 标准图不走这里，只能由换标准图触发（``replace_standard``）。
        """

        kit = self.kit_service.get(kit_id)
        original_standard = kit.get("standard_image")
        original_template = kit.get("standard_template")
        original_status = kit.get("status")
        detached = self.image_service.detach_image(kit["id"], image_id)
        asset = detached["asset"]
        source_path: Path = detached["source_path"]
        kind = (
            KIND_STANDARD
            if asset.get("kind") == "standard_uploaded"
            else KIND_DETECTION
        )

        thumbnail: bytes | None = None
        try:
            thumbnail = make_thumbnail_bytes(source_path.read_bytes())
        except Exception:
            # 缩略图只影响列表预览，取不到就退化成无图，不阻断删除。
            logger.exception(
                "图片回收站缩略图生成失败 kit_id=%s image_id=%s",
                kit["id"],
                image_id,
            )

        entry_id = str(uuid4())
        deleted_at = now_iso()
        expires_at = _expires_at(deleted_at, self.settings.trash_retention_days)
        try:
            self.store.store(
                kit_id=kit["id"],
                entry_id=entry_id,
                source_path=source_path,
                asset=asset,
                registry_record=detached["registry_record"],
                kind=kind,
                source=source,
                deleted_at=deleted_at,
                expires_at=expires_at,
                thumbnail_bytes=thumbnail,
            )
        except Exception:
            # 摘除动作已经写了元数据；把图片条目与标准图引用放回去，避免
            # 文件还在却找不到。
            self.kit_store.add_image(kit["id"], asset)
            if detached["was_standard"]:
                restored = self.kit_service.get(kit["id"])
                restored["standard_image"] = original_standard
                restored["standard_template"] = original_template
                restored["status"] = original_status
                self.kit_store.save(restored)
            raise

        # 原图已离开套件目录，登记表里不能再留一条指向旧路径的记录；
        # 还原时条目里的 registry_record 会重新登记。
        try:
            self.registry.remove(image_id)
        except Exception:
            logger.exception(
                "图片移入回收站后清除文件登记失败 kit_id=%s image_id=%s",
                kit["id"],
                image_id,
            )

        logger.info(
            "图片移入回收站 kit_id=%s image_id=%s kind=%s source=%s entry_id=%s",
            kit["id"],
            image_id,
            kind,
            source,
            entry_id,
        )
        return {
            "deleted": True,
            "trashed": True,
            "kit_id": kit["id"],
            "image_id": image_id,
            "entry_id": entry_id,
            "kind": kind,
            "removed_annotations": detached["removed_annotations"],
            "removed_preparations": detached["removed_preparations"],
        }

    def trash_replaced_standard(self, kit_id: str, image_id: str) -> dict[str, Any]:
        """换标准图时由 :class:`ImageService` 钩子调用；失败只记录日志。"""

        return self.trash_image(
            kit_id, image_id, source=SOURCE_REPLACE_STANDARD
        )

    # ---------------- 查询 ----------------

    def list_trash(
        self,
        kit_id: str,
        *,
        kind: str | None,
        limit: int,
        offset: int,
    ) -> tuple[list[dict[str, Any]], int]:
        kit = self.kit_service.get(kit_id)
        entries = self.store.list_entries(kit["id"], kind=kind)
        return [
            self._public(entry, kit["id"])
            for entry in entries[offset : offset + limit]
        ], len(entries)

    def thumbnail_path(self, kit_id: str, entry_id: str) -> Path:
        kit = self.kit_service.get(kit_id)
        if not self.store.has_entry(kit["id"], entry_id):
            raise AppError(
                404, IMAGE_TRASH_ENTRY_NOT_FOUND, "回收站中没有该图片"
            )
        path = self.store.thumbnail_path(kit["id"], entry_id)
        if path is None:
            raise AppError(404, FILE_NOT_FOUND, "回收站图片没有缩略图")
        return path

    # ---------------- 还原与清理 ----------------

    def restore(self, kit_id: str, entry_id: str) -> dict[str, Any]:
        """把回收站里的图片放回套件，保留原 ``image_id`` 与文件路径。

        标准图的派生数据（模板、标注）在删除时已清理，还原后需要重新处理
        与标注；若套件已有标准图，先把当前标准图移入回收站，等价于换回旧图。
        """

        kit = self.kit_service.get(kit_id)
        if not self.store.has_entry(kit["id"], entry_id):
            raise AppError(
                404, IMAGE_TRASH_ENTRY_NOT_FOUND, "回收站中没有该图片"
            )
        meta = self.store.read_entry(kit["id"], entry_id)
        # 已发布套件的标准侧冻结；待测图还原不受影响。
        if meta.get("kind") == KIND_STANDARD:
            self.kit_service.assert_editable(kit, action="还原标准图")
        asset = meta.get("asset")
        registry_record = meta.get("registry_record")
        if not isinstance(asset, dict) or not isinstance(registry_record, dict):
            raise StorageError(f"图片回收站条目缺少还原信息: {entry_id}")
        relative_path = registry_record.get("relative_path")
        if not isinstance(relative_path, str):
            raise StorageError(f"图片回收站条目缺少原路径: {entry_id}")

        destination = self._resolve_destination(relative_path)
        if destination.exists():
            raise AppError(
                409,
                IMAGE_TRASH_RESTORE_CONFLICT,
                "原文件位置已有同名文件，无法还原",
            )

        image_path = self.store.image_path(kit["id"], entry_id)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(image_path), str(destination))
        try:
            self.registry.register(registry_record)
            self.kit_store.add_image(kit["id"], asset)
        except Exception:
            self.registry.remove(str(asset.get("id")))
            self.kit_store.remove_image(kit["id"], str(asset.get("id")))
            destination.unlink(missing_ok=True)
            self._restore_file_to_trash(kit["id"], entry_id, destination)
            raise

        if meta.get("kind") == KIND_STANDARD:
            current_id = (kit.get("standard_image") or {}).get("id")
            if isinstance(current_id, str) and current_id != asset.get("id"):
                try:
                    self.trash_replaced_standard(kit["id"], current_id)
                except Exception:
                    # 旧标准图退场失败不应让还原回滚：它最多留在套件里成为
                    # 一张无引用的标准图，用户可再次更换。
                    logger.exception(
                        "还原标准图时旧标准图移入回收站失败 kit_id=%s file_id=%s",
                        kit["id"],
                        current_id,
                    )
                kit = self.kit_service.get(kit["id"])
            self.kit_service.set_standard_image(kit, asset)

        self.store.remove_entry(kit["id"], entry_id)
        logger.info(
            "还原回收站图片 kit_id=%s entry_id=%s image_id=%s",
            kit["id"],
            entry_id,
            asset.get("id"),
        )
        return {
            "restored": True,
            "entry_id": entry_id,
            "image_id": asset.get("id"),
            "kind": meta.get("kind"),
        }

    def purge(self, kit_id: str, entry_id: str) -> dict[str, Any]:
        kit = self.kit_service.get(kit_id)
        if not self.store.remove_entry(kit["id"], entry_id):
            raise AppError(
                404, IMAGE_TRASH_ENTRY_NOT_FOUND, "回收站中没有该图片"
            )
        logger.info(
            "彻底删除图片回收站条目 kit_id=%s entry_id=%s", kit["id"], entry_id
        )
        return {"deleted": True, "entry_id": entry_id}

    def clear_kit(self, kit_id: str) -> dict[str, int]:
        kit = self.kit_service.get(kit_id)
        removed = self.store.clear_kit(kit["id"])
        logger.info("清空图片回收站 kit_id=%s count=%s", kit["id"], removed)
        return {"deleted": removed}

    def purge_expired(self) -> int:
        try:
            removed = self.store.purge_expired(
                retention_days=self.settings.trash_retention_days
            )
        except Exception:
            logger.exception("清理过期图片回收站失败")
            return 0
        if removed:
            logger.info(
                "清理过期图片回收站 %s 条（保留 %s 天）",
                removed,
                self.settings.trash_retention_days,
            )
        return removed

    # ---------------- 内部 ----------------

    def _resolve_destination(self, relative_path: str) -> Path:
        data_root = self.settings.data_dir.resolve()
        destination = (data_root / relative_path).resolve()
        if not destination.is_relative_to(data_root):
            raise StorageError("图片还原路径越界")
        return destination

    def _restore_file_to_trash(
        self, kit_id: str, entry_id: str, destination: Path
    ) -> None:
        """登记失败时把文件放回回收站条目，保留条目可重试。"""

        try:
            meta = self.store.read_entry(kit_id, entry_id)
            target = self.store.entry_dir(kit_id, entry_id) / str(
                meta["stored_name"]
            )
            shutil.move(str(destination), str(target))
        except Exception:
            logger.exception(
                "还原失败后图片放回回收站失败 kit_id=%s entry_id=%s",
                kit_id,
                entry_id,
            )

    @staticmethod
    def _public(meta: dict[str, Any], kit_id: str) -> dict[str, Any]:
        entry_id = str(meta["entry_id"])
        return {
            "entry_id": entry_id,
            "kit_id": kit_id,
            "kind": meta.get("kind"),
            "image_id": meta.get("image_id"),
            "original_filename": meta.get("original_filename"),
            "content_type": meta.get("content_type"),
            "width": meta.get("width"),
            "height": meta.get("height"),
            "size_bytes": meta.get("size_bytes"),
            "source": meta.get("source"),
            "deleted_at": meta.get("deleted_at"),
            "expires_at": meta.get("expires_at"),
            "thumbnail_url": (
                f"/api/v1/kits/{kit_id}/images/trash/{entry_id}/thumbnail"
            ),
        }


def _expires_at(deleted_at: str, retention_days: int) -> str:
    try:
        base = datetime.fromisoformat(deleted_at)
    except ValueError:
        base = datetime.now().astimezone()
    return (base + timedelta(days=max(retention_days, 0))).isoformat()
