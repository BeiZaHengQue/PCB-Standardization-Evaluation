from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.responses import DETECTION_ERROR_RESPONSES
from backend.schemas.common import SingleResponse
from backend.schemas.job import (
    DetectionJobCreate,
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
