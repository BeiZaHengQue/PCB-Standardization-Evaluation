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


class InboxAssignData(BaseModel):
    role: InboxRole
    images: list[ImageAsset]
    warnings: list[Issue]
