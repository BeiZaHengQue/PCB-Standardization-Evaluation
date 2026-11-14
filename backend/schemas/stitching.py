"""拼接专用请求/响应模型。

2026-11-14 起拼接已从产品流程摘除：本模块与 ``backend/api/v1/stitching.py``
一起保留，但不被任何产品代码引用，对应路由也不再注册。
重新启用步骤见 ``docs/拼接重新启用_20261114.md``。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from backend.schemas.job import StagedWarning


class StitchingJobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capture_ids: list[str]
    set_as_standard: bool = False


class FromStitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_id: str
    auto_annotate: bool = True


class StitchingQualityData(BaseModel):
    passed: bool
    review_required: bool = False
    score: float | None
    warnings: list[StagedWarning]
    max_chain_residual_px: float | None = None


class StitchingResultData(BaseModel):
    image_id: str
    width: int
    height: int
    relative_url: str
    quality: StitchingQualityData
    diagnostic_image_url: str | None
    quality_report_url: str | None = None
