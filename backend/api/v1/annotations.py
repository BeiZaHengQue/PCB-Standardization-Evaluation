from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.responses import (
    ANNOTATION_ERROR_RESPONSES,
    JOB_ERROR_RESPONSES,
)
from backend.schemas.annotation import (
    AnnotationCreate,
    AnnotationPatch,
    AnnotationView,
    AutoAnnotationCreate,
    BulkReviewCreate,
    BulkReviewResult,
    DeleteAnnotationData,
)
from backend.schemas.common import ListResponse, ResponseMeta, SingleResponse
from backend.schemas.job import JobCreatedData

router = APIRouter(prefix="/kits", tags=["annotations"])


@router.post(
    "/{kit_id}/annotations/auto",
    response_model=SingleResponse[JobCreatedData],
    status_code=202,
    responses=JOB_ERROR_RESPONSES,
)
def create_auto_annotation_job(
    kit_id: UUID,
    payload: AutoAnnotationCreate,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[JobCreatedData]:
    created = container.job_service.create_auto_annotation_job(
        str(kit_id),
        image_id=str(payload.image_id) if payload.image_id else None,
        use_bom=payload.use_bom,
        replace_existing_candidates=payload.replace_existing_candidates,
    )
    return SingleResponse[JobCreatedData](
        data=JobCreatedData(**created), request_id=request_id
    )


@router.get(
    "/{kit_id}/annotations",
    response_model=ListResponse[AnnotationView],
    responses=ANNOTATION_ERROR_RESPONSES,
)
def list_annotations(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
    image_id: Annotated[UUID | None, Query()] = None,
    status: Annotated[str | None, Query()] = None,
    source: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ListResponse[AnnotationView]:
    records, total = container.annotation_service.list(
        str(kit_id),
        image_id=str(image_id) if image_id else None,
        status=status,
        source=source,
        limit=limit,
        offset=offset,
    )
    return ListResponse[AnnotationView](
        data=[AnnotationView(**record) for record in records],
        meta=ResponseMeta(total=total, limit=limit, offset=offset),
        request_id=request_id,
    )


@router.post(
    "/{kit_id}/annotations",
    response_model=SingleResponse[AnnotationView],
    status_code=201,
    responses=ANNOTATION_ERROR_RESPONSES,
)
def create_annotation(
    kit_id: UUID,
    payload: AnnotationCreate,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[AnnotationView]:
    record = container.annotation_service.create(str(kit_id), payload)
    return SingleResponse[AnnotationView](
        data=AnnotationView(**record), request_id=request_id
    )


@router.patch(
    "/{kit_id}/annotations/{annotation_id}",
    response_model=SingleResponse[AnnotationView],
    responses=ANNOTATION_ERROR_RESPONSES,
)
def update_annotation(
    kit_id: UUID,
    annotation_id: UUID,
    payload: AnnotationPatch,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[AnnotationView]:
    record = container.annotation_service.update(
        str(kit_id), str(annotation_id), payload
    )
    return SingleResponse[AnnotationView](
        data=AnnotationView(**record), request_id=request_id
    )


@router.delete(
    "/{kit_id}/annotations/{annotation_id}",
    response_model=SingleResponse[DeleteAnnotationData],
    responses=ANNOTATION_ERROR_RESPONSES,
)
def delete_annotation(
    kit_id: UUID,
    annotation_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[DeleteAnnotationData]:
    data = container.annotation_service.delete(str(kit_id), str(annotation_id))
    return SingleResponse[DeleteAnnotationData](
        data=DeleteAnnotationData(**data), request_id=request_id
    )


@router.post(
    "/{kit_id}/annotations/bulk-review",
    response_model=SingleResponse[BulkReviewResult],
    responses=ANNOTATION_ERROR_RESPONSES,
)
def bulk_review_annotations(
    kit_id: UUID,
    payload: BulkReviewCreate,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[BulkReviewResult]:
    data = container.annotation_service.bulk_review(
        str(kit_id),
        [str(annotation_id) for annotation_id in payload.annotation_ids],
        payload.action,
    )
    return SingleResponse[BulkReviewResult](
        data=BulkReviewResult(**data), request_id=request_id
    )
