from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.responses import JOB_ERROR_RESPONSES
from backend.schemas.common import SingleResponse
from backend.schemas.image import StandardImageUploadData
from backend.schemas.job import (
    FromStitchRequest,
    JobCreatedData,
    JobData,
    StitchingJobCreate,
)

router = APIRouter(tags=["stitching"])


@router.post(
    "/kits/{kit_id}/stitching-jobs",
    response_model=SingleResponse[JobCreatedData],
    status_code=202,
    responses=JOB_ERROR_RESPONSES,
)
def create_stitching_job(
    kit_id: UUID,
    payload: StitchingJobCreate,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[JobCreatedData]:
    created = container.job_service.create_stitching_job(
        str(kit_id), payload.capture_ids, payload.set_as_standard
    )
    return SingleResponse[JobCreatedData](
        data=JobCreatedData(**created), request_id=request_id
    )


@router.get(
    "/stitching-jobs/{job_id}",
    response_model=SingleResponse[JobData],
    responses=JOB_ERROR_RESPONSES,
)
def get_stitching_job(
    job_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[JobData]:
    job = container.job_service.get_stitching_job(str(job_id))
    return SingleResponse[JobData](data=JobData(**job), request_id=request_id)


@router.post(
    "/kits/{kit_id}/standard-image/from-stitch",
    response_model=SingleResponse[StandardImageUploadData],
    status_code=201,
    responses=JOB_ERROR_RESPONSES,
)
def set_standard_from_stitch(
    kit_id: UUID,
    payload: FromStitchRequest,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[StandardImageUploadData]:
    result = container.job_service.set_standard_from_stitch(
        str(kit_id), payload.image_id, auto_annotate=payload.auto_annotate
    )
    return SingleResponse[StandardImageUploadData](
        data=StandardImageUploadData(**result), request_id=request_id
    )
