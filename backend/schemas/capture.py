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

    ``limit`` 是该用途可上传的张数上限：标准图固定 1，待测图为 ``None``——
    表示有效期内不限张数（2026-11-03 起取消单会话 10 张上限）。
    """

    id: str
    kit_id: str
    kit_name: str
    role: CaptureRole
    status: CaptureStatus
    expires_at: str
    upload_count: int
    limit: int | None


class CaptureNetworkInfo(BaseModel):
    """手机要连的局域网网络；``ssid`` 取不到（未连 Wi-Fi、非 Windows）时为空串。

    电脑端弹窗在二维码下面显示「当前网络：<ssid>（<ip>）」，让用户能对着手机
    核对是不是同一个 Wi-Fi。
    """

    ip: str
    ssid: str


class CaptureSessionStartedData(CaptureSessionData):
    """电脑端创建会话后拿到的东西：手机扫码地址与二维码图片地址。"""

    token: str
    url: str
    qr_png_url: str
    network: CaptureNetworkInfo


class CaptureUploadData(BaseModel):
    image: ImageAsset
    session: CaptureSessionData
    # 同一张图已在套件里时复用，不重复落盘。
    duplicate: bool = False
