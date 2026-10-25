from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 出现这些风险告警时，即使任务成功也标记为需要人工复核。
# chain_drift 不在此列：按残差阈值单独判定，见 chain_drift_review_px。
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
    # 单个拼接/处理/检测任务的采集帧上限。显微镜放大后拍摄一块大板可能
    # 需要数百帧；上限只防止误传超大列表，不是拼接能力评估。
    max_capture_frames: int = 500
    # 标准板提取图与 SIFT 特征的内存缓存条目数；按套件+标准图 ID 分键。
    reference_cache_size: int = 8
    # 触发 quality.review_required 的告警码，可用 PCB_REVIEW_WARNING_CODES 覆盖。
    review_warning_codes: frozenset[str] = DEFAULT_REVIEW_WARNING_CODES
    # chain_drift 单独按最大闭环残差判定：告警码不分强弱，而真实会话中
    # 16px 级残差已出现肉眼可见错位，7.9px 及以下未见错位。0 表示不按残差复核。
    chain_drift_review_px: float = 10.0
    # 检测权重文件或目录；None 表示扫描 project_root/models。
    # 用 PCB_DETECTOR_WEIGHTS 指向同事交付的 checkpoint，避免写死路径。
    detector_weights: Path | None = None
    # 推理输入边长与置信度阈值。矫正图分辨率高（实测 2707x1103），
    # imgsz 过小会把小元件压缩到几乎没有像素，导致漏检。
    detector_imgsz: int = 1920
    detector_conf: float = 0.25
    # 元件评估（模板逐框比对）MVP：只输出状态与分数，不出总分。
    # 阈值只在合成场景验证过，真实板需要按同板样本调；关闭后退回 not_available。
    region_eval_enabled: bool = True
    region_pass_score: float = 0.85
    region_shift_px: float = 3.0
    region_min_size_px: int = 8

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

    @property
    def detector_weight_candidates(self) -> tuple[Path, ...]:
        """按顺序扫描的权重位置。

        显式配置 `PCB_DETECTOR_WEIGHTS` 时只查该处；否则依次查 `models/`
        （本地放权重的习惯路径）与 `mode/checkpoint/`（同事在仓库里交付的路径），
        避免换个环境就“权重缺失”。
        """

        if self.detector_weights is not None:
            return (self.detector_weights,)
        return (
            self.project_root / "models",
            self.project_root / "mode",
        )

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
    - PCB_MAX_CAPTURE_FRAMES：单个任务的采集帧上限（默认 500）
    - PCB_REVIEW_WARNING_CODES：触发人工复核的告警码，逗号分隔；设为空字符串表示
      只有质量未通过时才需要复核
    - PCB_CHAIN_DRIFT_REVIEW_PX：闭环残差超过该像素值即需要复核（默认 10，0 关闭）
    - PCB_DETECTOR_WEIGHTS：检测权重文件或目录；未设置时扫描 project_root/models
    - PCB_DETECTOR_IMGSZ：检测推理输入边长（默认 1920）
    - PCB_DETECTOR_CONF：检测置信度阈值（默认 0.25）
    - PCB_REGION_EVAL_ENABLED：是否启用模板逐框元件评估（默认 true）
    - PCB_REGION_PASS_SCORE：SSIM 通过门槛（默认 0.85）
    - PCB_REGION_SHIFT_PX：允许位移像素（默认 3）
    - PCB_REGION_MIN_SIZE_PX：可评估框的最小边长（默认 8）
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
        max_capture_frames=_env_int("PCB_MAX_CAPTURE_FRAMES", 500),
        review_warning_codes=_env_codes("PCB_REVIEW_WARNING_CODES"),
        chain_drift_review_px=_env_float("PCB_CHAIN_DRIFT_REVIEW_PX", 10.0),
        detector_weights=_env_optional_path("PCB_DETECTOR_WEIGHTS"),
        detector_imgsz=_env_int("PCB_DETECTOR_IMGSZ", 1920),
        detector_conf=_env_float("PCB_DETECTOR_CONF", 0.25),
        region_eval_enabled=_env_bool("PCB_REGION_EVAL_ENABLED", True),
        region_pass_score=_env_float("PCB_REGION_PASS_SCORE", 0.85),
        region_shift_px=_env_float("PCB_REGION_SHIFT_PX", 3.0),
        region_min_size_px=_env_int("PCB_REGION_MIN_SIZE_PX", 8),
    )


def _env_optional_path(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    return Path(value).expanduser().resolve()


def _env_codes(name: str) -> frozenset[str]:
    value = os.environ.get(name)
    if value is None:
        return DEFAULT_REVIEW_WARNING_CODES
    return frozenset(part.strip() for part in value.split(",") if part.strip())


def _env_float(name: str, default: float) -> float:
    value = os.environ.get(name)
    if not value:
        return default
    try:
        parsed = float(value)
    except ValueError:
        return default
    return parsed if parsed >= 0 else default


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if not value:
        return default
    try:
        parsed = int(value)
    except ValueError:
        return default
    return parsed if parsed > 0 else default
