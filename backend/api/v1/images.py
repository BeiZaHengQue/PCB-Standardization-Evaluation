from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, UploadFile

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.responses import IMAGE_ERROR_RESPONSES, KIT_ERROR_RESPONSES
from backend.core.errors import FILE_TOO_LARGE, AppError
from backend.schemas.common import ListResponse, ResponseMeta, SingleResponse
from backend.schemas.image import (
    DeleteImageData,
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
    deprecated=True,
)
async def upload_standard_image(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
    file: Annotated[UploadFile, File(...)],
    auto_annotate: Annotated[bool, Form()] = True,
) -> SingleResponse[StandardImageUploadData]:
    """直传一张标准图进套件。

    **已弃用**：标准图先传未分配池（``intended_role=standard``），再经
    ``POST /kits/{kit_id}/inbox-images`` 分配；分配后后端自动跑
    「板面处理 → 冻结模板 → 自动标注」。保留此接口只为兼容已有调用方。
    """

    # 已发布套件必须先下线；自动标注等任务运行中也不允许换标准图。
    kit = container.kit_service.get(str(kit_id))
    container.kit_service.assert_editable(kit, action="更换标准图")
    container.job_service.assert_kit_idle(str(kit_id))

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
    deprecated=True,
)
async def upload_detection_image(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
    file: Annotated[UploadFile, File(...)],
) -> SingleResponse[DetectionImageUploadData]:
    """上传待测板图片；不会修改套件的标准图或标准模板引用。

    **已弃用**：套件只装标准侧，待测图一律走未分配池（``POST /inbox/images``
    带 ``intended_role=detection``，再由 ``detection-jobs/from-inbox`` 提交检测）。
    保留此接口只为兼容已有调用方，前端不接。
    """

    # 新增待测图同样改动了套件内容，已发布时先下线。
    kit = container.kit_service.get(str(kit_id))
    container.kit_service.assert_editable(kit, action="新增待测图片")

    data = await read_upload_limited(file, container.settings.max_upload_bytes)
    result = container.image_service.upload_detection_image(
        str(kit_id), filename=file.filename, data=data
    )
    return SingleResponse[DetectionImageUploadData](
        data=DetectionImageUploadData(**result), request_id=request_id
    )


@router.delete(
    "/{kit_id}/images/{image_id}",
    response_model=SingleResponse[DeleteImageData],
    responses=IMAGE_ERROR_RESPONSES,
)
def delete_image(
    kit_id: UUID,
    image_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[DeleteImageData]:
    # 有排队/运行中的任务时删图会让任务读到已删除的文件。
    container.job_service.assert_kit_idle(str(kit_id))
    # 删除图片不再是物理删除：图退回未分配池，7 天内可重新分配或手动删除。
    result = container.inbox_service.return_from_kit(str(kit_id), str(image_id))
    return SingleResponse[DeleteImageData](
        data=DeleteImageData(**result), request_id=request_id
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
