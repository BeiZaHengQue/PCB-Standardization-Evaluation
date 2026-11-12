from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.responses import (
    ANNOTATION_ERROR_RESPONSES,
    JOB_ERROR_RESPONSES,
)
from backend.core.errors import (
    FILE_NOT_FOUND,
    MODEL_NOT_READY,
    MODEL_RESULT_NOT_FOUND,
    AppError,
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
from backend.schemas.model_result import ModelResultView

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


@router.get(
    "/{kit_id}/model-result",
    response_model=SingleResponse[ModelResultView],
    responses=ANNOTATION_ERROR_RESPONSES,
)
def get_model_result(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
    image_id: Annotated[UUID, Query()],
) -> SingleResponse[ModelResultView]:
    """模型对这张图的原始输出快照；人工确认/拒绝状态不影响这张图。"""

    kit = container.kit_service.get(str(kit_id))
    if not _image_belongs_to_kit(container, kit, str(image_id)):
        raise AppError(404, FILE_NOT_FOUND, "图片不属于该套件")
    record = container.model_result_service.get(kit["id"], str(image_id))
    if record is None:
        detector = container.annotation_service.detector
        if detector is None or not detector.available():
            raise AppError(
                503,
                MODEL_NOT_READY,
                "检测模型不可用：请检查权重与推理依赖",
            )
        raise AppError(
            404,
            MODEL_RESULT_NOT_FOUND,
            "该图尚无模型结果，请先运行自动标注",
        )
    return SingleResponse[ModelResultView](
        data=ModelResultView(**record), request_id=request_id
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


def _image_belongs_to_kit(container: ContainerDep, kit: dict, image_id: str) -> bool:
    """图片可以来自套件图片列表，也可以是标准板的矫正图（处理结果或冻结模板）。"""

    if container.image_service.get_image_asset(kit["id"], image_id) is not None:
        return True
    for record in (
        kit.get("standard_preparation") or {},
        kit.get("standard_template") or {},
    ):
        if record.get("rectified_image_id") == image_id:
            return True
    return False
