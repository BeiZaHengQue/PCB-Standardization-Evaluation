from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Hashable
from uuid import uuid4

import numpy as np

from backend.core.errors import KIT_NOT_READY, STANDARD_SOURCE_INVALID, AppError
from backend.services.image_service import (
    DETECTION_IMAGE_KIND,
    IMAGE_ORIGIN_UPLOAD,
    ImageService,
)
from backend.services.kit_service import KitService
from backend.services.pipeline_errors import TemplateError
from backend.services.preparation_service import PreparationService, board_to_dict
from backend.services.warning_tags import with_stage
from backend.utils.time import now_iso
from backend.vision.alignment import (
    CODE_INSUFFICIENT_FEATURES,
    AlignOptions,
    ReferenceFeatures,
    extract_reference_features,
)
from backend.vision.normalization import (
    NormalizeOptions,
    PreparedReference,
    prepare_reference,
)

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class PreparedTemplate:
    """检测阶段使用的标准模板：矫正图 + 特征 + 来源信息。"""

    template_id: str
    template_version: int | None
    source_image_id: str | None
    preparation_id: str | None
    rectified_image_id: str | None
    rectified_image_url: str | None
    image: np.ndarray
    features: ReferenceFeatures
    board: dict[str, Any]
    warnings: list[dict[str, Any]]
    cache_hit: bool
    legacy: bool = False


@dataclass(slots=True)
class _TemplateData:
    image: np.ndarray
    features: ReferenceFeatures
    board: dict[str, Any]
    warnings: list[dict[str, Any]]


