from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.responses import DETECTION_ERROR_RESPONSES, JOB_ERROR_RESPONSES
from backend.schemas.common import ListResponse, ResponseMeta, SingleResponse
from backend.schemas.image import JobStatus
from backend.schemas.job import CancelJobData, JobData, JobSummary, JobType

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get(
    "",
    response_model=ListResponse[JobSummary],
    responses=JOB_ERROR_RESPONSES,
)
def list_jobs(
    container: ContainerDep,
    request_id: RequestIdDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    kit_id: UUID | None = None,
    job_type: Annotated[JobType | None, Query(alias="type")] = None,
    status: JobStatus | None = None,
) -> ListResponse[JobSummary]:
    jobs, total = container.job_service.list_jobs(
        limit=limit,
        offset=offset,
        kit_id=str(kit_id) if kit_id else None,
        job_type=job_type,
        status=status,
    )
    return ListResponse[JobSummary](
        data=[JobSummary(**container.job_service.summary_view(job)) for job in jobs],
        meta=ResponseMeta(total=total, limit=limit, offset=offset),
        request_id=request_id,
    )


@router.get(
    "/{job_id}",
    response_model=SingleResponse[JobData],
    responses=JOB_ERROR_RESPONSES,
)
def get_job(
    job_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[JobData]:
    job = container.job_service.get_job(str(job_id))
    return SingleResponse[JobData](data=JobData(**job), request_id=request_id)


@router.post(
    "/{job_id}/cancel",
    response_model=SingleResponse[CancelJobData],
    responses=DETECTION_ERROR_RESPONSES,
)
def cancel_job(
    job_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[CancelJobData]:
    """取消任务并删除记录；运行中任务在下一个阶段检查点收尾。"""

    result = container.job_service.cancel_job(str(job_id))
    return SingleResponse[CancelJobData](
        data=CancelJobData(**result), request_id=request_id
    )
