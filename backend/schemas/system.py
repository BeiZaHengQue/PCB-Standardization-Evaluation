from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

CapabilityStatus = Literal["available", "not_ready", "failed", "disabled"]


class CapabilityState(BaseModel):
    """单个能力的真实探测结果。"""

    status: CapabilityStatus
    reason_code: str | None = None
    message: str | None = None


class DetectorCapability(CapabilityState):
    pass


class CameraCapability(CapabilityState):
    device_count: int | None = None


class StitchingCapability(CapabilityState):
    pass


class CheckCapabilities(BaseModel):
    assembly: CapabilityStatus
    orientation: CapabilityStatus
    solder: CapabilityStatus
    cleanliness: CapabilityStatus


class RuntimeInfo(BaseModel):
    python_version: str
    torch_available: bool
    torch_cuda_available: bool
    cuda_runtime: str | None
    gpu_name: str | None


class DependencyIssue(BaseModel):
    code: Literal["missing", "version_mismatch"]
    package: str
    required: str
    installed: str | None


class DependenciesInfo(BaseModel):
    """当前进程与 backend/requirements.txt 的固定版本对照结果。"""

    requirements_file: str
    status: Literal["ok", "mismatch", "unavailable"]
    checked: int
    issues: list[DependencyIssue]
    message: str | None = None


class CapabilitiesData(BaseModel):
    offline_mode: bool
    detector: DetectorCapability
    camera: CameraCapability
    stitching: StitchingCapability
    checks: CheckCapabilities
    runtime: RuntimeInfo
    dependencies: DependenciesInfo
