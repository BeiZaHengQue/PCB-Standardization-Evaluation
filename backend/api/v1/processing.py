from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.responses import DETECTION_ERROR_RESPONSES, JOB_ERROR_RESPONSES
from backend.schemas.common import SingleResponse
from backend.schemas.job import (
    JobCreatedData,
    JobData,
    ProcessingJobCreate,
)

router = APIRouter(tags=["processing"])


@router.post(
    "/kits/{kit_id}/processing-jobs",
    response_model=SingleResponse[JobCreatedData],
    status_code=202,
    responses=DETECTION_ERROR_RESPONSES,
)
def create_processing_job(
    kit_id: UUID,
    payload: ProcessingJobCreate,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[JobCreatedData]:
    created = container.job_service.create_processing_job(
        str(kit_id),
        image_id=payload.image_id,
    )
    return SingleResponse[JobCreatedData](
        data=JobCreatedData(**created), request_id=request_id
    )


@router.get(
    "/processing-jobs/{job_id}",
    response_model=SingleResponse[JobData],
    responses=JOB_ERROR_RESPONSES,
)
def get_processing_job(
    job_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[JobData]:
    job = container.job_service.get_processing_job(str(job_id))
    return SingleResponse[JobData](data=JobData(**job), request_id=request_id)
