from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from backend.schemas.common import Issue

ImageKind = Literal[
    "standard_uploaded",
    "standard_stitched",
    "camera_capture",
    "detection_uploaded",
]
JobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]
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


class ImageAsset(BaseModel):
    id: str
    kind: ImageKind
    original_filename: str
    content_type: str
    width: int
    height: int
    relative_url: str
    created_at: str
    # 原始编码（JPEG/PNG/HEIF）与实际落盘字节数；HEIC 转码后两者会不同。
    size_bytes: int | None = None
    source_format: str | None = None


class AnnotationJobRef(BaseModel):
    job_id: str
    status: JobStatus
    deduplicated: bool = False


class StandardImageUploadData(BaseModel):
    image: ImageAsset
    annotation_job: AnnotationJobRef | None
    warnings: list[Issue]
    # 同套件同用途已存在相同内容时直接复用，不重复落盘。
    duplicate: bool = False


class DetectionImageUploadData(BaseModel):
    image: ImageAsset
    duplicate: bool = False


class DeleteImageData(BaseModel):
    """删除待测图的结果；图片移入图片回收站，保留期内可还原。"""

    deleted: bool
    trashed: bool
    kit_id: str
    image_id: str
    entry_id: str
    kind: Literal["standard", "detection"]
    removed_annotations: int
    removed_preparations: int


class ImageTrashEntry(BaseModel):
    """图片回收站条目；缩略图走 thumbnail_url。"""

    entry_id: str
    kit_id: str
    kind: Literal["standard", "detection"]
    image_id: str
    original_filename: str
    content_type: str
    width: int | None = None
    height: int | None = None
    size_bytes: int | None = None
    # delete：套件内删除待测图；replace_standard：换标准图时被换下的旧图。
    source: Literal["delete", "replace_standard"]
    deleted_at: str
    expires_at: str
    thumbnail_url: str


class RestoreImageTrashData(BaseModel):
    restored: bool = True
    entry_id: str
    image_id: str
    kind: Literal["standard", "detection"]


class PurgeImageTrashData(BaseModel):
    deleted: bool = True
    entry_id: str
