from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

from backend.config.settings import Settings
from backend.core.errors import (
    CAMERA_SESSION_CLOSED,
    CAMERA_SESSION_NOT_FOUND,
    CAMERA_UNAVAILABLE,
    CAPTURE_FAILED,
    FILE_NOT_FOUND,
    VALIDATION_ERROR,
    AppError,
)
from backend.storage.camera_store import CameraStore
from backend.storage.file_registry import FileRegistry
from backend.utils.time import now_iso
from backend.vision.camera import (
    CameraBackend,
    CameraHandle,
    CameraUnavailableError,
    OpenCVCameraBackend,
    encode_jpeg,
    resize_for_preview,
)

logger = logging.getLogger(__name__)

# 打开后立即统计会得到没有意义的数字，至少累计一小段时间再报告实测帧率。
_MIN_FPS_WINDOW_SECONDS = 0.2


@dataclass(slots=True)
class _LiveSession:
    session_id: str
    device_index: int
    handle: CameraHandle
    stop: threading.Event = field(default_factory=threading.Event)
    frame_lock: threading.Lock = field(default_factory=threading.Lock)
    latest_frame: Any | None = None
    latest_sequence: int = 0
    frames_read: int = 0
    started_at: float = field(default_factory=time.monotonic)
    # 最近一次客户端操作（预览/拍摄/查询）的时间；空闲回收据此判断。
    last_active: float = field(default_factory=time.monotonic)
    error: str | None = None
    thread: threading.Thread | None = None


