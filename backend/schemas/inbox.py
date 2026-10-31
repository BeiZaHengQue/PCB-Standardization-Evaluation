from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, Field

from backend.schemas.common import Issue
from backend.schemas.image import ImageAsset, InboxImage, InboxRole


class InboxUploadData(BaseModel):
    image: InboxImage
    # True 表示池里已有同一份内容，本次没有新建文件，image 指向既有记录。
    duplicate: bool = False


class InboxAssignRequest(BaseModel):
    image_ids: list[UUID] = Field(min_length=1)
    role: InboxRole


class InboxAutoSetupData(BaseModel):
    """标准图就位后自动链：板面处理 → 冻结模板 → 自动标注。

    前端拿 ``processing_job_id`` 开始轮询；后两步的结果挂在任务结果的
    ``auto_setup`` 字段里，这里只回报链有没有启动起来。
    """

    processing_job_id: str | None = None
    status: str | None = None
    deduplicated: bool = False
    # 链没能启动的原因；分配本身已经成功，图已经进套件。
    error: Issue | None = None


class InboxAssignData(BaseModel):
    role: InboxRole
    images: list[ImageAsset]
    warnings: list[Issue]
    # 只有 role=standard 才有：分配后自动跑整套「矫正 → 冻结模板 → 标注」。
    auto_setup: InboxAutoSetupData | None = None
