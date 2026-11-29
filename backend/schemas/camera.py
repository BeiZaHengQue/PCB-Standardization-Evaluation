from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.schemas.common import Issue
from backend.schemas.image import ImageAsset

CameraSessionStatus = Literal["open", "closed"]


class CameraDevice(BaseModel):
    index: int
    name: str | None
    available: bool
    backend: str


class CameraSessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_index: int = Field(ge=0, le=16)
    width: int | None = Field(default=None, ge=160, le=7680)
    height: int | None = Field(default=None, ge=120, le=4320)

    @model_validator(mode="after")
    def require_both_dimensions(self) -> "CameraSessionCreate":
        if (self.width is None) != (self.height is None):
            raise ValueError("width 和 height 必须同时提供或同时为 null")
        return self


class CameraSessionData(BaseModel):
    session_id: str
    status: CameraSessionStatus
    device_index: int
    requested_width: int | None = None
    requested_height: int | None = None
    actual_width: int
    actual_height: int
    fps: float | None = None
    fourcc: str | None = None
    read_fps: float | None = None
    capture_count: int
    created_at: str
    closed_at: str | None
    last_error: str | None


class CaptureCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None = None

    @field_validator("label")
    @classmethod
    def validate_label(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) > 80:
            raise ValueError("label 长度不能超过 80 个字符")
        return cleaned or None


class CaptureData(BaseModel):
    capture_id: str
    image: ImageAsset
    sequence: int
    label: str | None


class CloseSessionData(BaseModel):
    session_id: str
    status: Literal["closed"]
    # 关闭时自动导入套件的帧数、清理的拍照文件数、保留未处理的帧数。
    imported: int = 0
    cleaned: int = 0
    kept: int = 0
    warnings: list[Issue] = Field(default_factory=list)


class DeleteCaptureData(BaseModel):
    deleted: bool
    capture_id: str
