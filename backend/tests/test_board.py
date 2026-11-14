from __future__ import annotations

import cv2
import numpy as np
import pytest

from backend.tests.helpers import (
    make_background_band_scene,
    make_board_scene,
    make_dark_component_board_scene,
    make_glare_board_scene,
    make_irregular_board_scene,
    make_isolator_board_scene,
    make_occluded_board_scene,
    make_perspective_board_scene,
    make_round_board_scene,
)
from backend.vision.board import (
    CODE_AREA_INVALID,
    CODE_INVALID_IMAGE,
    CODE_NOT_FOUND,
    BoardOptions,
    _background_mask,
    _background_wall,
    _distance_blocks,
    _edge_ring,
    _protrusion_mask,
    _quad_axis_aligned,
    _select_background_wall,
    _tighten_rectified,
    _wall_blocks,
    extract_board,
)


def test_zero_edge_contrast_cap_does_not_divide_by_zero() -> None:
    """库级调用把封顶设成 0 时不能抛 ZeroDivisionError。"""

    scene, _ = make_board_scene()

    result = extract_board(scene, BoardOptions(edge_contrast_cap=0.0))

    assert result.quality.passed in (True, False)


def test_distance_blocks_match_full_image() -> None:
    """分块距离必须与整图 norm 一致，块边界不能漏算。"""

    rng = np.random.default_rng(3)
    lab = rng.integers(0, 256, size=(301, 257, 3), dtype=np.uint8)
    background = np.array([40.0, 20.0, 130.0], dtype=np.float32)

    full = np.linalg.norm(
        lab.astype(np.float32) - background[None, None, :], axis=2
    )
    blocked = _distance_blocks(lab, background)

    assert np.allclose(blocked, full, atol=1e-5)


def test_wall_blocks_match_full_image() -> None:
    """分块相邻差必须与整图一致，块交界处要看得到上一行/列。"""

    rng = np.random.default_rng(5)
    image = rng.integers(0, 256, size=(300, 260, 3), dtype=np.uint8)
    options = BoardOptions()
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32)

    diff_h = np.linalg.norm(lab[:, 1:] - lab[:, :-1], axis=2)
    diff_v = np.linalg.norm(lab[1:] - lab[:-1], axis=2)
    wall = np.zeros(image.shape[:2], dtype=bool)
    wall[:, 1:] |= diff_h > options.background_wall_distance
    wall[1:] |= diff_v > options.background_wall_distance
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    wall |= (
        cv2.Canny(gray, options.background_edge_low, options.background_edge_high)
        > 0
    )
    size = options.background_wall_dilate * 2 + 1
    expected = (
        cv2.dilate(wall.astype(np.uint8), np.ones((size, size), np.uint8)) > 0
    )

    blocked = _wall_blocks(
        cv2.cvtColor(image, cv2.COLOR_BGR2LAB), image, options
    )

    assert np.array_equal(blocked, expected)


def mask_iou(actual: np.ndarray, expected: np.ndarray) -> float:
    actual_mask = actual > 0
    expected_mask = expected > 0
    union = np.logical_or(actual_mask, expected_mask).sum()
    if union == 0:
        return 0.0
    return float(np.logical_and(actual_mask, expected_mask).sum() / union)


def warning_codes(result) -> set[str]:
    return {warning["code"] for warning in result.quality.warnings}


