from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.responses import DETECTION_ERROR_RESPONSES
from backend.schemas.common import ListResponse, ResponseMeta, SingleResponse
from backend.schemas.job import (
    BulkDeleteDetectionRecords,
    BulkDeleteDetectionRecordsData,
    ClearTrashData,
    DeleteDetectionRecordData,
    DetectionJobCreate,
    DetectionRecordDetail,
    DetectionRecordSummary,
    JobCreatedData,
    JobData,
    PurgeTrashRecordData,
    ReportData,
    RestoreTrashRecordData,
    ReviewSubmit,
    TrashRecordSummary,
)

router = APIRouter(tags=["detection"])


@router.post(
    "/kits/{kit_id}/detection-jobs",
    response_model=SingleResponse[JobCreatedData],
    status_code=202,
    responses=DETECTION_ERROR_RESPONSES,
)
def create_detection_job(
    kit_id: UUID,
    payload: DetectionJobCreate,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[JobCreatedData]:
    """按套件内图片 / 已准备板建单个检测任务。

    检测页的主入口：前端按 ``image_id`` 逐张提交，全部结束后再汇总。
    """

    created = container.job_service.create_detection_job(
        str(kit_id),
        image_id=payload.image_id,
        preparation_id=payload.preparation_id,
    )
    return SingleResponse[JobCreatedData](
        data=JobCreatedData(**created), request_id=request_id
    )


@router.get(
    "/detection-jobs/{job_id}",
    response_model=SingleResponse[JobData],
    responses=DETECTION_ERROR_RESPONSES,
)
def get_detection_job(
    job_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[JobData]:
    job = container.job_service.get_detection_job(str(job_id))
    return SingleResponse[JobData](data=JobData(**job), request_id=request_id)


@router.get(
    "/detection-jobs/{job_id}/report",
    response_model=SingleResponse[ReportData],
    responses=DETECTION_ERROR_RESPONSES,
)
def get_detection_report(
    job_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[ReportData]:
    report = container.job_service.get_detection_report(str(job_id))
    return SingleResponse[ReportData](
        data=ReportData(report=report), request_id=request_id
    )


@router.get(
    "/kits/{kit_id}/detection-records",
    response_model=ListResponse[DetectionRecordSummary],
    responses=DETECTION_ERROR_RESPONSES,
)
def list_detection_records(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ListResponse[DetectionRecordSummary]:
    """套件检测记录，新的在前；成功与业务失败都会留下一条。"""

    records, total = container.detection_record_service.list_records(
        str(kit_id), limit=limit, offset=offset
    )
    return ListResponse[DetectionRecordSummary](
        data=[DetectionRecordSummary(**record) for record in records],
        meta=ResponseMeta(total=total, limit=limit, offset=offset),
        request_id=request_id,
    )


@router.get(
    "/kits/{kit_id}/detection-records/trash",
    response_model=ListResponse[TrashRecordSummary],
    responses=DETECTION_ERROR_RESPONSES,
)
def list_detection_record_trash(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ListResponse[TrashRecordSummary]:
    """回收站：删除时间倒序，保留期内可还原。"""

    entries, total = container.detection_record_service.list_trash(
        str(kit_id), limit=limit, offset=offset
    )
    return ListResponse[TrashRecordSummary](
        data=[TrashRecordSummary(**entry) for entry in entries],
        meta=ResponseMeta(total=total, limit=limit, offset=offset),
        request_id=request_id,
    )


@router.delete(
    "/kits/{kit_id}/detection-records/trash",
    response_model=SingleResponse[ClearTrashData],
    responses=DETECTION_ERROR_RESPONSES,
)
def clear_detection_record_trash(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[ClearTrashData]:
    """清空回收站：该套件所有暂存条目立即物理删除。"""

    result = container.detection_record_service.clear_trash(str(kit_id))
    return SingleResponse[ClearTrashData](
        data=ClearTrashData(**result), request_id=request_id
    )


@router.post(
    "/kits/{kit_id}/detection-records/trash/{record_id}/restore",
    response_model=SingleResponse[RestoreTrashRecordData],
    responses=DETECTION_ERROR_RESPONSES,
)
def restore_detection_record(
    kit_id: UUID,
    record_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[RestoreTrashRecordData]:
    """还原一条记录：run 目录、任务、文件登记、处理记录与记录条目一起恢复。"""

    result = container.detection_record_service.restore_record(
        str(kit_id), str(record_id)
    )
    return SingleResponse[RestoreTrashRecordData](
        data=RestoreTrashRecordData(**result), request_id=request_id
    )


@router.delete(
    "/kits/{kit_id}/detection-records/trash/{record_id}",
    response_model=SingleResponse[PurgeTrashRecordData],
    responses=DETECTION_ERROR_RESPONSES,
)
def purge_detection_record(
    kit_id: UUID,
    record_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[PurgeTrashRecordData]:
    """立即彻底删除回收站条目，不等保留期。"""

    result = container.detection_record_service.purge_record(
        str(kit_id), str(record_id)
    )
    return SingleResponse[PurgeTrashRecordData](
        data=PurgeTrashRecordData(**result), request_id=request_id
    )


@router.get(
    "/kits/{kit_id}/detection-records/{record_id}",
    response_model=SingleResponse[DetectionRecordDetail],
    responses=DETECTION_ERROR_RESPONSES,
)
def get_detection_record(
    kit_id: UUID,
    record_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[DetectionRecordDetail]:
    """记录详情：摘要 + 当时的完整报告快照（失败记录没有报告）。"""

    detail = container.detection_record_service.get_record(
        str(kit_id), str(record_id)
    )
    return SingleResponse[DetectionRecordDetail](
        data=DetectionRecordDetail(
            record=DetectionRecordSummary(**detail["record"]),
            report=detail["report"],
        ),
        request_id=request_id,
    )


@router.get(
    "/kits/{kit_id}/detection-records/{record_id}/review",
    response_model=SingleResponse[dict[str, Any]],
    responses=DETECTION_ERROR_RESPONSES,
)
def get_detection_review(
    kit_id: UUID,
    record_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[dict[str, Any]]:
    """待审核项与当前审核状态；只有判不准的件进队列。"""

    data = container.detection_record_service.review_items(
        str(kit_id), str(record_id)
    )
    return SingleResponse[dict[str, Any]](data=data, request_id=request_id)


@router.post(
    "/kits/{kit_id}/detection-records/{record_id}/review",
    response_model=SingleResponse[dict[str, Any]],
    responses=DETECTION_ERROR_RESPONSES,
)
def submit_detection_review(
    kit_id: UUID,
    record_id: UUID,
    payload: ReviewSubmit,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[dict[str, Any]]:
    """提交人工审核结论并重算总分；审完不可重审。"""

    data = container.detection_record_service.submit_review(
        str(kit_id),
        str(record_id),
        [decision.model_dump() for decision in payload.items],
    )
    return SingleResponse[dict[str, Any]](data=data, request_id=request_id)


@router.delete(
    "/kits/{kit_id}/detection-records/{record_id}",
    response_model=SingleResponse[DeleteDetectionRecordData],
    responses=DETECTION_ERROR_RESPONSES,
)
def delete_detection_record(
    kit_id: UUID,
    record_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[DeleteDetectionRecordData]:
    """删除一条检测记录：连同任务与 run 产物移入回收站，保留期内可还原。"""

    result = container.detection_record_service.delete_record(
        str(kit_id), str(record_id)
    )
    return SingleResponse[DeleteDetectionRecordData](
        data=DeleteDetectionRecordData(**result), request_id=request_id
    )


@router.post(
    "/kits/{kit_id}/detection-records/bulk-delete",
    response_model=SingleResponse[BulkDeleteDetectionRecordsData],
    responses=DETECTION_ERROR_RESPONSES,
)
def bulk_delete_detection_records(
    kit_id: UUID,
    payload: BulkDeleteDetectionRecords,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[BulkDeleteDetectionRecordsData]:
    """批量删除检测记录；``all=true`` 删除全部，个别 id 不存在放 missing。"""

    result = container.detection_record_service.delete_records(
        str(kit_id),
        [str(record_id) for record_id in payload.record_ids],
        delete_all=payload.all,
    )
    return SingleResponse[BulkDeleteDetectionRecordsData](
        data=BulkDeleteDetectionRecordsData(**result), request_id=request_id
    )