class CameraService:
    def __init__(
        self,
        settings: Settings,
        registry: FileRegistry,
        store: CameraStore,
        backend: CameraBackend | None = None,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.store = store
        self.backend = backend or OpenCVCameraBackend(
            max_probe_index=settings.camera_probe_max_index,
            target_fps=settings.camera_target_fps,
            preferred_fourcc=settings.camera_preferred_fourcc,
        )
        self._sessions: dict[str, _LiveSession] = {}
        self._lock = threading.RLock()
        self._open_lock = threading.Lock()
        # 按会话哈希分片，避免为每个会话永久保留一把锁。
        self._record_locks = tuple(threading.Lock() for _ in range(64))
        self._reconcile_interrupted_sessions()

    def list_devices(self) -> list[dict[str, Any]]:
        with self._open_lock:
            self._reap_idle_sessions()
            with self._lock:
                active = frozenset(
                    session.device_index for session in self._sessions.values()
                )
            devices = self.backend.list_devices(active)
        return [
            {
                "index": device.index,
                "name": device.name,
                "available": device.available,
                "backend": device.backend,
            }
            for device in devices
        ]

    def open_session(
        self, device_index: int, width: int | None, height: int | None
    ) -> dict[str, Any]:
        with self._open_lock:
            # 页面崩溃后旧会话仍占着设备时，先回收空闲会话再判断忙。
            self._reap_idle_sessions()
            with self._lock:
                for live in self._sessions.values():
                    if live.device_index == device_index:
                        raise AppError(
                            503,
                            CAMERA_UNAVAILABLE,
                            "该摄像头已被其他采集会话占用",
                            details={"device_index": device_index, "reason": "busy"},
                        )

            requested_width = width
            requested_height = height
            if requested_width is None and requested_height is None:
                # 640x480（4:3）在 16:9 相机上会被驱动非等比压缩，
                # 采集画面和拼接结果会整体纵向拉长，因此默认请求 16:9。
                requested_width = self.settings.camera_default_width
                requested_height = self.settings.camera_default_height

            try:
                handle = self.backend.open(
                    device_index, requested_width, requested_height
                )
            except CameraUnavailableError as exc:
                raise AppError(
                    503,
                    CAMERA_UNAVAILABLE,
                    str(exc),
                    details={"device_index": device_index, "reason": "open_failed"},
                ) from exc
            except Exception as exc:
                logger.exception("打开摄像头失败 device_index=%s", device_index)
                raise AppError(
                    503,
                    CAMERA_UNAVAILABLE,
                    "打开摄像头失败",
                    details={"device_index": device_index, "reason": "open_failed"},
                ) from exc

            session_id = str(uuid4())
            timestamp = now_iso()
            metadata = {
                "session_id": session_id,
                "device_index": device_index,
                "status": "open",
                "requested_width": requested_width,
                "requested_height": requested_height,
                "actual_width": int(handle.width),
                "actual_height": int(handle.height),
                "fps": getattr(handle, "fps", None),
                "fourcc": getattr(handle, "fourcc", None),
                "created_at": timestamp,
                "closed_at": None,
                "last_error": None,
                "captures": [],
            }
            try:
                self.store.create(metadata)
            except Exception:
                handle.release()
                raise

            live = _LiveSession(
                session_id=session_id,
                device_index=device_index,
                handle=handle,
            )
            thread = threading.Thread(
                target=self._grab_loop,
                args=(live,),
                name=f"camera-{session_id[:8]}",
                daemon=True,
            )
            live.thread = thread
            with self._lock:
                self._sessions[session_id] = live
            thread.start()
            logger.info(
                "打开采集会话 session_id=%s device_index=%s requested=%sx%s "
                "actual=%sx%s fps=%s fourcc=%s",
                session_id,
                device_index,
                requested_width,
                requested_height,
                metadata["actual_width"],
                metadata["actual_height"],
                metadata["fps"],
                metadata["fourcc"],
            )
            if (
                metadata["fps"] is not None
                and metadata["fps"] < self.settings.camera_target_fps
            ):
                logger.warning(
                    "摄像头驱动帧率低于目标 session_id=%s fps=%s target=%s",
                    session_id,
                    metadata["fps"],
                    self.settings.camera_target_fps,
                )
            return self._view(metadata)

    def get_session(self, session_id: str) -> dict[str, Any]:
        canonical = self._canonical_id(session_id)
        self._reap_idle_sessions()
        with self._lock:
            live = self._sessions.get(canonical)
        if live is not None:
            self._touch(live)
        metadata = self._store_session_or_404(canonical)
        if live is not None and live.error:
            metadata["status"] = "closed"
            metadata["last_error"] = live.error
        return self._view(metadata, live)

    def list_captures(self, session_id: str) -> list[dict[str, Any]]:
        canonical = self._canonical_id(session_id)
        metadata = self._store_session_or_404(canonical)
        return list(metadata.get("captures", []))

    def capture(self, session_id: str, label: str | None) -> dict[str, Any]:
        canonical = self._canonical_id(session_id)
        self._reap_idle_sessions()
        with self._lock:
            live = self._sessions.get(canonical)
        if live is not None:
            self._touch(live)
        if live is None or live.error:
            metadata = self.store.get(canonical)
            if metadata is None:
                raise AppError(
                    404, CAMERA_SESSION_NOT_FOUND, "未找到该采集会话"
                )
            raise AppError(
                409,
                CAMERA_SESSION_CLOSED,
                "采集会话已关闭，请重新打开相机",
                details={"last_error": metadata.get("last_error")},
            )

        frame = self._wait_for_frame(live, timeout=2.0)
        if frame is None:
            raise AppError(
                503,
                CAMERA_UNAVAILABLE,
                "摄像头暂时没有可用画面",
                details={"session_id": canonical, "reason": "no_frame"},
            )

        try:
            data = encode_jpeg(frame, self.settings.camera_capture_quality)
        except Exception as exc:
            logger.exception("拍摄帧编码失败 session_id=%s", canonical)
            raise AppError(500, CAPTURE_FAILED, "拍摄失败：图像编码异常") from exc

        with self._record_lock(canonical):
            metadata = self._store_session_or_404(canonical)
            if metadata.get("status") != "open":
                raise AppError(
                    409,
                    CAMERA_SESSION_CLOSED,
                    "采集会话已关闭，请重新打开相机",
                    details={"last_error": metadata.get("last_error")},
                )

            captures = list(metadata.get("captures", []))
            sequence = len(captures) + 1
            capture_id = str(uuid4())
            timestamp = now_iso()
            image_asset = {
                "id": capture_id,
                "kind": "camera_capture",
                "original_filename": f"capture_{sequence:03d}.jpg",
                "content_type": "image/jpeg",
                "width": int(frame.shape[1]),
                "height": int(frame.shape[0]),
                "relative_url": f"/api/v1/files/{capture_id}",
                "created_at": timestamp,
            }
            capture_data = {
                "capture_id": capture_id,
                "image": image_asset,
                "sequence": sequence,
                "label": label,
                "captured_at": timestamp,
            }
            relative_path = self.store.relative_capture_path(
                canonical, sequence, capture_id
            )
            record = {
                "file_id": capture_id,
                "kit_id": None,
                "session_id": canonical,
                "relative_path": relative_path,
                "content_type": "image/jpeg",
                "original_filename": image_asset["original_filename"],
                "created_at": timestamp,
            }

            self.store.write_capture(canonical, sequence, capture_id, data)
            try:
                self.registry.register(record)
                captures.append(capture_data)
                metadata["captures"] = captures
                self.store.save(metadata)
            except Exception:
                self.registry.remove(capture_id)
                self.store.remove_capture_file(canonical, capture_id)
                raise

        logger.info(
            "拍摄一帧 session_id=%s capture_id=%s sequence=%s size=%sx%s",
            canonical,
            capture_id,
            sequence,
            image_asset["width"],
            image_asset["height"],
        )
        return capture_data

    def delete_capture(self, session_id: str, capture_id: str) -> dict[str, Any]:
        canonical_session = self._canonical_id(session_id)
        try:
            canonical_capture = str(UUID(capture_id))
        except (ValueError, TypeError) as exc:
            raise AppError(
                422, VALIDATION_ERROR, "capture_id 必须是 UUID"
            ) from exc

        with self._record_lock(canonical_session):
            metadata = self._store_session_or_404(canonical_session)
            captures = list(metadata.get("captures", []))
            remaining = [
                capture
                for capture in captures
                if capture.get("capture_id") != canonical_capture
            ]
            if len(remaining) == len(captures):
                raise AppError(404, FILE_NOT_FOUND, "未找到该采集帧")

            # 保持 sequence 连续，前端“第 N 张”不需要处理空洞。
            for sequence, capture in enumerate(remaining, start=1):
                capture["sequence"] = sequence
            metadata["captures"] = remaining
            self.store.save(metadata)

            try:
                self.registry.remove(canonical_capture)
            except Exception:
                logger.exception(
                    "删除采集帧时清理文件登记失败 session_id=%s capture_id=%s",
                    canonical_session,
                    canonical_capture,
                )
            try:
                self.store.remove_capture_file(canonical_session, canonical_capture)
            except OSError:
                logger.exception(
                    "删除采集帧文件失败 session_id=%s capture_id=%s",
                    canonical_session,
                    canonical_capture,
                )

        logger.info(
            "删除采集帧 session_id=%s capture_id=%s remaining=%s",
            canonical_session,
            canonical_capture,
            len(remaining),
        )
        return {"deleted": True, "capture_id": canonical_capture}

    def mark_capture_imported(
        self, session_id: str, capture_id: str, image_id: str
    ) -> bool:
        """标记某一帧已导入套件，关闭会话时据此清理原文件。"""

        canonical_session = self._canonical_id(session_id)
        with self._record_lock(canonical_session):
            metadata = self.store.get(canonical_session)
            if metadata is None:
                return False
            captures = list(metadata.get("captures", []))
            matched = False
            for capture in captures:
                if str(capture.get("capture_id")) == capture_id:
                    capture["imported_image_id"] = image_id
                    matched = True
                    break
            if not matched:
                return False
            metadata["captures"] = captures
            self.store.save(metadata)
        return True

    def discard_captures(
        self, session_id: str, capture_ids: list[str]
    ) -> int:
        """批量删除采集帧（文件与登记），返回删除数量。

        关闭会话时清理用：已导入套件的原文件、用户放弃的未导入文件都走这里。
        会话已不存在时返回 0，不阻塞关闭流程。
        """

        canonical_session = self._canonical_id(session_id)
        targets = {str(capture_id) for capture_id in capture_ids}
        if not targets:
            return 0

        with self._record_lock(canonical_session):
            metadata = self.store.get(canonical_session)
            if metadata is None:
                return 0
            captures = list(metadata.get("captures", []))
            remaining = [
                capture
                for capture in captures
                if str(capture.get("capture_id")) not in targets
            ]
            removed = len(captures) - len(remaining)
            if removed == 0:
                return 0
            for sequence, capture in enumerate(remaining, start=1):
                capture["sequence"] = sequence
            metadata["captures"] = remaining
            self.store.save(metadata)

            for capture_id in targets:
                try:
                    self.registry.remove(capture_id)
                except Exception:
                    logger.exception(
                        "清理采集帧文件登记失败 session_id=%s capture_id=%s",
                        canonical_session,
                        capture_id,
                    )
                try:
                    self.store.remove_capture_file(
                        canonical_session, capture_id
                    )
                except OSError:
                    logger.exception(
                        "清理采集帧文件失败 session_id=%s capture_id=%s",
                        canonical_session,
                        capture_id,
                    )

        logger.info(
            "批量清理采集帧 session_id=%s removed=%s",
            canonical_session,
            removed,
        )
        return removed

    def preview_jpeg(self, session_id: str, width: int | None) -> bytes:
        canonical = self._canonical_id(session_id)
        self._reap_idle_sessions()
        with self._lock:
            live = self._sessions.get(canonical)
        if live is not None:
            self._touch(live)
        if live is None or live.error:
            metadata = self.store.get(canonical)
            if metadata is None:
                raise AppError(
                    404, CAMERA_SESSION_NOT_FOUND, "未找到该采集会话"
                )
            raise AppError(
                409,
                CAMERA_SESSION_CLOSED,
                "采集会话已关闭，无法预览",
                details={"last_error": metadata.get("last_error")},
            )

        frame = self._wait_for_frame(live, timeout=1.0)
        if frame is None:
            raise AppError(
                503,
                CAMERA_UNAVAILABLE,
                "摄像头暂时没有可用画面",
                details={"session_id": canonical, "reason": "no_frame"},
            )
        preview = resize_for_preview(
            frame, width, self.settings.camera_max_preview_width
        )
        try:
            return encode_jpeg(preview, self.settings.camera_preview_quality)
        except Exception as exc:
            logger.exception("预览编码失败 session_id=%s", canonical)
            raise AppError(500, CAPTURE_FAILED, "预览生成失败") from exc

    def close_session(self, session_id: str) -> dict[str, Any]:
        canonical = self._canonical_id(session_id)
        with self._lock:
            live = self._sessions.pop(canonical, None)

        if live is not None:
            live.stop.set()
            try:
                live.handle.release()
            except Exception:
                logger.exception("释放摄像头失败 session_id=%s", canonical)
            if live.thread is not None:
                live.thread.join(timeout=3.0)
                if live.thread.is_alive():
                    logger.warning(
                        "摄像头采集线程未在超时内退出 session_id=%s", canonical
                    )

        with self._record_lock(canonical):
            metadata = self.store.get(canonical)
            if metadata is None:
                if live is None:
                    raise AppError(404, CAMERA_SESSION_NOT_FOUND, "未找到该采集会话")
                # 元数据写入失败但会话已存在，返回关闭状态，避免把已释放的相机留在前端。
                logger.error(
                    "会话元数据缺失，无法持久化关闭状态 session_id=%s", canonical
                )
                return {"session_id": canonical, "status": "closed"}

            changed = metadata.get("status") != "closed"
            if changed:
                metadata["status"] = "closed"
                metadata["closed_at"] = now_iso()
                if live is not None and live.error:
                    metadata["last_error"] = live.error
                self.store.save(metadata)

        logger.info("关闭采集会话 session_id=%s", canonical)
        return {"session_id": canonical, "status": "closed"}

    def resolve_captures(self, capture_ids: list[str]) -> list[dict[str, Any]]:
        canonical_ids: list[str] = []
        for capture_id in capture_ids:
            try:
                canonical_ids.append(str(UUID(capture_id)))
            except ValueError as exc:
                raise AppError(
                    422,
                    "validation_error",
                    "capture_id 必须是 UUID",
                    details={"capture_id": capture_id},
                ) from exc

        index: dict[str, dict[str, Any]] = {}
        for session in self.store.list_sessions():
            for capture in session.get("captures", []):
                capture_id = capture.get("capture_id")
                if isinstance(capture_id, str):
                    index[capture_id] = {"session": session, "capture": capture}

        missing = [capture_id for capture_id in canonical_ids if capture_id not in index]
        if missing:
            raise AppError(
                422,
                "validation_error",
                "存在无效或不属于任何采集会话的 capture_id",
                details={"capture_ids": missing},
            )
        return [index[capture_id] for capture_id in canonical_ids]

    def close_all(self) -> None:
        with self._lock:
            session_ids = list(self._sessions)
        for session_id in session_ids:
            try:
                self.close_session(session_id)
            except Exception:
                logger.exception("关闭采集会话失败 session_id=%s", session_id)

    def _reap_idle_sessions(self) -> None:
        """关闭久无客户端操作的会话，释放摄像头句柄。

        页面崩溃或刷新后不会发关闭请求，会话和句柄会一直占着设备。这里在
        打开/列设备/预览/拍摄/查询前惰性检查，超过 ``camera_session_idle_timeout``
        的会话按正常关闭流程处理；已拍摄的帧文件保留在磁盘上，进回收站前
        仍可被导入。
        """

        timeout = self.settings.camera_session_idle_timeout
        if timeout <= 0:
            return
        now = time.monotonic()
        with self._lock:
            idle = [
                live.session_id
                for live in self._sessions.values()
                if now - live.last_active > timeout
            ]
        for session_id in idle:
            logger.warning(
                "采集会话空闲超时，自动关闭 session_id=%s idle_seconds>%s",
                session_id,
                timeout,
            )
            try:
                self.close_session(session_id)
            except Exception:
                logger.exception(
                    "回收空闲采集会话失败 session_id=%s", session_id
                )

    @staticmethod
    def _touch(live: _LiveSession) -> None:
        live.last_active = time.monotonic()

    def _grab_loop(self, live: _LiveSession) -> None:
        failures = 0
        while not live.stop.is_set():
            try:
                ok, frame = live.handle.read()
            except Exception:
                logger.exception("读取摄像头帧异常 session_id=%s", live.session_id)
                ok, frame = False, None

            if live.stop.is_set():
                break

            if not ok or frame is None or getattr(frame, "size", 0) == 0:
                failures += 1
                if failures >= self.settings.camera_read_failure_limit:
                    self._on_read_failure(live)
                    break
                live.stop.wait(0.05)
                continue

            failures = 0
            with live.frame_lock:
                live.latest_frame = frame
                live.latest_sequence += 1
                live.frames_read += 1

        try:
            live.handle.release()
        except Exception:
            logger.exception("采集线程退出时释放摄像头失败 session_id=%s", live.session_id)

    def _on_read_failure(self, live: _LiveSession) -> None:
        message = "摄像头连续读取失败，可能已断开"
        live.error = message
        logger.error("采集会话读取失败 session_id=%s", live.session_id)
        try:
            metadata = self.store.get(live.session_id)
            if metadata is not None and metadata.get("status") == "open":
                metadata["status"] = "closed"
                metadata["closed_at"] = now_iso()
                metadata["last_error"] = message
                self.store.save(metadata)
        except Exception:
            logger.exception("标记采集会话失败状态时出错 session_id=%s", live.session_id)
        with self._lock:
            self._sessions.pop(live.session_id, None)

    def _wait_for_frame(self, live: _LiveSession, timeout: float):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with live.frame_lock:
                if live.latest_frame is not None:
                    return live.latest_frame.copy()
            if live.error:
                return None
            time.sleep(0.02)
        with live.frame_lock:
            if live.latest_frame is not None:
                return live.latest_frame.copy()
        return None

    def _store_session_or_404(self, canonical: str) -> dict[str, Any]:
        metadata = self.store.get(canonical)
        if metadata is None:
            raise AppError(404, CAMERA_SESSION_NOT_FOUND, "未找到该采集会话")
        return metadata

    def _view(
        self,
        metadata: dict[str, Any],
        live: _LiveSession | None = None,
    ) -> dict[str, Any]:
        return {
            "session_id": metadata["session_id"],
            "status": metadata.get("status", "closed"),
            "device_index": int(metadata.get("device_index", 0)),
            "requested_width": metadata.get("requested_width"),
            "requested_height": metadata.get("requested_height"),
            "actual_width": int(metadata.get("actual_width", 0)),
            "actual_height": int(metadata.get("actual_height", 0)),
            "fps": metadata.get("fps"),
            "fourcc": metadata.get("fourcc"),
            "read_fps": self._read_fps(live) if live is not None else None,
            "capture_count": len(metadata.get("captures", [])),
            "created_at": metadata.get("created_at", ""),
            "closed_at": metadata.get("closed_at"),
            "last_error": metadata.get("last_error"),
        }

    def _read_fps(self, live: _LiveSession) -> float | None:
        """返回会话打开以来的平均读取帧率；采样时间不足时返回 None。"""
        with live.frame_lock:
            frames = live.frames_read
            elapsed = time.monotonic() - live.started_at
        if frames <= 0 or elapsed < _MIN_FPS_WINDOW_SECONDS:
            return None
        return round(frames / elapsed, 1)

    def _canonical_id(self, value: str) -> str:
        try:
            return str(UUID(value))
        except (ValueError, TypeError) as exc:
            raise AppError(
                404, CAMERA_SESSION_NOT_FOUND, "未找到该采集会话"
            ) from exc

    def _record_lock(self, session_id: str) -> threading.Lock:
        return self._record_locks[hash(session_id) % len(self._record_locks)]

    def _reconcile_interrupted_sessions(self) -> None:
        for metadata in self.store.list_sessions():
            if metadata.get("status") != "open":
                continue
            session_id = metadata.get("session_id")
            if not isinstance(session_id, str):
                continue
            metadata["status"] = "closed"
            metadata["closed_at"] = now_iso()
            metadata["last_error"] = "server_restarted"
            try:
                self.store.save(metadata)
                logger.info(
                    "重启后关闭遗留采集会话 session_id=%s", session_id
                )
            except Exception:
                logger.exception(
                    "重启后更新遗留会话状态失败 session_id=%s", session_id
                )
