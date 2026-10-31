from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.schemas.common import Issue
from backend.schemas.image import ImageAsset, JobStatus

# 任务列表的 type 过滤取值，与 JobService 的创建方法一一对应。
JobType = Literal["stitching", "processing", "detection", "auto_annotation"]


class StitchingJobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capture_ids: list[str]
    set_as_standard: bool = False


class ProcessingJobCreate(BaseModel):
    """标准板处理：多帧拼接或单张图片 → 板面提取/矫正。"""

    model_config = ConfigDict(extra="forbid")

    capture_ids: list[str] = Field(default_factory=list)
    image_id: str | None = None

    @model_validator(mode="after")
    def exactly_one_source(self) -> "ProcessingJobCreate":
        if bool(self.capture_ids) == bool(self.image_id):
            raise ValueError("capture_ids 与 image_id 必须二选一")
        if self.capture_ids and len(self.capture_ids) < 2:
            raise ValueError("capture_ids 至少需要 2 帧")
        return self


class DetectionJobCreate(BaseModel):
    """检测输入：已准备板、单张图片或多帧采集，三选一。"""

    model_config = ConfigDict(extra="forbid")

    image_id: str | None = None
    preparation_id: str | None = None
    capture_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def exactly_one_source(self) -> "DetectionJobCreate":
        sources = sum(
            (
                bool(self.image_id),
                bool(self.preparation_id),
                bool(self.capture_ids),
            )
        )
        if sources != 1:
            raise ValueError(
                "image_id、preparation_id、capture_ids 必须且只能提供一个"
            )
        if self.capture_ids and len(self.capture_ids) < 2:
            raise ValueError("capture_ids 至少需要 2 帧")
        return self


class InboxDetectionJobCreate(BaseModel):
    """检测入口从待测池选图：可多选，一张图一条记录。"""

    model_config = ConfigDict(extra="forbid")

    image_ids: list[str] = Field(min_length=1)


class InboxDetectionJobItem(BaseModel):
    # 池里的原图 id：前端用它回显哪张图对应哪个任务。
    inbox_file_id: str
    job_id: str
    status: JobStatus
    deduplicated: bool = False


class InboxDetectionJobsData(BaseModel):
    jobs: list[InboxDetectionJobItem]


class StandardTemplateCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preparation_id: str


class JobCreatedData(BaseModel):
    job_id: str
    status: JobStatus
    # 同输入任务仍在排队/运行时复用已有任务，不再新建。
    deduplicated: bool = False


class CancelJobData(BaseModel):
    """取消结果；运行中任务要等检查点才删除，所以单独给出 deleted。"""

    job_id: str
    cancelled: bool = True
    deleted: bool


