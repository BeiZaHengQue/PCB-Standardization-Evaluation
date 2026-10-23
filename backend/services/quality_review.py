"""任务成功与质量可用的分离规则。

``quality.passed`` 表示算法质量检查是否通过；``quality.review_required`` 表示
结果是否仍需人工确认。具体哪些告警触发复核由配置决定，避免把阈值判断写死。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def needs_review(
    quality: Mapping[str, Any], review_codes: frozenset[str]
) -> bool:
    """质量未通过，或出现配置中的风险告警时，需要人工复核。"""

    if not quality.get("passed", False):
        return True

    warnings = quality.get("warnings") or ()
    return any(
        isinstance(warning, Mapping) and warning.get("code") in review_codes
        for warning in warnings
    )


def apply_review_required(
    quality: dict[str, Any], review_codes: frozenset[str]
) -> dict[str, Any]:
    """就地补充 ``review_required`` 并返回同一个字典，便于直接写入结果。"""

    quality["review_required"] = needs_review(quality, review_codes)
    return quality
