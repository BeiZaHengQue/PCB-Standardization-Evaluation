from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from backend.schemas.image import ImageAsset

CaptureRole = Literal["standard", "detection"]
CaptureStatus = Literal["active", "consumed", "revoked", "expired"]


class CaptureSessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: CaptureRole


class CaptureSessionData(BaseModel):
    """会话状态；手机页与电脑端轮询共用，不含 token。

    ``limit`` 是该用途本批可上传的张数：标准图固定 1，待测图 10。
    """

    id: str
    kit_id: str
    kit_name: str
    role: CaptureRole
    status: CaptureStatus
    expires_at: str
    upload_count: int
    limit: int


class CaptureSessionStartedData(CaptureSessionData):
    """电脑端创建会话后拿到的东西：手机扫码地址与二维码图片地址。"""

    token: str
    url: str
    qr_png_url: str


class CaptureUploadData(BaseModel):
    image: ImageAsset
    session: CaptureSessionData
