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


class DetectionImageUploadData(BaseModel):
    image: ImageAsset


class DeleteImageData(BaseModel):
    """删除图片的结果；图片退回未分配池，不再物理删除。"""

    deleted: bool
    returned_to_inbox: bool
    kit_id: str
    image_id: str
    was_standard: bool
    removed_annotations: int
    removed_preparations: int
    inbox_image: InboxImage
