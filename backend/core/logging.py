from __future__ import annotations

import contextvars
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id", default="-"
)

_LOG_FORMAT = "%(asctime)s %(levelname)s [%(request_id)s] %(name)s - %(message)s"


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


def configure_logging(logs_dir: Path) -> None:
    """配置控制台和滚动文件日志。

    重复调用时先移除本模块添加的 handler，避免测试或多次 create_app
    产生重复日志行。
    """

    logs_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()

    for handler in list(root.handlers):
        if getattr(handler, "_pcb_managed", False):
            root.removeHandler(handler)
            handler.close()

    formatter = logging.Formatter(_LOG_FORMAT)
    request_filter = RequestIdFilter()

    file_handler = RotatingFileHandler(
        logs_dir / "backend.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(request_filter)
    file_handler._pcb_managed = True  # type: ignore[attr-defined]

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.addFilter(request_filter)
    console_handler._pcb_managed = True  # type: ignore[attr-defined]

    root.setLevel(logging.INFO)
    root.addHandler(console_handler)
    root.addHandler(file_handler)
