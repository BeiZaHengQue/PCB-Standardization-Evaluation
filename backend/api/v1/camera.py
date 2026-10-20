from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.responses import CAMERA_ERROR_RESPONSES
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
) -> SingleResponse[CloseSessionData]:
    result = container.camera_service.close_session(str(session_id))
    return SingleResponse[CloseSessionData](
        data=CloseSessionData(**result), request_id=request_id
    )
