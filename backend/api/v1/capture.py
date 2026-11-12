from __future__ import annotations

import io
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated
from uuid import UUID

import qrcode
from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, Response

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.v1.images import read_upload_limited
from backend.schemas.capture import (
    CaptureSessionCreate,
    CaptureSessionData,
    CaptureSessionStartedData,
    CaptureUploadData,
)
from backend.schemas.common import ErrorResponse, SingleResponse
from backend.utils.network import lan_addresses, wifi_ssid

# 扫码直传的两类入口：
# - ``/api/v1/kits/{kit_id}/capture-sessions`` 电脑端创建码
# - ``/api/v1/capture/{token}`` 手机端查询、上传
# - ``/c/{token}`` 后端托管的零依赖手机页
router = APIRouter(prefix="/capture", tags=["capture"])
kit_router = APIRouter(prefix="/kits", tags=["capture"])
session_router = APIRouter(prefix="/capture-sessions", tags=["capture"])
public_router = APIRouter(tags=["capture"])

CAPTURE_ERROR_RESPONSES = {
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    410: {"model": ErrorResponse},
    413: {"model": ErrorResponse},
    415: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
    500: {"model": ErrorResponse},
}

# 手机页是后端托管的静态 HTML，不放前端构建产物里，部署时随后端一起走。
CAPTURE_PAGE = Path(__file__).resolve().parents[1] / "pages" / "capture.html"


def _base_url(request: Request, port: int) -> str:
    """拼手机可访问的基址。

    电脑端创建会话时请求通常来自 ``127.0.0.1``，直接拿 Host 会生成手机打不开
    的二维码；本机地址一律换成默认路由网卡的局域网 IP。

    Host 只有确实挂在本机网卡上才采信：换过网络后浏览器地址栏可能还留着旧网段
    的 IP，照着写进二维码会让手机必然超时（2026-11-03 真机踩过）。主机名
    （``DESKTOP-XXX``、``testserver``）手机不一定能解析，同样走回退。
    """

    addresses = lan_addresses()
    host = request.headers.get("host") or f"127.0.0.1:{port}"
    hostname = host.split(":")[0]
    if hostname not in addresses:
        lan = addresses[0] if addresses else ""
        if lan:
            return f"http://{lan}:{port}"
        return f"http://127.0.0.1:{port}"
    return f"{request.url.scheme}://{host}"


def _lan_ip(request: Request, port: int) -> str:
    """给电脑端显示「当前网络」用，与 ``_base_url`` 选中的地址保持一致。"""

    addresses = lan_addresses()
    hostname = (request.headers.get("host") or f"127.0.0.1:{port}").split(":")[0]
    if hostname in addresses:
        return hostname
    return addresses[0] if addresses else "127.0.0.1"


@kit_router.post(
    "/{kit_id}/capture-sessions",
    response_model=SingleResponse[CaptureSessionStartedData],
    status_code=201,
    responses=CAPTURE_ERROR_RESPONSES,
)
def create_capture_session(
    kit_id: UUID,
    payload: CaptureSessionCreate,
    container: ContainerDep,
    request_id: RequestIdDep,
    request: Request,
) -> SingleResponse[CaptureSessionStartedData]:
    """给指定套件生成一个扫码上传码；同一用途的旧有效码自动作废。"""

    base_url = _base_url(request, container.settings.port)
    record = container.capture_service.create(
        str(kit_id), payload.role, base_url=base_url
    )
    data = {
        **container.capture_service.view(record),
        "token": record["token"],
        "url": record["url"],
        "qr_png_url": f"/api/v1/capture/{record['token']}/qr.png",
        # 电脑端二维码弹窗显示「当前网络：<ssid>（<ip>）」，方便手机对照连网。
        "network": {
            "ip": _lan_ip(request, container.settings.port),
            "ssid": wifi_ssid(),
        },
    }
    return SingleResponse[CaptureSessionStartedData](
        data=CaptureSessionStartedData(**data), request_id=request_id
    )


@router.get(
    "/{token}",
    response_model=SingleResponse[CaptureSessionData],
    responses=CAPTURE_ERROR_RESPONSES,
)
def get_capture_session(
    token: str,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[CaptureSessionData]:
    """手机页打开时校验会话；电脑端可轮询这里看已收到几张。"""

    data = container.capture_service.detail(token)
    return SingleResponse[CaptureSessionData](
        data=CaptureSessionData(**data), request_id=request_id
    )


@router.post(
    "/{token}/images",
    response_model=SingleResponse[CaptureUploadData],
    status_code=201,
    responses=CAPTURE_ERROR_RESPONSES,
)
async def upload_capture_image(
    token: str,
    container: ContainerDep,
    request_id: RequestIdDep,
    file: Annotated[UploadFile, File(...)],
) -> SingleResponse[CaptureUploadData]:
    """手机上传一张图。标准图上传成功即消费会话；待测图按批计数。"""

    data = await read_upload_limited(file, container.settings.max_upload_bytes)
    result = container.capture_service.upload(
        token, filename=file.filename, data=data
    )
    return SingleResponse[CaptureUploadData](
        data=CaptureUploadData(**result), request_id=request_id
    )


@router.get(
    "/{token}/qr.png",
    responses=CAPTURE_ERROR_RESPONSES,
    response_class=Response,
)
def get_capture_qr(token: str, container: ContainerDep) -> Response:
    """离线生成二维码 PNG，内容就是手机页地址；不依赖任何外部服务。"""

    url = container.capture_service.qr_url(token)
    qr = qrcode.QRCode(
        box_size=8,
        border=2,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
    )
    qr.add_data(url)
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return Response(
        content=buffer.getvalue(),
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


@session_router.delete(
    "/{token}",
    response_model=SingleResponse[CaptureSessionData],
    responses=CAPTURE_ERROR_RESPONSES,
)
def revoke_capture_session(
    token: str,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[CaptureSessionData]:
    """手动作废二维码；已上传的图片不受影响。"""

    data = container.capture_service.revoke(token)
    return SingleResponse[CaptureSessionData](
        data=CaptureSessionData(**data), request_id=request_id
    )


def _auto_mobile_page_url(request: Request, token: str) -> str | None:
    """局域网访问且未配置时，默认把扫码页接到开发前端 5173。"""

    host = request.url.hostname
    if not host:
        return None
    try:
        address = ip_address(host)
    except ValueError:
        return None
    if not (address.is_private or address.is_loopback):
        return None
    authority = f"[{host}]" if ":" in host else host
    return f"http://{authority}:5173/#/c/{token}"


@public_router.get("/c/{token}", include_in_schema=False)
def capture_page(
    token: str,
    container: ContainerDep,
    request: Request,
) -> Response:
    """手机扫码打开的上传页；配置了前端地址就 302，否则返回兜底页。"""

    mobile_page_url = container.settings.mobile_page_url
    if mobile_page_url and "{token}" in mobile_page_url:
        location = mobile_page_url.replace("{token}", token)
    else:
        location = _auto_mobile_page_url(request, token)

    if location:
        return RedirectResponse(
            location,
            status_code=302,
            headers={"Cache-Control": "no-store"},
        )

    return FileResponse(
        CAPTURE_PAGE,
        media_type="text/html; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )
