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
    }


def test_all_pass_scores_hundred() -> None:
    items = [_item("a"), _item("b", "芯片")]

    result = score_evaluation(items)

    assert result["status"] == DIMENSION_STATUS_APPLICABLE
    assert result["score"] == 100.0
    assert result["passed"] is True
    assert result["review_required"] is False
    assert result["defects"] == []
    for dimension in result["dimensions"].values():
        assert dimension["score"] == 100.0


def test_missing_component_only_counts_in_completeness() -> None:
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
    assert result["score"] == round((50.0 + 100.0 + 100.0) / 3, 2)


def test_wrong_component_only_counts_in_correctness() -> None:
    items = [
        _item("a"),
        _item(
            "b",
            "芯片",
            status=STATUS_CHANGED,
            score=0.2,
            detail_ratio=0.8,
        ),
    ]

    result = score_evaluation(items)

    dimensions = result["dimensions"]
    assert dimensions["completeness"]["score"] == 100.0
    assert dimensions["correctness"]["numerator"] == 1
    assert dimensions["correctness"]["denominator"] == 2
    # 错装暂不参与方向与位置：芯片有方向，但错装件不进方向分母。
    assert dimensions["orientation"]["denominator"] == 0
    assert dimensions["position"]["denominator"] == 1
    assert result["defects"][0]["types"] == [DEFECT_WRONG]


def test_reversed_component_loses_orientation_but_keeps_position() -> None:
    items = [
        _item("a", "LED灯"),
        _item(
            "b",
            "LED灯",
            # 0° 不像标准、位置也有偏移；180° 明显更像 → 装反 + 偏位。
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
    assert dimensions["position"]["numerator"] == 1
    assert dimensions["position"]["denominator"] == 2
    assert result["defects"] == [
        {
            "annotation_id": "b",
            "reference_designator": None,
            "component_name": "LED灯",
            "types": [DEFECT_REVERSED, DEFECT_SHIFTED],
        }
    ]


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

    # 无方向元件 0°/180° 取高分：镜像后像就当合格，不判装反。
    assert result["defects"] == []
    assert result["dimensions"]["completeness"]["score"] == 100.0
    assert result["dimensions"]["correctness"]["score"] == 100.0
    assert (
        result["dimensions"]["orientation"]["status"]
        == DIMENSION_STATUS_NOT_APPLICABLE
    )


def test_shifted_component_only_loses_position() -> None:
    items = [_item("a"), _item("b", status=STATUS_SHIFTED, offset_px=30.0)]

    result = score_evaluation(items)

    dimensions = result["dimensions"]
    assert dimensions["completeness"]["score"] == 100.0
    assert dimensions["correctness"]["score"] == 100.0
    assert dimensions["position"]["score"] == 50.0
    assert result["defects"][0]["types"] == [DEFECT_SHIFTED]
    # 贴片电阻无方向，方向维度不适用，总分按其余三维平均。
    assert result["score"] == round((100.0 + 100.0 + 50.0) / 3, 2)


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

    assert result["status"] == DIMENSION_STATUS_NOT_EVALUABLE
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
    assert result["score"] == 100.0


def test_score_below_threshold_is_not_passed() -> None:
    items = [
        _item("a"),
        _item("b", status=STATUS_CHANGED, score=0.1, detail_ratio=0.05),
        _item("c", status=STATUS_CHANGED, score=0.1, detail_ratio=0.05),
    ]

    result = score_evaluation(items)

    # 完整性 33.33，其余三维 100 → 总分 83.33，仍高于 60。
    assert result["score"] == round((100.0 / 3 + 100.0 + 100.0) / 3, 2)
    assert result["passed"] is True

    strict = score_evaluation(items, ScoringOptions(pass_threshold=90.0))
    assert strict["passed"] is False


def test_empty_items_is_not_applicable() -> None:
    result = score_evaluation([])

    assert result["status"] == DIMENSION_STATUS_NOT_APPLICABLE
    assert result["score"] is None
    assert result["passed"] is None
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

    # 贴片电阻无方向，方向维度不适用：位置 2/3 → 其余三维平均。
    assert result["dimensions"]["position"]["score"] == 66.67
    assert result["score"] == round((100.0 + 100.0 + 66.67) / 3, 2)
    assert len(str(result["score"]).split(".")[1]) <= 2
