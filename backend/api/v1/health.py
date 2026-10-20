from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from backend.api.deps import ContainerDep, RequestIdDep
from backend.schemas.common import SingleResponse

router = APIRouter(tags=["system"])


class HealthData(BaseModel):
    status: Literal["ok"]
    app_version: str


@router.get("/health", response_model=SingleResponse[HealthData])
def health(container: ContainerDep, request_id: RequestIdDep) -> SingleResponse[HealthData]:
    return SingleResponse[HealthData](
        data=HealthData(status="ok", app_version=container.settings.app_version),
        request_id=request_id,
    )