class JobErrorData(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class StagedWarning(Issue):
    """告警按来源阶段标记，避免拼接、板面处理与对齐告警混淆。"""

    stage: str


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


class DetectionQualityData(BaseModel):
    passed: bool
    review_required: bool = False
    warnings: list[StagedWarning]
    stitching: dict[str, Any] | None = None
    alignment: dict[str, Any] | None = None
    reference_board: dict[str, Any] | None = None
    moving_board: dict[str, Any] | None = None
    stage: str | None = None
    failure_code: str | None = None
    failure_message: str | None = None
    cause_code: str | None = None


class ProcessingQualityData(BaseModel):
    passed: bool
    review_required: bool = False
    warnings: list[StagedWarning]
    board: dict[str, Any]
    stitching: dict[str, Any] | None = None


class StandardSetupChainData(BaseModel):
    """标准图自动链的后两步：冻结模板 → 自动标注。

    只在 ``auto_setup=true`` 的板面处理任务上出现；``error`` 是链断在哪一步，
    前一步的结果照样保留。
    """

    template_id: str | None = None
    template_version: int | None = None
    annotation_job_id: str | None = None
    annotation_deduplicated: bool = False
    error: Issue | None = None


class ProcessingResultData(BaseModel):
    preparation_id: str
    source_image_id: str
    source_image_url: str | None
    rectified_image_id: str
    rectified_image_url: str
    stitched_image_id: str | None = None
    stitched_image_url: str | None = None
    diagnostic_image_url: str | None = None
    stitching_quality_report_url: str | None = None
    width: int | None = None
    height: int | None = None
    board: dict[str, Any]
    quality: ProcessingQualityData
    auto_setup: StandardSetupChainData | None = None


class DetectionResultData(BaseModel):
    image_id: str
    standard_image_id: str | None
    aligned_image_id: str
    aligned_image_url: str
    overlay_image_url: str | None
    width: int
    height: int
    reference_cache_hit: bool
    template_id: str | None = None
    preparation_id: str | None = None
    rectified_image_id: str | None = None
    rectified_image_url: str | None = None
    stitched_image_url: str | None = None
    stitching_quality_report_url: str | None = None
    report_file_id: str | None = None
    report_url: str | None = None
    evaluation: dict[str, Any] | None = None
    quality: DetectionQualityData


class StandardTemplateData(BaseModel):
    template: dict[str, Any]
    image: ImageAsset | None
    warnings: list[Issue] = Field(default_factory=list)


class AutoAnnotationResultData(BaseModel):
    image_id: str
    detector: str
    created: int
    kept: int
    replaced: int
    bom_warning: str | None = None


class ReportData(BaseModel):
    report: dict[str, Any]


class JobData(BaseModel):
    id: str
    type: str
    status: JobStatus
    progress: float
    stage: str
    message: str
    result: (
        StitchingResultData
        | ProcessingResultData
        | DetectionResultData
        | AutoAnnotationResultData
        | None
    )
    error: JobErrorData | None


class JobSummary(BaseModel):
    """任务列表项：不含 result，避免列表响应被图像链接和报告撑大。"""

    id: str
    type: str
    status: JobStatus
    progress: float
    stage: str
    message: str
    kit_id: str
    created_at: str
    updated_at: str
    error: JobErrorData | None


class DetectionRecordSource(BaseModel):
    """本次检测的图片来源：采集帧拼接、已准备板面或单张图片。"""

    kind: Literal["image", "preparation", "captures"]
    image_id: str | None = None
    preparation_id: str | None = None
    capture_count: int = 0


class DetectionRecordSummary(BaseModel):
    """记录列表项：只放摘要，完整报告走详情接口。"""

    id: str
    job_id: str
    status: Literal["succeeded", "failed"]
    created_at: str
    finished_at: str
    source: DetectionRecordSource
    template_id: str | None = None
    aligned_image_url: str | None = None
    overlay_image_url: str | None = None
    report_url: str | None = None
    evaluation: dict[str, Any] | None = None
    warnings_count: int = 0
    review_required: bool = False
    error: JobErrorData | None = None


class DetectionRecordDetail(BaseModel):
    record: DetectionRecordSummary
    report: dict[str, Any] | None = None


class DeleteDetectionRecordData(BaseModel):
    deleted: bool = True
    record_id: str
    # 记录连同任务与产物移入回收站，保留期内可还原。
    trashed: bool = True


class BulkDeleteDetectionRecords(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_ids: list[UUID] = Field(default_factory=list)
    # 删除该套件当前全部记录；与 record_ids 二选一，优先 all。
    all: bool = False

    @model_validator(mode="after")
    def _require_targets(self) -> "BulkDeleteDetectionRecords":
        if not self.all and not self.record_ids:
            raise ValueError("record_ids 不能为空；删除全部请传 all=true")
        return self


class BulkDeleteDetectionRecordsData(BaseModel):
    deleted: int
    # 记录不存在或已被删掉的 id；批量删除不因个别缺失整批失败。
    missing: list[str] = Field(default_factory=list)
    trashed: int = 0


class TrashRecordSummary(BaseModel):
    """回收站条目：原记录的摘要 + 删除时间，不含完整报告。"""

    record_id: str
    kit_id: str
    job_id: str | None = None
    deleted_at: str
    status: Literal["succeeded", "failed"] | None = None
    source: DetectionRecordSource | None = None
    finished_at: str | None = None
    evaluation: dict[str, Any] | None = None
    warnings_count: int | None = None
    review_required: bool | None = None
    error: JobErrorData | None = None


class RestoreTrashRecordData(BaseModel):
    restored: bool = True
    record_id: str


class PurgeTrashRecordData(BaseModel):
    deleted: bool = True
    record_id: str


class ClearTrashData(BaseModel):
    deleted: int


class FromStitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_id: str
    auto_annotate: bool = True
