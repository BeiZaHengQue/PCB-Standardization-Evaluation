"""模型结果快照：自动标注成功后把模型原始框画到整图上并存档。

快照只读、按图片覆盖：重新跑自动标注会替换旧图，人工改标注不会动它。
查询接口不触发生成，避免一次查看就把推理拉起来。
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np

from backend.config.settings import Settings
from backend.services.artifact_service import ArtifactService
from backend.storage.file_registry import FileRegistry
from backend.storage.kit_store import KitStore
from backend.utils.time import now_iso
from backend.vision.model_result_draw import draw_detector_boxes

logger = logging.getLogger(__name__)

_SUBDIR = "model_results"


class ModelResultService:
    def __init__(
        self,
        settings: Settings,
        kit_store: KitStore,
        registry: FileRegistry,
        artifact_service: ArtifactService,
    ) -> None:
        self.settings = settings
        self.kit_store = kit_store
        self.registry = registry
        self.artifact_service = artifact_service

    def save(
        self,
        kit_id: str,
        image_id: str,
        image: np.ndarray,
        records: list[dict[str, Any]],
        model_name: str,
    ) -> dict[str, Any]:
        """保存（覆盖）一张图的模型结果快照，返回写入的条目。"""

        self.remove(kit_id, image_id)
        overlay = draw_detector_boxes(image, records)
        saved = self.artifact_service.write_jpeg(
            kit_id,
            overlay,
            filename_prefix=f"model_result_{image_id[:8]}",
            subdir=_SUBDIR,
        )
        entry = {
            "image_id": image_id,
            "file_id": saved.file_id,
            "image_url": saved.relative_url,
            "relative_path": saved.relative_path,
            "annotations_count": len(records),
            "model": {
                "name": model_name,
                "class_count": _class_count(records),
            },
            "generated_at": now_iso(),
        }
        try:
            entries = self.kit_store.list_model_results(kit_id)
            entries[image_id] = entry
            self.kit_store.save_model_results(kit_id, entries)
        except Exception:
            _delete_file(self.settings, self.registry, entry)
            raise
        return entry

    def get(self, kit_id: str, image_id: str) -> dict[str, Any] | None:
        return self.kit_store.list_model_results(kit_id).get(image_id)

    def remove(self, kit_id: str, image_id: str) -> None:
        entries = self.kit_store.list_model_results(kit_id)
        entry = entries.pop(image_id, None)
        if entry is None:
            return
        self.kit_store.save_model_results(kit_id, entries)
        _delete_file(self.settings, self.registry, entry)


def _class_count(records: list[dict[str, Any]]) -> int:
    return len(
        {
            record.get("class_id")
            for record in records
            if record.get("class_id") is not None
        }
    )


def _delete_file(
    settings: Settings, registry: FileRegistry, entry: dict[str, Any]
) -> None:
    """删除登记与磁盘文件；删不掉只记日志，不阻断主流程。"""

    file_id = entry.get("file_id")
    if isinstance(file_id, str):
        try:
            registry.remove(file_id)
        except Exception:
            logger.exception("清理模型结果登记失败 file_id=%s", file_id)
    relative_path = entry.get("relative_path")
    if not isinstance(relative_path, str):
        return
    data_root = settings.data_dir.resolve()
    path = (data_root / relative_path).resolve()
    if not path.is_relative_to(data_root):
        logger.warning("拒绝删除数据目录外的模型结果文件 path=%s", relative_path)
        return
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.exception("删除模型结果文件失败 path=%s", relative_path)
