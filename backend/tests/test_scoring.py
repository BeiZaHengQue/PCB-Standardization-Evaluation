from __future__ import annotations

from backend.vision.region_evaluator import (
    STATUS_CHANGED,
    STATUS_PASS,
    STATUS_SHIFTED,
    STATUS_UNKNOWN,
)
from backend.vision.scoring import (
    DEFECT_MISSING,
    DEFECT_REVERSED,
    DEFECT_SHIFTED,
    DEFECT_WRONG,
    DIMENSION_STATUS_APPLICABLE,
    DIMENSION_STATUS_NOT_APPLICABLE,
    DIMENSION_STATUS_NOT_EVALUABLE,
    ScoringOptions,
    score_evaluation,
)


def _item(
    annotation_id: str,
    component_name: str = "贴片电阻",
    *,
    status: str = STATUS_PASS,
    score: float | None = 0.9,
    flipped_score: float | None = 0.3,
    detail_ratio: float | None = 1.0,
    offset_px: float | None = 1.0,
    designator: str | None = None,
    polarity_mismatch: bool | None = None,
    wrong_as: str | None = None,
    wrong_score: float | None = None,
    wrong_gap: float | None = None,
    center_delta: float | None = None,
    center_luma_delta: float | None = None,
) -> dict:
    return {
        "annotation_id": annotation_id,
        "reference_designator": designator,
        "component_name": component_name,
        "status": status,
        "score": score,
        "flipped_score": flipped_score,
        "detail_ratio": detail_ratio,
        "offset_px": offset_px,
        "polarity_mismatch": polarity_mismatch,
        "wrong_as": wrong_as,
        "wrong_score": wrong_score,
        "wrong_gap": wrong_gap,
        "center_delta": center_delta,
        "center_luma_delta": center_luma_delta,
    }


def test_all_pass_is_capped_at_98() -> None:
    items = [_item("a"), _item("b", "芯片")]

    result = score_evaluation(items)

    assert result["status"] == DIMENSION_STATUS_APPLICABLE
    # 无扣分时 100 分，按领导要求封顶 98。
    assert result["score"] == 98.0
    assert result["total_deduction"] == 0.0
    assert result["deductions"] == []
    assert result["component_count"] == 2
    assert result["component_points"] == 50.0
    assert result["passed"] is True
    assert result["review_required"] is False
    for dimension in result["dimensions"].values():
        assert dimension["score"] == 100.0


def test_high_score_with_abnormal_luma_needs_review() -> None:
    # 分数已过阈值（R12/LED12 实测 0.72~0.74），但中心亮度大变时转人工。
    options = ScoringOptions(
        luma_limits={
            "贴片电阻": (-40.0, 40.0),
            "贴片发光二极管": (None, 10.0),
        }
    )
    items = [
        _item("a", "贴片电阻", score=0.74, center_luma_delta=-44.0),
        _item("b", "贴片电阻", score=0.9, center_luma_delta=-20.0),
        _item("c", "贴片发光二极管", score=0.72, center_luma_delta=19.5),
        _item("d", "贴片发光二极管", score=0.8, center_luma_delta=-12.0),
        # 不在 luma_limits 里的类别不受影响。
        _item("e", "拨动开关", score=0.87, center_luma_delta=30.0),
    ]

    result = score_evaluation(items, options)

    assert result["item_status"] == [
        "needs_review",
        "pass",
        "needs_review",
        "pass",
        "pass",
    ]
    assert result["pending_review"] == 2
    assert result["score"] is None


def test_missing_component_deducts_full_share() -> None:
    items = [
        _item("a"),
        _item(
            "b",
            status=STATUS_CHANGED,
            score=0.1,
            detail_ratio=0.05,
        ),
    ]

    result = score_evaluation(items)

    dimensions = result["dimensions"]
    assert dimensions["completeness"]["numerator"] == 1
    assert dimensions["completeness"]["denominator"] == 2
    # 漏装不进正确性/方向/位置的分母。
    assert dimensions["correctness"]["denominator"] == 1
    assert dimensions["orientation"]["denominator"] == 0
    assert dimensions["position"]["denominator"] == 1
    assert result["defects"] == [
        {
            "annotation_id": "b",
            "reference_designator": None,
            "component_name": "贴片电阻",
            "types": [DEFECT_MISSING],
        }
    ]
    # 2 件每件 50 分，漏装扣满一份 → 50 分。
    assert result["deductions"] == [
        {
            "annotation_id": "b",
            "reference_designator": None,
            "component_name": "贴片电阻",
            "type": DEFECT_MISSING,
            "severity": "full",
            "factor": 1.0,
            "points": 50.0,
        }
    ]
    assert result["score"] == 50.0
    assert result["passed"] is False


