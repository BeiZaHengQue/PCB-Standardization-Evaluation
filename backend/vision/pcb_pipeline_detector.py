"""复用 models/pcb_yolo 两级流水线的检测适配器。

模型同事的 ``pcb_api.PCBInspector`` 已经实现了「L1 切片候选 → L2 裁图分类 →
L3 几何规则」的完整流程，本适配器只做三件事：

1. 把项目里的 ``models/pcb_yolo`` 加到 ``sys.path`` 后加载官方入口，不复制算法；
2. 用线程锁串行推理（自动标注多 worker 并发时，同一模型对象不能同时推理）；
3. 类名原样返回；后端的方向/极性类别表已同时收录两套写法，不需要改名。

配置见 ``Settings.detector_engine`` / ``Settings.detector_pipeline_config``；
默认引擎仍是旧的整图 YOLO，显式 ``PCB_DETECTOR_ENGINE=pcb_yolo`` 才启用本适配器。
"""

from __future__ import annotations

import importlib.util
import logging
import sys
import threading
from pathlib import Path
from typing import Callable, Protocol

import numpy as np

from backend.vision.detector import DetectedBox, DetectorError

logger = logging.getLogger(__name__)

# 默认不改类名：模型输出的「贴片发光二极管 / 电解电容 / 瓷片电容」等信息
# 都是有效的，映射会把细分抹平。后端的方向/极性类别表已同时收录两套写法
# （Settings.scoring_direction_categories / region_polarity_categories）。
# 个别部署若确实需要统一叫法，可在构造时传 class_aliases 覆盖。
CLASS_ALIASES: dict[str, str] = {}

# 切片尺寸按输入短边自适应（2026-11-30 实测）：
# - 短边 ≤1200（矫正图 1116）用 640，命中 42/54、误报 3；用 320 只有 37/54、误报 13
# - 短边 >1200（g2 矫正图 1651、4K 原图 3072）用 320，否则大量小电阻漏检
#   （2636x1651 上 640 只出 22 框，320 出 57 框；4096x3072 上 640 出 27 框，320 出 66 框）
# 配置里的 tile 是默认值；自适应规则覆盖它，避免一种尺寸通吃导致严重漏检。
TILE_SMALL_IMAGE_MAX_SHORT_SIDE = 1200
TILE_SMALL_IMAGE = 640
TILE_LARGE_IMAGE = 320


def tile_for_shape(shape: tuple[int, ...]) -> int:
    """按图像短边选择切片尺寸；输入是 (height, width, ...)。"""

    short_side = min(int(shape[0]), int(shape[1]))
    if short_side <= TILE_SMALL_IMAGE_MAX_SHORT_SIDE:
        return TILE_SMALL_IMAGE
    return TILE_LARGE_IMAGE


class _Inspectable(Protocol):
    """pcb_api.PCBInspector 的最小接口，测试可注入假实现。"""

    def inspect(self, image: np.ndarray, *, keep_unknown: bool = False) -> list: ...


class PcbPipelineDetector:
    """三级流水线适配器；首次推理时才 import 模型目录，启动不占显存。"""

    name = "pcb_yolo"

    def __init__(
        self,
        config_path: Path,
        *,
        class_aliases: dict[str, str] | None = None,
        inspector_factory: Callable[[Path], _Inspectable] | None = None,
    ) -> None:
        self.config_path = Path(config_path)
        self._aliases = dict(CLASS_ALIASES)
        if class_aliases:
            self._aliases.update(class_aliases)
        self._inspector: _Inspectable | None = None
        self._factory = inspector_factory
        self._load_lock = threading.Lock()
        # 自动标注、后续可能的批量任务都走这里；推理串行，避免同一模型并发。
        self._infer_lock = threading.Lock()

    def available(self) -> bool:
        if not self.config_path.is_file():
            return False
        if importlib.util.find_spec("ultralytics") is None:
            return False
        if importlib.util.find_spec("yaml") is None:
            return False
        if importlib.util.find_spec("PIL") is None:
            return False
        weights = self._det_weights()
        if weights is None or not weights.is_file():
            return False
        # Git LFS 未拉取时 .pt 只是指针文本，不能当可用权重。
        from backend.vision.detector import _is_lfs_pointer

        return not _is_lfs_pointer(weights)

    @property
    def weights(self) -> Path | None:
        """配置里声明的检测权重；能力自检与日志用。"""

        return self._weights("det_weights")

    @property
    def classification_weights(self) -> Path | None:
        """配置里声明的分类权重；缺失时 pcb_api 会静默退化为检测器自带类别。"""

        return self._weights("cls_weights")

    def _det_weights(self) -> Path | None:
        return self._weights("det_weights")

    def _weights(self, key: str) -> Path | None:
        """从推理配置里读出权重路径；路径相对 pcb_api 所在目录。"""

        try:
            import yaml

            raw = yaml.safe_load(self.config_path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001 - 配置坏了按不可用处理，由上层报错
            logger.exception("读取模型推理配置失败 path=%s", self.config_path)
            return None
        value = raw.get(key)
        if not value:
            return None
        path = Path(value)
        if not path.is_absolute():
            path = self.config_path.parent.parent / path
        return path

    def _load(self) -> _Inspectable:
        if self._inspector is not None:
            return self._inspector
        with self._load_lock:
            if self._inspector is None:
                if self._factory is not None:
                    self._inspector = self._factory(self.config_path)
                    return self._inspector
                if not self.available():
                    raise DetectorError(
                        "检测模型不可用：推理配置、权重或依赖缺失"
                    )
                package_dir = self.config_path.parent.parent
                if str(package_dir) not in sys.path:
                    sys.path.insert(0, str(package_dir))
                try:
                    from pcb_api import load_inspector  # type: ignore[import-not-found]

                    self._inspector = load_inspector(self.config_path)
                except Exception as exc:  # noqa: BLE001
                    logger.exception(
                        "加载模型流水线失败 config=%s", self.config_path
                    )
                    raise DetectorError(f"加载模型流水线失败：{exc}") from exc
        return self._inspector

    def detect(self, image: np.ndarray) -> list[DetectedBox]:
        if image is None or image.size == 0:
            raise DetectorError("检测输入为空")
        inspector = self._load()
        try:
            with self._infer_lock:
                # 按输入短边自动选切片：小图用大 tile，大图用小 tile。
                cfg = getattr(inspector, "cfg", None)
                if cfg is not None and hasattr(cfg, "tile"):
                    cfg.tile = tile_for_shape(image.shape)
                detections = inspector.inspect(image)
        except DetectorError:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一转成适配层错误
            logger.exception("模型流水线推理失败 config=%s", self.config_path)
            raise DetectorError(f"检测推理失败：{exc}") from exc

        boxes: list[DetectedBox] = []
        for det in detections:
            raw_name = str(getattr(det, "label", "") or "")
            x1, y1, x2, y2 = (float(v) for v in det.box)
            boxes.append(
                DetectedBox(
                    class_id=int(getattr(det, "class_id", -1)),
                    class_name=self._aliases.get(raw_name, raw_name),
                    confidence=float(getattr(det, "score", 0.0)),
                    x1=x1,
                    y1=y1,
                    x2=x2,
                    y2=y2,
                )
            )
        return boxes
