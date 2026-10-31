from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import numpy as np

from backend.config.settings import Settings
from backend.services.run_workspace import RunWorkspace
from backend.storage.file_registry import FileRegistry
from backend.storage.kit_store import KitStore
from backend.utils.time import now_iso
from backend.vision.camera import encode_jpeg

logger = logging.getLogger(__name__)

_JPEG_QUALITY = 95


class ArtifactWriteError(RuntimeError):
    """派生文件写入失败；由任务层转换成可读的失败原因。"""


@dataclass(frozen=True, slots=True)
class SavedArtifact:
    file_id: str
    relative_url: str
    relative_path: str
    content_type: str
    width: int | None = None
    height: int | None = None


class ArtifactService:
    """统一保存任务派生文件，并登记到文件表。

    派生图（矫正板、对齐图、叠加图）不进入套件的 ``images.json``；
    只有原始采集/拼接/上传图才进入。这样套件图片列表始终是输入资产。

    ``directory`` 传相对 ``data/`` 的完整目录时优先使用（检测记录目录走这条路）；
    不传则沿用套件目录 ``kits/{kit_id}/{subdir}``。
    """

    def __init__(
        self,
        settings: Settings,
        kit_store: KitStore,
        registry: FileRegistry,
    ) -> None:
        self.settings = settings
        self.kit_store = kit_store
        self.registry = registry

    def write_jpeg(
        self,
        kit_id: str,
        image: np.ndarray,
        *,
        filename_prefix: str,
        quality: int = _JPEG_QUALITY,
        subdir: str = "images",
        directory: str | None = None,
    ) -> SavedArtifact:
        if not self.kit_store.kit_dir(kit_id).is_dir():
            raise ArtifactWriteError(f"套件已删除，无法保存图片: {kit_id}")
        try:
            data = encode_jpeg(image, quality)
        except ValueError as exc:
            raise ArtifactWriteError("图像编码失败") from exc
        return self._write(
            kit_id,
            image,
            data,
            subdir=subdir,
            directory=directory,
            extension=".jpg",
            content_type="image/jpeg",
            filename_prefix=filename_prefix,
        )

    def write_source_image(
        self,
        kit_id: str,
        image: np.ndarray,
        *,
        kind: str,
        filename_prefix: str,
        quality: int = _JPEG_QUALITY,
        subdir: str = "images",
        directory: str | None = None,
    ) -> dict[str, Any]:
        """保存原始来源图（拼接图等），并追加到套件图片列表。"""

        saved = self.write_jpeg(
            kit_id,
            image,
            filename_prefix=filename_prefix,
            quality=quality,
            subdir=subdir,
            directory=directory,
        )
        asset = {
            "id": saved.file_id,
            "kind": kind,
            "original_filename": f"{filename_prefix}_{saved.file_id[:8]}.jpg",
            "content_type": saved.content_type,
            "width": saved.width,
            "height": saved.height,
            "relative_url": saved.relative_url,
            "created_at": now_iso(),
        }
        try:
            self.kit_store.add_image(kit_id, asset)
        except Exception:
            self.registry.remove(saved.file_id)
            (self.settings.data_dir / saved.relative_path).unlink(missing_ok=True)
            raise
        return asset

    def write_json(
        self,
        kit_id: str,
        payload: dict[str, Any],
        *,
        filename_prefix: str,
        subdir: str = "reports",
        directory: str | None = None,
    ) -> SavedArtifact:
        if not self.kit_store.kit_dir(kit_id).is_dir():
            raise ArtifactWriteError(f"套件已删除，无法保存报告: {kit_id}")
        try:
            data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise ArtifactWriteError("报告序列化失败") from exc
        return self._write(
            kit_id,
            None,
            data,
            subdir=subdir,
            directory=directory,
            extension=".json",
            content_type="application/json",
            filename_prefix=filename_prefix,
        )

    def write_run_manifest(
        self, kit_id: str, run: RunWorkspace, payload: dict[str, Any]
    ) -> None:
        """在 run 目录写 ``run.json``，供人工浏览时确认输入与产物。

        该文件不登记到 ``file_registry``（不对外提供 file_id）；写失败只记录日志，
        不影响已经成功的任务。
        """

        try:
            data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            directory = _safe_directory(run.relative_dir)
            target = self.settings.data_dir / directory / "run.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        except Exception:
            logger.exception("写入任务清单失败 kit_id=%s run=%s", kit_id, run.relative_dir)

    def remove(self, artifact: SavedArtifact) -> None:
        """删除已保存的派生文件；用于元数据写入失败时回滚。"""

        try:
            self.registry.remove(artifact.file_id)
        except Exception:
            logger.exception("清理派生文件登记失败 file_id=%s", artifact.file_id)
        try:
            (self.settings.data_dir / artifact.relative_path).unlink(missing_ok=True)
        except Exception:
            logger.exception("清理派生文件失败 path=%s", artifact.relative_path)

    def _write(
        self,
        kit_id: str,
        image: np.ndarray | None,
        data: bytes,
        *,
        subdir: str,
        directory: str | None,
        extension: str,
        content_type: str,
        filename_prefix: str,
    ) -> SavedArtifact:
        file_id = str(uuid4())
        filename = f"{filename_prefix}_{file_id[:8]}{extension}"
        if directory is not None:
            relative_dir = _safe_directory(directory)
        else:
            relative_dir = f"kits/{kit_id}/{_safe_subdir(subdir)}"
        relative_path = f"{relative_dir}/{filename}"
        target = self.settings.data_dir / relative_path
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            self.registry.register(
                {
                    "file_id": file_id,
                    "kit_id": kit_id,
                    "relative_path": relative_path,
                    "content_type": content_type,
                    "original_filename": f"{filename_prefix}_{file_id[:8]}{extension}",
                    "created_at": now_iso(),
                }
            )
        except Exception as exc:
            self._rollback(kit_id, relative_dir, filename, file_id)
            raise ArtifactWriteError("派生文件保存失败") from exc

        width = int(image.shape[1]) if image is not None else None
        height = int(image.shape[0]) if image is not None else None
        return SavedArtifact(
            file_id=file_id,
            relative_url=f"/api/v1/files/{file_id}",
            relative_path=relative_path,
            content_type=content_type,
            width=width,
            height=height,
        )

    def _rollback(
        self, kit_id: str, relative_dir: str, filename: str, file_id: str
    ) -> None:
        try:
            self.registry.remove(file_id)
        except Exception:
            logger.exception("清理派生文件登记失败 file_id=%s", file_id)
        try:
            (self.settings.data_dir / relative_dir / filename).unlink(missing_ok=True)
        except Exception:
            logger.exception("清理派生文件失败 kit_id=%s file=%s", kit_id, filename)


def _safe_directory(directory: str) -> str:
    """校验相对 ``data/`` 的目录：不允许绝对路径和 ``..``。"""

    normalized = directory.replace("\\", "/").strip("/")
    parts = normalized.split("/")
    if not normalized or any(part in {"", ".", ".."} for part in parts):
        raise ArtifactWriteError(f"非法的产物目录: {directory}")
    return normalized


def _safe_subdir(subdir: str) -> str:
    """拒绝绝对路径和 ``..``，确保派生文件只能落在套件目录内。"""

    normalized = subdir.replace("\\", "/").strip("/")
    parts = normalized.split("/")
    if not normalized or any(part in {"", ".", ".."} for part in parts):
        raise ArtifactWriteError(f"非法的产物目录: {subdir}")
    return normalized
