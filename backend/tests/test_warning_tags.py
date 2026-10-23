from __future__ import annotations

from backend.services.report_service import aggregate_report_warnings
from backend.services.warning_tags import with_stage


def test_adds_stage_without_mutating_input() -> None:
    warnings = [{"code": "low_coverage", "message": "覆盖不足"}]

    tagged = with_stage(warnings, "stitching")

    assert tagged == [
        {"code": "low_coverage", "message": "覆盖不足", "stage": "stitching"}
    ]
    assert warnings == [{"code": "low_coverage", "message": "覆盖不足"}]


def test_keeps_more_specific_existing_stage() -> None:
    warnings = [{"code": "board_touches_edge", "stage": "reference_board"}]

    tagged = with_stage(warnings, "preparation")

    assert tagged[0]["stage"] == "reference_board"


def test_report_warnings_merge_stitching_and_detection_stages() -> None:
    stitching = {"warnings": [{"code": "low_coverage"}]}
    detection = [{"code": "board_touches_edge", "stage": "moving_board"}]

    warnings = aggregate_report_warnings(stitching, detection)

    assert [warning["code"] for warning in warnings] == [
        "low_coverage",
        "board_touches_edge",
    ]
    assert [warning["stage"] for warning in warnings] == [
        "stitching",
        "moving_board",
    ]


def test_report_warnings_without_stitching_or_detection() -> None:
    assert aggregate_report_warnings(None, None) == []