def test_extracts_upright_board_and_returns_rectified_image() -> None:
    scene, truth = make_board_scene()

    result = extract_board(scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.image is not None
    assert result.mask is not None and result.mask.shape == scene.shape[:2]
    assert result.quad is not None and result.quad.shape == (4, 2)
    assert result.bbox is not None
    assert result.homography is not None
    assert abs(result.quality.angle) <= 1.5
    assert result.quality.area_ratio == pytest.approx(
        (720 * 520) / (1100 * 900), abs=0.03
    )
    assert mask_iou(result.mask, truth) > 0.95
    assert result.image.shape[1] == pytest.approx(720, abs=12)
    assert result.image.shape[0] == pytest.approx(520, abs=12)


def test_rectifies_rotated_board() -> None:
    """合成真值：已知旋转 12°，矫正后角度与板面尺寸都要回到真值。"""

    scene, truth = make_board_scene(angle=12.0)

    result = extract_board(scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.image is not None
    assert result.mask is not None
    assert result.quality.angle is not None
    # 实测误差 <0.1°；留 0.5° 余量，仍远严于“落在 8–16°”的旧门槛。
    assert abs(abs(result.quality.angle) - 12.0) <= 0.5
    assert mask_iou(result.mask, truth) > 0.98

    short_side, long_side = sorted(result.image.shape[:2])
    assert short_side == pytest.approx(520, rel=0.01)
    assert long_side == pytest.approx(720, rel=0.01)
    assert result.image.mean() > 40.0


def test_rectifies_perspective_board() -> None:
    scene, truth = make_perspective_board_scene()

    result = extract_board(scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.image is not None
    assert result.mask is not None
    assert mask_iou(result.mask, truth) > 0.90
    aspect_ratio = result.image.shape[1] / result.image.shape[0]
    assert 1.2 <= aspect_ratio <= 1.7
    assert result.image.mean() > 40.0


def test_preserves_irregular_board_silhouette() -> None:
    scene, truth = make_irregular_board_scene()

    result = extract_board(scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.contour is not None
    assert result.mask is not None
    assert result.image is not None
    assert len(result.contour) >= 6
    assert mask_iou(result.mask, truth) > 0.95

    height, width = result.image.shape[:2]
    background = np.asarray(BoardOptions().background_color, dtype=np.uint8)
    # 缺口在右下角，矫正图里应保持背景色而不是被补成矩形。
    assert np.array_equal(result.image[height - 4, width - 4], background)
    assert not np.array_equal(result.image[4, 4], background)
    assert not np.array_equal(result.image[4, width - 5], background)
    assert not np.array_equal(result.image[height - 4, 4], background)


def test_preserves_irregular_silhouette_when_rotated() -> None:
    scene, truth = make_irregular_board_scene(angle=8.0)

    result = extract_board(scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.contour is not None
    assert result.mask is not None
    assert len(result.contour) >= 6
    assert mask_iou(result.mask, truth) > 0.92


def test_analysis_downscale_still_outputs_full_resolution() -> None:
    scene, _ = make_board_scene(
        board_width=1800,
        board_height=1300,
        canvas_width=2400,
        canvas_height=1800,
    )

    result = extract_board(scene, BoardOptions(max_working_dimension=600))

    assert result.quality.passed is True, result.quality.failure_message
    assert result.image is not None
    short_side, long_side = sorted(result.image.shape[:2])
    assert short_side == pytest.approx(1300, rel=0.06)
    assert long_side == pytest.approx(1800, rel=0.06)


def test_output_is_capped_by_max_dimension() -> None:
    scene, _ = make_board_scene(
        board_width=1800,
        board_height=1300,
        canvas_width=2400,
        canvas_height=1800,
    )

    result = extract_board(scene, BoardOptions(max_output_dimension=600))

    assert result.quality.passed is True, result.quality.failure_message
    assert result.image is not None
    assert max(result.image.shape[:2]) <= 600
    assert "board_output_downscaled" in warning_codes(result)


def test_blank_background_reports_not_found() -> None:
    scene = np.full((600, 800, 3), (20, 20, 20), dtype=np.uint8)

    result = extract_board(scene)

    assert result.quality.passed is False
    assert result.quality.failure_code == CODE_NOT_FOUND
    assert result.image is None
    assert result.mask is None
    assert result.quad is None


def test_too_small_board_reports_area_invalid() -> None:
    scene, _ = make_board_scene(
        board_width=80,
        board_height=60,
        canvas_width=1000,
        canvas_height=800,
    )

    result = extract_board(scene)

    assert result.quality.passed is False
    assert result.quality.failure_code == CODE_AREA_INVALID
    assert result.quality.area_ratio is not None
    assert result.quality.area_ratio < 0.02
    assert result.image is None


def test_board_touching_edge_emits_warning() -> None:
    scene, _ = make_board_scene(offset=(-188, 0))

    result = extract_board(scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.quality.touches_edge is True
    assert "board_touches_edge" in warning_codes(result)


def test_low_contrast_emits_warning() -> None:
    scene, _ = make_board_scene()

    result = extract_board(scene, BoardOptions(min_contrast=300.0))

    assert result.quality.passed is True, result.quality.failure_message
    assert result.quality.contrast is not None
    assert result.quality.contrast < 300.0
    assert "board_low_contrast" in warning_codes(result)


def test_strong_glare_is_not_treated_as_background() -> None:
    """强反光把局部饱和度冲低，联合 value 通道仍应保住完整板面。"""

    scene, truth = make_glare_board_scene()

    result = extract_board(scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.mask is not None
    assert mask_iou(result.mask, truth) > 0.98
    assert "board_irregular_shape" not in warning_codes(result)
    assert result.image is not None
    assert result.image.mean() > 40.0


def test_occluded_board_extracts_visible_silhouette() -> None:
    """非矩形遮挡物盖住板角时，只提取可见板面，不把遮挡补成矩形。"""

    scene, truth = make_occluded_board_scene()

    result = extract_board(scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.mask is not None
    assert mask_iou(result.mask, truth) > 0.98
    # 遮挡造成的缺口会降低实心度，但板面主体仍应被完整提取。
    assert result.quality.solidity is not None
    assert result.quality.solidity < 0.95
    assert result.quality.area_ratio is not None
    assert result.quality.area_ratio < 0.34


def test_round_board_keeps_smooth_arc() -> None:
    """圆形板的轮廓不能简化成折线：弦外侧的板面会被压黑，看起来就是切边。

    修复前按周长 0.003 取容差（约 24px），圆边被切成 18 段折线，掩码沿弦
    填充，IoU 降到 0.9888；修复后掩码用未简化轮廓，IoU >0.99。
    """

    scene, truth = make_round_board_scene()

    result = extract_board(scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.mask is not None
    assert result.contour is not None
    assert mask_iou(result.mask, truth) > 0.99

    truth_contour = cv2.findContours(
        truth, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE
    )[0][0]
    (center_x, center_y), radius = cv2.minEnclosingCircle(truth_contour)
    distances = np.linalg.norm(
        result.contour - np.array([center_x, center_y], dtype=np.float32), axis=1
    )
    # 实测最大偏差 2.15px（离散化 + 圆弧斜接），24px 简化时为 5px 以上。
    assert float(np.abs(distances - radius).max()) <= 3.0
    assert len(result.contour) >= 24


def test_dark_component_touching_board_edge_is_kept() -> None:
    """板角压着低饱和深色元件时，元件不能被当成背景压黑丢掉。

    饱和度分割把深灰元件判成背景，外轮廓在元件处内凹。修复前直接按该轮廓
    压黑，矫正图有 8.8% 是纯黑，蜂鸣器整块消失；修复后用四边形外的背景色
    比对把元件补回来。
    """

    scene, _ = make_dark_component_board_scene()

    result = extract_board(scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.image is not None
    # 规则矩形板贴合画面里的四边形，补回元件后矫正图应当几乎没有黑区。
    visible = float((result.image.sum(axis=2) > 10).mean())
    assert visible > 0.99
    # 同时确认选中的是整块板，而不是板上那个对比强烈的小元件。
    short_side, long_side = sorted(result.image.shape[:2])
    assert short_side == pytest.approx(520, rel=0.03)
    assert long_side == pytest.approx(720, rel=0.03)


def test_corner_isolators_are_kept() -> None:
    """板角压着与背景同色的隔离柱时，四个角不能被压黑。

    隔离柱和背景颜色一致，按背景色比对补不回来，外轮廓在四角各内凹一段
    圆弧。修复前四个角共 0.74% 是纯黑；补缺口后应当几乎没有黑区。
    """

    scene, _ = make_isolator_board_scene()

    result = extract_board(scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.image is not None
    assert float((result.image.sum(axis=2) <= 10).mean()) < 0.001
    short_side, long_side = sorted(result.image.shape[:2])
    assert short_side == pytest.approx(520, rel=0.03)
    assert long_side == pytest.approx(720, rel=0.03)


def test_round_board_corners_stay_background() -> None:
    """圆形板四角的背景不能当成缺口填回，否则圆板被填成方形。

    圆度判据（0.82）就是为了这个：圆形板实测圆度 0.886，四角缺口占四边形
    面积约 21%，若按面积填充会全部变成板面。
    """

    scene, _ = make_round_board_scene()

    result = extract_board(scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.image is not None
    # 四角应保持背景色，而不是被填成板面。
    background = np.all(result.image >= 250, axis=2)
    assert float(background.mean()) > 0.15


def test_background_band_is_not_merged_into_board() -> None:
    """板贴着画布顶边、上方有饱和度相近的背景带时，背景带不能并进板轮廓。

    修复前饱和度候选把背景带一起选中（轮廓顶到 y=0），板面掩码多出一块
    无意义背景；亮度候选能分开两者，靠实心度评分胜出。
    """

    band_height = 56
    scene, truth = make_background_band_scene(band_height=band_height)

    result = extract_board(scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.mask is not None
    assert result.contour is not None
    assert mask_iou(result.mask, truth) > 0.99
    assert float(result.contour[:, 1].min()) >= band_height - 2
    assert "board_irregular_shape" not in warning_codes(result)


def test_accepts_grayscale_scene_and_returns_bgr() -> None:
    scene, _ = make_board_scene()
    gray = cv2.cvtColor(scene, cv2.COLOR_BGR2GRAY)

    result = extract_board(gray)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.image is not None
    assert result.image.ndim == 3
    assert result.image.shape[2] == 3


@pytest.mark.parametrize(
    "bad_image",
    [
        None,
        np.zeros((0, 0, 3), dtype=np.uint8),
        np.zeros((120, 160, 3), dtype=np.float32),
        np.zeros((120, 160, 2), dtype=np.uint8),
    ],
)
def test_rejects_invalid_image(bad_image: np.ndarray | None) -> None:
    result = extract_board(bad_image)

    assert result.quality.passed is False
    assert result.quality.failure_code == CODE_INVALID_IMAGE
    assert result.image is None
    assert result.mask is None
    assert result.quad is None


def test_geometry_outputs_are_consistent() -> None:
    scene, _ = make_board_scene(angle=5.0)

    result = extract_board(scene)

    assert result.quality.passed is True, result.quality.failure_message
    assert result.quad is not None
    assert result.mask is not None
    assert result.bbox is not None
    assert result.homography is not None
    assert result.image is not None

    height, width = scene.shape[:2]
    assert np.all(result.quad[:, 0] >= 0)
    assert np.all(result.quad[:, 0] <= width - 1)
    assert np.all(result.quad[:, 1] >= 0)
    assert np.all(result.quad[:, 1] <= height - 1)

    x, y, box_width, box_height = result.bbox
    assert 0 <= x < width
    assert 0 <= y < height
    assert 0 < box_width <= width - x
    assert 0 < box_height <= height - y
    for point_x, point_y in result.quad:
        assert x - 1 <= point_x <= x + box_width + 1
        assert y - 1 <= point_y <= y + box_height + 1

    center_x, center_y = result.quad.mean(axis=0)
    assert result.mask[int(round(center_y)), int(round(center_x))] == 255

    output_height, output_width = result.image.shape[:2]
    projected = cv2.perspectiveTransform(
        result.quad.reshape(-1, 1, 2), result.homography
    ).reshape(-1, 2)
    expected = np.float32(
        [
            [0, 0],
            [output_width - 1, 0],
            [output_width - 1, output_height - 1],
            [0, output_height - 1],
        ]
    )
    assert np.allclose(projected, expected, atol=1.0)


def _rect_mask(
    height: int, width: int, x0: int, y0: int, x1: int, y1: int
) -> np.ndarray:
    mask = np.zeros((height, width), dtype=np.uint8)
    mask[y0:y1, x0:x1] = 255
    return mask


def test_tighten_rectified_crops_to_board_rectangle() -> None:
    """矩形板紧裁到板面外接矩形，并把左上角平移到原点。"""

    mask = _rect_mask(600, 800, 40, 40, 760, 560)

    tightened = _tighten_rectified(mask, np.eye(3), BoardOptions())

    assert tightened is not None
    transform, width, height = tightened
    assert (width, height) == (720, 520)
    corner = transform @ np.array([40.0, 40.0, 1.0])
    assert corner[0] == pytest.approx(0.0, abs=1.0)
    assert corner[1] == pytest.approx(0.0, abs=1.0)


def test_tighten_rectified_skips_when_disabled() -> None:
    mask = _rect_mask(600, 800, 40, 40, 760, 560)

    options = BoardOptions(tight_crop=False)

    assert _tighten_rectified(mask, np.eye(3), options) is None


def test_tighten_rectified_straightens_tilted_board() -> None:
    """四边形检测成轴对齐外接框时，板面在矫正图里仍是斜的，紧裁要回正。

    12° 斜板若不回正，外接尺寸约 821×677；回正后应贴回 720×520。
    """

    mask = np.zeros((900, 900), dtype=np.uint8)
    corners = cv2.boxPoints(((450.0, 450.0), (720.0, 520.0), 12.0))
    cv2.fillPoly(mask, [corners.astype(np.int32)], 255)

    tightened = _tighten_rectified(mask, np.eye(3), BoardOptions())

    assert tightened is not None
    _, width, height = tightened
    short_side, long_side = sorted((width, height))
    assert short_side == pytest.approx(520, abs=25)
    assert long_side == pytest.approx(720, abs=25)


def test_tighten_rectified_keeps_tilt_when_quad_already_rotated() -> None:
    """四边形自带旋转时矫正后板边已轴对齐，mask 边缘的拟合倾角不可信。

    同样的 12° 斜板，禁止回正后应保持外接框尺寸（约 821×677），
    而不是被"回正"到 720×520。
    """

    mask = np.zeros((900, 900), dtype=np.uint8)
    corners = cv2.boxPoints(((450.0, 450.0), (720.0, 520.0), 12.0))
    cv2.fillPoly(mask, [corners.astype(np.int32)], 255)

    tightened = _tighten_rectified(mask, np.eye(3), BoardOptions(), allow_tilt=False)

    assert tightened is not None
    _, width, height = tightened
    # 回正后应贴着 720×520；不回正时外接框明显更宽（实测约 786×660）。
    assert max(width, height) > 760
    assert min(width, height) > 540


def test_quad_axis_aligned_detects_rotation() -> None:
    aligned = np.array([[10.0, 10.0], [90.0, 10.0], [90.0, 50.0], [10.0, 50.0]])
    assert _quad_axis_aligned(aligned, 1.0)

    rotated = cv2.boxPoints(((50.0, 30.0), (80.0, 40.0), 12.0)).astype(np.float32)
    assert not _quad_axis_aligned(rotated, 1.0)
    assert _quad_axis_aligned(rotated, -1.0)


def test_tighten_rectified_skips_round_board() -> None:
    """圆板拟合不出矩形四边，紧裁返回 None，由调用方按原轮廓填白。"""

    mask = np.zeros((700, 700), dtype=np.uint8)
    cv2.circle(mask, (350, 350), 280, 255, -1)

    assert _tighten_rectified(mask, np.eye(3), BoardOptions()) is None


def _protrusion_fixture() -> tuple[np.ndarray, np.ndarray]:
    """400×400 画布：板面矩形 50..349，外加三类拟合矩形外的块。"""

    mask = np.zeros((400, 400), dtype=np.uint8)
    mask[50:350, 50:350] = 255
    mask[150:170, 30:50] = 255  # 贴左边的端子，20×20
    mask[200:205, 351:356] = 255  # 贴着拟合边的小碎点，5×5
    mask[370:374, 300:380] = 255  # 底边外细长条，远离拟合边
    mask[20:26, 370:376] = 255  # 右上角远处的背景碎点
    fitted = np.zeros((400, 400), dtype=bool)
    fitted[50:350, 50:350] = True
    return mask > 127, fitted


def test_protrusion_mask_keeps_terminal_touching_board_edge() -> None:
    binary, fitted = _protrusion_fixture()

    keep = _protrusion_mask(binary, fitted, BoardOptions())

    assert keep[160, 40]


def test_protrusion_mask_drops_specks_by_area_gap_and_overshoot() -> None:
    """面积过小、离拟合矩形太远、越出太多的碎点都不参与外扩。"""

    binary, fitted = _protrusion_fixture()

    keep = _protrusion_mask(binary, fitted, BoardOptions())

    assert not keep[202, 353]  # 紧跟拟合边但面积 25px
    assert not keep[372, 340]  # 底边外细长条，外伸超过 20px
    assert not keep[23, 373]  # 右上角远处碎点


def test_protrusion_mask_filters_can_be_disabled() -> None:
    """把三重过滤放空，退化成原来的「面积不超过上限就保留」。"""

    binary, fitted = _protrusion_fixture()
    options = BoardOptions(
        tight_crop_protrusion_min_area=0,
        tight_crop_protrusion_max_gap=1e9,
        tight_crop_protrusion_max_overshoot=10**9,
    )

    keep = _protrusion_mask(binary, fitted, options)

    assert keep[202, 353]
    assert keep[372, 340]
    assert keep[23, 373]


def test_select_background_wall_smooths_only_noise_filled_walls() -> None:
    """桌面细噪声把墙打满时改用平滑墙；有真实结构的墙保持原样。"""

    rng = np.random.default_rng(11)
    base = np.full((400, 400, 3), 190, dtype=np.float64)
    base += rng.normal(0.0, 8.0, base.shape[:2])[..., None]
    noisy = np.clip(base, 0, 255).astype(np.uint8)
    noisy[150:250, 150:250] = (40, 120, 50)
    ok, buffer = cv2.imencode(".jpg", noisy, [cv2.IMWRITE_JPEG_QUALITY, 70])
    assert ok
    noisy = cv2.imdecode(buffer, cv2.IMREAD_COLOR)

    clean = np.full((400, 400, 3), 190, dtype=np.uint8)
    clean[150:250, 150:250] = (40, 120, 50)

    options = BoardOptions()
    ring = _edge_ring(noisy.shape[:2], options.background_edge_ring_ratio)
    raw_noisy = _background_wall(noisy, options)
    selected_noisy = _select_background_wall(noisy, options)
    assert float(raw_noisy[ring].mean()) > options.background_noise_wall_ratio
    assert float(selected_noisy[ring].mean()) < options.background_noise_smooth_ratio

    raw_clean = _background_wall(clean, options)
    selected_clean = _select_background_wall(clean, options)
    assert np.array_equal(selected_clean, raw_clean)


def test_background_band_presses_shadow_off_board_edge() -> None:
    """guard 触发时，轮廓边界带里色近桌面的板边阴影判背景，板面保留。

    阴影与桌面、阴影与板面之间都有明确边缘，生长被墙挡住；轮廓把桌面包
    进来保证 guard 触发，边界带内按颜色直接压掉阴影。
    """

    image = np.full((300, 300, 3), 190, dtype=np.uint8)
    image[100:200, 88:200] = (150, 158, 150)  # 板边 12px 阴影
    image[100:200, 100:200] = (40, 120, 50)  # 板面

    contour = np.zeros((300, 300), dtype=np.uint8)
    contour[80:220, 80:220] = 255  # 轮廓把板边一圈桌面也算进来
    distance = np.full((300, 300), 5.0, dtype=np.float32)
    distance[100:200, 88:200] = 30.0
    distance[100:200, 100:200] = 90.0

    background = _background_mask(
        image, contour, distance, 20.0, BoardOptions()
    )

    assert background[150, 92]  # 阴影判背景
    assert not background[150, 150]  # 板面保留
