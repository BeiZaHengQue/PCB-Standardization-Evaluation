from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from backend.tests.helpers import make_pcb_canvas, make_repetitive_pcb_canvas
from backend.vision.stitcher import (
    StitchOptions,
    _MAX_WEAK_PAIR_WARNINGS,
    _chain_residuals,
    _cycle_conflict_votes,
    _GraphEdge,
    _maximum_spanning_tree,
    _PreparedFrame,
    _transforms_from_tree,
    _triangle_cycles,
    _triangle_residuals,
    _verify_pair_matches,
    _weak_pair_warnings,
    stitch_frames,
)


def crop(
    canvas: np.ndarray, x: int, y: int, width: int = 500, height: int = 400, gain: float = 1.0
) -> np.ndarray:
    tile = canvas[y : y + height, x : x + width].copy()
    rng = np.random.default_rng(x * 31 + y * 17 + 3)
    noise = rng.normal(0, 1.2, tile.shape)
    return np.clip(tile.astype(np.float32) * gain + noise, 0, 255).astype(np.uint8)


def make_serpentine_tiles(canvas: np.ndarray, *, gain: float = 1.0) -> list[np.ndarray]:
    # 0→1 横向，1→3 纵向，3→2 横向；顺序符合相邻帧必须重叠的约束。
    return [
        crop(canvas, 0, 0, gain=gain),
        crop(canvas, 400, 0, gain=gain),
        crop(canvas, 400, 300, gain=gain),
        crop(canvas, 0, 300, gain=gain),
    ]


def test_stitches_four_overlapping_tiles_in_capture_order() -> None:
    canvas = make_pcb_canvas()
    tiles = make_serpentine_tiles(canvas)

    result = stitch_frames(tiles)

    assert result.quality.passed is True
    assert result.quality.failure_code is None
    assert result.quality.score is None
    assert result.image is not None
    assert result.image.dtype == np.uint8
    assert result.image.shape[1] >= 850
    assert result.image.shape[0] >= 650
    assert result.quality.coverage_ratio is not None
    assert result.quality.coverage_ratio > 0.5
    assert len(result.quality.pairs) == 3
    assert all(pair.ok for pair in result.quality.pairs)
    assert all(pair.inliers >= 30 for pair in result.quality.pairs)
    assert all(pair.reprojection_error <= 4.0 for pair in result.quality.pairs)
    assert result.diagnostic_image is not None


def test_six_jpeg_tiles_stitch_with_accumulated_homographies() -> None:
    canvas = make_pcb_canvas(width=1300, height=700)
    positions = [
        (0, 0),
        (400, 0),
        (800, 0),
        (800, 300),
        (400, 300),
        (0, 300),
    ]
    tiles = []
    for x, y in positions:
        tile = crop(canvas, x, y)
        ok, encoded = cv2.imencode(
            ".jpg", tile, [int(cv2.IMWRITE_JPEG_QUALITY), 95]
        )
        assert ok
        tiles.append(cv2.imdecode(encoded, cv2.IMREAD_COLOR))

    result = stitch_frames(tiles)

    assert result.quality.passed is True
    assert result.image is not None
    assert result.image.shape[1] >= 1250
    assert result.image.shape[0] >= 650
    assert len(result.quality.pairs) == 5
    assert all(pair.ok for pair in result.quality.pairs)
    assert result.quality.coverage_ratio is not None
    assert result.quality.coverage_ratio > 0.5


def test_nine_jpeg_tiles_cover_three_by_three_pcb() -> None:
    canvas = make_pcb_canvas(width=1300, height=1000)
    positions = [
        (0, 0),
        (400, 0),
        (800, 0),
        (800, 300),
        (400, 300),
        (0, 300),
        (0, 600),
        (400, 600),
        (800, 600),
    ]
    tiles = []
    for x, y in positions:
        tile = crop(canvas, x, y)
        ok, encoded = cv2.imencode(
            ".jpg", tile, [int(cv2.IMWRITE_JPEG_QUALITY), 90]
        )
        assert ok
        tiles.append(cv2.imdecode(encoded, cv2.IMREAD_COLOR))

    result = stitch_frames(tiles)

    assert result.quality.passed is True
    assert result.image is not None
    assert result.image.shape[1] >= 1250
    assert result.image.shape[0] >= 950
    assert len(result.quality.pairs) == 8
    assert all(pair.ok for pair in result.quality.pairs)
    assert result.quality.coverage_ratio is not None
    assert result.quality.coverage_ratio > 0.6


