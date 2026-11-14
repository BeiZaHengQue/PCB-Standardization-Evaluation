from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any
from uuid import UUID

from backend.config.settings import Settings
from backend.core.errors import (
    KIT_NOT_FOUND,
    VALIDATION_ERROR,
    AppError,
    StorageError,
)
from backend.storage.json_store import JsonFile

logger = logging.getLogger(__name__)


class KitStore:
    """套件目录和 JSON 文件的唯一读写入口。

    目录结构：
        data/kits/{kit_id}/kit.json
        data/kits/{kit_id}/images.json
        data/kits/{kit_id}/annotations.json
        data/kits/{kit_id}/preparations.json
        data/kits/{kit_id}/standard/uploads/{文件名}
        data/kits/{kit_id}/detection/uploads/{文件名}
        data/kits/{kit_id}/standard/runs/{时间}_{任务短ID}/{类别}/
        data/kits/{kit_id}/detection/runs/{时间}_{任务短ID}/{类别}/
        data/kits/{kit_id}/images/{文件名}（旧版平铺目录，仅历史数据）

    ``images.json`` 仍记录所有输入资产（上传图、拼接图），实际位置由
    ``file_registry`` 的 ``relative_path`` 决定，因此目录调整不影响读取。
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @staticmethod
    def canonical_kit_id(kit_id: str) -> str:
        try:
            return str(UUID(str(kit_id)))
        except (ValueError, AttributeError, TypeError) as exc:
            raise AppError(422, VALIDATION_ERROR, "kit_id 必须是 UUID") from exc

    def kit_dir(self, kit_id: str) -> Path:
        canonical = self.canonical_kit_id(kit_id)
        directory = (self.settings.kits_dir / canonical).resolve()
        kits_root = self.settings.kits_dir.resolve()
        if not directory.is_relative_to(kits_root):
            raise AppError(422, VALIDATION_ERROR, "kit_id 不合法")
        return directory

    def _kit_file(self, kit_id: str) -> JsonFile:
        return JsonFile(self.kit_dir(kit_id) / "kit.json")

    def _images_file(self, kit_id: str) -> JsonFile:
        return JsonFile(self.kit_dir(kit_id) / "images.json")

    def _annotations_file(self, kit_id: str) -> JsonFile:
        return JsonFile(self.kit_dir(kit_id) / "annotations.json")

    def _preparations_file(self, kit_id: str) -> JsonFile:
        return JsonFile(self.kit_dir(kit_id) / "preparations.json")

    def _detection_records_file(self, kit_id: str) -> JsonFile:
        return JsonFile(self.kit_dir(kit_id) / "detection_records.json")

    def _model_results_file(self, kit_id: str) -> JsonFile:
        return JsonFile(self.kit_dir(kit_id) / "model_results.json")

    def create(self, record: dict[str, Any]) -> None:
        self.kit_dir(record["id"]).mkdir(parents=True, exist_ok=True)
        self._images_file(record["id"]).write([])
        self._kit_file(record["id"]).write(record)

    def get(self, kit_id: str) -> dict[str, Any] | None:
        canonical = self.canonical_kit_id(kit_id)
        if not self._kit_file(canonical).path.exists():
            return None
        return self._kit_file(canonical).read({})

    def require(self, kit_id: str) -> dict[str, Any]:
        kit = self.get(kit_id)
        if kit is None:
            raise AppError(404, KIT_NOT_FOUND, "未找到该套件")
        return kit

    def save(self, kit: dict[str, Any]) -> None:
        self._kit_file(kit["id"]).write(kit)

    def list_all(self) -> list[dict[str, Any]]:
        kits: list[dict[str, Any]] = []
        if not self.settings.kits_dir.exists():
            return kits
        for entry in self.settings.kits_dir.iterdir():
            if not entry.is_dir():
                continue
            kit_file = entry / "kit.json"
            if not kit_file.exists():
                continue
            try:
                kit = JsonFile(kit_file).read({})
            except StorageError:
                # 单个套件文件损坏不能拖垮整个列表，记日志后跳过。
                logger.exception("跳过损坏的套件文件 path=%s", kit_file)
                continue
            if isinstance(kit, dict) and kit.get("id"):
                kits.append(kit)
        return kits

    def delete(self, kit_id: str) -> None:
        directory = self.kit_dir(kit_id)
        if not directory.exists():
            raise AppError(404, KIT_NOT_FOUND, "未找到该套件")
        shutil.rmtree(directory)

    def list_images(self, kit_id: str) -> list[dict[str, Any]]:
        data = self._images_file(kit_id).read([])
        if not isinstance(data, list):
            raise ValueError("images.json 格式错误")
        return data

    def add_image(self, kit_id: str, asset: dict[str, Any]) -> None:
        images = self.list_images(kit_id)
        images.append(asset)
        self._images_file(kit_id).write(images)

    def remove_image(self, kit_id: str, image_id: str) -> None:
        images = [image for image in self.list_images(kit_id) if image.get("id") != image_id]
        self._images_file(kit_id).write(images)

    def list_annotations(self, kit_id: str) -> list[dict[str, Any]]:
        data = self._annotations_file(kit_id).read([])
        if isinstance(data, dict):
            data = data.get("annotations", [])
        if not isinstance(data, list):
            raise ValueError("annotations.json 格式错误")
        return data

    def save_annotations(
        self, kit_id: str, annotations: list[dict[str, Any]]
    ) -> None:
        self._annotations_file(kit_id).write(annotations)

    def list_preparations(self, kit_id: str) -> list[dict[str, Any]]:
        data = self._preparations_file(kit_id).read([])
        if not isinstance(data, list):
            raise ValueError("preparations.json 格式错误")
        return data

    def get_preparation(
        self, kit_id: str, preparation_id: str
    ) -> dict[str, Any] | None:
        return next(
            (
                record
                for record in self.list_preparations(kit_id)
                if record.get("id") == preparation_id
            ),
            None,
        )

    def add_preparation(self, kit_id: str, record: dict[str, Any]) -> None:
        records = self.list_preparations(kit_id)
        records.append(record)
        self._preparations_file(kit_id).write(records)

    def save_preparations(
        self, kit_id: str, preparations: list[dict[str, Any]]
    ) -> None:
        self._preparations_file(kit_id).write(preparations)

    def list_detection_records(self, kit_id: str) -> list[dict[str, Any]]:
        data = self._detection_records_file(kit_id).read([])
        if not isinstance(data, list):
            raise ValueError("detection_records.json 格式错误")
        return data

    def save_detection_records(
        self, kit_id: str, records: list[dict[str, Any]]
    ) -> None:
        self._detection_records_file(kit_id).write(records)

    def list_model_results(self, kit_id: str) -> dict[str, dict[str, Any]]:
        """按 image_id 索引的模型结果快照；键是图片 ID。"""

        data = self._model_results_file(kit_id).read({})
        if not isinstance(data, dict):
            raise ValueError("model_results.json 格式错误")
        return data

    def save_model_results(
        self, kit_id: str, records: dict[str, dict[str, Any]]
    ) -> None:
        self._model_results_file(kit_id).write(records)

    def write_image_bytes(
        self, kit_id: str, filename: str, data: bytes, *, subdir: str = "images"
    ) -> Path:
        return self._write_bytes(kit_id, subdir, filename, data)

    def write_artifact_bytes(
        self, kit_id: str, subdir: str, filename: str, data: bytes
    ) -> Path:
        """写入派生文件（矫正图、报告等），与原始图片目录分开。"""

        return self._write_bytes(kit_id, subdir, filename, data)

    def _write_bytes(
        self, kit_id: str, subdir: str, filename: str, data: bytes
    ) -> Path:
        directory = self.kit_dir(kit_id) / subdir
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / filename
        temp = target.with_name(f".{target.name}.tmp")
        try:
            temp.write_bytes(data)
            temp.replace(target)
        except OSError:
            temp.unlink(missing_ok=True)
            raise
        return target
