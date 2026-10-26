from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from backend.schemas.common import Issue
from backend.schemas.image import ImageAsset

InboxRole = Literal["standard", "detection"]


class InboxImage(BaseModel):
    """未分配池里的一张图；尚未归属任何套件，因此没有 kind。"""

    file_id: str
    relative_url: str
    thumbnail_url: str
    original_filename: str
    source_format: str
    content_type: str
    width: int
    height: int
    size_bytes: int
    intended_role: InboxRole | None = None
    uploaded_at: str


class InboxUploadData(BaseModel):
    image: InboxImage


class InboxAssignRequest(BaseModel):
    image_ids: list[UUID] = Field(min_length=1)
    role: InboxRole


class InboxAssignData(BaseModel):
    role: InboxRole
    images: list[ImageAsset]
    warnings: list[Issue]
