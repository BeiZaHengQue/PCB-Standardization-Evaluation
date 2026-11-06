from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.responses import (
    KIT_DELETE_ERROR_RESPONSES,
    KIT_ERROR_RESPONSES,
    KIT_PUBLISH_ERROR_RESPONSES,
)
from backend.schemas.common import ListResponse, ResponseMeta, SingleResponse
from backend.schemas.kit import (
    DeleteKitData,
    KitCreate,
    KitDetail,
    KitPatch,
    KitStatus,
    KitSummary,
)

router = APIRouter(prefix="/kits", tags=["kits"])


@router.get(
    "",
    response_model=ListResponse[KitSummary],
    responses=KIT_ERROR_RESPONSES,
)
def list_kits(
    container: ContainerDep,
    request_id: RequestIdDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    status: KitStatus | None = None,
    q: str | None = None,
) -> ListResponse[KitSummary]:
    kits, total = container.kit_service.list(
        limit=limit, offset=offset, status=status, q=q
    )
    items = [KitSummary(**container.kit_service.summary_view(kit)) for kit in kits]
    return ListResponse[KitSummary](
        data=items,
        meta=ResponseMeta(total=total, limit=limit, offset=offset),
        request_id=request_id,
    )


@router.post(
    "",
    response_model=SingleResponse[KitDetail],
    status_code=201,
    responses=KIT_ERROR_RESPONSES,
)
def create_kit(
    payload: KitCreate,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[KitDetail]:
    kit = container.kit_service.create(payload)
    return SingleResponse[KitDetail](
        data=KitDetail(**container.kit_service.detail_view(kit)),
        request_id=request_id,
    )


@router.get(
    "/{kit_id}",
    response_model=SingleResponse[KitDetail],
    responses=KIT_ERROR_RESPONSES,
)
def get_kit(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[KitDetail]:
    kit = container.kit_service.get(str(kit_id))
    return SingleResponse[KitDetail](
        data=KitDetail(**container.kit_service.detail_view(kit)),
        request_id=request_id,
    )


@router.patch(
    "/{kit_id}",
    response_model=SingleResponse[KitDetail],
    responses=KIT_ERROR_RESPONSES,
)
def patch_kit(
    kit_id: UUID,
    payload: KitPatch,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[KitDetail]:
    kit = container.kit_service.patch(str(kit_id), payload)
    return SingleResponse[KitDetail](
        data=KitDetail(**container.kit_service.detail_view(kit)),
        request_id=request_id,
    )


@router.post(
    "/{kit_id}/publish",
    response_model=SingleResponse[KitDetail],
    responses=KIT_PUBLISH_ERROR_RESPONSES,
)
def publish_kit(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[KitDetail]:
    kit = container.kit_service.publish(str(kit_id))
    return SingleResponse[KitDetail](
        data=KitDetail(**container.kit_service.detail_view(kit)),
        request_id=request_id,
    )


@router.post(
    "/{kit_id}/unpublish",
    response_model=SingleResponse[KitDetail],
    responses=KIT_PUBLISH_ERROR_RESPONSES,
)
def unpublish_kit(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[KitDetail]:
    kit = container.kit_service.unpublish(str(kit_id))
    return SingleResponse[KitDetail](
        data=KitDetail(**container.kit_service.detail_view(kit)),
        request_id=request_id,
    )


@router.delete(
    "/{kit_id}",
    response_model=SingleResponse[DeleteKitData],
    responses=KIT_DELETE_ERROR_RESPONSES,
)
def delete_kit(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[DeleteKitData]:
    # 有排队/运行中的任务时删套件会让任务在磁盘上越界写入，先拦下来。
    container.job_service.assert_kit_idle(str(kit_id))
    # 记录索引随套件目录一起消失，数量必须在删除前数好。
    record_count = container.detection_record_service.count_records(str(kit_id))
    result = container.kit_service.delete(str(kit_id))
    # 套件目录已删，其任务文件一并删除，之后用 job_id 查询返回 404。
    job_files = container.job_service.delete_kit_jobs(result["kit_id"])
    # 检测记录目录与回收站不在套件目录里，必须显式清掉；数量如实回传。
    cascade = container.detection_record_service.delete_kit_storage(
        result["kit_id"]
    )
    # 图片回收站同样在套件目录外，一并清掉并如实回传数量。
    # 套件目录已删，不能再走 kit_service.get；直接按 kit_id 清回收站目录。
    image_trash_entries = container.image_trash_store.clear_kit(
        result["kit_id"]
    )
    result.update(
        {
            "detection_records_deleted": record_count,
            "job_files_deleted": job_files,
            "trash_entries_deleted": cascade["trash_entries"],
            "image_trash_entries_deleted": image_trash_entries,
        }
    )
    return SingleResponse[DeleteKitData](
        data=DeleteKitData(**result), request_id=request_id
    )
