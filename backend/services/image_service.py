from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np

from backend.config.settings import Settings
from backend.core.errors import (
    FILE_NOT_FOUND,
    IMAGE_DECODE_FAILED,
    AppError,
    StorageError,
)
from backend.services.kit_service import KitService
from backend.storage.file_registry import FileRegistry
from backend.storage.kit_store import KitStore
from backend.utils.images import inspect_image, safe_original_filename
from backend.utils.time import now_iso, timestamp_slug
from backend.vision.image_ops import load_bgr_image

logger = logging.getLogger(__name__)

AUTO_ANNOTATION_UNAVAILABLE = "auto_annotation_unavailable"

# 上传的标准图直接落在套件的 ``standard/uploads/``，与任务产物放在同一层。
_UPLOAD_SUBDIR = "standard/uploads"


class ImageService:
    def __init__(
        self,
        settings: Settings,
        store: KitStore,
        kit_service: KitService,
        registry: FileRegistry,
    ) -> None:
        self.settings = settings
        self.store = store
        self.kit_service = kit_service
        self.registry = registry

    def upload_standard_image(
        self,
        kit_id: str,
        *,
        filename: str | None,
        data: bytes,
        auto_annotate: bool,
    ) -> dict[str, Any]:
        kit = self.kit_service.get(kit_id)
        canonical = kit["id"]
        decoded = inspect_image(data, self.settings.max_image_pixels)

        file_id = str(uuid4())
        timestamp = now_iso()
        stored_name = (
            f"upload_{timestamp_slug(timestamp)}_{file_id[:8]}{decoded.extension}"
        )
        relative_path = f"kits/{canonical}/{_UPLOAD_SUBDIR}/{stored_name}"
        absolute_path = self.settings.data_dir / relative_path

        self.store.write_image_bytes(
            canonical, stored_name, data, subdir=_UPLOAD_SUBDIR
        )

        asset = {
            "id": file_id,
            "kind": "standard_uploaded",
            "original_filename": safe_original_filename(filename),
            "content_type": decoded.content_type,
            "width": decoded.width,
            "height": decoded.height,
            "relative_url": f"/api/v1/files/{file_id}",
            "created_at": timestamp,
        }
        record = {
            "file_id": file_id,
            "kit_id": canonical,
            "relative_path": relative_path,
            "content_type": decoded.content_type,
            "original_filename": asset["original_filename"],
            "created_at": timestamp,
        }

        try:
            self.registry.register(record)
            self.store.add_image(canonical, asset)
            self.kit_service.set_standard_image(kit, asset)
        except Exception:
            self._rollback_upload(canonical, file_id, absolute_path)
            raise

        warnings = []
        if auto_annotate:
            warnings.append(
                {
                    "code": AUTO_ANNOTATION_UNAVAILABLE,
                    "message": "自动标注尚未接入，本次仅保存标准图",
                }
            )

        logger.info(
            "上传标准图 kit_id=%s file_id=%s size=%sx%s",
            canonical,
            file_id,
            decoded.width,
            decoded.height,
        )
        return {"image": asset, "annotation_job": None, "warnings": warnings}

    def list_images(
        self, kit_id: str, *, limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], int]:
        kit = self.kit_service.get(kit_id)
        images = self.store.list_images(kit["id"])
        return images[offset : offset + limit], len(images)

    def resolve_file(self, file_id: str) -> tuple[dict[str, Any], Path]:
        record = self.registry.get(file_id)
        if record is None:
            raise AppError(404, FILE_NOT_FOUND, "未找到该文件")

        relative_path = record.get("relative_path")
        if not isinstance(relative_path, str):
            raise StorageError("文件登记表缺少 relative_path")

        data_root = self.settings.data_dir.resolve()
        path = (data_root / relative_path).resolve()
        if not path.is_relative_to(data_root) or not path.is_file():
            logger.warning("登记文件不存在 file_id=%s path=%s", file_id, relative_path)
            raise AppError(404, FILE_NOT_FOUND, "未找到该文件")
        return record, path

    def load_image(self, file_id: str) -> np.ndarray:
        _, path = self.resolve_file(file_id)
        image = load_bgr_image(path)
        if image is None:
            logger.warning("图像解码失败 file_id=%s", file_id)
            raise AppError(
                422,
                IMAGE_DECODE_FAILED,
                "图片无法解码，可能已损坏",
                details={"file_id": file_id},
            )
        return image

    def get_image_asset(self, kit_id: str, image_id: str) -> dict[str, Any] | None:
        canonical = self.kit_service.get(kit_id)["id"]
        return next(
            (
                image
                for image in self.store.list_images(canonical)
                if image.get("id") == image_id
            ),
            None,
        )

    def _rollback_upload(self, kit_id: str, file_id: str, path: Path) -> None:
        for description, action in (
            ("file registry", lambda: self.registry.remove(file_id)),
            ("images.json", lambda: self.store.remove_image(kit_id, file_id)),
            ("image file", lambda: path.unlink(missing_ok=True)),
        ):
            try:
                action()
            except Exception:
                logger.exception("上传回滚失败: %s kit_id=%s file_id=%s", description, kit_id, file_id)