def test_wrong_component_deducts_full_share() -> None:
    items = [
        _item("a"),
        _item(
            "b",
            "芯片",
            status=STATUS_CHANGED,
            score=0.2,
            detail_ratio=0.8,
            # 候选识别确认错装成贴片电阻（对方阈值 0.63，分差够）。
            wrong_as="贴片电阻",
            wrong_score=0.9,
            wrong_gap=0.2,
        ),
    ]

    result = score_evaluation(items)

    dimensions = result["dimensions"]
    assert dimensions["completeness"]["score"] == 100.0
    assert dimensions["correctness"]["numerator"] == 1
    assert dimensions["correctness"]["denominator"] == 2
    # 错装不看方向：芯片有方向，但错装件不进方向分母。
    assert dimensions["orientation"]["denominator"] == 0
    assert dimensions["position"]["denominator"] == 1
    assert result["defects"][0]["types"] == [DEFECT_WRONG]
    assert result["score"] == 50.0


def test_unclear_component_goes_to_pending_review() -> None:
    """不像标准件、没有错装/漏装证据时转人工，总分挂起。"""

    items = [
        _item("a"),
        _item("b", status=STATUS_CHANGED, score=0.2, detail_ratio=0.8),
    ]

    result = score_evaluation(items)

    assert result["status"] == "pending_review"
    assert result["score"] is None
    assert result["pending_review"] == 1
    assert result["review_required"] is True
    assert result["defects"] == []


def test_reversed_component_deducts_eighty_percent_and_skips_position() -> None:
    items = [
        _item("a", "LED灯"),
        _item(
            "b",
            "LED灯",
            # 0° 不像标准；180° 明显更像 → 装反。偏移不再参与判定。
            score=0.2,
            flipped_score=0.95,
            offset_px=30.0,
        ),
    ]

    result = score_evaluation(items)

    dimensions = result["dimensions"]
    assert dimensions["completeness"]["score"] == 100.0
    assert dimensions["correctness"]["score"] == 100.0
    assert dimensions["orientation"]["numerator"] == 1
    assert dimensions["orientation"]["denominator"] == 2
    # 级联：装反件不进位置维度，位置只剩 a 一件且合格。
    assert dimensions["position"]["numerator"] == 1
    assert dimensions["position"]["denominator"] == 1
    assert result["defects"] == [
        {
            "annotation_id": "b",
            "reference_designator": None,
            "component_name": "LED灯",
            "types": [DEFECT_REVERSED],
        }
    ]
    # 装反扣 0.8 份：100 − 0.8×50 = 60。
    assert result["score"] == 60.0
    assert result["passed"] is True


def test_directional_component_reversed_even_if_zero_degree_passes() -> None:
    # 2026-12-03 修正：装反后 0° 仍可能及格（结构对称/纹理相似），
    # 只要 180° 分数显著更高就判装反（模拟：芯片 0°0.73 / 180°0.97）。
    items = [_item("a", "LED灯", score=0.80, flipped_score=0.95)]

    result = score_evaluation(items)

    assert result["defects"] == [
        {
            "annotation_id": "a",
            "reference_designator": None,
            "component_name": "LED灯",
            "types": [DEFECT_REVERSED],
        }
    ]
    assert result["dimensions"]["orientation"]["score"] == 0.0
    assert result["score"] == 20.0


def test_non_directional_component_allows_mirror_match() -> None:
    items = [
        _item(
            "a",
            "色环电阻",
            status=STATUS_CHANGED,
            score=0.2,
            flipped_score=0.9,
        )
    ]

    result = score_evaluation(items)

    # 无方向元件 0°/180° 取高分：镜像后像就当合格，不判装反、不扣分。
    assert result["defects"] == []
    assert result["dimensions"]["completeness"]["score"] == 100.0
    assert result["dimensions"]["correctness"]["score"] == 100.0
    assert (
        result["dimensions"]["orientation"]["status"]
        == DIMENSION_STATUS_NOT_APPLICABLE
    )
    assert result["score"] == 98.0


def test_shifted_component_obvious_severity() -> None:
    items = [_item("a"), _item("b"), _item("c", status=STATUS_SHIFTED, offset_px=30.0)]

    result = score_evaluation(items)

    dimensions = result["dimensions"]
    assert dimensions["position"]["score"] == 66.67
    assert result["defects"][0]["types"] == [DEFECT_SHIFTED]
    # 3 件每件 33.333 分，明显偏移扣 0.5 份 → 100 − 16.67 = 83.33。
    assert result["deductions"] == [
        {
            "annotation_id": "c",
            "reference_designator": None,
            "component_name": "贴片电阻",
            "type": DEFECT_SHIFTED,
            "severity": "obvious",
            "factor": 0.5,
            "points": 16.67,
        }
    ]
    assert result["score"] == 83.33


def test_shifted_component_slight_severity_keeps_dimension_pass() -> None:
    items = [_item("a"), _item("b"), _item("c", offset_px=10.0)]

    result = score_evaluation(items)

    # 10px 在四维位置合格线（15px）内，但扣分制从 8px 起算轻微偏移。
    assert result["dimensions"]["position"]["score"] == 100.0
    assert result["defects"] == []
    assert result["deductions"] == [
        {
            "annotation_id": "c",
            "reference_designator": None,
            "component_name": "贴片电阻",
            "type": DEFECT_SHIFTED,
            "severity": "slight",
            "factor": 0.3,
            "points": 10.0,
        }
    ]
    assert result["score"] == 90.0


