from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import FileResponse

from backend.api.deps import ContainerDep
from backend.schemas.common import ErrorResponse

router = APIRouter(prefix="/files", tags=["files"])


@router.get(
    "/{file_id}",
    responses={404: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def get_file(file_id: UUID, container: ContainerDep) -> FileResponse:
    record, path = container.image_service.resolve_file(str(file_id))
    return FileResponse(
        path,
        media_type=record.get("content_type", "application/octet-stream"),
        headers={
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )
