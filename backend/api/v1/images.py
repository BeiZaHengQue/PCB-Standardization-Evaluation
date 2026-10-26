from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, UploadFile

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.responses import IMAGE_ERROR_RESPONSES, KIT_ERROR_RESPONSES
from backend.core.errors import FILE_TOO_LARGE, AppError
from backend.schemas.common import ListResponse, ResponseMeta, SingleResponse
from backend.schemas.image import (
    DetectionImageUploadData,
    ImageAsset,
    StandardImageUploadData,
)

router = APIRouter(prefix="/kits", tags=["images"])


async def read_upload_limited(file: UploadFile, max_bytes: int) -> bytes:
    """读取上传内容；``max_bytes <= 0`` 表示不限制（本地运行默认）。"""

    if max_bytes <= 0:
        return await file.read()

    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise AppError(
                413,
                FILE_TOO_LARGE,
                "上传文件超过大小限制",
                details={"max_bytes": max_bytes},
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.post(
    "/{kit_id}/standard-image",
    response_model=SingleResponse[StandardImageUploadData],
    status_code=201,
    responses=IMAGE_ERROR_RESPONSES,
)
async def upload_standard_image(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
    file: Annotated[UploadFile, File(...)],
    auto_annotate: Annotated[bool, Form()] = True,
) -> SingleResponse[StandardImageUploadData]:
    data = await read_upload_limited(file, container.settings.max_upload_bytes)
    result = container.image_service.upload_standard_image(
        str(kit_id),
        filename=file.filename,
        data=data,
    )
    if auto_annotate:
        try:
            result["annotation_job"] = (
                container.job_service.create_auto_annotation_job(
                    str(kit_id), image_id=result["image"]["id"]
                )
            )
        except AppError as exc:
            # 标准图已保存成功；自动标注启动失败只提示，不回滚上传。
            result["warnings"].append(
                {"code": exc.code, "message": exc.message}
            )
    return SingleResponse[StandardImageUploadData](
        data=StandardImageUploadData(**result), request_id=request_id
    )


@router.post(
    "/{kit_id}/images",
    response_model=SingleResponse[DetectionImageUploadData],
    status_code=201,
    responses=IMAGE_ERROR_RESPONSES,
)
async def upload_detection_image(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
    file: Annotated[UploadFile, File(...)],
) -> SingleResponse[DetectionImageUploadData]:
    """上传待测板图片；不会修改套件的标准图或标准模板引用。"""

    data = await read_upload_limited(file, container.settings.max_upload_bytes)
    result = container.image_service.upload_detection_image(
        str(kit_id), filename=file.filename, data=data
    )
    return SingleResponse[DetectionImageUploadData](
        data=DetectionImageUploadData(**result), request_id=request_id
    )


@router.get(
    "/{kit_id}/images",
    response_model=ListResponse[ImageAsset],
    responses=KIT_ERROR_RESPONSES,
)
def list_images(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ListResponse[ImageAsset]:
    images, total = container.image_service.list_images(
        str(kit_id), limit=limit, offset=offset
    )
    return ListResponse[ImageAsset](
        data=[ImageAsset(**image) for image in images],
        meta=ResponseMeta(total=total, limit=limit, offset=offset),
        request_id=request_id,
    )
