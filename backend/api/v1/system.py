from __future__ import annotations

from fastapi import APIRouter

from backend.api.deps import ContainerDep, RequestIdDep
from backend.schemas.common import SingleResponse
from backend.schemas.system import CapabilitiesData

router = APIRouter(prefix="/system", tags=["system"])


@router.get(
    "/capabilities",
    response_model=SingleResponse[CapabilitiesData],
)
def capabilities(
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[CapabilitiesData]:
    data = container.capabilities_service.get_capabilities()
    return SingleResponse[CapabilitiesData](
        data=CapabilitiesData(**data),
        request_id=request_id,
    )
