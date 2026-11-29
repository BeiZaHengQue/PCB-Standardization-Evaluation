from __future__ import annotations

from typing import Any


class AppError(Exception):
    """可安全返回给前端的业务错误。

    堆栈和本机路径只写日志，不放进响应。
    """

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


class StorageError(Exception):
    """本地持久化失败，属于未预期错误，对外统一返回 internal_error。"""


# 契约已列出的稳定错误码；新增码必须同步前端。
VALIDATION_ERROR = "validation_error"
KIT_NOT_FOUND = "kit_not_found"
FILE_NOT_FOUND = "file_not_found"
FILE_TYPE_NOT_SUPPORTED = "file_type_not_supported"
FILE_TOO_LARGE = "file_too_large"
IMAGE_DECODE_FAILED = "image_decode_failed"
CAMERA_UNAVAILABLE = "camera_unavailable"
CAPTURE_FAILED = "capture_failed"
CAMERA_SESSION_NOT_FOUND = "camera_session_not_found"
CAMERA_SESSION_CLOSED = "camera_session_closed"
# 扫码直传（手机拍图上传到指定套件）的会话，区别于相机采集会话。
CAPTURE_SESSION_NOT_FOUND = "capture_session_not_found"
CAPTURE_SESSION_EXPIRED = "capture_session_expired"
CAPTURE_SESSION_CLOSED = "capture_session_closed"
JOB_NOT_FOUND = "job_not_found"
JOB_INTERRUPTED = "job_interrupted"
JOB_NOT_CANCELLABLE = "job_not_cancellable"
KIT_HAS_RUNNING_JOBS = "kit_has_running_jobs"
STITCHING_INSUFFICIENT_IMAGES = "stitching_insufficient_images"
# 拼接采集帧上限；扫码直传待测图自 2026-11-03 起不限张数，不再返回该码。
CAPTURE_LIMIT_EXCEEDED = "capture_limit_exceeded"
STITCHING_FAILED = "stitching_failed"
IMAGE_QUALITY_REJECTED = "image_quality_rejected"
KIT_NOT_READY = "kit_not_ready"
KIT_NOT_PUBLISHABLE = "kit_not_publishable"
KIT_PUBLISHED_LOCKED = "kit_published_locked"
# 2026-11-29 起检测任务可并行，不再产生该错误；保留常量兼容旧客户端。
DETECTION_JOB_RUNNING = "detection_job_running"
IMAGE_IN_USE = "image_in_use"
# 标准图只能通过「更换」进入图片回收站，不能直接删除。
STANDARD_IMAGE_NOT_DELETABLE = "standard_image_not_deletable"
IMAGE_TRASH_ENTRY_NOT_FOUND = "image_trash_entry_not_found"
IMAGE_TRASH_RESTORE_CONFLICT = "image_trash_restore_conflict"
PREPARATION_NOT_FOUND = "preparation_not_found"
STANDARD_SOURCE_INVALID = "standard_source_invalid"
PROCESSING_FAILED = "processing_failed"
PROCESSING_BOARD_FAILED = "processing_board_failed"
REPORT_NOT_FOUND = "report_not_found"
DETECTION_RECORD_NOT_FOUND = "detection_record_not_found"
# 回收站里的检测记录：条目不存在，或还原时同 id 记录已存在（冲突）。
TRASH_RECORD_NOT_FOUND = "trash_record_not_found"
DETECTION_RECORD_RESTORE_CONFLICT = "detection_record_restore_conflict"
DETECTION_FAILED = "detection_failed"
ANNOTATION_NOT_FOUND = "annotation_not_found"
# 已确认标注的位置冻结；要移动先取消确认（status 改为 candidate）。
ANNOTATION_LOCKED = "annotation_locked"
# 已确认标注之间位号重复；位号未知（None/空白）不参与。
DUPLICATE_REFERENCE_DESIGNATOR = "duplicate_reference_designator"
MODEL_NOT_READY = "model_not_ready"
MODEL_RESULT_NOT_FOUND = "model_result_not_found"
INFERENCE_FAILED = "inference_failed"
INTERNAL_ERROR = "internal_error"
NOT_FOUND = "not_found"
METHOD_NOT_ALLOWED = "method_not_allowed"
