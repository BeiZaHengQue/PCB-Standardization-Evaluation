from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class Issue(BaseModel):
    code: str
    message: str
    # 只有部分检查项带定位信息（如重复位号指向具体标注框），没有时为空对象。
    details: dict[str, Any] = Field(default_factory=dict)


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
