from __future__ import annotations

import hashlib
import logging
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from backend.config.settings import Settings
from backend.core.errors import (
    VALIDATION_ERROR,
    AppError,
)
from backend.services.image_service import (
    DETECTION_IMAGE_KIND,
    DETECTION_UPLOAD_SUBDIR,
    STANDARD_IMAGE_KIND,
    STANDARD_UPLOAD_SUBDIR,
    ImageService,
)
from backend.services.kit_service import KitService
from backend.storage.file_registry import FileRegistry
from backend.storage.inbox_store import InboxStore
from backend.utils.images import (
    inspect_image,
    make_thumbnail_bytes,
    safe_original_filename,
    to_jpeg_bytes,
)
from backend.utils.time import now_iso, timestamp_slug

logger = logging.getLogger(__name__)

INBOX_IMAGE_NOT_FOUND = "inbox_image_not_found"
ROLE_STANDARD = "standard"
ROLE_DETECTION = "detection"
VALID_ROLES = frozenset({ROLE_STANDARD, ROLE_DETECTION})


class InboxService:
    """未分配池：手机拍完先进这里，电脑端挑图后再归入套件。

    图片物理放在 ``data/inbox/``，与套件目录无关；分配时移动文件并把
    ``file_registry.json`` 的 ``kit_id`` 从 ``None`` 改成目标套件。
    """

    def __init__(
        self,
        settings: Settings,
        store: InboxStore,
        registry: FileRegistry,
        image_service: ImageService,
        kit_service: KitService,
    ) -> None:
        self.settings = settings
        self.store = store
        self.registry = registry
        self.image_service = image_service
        self.kit_service = kit_service

    # ---------------- 上传与查询 ----------------

    def upload(
        self,
        *,
        filename: str | None,
        data: bytes,
        intended_role: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """接收一张手机原图：校验、必要时转码、落盘并进未分配池。

        返回 ``(图片, 是否重复)``。同一份内容已经在池里时不新建文件，
        直接复用既有记录——手机重复点上传、断网重试都会走到这里。
        去重只看未分配池：图已分配进套件后池里没有记录，重新上传会照常新建。
        """

        self.purge_expired()
        role = self._validate_role(intended_role, allow_none=True)

        decoded = inspect_image(data, self.settings.max_image_pixels)
        payload = to_jpeg_bytes(data) if decoded.transcode_to_jpeg else data

        content_sha256 = hashlib.sha256(payload).hexdigest()
        existing = self.store.find_by_content_hash(content_sha256)
        if existing is not None:
            logger.info(
                "未分配池重复上传，复用已有图片 file_id=%s bytes=%s",
                existing["file_id"],
                len(payload),
            )
            return self._to_public(existing), True

        file_id = str(uuid4())
        timestamp = now_iso()
        stored_name = (
            f"inbox_{timestamp_slug(timestamp)}_{file_id[:8]}{decoded.extension}"
        )
        relative_path = f"inbox/images/{stored_name}"
        registry_record = {
            "file_id": file_id,
            "kit_id": None,
            "relative_path": relative_path,
            "content_type": decoded.content_type,
            "original_filename": safe_original_filename(filename),
            "created_at": timestamp,
        }
        index_record = {
            "file_id": file_id,
            "stored_name": stored_name,
            "original_filename": registry_record["original_filename"],
            "source_format": decoded.image_format,
            "content_type": decoded.content_type,
            "width": decoded.width,
            "height": decoded.height,
            "size_bytes": len(payload),
            "intended_role": role,
            "content_sha256": content_sha256,
            "uploaded_at": timestamp,
        }

        image_path = self.store.write_image(stored_name, payload)
        try:
            self.store.write_thumbnail(file_id, make_thumbnail_bytes(payload))
            self.registry.register(registry_record)
            self.store.add(index_record)
        except Exception:
            self._discard(file_id, image_path)
            raise

        logger.info(
            "未分配池上传 file_id=%s format=%s size=%sx%s bytes=%s role=%s",
            file_id,
            decoded.image_format,
            decoded.width,
            decoded.height,
            len(payload),
            role,
        )
        return self._to_public(index_record), False

    def list_images(
        self,
        *,
        limit: int,
        offset: int,
        role: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        self.purge_expired()
        wanted = self._validate_role(role, allow_none=True)
        records = list(self.store.list_all().values())
        if wanted is not None:
            records = [r for r in records if r.get("intended_role") == wanted]
        records.sort(key=lambda r: r.get("uploaded_at", ""), reverse=True)
        return [
            self._to_public(record) for record in records[offset : offset + limit]
        ], len(records)

    def thumbnail_path(self, file_id: str) -> Path:
        self._require(file_id)
        path = self.store.thumbnail_path(file_id)
        if not path.is_file():
            raise AppError(404, INBOX_IMAGE_NOT_FOUND, "该图片没有缩略图")
        return path

    def original_path(self, file_id: str) -> Path:
        record = self._require(file_id)
        path = self.store.image_path(record["stored_name"])
        if not path.is_file():
            logger.warning("未分配池图片文件缺失 file_id=%s path=%s", file_id, path)
            raise AppError(404, INBOX_IMAGE_NOT_FOUND, "图片文件已丢失")
        return path

    def delete(self, file_id: str) -> None:
        record = self.store.get(file_id)
        if record is None:
            raise AppError(404, INBOX_IMAGE_NOT_FOUND, "未分配池中没有该图片")
        self._discard(file_id, self.store.image_path(record["stored_name"]))
        logger.info("未分配池删除 file_id=%s", file_id)

    # ---------------- 分配 ----------------

    def assign(
        self, kit_id: str, *, image_ids: list[str], role: str
    ) -> dict[str, Any]:
        """把未分配图移入套件；``standard`` 只能一张，``detection`` 可多张。"""

        self.purge_expired()
        target_role = self._validate_role(role, allow_none=False)
        unique_ids = list(dict.fromkeys(image_ids))
        if not unique_ids:
            raise AppError(422, VALIDATION_ERROR, "至少选择一张图片")
        if target_role == ROLE_STANDARD and len(unique_ids) != 1:
            raise AppError(
                422, VALIDATION_ERROR, "标准图一次只能分配一张"
            )

        kit = self.kit_service.get(kit_id)
        # 分配会把图片移进套件，标准图与待测图都属于改动套件内容。
        self.kit_service.assert_editable(
            kit,
            action="更换标准图" if target_role == ROLE_STANDARD else "新增待测图片",
        )
        records = [self._require(file_id) for file_id in unique_ids]

        subdir = (
            STANDARD_UPLOAD_SUBDIR
            if target_role == ROLE_STANDARD
            else DETECTION_UPLOAD_SUBDIR
        )
        kind = (
            STANDARD_IMAGE_KIND
            if target_role == ROLE_STANDARD
            else DETECTION_IMAGE_KIND
        )

        moved: list[dict[str, Any]] = []
        assets: list[dict[str, Any]] = []
        try:
            for record in records:
                moved.append(self._move_into_kit(kit["id"], record, subdir, kind))
                assets.append(moved[-1]["asset"])
        except Exception:
            self._rollback_assign(kit["id"], moved)
            raise

        if target_role == ROLE_STANDARD:
            self.kit_service.set_standard_image(kit, assets[0])

        logger.info(
            "未分配池分配 kit_id=%s role=%s files=%s",
            kit["id"],
            target_role,
            [asset["id"] for asset in assets],
        )
        return {"role": target_role, "images": assets, "warnings": []}

    # ---------------- 退回 ----------------

    def return_from_kit(self, kit_id: str, image_id: str) -> dict[str, Any]:
        """把套件图片退回未分配池，作为"删除图片"的可逆语义。

        原图从套件目录移回 ``data/inbox/images/``，重建缩略图与索引，
        ``uploaded_at`` 重置为退回时刻，未分配池的 7 天保留从退回时重新计时。
        套件侧的标注、板面处理记录和派生矫正图由
        :meth:`ImageService.detach_image` 清理。
        """

        self.purge_expired()
        detached = self.image_service.detach_image(kit_id, image_id)
        asset = detached["asset"]
        source_path: Path = detached["source_path"]
        file_id = str(asset["id"])

        timestamp = now_iso()
        extension = source_path.suffix or ".jpg"
        stored_name = (
            f"inbox_{timestamp_slug(timestamp)}_{file_id[:8]}{extension}"
        )
        relative_path = f"inbox/images/{stored_name}"
        destination = self.store.image_path(stored_name)
        registry_record = {
            "file_id": file_id,
            "kit_id": None,
            "relative_path": relative_path,
            "content_type": asset.get("content_type"),
            "original_filename": asset.get("original_filename"),
            "created_at": timestamp,
        }
        index_record = {
            "file_id": file_id,
            "stored_name": stored_name,
            "original_filename": asset.get("original_filename"),
            "source_format": asset.get("source_format"),
            "content_type": asset.get("content_type"),
            "width": asset.get("width"),
            "height": asset.get("height"),
            "size_bytes": asset.get("size_bytes") or source_path.stat().st_size,
            "intended_role": self._role_from_kind(asset.get("kind")),
            "uploaded_at": timestamp,
        }

        shutil.move(str(source_path), str(destination))
        try:
            content = destination.read_bytes()
            # 退回池子的图也要参与去重，否则同一张图退回后再上传会变成两条。
            index_record["content_sha256"] = hashlib.sha256(content).hexdigest()
            self.store.write_thumbnail(file_id, make_thumbnail_bytes(content))
            self.registry.register(registry_record)
            self.store.add(index_record)
        except Exception:
            # 回滚：文件移回套件目录，恢复原登记，清掉刚写的索引与缩略图。
            self.store.remove(file_id)
            self.store.thumbnail_path(file_id).unlink(missing_ok=True)
            shutil.move(str(destination), str(source_path))
            previous = detached["registry_record"]
            if previous is not None:
                self.registry.register(previous)
            raise

        logger.info(
            "图片退回未分配池 kit_id=%s file_id=%s standard=%s",
            kit_id,
            file_id,
            detached["was_standard"],
        )
        return {
            "deleted": True,
            "returned_to_inbox": True,
            "kit_id": kit_id,
            "image_id": file_id,
            "was_standard": detached["was_standard"],
            "removed_annotations": detached["removed_annotations"],
            "removed_preparations": detached["removed_preparations"],
            "inbox_image": self._to_public(index_record),
        }

    @staticmethod
    def _role_from_kind(kind: Any) -> str | None:
        """退回池子后按原用途给出建议角色，用户仍可在分配时改选。"""

        if kind == STANDARD_IMAGE_KIND:
            return ROLE_STANDARD
        if kind == DETECTION_IMAGE_KIND:
            return ROLE_DETECTION
        return None

    # ---------------- 清理 ----------------

    def purge_expired(self) -> int:
        """删除超过保留期的未分配图；每次读写入口调用一次即可。"""

        days = self.settings.inbox_retention_days
        if days <= 0:
            return 0
        cutoff = datetime.now().astimezone() - timedelta(days=days)
        records = self.store.list_all()
        expired = {
            file_id: record
            for file_id, record in records.items()
            if self._is_expired(record, cutoff)
        }
        if not expired:
            return 0

        for file_id, record in expired.items():
            self._discard(file_id, self.store.image_path(record["stored_name"]))
        self.store.keep_only(set(records) - set(expired))
        logger.info(
            "未分配池清理超期图片 %s 张（保留 %s 天）", len(expired), days
        )
        return len(expired)

    @staticmethod
    def _is_expired(record: dict[str, Any], cutoff: datetime) -> bool:
        uploaded_at = record.get("uploaded_at")
        if not isinstance(uploaded_at, str):
            return False
        try:
            parsed = datetime.fromisoformat(uploaded_at)
        except ValueError:
            return False
        if parsed.tzinfo is None:
            parsed = parsed.astimezone()
        return parsed < cutoff

    # ---------------- 内部 ----------------

    def _move_into_kit(
        self,
        kit_id: str,
        record: dict[str, Any],
        subdir: str,
        kind: str,
    ) -> dict[str, Any]:
        file_id = record["file_id"]
        source_path = self.store.image_path(record["stored_name"])
        if not source_path.is_file():
            raise AppError(404, INBOX_IMAGE_NOT_FOUND, "图片文件已丢失")

        extension = ".png" if record["content_type"] == "image/png" else ".jpg"
        stored_name = (
            f"upload_{timestamp_slug(record['uploaded_at'])}_{file_id[:8]}"
            f"{extension}"
        )
        relative_path = f"kits/{kit_id}/{subdir}/{stored_name}"
        destination = self.settings.data_dir / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)

        previous_record = self.registry.get(file_id)
        shutil.move(str(source_path), str(destination))

        asset = {
            "id": file_id,
            "kind": kind,
            "original_filename": record["original_filename"],
            "content_type": record["content_type"],
            "width": record["width"],
            "height": record["height"],
            "relative_url": f"/api/v1/files/{file_id}",
            "created_at": record["uploaded_at"],
            "size_bytes": record["size_bytes"],
            "source_format": record["source_format"],
        }
        try:
            self.image_service.register_adopted_image(
                kit_id,
                relative_path=relative_path,
                asset=asset,
                previous_record=previous_record,
            )
        except Exception:
            shutil.move(str(destination), str(source_path))
            raise

        self.store.remove(file_id)
        thumbnail = self.store.thumbnail_path(file_id)
        try:
            thumbnail.unlink(missing_ok=True)
        except OSError:
            logger.warning("未分配池缩略图删除失败 file_id=%s", file_id)

        return {
            "file_id": file_id,
            "source_path": source_path,
            "destination": destination,
            "previous_record": previous_record,
            "index_record": record,
            "asset": asset,
        }

    def _rollback_assign(
        self, kit_id: str, moved: list[dict[str, Any]]
    ) -> None:
        for item in reversed(moved):
            file_id = item["file_id"]
            try:
                self.image_service.unregister_adopted_image(
                    kit_id, file_id, item["previous_record"]
                )
            except Exception:
                logger.exception("分配回滚：撤销图片登记失败 file_id=%s", file_id)
            try:
                shutil.move(
                    str(item["destination"]), str(item["source_path"])
                )
            except Exception:
                logger.exception("分配回滚：移动文件回未分配池失败 file_id=%s", file_id)
            try:
                self.store.add(item["index_record"])
            except Exception:
                logger.exception("分配回滚：恢复索引失败 file_id=%s", file_id)

    def _discard(self, file_id: str, image_path: Path) -> None:
        """删除索引、登记、原图与缩略图；单步失败只记日志，不阻断其他清理。"""

        for description, action in (
            ("index", lambda: self.store.remove(file_id)),
            ("file registry", lambda: self.registry.remove(file_id)),
            ("image file", lambda: image_path.unlink(missing_ok=True)),
            (
                "thumbnail",
                lambda: self.store.thumbnail_path(file_id).unlink(missing_ok=True),
            ),
        ):
            try:
                action()
            except Exception:
                logger.exception("未分配池清理失败: %s file_id=%s", description, file_id)

    def _require(self, file_id: str) -> dict[str, Any]:
        record = self.store.get(file_id)
        if record is None:
            raise AppError(404, INBOX_IMAGE_NOT_FOUND, "未分配池中没有该图片")
        return record

    @staticmethod
    def _validate_role(role: str | None, *, allow_none: bool) -> str | None:
        if role is None:
            if allow_none:
                return None
            raise AppError(422, VALIDATION_ERROR, "role 不能为空")
        normalized = role.strip().lower()
        if normalized not in VALID_ROLES:
            raise AppError(
                422,
                VALIDATION_ERROR,
                "role 只能是 standard 或 detection",
                details={"role": role},
            )
        return normalized

    @staticmethod
    def _to_public(record: dict[str, Any]) -> dict[str, Any]:
        file_id = record["file_id"]
        return {
            "file_id": file_id,
            "relative_url": f"/api/v1/files/{file_id}",
            "thumbnail_url": f"/api/v1/inbox/images/{file_id}/thumbnail",
            "original_filename": record["original_filename"],
            "source_format": record["source_format"],
            "content_type": record["content_type"],
            "width": record["width"],
            "height": record["height"],
            "size_bytes": record["size_bytes"],
            "intended_role": record.get("intended_role"),
            "uploaded_at": record["uploaded_at"],
        }
