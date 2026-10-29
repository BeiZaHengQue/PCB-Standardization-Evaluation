from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, Field

from backend.schemas.common import Issue
from backend.schemas.image import ImageAsset, InboxImage, InboxRole


class InboxUploadData(BaseModel):
    image: InboxImage


class InboxAssignRequest(BaseModel):
    image_ids: list[UUID] = Field(min_length=1)
    role: InboxRole


class InboxAssignData(BaseModel):
    role: InboxRole
    images: list[ImageAsset]
    warnings: list[Issue]
