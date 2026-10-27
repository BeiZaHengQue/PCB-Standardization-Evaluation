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
    deleted: bool
    kit_id: str
    image_id: str
    was_standard: bool
    removed_annotations: int
    removed_preparations: int
