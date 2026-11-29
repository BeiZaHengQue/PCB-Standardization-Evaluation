"""元器件检测适配层。

只负责“权重 → 检测框”，不涉及标注存储或 API。默认使用 YOLO 权重，
在 CUDA 可用时走 GPU，否则回退 CPU。模型未安装或加载失败时明确抛错，
不返回伪造框。
"""

from __future__ import annotations

import importlib.util
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Protocol

import numpy as np

logger = logging.getLogger(__name__)

WEIGHT_SUFFIXES = frozenset({".pt", ".pth", ".onnx", ".engine", ".ckpt"})
# Git LFS 未拉取时，`.pt` 只是几十字节的指针文本。若不排除，YOLO 会把指针
# 当权重去加载并报一堆无关错误，能力自检也会误报“可用”。
LFS_POINTER_PREFIX = b"version https://git-lfs.github.com/spec/v1"


def _is_lfs_pointer(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(len(LFS_POINTER_PREFIX)) == LFS_POINTER_PREFIX
    except OSError:
        logger.warning("读取权重文件头失败 path=%s", path)
        return True


def find_detector_weights(location: Path) -> Path | None:
    """返回权重文件；``location`` 可以是文件，也可以是含子目录的目录。

    ``models/checkpoint/*.pt`` 这类交付结构很常见，因此目录向下递归；
    多份权重时优先 ``.pt``（YOLO 适配器当前支持的格式），再按路径排序，
    保证同一目录布局下探测结果稳定。Git LFS 指针文件不算权重。
    """

    try:
        if location.is_file():
            suffix = location.suffix.lower()
            if suffix not in WEIGHT_SUFFIXES or _is_lfs_pointer(location):
                return None
            return location
        if not location.is_dir():
            return None
        candidates = sorted(
            path
            for path in location.rglob("*")
            if path.is_file()
            and path.suffix.lower() in WEIGHT_SUFFIXES
            and not _is_lfs_pointer(path)
        )
    except OSError:
        logger.exception("扫描模型权重目录失败 location=%s", location)
        return None
    if not candidates:
        return None
    return next(
        (path for path in candidates if path.suffix.lower() == ".pt"),
        candidates[0],
    )


def first_detector_weights(locations: Iterable[Path]) -> Path | None:
    """按给定顺序返回第一个可用的权重文件。

    容器与能力自检共用这一处解析，避免“自检说有、实际没有”的分歧。
    """

    for location in locations:
        found = find_detector_weights(location)
        if found is not None:
            return found
    return None


class DetectorError(RuntimeError):
    """检测器不可用或推理失败；调用方应转成稳定的 API 错误。"""


@dataclass(frozen=True, slots=True)
class DetectedBox:
    class_id: int
    class_name: str
    confidence: float
    x1: float
    y1: float
    x2: float
    y2: float

    def to_dict(self) -> dict[str, object]:
        return {
            "class_id": self.class_id,
            "class_name": self.class_name,
            "confidence": round(self.confidence, 4),
            "xyxy": [
                round(self.x1, 2),
                round(self.y1, 2),
                round(self.x2, 2),
                round(self.y2, 2),
            ],
        }


class DetectorAdapter(Protocol):
    """检测器协议；测试可用假实现，不需要加载真实权重。"""

    name: str

    def available(self) -> bool: ...

    def detect(self, image: np.ndarray) -> list[DetectedBox]: ...


class YoloDetector:
    """YOLO 权重适配器，首次推理时才加载模型，避免启动即占显存。"""

    name = "yolo"

    def __init__(
        self,
        weights: Path,
        *,
        imgsz: int = 1920,
        conf: float = 0.15,
        device: str | None = None,
    ) -> None:
        self.weights = Path(weights)
        self.imgsz = imgsz
        self.conf = conf
        self._device = device
        self._model: object | None = None
        self._lock = threading.Lock()
        # 多 worker 下自动标注会并发调用；同一模型对象在 CUDA 上推理不安全，
        # 串行化推理（检测任务不用模型，不受影响）。
        self._infer_lock = threading.Lock()

    def available(self) -> bool:
        if not self.weights.is_file():
            return False
        return importlib.util.find_spec("ultralytics") is not None

    @property
    def device(self) -> str:
        if self._device:
            return self._device
        try:
            import torch
        except ImportError:
            return "cpu"
        return "cuda:0" if torch.cuda.is_available() else "cpu"

    def _load(self) -> object:
        if self._model is not None:
            return self._model
        if not self.available():
            raise DetectorError("检测模型不可用：权重缺失或 ultralytics 未安装")
        with self._lock:
            if self._model is None:
                try:
                    from ultralytics import YOLO

                    self._model = YOLO(str(self.weights))
                except Exception as exc:  # noqa: BLE001 - 统一转成适配层错误
                    logger.exception("加载检测权重失败 weights=%s", self.weights)
                    raise DetectorError(f"加载检测权重失败：{exc}") from exc
        return self._model

    def detect(self, image: np.ndarray) -> list[DetectedBox]:
        if image is None or image.size == 0:
            raise DetectorError("检测输入为空")
        model = self._load()
        try:
            with self._infer_lock:
                results = model.predict(  # type: ignore[attr-defined]
                    image,
                    imgsz=self.imgsz,
                    conf=self.conf,
                    device=self.device,
                    verbose=False,
                )
        except Exception as exc:  # noqa: BLE001
            logger.exception(
                "检测推理失败 weights=%s device=%s", self.weights, self.device
            )
            raise DetectorError(f"检测推理失败：{exc}") from exc

        names = getattr(model, "names", {}) or {}
        boxes: list[DetectedBox] = []
        for result in results:
            for box in result.boxes:
                class_id = int(box.cls[0])
                x1, y1, x2, y2 = (float(value) for value in box.xyxy[0].tolist())
                boxes.append(
                    DetectedBox(
                        class_id=class_id,
                        class_name=str(names.get(class_id, class_id)),
                        confidence=float(box.conf[0]),
                        x1=x1,
                        y1=y1,
                        x2=x2,
                        y2=y2,
                    )
                )
        return boxes
