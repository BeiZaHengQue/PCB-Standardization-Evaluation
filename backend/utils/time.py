from __future__ import annotations

from datetime import datetime


def now_iso() -> str:
    """返回带本机时区的 ISO 8601 时间，精确到微秒以便稳定排序。"""

    return datetime.now().astimezone().isoformat(timespec="microseconds")


def timestamp_slug(value: str) -> str:
    """把 ISO 时间转成可做目录/文件名的紧凑格式；无法解析时返回 ``unknown``。"""

    try:
        return datetime.fromisoformat(value).strftime("%Y-%m-%d_%H%M%S")
    except (TypeError, ValueError):
        return "unknown"
