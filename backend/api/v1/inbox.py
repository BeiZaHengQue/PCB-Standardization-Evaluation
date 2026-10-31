from __future__ import annotations

import logging
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, UploadFile
from fastapi.responses import FileResponse, Response

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.responses import IMAGE_ERROR_RESPONSES, KIT_ERROR_RESPONSES
from backend.api.v1.images import read_upload_limited
from backend.core.errors import INTERNAL_ERROR, AppError
from backend.schemas.common import Issue, ListResponse, ResponseMeta, SingleResponse
from backend.schemas.inbox import (
    InboxAssignData,
    InboxAssignRequest,
    InboxAutoSetupData,
    InboxImage,
    InboxRole,
    InboxUploadData,
)
from backend.services.job_service import JobService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/inbox", tags=["inbox"])


@router.post(
    "/images",
    response_model=SingleResponse[InboxUploadData],
    status_code=201,
    responses=IMAGE_ERROR_RESPONSES,
)
async def upload_inbox_image(
    container: ContainerDep,
    request_id: RequestIdDep,
    file: Annotated[UploadFile, File(...)],
    intended_role: Annotated[InboxRole, Form()],
) -> SingleResponse[InboxUploadData]:
    """上传：必须选择标准图还是待测图，图进对应的物理未分配池。"""

    data = await read_upload_limited(file, container.settings.max_upload_bytes)
    image, duplicate = container.inbox_service.upload(
        filename=file.filename, data=data, role=intended_role
    )
    return SingleResponse[InboxUploadData](
        data=InboxUploadData(image=InboxImage(**image), duplicate=duplicate),
        request_id=request_id,
    )


@router.get(
    "/images",
    response_model=ListResponse[InboxImage],
    responses=IMAGE_ERROR_RESPONSES,
)
def list_inbox_images(
    container: ContainerDep,
    request_id: RequestIdDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    role: Annotated[InboxRole | None, Query()] = None,
) -> ListResponse[InboxImage]:
    images, total = container.inbox_service.list_images(
        limit=limit, offset=offset, role=role
    )
    return ListResponse[InboxImage](
        data=[InboxImage(**image) for image in images],
        meta=ResponseMeta(total=total, limit=limit, offset=offset),
        request_id=request_id,
    )


@router.get(
    "/images/{file_id}/thumbnail",
    responses={404: {"model": dict}},
)
def get_inbox_thumbnail(file_id: UUID, container: ContainerDep) -> FileResponse:
    path = container.inbox_service.thumbnail_path(str(file_id))
    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/images/{file_id}", status_code=204)
def delete_inbox_image(file_id: UUID, container: ContainerDep) -> Response:
    container.inbox_service.delete(str(file_id))
    return Response(status_code=204)


# 分配挂在套件命名空间下：动作结果是把图挂到该套件。
kit_router = APIRouter(prefix="/kits", tags=["inbox"])


@kit_router.post(
    "/{kit_id}/inbox-images",
    response_model=SingleResponse[InboxAssignData],
    status_code=201,
    responses=KIT_ERROR_RESPONSES,
)
def assign_inbox_images(
    kit_id: UUID,
    payload: InboxAssignRequest,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[InboxAssignData]:
    """从未分配池挑图分配给套件。

    ``role=standard`` 只允许一张，并会把套件标准图切到该图，随后**自动**
    接着跑「板面处理 → 冻结模板 → 自动标注」；前端只要拿 ``auto_setup``
    里的任务 id 开始轮询，不用再逐个调后面的接口。
    """

    if payload.role == "standard":
        container.job_service.assert_kit_idle(str(kit_id))
    result = container.inbox_service.assign(
        str(kit_id),
        image_ids=[str(image_id) for image_id in payload.image_ids],
        role=payload.role,
    )
    auto_setup = None
    if payload.role == "standard" and result.get("images"):
        auto_setup = _start_auto_setup(
            container.job_service, str(kit_id), result["images"][0]["id"]
        )
    return SingleResponse[InboxAssignData](
        data=InboxAssignData(**result, auto_setup=auto_setup),
        request_id=request_id,
    )


def _start_auto_setup(
    job_service: JobService, kit_id: str, image_id: str
) -> InboxAutoSetupData:
    """标准图进套件后立刻启动自动链；启动失败不推翻已经成功的分配。"""

    try:
        created = job_service.start_standard_setup(kit_id, image_id)
    except AppError as exc:
        logger.warning(
            "标准图自动链启动失败 kit_id=%s code=%s", kit_id, exc.code
        )
        return InboxAutoSetupData(
            error=Issue(code=exc.code, message=exc.message)
        )
    except Exception:
        logger.exception("标准图自动链启动异常 kit_id=%s", kit_id)
        return InboxAutoSetupData(
            error=Issue(
                code=INTERNAL_ERROR, message="自动处理没能启动，请重新上传标准图"
            )
        )
    return InboxAutoSetupData(
        processing_job_id=created.get("job_id"),
        status=created.get("status"),
        deduplicated=bool(created.get("deduplicated")),
    )