def test_unknown_component_blocks_final_score() -> None:
    items = [
        _item("a"),
        _item(
            "b",
            status=STATUS_UNKNOWN,
            score=None,
            flipped_score=None,
            detail_ratio=None,
            offset_px=None,
        ),
    ]

    result = score_evaluation(items)

    # 2026-11-30 起「看不清」的件也进人工审核队列，总分挂起。
    assert result["status"] == "pending_review"
    assert result["pending_review"] == 1
    assert result["score"] is None
    assert result["passed"] is None
    assert result["review_required"] is True
    # 不可评估的件仍进完整性分母，不能当作合格。
    assert result["dimensions"]["completeness"]["status"] == (
        DIMENSION_STATUS_NOT_EVALUABLE
    )
    assert result["dimensions"]["completeness"]["numerator"] == 1
    assert result["dimensions"]["completeness"]["denominator"] == 2


def test_no_directional_components_drops_orientation_dimension() -> None:
    items = [_item("a"), _item("b")]

    result = score_evaluation(items)

    assert (
        result["dimensions"]["orientation"]["status"]
        == DIMENSION_STATUS_NOT_APPLICABLE
    )
    assert result["score"] == 98.0


def test_score_below_threshold_is_not_passed() -> None:
    items = [
        _item("a"),
        _item("b", status=STATUS_CHANGED, score=0.1, detail_ratio=0.05),
        _item("c", status=STATUS_CHANGED, score=0.1, detail_ratio=0.05),
    ]

    result = score_evaluation(items)

    # 3 件每件 33.33 分，两件漏装扣 66.67 → 33.33，低于 60。
    assert result["score"] == 33.33
    assert result["passed"] is False

    strict = score_evaluation(items, ScoringOptions(pass_threshold=90.0))
    assert strict["passed"] is False


def test_empty_items_is_not_applicable() -> None:
    result = score_evaluation([])

    assert result["status"] == DIMENSION_STATUS_NOT_APPLICABLE
    assert result["score"] is None
    assert result["passed"] is None
    assert result["component_count"] == 0
    assert result["dimensions"]["completeness"]["status"] == (
        DIMENSION_STATUS_NOT_APPLICABLE
    )


def test_two_decimal_rounding() -> None:
    items = [
        _item("a"),
        _item("b"),
        _item("c", status=STATUS_SHIFTED, offset_px=30.0),
    ]

    result = score_evaluation(items)

    assert result["dimensions"]["position"]["score"] == 66.67
    assert result["score"] == 83.33
    assert len(str(result["score"]).split(".")[1]) <= 2


def test_polarity_mismatch_marks_component_reversed() -> None:
    items = [
        _item("a", "电容"),
        _item(
            "b",
            "电容",
            score=0.9,
            flipped_score=0.9,
            polarity_mismatch=True,
        ),
    ]

    result = score_evaluation(items)

    # 镜像分不高于 0° 分，常规 flip 判据不触发；白条纹极角判出装反。
    assert result["defects"] == [
        {
            "annotation_id": "b",
            "reference_designator": None,
            "component_name": "电容",
            "types": [DEFECT_REVERSED],
        }
    ]
    assert result["score"] == 60.0
    assert result["deductions"][0]["type"] == DEFECT_REVERSED


def test_poster_example_matches_manual_deduction() -> None:
    """海报样张：51 个元件、13 处缺陷，人工按扣分制算出 84.90。"""

    items = [_item(f"pass-{index:02d}") for index in range(38)]
    items += [
        _item("missing-1", status=STATUS_CHANGED, score=0.1, detail_ratio=0.05),
        _item("missing-2", status=STATUS_CHANGED, score=0.1, detail_ratio=0.05),
        _item(
            "wrong-1",
            status=STATUS_CHANGED,
            score=0.2,
            detail_ratio=0.8,
            wrong_as="贴片电阻",
            wrong_score=0.9,
            wrong_gap=0.2,
        ),
        _item(
            "reversed-1",
            "LED灯",
            status=STATUS_CHANGED,
            score=0.2,
            flipped_score=0.95,
        ),
    ]
    items += [_item(f"obvious-{index}", offset_px=30.0) for index in range(6)]
    items += [_item(f"slight-{index}", offset_px=10.0) for index in range(3)]

    result = score_evaluation(items)

    assert len(items) == 51
    # 2 漏装 + 1 错装 + 1 装反×0.8 + 6 明显×0.5 + 3 轻微×0.3 = 7.7 份。
    # 7.7 × 100/51 = 15.098 → 100 − 15.098 = 84.90。
    assert result["total_deduction"] == 15.1
    assert result["score"] == 84.9
    assert len(result["deductions"]) == 13
