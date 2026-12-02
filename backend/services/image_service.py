from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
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
from backend.utils.images import (
    inspect_image,
    safe_original_filename,
    to_jpeg_bytes,
)
from backend.utils.time import now_iso, timestamp_slug
from backend.vision.image_ops import load_bgr_image

logger = logging.getLogger(__name__)

# 上传图按用途分目录：标准图与待测图互不干扰，也不改对方的套件引用。
STANDARD_UPLOAD_SUBDIR = "standard/uploads"
DETECTION_UPLOAD_SUBDIR = "detection/uploads"
STANDARD_IMAGE_KIND = "standard_uploaded"
DETECTION_IMAGE_KIND = "detection_uploaded"

# 图片来源：自动标注按它选模型（电脑摄像头拍照走 A 组，其余走 B 组）。
# 历史图片没有该字段，一律按上传处理，行为与加字段前一致。
IMAGE_ORIGIN_UPLOAD = "upload"
IMAGE_ORIGIN_QR = "qr"
IMAGE_ORIGIN_CAMERA = "camera"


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
        # 换标准图时把旧图移入图片回收站；由容器在 ImageTrashService 就绪后绑定，
        # 避免 ImageService 反向依赖回收站服务。
        self.retire_standard_image: Callable[[str, str], Any] | None = None

    def upload_standard_image(
        self,
        kit_id: str,
        *,
        filename: str | None,
        data: bytes,
        origin: str = IMAGE_ORIGIN_UPLOAD,
    ) -> dict[str, Any]:
        """保存标准图并设为套件标准图。

        自动标注任务由 API 层在成功后创建，``ImageService`` 不依赖任务服务。
        ``origin`` 记录来源（本地 / 扫码 / 电脑摄像头），供自动标注选模型。
        """
        kit = self.kit_service.get(kit_id)
        asset, absolute_path, duplicate = self._store_uploaded_image(
            kit["id"],
            filename=filename,
            data=data,
            kind=STANDARD_IMAGE_KIND,
            subdir=STANDARD_UPLOAD_SUBDIR,
            origin=origin,
        )

        # 自动标注任务由 API 层在保存成功后创建；这里只负责图片本身。
        warnings: list[dict[str, str]] = []
        if duplicate:
            logger.info(
                "标准图重复上传，复用已有图片 kit_id=%s file_id=%s",
                kit["id"],
                asset["id"],
            )
            return {
                "image": asset,
                "annotation_job": None,
                "warnings": warnings,
                "duplicate": True,
            }

        try:
            self.replace_standard_image(kit, asset)
        except Exception:
            self._rollback_upload(kit["id"], asset["id"], absolute_path)
            raise

        logger.info(
            "上传标准图 kit_id=%s file_id=%s size=%sx%s",
            kit["id"],
            asset["id"],
            asset["width"],
            asset["height"],
        )
        return {
            "image": asset,
            "annotation_job": None,
            "warnings": warnings,
            "duplicate": False,
        }

    def upload_detection_image(
        self,
        kit_id: str,
        *,
        filename: str | None,
        data: bytes,
        origin: str = IMAGE_ORIGIN_UPLOAD,
    ) -> dict[str, Any]:
        """待测板上传：只登记套件图片，不触碰 ``standard_image`` / ``standard_template``。"""

        kit = self.kit_service.get(kit_id)
        asset, _, duplicate = self._store_uploaded_image(
            kit["id"],
            filename=filename,
            data=data,
            kind=DETECTION_IMAGE_KIND,
            subdir=DETECTION_UPLOAD_SUBDIR,
            origin=origin,
        )
        logger.info(
            "上传待测图 kit_id=%s file_id=%s size=%sx%s duplicate=%s",
            kit["id"],
            asset["id"],
            asset["width"],
            asset["height"],
            duplicate,
        )
        return {"image": asset, "duplicate": duplicate}

    def replace_standard_image(
        self, kit: dict[str, Any], asset: dict[str, Any]
    ) -> dict[str, int]:
        """换标准图：清掉上一张的派生数据、设新图，再把旧图移入图片回收站。

        上传、直传都走这里，避免有一处漏清或漏移。
        旧图移入回收站失败只记日志，不回滚已经完成的新图切换。
        """

        previous_id = (kit.get("standard_image") or {}).get("id")
        removed = self.purge_standard_derivatives(kit["id"])
        self.kit_service.set_standard_image(kit, asset)
        if any(removed.values()):
            logger.info(
                "换标准图已清理旧派生数据 kit_id=%s annotations=%s "
                "preparations=%s files=%s model_results=%s",
                kit["id"],
                removed["annotations"],
                removed["preparations"],
                removed["files"],
                removed["model_results"],
            )
        if (
            self.retire_standard_image is not None
            and isinstance(previous_id, str)
            and previous_id != asset.get("id")
        ):
            try:
                self.retire_standard_image(kit["id"], previous_id)
            except Exception:
                logger.exception(
                    "旧标准图移入图片回收站失败 kit_id=%s file_id=%s",
                    kit["id"],
                    previous_id,
                )
        return removed

    def purge_standard_derivatives(self, kit_id: str) -> dict[str, int]:
        """清掉当前标准图派生出来的板面处理、矫正图、标注与模型结果。

        标准模板由调用方随后置空（``set_standard_image`` 负责）。旧标准图
        本身是输入不是派生数据，不在这里删，由调用方移入图片回收站；检测
        记录属于历史，也不在这里删。
        """

        kit = self.kit_service.get(kit_id)
        standard_id = (kit.get("standard_image") or {}).get("id")
        template = kit.get("standard_template") or {}
        template_rectified = template.get("rectified_image_id")

        preparations = self.store.list_preparations(kit["id"])
        related = [
            record
            for record in preparations
            if standard_id and record.get("source_image_id") == standard_id
        ]
        if not related and not isinstance(template_rectified, str):
            return {
                "annotations": 0,
                "preparations": 0,
                "files": 0,
                "model_results": 0,
            }

        related_ids = {record.get("id") for record in related}
        kept_preparations = [
            record
            for record in preparations
            if record.get("id") not in related_ids
        ]

        derived_image_ids: set[str] = set()
        if isinstance(standard_id, str):
            derived_image_ids.add(standard_id)
        for record in related:
            rectified_id = record.get("rectified_image_id")
            if isinstance(rectified_id, str):
                derived_image_ids.add(rectified_id)
        if isinstance(template_rectified, str):
            derived_image_ids.add(template_rectified)

        annotations = self.store.list_annotations(kit["id"])
        kept_annotations = [
            record
            for record in annotations
            if record.get("image_id") not in derived_image_ids
        ]

        # 先写元数据再删文件：中途失败最多留下无引用的文件，不会留下悬空记录。
        if len(kept_annotations) != len(annotations):
            self.store.save_annotations(kit["id"], kept_annotations)
        if related:
            self.store.save_preparations(kit["id"], kept_preparations)
        model_results = self._remove_model_results(
            kit["id"], sorted(derived_image_ids)
        )

        # 矫正图是派生文件；套件图片列表里的用户图一律不碰。
        user_image_ids = {
            image.get("id") for image in self.store.list_images(kit["id"])
        }
        files = 0
        for image_id in sorted(derived_image_ids - user_image_ids):
            if self.registry.get(image_id) is None:
                continue
            self._remove_registered_file(image_id)
            files += 1

        return {
            "annotations": len(annotations) - len(kept_annotations),
            "preparations": len(related),
            "files": files,
            "model_results": model_results,
        }

    def _store_uploaded_image(
        self,
        kit_id: str,
        *,
        filename: str | None,
        data: bytes,
        kind: str,
        subdir: str,
        origin: str = IMAGE_ORIGIN_UPLOAD,
    ) -> tuple[dict[str, Any], Path, bool]:
        """校验、落盘并登记一张上传图，失败时回滚已写入的部分。

        同套件同用途的图按落盘内容 SHA-256 去重：命中时直接返回已有图片，
        不写新文件，第三个返回值为 ``True``。
        """

        decoded = inspect_image(data, self.settings.max_image_pixels)
        # HEIC 手机原图 OpenCV 读不了，落盘前统一转 JPEG，分辨率不变。
        payload = to_jpeg_bytes(data) if decoded.transcode_to_jpeg else data

        content_sha256 = hashlib.sha256(payload).hexdigest()
        existing = self._find_duplicate(
            kit_id, kind=kind, content_sha256=content_sha256
        )
        if existing is not None:
            logger.info(
                "套件内重复上传，复用已有图片 kit_id=%s file_id=%s kind=%s",
                kit_id,
                existing.get("id"),
                kind,
            )
            return existing, Path(), True

        file_id = str(uuid4())
        timestamp = now_iso()
        stored_name = (
            f"upload_{timestamp_slug(timestamp)}_{file_id[:8]}{decoded.extension}"
        )
        relative_path = f"kits/{kit_id}/{subdir}/{stored_name}"
        absolute_path = self.settings.data_dir / relative_path

        self.store.write_image_bytes(kit_id, stored_name, payload, subdir=subdir)

        asset = {
            "id": file_id,
            "kind": kind,
            # 来源不影响落盘内容，只用于自动标注选模型；旧记录没有该字段。
            "origin": origin,
            "original_filename": safe_original_filename(filename),
            "content_type": decoded.content_type,
            "width": decoded.width,
            "height": decoded.height,
            "relative_url": f"/api/v1/files/{file_id}",
            "created_at": timestamp,
            "size_bytes": len(payload),
            "source_format": decoded.image_format,
            # 套件内去重用；旧记录没有该字段，视为不参与去重。
            "content_sha256": content_sha256,
        }
        record = {
            "file_id": file_id,
            "kit_id": kit_id,
            "relative_path": relative_path,
            "content_type": decoded.content_type,
            "original_filename": asset["original_filename"],
            "created_at": timestamp,
        }

        try:
            self.registry.register(record)
            self.store.add_image(kit_id, asset)
        except Exception:
            self._rollback_upload(kit_id, file_id, absolute_path)
            raise

        return asset, absolute_path, False

    def _find_duplicate(
        self, kit_id: str, *, kind: str, content_sha256: str
    ) -> dict[str, Any] | None:
        """同套件、同用途、同内容的图片；跨用途（标准/待测）不算重复。"""

        for image in self.store.list_images(kit_id):
            if (
                image.get("kind") == kind
                and image.get("content_sha256") == content_sha256
            ):
                return image
        return None

    def list_images(
        self, kit_id: str, *, limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], int]:
        kit = self.kit_service.get(kit_id)
        images = self.store.list_images(kit["id"])
        return images[offset : offset + limit], len(images)

    def detach_image(self, kit_id: str, image_id: str) -> dict[str, Any]:
        """把一张图片从套件摘除，返回移动文件所需信息；不删除原图。

        用于"删除图片"的回收站语义：清理该图的标注、板面处理记录、
        派生矫正图与套件引用，原图由调用方移入图片回收站。
        调用方负责已发布套件的编辑锁（标准图）与任务空闲检查。
        """

        kit = self.kit_service.get(kit_id)
        asset = self.get_image_asset(kit["id"], image_id)
        if asset is None:
            raise AppError(404, FILE_NOT_FOUND, "未找到该套件的图片")

        registry_record = self.registry.get(image_id)
        relative_path = (registry_record or {}).get("relative_path")
        if not isinstance(relative_path, str):
            raise AppError(404, FILE_NOT_FOUND, "图片文件登记缺失")
        data_root = self.settings.data_dir.resolve()
        source_path = (data_root / relative_path).resolve()
        if not source_path.is_relative_to(data_root) or not source_path.is_file():
            raise AppError(404, FILE_NOT_FOUND, "图片文件已丢失")

        annotations = self.store.list_annotations(kit["id"])
        kept_annotations = [
            record for record in annotations if record.get("image_id") != image_id
        ]
        preparations = self.store.list_preparations(kit["id"])
        related_preparations = [
            record
            for record in preparations
            if record.get("source_image_id") == image_id
        ]
        kept_preparations = [
            record
            for record in preparations
            if record.get("source_image_id") != image_id
        ]
        is_standard = (kit.get("standard_image") or {}).get("id") == image_id

        # 先写元数据，再删派生文件：中途失败最多留下无引用的文件，不会留下悬空记录。
        if len(kept_annotations) != len(annotations):
            self.store.save_annotations(kit["id"], kept_annotations)
        if related_preparations:
            self.store.save_preparations(kit["id"], kept_preparations)

        # 模型结果快照跟随图片一起失效；模板矫正图也一并清掉。
        related_image_ids = [image_id]
        for preparation in related_preparations:
            rectified_id = preparation.get("rectified_image_id")
            if isinstance(rectified_id, str):
                related_image_ids.append(rectified_id)
        self._remove_model_results(kit["id"], related_image_ids)

        self.store.remove_image(kit["id"], image_id)
        if is_standard:
            kit["standard_image"] = None
            kit["standard_template"] = None
            kit["status"] = "draft"
            kit["updated_at"] = now_iso()
            self.store.save(kit)

        for preparation in related_preparations:
            rectified_id = preparation.get("rectified_image_id")
            if isinstance(rectified_id, str):
                self._remove_registered_file(rectified_id)

        removed_annotations = len(annotations) - len(kept_annotations)
        logger.info(
            "图片移出套件 kit_id=%s file_id=%s standard=%s annotations=%s preparations=%s",
            kit["id"],
            image_id,
            is_standard,
            removed_annotations,
            len(related_preparations),
        )
        return {
            "asset": asset,
            "source_path": source_path,
            "registry_record": registry_record,
            "was_standard": is_standard,
            "removed_annotations": removed_annotations,
            "removed_preparations": len(related_preparations),
        }

    def _remove_model_results(self, kit_id: str, image_ids: list[str]) -> int:
        """删除这些图片的模型结果快照；返回删除条目数。"""

        entries = self.store.list_model_results(kit_id)
        removed = 0
        for image_id in image_ids:
            entry = entries.pop(image_id, None)
            if entry is None:
                continue
            file_id = entry.get("file_id")
            if isinstance(file_id, str):
                self._remove_registered_file(file_id)
            removed += 1
        if removed:
            self.store.save_model_results(kit_id, entries)
        return removed

    def _remove_registered_file(self, file_id: str) -> None:
        """删除登记表条目和磁盘文件；文件删不掉只记日志，避免残留记录指向空文件。"""

        record = self.registry.get(file_id)
        self.registry.remove(file_id)
        relative_path = (record or {}).get("relative_path")
        if not isinstance(relative_path, str):
            return
        data_root = self.settings.data_dir.resolve()
        path = (data_root / relative_path).resolve()
        if not path.is_relative_to(data_root):
            logger.warning("拒绝删除数据目录外的文件 file_id=%s path=%s", file_id, relative_path)
            return
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.exception("删除文件失败 file_id=%s path=%s", file_id, relative_path)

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

    def register_adopted_image(
        self,
        kit_id: str,
        *,
        relative_path: str,
        asset: dict[str, Any],
        previous_record: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """登记一张已移动到套件目录的图片（本方法不搬文件）。

        用于未分配池分配：文件先由调用方移入套件目录，这里只负责更新
        文件登记与 ``images.json``。失败时把文件登记恢复成 ``previous_record``，
        让调用方能把文件移回并保持未分配池一致。
        """

        kit = self.kit_service.get(kit_id)
        record = {
            "file_id": asset["id"],
            "kit_id": kit["id"],
            "relative_path": relative_path,
            "content_type": asset["content_type"],
            "original_filename": asset["original_filename"],
            "created_at": asset["created_at"],
        }
        try:
            self.registry.register(record)
            self.store.add_image(kit["id"], asset)
        except Exception:
            if previous_record is not None:
                self.registry.register(previous_record)
            else:
                self.registry.remove(asset["id"])
            raise
        return asset

    def unregister_adopted_image(
        self,
        kit_id: str,
        file_id: str,
        previous_record: dict[str, Any] | None,
    ) -> None:
        """分配回滚：撤销 ``register_adopted_image`` 的登记，文件搬回由调用方负责。"""

        self.store.remove_image(kit_id, file_id)
        if previous_record is not None:
            self.registry.register(previous_record)
        else:
            self.registry.remove(file_id)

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
