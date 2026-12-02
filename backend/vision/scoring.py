"""装配质量评分：把逐框比对结果折算成扣分制总分、四维明细与缺陷列表。

口径（2026-11-18 北子拍板，取代 V1.0 四维加权平均）：

- 每个元件满分 = 100 / 总元件数；
- 单个缺陷扣分 = 严重度系数 × 每件满分：
  漏装 1.0、错装 1.0、装反 0.8、偏移明显 0.5、偏移轻微 0.3；
- 总分 = 100 − 累计扣分，输出时超过 98 按 98 封顶；
- 四维（完整性/正确性/方向/位置）照常计算，只用于定位问题类型，不参与总分；
- 级联判定：漏装不再参与后续；错装不看方向；装反不看偏移。

判定依据都来自 ``region_evaluator`` 的逐框结果：

- ``score``：标准图与待测图的归一化互相关最高分；
- ``flipped_score``：模板旋转 180° 后的最高分，明显更高即装反；
- ``detail_ratio``：待测与标准 patch 的细节强度比，明显更低即漏装。

偏移分档按 ``offset_px``：超过 ``shift_obvious_px`` 判明显，超过
``shift_slight_px`` 判轻微。这两个阈值**尚未用真实板标定**（原 15–25 /
25–40px 分段实测不可靠），换实测样本后必须重标；阈值放在配置里，
不改代码即可调。四维的位置合格线仍是 ``shift_px``，与扣分起点
``shift_slight_px`` 是两套口径：四维只展示，扣分只看缺陷严重度。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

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

    ``shift_px`` / ``shift_slight_px`` / ``shift_obvious_px``：位置容差与
    偏移分档。四维展示沿用 ``shift_px``；扣分制在 ``shift_slight_px`` 以上
    开始扣分，``shift_obvious_px`` 以上按明显偏移扣分。分档阈值同样
    **尚未用真实板标定**。
    """

    pass_threshold: float = 60.0
    pass_score: float = 0.63
    shift_px: float = 15.0
    shift_slight_px: float = 8.0
    shift_obvious_px: float = 15.0
    # 按类别的偏移合格线；未命中的类别用 shift_px。
    category_shift_px: Mapping[str, float] = field(default_factory=dict)
    direction_categories: frozenset[str] = field(
        default_factory=lambda: DEFAULT_DIRECTION_CATEGORIES
    )
    flip_margin: float = 0.05
    missing_detail_ratio: float = 0.35
    # 纹理极低（<该值）说明该位置基本是空焊盘，直接判漏装，不必再等
    # 中心色/焊点证据；排针类实测最低约 0.11，不会被这条误伤。
    missing_detail_hard_ratio: float = 0.10
    # 按类匹配阈值（与元件评估同一个表），用于判定错装候选是否真的像该类别。
    category_pass_scores: Mapping[str, float] = field(default_factory=dict)
    # 错装识别：候选最高分要过对方阈值，且与次高分差达到该值才判错装。
    # 2026-12-01 实测 0.05 会把接口误认成电解电容（gap 0.14）之类，提到 0.20。
    wrong_gap: float = 0.20
    # 漏装证据：框中心与板面背景色的 Lab 色差低于该值判漏装。
    missing_center_delta: float = 20.0
    # 分数已过阈值时，中心亮度差（标准 L 中位 - 待测 L 中位）超出
    # (下界, 上界) 仍转人工；None 表示该侧不限。见 settings 常量注释。
    luma_limits: Mapping[
        str, tuple[float | None, float | None]
    ] = field(default_factory=dict)
    # 待审核项占总数超过该比例时，判定为环境/采集不可靠，整张不进逐项审核；
    # 元件太少时比例没有意义，至少达到该件数才启用。
    pending_ratio_limit: float = 0.5
    unreliable_min_components: int = 5
    round_digits: int = 2
    # 扣分制：每个元件满分 100 / 总元件数，按缺陷严重度扣份额。
    max_score: float = 100.0
    score_ceiling: float = 98.0
    severity_missing: float = 1.0
    severity_wrong: float = 1.0
    severity_reversed: float = 0.8
    severity_shifted_obvious: float = 0.5
    severity_shifted_slight: float = 0.3


@dataclass(slots=True)
class _Assessment:
    """单个元件的判定结果；``None`` 表示该维度不可评估。"""

    installed: bool | None
    identity_correct: bool | None
    orientation_correct: bool | None
    position_correct: bool | None
    has_direction: bool
    defects: list[str] = field(default_factory=list)
    # 偏移严重度："obvious" / "slight"；无偏移或四维判合格但轻微时为 None。
    shift_severity: str | None = None
    # 判不准、需要人工审核：计入待审数，总分挂起。
    pending_review: bool = False