def test_repetitive_low_texture_board_still_stitches() -> None:
    # 重复焊盘让 Lowe ratio 过滤后只剩少量稳定匹配，内点数可能低于 30；
    # 只要几何、重叠和纹理相关性成立，就应接受而不是直接判失败。
    canvas = make_repetitive_pcb_canvas()
    tiles = [crop(canvas, 0, 0), crop(canvas, 400, 0), crop(canvas, 400, 300)]

    result = stitch_frames(tiles)

    assert result.quality.passed is True
    assert result.image is not None
    assert len(result.quality.pairs) == 2
    assert all(pair.ok for pair in result.quality.pairs)
    assert all(pair.overlap_correlation > 0.5 for pair in result.quality.pairs)


def test_repetitive_boards_from_different_scenes_are_rejected() -> None:
    first = crop(make_repetitive_pcb_canvas(seed=3), 0, 0)
    second = crop(make_repetitive_pcb_canvas(seed=99), 400, 0)

    result = stitch_frames([first, second])

    assert result.quality.passed is False
    assert result.image is None


def test_overlap_keeps_one_frame_instead_of_averaging_misaligned_content() -> None:
    # 重叠区里两帧内容一致但亮度不同；加权平均会得到中间亮度（重影/发灰），
    # 正确做法是每个像素只保留离自身画面边界最远的那一帧。
    canvas = make_pcb_canvas()
    first = canvas[0:400, 0:500].copy()
    second = np.clip(
        canvas[0:400, 300:800].astype(np.float32) * 1.25, 0, 255
    ).astype(np.uint8)

    # 关掉光度补偿与接缝网格，单独验证“硬选不平均结构”这条渲染契约；
    # 补偿会主动改变亮度，属于另一条契约，见 test_stitch_render.py。
    result = stitch_frames(
        [first, second],
        options=StitchOptions(photometric_render=False, correct_seams=False),
    )

    assert result.quality.passed is True
    image = result.image
    assert image is not None
    # second 相对 first 右移 300 像素，重叠区为 x∈[300, 500)。
    # 接缝左侧应完全是 first 的像素，右侧应完全是 second（含 1.25 增益）的像素。
    left = image[200, 340].astype(np.int16)
    right = image[200, 460].astype(np.int16)
    assert np.abs(left - first[200, 340].astype(np.int16)).max() <= 2
    assert np.abs(right - second[200, 160].astype(np.int16)).max() <= 3


def make_two_row_tiles(canvas: np.ndarray) -> list[np.ndarray]:
    # 3 列 × 2 行蛇形：上排向右、下排回到左侧。
    positions = [(0, 0), (300, 0), (600, 0), (600, 250), (300, 250), (0, 250)]
    return [crop(canvas, x, y) for x, y in positions]


def test_frame_pair_graph_links_rows_through_strong_extra_edges() -> None:
    # 顺序链只能靠唯一的排间相邻帧传递误差；帧对图应补充纵向非相邻帧对，
    # 并让权重更大的连接进入生成树。
    tiles = make_two_row_tiles(make_pcb_canvas(width=1300, height=800))

    result = stitch_frames(tiles)

    assert result.quality.passed is True
    assert len(result.quality.pairs) == 5
    graph = result.quality.pair_graph
    assert graph is not None
    extra_ok = [
        edge for edge in graph["edges"] if not edge["adjacent"] and edge["ok"]
    ]
    assert extra_ok
    assert len(graph["tree_edges"]) == 5
    assert any(abs(a - b) > 1 for a, b in graph["tree_edges"])
    assert not any(
        warning["code"] == "chain_drift" for warning in result.quality.warnings
    )
    assert result.quality.chain_residuals


