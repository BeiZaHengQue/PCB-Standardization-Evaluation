from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class Issue(BaseModel):
    code: str
    message: str


class ResponseMeta(BaseModel):
    total: int
    limit: int
    offset: int


class SingleResponse(BaseModel, Generic[T]):
    data: T
    request_id: str


class ListResponse(BaseModel, Generic[T]):
    data: list[T]
    meta: ResponseMeta
    request_id: str


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: dict = Field(default_factory=dict)
    request_id: str


class ErrorResponse(BaseModel):
    error: ErrorDetail
