from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 出现这些风险告警时，即使任务成功也标记为需要人工复核。
# 默认不含 chain_drift：当前 8px 阈值下多数成功拼接都会触发，需先按真实数据定档。
DEFAULT_REVIEW_WARNING_CODES = frozenset(
    {
        "low_coverage",
        "duplicate_capture",
        "board_touches_edge",
        "board_small_in_frame",
        "board_low_contrast",
        "board_irregular_shape",
    }
)


@dataclass(frozen=True, slots=True)
class Settings:
    """集中管理路径、上传限制和服务参数。

    默认只监听本机回环地址；测试通过构造 Settings 指向临时目录，
    避免污染真实运行数据。
    """

    project_root: Path
    data_dir: Path
    logs_dir: Path
    app_version: str = "0.1.0"
    host: str = "127.0.0.1"
    port: int = 8765
    max_upload_bytes: int = 20 * 1024 * 1024
    max_image_pixels: int = 80_000_000
    default_page_size: int = 50
    max_page_size: int = 100
    cors_origin_regex: str = r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$"
    camera_probe_max_index: int = 3
    # 不指定分辨率时请求 16:9 模式。部分 USB 相机在 640x480（4:3）下会把
    # 16:9 传感器画面非等比压缩，导致采集和拼接结果整体纵向拉长。
    camera_default_width: int = 1280
    camera_default_height: int = 720
    # USB2 带宽下未压缩的 YUY2 无法支撑 720p/1080p 高帧率；
    # 优先请求 MJPG，再由驱动协商目标帧率。
    camera_target_fps: int = 30
    camera_preferred_fourcc: str = "MJPG"
    camera_preview_quality: int = 80
    camera_capture_quality: int = 95
    camera_max_preview_width: int = 1920
    camera_read_failure_limit: int = 10
    job_worker_count: int = 1
    # 标准板提取图与 SIFT 特征的内存缓存条目数；按套件+标准图 ID 分键。
    reference_cache_size: int = 8
    # 触发 quality.review_required 的告警码，可用 PCB_REVIEW_WARNING_CODES 覆盖。
    review_warning_codes: frozenset[str] = DEFAULT_REVIEW_WARNING_CODES

    @property
    def kits_dir(self) -> Path:
        return self.data_dir / "kits"

    @property
    def file_registry_path(self) -> Path:
        return self.data_dir / "file_registry.json"

    @property
    def camera_sessions_dir(self) -> Path:
        return self.data_dir / "camera" / "sessions"

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.kits_dir.mkdir(parents=True, exist_ok=True)
        self.camera_sessions_dir.mkdir(parents=True, exist_ok=True)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)


def load_settings(
    data_dir: Path | None = None,
    logs_dir: Path | None = None,
) -> Settings:
    """从环境变量和默认根目录构建配置。

    可用环境变量：
    - PCB_DATA_DIR：运行数据目录
    - PCB_LOGS_DIR：日志目录
    - PCB_CAMERA_WIDTH / PCB_CAMERA_HEIGHT：未指定分辨率时的请求值
    - PCB_CAMERA_FPS：请求的采集帧率
    - PCB_CAMERA_FOURCC：请求的像素格式（默认 MJPG；设为空字符串则不请求）
    - PCB_REFERENCE_CACHE_SIZE：标准图结果的内存缓存条目数
    - PCB_REVIEW_WARNING_CODES：触发人工复核的告警码，逗号分隔；设为空字符串表示
      只有质量未通过时才需要复核
    """

    resolved_data_dir = data_dir or Path(
        os.environ.get("PCB_DATA_DIR", PROJECT_ROOT / "data")
    )
    resolved_logs_dir = logs_dir or Path(
        os.environ.get("PCB_LOGS_DIR", PROJECT_ROOT / "logs")
    )
    return Settings(
        project_root=PROJECT_ROOT,
        data_dir=Path(resolved_data_dir).resolve(),
        logs_dir=Path(resolved_logs_dir).resolve(),
        camera_default_width=_env_int("PCB_CAMERA_WIDTH", 1280),
        camera_default_height=_env_int("PCB_CAMERA_HEIGHT", 720),
        camera_target_fps=_env_int("PCB_CAMERA_FPS", 30),
        camera_preferred_fourcc=os.environ.get("PCB_CAMERA_FOURCC", "MJPG"),
        reference_cache_size=_env_int("PCB_REFERENCE_CACHE_SIZE", 8),
        review_warning_codes=_env_codes("PCB_REVIEW_WARNING_CODES"),
    )


def _env_codes(name: str) -> frozenset[str]:
    value = os.environ.get(name)
    if value is None:
        return DEFAULT_REVIEW_WARNING_CODES
    return frozenset(part.strip() for part in value.split(",") if part.strip())


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if not value:
        return default
    try:
        parsed = int(value)
    except ValueError:
        return default
    return parsed if parsed > 0 else default