def test_chain_drift_warning_when_loop_residual_exceeds_limit() -> None:
    tiles = make_two_row_tiles(make_pcb_canvas(width=1300, height=800))

    result = stitch_frames(tiles, options=StitchOptions(max_loop_residual=0.0))

    assert result.quality.passed is True
    drifts = [
        warning
        for warning in result.quality.warnings
        if warning["code"] == "chain_drift"
    ]
    assert drifts
    assert any(
        residual["residual_px"] > 0
        for residual in result.quality.chain_residuals or []
    )


def test_pair_graph_is_serializable_in_quality_payload() -> None:
    result = stitch_frames(make_two_row_tiles(make_pcb_canvas(width=1300, height=800)))

    payload = result.quality.to_dict(include_internal=True)

    assert payload["pair_graph"]["tree_edges"]
    graph_edges = payload["pair_graph"]["edges"]
    assert {
        "a",
        "b",
        "adjacent",
        "ok",
        "inliers",
        "weight",
        "tree",
        "mutual_ratio",
        "ambiguity_ratio",
        "cycle_residual_px",
        "cycle_count",
        "conflict_votes",
    } <= set(graph_edges[0])
    assert payload["chain_residuals"] is not None
    # 成功与失败的帧对共用同一套字段，便于直接当表格阅读。
    assert len({tuple(sorted(edge)) for edge in graph_edges}) == 1
    json.dumps(payload)


def make_translation_edge(a: int, b: int, dx: float, dy: float, weight: int) -> _GraphEdge:
    return _GraphEdge(
        a=a,
        b=b,
        homography=np.array(
            [[1.0, 0.0, dx], [0.0, 1.0, dy], [0.0, 0.0, 1.0]], dtype=np.float64
        ),
        matches=weight * 10,
        inliers=weight,
        inlier_ratio=1.0,
        overlap_ratio=0.5,
        adjacent=abs(a - b) == 1,
    )


def make_prepared_frame(width: int = 60, height: int = 40) -> _PreparedFrame:
    return _PreparedFrame(
        bgr=np.zeros((height, width, 3), dtype=np.uint8),
        feature_gray=np.zeros((height, width), dtype=np.uint8),
        scale_x=1.0,
        scale_y=1.0,
    )


def test_max_spanning_tree_prefers_strong_long_edge_over_weak_loop() -> None:
    edges = [
        make_translation_edge(0, 1, 100, 0, 10),
        make_translation_edge(1, 2, 100, 0, 10),
        make_translation_edge(2, 3, 100, 0, 10),
        make_translation_edge(0, 3, 300, 0, 40),
    ]

    tree = _maximum_spanning_tree(edges, 4)

    pairs = {(edge.a, edge.b) for edge in tree}
    # 强连接 0-3 进入生成树，环上最弱的 2-3 被剔除。
    assert pairs == {(0, 1), (1, 2), (0, 3)}


def test_transforms_from_tree_composes_b_to_a_homographies() -> None:
    tree = [
        make_translation_edge(0, 1, 100, 0, 10),
        make_translation_edge(1, 2, 0, 50, 10),
    ]

    transforms = _transforms_from_tree(tree, 3)

    assert transforms is not None
    assert np.allclose(transforms[0], np.eye(3))
    assert np.allclose(transforms[1][:2, 2], [100, 0])
    assert np.allclose(transforms[2][:2, 2], [100, 50])


def test_transforms_from_tree_returns_none_when_graph_is_disconnected() -> None:
    tree = [make_translation_edge(0, 1, 100, 0, 10)]

    assert _transforms_from_tree(tree, 3) is None


