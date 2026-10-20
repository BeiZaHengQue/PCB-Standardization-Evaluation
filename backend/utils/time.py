from __future__ import annotations

from datetime import datetime


def now_iso() -> str:
    """返回带本机时区的 ISO 8601 时间，精确到微秒以便稳定排序。"""

    return datetime.now().astimezone().isoformat(timespec="microseconds")
