from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.schemas.common import Issue

AnnotationSource = Literal["detector", "bom", "manual", "imported"]
AnnotationStatus = Literal["candidate", "confirmed", "needs_review", "rejected"]


class BBoxNorm(BaseModel):
    """归一化标注框，相对 ``image_id`` 对应图片，所有值 0-1。"""

    model_config = ConfigDict(extra="forbid")

    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def validate_within_image(self) -> "BBoxNorm":
        # 浮点换算会带来 1e-16 级误差，允许极小越界。
        tolerance = 1e-6
        if self.x + self.width > 1 + tolerance:
            raise ValueError("bbox_norm 横向超出图片范围")
        if self.y + self.height > 1 + tolerance:
            raise ValueError("bbox_norm 纵向超出图片范围")
        return self


class AnnotationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_id: UUID
    component_name: str
    reference_designator: str | None = None
    value: str | None = None
    package: str | None = None
    bbox_norm: BBoxNorm
    status: AnnotationStatus = "confirmed"

    @field_validator("component_name")
    @classmethod
    def validate_component_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not 1 <= len(cleaned) <= 100:
            raise ValueError("component_name 长度必须在 1-100 个字符之间")
        return cleaned

    @field_validator("reference_designator", "value", "package")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class AnnotationPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    component_name: str | None = None
    reference_designator: str | None = None
    value: str | None = None
    package: str | None = None
    bbox_norm: BBoxNorm | None = None
    status: AnnotationStatus | None = None
    review_notes: list[str] | None = None

    @field_validator("component_name")
    @classmethod
    def validate_component_name(cls, value: str | None) -> str | None:
        if value is None:
            return value
        cleaned = value.strip()
        if not 1 <= len(cleaned) <= 100:
            raise ValueError("component_name 长度必须在 1-100 个字符之间")
        return cleaned

    @field_validator("reference_designator", "value", "package")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def reject_empty_patch(self) -> "AnnotationPatch":
        if not self.model_fields_set:
            raise ValueError("至少需要提交一个可修改字段")
        if "component_name" in self.model_fields_set and self.component_name is None:
            raise ValueError("component_name 不能为 null")
        if "bbox_norm" in self.model_fields_set and self.bbox_norm is None:
            raise ValueError("bbox_norm 不能为 null")
        if "status" in self.model_fields_set and self.status is None:
            raise ValueError("status 不能为 null")
        return self


class AutoAnnotationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_id: UUID | None = None
    use_bom: bool = False
    replace_existing_candidates: bool = False


class BulkReviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    annotation_ids: list[UUID]
    action: Literal["confirm", "reject", "needs_review"]

    @field_validator("annotation_ids")
    @classmethod
    def validate_ids(cls, value: list[UUID]) -> list[UUID]:
        if not value:
            raise ValueError("annotation_ids 不能为空")
        return value


class BomMatch(BaseModel):
    status: Literal["matched", "unmatched", "ambiguous", "not_available"]
    bom_item_id: str | None = None
    method: str | None = None
    confidence: float | None = None


class AnnotationView(BaseModel):
    id: str
    kit_id: str
    image_id: str
    component_name: str
    reference_designator: str | None
    value: str | None
    package: str | None
    bbox_norm: BBoxNorm
    source: AnnotationSource
    status: AnnotationStatus
    confidence: float | None
    class_id: int | None = None
    bom_match: BomMatch | None = None
    review_notes: list[str] = Field(default_factory=list)
    # 仅新增/修改接口在确认框时带出位置重叠提示，不落库；列表接口恒为空。
    warnings: list[Issue] = Field(default_factory=list)
    created_at: str
    updated_at: str


class DeleteAnnotationData(BaseModel):
    deleted: bool
    annotation_id: str


class BulkReviewResult(BaseModel):
    updated: int
    failed: list[dict[str, Any]] = Field(default_factory=list)
    # 确认成功的框与已有已确认框位置重叠的提示，结构与 failed 同构，不阻断确认。
    warnings: list[dict[str, Any]] = Field(default_factory=list)