def score_evaluation(
    items: list[dict[str, Any]],
    options: ScoringOptions | None = None,
) -> dict[str, Any]:
    """按扣分制输出总分，同时保留四维明细与缺陷列表。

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
    # 有待审核项时总分挂起，等人工逐项审核完再重算；
    # 待审比例过高说明采集环境不可靠，整张不进逐项审核。
    pending_review = sum(
        1 for _item, assessment in assessments if assessment.pending_review
    )
    environment_unreliable = bool(
        len(assessments) >= opts.unreliable_min_components
        and pending_review / len(assessments) > opts.pending_ratio_limit
    )

    deductions, total_deduction, component_points = _deductions(
        assessments, opts
    )

    score: float | None = None
    if (
        not environment_unreliable
        and not pending_review
        and not not_evaluable
        and evaluable
    ):
        score = round(
            min(
                opts.score_ceiling,
                max(0.0, opts.max_score - total_deduction),
            ),
            opts.round_digits,
        )

    item_status = [
        _item_status(assessment) for _item, assessment in assessments
    ]

    return {
        "status": (
            "environment_unreliable"
            if environment_unreliable
            else (
                "pending_review"
                if pending_review
                else _overall_status(evaluable, not_evaluable)
            )
        ),
        "score": score,
        "item_status": item_status,
        "environment_unreliable": environment_unreliable,
        "pass_threshold": opts.pass_threshold,
        "passed": None if score is None else score >= opts.pass_threshold,
        # 环境不可靠时不进逐项审核，也不应显示「待复核」。
        "review_required": (
            (not_evaluable or pending_review > 0) and not environment_unreliable
        ),
        "pending_review": pending_review,
        "dimensions": dimensions,
        "defects": defects,
        "deductions": deductions,
        "total_deduction": round(total_deduction, opts.round_digits),
        "component_count": len(assessments),
        "component_points": round(component_points, opts.round_digits),
        "max_score": opts.max_score,
        "score_ceiling": opts.score_ceiling,
        "severity": {
            DEFECT_MISSING: opts.severity_missing,
            DEFECT_WRONG: opts.severity_wrong,
            DEFECT_REVERSED: opts.severity_reversed,
            DEFECT_SHIFTED: {
                "obvious": opts.severity_shifted_obvious,
                "slight": opts.severity_shifted_slight,
            },
        },
    }


def _deductions(
    assessments: list[tuple[dict[str, Any], _Assessment]],
    options: ScoringOptions,
) -> tuple[list[dict[str, Any]], float, float]:
    """按元件扣分制累加扣分。

    每件满分 = ``max_score / 元件数``；每件只扣最严重的一项（缺陷按
    漏装 → 错装 → 装反 → 偏移的顺序互斥）。偏移轻微但四维位置仍判合格
    的件，也在这里扣 0.3，四维只负责展示。
    """

    count = len(assessments)
    if count == 0:
        return [], 0.0, 0.0

    component_points = options.max_score / count
    rows: list[dict[str, Any]] = []
    total = 0.0
    for item, assessment in assessments:
        deduction = _deduction_for(assessment, options)
        if deduction is None:
            continue
        defect_type, severity, factor = deduction
        points = factor * component_points
        total += points
        rows.append(
            {
                "annotation_id": item.get("annotation_id"),
                "reference_designator": item.get("reference_designator"),
                "component_name": item.get("component_name"),
                "type": defect_type,
                "severity": severity,
                "factor": factor,
                "points": round(points, options.round_digits),
            }
        )
    return rows, total, component_points


def _deduction_for(
    assessment: _Assessment, options: ScoringOptions
) -> tuple[str, str, float] | None:
    """返回一件元件的 ``(缺陷类型, 严重度, 扣分系数)``，按优先级互斥。"""

    defects = assessment.defects
    if DEFECT_MISSING in defects:
        return DEFECT_MISSING, "full", options.severity_missing
    if DEFECT_WRONG in defects:
        return DEFECT_WRONG, "full", options.severity_wrong
    if DEFECT_REVERSED in defects:
        return DEFECT_REVERSED, "full", options.severity_reversed
    if assessment.shift_severity == "obvious":
        return DEFECT_SHIFTED, "obvious", options.severity_shifted_obvious
    if assessment.shift_severity == "slight":
        return DEFECT_SHIFTED, "slight", options.severity_shifted_slight
    return None


def _luma_suspicious(
    item: dict[str, Any], component_name: str, options: ScoringOptions
) -> bool:
    """中心亮度差是否超出该类别允许范围（仅作转人工证据）。"""

    limits = options.luma_limits.get(component_name)
    luma_delta = item.get("center_luma_delta")
    if limits is None or luma_delta is None:
        return False
    lower, upper = limits
    value = float(luma_delta)
    return (lower is not None and value < lower) or (
        upper is not None and value > upper
    )


def _assess(item: dict[str, Any], options: ScoringOptions) -> _Assessment:
    """按 7.2 的顺序判定单个元件。

    顺序：是否安装 → 身份是否正确 → 方向是否正确 → 位置是否合格。
    前一步判否的元件不再参与后续判定，避免跨维度重复扣分。
    """

    component_name = str(item.get("component_name") or "")
    has_direction = component_name in options.direction_categories
    status = str(item.get("status") or "")
    own_threshold = float(
        options.category_pass_scores.get(component_name, options.pass_score)
    )

    # 人工审核结论优先：审核后重算总分时按结论固定逐件判定。
    review_result = str(item.get("review_result") or "")
    if review_result:
        if review_result == "pass":
            return _Assessment(
                installed=True,
                identity_correct=True,
                orientation_correct=True,
                position_correct=True,
                has_direction=has_direction,
            )
        if review_result == "missing":
            return _Assessment(
                installed=False,
                identity_correct=None,
                orientation_correct=None,
                position_correct=None,
                has_direction=has_direction,
                defects=[DEFECT_MISSING],
            )
        if review_result == "wrong":
            return _Assessment(
                installed=True,
                identity_correct=False,
                orientation_correct=None,
                position_correct=None,
                has_direction=has_direction,
                defects=[DEFECT_WRONG],
            )
        if review_result == "reversed":
            return _Assessment(
                installed=True,
                identity_correct=True,
                orientation_correct=False,
                position_correct=None,
                has_direction=has_direction,
                defects=[DEFECT_REVERSED],
            )
        if review_result in ("shifted_obvious", "shifted_slight"):
            return _Assessment(
                installed=True,
                identity_correct=True,
                orientation_correct=True,
                position_correct=False,
                has_direction=has_direction,
                defects=[DEFECT_SHIFTED],
                shift_severity=(
                    "obvious" if review_result == "shifted_obvious" else "slight"
                ),
            )

    if status == STATUS_UNKNOWN:
        # “看不清”不等于“通过”，整件转人工审核。
        return _Assessment(
            installed=None,
            identity_correct=None,
            orientation_correct=None,
            position_correct=None,
            has_direction=has_direction,
            pending_review=True,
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

    # 电解电容的白条纹极角判不了时返回 None，不影响原有 flip 判据。
    polarity_reversed = item.get("polarity_mismatch") is True
    # 装反判定只看 180° 分数是否显著高于 0°：装反后 0° 仍可能及格
    # （结构对称/纹理相似），不能要求 0° 低于阈值才判（2026-12-03 模拟验证：
    # 芯片 0° 0.73 / 180° 0.97 被误判 pass，拨动开关被误判 shifted）。
    # 只对 direction_categories 里的类别生效，无方向件不会误报。
    flipped_reversed = (
        flipped is not None
        # 翻转分要明显高于阈值，避免低分件的微小波动被当成装反
        # （好板重拍实测：接口 0°0.396 / 180°0.456 只差 0.06）。
        and flipped >= own_threshold + options.flip_margin
        and flipped > score + options.flip_margin
    )
    reversed_orientation = has_direction and (
        polarity_reversed or flipped_reversed
    )

    # 分数已过阈值、但中心亮度变化异常：漏装/错装/装反会让本体颜色大变
    # （2026-12-03 D-82DDC067：R12 漏装 -45、LED13 错装 +52、LED12 漏装 +17.5），
    # 0° 分数却仍及格。证据不足以直接判缺陷，转人工复核。
    if (
        not reversed_orientation
        and effective_score >= own_threshold
        and _luma_suspicious(item, component_name, options)
    ):
        return _Assessment(
            installed=None,
            identity_correct=None,
            orientation_correct=None,
            position_correct=None,
            has_direction=has_direction,
            pending_review=True,
        )

    installed = True
    identity_correct = True
    orientation_correct = True
    defects: list[str] = []

    if not reversed_orientation and effective_score < own_threshold:
        # 判定链（2026-11-30）：装反优先，其次错装、漏装，都判不准就转人工审核。
        detail_ratio = item.get("detail_ratio")
        center_delta = item.get("center_delta")
        wrong_as = item.get("wrong_as")
        wrong_score = item.get("wrong_score")
        wrong_gap = item.get("wrong_gap")
        wrong_threshold = float(
            options.category_pass_scores.get(str(wrong_as), options.pass_score)
        )
        wrong_confirmed = (
            wrong_as is not None
            and wrong_score is not None
            and float(wrong_score) >= wrong_threshold
            and wrong_gap is not None
            and float(wrong_gap) >= options.wrong_gap
        )
        # 漏焊/漏装：焊点明显减少（标准 >=2 个，待测少一个）直接判漏装；
        # 否则纹理低必须同时中心接近板色，避免排针/接口这类纹理天然低的
        # 在位元件被误判成漏装（2026-12-01 实测）。
        solder_ref = item.get("solder_points_ref")
        solder_moving = item.get("solder_points_moving")
        solder_short = (
            solder_ref is not None
            and solder_moving is not None
            and int(solder_ref) >= 2
            and int(solder_moving) < int(solder_ref)
        )
        center_near_board = (
            center_delta is not None
            and float(center_delta) < options.missing_center_delta
        )
        # 焊点数量受光照/反光影响大（实测同件 5/4、3/1 波动），只能作为
        # 「纹理也明显低」时的补充证据，不能单独判漏装。
        low_detail = (
            detail_ratio is not None
            and float(detail_ratio) < options.missing_detail_ratio
        )
        missing_confirmed = (
            (
                detail_ratio is not None
                and float(detail_ratio) < options.missing_detail_hard_ratio
            )
            or (
                detail_ratio is not None
                and float(detail_ratio) < 0.8
                and center_near_board
            )
            or (solder_short and low_detail)
        )
        if wrong_confirmed:
            identity_correct = False
            orientation_correct = None
            defects.append(DEFECT_WRONG)
        elif missing_confirmed:
            installed = False
            identity_correct = None
            orientation_correct = None
            defects.append(DEFECT_MISSING)
        elif status != STATUS_UNKNOWN:
            # 不像标准件、不像别的类别、也不像空位：判不准，转人工审核。
            return _Assessment(
                installed=None,
                identity_correct=None,
                orientation_correct=None,
                position_correct=None,
                has_direction=has_direction,
                pending_review=True,
            )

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
        # 级联：方向已错，不再评估偏移，也不再参与位置维度。
        return _Assessment(
            installed=installed,
            identity_correct=identity_correct,
            orientation_correct=False,
            position_correct=None,
            has_direction=has_direction,
            defects=[*defects, DEFECT_REVERSED],
        )

    position_correct = None
    shift_severity: str | None = None
    if offset is not None:
        shift_threshold = float(
            options.category_shift_px.get(component_name, options.shift_px)
        )
        # 扣分分档按类别阈值同比例缩放（默认表为空时与全局一致）。
        scale = (
            shift_threshold / options.shift_px
            if options.shift_px > 0
            else 1.0
        )
        obvious_threshold = options.shift_obvious_px * scale
        slight_threshold = options.shift_slight_px * scale
        position_correct = offset <= shift_threshold
        if not position_correct:
            defects.append(DEFECT_SHIFTED)
            shift_severity = (
                "obvious" if offset > obvious_threshold else "slight"
            )
        elif offset > slight_threshold:
            # 四维位置仍判合格，但扣分制按轻微偏移扣分。
            shift_severity = "slight"
    elif status == STATUS_SHIFTED:
        # 状态已是偏位但没带 offset，按明显偏位处理，避免算成合格。
        position_correct = False
        defects.append(DEFECT_SHIFTED)
        shift_severity = "obvious"

    return _Assessment(
        installed=installed,
        identity_correct=identity_correct,
        orientation_correct=orientation_correct,
        position_correct=position_correct,
        has_direction=has_direction,
        defects=defects,
        shift_severity=shift_severity,
    )


def _item_status(assessment: _Assessment) -> str:
    """把逐件判定折算成报告里的最终状态。"""

    if assessment.pending_review:
        return "needs_review"
    if assessment.installed is False:
        return "missing"
    if assessment.identity_correct is False:
        return "wrong"
    if assessment.orientation_correct is False:
        return "reversed"
    if assessment.position_correct is False:
        return "shifted"
    return "pass"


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
    # 级联：装反的元件不再参与位置维度（方向已错，偏移无意义）。
    counted = (
        assessment.installed is not False
        and assessment.identity_correct is not False
        and assessment.orientation_correct is not False
    )
    return counted, assessment.position_correct


def _overall_status(evaluable: list[dict[str, Any]], not_evaluable: bool) -> str:
    if not_evaluable:
        return DIMENSION_STATUS_NOT_EVALUABLE
    if evaluable:
        return DIMENSION_STATUS_APPLICABLE
    return DIMENSION_STATUS_NOT_APPLICABLE
