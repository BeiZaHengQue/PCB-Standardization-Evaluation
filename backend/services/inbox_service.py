from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from backend.config.settings import INBOX_POOL_ROLES, Settings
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
from backend.storage.json_store import JsonFile
from backend.utils.images import (
    inspect_image,
    make_thumbnail_bytes,
    safe_original_filename,
    to_jpeg_bytes,
)
from backend.utils.time import now_iso, timestamp_slug

logger = logging.getLogger(__name__)

INBOX_IMAGE_NOT_FOUND = "inbox_image_not_found"
INBOX_ROLE_MISMATCH = "inbox_role_mismatch"
ROLE_STANDARD = "standard"
ROLE_DETECTION = "detection"
VALID_ROLES = frozenset({ROLE_STANDARD, ROLE_DETECTION})


class InboxService:
    """未分配池：手机拍完先进这里，电脑端挑图后再归入套件。

    标准图与待测图是两个**物理池**（``data/inbox/standard``、
    ``data/inbox/detection``），上传时选定的角色决定落到哪个池，之后不允许
    在池之间搬动。去重、列表、超期清理、退回都按池进行；分配时只能从与
    目标角色相同的池里取图。
    """

    def __init__(
        self,
        settings: Settings,
        stores: Mapping[str, InboxStore],
        registry: FileRegistry,
        image_service: ImageService,
        kit_service: KitService,
    ) -> None:
        self.settings = settings
        self.stores = dict(stores)
        for role in INBOX_POOL_ROLES:
            if role not in self.stores:
                raise ValueError(f"缺少 {role} 未分配池")
        self.registry = registry
        self.image_service = image_service
        self.kit_service = kit_service
        self.migrate_legacy_pool()

    # ---------------- 上传与查询 ----------------

    def upload(
        self,
        *,
        filename: str | None,
        data: bytes,
        role: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """接收一张手机原图：校验、必要时转码、落盘并进对应未分配池。

        ``role`` 必填（``standard`` / ``detection``），决定进哪个物理池。
        返回 ``(图片, 是否重复)``。同一份内容已经在**该池**里时不新建文件，
        直接复用既有记录——手机重复点上传、断网重试都会走到这里。
        同一内容分别传进两个池会各存一条，去重范围就是池本身。
        """

        self.purge_expired()
        target_role = self._validate_role(role, allow_none=False)
        store = self.stores[target_role]

        decoded = inspect_image(data, self.settings.max_image_pixels)
        payload = to_jpeg_bytes(data) if decoded.transcode_to_jpeg else data

        content_sha256 = hashlib.sha256(payload).hexdigest()
        existing = store.find_by_content_hash(content_sha256)
        if existing is not None:
            logger.info(
                "未分配池重复上传，复用已有图片 pool=%s file_id=%s bytes=%s",
                target_role,
                existing["file_id"],
                len(payload),
            )
            return self._to_public(existing), True

        file_id = str(uuid4())
        timestamp = now_iso()
        stored_name = (
            f"inbox_{timestamp_slug(timestamp)}_{file_id[:8]}{decoded.extension}"
        )
        relative_path = f"inbox/{target_role}/images/{stored_name}"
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
            "intended_role": target_role,
            "content_sha256": content_sha256,
            "uploaded_at": timestamp,
        }

        image_path = store.write_image(stored_name, payload)
        try:
            store.write_thumbnail(file_id, make_thumbnail_bytes(payload))
            self.registry.register(registry_record)
            store.add(index_record)
        except Exception:
            self._discard(store, file_id, image_path)
            raise

        logger.info(
            "未分配池上传 pool=%s file_id=%s format=%s size=%sx%s bytes=%s",
            target_role,
            file_id,
            decoded.image_format,
            decoded.width,
            decoded.height,
            len(payload),
        )
        return self._to_public(index_record), False

    def list_images(
        self,
        *,
        limit: int,
        offset: int,
        role: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """按上传时间倒序列出；``role`` 为空时两个池合并排序。"""

        self.purge_expired()
        wanted = self._validate_role(role, allow_none=True)
        roles = (wanted,) if wanted is not None else INBOX_POOL_ROLES
        records: list[dict[str, Any]] = []
        for pool_role in roles:
            for record in self.stores[pool_role].list_all().values():
                records.append({**record, "intended_role": pool_role})
        records.sort(key=lambda r: r.get("uploaded_at", ""), reverse=True)
        return [
            self._to_public(record) for record in records[offset : offset + limit]
        ], len(records)

    def thumbnail_path(self, file_id: str) -> Path:
        store, _ = self._locate(file_id)
        path = store.thumbnail_path(file_id)
        if not path.is_file():
            raise AppError(404, INBOX_IMAGE_NOT_FOUND, "该图片没有缩略图")
        return path

    def original_path(self, file_id: str) -> Path:
        store, record = self._locate(file_id)
        path = store.image_path(record["stored_name"])
        if not path.is_file():
            logger.warning("未分配池图片文件缺失 file_id=%s path=%s", file_id, path)
            raise AppError(404, INBOX_IMAGE_NOT_FOUND, "图片文件已丢失")
        return path

    def delete(self, file_id: str) -> None:
        store, record = self._locate(file_id)
        self._discard(store, file_id, store.image_path(record["stored_name"]))
        logger.info("未分配池删除 pool=%s file_id=%s", store.role, file_id)

    # ---------------- 检测入口 ----------------

    def assert_detectable(self, file_ids: list[str]) -> None:
        """批量检测前的轻校验：只读池记录与磁盘文件，不改任何状态。

        整批先查一遍，任一张不合法就整批拒绝，避免"前几张任务已经排队、
        后面那张才报错"的半提交状态。``details.file_id`` 指认是哪一张。
        """

        for file_id in file_ids:
            try:
                store, record = self._require(file_id, role=ROLE_DETECTION)
                if not store.image_path(record["stored_name"]).is_file():
                    logger.warning("未分配池图片文件缺失 file_id=%s", file_id)
                    raise AppError(404, INBOX_IMAGE_NOT_FOUND, "图片文件已丢失")
            except AppError as exc:
                exc.details.setdefault("file_id", file_id)
                raise

    def stage_for_detection(
        self, *, kit_id: str, record_id: str, file_id: str
    ) -> dict[str, Any]:
        """把待测池的一张图复制进检测记录目录，原图留在池子里。

        检测可能一次提交十几张，池里的原图在成功前必须保持不动：这里只复制
        不移动，检测成功后再删池里那张，失败则留着重新提交。返回的
        ``file_id`` 是副本的新文件登记，检测任务用它作为来源图。
        """

        store, record = self._require(file_id, role=ROLE_DETECTION)
        source_path = store.image_path(record["stored_name"])
        if not source_path.is_file():
            logger.warning("未分配池图片文件缺失 file_id=%s", file_id)
            raise AppError(404, INBOX_IMAGE_NOT_FOUND, "图片文件已丢失")

        extension = Path(record["stored_name"]).suffix or ".jpg"
        staged_id = str(uuid4())
        relative_path = (
            f"detection_records/{kit_id}/{record_id}/source{extension}"
        )
        destination = self.settings.data_dir / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_path, destination)

        registry_record = {
            "file_id": staged_id,
            "kit_id": kit_id,
            "relative_path": relative_path,
            "content_type": record["content_type"],
            "original_filename": record["original_filename"],
            "created_at": now_iso(),
        }
        try:
            self.registry.register(registry_record)
        except Exception:
            destination.unlink(missing_ok=True)
            raise

        logger.info(
            "检测来源图就位 kit_id=%s record_id=%s inbox_file_id=%s file_id=%s",
            kit_id,
            record_id,
            file_id,
            staged_id,
        )
        return {
            "file_id": staged_id,
            "relative_path": relative_path,
            "inbox_file_id": record["file_id"],
        }

    def discard_staged(self, staged: dict[str, Any]) -> None:
        """撤销 :meth:`stage_for_detection`：任务没建成或命中重复时用。"""

        file_id = staged.get("file_id")
        relative_path = staged.get("relative_path")
        if isinstance(file_id, str):
            try:
                self.registry.remove(file_id)
            except Exception:
                logger.exception("撤销检测来源图登记失败 file_id=%s", file_id)
        if not isinstance(relative_path, str):
            return
        path = self._unlink_data_file(relative_path)
        if path is None:
            return
        # 记录目录是这次新建的，删完来源图后如果空了就一并去掉。
        try:
            if path.parent.is_dir() and not any(path.parent.iterdir()):
                path.parent.rmdir()
        except OSError:
            logger.warning("记录目录清理失败 path=%s", path.parent)

    def _unlink_data_file(self, relative_path: str) -> Path | None:
        data_root = self.settings.data_dir.resolve()
        path = (data_root / relative_path).resolve()
        if not path.is_relative_to(data_root):
            logger.warning("拒绝删除数据目录外的文件 path=%s", relative_path)
            return None
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.exception("删除文件失败 path=%s", relative_path)
            return None
        return path

    # ---------------- 分配 ----------------

    def assign(
        self, kit_id: str, *, image_ids: list[str], role: str
    ) -> dict[str, Any]:
        """把未分配图移入套件；``standard`` 只能一张，``detection`` 可多张。

        只能从与 ``role`` 相同的池里取图：标准池的图不能按待测图分配，
        反过来也一样。
        """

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
        store = self.stores[target_role]
        records = [
            self._require(file_id, role=target_role)[1] for file_id in unique_ids
        ]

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
                moved.append(
                    self._move_into_kit(store, kit["id"], record, subdir, kind)
                )
                assets.append(moved[-1]["asset"])
        except Exception:
            self._rollback_assign(kit["id"], moved)
            raise

        if target_role == ROLE_STANDARD:
            # 换标准图会连带清掉旧标准图的矫正图、标注与模型结果。
            self.image_service.replace_standard_image(kit, assets[0])

        logger.info(
            "未分配池分配 kit_id=%s role=%s files=%s",
            kit["id"],
            target_role,
            [asset["id"] for asset in assets],
        )
        return {"role": target_role, "images": assets, "warnings": []}

    # ---------------- 退回 ----------------

    def return_from_kit(self, kit_id: str, image_id: str) -> dict[str, Any]:
        """把套件图片退回对应的未分配池，作为"删除图片"的可逆语义。

        标准图回标准池、待测图回待测池，不回错池。原图从套件目录移回
        ``data/inbox/{role}/images/``，重建缩略图与索引，``uploaded_at``
        重置为退回时刻，池的 7 天保留从退回时重新计时。套件侧的标注、
        板面处理记录和派生矫正图由 :meth:`ImageService.detach_image` 清理。
        """

        self.purge_expired()
        detached = self.image_service.detach_image(kit_id, image_id)
        asset = detached["asset"]
        source_path: Path = detached["source_path"]
        file_id = str(asset["id"])
        role = self._role_from_kind(asset.get("kind")) or ROLE_DETECTION
        store = self.stores[role]

        timestamp = now_iso()
        extension = source_path.suffix or ".jpg"
        stored_name = (
            f"inbox_{timestamp_slug(timestamp)}_{file_id[:8]}{extension}"
        )
        relative_path = f"inbox/{role}/images/{stored_name}"
        destination = store.image_path(stored_name)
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
            "intended_role": role,
            "uploaded_at": timestamp,
        }

        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source_path), str(destination))
        try:
            content = destination.read_bytes()
            # 退回池子的图也要参与去重，否则同一张图退回后再上传会变成两条。
            index_record["content_sha256"] = hashlib.sha256(content).hexdigest()
            store.write_thumbnail(file_id, make_thumbnail_bytes(content))
            self.registry.register(registry_record)
            store.add(index_record)
        except Exception:
            # 回滚：文件移回套件目录，恢复原登记，清掉刚写的索引与缩略图。
            store.remove(file_id)
            store.thumbnail_path(file_id).unlink(missing_ok=True)
            shutil.move(str(destination), str(source_path))
            previous = detached["registry_record"]
            if previous is not None:
                self.registry.register(previous)
            raise

        logger.info(
            "图片退回未分配池 kit_id=%s pool=%s file_id=%s standard=%s",
            kit_id,
            role,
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
        """按套件里图片的原用途决定退回哪个池。"""

        if kind == STANDARD_IMAGE_KIND:
            return ROLE_STANDARD
        if kind == DETECTION_IMAGE_KIND:
            return ROLE_DETECTION
        return None

    # ---------------- 清理 ----------------

    def purge_expired(self) -> int:
        """删除超过保留期的未分配图；每次读写入口调用一次即可。

        两个池用同一套保留规则，各自独立清理。
        """

        days = self.settings.inbox_retention_days
        if days <= 0:
            return 0
        cutoff = datetime.now().astimezone() - timedelta(days=days)
        total = 0
        for role in INBOX_POOL_ROLES:
            store = self.stores[role]
            records = store.list_all()
            expired = {
                file_id: record
                for file_id, record in records.items()
                if self._is_expired(record, cutoff)
            }
            if not expired:
                continue
            for file_id, record in expired.items():
                self._discard(store, file_id, store.image_path(record["stored_name"]))
            store.keep_only(set(records) - set(expired))
            total += len(expired)
        if total:
            logger.info(
                "未分配池清理超期图片 %s 张（保留 %s 天，两池同规则）",
                total,
                days,
            )
        return total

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

    # ---------------- 旧池迁移 ----------------

    def migrate_legacy_pool(self) -> int:
        """把旧版单池 ``data/inbox/index.json`` 按角色迁进两个物理池。

        旧记录的 ``intended_role`` 为 null 时归入待测池：检测是高频入口，
        标准图只在建套件时上传一次。迁移逐条进行，失败的条目留在旧索引里
        下次启动重试；全部成功时旧索引改名为 ``index.legacy.json`` 留档。
        """

        legacy_path = self.settings.inbox_index_path
        if not legacy_path.is_file():
            return 0
        try:
            legacy = json.loads(legacy_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.exception("旧未分配池索引读取失败，保留原文件不迁移")
            return 0
        if not isinstance(legacy, dict) or not legacy:
            self._retire_legacy_index(legacy_path)
            return 0

        legacy_images = self.settings.inbox_dir / "images"
        legacy_thumbs = self.settings.inbox_dir / "thumbnails"
        migrated = 0
        remaining: dict[str, Any] = {}
        for file_id, record in legacy.items():
            role = record.get("intended_role")
            if role not in VALID_ROLES:
                role = ROLE_DETECTION
            store = self.stores[role]
            try:
                stored_name = record["stored_name"]
                source = legacy_images / stored_name
                destination = store.image_path(stored_name)
                destination.parent.mkdir(parents=True, exist_ok=True)
                if source.is_file():
                    shutil.move(str(source), str(destination))
                source_thumb = legacy_thumbs / f"{file_id}.jpg"
                if source_thumb.is_file():
                    target_thumb = store.thumbnail_path(file_id)
                    target_thumb.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(source_thumb), str(target_thumb))
                legacy_registry = self.registry.get(file_id)
                if legacy_registry is not None:
                    self.registry.register(
                        {
                            **legacy_registry,
                            "relative_path": f"inbox/{role}/images/{stored_name}",
                        }
                    )
                store.add({**record, "intended_role": role})
                migrated += 1
            except Exception:
                logger.exception("旧未分配池迁移失败 file_id=%s", file_id)
                remaining[file_id] = record

        self._write_legacy_remainder(legacy_path, remaining)
        if migrated:
            logger.info(
                "旧未分配池迁移完成 %s 张（标准池 %s、待测池 %s）",
                migrated,
                sum(1 for r in legacy.values() if r.get("intended_role") == ROLE_STANDARD),
                sum(
                    1
                    for r in legacy.values()
                    if r.get("intended_role") != ROLE_STANDARD
                ),
            )
        return migrated

    def _write_legacy_remainder(
        self, legacy_path: Path, remaining: dict[str, Any]
    ) -> None:
        if remaining:
            JsonFile(legacy_path).write(remaining)
            return
        self._retire_legacy_index(legacy_path)

    def _retire_legacy_index(self, legacy_path: Path) -> None:
        archive = legacy_path.with_name("index.legacy.json")
        try:
            os.replace(legacy_path, archive)
        except OSError:
            logger.exception("旧未分配池索引归档失败 path=%s", legacy_path)

    # ---------------- 内部 ----------------

    def _move_into_kit(
        self,
        store: InboxStore,
        kit_id: str,
        record: dict[str, Any],
        subdir: str,
        kind: str,
    ) -> dict[str, Any]:
        file_id = record["file_id"]
        source_path = store.image_path(record["stored_name"])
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

        store.remove(file_id)
        thumbnail = store.thumbnail_path(file_id)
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
            "store": store,
        }

    def _rollback_assign(
        self, kit_id: str, moved: list[dict[str, Any]]
    ) -> None:
        for item in reversed(moved):
            file_id = item["file_id"]
            store: InboxStore = item["store"]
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
                store.add(item["index_record"])
            except Exception:
                logger.exception("分配回滚：恢复索引失败 file_id=%s", file_id)

    def _discard(self, store: InboxStore, file_id: str, image_path: Path) -> None:
        """删除索引、登记、原图与缩略图；单步失败只记日志，不阻断其他清理。"""

        for description, action in (
            ("index", lambda: store.remove(file_id)),
            ("file registry", lambda: self.registry.remove(file_id)),
            ("image file", lambda: image_path.unlink(missing_ok=True)),
            (
                "thumbnail",
                lambda: store.thumbnail_path(file_id).unlink(missing_ok=True),
            ),
        ):
            try:
                action()
            except Exception:
                logger.exception("未分配池清理失败: %s file_id=%s", description, file_id)

    def _locate(self, file_id: str) -> tuple[InboxStore, dict[str, Any]]:
        """按 file_id 找到所在池与索引记录。"""

        for role in INBOX_POOL_ROLES:
            store = self.stores[role]
            record = store.get(file_id)
            if record is not None:
                return store, record
        raise AppError(404, INBOX_IMAGE_NOT_FOUND, "未分配池中没有该图片")

    def _require(
        self, file_id: str, *, role: str | None = None
    ) -> tuple[InboxStore, dict[str, Any]]:
        """取图；指定 ``role`` 时只接受该池的图，并区分“不存在”和“在另一个池”。"""

        if role is None:
            return self._locate(file_id)
        store = self.stores[role]
        record = store.get(file_id)
        if record is not None:
            return store, record
        for other in INBOX_POOL_ROLES:
            if other == role:
                continue
            if self.stores[other].get(file_id) is not None:
                raise AppError(
                    422,
                    INBOX_ROLE_MISMATCH,
                    f"该图片在{'标准' if other == ROLE_STANDARD else '待测'}池，"
                    f"不能按{'标准' if role == ROLE_STANDARD else '待测'}图分配",
                    details={"file_id": file_id, "inbox_role": other, "role": role},
                )
        raise AppError(404, INBOX_IMAGE_NOT_FOUND, "未分配池中没有该图片")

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
