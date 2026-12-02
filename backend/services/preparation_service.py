from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from typing import Any
from uuid import uuid4

import numpy as np

from backend.core.errors import FILE_NOT_FOUND, PREPARATION_NOT_FOUND, AppError
from backend.services.artifact_service import ArtifactService
from backend.services.image_service import IMAGE_ORIGIN_UPLOAD, ImageService
from backend.services.pipeline_errors import PreparationError
from backend.services.run_workspace import RunWorkspace
from backend.storage.kit_store import KitStore
from backend.utils.time import now_iso
from backend.vision.board import BoardOptions, BoardResult, extract_board

logger = logging.getLogger(__name__)

_RECTIFIED_JPEG_QUALITY = 95


@dataclass(slots=True)
class PreparationArtifact:
    """一次板面提取/矫正的持久化结果。"""

    record: dict[str, Any]
    image: np.ndarray

    @property
    def id(self) -> str:
        return str(self.record["id"])

    @property
    def source_image_id(self) -> str | None:
        value = self.record.get("source_image_id")
        return str(value) if value else None

    @property
    def rectified_image_id(self) -> str:
        return str(self.record["rectified_image_id"])

    @property
    def rectified_image_url(self) -> str:
        return str(self.record["rectified_image_url"])

    @property
    def board(self) -> dict[str, Any]:
        return self.record["board"]

    @property
    def warnings(self) -> list[dict[str, Any]]:
        return list(self.board.get("quality", {}).get("warnings", []))


class PreparationService:
    """把任意带背景图片变成矫正板，并保存为可复用的准备产物。

    该服务只做板面提取/矫正，不认识检测、标准模板或任务状态。
    """

    def __init__(
        self,
        kit_store: KitStore,
        image_service: ImageService,
        artifact_service: ArtifactService,
        *,
        options: BoardOptions | None = None,
    ) -> None:
        self.kit_store = kit_store
        self.image_service = image_service
        self.artifact_service = artifact_service
        self.options = options or BoardOptions()

    def prepare(
        self,
        kit_id: str,
        image: np.ndarray,
        *,
        source_image_id: str | None,
        source_kind: str = "image",
        run: RunWorkspace | None = None,
    ) -> PreparationArtifact:
        board = extract_board(image, self.options)
        if not board.quality.passed or board.image is None:
            raise PreparationError(board.quality.to_dict())

        saved = self.artifact_service.write_jpeg(
            kit_id,
            board.image,
            filename_prefix="rectified",
            quality=_RECTIFIED_JPEG_QUALITY,
            subdir="images",
            directory=run.category("processed") if run is not None else None,
        )

        record = {
            "id": str(uuid4()),
            "kit_id": kit_id,
            "source_image_id": source_image_id,
            "source_kind": source_kind,
            # 矫正图沿用源图来源：模型输入是矫正图，自动标注靠它选 A/B。
            "source_origin": self._source_origin(kit_id, source_image_id),
            "rectified_image_id": saved.file_id,
            "rectified_image_url": saved.relative_url,
            "width": saved.width,
            "height": saved.height,
            "board": board_to_dict(board),
            "options": asdict(self.options),
            "created_at": now_iso(),
        }
        try:
            self.kit_store.add_preparation(kit_id, record)
        except Exception:
            self.artifact_service.remove(saved)
            raise

        logger.info(
            "板面准备完成 kit_id=%s preparation_id=%s source=%s size=%sx%s",
            kit_id,
            record["id"],
            source_image_id,
            record["width"],
            record["height"],
        )
        return PreparationArtifact(record=record, image=board.image)

    def prepare_from_image_id(
        self, kit_id: str, image_id: str
    ) -> PreparationArtifact:
        asset = self.image_service.get_image_asset(kit_id, image_id)
        if asset is None:
            raise AppError(404, FILE_NOT_FOUND, "未找到该套件的图片")
        image = self.image_service.load_image(image_id)
        return self.prepare(
            kit_id,
            image,
            source_image_id=image_id,
            source_kind=str(asset.get("kind") or "image"),
        )

    def _source_origin(self, kit_id: str, source_image_id: str | None) -> str:
        """源图的来源；没有记录（历史数据、记录目录文件）按本地上传处理。"""

        if not source_image_id:
            return IMAGE_ORIGIN_UPLOAD
        asset = self.image_service.get_image_asset(kit_id, source_image_id)
        if asset is None:
            return IMAGE_ORIGIN_UPLOAD
        return str(asset.get("origin") or IMAGE_ORIGIN_UPLOAD)

    def get_record(
        self, kit_id: str, preparation_id: str
    ) -> dict[str, Any]:
        record = self.kit_store.get_preparation(kit_id, preparation_id)
        if record is None:
            raise AppError(
                404,
                PREPARATION_NOT_FOUND,
                "未找到该板面准备结果",
                details={"preparation_id": preparation_id},
            )
        return record

    def load(self, kit_id: str, preparation_id: str) -> PreparationArtifact:
        record = self.get_record(kit_id, preparation_id)
        image = self.image_service.load_image(str(record["rectified_image_id"]))
        return PreparationArtifact(record=record, image=image)


def board_to_dict(board: BoardResult) -> dict[str, Any]:
    """把板面结果转换成可长期保存的 JSON；mask 不落盘，可按需重算。"""

    return {
        "quad": (
            [[round(float(x), 2), round(float(y), 2)] for x, y in board.quad]
            if board.quad is not None
            else None
        ),
        "contour": (
            [[round(float(x), 2), round(float(y), 2)] for x, y in board.contour]
            if board.contour is not None
            else None
        ),
        "bbox": list(board.bbox) if board.bbox is not None else None,
        "angle": board.angle,
        "homography": (
            np.round(board.homography, 8).tolist()
            if board.homography is not None
            else None
        ),
        "quality": board.quality.to_dict(),
    }