def test_chain_residuals_measure_corner_displacement_of_nontree_edges() -> None:
    edge = make_translation_edge(0, 1, 0, 0, 10)
    transforms = [np.eye(3), np.array([[1.0, 0.0, 10.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])]

    residuals = _chain_residuals(
        [edge], transforms, [make_prepared_frame(), make_prepared_frame()], set()
    )

    assert len(residuals) == 1
    assert residuals[0]["a"] == 0
    assert residuals[0]["b"] == 1
    assert residuals[0]["residual_px"] == pytest.approx(10.0)
    # 树边不参与闭环残差。
    assert _chain_residuals(
        [edge],
        [np.eye(3), np.eye(3)],
        [make_prepared_frame(), make_prepared_frame()],
        {(0, 1)},
    ) == []


def test_triangle_residuals_detect_inconsistent_loop_closure() -> None:
    prepared = [make_prepared_frame() for _ in range(3)]

    consistent = [
        make_translation_edge(0, 1, 5, 0, 10),
        make_translation_edge(1, 2, 5, 0, 10),
        make_translation_edge(0, 2, 10, 0, 10),
    ]
    stats = _triangle_residuals(consistent, prepared)
    # 三条边闭合一致时，任何路径都应得到同一变换。
    assert all(residual == pytest.approx(0.0) for residual, _ in stats.values())
    assert {pair: count for pair, (_, count) in stats.items()} == {
        (0, 1): 1,
        (0, 2): 1,
        (1, 2): 1,
    }

    inconsistent = [
        make_translation_edge(0, 1, 5, 0, 10),
        make_translation_edge(1, 2, 5, 0, 10),
        make_translation_edge(0, 2, 20, 0, 10),
    ]
    stats = _triangle_residuals(inconsistent, prepared)
    # 直接边多平移 10px，三角形环把偏差记到三条边上。
    assert all(residual == pytest.approx(10.0) for residual, _ in stats.values())


def test_verify_pair_matches_reports_mutual_ratio_for_unique_features() -> None:
    descriptors = np.array(
        [[0, 0, 1], [0, 1, 0], [1, 0, 0], [1, 1, 1]], dtype=np.float32
    )
    matches = [cv2.DMatch(index, index, 0.0) for index in range(4)]

    mutual, ambiguous = _verify_pair_matches(
        descriptors, descriptors, matches, np.ones(4, dtype=bool), [2.0] * 4
    )

    assert mutual == pytest.approx(1.0)
    assert ambiguous == pytest.approx(0.0)


def test_verify_pair_matches_flags_ambiguous_repetitive_features() -> None:
    # 两个完全相同的描述子会让反向匹配无法区分；第二候选与最佳同分时算歧义。
    descriptors = np.array(
        [[0, 0, 0], [0, 0, 0], [1, 1, 1]], dtype=np.float32
    )
    matches = [cv2.DMatch(index, index, 0.0) for index in range(3)]

    mutual, ambiguous = _verify_pair_matches(
        descriptors,
        descriptors,
        matches,
        np.ones(3, dtype=bool),
        [0.0, 0.0, 2.0],
    )

    assert mutual == pytest.approx(2 / 3)
    assert ambiguous == pytest.approx(2 / 3)


def test_cycle_conflict_votes_flag_weak_edge_in_inconsistent_triangle() -> None:
    prepared = [make_prepared_frame() for _ in range(3)]
    edges = [
        make_translation_edge(0, 1, 5, 0, 100),
        make_translation_edge(1, 2, 5, 0, 100),
        make_translation_edge(0, 2, 20, 0, 3),
    ]

    votes = _cycle_conflict_votes(
        _triangle_cycles(edges, prepared), edges, StitchOptions()
    )

    # 只有弱连接 0-2 的置信度低于最强边的 30%，环冲突应只记在它头上。
    assert votes == {(0, 2): 1}


def test_cycle_conflict_votes_ignore_consistent_triangle() -> None:
    prepared = [make_prepared_frame() for _ in range(3)]
    edges = [
        make_translation_edge(0, 1, 5, 0, 100),
        make_translation_edge(1, 2, 5, 0, 100),
        make_translation_edge(0, 2, 10, 0, 3),
    ]

    votes = _cycle_conflict_votes(
        _triangle_cycles(edges, prepared), edges, StitchOptions()
    )

    assert votes == {}


def test_cycle_conflict_penalty_reroutes_spanning_tree() -> None:
    edges = [
        make_translation_edge(0, 1, 100, 0, 100),
        make_translation_edge(1, 2, 100, 0, 100),
        make_translation_edge(2, 3, 100, 0, 100),
        make_translation_edge(0, 3, 300, 0, 150),
    ]

    baseline = {(edge.a, edge.b) for edge in _maximum_spanning_tree(edges, 4)}
    penalized = {
        (edge.a, edge.b)
        for edge in _maximum_spanning_tree(edges, 4, {(0, 3): 0.1})
    }

    # 默认选强边 0-3；降权后改走相邻链，但图仍然连通。
    assert baseline == {(0, 1), (1, 2), (0, 3)}
    assert penalized == {(0, 1), (1, 2), (2, 3)}


def test_edge_conflict_gating_is_disabled_by_default() -> None:
    assert StitchOptions().gate_conflicting_edges is False


def test_pair_graph_records_edge_verification_metrics() -> None:
    result = stitch_frames(make_two_row_tiles(make_pcb_canvas(width=1300, height=800)))

    graph_edges = result.quality.pair_graph["edges"]
    ok_edges = [edge for edge in graph_edges if edge["ok"]]
    assert ok_edges
    for edge in ok_edges:
        assert 0.0 <= edge["mutual_ratio"] <= 1.0
        assert 0.0 <= edge["ambiguity_ratio"] <= 1.0
        assert edge["cycle_count"] >= 0
    # 至少有一条边参与三角形环（相邻链 + 额外边）。
    assert any(edge["cycle_count"] > 0 for edge in ok_edges)


def test_insufficient_images_fails_with_stable_code() -> None:
    result = stitch_frames([make_serpentine_tiles(make_pcb_canvas())[0]])

    assert result.quality.passed is False
    assert result.quality.failure_code == "stitching_insufficient_images"
    assert result.quality.failure_reason == "insufficient_images"
    assert result.image is None


def test_blurred_frames_are_rejected_before_matching() -> None:
    blank = np.full((400, 500, 3), 120, dtype=np.uint8)

    result = stitch_frames([blank, blank.copy()])

    assert result.quality.passed is False
    assert result.quality.failure_code == "stitching_failed"
    assert result.quality.failure_reason == "blur"
    assert result.diagnostic_image is not None


def test_unrelated_frames_fail_instead_of_producing_fake_mosaic() -> None:
    first = crop(make_pcb_canvas(seed=7), 0, 0, width=350, height=280)
    second = crop(make_pcb_canvas(seed=99), 550, 420, width=350, height=280)

    result = stitch_frames([first, second])

    assert result.quality.passed is False
    assert result.quality.failure_code == "stitching_failed"
    assert result.quality.failure_reason in {
        "feature_insufficient",
        "homography_failed",
        "geometry_inconsistent",
        "overlap_insufficient",
    }
    assert result.image is None


def test_low_overlap_is_reported() -> None:
    canvas = make_pcb_canvas()
    first = crop(canvas, 0, 0, width=240, height=180)
    second = crop(canvas, 660, 520, width=240, height=180)

    result = stitch_frames([first, second])

    assert result.quality.passed is False
    assert result.quality.failure_reason in {
        "overlap_insufficient",
        "feature_insufficient",
        "geometry_inconsistent",
    }


def test_overlap_brightness_difference_is_rejected() -> None:
    canvas = make_pcb_canvas()
    tiles = make_serpentine_tiles(canvas)
    darker = np.clip(tiles[1].astype(np.float32) * 0.65, 0, 255).astype(np.uint8)

    result = stitch_frames([tiles[0], darker], options=StitchOptions(max_exposure_delta=10.0))

    assert result.quality.passed is False
    assert result.quality.failure_reason == "exposure_mismatch"


def test_identical_capture_is_stitched_with_duplicate_warning() -> None:
    tile = make_serpentine_tiles(make_pcb_canvas())[0]

    result = stitch_frames([tile, tile.copy()])

    assert result.quality.passed is True
    assert any(
        warning["code"] == "duplicate_capture" for warning in result.quality.warnings
    )


def test_output_is_downscaled_when_pixel_limit_is_exceeded() -> None:
    tiles = make_serpentine_tiles(make_pcb_canvas())

    result = stitch_frames(
        tiles,
        options=StitchOptions(max_output_pixels=120_000, max_output_dimension=10_000),
    )

    assert result.quality.passed is True
    assert result.image is not None
    assert result.image.shape[0] * result.image.shape[1] <= 130_000
    assert any(
        warning["code"] == "downscaled_output" for warning in result.quality.warnings
    )


def test_quality_diagnostics_are_serializable() -> None:
    result = stitch_frames(make_serpentine_tiles(make_pcb_canvas()))

    payload = result.quality.to_dict(include_internal=True)

    assert payload["passed"] is True
    assert payload["pairs"][0]["inliers"] > 0
    assert payload["frames"][0]["width"] == 500
    assert payload["frames"][0]["height"] == 400


def test_parallel_matching_is_deterministic_and_matches_sequential_result() -> None:
    # 线程池并行不能改变结果：每个帧对固定 RANSAC 种子，调度顺序无关。
    tiles = make_two_row_tiles(make_pcb_canvas(width=1300, height=800))

    sequential = stitch_frames(tiles, options=StitchOptions(match_workers=1))
    parallel = stitch_frames(tiles, options=StitchOptions(match_workers=4))

    assert sequential.quality.passed is True
    assert parallel.quality.passed is True
    assert sequential.quality.to_dict(include_internal=True) == parallel.quality.to_dict(
        include_internal=True
    )
    assert np.array_equal(sequential.image, parallel.image)


def test_weak_tree_edges_are_reported() -> None:
    tiles = make_two_row_tiles(make_pcb_canvas(width=1300, height=800))

    result = stitch_frames(tiles, options=StitchOptions(weak_pair_inliers=10**6))

    weak = [w for w in result.quality.warnings if w["code"] == "weak_pair"]
    assert weak
    assert any("接缝" in w["message"] for w in weak)


def test_weak_pair_warning_can_be_disabled() -> None:
    tiles = make_two_row_tiles(make_pcb_canvas(width=1300, height=800))

    result = stitch_frames(tiles, options=StitchOptions(weak_pair_inliers=0))

    assert all(w["code"] != "weak_pair" for w in result.quality.warnings)


def test_weak_pair_warnings_are_capped_for_long_sessions() -> None:
    tree = [make_translation_edge(i, i + 1, 100, 0, 5) for i in range(8)]

    warnings = _weak_pair_warnings(tree, tree, 40)

    assert len(warnings) == _MAX_WEAK_PAIR_WARNINGS + 1
    assert "另有 3 对弱连接" in warnings[-1]["message"]


def test_weak_adjacent_edge_is_reported_even_when_tree_avoids_it() -> None:
    strong = [
        make_translation_edge(0, 1, 100, 0, 80),
        make_translation_edge(0, 2, 100, 0, 80),
    ]
    weak_adjacent = make_translation_edge(1, 2, 100, 0, 10)
    tree = strong

    warnings = _weak_pair_warnings([*strong, weak_adjacent], tree, 40)

    assert [warning["code"] for warning in warnings] == ["weak_pair"]
    assert "第 1 张与第 2 张" in warnings[0]["message"]


def test_non_bgr_input_is_normalized() -> None:
    canvas = make_pcb_canvas()
    tiles = make_serpentine_tiles(canvas)
    gray_tiles = [cv2.cvtColor(tile, cv2.COLOR_BGR2GRAY) for tile in tiles]

    result = stitch_frames(gray_tiles)

    assert result.quality.passed is True
    assert result.image is not None
    assert result.image.shape[2] == 3