class TemplateService:
    """冻结、读取标准模板，并缓存标准板特征。

    标准模板是检测的坐标基准：一旦冻结，检测只消费模板，不再重新提取标准图。
    旧套件没有 ``standard_template`` 时，退回到“标准图 + 即时准备”的兼容路径。
    """

    def __init__(
        self,
        kit_service: KitService,
        image_service: ImageService,
        preparation_service: PreparationService,
        *,
        options: NormalizeOptions | None = None,
        cache_size: int = 8,
    ) -> None:
        self.kit_service = kit_service
        self.image_service = image_service
        self.preparation_service = preparation_service
        self.options = options or NormalizeOptions()
        self._cache = _TemplateCache(max(1, cache_size))

    def freeze(self, kit_id: str, preparation_id: str) -> dict[str, Any]:
        kit = self.kit_service.get(kit_id)
        preparation = self.preparation_service.get_record(kit["id"], preparation_id)
        source_asset = self._standard_source_asset(kit["id"], preparation)
        previous = kit.get("standard_template") or {}
        template = {
            "id": str(uuid4()),
            "version": int(previous.get("version", 0)) + 1,
            "kit_id": kit["id"],
            "preparation_id": preparation["id"],
            "source_image_id": preparation.get("source_image_id"),
            # 冻结模板沿用矫正图的来源，自动标注据此选模型。
            "source_origin": preparation.get("source_origin") or IMAGE_ORIGIN_UPLOAD,
            "rectified_image_id": preparation["rectified_image_id"],
            "rectified_image_url": preparation["rectified_image_url"],
            "board": preparation["board"],
            "options": preparation.get("options") or {},
            "created_at": now_iso(),
        }
        self.kit_service.set_standard_template(kit, template, source_asset)
        logger.info(
            "标准模板已冻结 kit_id=%s template_id=%s preparation_id=%s version=%s",
            kit["id"],
            template["id"],
            preparation_id,
            template["version"],
        )
        return template

    def _standard_source_asset(
        self, kit_id: str, preparation: dict[str, Any]
    ) -> dict[str, Any] | None:
        """标准模板只能来自标准图、拼接图或相机采集图，不能来自待测上传图。"""

        source_image_id = preparation.get("source_image_id")
        if not source_image_id:
            return None
        asset = self.image_service.get_image_asset(kit_id, str(source_image_id))
        if asset is not None and asset.get("kind") == DETECTION_IMAGE_KIND:
            raise AppError(
                422,
                STANDARD_SOURCE_INVALID,
                "待测板图片不能作为标准模板来源，请改用标准图或相机采集图",
                details={"image_id": source_image_id},
            )
        return asset

    def get(self, kit_id: str) -> dict[str, Any] | None:
        kit = self.kit_service.get(kit_id)
        template = kit.get("standard_template")
        return template if isinstance(template, dict) else None

    def load_reference(
        self,
        kit_id: str,
        *,
        align_options: AlignOptions | None = None,
    ) -> PreparedTemplate:
        kit = self.kit_service.get(kit_id)
        align = align_options or self.options.align
        template = kit.get("standard_template")
        if isinstance(template, dict) and template.get("preparation_id"):
            return self._load_frozen(kit["id"], template, align)
        return self._load_legacy(kit, align)

    def clear_cache(self) -> None:
        self._cache.clear()

    def _load_frozen(
        self,
        kit_id: str,
        template: dict[str, Any],
        align: AlignOptions,
    ) -> PreparedTemplate:
        key = ("template", str(template["id"]), align)
        data, cache_hit = self._cache.get_or_prepare(
            key,
            lambda: self._prepare_frozen(kit_id, template, align),
        )
        return PreparedTemplate(
            template_id=str(template["id"]),
            template_version=(
                int(template["version"]) if template.get("version") is not None else None
            ),
            source_image_id=(
                str(template["source_image_id"])
                if template.get("source_image_id")
                else None
            ),
            preparation_id=str(template["preparation_id"]),
            rectified_image_id=str(template.get("rectified_image_id") or "") or None,
            rectified_image_url=template.get("rectified_image_url"),
            image=data.image,
            features=data.features,
            board=data.board,
            warnings=data.warnings,
            cache_hit=cache_hit,
        )

    def _prepare_frozen(
        self,
        kit_id: str,
        template: dict[str, Any],
        align: AlignOptions,
    ) -> _TemplateData:
        preparation = self.preparation_service.get_record(
            kit_id, str(template["preparation_id"])
        )
        image = self.image_service.load_image(str(preparation["rectified_image_id"]))
        board = preparation["board"]
        warnings = with_stage(
            list(board.get("quality", {}).get("warnings", [])), "reference_board"
        )
        features = extract_reference_features(image, align)
        if features is None:
            raise TemplateError(
                "normalize_reference_board_failed",
                "标准模板特征点过少，无法进行对齐。",
                cause_code=CODE_INSUFFICIENT_FEATURES,
                details={
                    "reason": "reference_board",
                    "cause_code": CODE_INSUFFICIENT_FEATURES,
                    "quality": _failure_quality(
                        stage="reference_board",
                        cause_code=CODE_INSUFFICIENT_FEATURES,
                        failure_code="normalize_reference_board_failed",
                        message="标准模板特征点过少，无法进行对齐。",
                        warnings=warnings,
                        reference_board=board.get("quality"),
                    ),
                },
            )
        return _TemplateData(
            image=image,
            features=features,
            board=board,
            warnings=warnings,
        )

    def _load_legacy(
        self, kit: dict[str, Any], align: AlignOptions
    ) -> PreparedTemplate:
        standard = kit.get("standard_image")
        if not isinstance(standard, dict) or not standard.get("id"):
            raise TemplateError(
                KIT_NOT_READY,
                "套件尚未设置标准模板或标准图，无法进行检测。",
            )
        standard_id = str(standard["id"])
        options = NormalizeOptions(board=self.options.board, align=align)
        key = ("legacy", standard_id, options)
        data, cache_hit = self._cache.get_or_prepare(
            key,
            lambda: self._prepare_legacy(standard_id, options),
        )
        return PreparedTemplate(
            template_id=f"legacy:{standard_id}",
            template_version=None,
            source_image_id=standard_id,
            preparation_id=None,
            rectified_image_id=None,
            rectified_image_url=standard.get("relative_url"),
            image=data.image,
            features=data.features,
            board=data.board,
            warnings=data.warnings,
            cache_hit=cache_hit,
            legacy=True,
        )

    def _prepare_legacy(
        self, standard_id: str, options: NormalizeOptions
    ) -> _TemplateData:
        image = self.image_service.load_image(standard_id)
        prepared: PreparedReference = prepare_reference(image, options)
        if not prepared.passed or prepared.reference_image is None or prepared.features is None:
            raise TemplateError(
                prepared.failure_code or "normalize_reference_board_failed",
                prepared.failure_message or "标准图板面准备失败。",
                cause_code=prepared.cause_code,
                details={
                    "reason": "reference_board",
                    "cause_code": prepared.cause_code,
                    "quality": _failure_quality(
                        stage=prepared.stage or "reference_board",
                        cause_code=prepared.cause_code,
                        failure_code=prepared.failure_code,
                        message=prepared.failure_message,
                        warnings=list(prepared.warnings),
                        reference_board=prepared.board.quality.to_dict(),
                    ),
                },
            )
        return _TemplateData(
            image=prepared.reference_image,
            features=prepared.features,
            board=board_to_dict(prepared.board),
            warnings=list(prepared.warnings),
        )


def _failure_quality(
    *,
    stage: str,
    cause_code: str | None,
    failure_code: str | None,
    message: str | None,
    warnings: list[dict[str, Any]],
    reference_board: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "passed": False,
        "warnings": warnings,
        "reference_board": reference_board,
        "moving_board": None,
        "alignment": None,
        "stage": stage,
        "failure_code": failure_code,
        "failure_message": message,
        "cause_code": cause_code,
    }


class _TemplateCache:
    """有界 LRU 缓存；并发未命中时允许重复准备，但只保留先写入的结果。"""

    def __init__(self, capacity: int) -> None:
        self._capacity = capacity
        self._lock = threading.Lock()
        self._entries: OrderedDict[Hashable, _TemplateData] = OrderedDict()

    def get_or_prepare(
        self,
        key: Hashable,
        factory: Callable[[], _TemplateData],
    ) -> tuple[_TemplateData, bool]:
        with self._lock:
            cached = self._entries.get(key)
            if cached is not None:
                self._entries.move_to_end(key)
                return cached, True

        prepared = factory()

        with self._lock:
            existing = self._entries.get(key)
            if existing is not None:
                self._entries.move_to_end(key)
                return existing, True
            self._entries[key] = prepared
            self._entries.move_to_end(key)
            while len(self._entries) > self._capacity:
                self._entries.popitem(last=False)
        return prepared, False

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
