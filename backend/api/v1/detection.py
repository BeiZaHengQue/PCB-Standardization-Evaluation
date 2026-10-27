from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.responses import DETECTION_ERROR_RESPONSES
from backend.schemas.common import ListResponse, ResponseMeta, SingleResponse
from backend.schemas.job import (
    BulkDeleteDetectionRecords,
    BulkDeleteDetectionRecordsData,
    DeleteDetectionRecordData,
    DetectionJobCreate,
    DetectionRecordDetail,
    DetectionRecordSummary,
    JobCreatedData,
    JobData,
    ReportData,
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
    created = container.job_service.create_detection_job(
        str(kit_id),
        image_id=payload.image_id,
        preparation_id=payload.preparation_id,
        capture_ids=payload.capture_ids or None,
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
    """删除一条检测记录；报告与图片仍归任务 run 目录管理。"""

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
    """批量删除检测记录；个别 id 不存在时返回在 missing 里，不整批失败。"""

    result = container.detection_record_service.delete_records(
        str(kit_id), [str(record_id) for record_id in payload.record_ids]
    )
    return SingleResponse[BulkDeleteDetectionRecordsData](
        data=BulkDeleteDetectionRecordsData(**result), request_id=request_id
    )
