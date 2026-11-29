from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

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
    # 同套件同用途已存在相同内容时直接复用，不重复落盘。
    duplicate: bool = False


class DetectionImageUploadData(BaseModel):
    image: ImageAsset
    duplicate: bool = False


class ExistingFileRef(BaseModel):
    """引用一个已登记的文件（如电脑摄像头拍照结果）。

    电脑摄像头入口由后端 ``/camera`` 接口拍照，照片先登记在 ``file_registry``，
    再通过 ``from-file`` 接口导入套件；这样浏览器不需要摄像头权限，局域网
    HTTP 访问也不受 ``getUserMedia`` 安全上下文限制。
    """

    model_config = ConfigDict(extra="forbid")

    file_id: str = Field(min_length=1)
    # 仅标准图导入使用：保存后是否自动建自动标注任务（与上传入口一致）。
    auto_annotate: bool = True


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
