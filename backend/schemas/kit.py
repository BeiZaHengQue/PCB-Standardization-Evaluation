from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from backend.schemas.common import Issue
from backend.schemas.image import ImageAsset

KitStatus = Literal["draft", "annotating", "ready", "archived"]


class EnabledChecks(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assembly: bool = True
    orientation: bool = False
    solder: bool = False
    cleanliness: bool = False


class EnabledChecksPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assembly: bool | None = None
    orientation: bool | None = None
    solder: bool | None = None
    cleanliness: bool | None = None


class KitCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not 1 <= len(cleaned) <= 100:
            raise ValueError("名称长度必须在 1-100 个字符之间")
        return cleaned


class KitPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None
    enabled_checks: EnabledChecksPatch | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return value
        cleaned = value.strip()
        if not 1 <= len(cleaned) <= 100:
            raise ValueError("名称长度必须在 1-100 个字符之间")
        return cleaned

    @model_validator(mode="after")
    def reject_explicit_null(self) -> "KitPatch":
        for field_name in ("name", "description", "enabled_checks"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} 不能为 null")
        return self


class AnnotationSummary(BaseModel):
    total: int
    confirmed: int
    candidate: int
    needs_review: int
    rejected: int


class BomSummary(BaseModel):
    bom_id: str
    filename: str
    status: Literal["parsed", "failed"]
    items_count: int
    matched_columns: dict[str, str | None]
    warnings: list[Issue]


class PublishCheck(BaseModel):
    publishable: bool
    blocking_issues: list[Issue]
    warnings: list[Issue]


class KitSummary(BaseModel):
    id: str
    name: str
    description: str
    status: KitStatus
    standard_image: ImageAsset | None
    # 标准图最近一次板面处理结果（矫正图坐标系）；发布时用它冻结模板。
    standard_preparation: dict | None = None
    standard_template: dict | None = None
    bom: BomSummary | None
    annotation_summary: AnnotationSummary
    created_at: str
    updated_at: str


class KitDetail(KitSummary):
    enabled_checks: EnabledChecks
    images_count: int
    publish_check: PublishCheck


class DeleteKitData(BaseModel):
    deleted: bool
    kit_id: str
    # 删套件时连带清掉的东西，数量如实回传前端提示。
    detection_records_deleted: int = 0
    job_files_deleted: int = 0
    trash_entries_deleted: int = 0
    # 套件目录外的图片回收站条目，删套件时一并清掉。
    image_trash_entries_deleted: int = 0
