from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from backend.services.container import Container


def get_container(request: Request) -> Container:
    return request.app.state.container


def get_request_id(request: Request) -> str:
    return request.state.request_id


ContainerDep = Annotated[Container, Depends(get_container)]
RequestIdDep = Annotated[str, Depends(get_request_id)]
