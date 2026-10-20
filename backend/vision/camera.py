from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Protocol

import cv2
import numpy as np

logger = logging.getLogger(__name__)


def encode_jpeg(frame: np.ndarray, quality: int) -> bytes:
    quality = max(1, min(100, int(quality)))
    ok, buffer = cv2.imencode(
        ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality]
    )
    if not ok:
        raise ValueError("JPEG 编码失败")
    return buffer.tobytes()


def resize_for_preview(
    frame: np.ndarray, requested_width: int | None, max_width: int
) -> np.ndarray:
    height, width = frame.shape[:2]
    target = width
    if requested_width is not None:
        target = min(target, requested_width)
    target = min(target, max_width)
    if target >= width:
        return frame
    scale = target / width
    return cv2.resize(
        frame,
        (max(1, target), max(1, int(round(height * scale)))),
        interpolation=cv2.INTER_AREA,
    )


class CameraUnavailableError(Exception):
    """设备无法打开或无法读出第一帧。"""


@dataclass(frozen=True, slots=True)
class CameraDeviceInfo:
    index: int
    name: str | None
    available: bool
    backend: str


class CameraHandle(Protocol):
    width: int
    height: int

    def read(self) -> tuple[bool, np.ndarray | None]: ...

    def release(self) -> None: ...


class CameraBackend(Protocol):
    def list_devices(self, active_indices: frozenset[int] | None = None) -> list[CameraDeviceInfo]: ...

    def open(
        self, index: int, width: int | None = None, height: int | None = None
    ) -> CameraHandle: ...


@dataclass(slots=True)
class _OpenCVHandle:
    capture: cv2.VideoCapture
    width: int
    height: int
    first_frame: np.ndarray | None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def read(self) -> tuple[bool, np.ndarray | None]:
        with self.lock:
            if self.first_frame is not None:
                frame = self.first_frame
                self.first_frame = None
                return True, frame
            try:
                ok, frame = self.capture.read()
            except Exception:
                logger.exception("OpenCV 读取帧异常")
                return False, None
            if not ok or frame is None or getattr(frame, "size", 0) == 0:
                return False, None
            return True, frame

    def release(self) -> None:
        try:
            self.capture.release()
        except Exception:
            logger.exception("释放摄像头句柄失败")


class OpenCVCameraBackend:
    """基于 OpenCV VideoCapture 的普通 USB 摄像头后端。

    OpenCV 不提供设备友好名称，因此 name 固定为 null；不伪造设备名。
    Windows 优先使用 DirectShow，失败后退回 OpenCV 默认后端。
    """

    def __init__(
        self,
        *,
        max_probe_index: int = 3,
        cache_ttl_seconds: float = 5.0,
        first_frame_timeout: float = 2.0,
    ) -> None:
        self.max_probe_index = max(0, max_probe_index)
        self.cache_ttl_seconds = max(0.0, cache_ttl_seconds)
        self.first_frame_timeout = max(0.2, first_frame_timeout)
        self._lock = threading.Lock()
        self._cache: list[CameraDeviceInfo] | None = None
        self._cache_at = 0.0

    def list_devices(
        self, active_indices: frozenset[int] | None = None
    ) -> list[CameraDeviceInfo]:
        active = active_indices or frozenset()
        with self._lock:
            now = time.monotonic()
            if (
                self._cache is None
                or now - self._cache_at > self.cache_ttl_seconds
            ):
                self._cache = self._probe_devices(active)
                self._cache_at = now
            cached = list(self._cache)

        known = {device.index for device in cached}
        for index in sorted(active - known):
            # 会话已经成功打开该索引，说明设备存在；不要再次打开干扰采集。
            cached.append(CameraDeviceInfo(index, None, True, "opencv"))
        return sorted(cached, key=lambda device: device.index)

    def open(
        self, index: int, width: int | None = None, height: int | None = None
    ) -> CameraHandle:
        if index < 0:
            raise CameraUnavailableError("摄像头索引不能为负数")

        capture = self._open_capture(index, width, height)
        if capture is None:
            raise CameraUnavailableError(f"无法打开摄像头 index={index}")

        frame = self._read_first_frame(capture)
        if frame is None:
            capture.release()
            raise CameraUnavailableError(f"摄像头 index={index} 未返回图像")

        height_px, width_px = frame.shape[:2]
        logger.info(
            "打开摄像头 index=%s actual=%sx%s requested=%sx%s",
            index,
            width_px,
            height_px,
            width,
            height,
        )
        return _OpenCVHandle(
            capture=capture,
            width=int(width_px),
            height=int(height_px),
            first_frame=frame,
        )

    def _open_capture(
        self, index: int, width: int | None, height: int | None
    ) -> cv2.VideoCapture | None:
        preferences = [cv2.CAP_DSHOW, cv2.CAP_ANY]
        for preference in preferences:
            capture = cv2.VideoCapture(index, preference)
            if not capture.isOpened():
                capture.release()
                continue
            if width is not None and width > 0:
                capture.set(cv2.CAP_PROP_FRAME_WIDTH, float(width))
            if height is not None and height > 0:
                capture.set(cv2.CAP_PROP_FRAME_HEIGHT, float(height))
            try:
                capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            except Exception:
                pass
            return capture
        return None

    def _read_first_frame(self, capture: cv2.VideoCapture) -> np.ndarray | None:
        deadline = time.monotonic() + self.first_frame_timeout
        while time.monotonic() < deadline:
            try:
                ok, frame = capture.read()
            except Exception:
                logger.exception("读取摄像头首帧异常")
                return None
            if ok and frame is not None and getattr(frame, "size", 0) > 0:
                return frame
            time.sleep(0.1)
        return None

    def _probe_devices(self, active: frozenset[int]) -> list[CameraDeviceInfo]:
        devices: list[CameraDeviceInfo] = []
        for index in range(self.max_probe_index + 1):
            if index in active:
                devices.append(CameraDeviceInfo(index, None, True, "opencv"))
                continue
            capture = self._open_capture(index, None, None)
            if capture is None:
                logger.debug("探测摄像头 index=%s 不存在或不可打开", index)
                continue
            try:
                frame = self._read_first_frame(capture)
            finally:
                capture.release()
            if frame is None:
                logger.debug("探测摄像头 index=%s 打开但无帧", index)
                continue
            devices.append(CameraDeviceInfo(index, None, True, "opencv"))

        # active 设备在缓存里保留为可用，避免关闭会话后立刻枚举时短暂消失。
        return devices
