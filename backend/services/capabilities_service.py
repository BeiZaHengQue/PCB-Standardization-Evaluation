from __future__ import annotations

import importlib.metadata
import importlib.util
import logging
import platform
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import cv2

from backend.config.settings import Settings
from backend.services.camera_service import CameraService
from backend.vision.detector import first_detector_weights

logger = logging.getLogger(__name__)

# 只检查 requirements.txt 中的固定版本条目（package==version）；
# 可选依赖、路径安装和环境标记不在这里展开。
_REQUIREMENT_PATTERN = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*==\s*([^\s;]+)"
)


@dataclass(frozen=True, slots=True)
class RequirementPin:
    package: str
    version: str


class CapabilitiesService:
    """按当前进程的真实环境探测能力，不返回预置的“看起来正常”状态。"""

    def __init__(
        self,
        settings: Settings,
        camera_service: CameraService,
        *,
        requirements_path: Path | None = None,
        requirements_label: str = "backend/requirements.txt",
    ) -> None:
        self.settings = settings
        self.camera_service = camera_service
        self.requirements_path = (
            requirements_path
            or Path(__file__).resolve().parents[1] / "requirements.txt"
        )
        self.requirements_label = requirements_label

    def get_capabilities(self) -> dict[str, Any]:
        return {
            "offline_mode": True,
            "detector": self._probe_detector(),
            "camera": self._probe_camera(),
            "stitching": self._probe_stitching(),
            # 四类评估器尚未实现；接入后才能从 not_ready 变为 available。
            "checks": {
                "assembly": "not_ready",
                "orientation": "not_ready",
                "solder": "not_ready",
                "cleanliness": "not_ready",
            },
            "runtime": _probe_runtime(),
            "dependencies": self._check_dependencies(),
        }

    def log_startup_warnings(self) -> None:
        """启动时把依赖问题写进日志，避免环境错误只在请求时才暴露。"""

        dependencies = self._check_dependencies()
        if dependencies["status"] == "ok":
            return

        logger.warning(
            "依赖自检未通过（%s）：%s",
            self.requirements_label,
            dependencies["message"],
        )
        for issue in dependencies["issues"]:
            if issue["code"] == "missing":
                logger.warning(
                    "缺少依赖 %s==%s", issue["package"], issue["required"]
                )
            else:
                logger.warning(
                    "依赖版本不一致 %s：要求 %s，实际 %s",
                    issue["package"],
                    issue["required"],
                    issue["installed"],
                )

    def _probe_detector(self) -> dict[str, Any]:
        weights = first_detector_weights(self.settings.detector_weight_candidates)
        if weights is None:
            return {
                "status": "not_ready",
                "reason_code": "weights_missing",
                "message": "未找到本地模型权重",
            }
        if importlib.util.find_spec("ultralytics") is None:
            return {
                "status": "not_ready",
                "reason_code": "detector_dependency_missing",
                "message": f"已找到模型权重 {weights.name}，但 ultralytics 未安装",
            }
        # 推理在首次任务里才加载权重；这里只确认可加载的前提，不占显存。
        return {
            "status": "available",
            "reason_code": None,
            "message": f"检测模型可用：{weights.name}",
            "weights": weights.name,
            "imgsz": self.settings.detector_imgsz,
            "device": _probe_runtime().get("gpu_name") or "cpu",
        }

    def _probe_camera(self) -> dict[str, Any]:
        try:
            devices = self.camera_service.list_devices()
        except Exception:
            logger.exception("探测摄像头失败")
            return {
                "status": "failed",
                "reason_code": "camera_probe_failed",
                "message": "摄像头探测失败，请查看服务日志",
                "device_count": None,
            }

        count = len(devices)
        if count == 0:
            return {
                "status": "not_ready",
                "reason_code": "camera_not_found",
                "message": "未检测到可用摄像头",
                "device_count": 0,
            }
        return {
            "status": "available",
            "reason_code": None,
            "message": f"检测到 {count} 个摄像头设备",
            "device_count": count,
        }

    def _probe_stitching(self) -> dict[str, Any]:
        try:
            cv2.SIFT_create()
        except Exception:
            logger.exception("探测拼接模块失败")
            return {
                "status": "failed",
                "reason_code": "stitching_unavailable",
                "message": "SIFT 特征提取不可用，拼接模块无法工作",
            }
        return {
            "status": "available",
            "reason_code": None,
            "message": "拼接模块可用",
        }

    def _check_dependencies(self) -> dict[str, Any]:
        try:
            text = self.requirements_path.read_text(encoding="utf-8")
        except OSError:
            logger.warning("无法读取依赖清单 %s", self.requirements_path)
            return {
                "requirements_file": self.requirements_label,
                "status": "unavailable",
                "checked": 0,
                "issues": [],
                "message": "无法读取依赖清单",
            }

        pins = _parse_requirements(text)
        if not pins:
            return {
                "requirements_file": self.requirements_label,
                "status": "unavailable",
                "checked": 0,
                "issues": [],
                "message": "依赖清单中没有可检查的固定版本条目",
            }

        issues: list[dict[str, Any]] = []
        for pin in pins:
            installed = _installed_version(pin.package)
            if installed is None:
                issues.append(
                    {
                        "code": "missing",
                        "package": pin.package,
                        "required": pin.version,
                        "installed": None,
                    }
                )
            elif installed != pin.version:
                issues.append(
                    {
                        "code": "version_mismatch",
                        "package": pin.package,
                        "required": pin.version,
                        "installed": installed,
                    }
                )

        return {
            "requirements_file": self.requirements_label,
            "status": "mismatch" if issues else "ok",
            "checked": len(pins),
            "issues": issues,
            "message": None if not issues else f"{len(issues)} 个依赖与清单不一致",
        }


def _parse_requirements(text: str) -> list[RequirementPin]:
    pins: list[RequirementPin] = []
    for raw_line in text.splitlines():
        line = raw_line.split("#", maxsplit=1)[0].strip()
        if not line or line.startswith("-"):
            continue
        match = _REQUIREMENT_PATTERN.match(line)
        if match:
            pins.append(RequirementPin(match.group(1), match.group(2)))
    return pins


def _installed_version(package: str) -> str | None:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return None
    except Exception:
        logger.exception("读取依赖版本失败 package=%s", package)
        return None


@lru_cache(maxsize=1)
def _probe_runtime() -> dict[str, Any]:
    info: dict[str, Any] = {
        "python_version": platform.python_version(),
        "torch_available": False,
        "torch_cuda_available": False,
        "cuda_runtime": None,
        "gpu_name": None,
    }
    if importlib.util.find_spec("torch") is None:
        return info

    try:
        import torch
    except Exception:
        logger.exception("PyTorch 已安装但导入失败")
        return info

    info["torch_available"] = True
    try:
        info["torch_cuda_available"] = bool(torch.cuda.is_available())
        info["cuda_runtime"] = getattr(torch.version, "cuda", None)
        if info["torch_cuda_available"]:
            info["gpu_name"] = torch.cuda.get_device_name(0)
    except Exception:
        logger.exception("探测 PyTorch CUDA 状态失败")
    return info
