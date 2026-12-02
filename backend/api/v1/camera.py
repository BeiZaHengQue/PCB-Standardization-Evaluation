from __future__ import annotations

import logging
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.responses import CAMERA_ERROR_RESPONSES
from backend.api.v1.images import _mark_capture_imported, _read_registered_image
from backend.core.errors import AppError
from backend.schemas.camera import (
    CameraDevice,
    CameraSessionCreate,
    CameraSessionData,
    CaptureCreate,
    CaptureData,
    CloseSessionData,
    DeleteCaptureData,
)
from backend.schemas.common import SingleResponse
from backend.services.image_service import IMAGE_ORIGIN_CAMERA

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/camera", tags=["camera"])


@router.get(
    "/devices",
    response_model=SingleResponse[list[CameraDevice]],
    responses=CAMERA_ERROR_RESPONSES,
)
def list_devices(
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[list[CameraDevice]]:
    devices = container.camera_service.list_devices()
    return SingleResponse[list[CameraDevice]](
        data=[CameraDevice(**device) for device in devices],
        request_id=request_id,
    )


@router.post(
    "/sessions",
    response_model=SingleResponse[CameraSessionData],
    status_code=201,
    responses=CAMERA_ERROR_RESPONSES,
)
def open_session(
    payload: CameraSessionCreate,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[CameraSessionData]:
    session = container.camera_service.open_session(
        payload.device_index, payload.width, payload.height
    )
    return SingleResponse[CameraSessionData](
        data=CameraSessionData(**session), request_id=request_id
    )


@router.get(
    "/sessions/{session_id}",
    response_model=SingleResponse[CameraSessionData],
    responses=CAMERA_ERROR_RESPONSES,
)
def get_session(
    session_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[CameraSessionData]:
    session = container.camera_service.get_session(str(session_id))
    return SingleResponse[CameraSessionData](
        data=CameraSessionData(**session), request_id=request_id
    )


@router.post(
    "/sessions/{session_id}/captures",
    response_model=SingleResponse[CaptureData],
    status_code=201,
    responses=CAMERA_ERROR_RESPONSES,
)
def capture(
    session_id: UUID,
    payload: CaptureCreate,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[CaptureData]:
    capture_data = container.camera_service.capture(
        str(session_id), payload.label
    )
    return SingleResponse[CaptureData](
        data=CaptureData(**capture_data), request_id=request_id
    )


@router.get(
    "/sessions/{session_id}/captures",
    response_model=SingleResponse[list[CaptureData]],
    responses=CAMERA_ERROR_RESPONSES,
)
def list_captures(
    session_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[list[CaptureData]]:
    captures = container.camera_service.list_captures(str(session_id))
    return SingleResponse[list[CaptureData]](
        data=[CaptureData(**capture) for capture in captures],
        request_id=request_id,
    )


@router.get(
    "/sessions/{session_id}/preview",
    response_class=Response,
    responses=CAMERA_ERROR_RESPONSES,
)
def preview(
    session_id: UUID,
    container: ContainerDep,
    width: Annotated[int | None, Query(ge=160, le=1920)] = None,
) -> Response:
    data = container.camera_service.preview_jpeg(str(session_id), width)
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )


@router.delete(
    "/sessions/{session_id}/captures/{capture_id}",
    response_model=SingleResponse[DeleteCaptureData],
    responses=CAMERA_ERROR_RESPONSES,
)
def delete_capture(
    session_id: UUID,
    capture_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[DeleteCaptureData]:
    result = container.camera_service.delete_capture(
        str(session_id), str(capture_id)
    )
    return SingleResponse[DeleteCaptureData](
        data=DeleteCaptureData(**result), request_id=request_id
    )


@router.delete(
    "/sessions/{session_id}",
    response_model=SingleResponse[CloseSessionData],
    responses=CAMERA_ERROR_RESPONSES,
)
def close_session(
    session_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
    kit_id: UUID | None = None,
    role: Literal["standard", "detection"] | None = None,
) -> SingleResponse[CloseSessionData]:
    """关闭采集会话，并处理该会话拍下但没导入的图。

    - 会话里已有导入记录：其余拍照视为废片，直接清理文件；
    - 一张都没导入：传了 ``kit_id`` 与 ``role`` 就自动导入
      （标准图只导最后一张，待测图逐张导入），成功后清理原文件；
      没传去向则保留文件等前端处理；
    - 导入失败（套件已发布、任务运行中）保留文件并返回 ``warnings``。
    """

    summary = _finalize_captures(
        container, str(session_id), kit_id, role
    )
    result = container.camera_service.close_session(str(session_id))
    result.update(summary)
    return SingleResponse[CloseSessionData](
        data=CloseSessionData(**result), request_id=request_id
    )


def _finalize_captures(
    container: Any,
    session_id: str,
    kit_id: UUID | None,
    role: Literal["standard", "detection"] | None,
) -> dict[str, Any]:
    """关闭会话前处理拍照文件，返回导入/清理/保留统计。"""

    captures = container.camera_service.list_captures(session_id)
    if not captures:
        return {"imported": 0, "cleaned": 0, "kept": 0, "warnings": []}

    already_imported = any(c.get("imported_image_id") for c in captures)
    if already_imported:
        # 已导入过：套件里已有副本，其余拍照都当废片清理。
        ids = [str(cap["capture_id"]) for cap in captures]
        cleaned = container.camera_service.discard_captures(session_id, ids)
        return {
            "imported": 0,
            "cleaned": cleaned,
            "kept": 0,
            "warnings": [],
        }

    if kit_id is None or role is None:
        # 不知道导入去向，保留文件等前端显式处理。
        return {
            "imported": 0,
            "cleaned": 0,
            "kept": len(captures),
            "warnings": [],
        }

    # 标准图只导入最后一张，避免覆盖用户已确认的那张；待测图逐张导入。
    candidates = (
        captures if role == "detection" else captures[-1:]
    )
    warnings: list[dict[str, str]] = []
    imported_ids: list[str] = []
    for capture in candidates:
        capture_id = str(capture["capture_id"])
        try:
            data, record = _read_registered_image(
                container, str(capture["image"]["id"])
            )
            filename = record.get("original_filename")
            if role == "standard":
                result = container.image_service.upload_standard_image(
                    str(kit_id),
                    filename=filename if isinstance(filename, str) else None,
                    data=data,
                    origin=IMAGE_ORIGIN_CAMERA,
                )
            else:
                result = container.image_service.upload_detection_image(
                    str(kit_id),
                    filename=filename if isinstance(filename, str) else None,
                    data=data,
                    origin=IMAGE_ORIGIN_CAMERA,
                )
            _mark_capture_imported(
                container, record, str(result["image"]["id"])
            )
            imported_ids.append(capture_id)
        except AppError as exc:
            warnings.append({"code": exc.code, "message": exc.message})
        except Exception:  # noqa: BLE001 - 单张失败不影响其它拍照
            logger.exception(
                "关闭会话时导入拍照失败 session_id=%s capture_id=%s",
                session_id,
                capture_id,
            )
            warnings.append(
                {"code": "import_failed", "message": "拍照导入失败"}
            )

    if role == "standard" and imported_ids:
        # 标准图只需一张，其余拍照是废片。
        cleaned_ids = [str(cap["capture_id"]) for cap in captures]
    else:
        cleaned_ids = imported_ids
    cleaned = (
        container.camera_service.discard_captures(session_id, cleaned_ids)
        if cleaned_ids
        else 0
    )
    return {
        "imported": len(imported_ids),
        "cleaned": cleaned,
        "kept": len(captures) - cleaned,
        "warnings": warnings,
    }
