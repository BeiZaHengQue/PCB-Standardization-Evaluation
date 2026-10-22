from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


def to_bgr(
    image: np.ndarray | None, *, convert_non_uint8: bool = False
) -> np.ndarray | None:
    """校验并转换成三通道 uint8 BGR；不满足条件时返回 ``None``。

    ``convert_non_uint8`` 为真时按 0-255 截断转换，供拼接等接受浮点帧的调用方使用；
    默认严格拒绝非 uint8，避免把 0-1 的浮点图误当成 0-255。
    """

    if image is None:
        return None
    array = np.asarray(image)
    if array.size == 0:
        return None
    if array.dtype != np.uint8:
        if not convert_non_uint8:
            return None
        array = np.clip(array, 0, 255).astype(np.uint8)
    if array.ndim == 2:
        return cv2.cvtColor(array, cv2.COLOR_GRAY2BGR)
    if array.ndim != 3:
        return None
    if array.shape[2] == 4:
        return cv2.cvtColor(array, cv2.COLOR_BGRA2BGR)
    if array.shape[2] == 3:
        return array
    return None


def load_bgr_image(path: Path) -> np.ndarray | None:
    """读取磁盘图片为三通道 BGR；读失败、空文件或解码失败返回 ``None``。"""

    try:
        data = np.fromfile(path, dtype=np.uint8)
    except OSError:
        return None
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)
