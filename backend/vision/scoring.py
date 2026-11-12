"""装配质量评分：把逐框比对结果折算成四维分数、缺陷列表与总分。

口径见 ``docs/plans/评分规则评审_20261111.md`` 第 7 节（V1.1 确认稿）：

- 缺陷**多项并存**，按优先级判定：漏装 → 错装 → 装反 → 偏位；
- 同一元件同一维度最多扣一次；
- 漏装只进完整性，不再参与其他维度；
- 错装只进正确性，暂不参与方向与位置；
- 身份正确的元件，方向与位置分别评分（装反的元件位置仍可评）；
- 四维等权，保留两位小数；合格线默认 60 分。

判定依据都来自 ``region_evaluator`` 的逐框结果：

- ``score``：标准图与待测图的归一化互相关最高分；
- ``flipped_score``：模板旋转 180° 后的最高分，明显更高即装反；
- ``detail_ratio``：待测与标准 patch 的细节强度比，明显更低即漏装。

漏装的细节比阈值目前没有真实缺陷样本可标定，取 0.35 只是保守起点，
换到真实漏装样本后必须重标；阈值放在配置里，不改代码即可调。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.vision.region_evaluator import (
    STATUS_SHIFTED,
    STATUS_UNKNOWN,
)

DIMENSION_COMPLETENESS = "completeness"
DIMENSION_CORRECTNESS = "correctness"
DIMENSION_ORIENTATION = "orientation"
DIMENSION_POSITION = "position"
_DIMENSIONS = (
    DIMENSION_COMPLETENESS,
    DIMENSION_CORRECTNESS,
    DIMENSION_ORIENTATION,
    DIMENSION_POSITION,
)

DIMENSION_STATUS_APPLICABLE = "applicable"
DIMENSION_STATUS_NOT_APPLICABLE = "not_applicable"
DIMENSION_STATUS_NOT_EVALUABLE = "not_evaluable"

DEFECT_MISSING = "missing"
DEFECT_WRONG = "wrong"
DEFECT_REVERSED = "reversed"
DEFECT_SHIFTED = "shifted"

_DIMENSION_DEFECTS = {
    DIMENSION_COMPLETENESS: DEFECT_MISSING,
    DIMENSION_CORRECTNESS: DEFECT_WRONG,
    DIMENSION_ORIENTATION: DEFECT_REVERSED,
    DIMENSION_POSITION: DEFECT_SHIFTED,
}

# 14 类中文元件里存在安装方向的类别（``model.names`` 实测，2026-11-09 权重）。
# 色环电阻、贴片电阻、开关、引脚无极性，不在表内；电容按有方向处理——
# 陶瓷电容本身对称，180° 不会明显更高分，不会误判装反。
DEFAULT_DIRECTION_CATEGORIES = frozenset(
    {
        "LED灯",
        "发光二极管",
        "二极管",
        "电容",
        "芯片",
        "三极管",
        "蜂鸣器",
        "数码屏幕",
        "接口",
        "电源接口",
    }
)


@dataclass(frozen=True, slots=True)
class ScoringOptions:
    """评分口径与判定阈值。

    ``flip_margin``：180° 分数要比 0° 高出该值才判装反，避免对称元件的
    微小抖动被当成方向错误。

    ``missing_detail_ratio``：``changed`` 元件的细节强度比低于该值判漏装，
    否则判错装。该阈值**尚未用真实漏装样本标定**，只用于把明显空位与
    “装了别的东西”分开。
    """

    pass_threshold: float = 60.0
    pass_score: float = 0.63
    shift_px: float = 15.0
    direction_categories: frozenset[str] = field(
        default_factory=lambda: DEFAULT_DIRECTION_CATEGORIES
    )
    flip_margin: float = 0.05
    missing_detail_ratio: float = 0.35
    round_digits: int = 2


@dataclass(slots=True)
class _Assessment:
    """单个元件的判定结果；``None`` 表示该维度不可评估。"""

    installed: bool | None
    identity_correct: bool | None
    orientation_correct: bool | None
    position_correct: bool | None
    has_direction: bool
    defects: list[str] = field(default_factory=list)


def score_evaluation(
    items: list[dict[str, Any]],
    options: ScoringOptions | None = None,
) -> dict[str, Any]:
    """按 7.3 的分母规则输出四维分数与总分。

    ``items`` 是 ``EvaluationService`` 组装的逐项结果，必须含
    ``status`` / ``component_name`` / ``score``，可选
    ``flipped_score`` / ``detail_ratio`` / ``offset_px``。
    """

    opts = options or ScoringOptions()
    assessments = [(item, _assess(item, opts)) for item in items]

    dimensions: dict[str, dict[str, Any]] = {}
    for dimension in _DIMENSIONS:
        dimensions[dimension] = _dimension(dimension, assessments, opts)

    defects = [
        {
            "annotation_id": item.get("annotation_id"),
            "reference_designator": item.get("reference_designator"),
            "component_name": item.get("component_name"),
            "types": assessment.defects,
        }
        for item, assessment in assessments
        if assessment.defects
    ]

    evaluable = [
        dimensions[dimension]
        for dimension in _DIMENSIONS
        if dimensions[dimension]["status"] == DIMENSION_STATUS_APPLICABLE
    ]
    not_evaluable = any(
        dimensions[dimension]["status"] == DIMENSION_STATUS_NOT_EVALUABLE
        for dimension in _DIMENSIONS
    )

    score: float | None = None
    if not not_evaluable and evaluable:
        score = round(
            sum(dimension["score"] for dimension in evaluable) / len(evaluable),
            opts.round_digits,
        )

    return {
        "status": _overall_status(evaluable, not_evaluable),
        "score": score,
        "pass_threshold": opts.pass_threshold,
        "passed": None if score is None else score >= opts.pass_threshold,
        "review_required": not_evaluable,
        "dimensions": dimensions,
        "defects": defects,
    }


def _assess(item: dict[str, Any], options: ScoringOptions) -> _Assessment:
    """按 7.2 的顺序判定单个元件。

    顺序：是否安装 → 身份是否正确 → 方向是否正确 → 位置是否合格。
    前一步判否的元件不再参与后续判定，避免跨维度重复扣分。
    """

    component_name = str(item.get("component_name") or "")
    has_direction = component_name in options.direction_categories
    status = str(item.get("status") or "")

    if status == STATUS_UNKNOWN:
        # “看不清”不等于“通过”，整件转人工复核。
        return _Assessment(
            installed=None,
            identity_correct=None,
            orientation_correct=None,
            position_correct=None,
            has_direction=has_direction,
        )

    score = item.get("score")
    flipped_score = item.get("flipped_score")
    offset_px = item.get("offset_px")
    score = float(score) if score is not None else -1.0
    flipped = float(flipped_score) if flipped_score is not None else None
    offset = float(offset_px) if offset_px is not None else None

    # 无方向元件允许镜像比对：0° 与 180° 取高分，按同一个元件看。
    effective_score = score
    if not has_direction and flipped is not None:
        effective_score = max(score, flipped)

    reversed_orientation = (
        has_direction
        and flipped is not None
        and flipped >= options.pass_score
        and flipped > score + options.flip_margin
    )

    installed = True
    identity_correct = True
    orientation_correct = True
    defects: list[str] = []

    if not reversed_orientation and effective_score < options.pass_score:
        # 不像标准件：先看是不是空位（漏装），否则算错装。
        detail_ratio = item.get("detail_ratio")
        if (
            detail_ratio is not None
            and float(detail_ratio) < options.missing_detail_ratio
        ):
            installed = False
            identity_correct = None
            orientation_correct = None
            defects.append(DEFECT_MISSING)
        else:
            identity_correct = False
            orientation_correct = None
            defects.append(DEFECT_WRONG)

    if installed is False or identity_correct is False:
        return _Assessment(
            installed=installed,
            identity_correct=identity_correct,
            orientation_correct=orientation_correct,
            position_correct=None,
            has_direction=has_direction,
            defects=defects,
        )

    if reversed_orientation:
        orientation_correct = False
        defects.append(DEFECT_REVERSED)

    position_correct = None
    if offset is not None:
        position_correct = offset <= options.shift_px
        if not position_correct:
            defects.append(DEFECT_SHIFTED)
    elif status == STATUS_SHIFTED:
        # 状态已是偏位但没带 offset，按偏位处理，避免算成合格。
        position_correct = False
        defects.append(DEFECT_SHIFTED)

    return _Assessment(
        installed=installed,
        identity_correct=identity_correct,
        orientation_correct=orientation_correct,
        position_correct=position_correct,
        has_direction=has_direction,
        defects=defects,
    )


def _dimension(
    dimension: str,
    assessments: list[tuple[dict[str, Any], _Assessment]],
    options: ScoringOptions,
) -> dict[str, Any]:
    """按 7.3 的分母口径统计一个维度。

    分母只算该维度适用的元件；``None`` 表示该件在这个维度不可评估，
    整个维度置 ``not_evaluable``，不把“没检查”算成满分。
    """

    numerator = 0
    denominator = 0
    has_unknown = False
    defect_counts: dict[str, int] = {}

    for _item, assessment in assessments:
        counted, value = _dimension_value(dimension, assessment)
        if not counted:
            continue
        denominator += 1
        if value is None:
            has_unknown = True
        elif value:
            numerator += 1

        defect = _DIMENSION_DEFECTS[dimension]
        if defect in assessment.defects:
            defect_counts[defect] = defect_counts.get(defect, 0) + 1

    if denominator == 0:
        status = DIMENSION_STATUS_NOT_APPLICABLE
    elif has_unknown:
        status = DIMENSION_STATUS_NOT_EVALUABLE
    else:
        status = DIMENSION_STATUS_APPLICABLE

    score: float | None = None
    if status == DIMENSION_STATUS_APPLICABLE:
        score = round(numerator / denominator * 100, options.round_digits)

    return {
        "status": status,
        "numerator": numerator,
        "denominator": denominator,
        "score": score,
        "defects": defect_counts,
    }


def _dimension_value(
    dimension: str, assessment: _Assessment
) -> tuple[bool, bool | None]:
    """返回 ``(该件是否参与该维度, 是否合格)``。"""

    if dimension == DIMENSION_COMPLETENESS:
        return True, assessment.installed
    if dimension == DIMENSION_CORRECTNESS:
        return assessment.installed is not False, assessment.identity_correct
    if dimension == DIMENSION_ORIENTATION:
        counted = (
            assessment.installed is not False
            and assessment.identity_correct is not False
            and assessment.has_direction
        )
        return counted, assessment.orientation_correct
    counted = (
        assessment.installed is not False
        and assessment.identity_correct is not False
    )
    return counted, assessment.position_correct


def _overall_status(evaluable: list[dict[str, Any]], not_evaluable: bool) -> str:
    if not_evaluable:
        return DIMENSION_STATUS_NOT_EVALUABLE
    if evaluable:
        return DIMENSION_STATUS_APPLICABLE
    return DIMENSION_STATUS_NOT_APPLICABLE
