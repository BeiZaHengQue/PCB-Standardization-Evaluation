from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from backend.config.settings import Settings
from backend.core.errors import (
    CAPTURE_LIMIT_EXCEEDED,
    CAPTURE_SESSION_CLOSED,
    CAPTURE_SESSION_EXPIRED,
    CAPTURE_SESSION_NOT_FOUND,
    VALIDATION_ERROR,
    AppError,
)
from backend.services.image_service import ImageService
from backend.services.kit_service import KitService
from backend.services.job_service import JobService
from backend.storage.capture_store import CaptureStore
from backend.utils.time import now_iso

logger = logging.getLogger(__name__)

# 二维码有效期与待测图单批上限，2026-11-02 拍板。
CAPTURE_TTL_SECONDS = 3600
DETECTION_BATCH_LIMIT = 10
# 过期记录再保留一天：手机端还能看到「二维码已过期」，而不是莫名其妙的 404。
EXPIRED_RECORD_GRACE = timedelta(days=1)
CAPTURE_ROLES = ("standard", "detection")

STATUS_ACTIVE = "active"
STATUS_CONSUMED = "consumed"
STATUS_REVOKED = "revoked"
STATUS_EXPIRED = "expired"


class CaptureService:
    """扫码直传会话：token 绑定 kit_id + role，手机只负责传图。

    上传不做任何自动处理：标准图只保存并替换，自动链由电脑端单独触发。
    """

    def __init__(
        self,
        settings: Settings,
        store: CaptureStore,
        kit_service: KitService,
        image_service: ImageService,
        job_service: JobService,
    ) -> None:
        self.settings = settings
        self.store = store
        self.kit_service = kit_service
        self.image_service = image_service
        self.job_service = job_service

    # ---------------- 会话 ----------------

    def create(
        self, kit_id: str, role: str, *, base_url: str | None = None
    ) -> dict[str, Any]:
        """创建会话；同一套件同一用途的旧有效码自动作废，避免多个码并存。

        ``base_url`` 由 API 层按局域网地址拼好，二维码内容就是
        ``{base_url}/c/{token}``；直接调服务时回退到本机地址。
        """

        if role not in CAPTURE_ROLES:
            raise AppError(
                422,
                VALIDATION_ERROR,
                "role 只能是 standard 或 detection",
                details={"allowed": list(CAPTURE_ROLES)},
            )
        kit = self.kit_service.get(kit_id)
        # 已发布套件只读，上传时也过不去，不如在生成码时就说清楚。
        self.kit_service.assert_editable(kit, action="生成上传二维码")
        self.purge_expired()
        self._revoke_active(kit["id"], role)

        created_at = datetime.now().astimezone()
        token = secrets.token_urlsafe(24)
        resolved_base = base_url or f"http://127.0.0.1:{self.settings.port}"
        record = {
            "id": str(uuid4()),
            "token": token,
            "kit_id": kit["id"],
            "kit_name": kit.get("name") or "",
            "role": role,
            "status": STATUS_ACTIVE,
            # 二维码内容在创建时定死：之后网卡变化应重新生成码，而不是让旧码指向新地址。
            "url": f"{resolved_base.rstrip('/')}/c/{token}",
            "created_at": created_at.isoformat(timespec="microseconds"),
            "expires_at": (
                created_at + timedelta(seconds=CAPTURE_TTL_SECONDS)
            ).isoformat(timespec="microseconds"),
            "upload_count": 0,
            "image_ids": [],
            "updated_at": created_at.isoformat(timespec="microseconds"),
        }
        self.store.add(record)
        logger.info(
            "创建扫码直传会话 kit_id=%s role=%s session_id=%s",
            kit["id"],
            role,
            record["id"],
        )
        return record

    def detail(self, token: str) -> dict[str, Any]:
        """查询会话；过期也返回状态，供手机页与电脑端显示。"""

        record = self.store.get(token)
        if record is None:
            raise AppError(
                404,
                CAPTURE_SESSION_NOT_FOUND,
                "二维码无效或已失效，请在电脑端重新生成",
            )
        return self.view(record)

    def qr_url(self, token: str) -> str:
        """返回二维码要编码的手机页地址；记录不存在时报 404。"""

        record = self.store.get(token)
        if record is None:
            raise AppError(
                404,
                CAPTURE_SESSION_NOT_FOUND,
                "二维码无效或已失效，请在电脑端重新生成",
            )
        return record.get("url") or (
            f"http://127.0.0.1:{self.settings.port}/c/{token}"
        )

    def revoke(self, token: str) -> dict[str, Any]:
        record = self.store.get(token)
        if record is None:
            raise AppError(
                404,
                CAPTURE_SESSION_NOT_FOUND,
                "二维码无效或已失效，请在电脑端重新生成",
            )
        if record.get("status") == STATUS_ACTIVE:
            record["status"] = STATUS_REVOKED
            record["updated_at"] = now_iso()
            self.store.replace(record)
            logger.info("作废扫码直传会话 session_id=%s", record["id"])
        return self.view(record)

    def view(self, record: dict[str, Any]) -> dict[str, Any]:
        status = self._effective_status(record)
        kit_name = record.get("kit_name") or ""
        try:
            kit_name = self.kit_service.get(record["kit_id"]).get("name") or kit_name
        except AppError:
            # 套件已删除；保留创建时的名称快照，避免手机页显示空白。
            pass
        return {
            "id": record["id"],
            "kit_id": record["kit_id"],
            "kit_name": kit_name,
            "role": record["role"],
            "status": status,
            "expires_at": record["expires_at"],
            "upload_count": record.get("upload_count", 0),
            "limit": 1 if record["role"] == "standard" else DETECTION_BATCH_LIMIT,
        }

    # ---------------- 上传 ----------------

    def upload(
        self, token: str, *, filename: str | None, data: bytes
    ) -> dict[str, Any]:
        """手机上传一张图；返回图片与更新后的会话视图。"""

        record = self._require_active(token)
        kit = self.kit_service.get(record["kit_id"])
        role = record["role"]

        if role == "standard":
            self.kit_service.assert_editable(kit, action="更换标准图")
            self.job_service.assert_kit_idle(kit["id"])
            result = self.image_service.upload_standard_image(
                kit["id"], filename=filename, data=data
            )
            record["status"] = STATUS_CONSUMED
        else:
            self.kit_service.assert_editable(kit, action="新增待测图片")
            if record.get("upload_count", 0) >= DETECTION_BATCH_LIMIT:
                raise AppError(
                    409,
                    CAPTURE_LIMIT_EXCEEDED,
                    f"本批 {DETECTION_BATCH_LIMIT} 张已传满，"
                    "请在电脑端重新生成二维码",
                    details={"limit": DETECTION_BATCH_LIMIT},
                )
            result = self.image_service.upload_detection_image(
                kit["id"], filename=filename, data=data
            )

        record["upload_count"] = record.get("upload_count", 0) + 1
        record["image_ids"].append(result["image"]["id"])
        record["updated_at"] = now_iso()
        self.store.replace(record)
        logger.info(
            "扫码直传上传 session_id=%s role=%s file_id=%s count=%s",
            record["id"],
            role,
            result["image"]["id"],
            record["upload_count"],
        )
        return {"image": result["image"], "session": self.view(record)}

    # ---------------- 清理 ----------------

    def purge_expired(self) -> int:
        """删除过期超过宽限期的记录；返回删除条数。"""

        cutoff = datetime.now().astimezone() - EXPIRED_RECORD_GRACE

        def expired_before(record: dict[str, Any]) -> bool:
            expires_at = _parse_iso(record.get("expires_at"))
            return expires_at is None or expires_at < cutoff

        removed = self.store.purge_expired(expired_before)
        if removed:
            logger.info("清理过期扫码直传会话 count=%s", len(removed))
        return len(removed)

    # ---------------- 内部 ----------------

    def _revoke_active(self, kit_id: str, role: str) -> None:
        for record in self.store.list_all():
            if (
                record.get("kit_id") == kit_id
                and record.get("role") == role
                and self._effective_status(record) == STATUS_ACTIVE
            ):
                record["status"] = STATUS_REVOKED
                record["updated_at"] = now_iso()
                self.store.replace(record)

    def _require_active(self, token: str) -> dict[str, Any]:
        record = self.store.get(token)
        if record is None:
            raise AppError(
                404,
                CAPTURE_SESSION_NOT_FOUND,
                "二维码无效或已失效，请在电脑端重新生成",
            )
        status = self._effective_status(record)
        if status == STATUS_EXPIRED:
            raise AppError(
                410,
                CAPTURE_SESSION_EXPIRED,
                "二维码已过期，请在电脑端重新生成",
            )
        if status != STATUS_ACTIVE:
            raise AppError(
                409,
                CAPTURE_SESSION_CLOSED,
                "该二维码已使用或已作废",
            )
        return record

    def _effective_status(self, record: dict[str, Any]) -> str:
        status = record.get("status") or STATUS_ACTIVE
        if status != STATUS_ACTIVE:
            return status
        expires_at = _parse_iso(record.get("expires_at"))
        if expires_at is None or expires_at <= datetime.now().astimezone():
            return STATUS_EXPIRED
        return STATUS_ACTIVE


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    # 历史/手写记录可能缺时区；按本机时区补齐，避免与 now 比较时报错。
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed
