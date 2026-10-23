"""告警来源阶段标记。

同一份告警可能来自拼接、板面处理或对齐等不同阶段，返回给前端前统一补
``stage``，保留已有阶段、不覆盖上游更具体的标记。
"""

from __future__ import annotations

from typing import Any


def with_stage(
    warnings: list[dict[str, Any]], stage: str
) -> list[dict[str, Any]]:
    return [
        {**warning, "stage": str(warning.get("stage") or stage)}
        for warning in warnings
    ]
