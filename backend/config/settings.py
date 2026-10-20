from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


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
    camera_preview_quality: int = 80
    camera_capture_quality: int = 95
    camera_max_preview_width: int = 1920
    camera_read_failure_limit: int = 10
    job_worker_count: int = 1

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
    )
