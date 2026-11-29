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


def fourcc_code(fourcc: str | None) -> int | None:
    """把四字符像素格式转换为 OpenCV FOURCC；非法值返回 None。"""
    if not fourcc or len(fourcc) != 4:
        return None
    try:
        return int(cv2.VideoWriter_fourcc(*fourcc))
    except Exception:
        logger.exception("无法解析 FOURCC 配置 value=%s", fourcc)
        return None


def fourcc_text(value: float | int | None) -> str | None:
    """把 OpenCV 返回的 FOURCC 数值转换回可读文本。"""
    try:
        code = int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return None
    if code <= 0:
        return None
    text = "".join(chr((code >> (8 * index)) & 0xFF) for index in range(4))
    return text.strip("\x00 ") or None


def _set_capture_property(
    capture: cv2.VideoCapture, prop: int, value: float
) -> None:
    """单个属性设置失败不应阻止继续尝试其他属性。"""
    try:
        capture.set(prop, value)
    except Exception:
        logger.exception("设置摄像头属性失败 prop=%s value=%s", prop, value)


def configure_capture(
    capture: cv2.VideoCapture,
    *,
    width: int | None,
    height: int | None,
    target_fps: int | None,
    preferred_fourcc: str | None,
) -> None:
    """按 FOURCC → 分辨率 → 帧率 的顺序请求采集模式。

    顺序有实际影响：部分 DirectShow 驱动只有在 MJPG 模式下才会接受
    720p/1080p 的高帧率请求。设置成功与否不可靠，调用方应回读实际值。
    """
    code = fourcc_code(preferred_fourcc)
    if code is not None:
        _set_capture_property(capture, cv2.CAP_PROP_FOURCC, float(code))
    if width is not None and width > 0:
        _set_capture_property(capture, cv2.CAP_PROP_FRAME_WIDTH, float(width))
    if height is not None and height > 0:
        _set_capture_property(capture, cv2.CAP_PROP_FRAME_HEIGHT, float(height))
    if target_fps is not None and target_fps > 0:
        _set_capture_property(capture, cv2.CAP_PROP_FPS, float(target_fps))


def _capture_property(capture: cv2.VideoCapture, prop: int) -> float:
    try:
        return float(capture.get(prop))
    except Exception:
        logger.exception("读取摄像头属性失败 prop=%s", prop)
        return 0.0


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
    fps: float | None
    fourcc: str | None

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
    fps: float | None = None
    fourcc: str | None = None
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


def _directshow_device_names() -> list[str]:
    """按 DirectShow 枚举顺序返回摄像头友好名。

    OpenCV 本身不提供设备名，Windows 上用 ``pygrabber`` 枚举；非 Windows
    或未安装时返回空列表，调用方保留 ``name=None``，前端显示「摄像头 N」。
    DirectShow 枚举顺序与 ``cv2.VideoCapture(index, CAP_DSHOW)`` 的 index
    对应（本机实测内置/相册/USB/虚拟摄像头顺序一致）。
    """

    try:
        from pygrabber.dshow_graph import FilterGraph
    except Exception:  # noqa: BLE001 - 可选依赖，缺失时静默降级
        return []
    try:
        return [str(name) for name in FilterGraph().get_input_devices()]
    except Exception:  # noqa: BLE001
        logger.debug("枚举 DirectShow 设备名失败", exc_info=True)
        return []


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
        target_fps: int = 30,
        preferred_fourcc: str = "MJPG",
    ) -> None:
        self.max_probe_index = max(0, max_probe_index)
        self.cache_ttl_seconds = max(0.0, cache_ttl_seconds)
        self.first_frame_timeout = max(0.2, first_frame_timeout)
        self.target_fps = max(0, target_fps)
        self.preferred_fourcc = preferred_fourcc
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
        if active - known:
            names = _directshow_device_names()
            for index in sorted(active - known):
                # 会话已经成功打开该索引，说明设备存在；不要再次打开干扰采集。
                name = names[index] if index < len(names) else None
                cached.append(
                    CameraDeviceInfo(index, name, True, "opencv")
                )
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
        fps_value = _capture_property(capture, cv2.CAP_PROP_FPS)
        fps = round(fps_value, 1) if fps_value > 0 else None
        fourcc = fourcc_text(_capture_property(capture, cv2.CAP_PROP_FOURCC))
        logger.info(
            "打开摄像头 index=%s actual=%sx%s requested=%sx%s fps=%s fourcc=%s",
            index,
            width_px,
            height_px,
            width,
            height,
            fps,
            fourcc,
        )
        return _OpenCVHandle(
            capture=capture,
            width=int(width_px),
            height=int(height_px),
            first_frame=frame,
            fps=fps,
            fourcc=fourcc,
        )

    def _open_capture(
        self,
        index: int,
        width: int | None,
        height: int | None,
        *,
        apply_mode: bool = True,
    ) -> cv2.VideoCapture | None:
        preferences = [cv2.CAP_DSHOW, cv2.CAP_ANY]
        for preference in preferences:
            capture = cv2.VideoCapture(index, preference)
            if not capture.isOpened():
                capture.release()
                continue
            if apply_mode:
                configure_capture(
                    capture,
                    width=width,
                    height=height,
                    target_fps=self.target_fps,
                    preferred_fourcc=self.preferred_fourcc,
                )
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
        names = _directshow_device_names()

        def name_for(index: int) -> str | None:
            return names[index] if index < len(names) else None

        devices: list[CameraDeviceInfo] = []
        for index in range(self.max_probe_index + 1):
            if index in active:
                devices.append(
                    CameraDeviceInfo(index, name_for(index), True, "opencv")
                )
                continue
            # 探测只确认设备能出帧，不改动它的采集模式。
            capture = self._open_capture(index, None, None, apply_mode=False)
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
            devices.append(
                CameraDeviceInfo(index, name_for(index), True, "opencv")
            )

        # active 设备在缓存里保留为可用，避免关闭会话后立刻枚举时短暂消失。
        return devices
