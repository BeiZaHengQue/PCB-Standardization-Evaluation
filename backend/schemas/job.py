from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.schemas.common import Issue
from backend.schemas.image import JobStatus


class StitchingJobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capture_ids: list[str] = Field(max_length=200)
    set_as_standard: bool = False


class JobCreatedData(BaseModel):
    job_id: str
    status: JobStatus


class JobErrorData(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class StitchingQualityData(BaseModel):
    passed: bool
    score: float | None
    warnings: list[Issue]


class StitchingResultData(BaseModel):
    image_id: str
    width: int
    height: int
    relative_url: str
    quality: StitchingQualityData
    diagnostic_image_url: str | None


class JobData(BaseModel):
    id: str
    type: str
    status: JobStatus
    progress: float
    stage: str
    message: str
    result: StitchingResultData | None
    error: JobErrorData | None


class FromStitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_id: str
    auto_annotate: bool = True
