from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from backend.vision.image_ops import to_bgr

logger = logging.getLogger(__name__)

FailureCode = str

CODE_INVALID_IMAGE = "board_invalid_image"
CODE_NOT_FOUND = "board_not_found"
CODE_AREA_INVALID = "board_area_invalid"
CODE_PERSPECTIVE_INVALID = "board_perspective_invalid"


@dataclass(frozen=True, slots=True)
class BoardOptions:
    """PCB 板提取参数。

    分割在缩放到 ``max_working_dimension`` 的副本上完成，四边形和真实轮廓都换算
    回原图坐标后再对原图做透视矫正，因此输出保留原始细节。默认值面向
    720p/1080p 的拼接图。``approx_epsilon_ratio`` 只控制透视矫正四边形，
    ``contour_epsilon_ratio`` 控制真实外轮廓的简化程度；``contour_max_deviation_px``
    是简化后的最大弦高（原图像素），圆弧边不会因为按周长取容差而被切成折线。

    ``edge_contrast_*`` 控制候选评分里的“边界证据”项：四条边两侧色差的最小值
    超过 ``edge_contrast_cap`` 即视为贴边，只按 ``edge_contrast_weight`` 加满分，
    避免板上的高对比小元件靠这一项逆袭。``background_*`` 控制矫正后把四边形内
    “与背景不同色”的区域补回来，用来救回被分割误判成背景的板内深色元件。
    ``gap_fill_*`` 控制再进一步把颜色补不回的小块缺口（隔离柱、白色按键帽）
    按面积补回来；轮廓圆度高于 ``gap_fill_max_circularity`` 时整体不填，
    避免圆形板四角被填成方形。``background_wall_distance`` 是从画面边缘生长
    背景时的 Lab 相邻像素差阈值：桌面阴影是缓慢渐变、可以长进去，板面、元件
    和与桌面同色的白色端子都有明确边缘、长不进去；``background_edge_low`` /
    ``background_edge_high`` / ``background_wall_dilate`` 是构成墙的 Canny
    阈值和膨胀半径。``background_guard_ratio`` 是生长结果的保护阈值：被标成
    背景的轮廓内像素超过轮廓面积这个比例时，认为板面与桌面同色、被一起长成了
    背景，退回“轮廓内只允许色近背景的像素生长”的保守判据。
    ``background_smooth_size`` 是算墙之前对图像做中值滤波的核大小：桌面细纹理
    会在墙里打出空洞，生长顺空洞漏进板边，形成一圈压不掉的背景带。
    ``background_band_px`` / ``background_band_factor`` / ``background_band_force``
    是轮廓边界带的处理：板边阴影与板面同色系但更接近桌面，边界带（到轮廓
    距离不超过 ``background_band_px``）内只有距离超过 ``threshold`` 的
    ``background_band_factor`` 倍才受保护，低于 ``background_band_force`` 倍的
    直接判背景。``gap_fill_small_ratio`` 以下的缺口即使长成了背景也整块补回
    （板角隔离柱）。``quad_overshoot_warn_ratio`` 是矫正四边形面积超出板面凸包的
    告警阈值：超过说明四角可能带进背景。

    ``tight_crop`` 控制矫正后是否裁到板面外接矩形：透视四边形是外接的，直接
    输出会在板边外留一圈背景。先在矫正坐标系里逐行/逐列取板面边界、鲁棒拟合
    四条直线，再按拟合矩形紧裁，并把矩形外扩到囊括接线端子、板角隔离柱这类
    凸出块，并按拟合四边的倾角把板面旋转到轴对齐。矩形内原样保留、不作任何
    压色，所以隔离柱和端子不会被当成背景吃掉。``tight_crop_min_tilt`` 是触发
    回正的最小倾角（度），更小的倾斜忽略，省掉一次插值。
    ``tight_crop_min_cover`` 是拟合矩形对原板面的覆盖率下限，低于它说明板不是
    矩形（圆板、异形板），跳过紧裁以免切掉板面。``tight_crop_outlier_ratio`` 是
    单个凸出块占矫正画布的面积上限，超过按背景处理。
    ``tight_crop_protrusion_min_area`` 是凸出块的最小面积：板边外背景带的碎点
    面积只有几十像素，全保留会把框一路撑到画布边缘。``tight_crop_protrusion_max_gap``
    要求凸出块与拟合矩形相距不超过该值（像素），``tight_crop_protrusion_max_overshoot``
    限制凸出块越过拟合边的最大距离，用来挡掉贴着矩形但一直延伸到背景里的
    细长噪声。``background_color`` 是跳过紧裁时板面以外像素的填充色。
    """

    max_working_dimension: int = 2000
    min_area_ratio: float = 0.02
    max_area_ratio: float = 0.98
    min_solidity: float = 0.85
    approx_epsilon_ratio: float = 0.02
    contour_epsilon_ratio: float = 0.003
    contour_max_deviation_px: float = 1.5
    quad_containment_tolerance_ratio: float = 0.001
    quad_overshoot_warn_ratio: float = 1.02
    border_margin_ratio: float = 0.005
    min_contrast: float = 20.0
    small_board_area_ratio: float = 0.10
    edge_contrast_band: int = 6
    edge_contrast_cap: float = 6.0
    edge_contrast_weight: float = 0.5
    background_ring_ratio: float = 0.02
    background_distance_factor: float = 3.0
    background_min_distance: float = 12.0
    background_wall_distance: float = 6.0
    background_edge_low: int = 40
    background_edge_high: int = 120
    background_wall_dilate: int = 2
    background_guard_ratio: float = 0.15
    background_smooth_size: int = 5
    background_edge_ring_ratio: float = 0.12
    background_noise_wall_ratio: float = 0.30
    background_noise_smooth_ratio: float = 0.05
    background_band_px: int = 30
    background_band_factor: float = 2.5
    background_band_force: float = 2.0
    background_color: tuple[int, int, int] = (255, 255, 255)
    gap_fill_max_ratio: float = 0.09
    gap_fill_small_ratio: float = 0.005
    gap_fill_max_circularity: float = 0.82
    tight_crop: bool = True
    tight_crop_min_cover: float = 0.95
    tight_crop_outlier_ratio: float = 0.01
    tight_crop_protrusion_min_area: int = 100
    tight_crop_protrusion_max_gap: float = 4.0
    tight_crop_protrusion_max_overshoot: int = 20
    tight_crop_min_tilt: float = 0.1
    tight_crop_quad_axis_tolerance: float = 1.0
    morph_kernel_ratio: float = 0.005
    min_side_pixels: int = 48
    max_output_dimension: int = 8000
    max_output_pixels: int = 24_000_000
    # 矫正图目标宽度（像素）；0 保持原图尺度。2026-12-01 起标准模板与
    # 待测板统一到同一宽度，避免拍摄距离不同导致评估前缩放、细节丢失。
    target_width: int = 0


@dataclass(slots=True)
class BoardQuality:
    passed: bool
    area_ratio: float | None
    solidity: float | None
    angle: float | None
    contrast: float | None
    segmentation_channel: str | None
    touches_edge: bool
    warnings: list[dict[str, str]]
    failure_code: FailureCode | None = None
    failure_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "area_ratio": self.area_ratio,
            "solidity": self.solidity,
            "angle": self.angle,
            "contrast": self.contrast,
            "segmentation_channel": self.segmentation_channel,
            "touches_edge": self.touches_edge,
            "warnings": self.warnings,
            "failure_code": self.failure_code,
            "failure_message": self.failure_message,
        }


@dataclass(slots=True)
class BoardResult:
    """板提取结果。

    成功时 ``image`` 是矫正后的板图。默认紧裁到板面外接矩形：矩形内原样保留
    （即使那里是板外背景，也不再压色），矩形外没有残留像素，所以隔离柱、接线
    端子不会被当成背景吃掉，输出边缘是笔直的矩形。板不是矩形（圆板、异形板）
    时跳过紧裁，改为保留真实轮廓、板面以外按 ``BoardOptions.background_color``
    填充（默认白）。板内贴近板边、被分割误判成背景的深色元件（蜂鸣器、黑色
    接插件）会按四边形外侧的背景色比对补回来，不会在矫正时被当作背景。
    ``mask``、``quad``、``contour``、``bbox`` 均使用原图坐标，原图保持不变，
    调用方可以把它作为事实源；``homography`` 映射到紧裁、回正后的 ``image``
    坐标。

    ``quad`` 只用于旋转/透视矫正，始终是四点；``contour`` 是板的真实外轮廓
    （可能多于四点），``mask`` 按该轮廓填充，不含 ``image`` 里补回的元件区域。
    失败时所有图像字段均为 ``None``。
    """

    image: np.ndarray | None
    mask: np.ndarray | None
    quad: np.ndarray | None
    contour: np.ndarray | None
    bbox: tuple[int, int, int, int] | None
    angle: float | None
    homography: np.ndarray | None
    quality: BoardQuality


@dataclass(slots=True)
class _BoardCandidate:
    quad: np.ndarray
    contour: np.ndarray
    area_ratio: float
    solidity: float
    contrast: float | None
    edge_contrast: float
    channel: str


def extract_board(
    image: np.ndarray | None,
    options: BoardOptions | None = None,
) -> BoardResult:
    """从带背景的图像中提取 PCB 板并做旋转/透视矫正。

    分割优先使用 HSV 饱和度（PCB 阻焊层通常比黑色/中性背景更有颜色），
    失败时回退到灰度；两种极性都会尝试，避免深色板面被 Otsu 判成背景。
    候选之间按轮廓完整性、面积和四边内外色差综合评分，只有四条边都落在真实
    边界上的候选才会胜出。
    """

    opts = options or BoardOptions()
    bgr = to_bgr(image)
    if bgr is None:
        return _failure(
            CODE_INVALID_IMAGE,
            "图像不可用：需要非空、uint8、通道数为 1/3/4 的图像。",
        )

    working, scale = _resize_for_analysis(bgr, opts.max_working_dimension)
    candidate = _segment_board(working, opts)
    if candidate is None:
        return _failure(
            CODE_NOT_FOUND,
            "未能在图像中找到完整的 PCB 板轮廓：板面可能占满画面、被裁切，"
            "或与背景差异不足。",
        )

    area_ratio = candidate.area_ratio
    if area_ratio < opts.min_area_ratio:
        return _failure(
            CODE_AREA_INVALID,
            f"检测到的板面只占图像 {area_ratio:.1%}，低于 "
            f"{opts.min_area_ratio:.0%}，请让 PCB 板占据更大画面。",
            area_ratio=area_ratio,
            solidity=candidate.solidity,
            contrast=candidate.contrast,
            segmentation=candidate.channel,
        )

    quad = _order_quad(candidate.quad / scale)
    if quad is None:
        return _failure(
            CODE_PERSPECTIVE_INVALID,
            "板面轮廓无法构成有效的四边形。",
            area_ratio=area_ratio,
            solidity=candidate.solidity,
            contrast=candidate.contrast,
            segmentation=candidate.channel,
        )

    height, width = bgr.shape[:2]
    quad = np.clip(quad, (0.0, 0.0), (width - 1.0, height - 1.0)).astype(np.float32)
    if not _quad_is_valid(quad):
        return _failure(
            CODE_PERSPECTIVE_INVALID,
            "板面轮廓在图像边界内退化，无法矫正。",
            area_ratio=area_ratio,
            solidity=candidate.solidity,
            contrast=candidate.contrast,
            segmentation=candidate.channel,
        )

    # 真实外轮廓用于 mask 和矫正图，四边形只负责确定矫正坐标系。
    # mask 用未简化的轮廓填充：圆弧边一旦被简化成折线，弦外侧的板面会被
    # 压黑，看起来就是切边。``contour`` 只保留轻度简化版本用于记录和绘制。
    outline = _scale_outline(candidate.contour, 1.0 / scale, (height, width))
    if outline is None:
        outline = quad
    contour = _simplify_outline(outline, opts)
    if contour is None:
        contour = quad

    output_size = _rectified_size(quad, opts)
    if output_size is None:
        return _failure(
            CODE_PERSPECTIVE_INVALID,
            "板面四边形的边长过小或输出尺寸异常。",
            area_ratio=area_ratio,
            solidity=candidate.solidity,
            contrast=candidate.contrast,
            segmentation=candidate.channel,
        )
    output_width, output_height, output_scale = output_size

    target = np.float32(
        [
            [0, 0],
            [output_width - 1, 0],
            [output_width - 1, output_height - 1],
            [0, output_height - 1],
        ]
    )
    homography = cv2.getPerspectiveTransform(quad, target)
    if homography is None or not np.all(np.isfinite(homography)):
        return _failure(
            CODE_PERSPECTIVE_INVALID,
            "无法计算板面矫正矩阵。",
            area_ratio=area_ratio,
            solidity=candidate.solidity,
            contrast=candidate.contrast,
            segmentation=candidate.channel,
        )

    mask = _polygon_mask((height, width), outline)
    content_mask = _content_mask(bgr, mask, quad, outline, opts)
    rectified_mask = cv2.warpPerspective(
        content_mask,
        homography,
        (output_width, output_height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    tightened = _tighten_rectified(
        rectified_mask,
        homography,
        opts,
        allow_tilt=_quad_axis_aligned(quad, opts.tight_crop_quad_axis_tolerance),
    )
    if tightened is not None:
        # 紧裁 + 回正后的画布就是板面外接矩形：矩形内原样保留，不再按真实轮廓
        # 压色，免得凸出板边的隔离柱、端子被掩码吃掉。回正会转到原矫正画布之外，
        # 所以把变换串进总 homography 再从原图采样，避免填出黑边。
        transform, output_width, output_height = tightened
        homography = transform @ homography.astype(np.float64)
    rectified = cv2.warpPerspective(
        bgr,
        homography,
        (output_width, output_height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0),
    )
    if tightened is None:
        # 圆板、异形板拟合不出矩形四边：保持原轮廓，板外按背景色填充。
        rectified = _apply_mask(rectified, rectified_mask, opts.background_color)
    bbox = _polygon_bbox(np.vstack([outline, quad]), width, height)
    angle = _quad_angle(quad)
    touches_edge = _touches_edge(contour, (height, width), opts.border_margin_ratio)
    quad_overshoot = _quad_overshoot(quad, outline)
    warnings = _collect_warnings(
        area_ratio=area_ratio,
        solidity=candidate.solidity,
        contrast=candidate.contrast,
        touches_edge=touches_edge,
        output_scale=output_scale,
        quad_overshoot=quad_overshoot,
        opts=opts,
    )

    logger.info(
        "板提取完成 area=%.3f solidity=%.3f angle=%.2f rectified=%sx%s channel=%s",
        area_ratio,
        candidate.solidity,
        angle,
        output_width,
        output_height,
        candidate.channel,
    )
    return BoardResult(
        image=rectified,
        mask=mask,
        quad=quad,
        contour=contour,
        bbox=bbox,
        angle=angle,
        homography=homography,
        quality=BoardQuality(
            passed=True,
            area_ratio=round(area_ratio, 4),
            solidity=round(candidate.solidity, 4),
            angle=angle,
            contrast=_round_optional(candidate.contrast, 2),
            segmentation_channel=candidate.channel,
            touches_edge=touches_edge,
            warnings=warnings,
        ),
    )


def _segment_board(image: np.ndarray, opts: BoardOptions) -> _BoardCandidate | None:
    """用多组 Otsu 掩码提取板面候选，选出最可信的一个。

    只看饱和度会把焊盘、丝印、磨损等低饱和区域判成背景；只看亮度又容易被
    浅色背景干扰。把两者取并集可以补回板内低饱和区域，避免真实轮廓出现
    大块缺口。并集同时也会放大误检：背景与板面的饱和度接近时（例如彩色桌面），
    并集会把紧贴板边的背景带一起算进前景。因此亮度掩码单独作为候选参与评分，
    由轮廓完整性决定取舍。
    """

    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32)
    saturation = cv2.GaussianBlur(hsv[:, :, 1], (5, 5), 0)
    value = cv2.GaussianBlur(hsv[:, :, 2], (5, 5), 0)
    gray = cv2.GaussianBlur(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), (5, 5), 0)

    saturation_binary = _otsu(saturation)
    value_binary = _otsu(value)
    masks = (
        ("saturation", saturation_binary, saturation),
        ("gray", _otsu(gray), gray),
        (
            "shape",
            cv2.bitwise_or(saturation_binary, value_binary),
            gray,
        ),
        ("value", value_binary, value),
    )

    best: _BoardCandidate | None = None
    best_score = -math.inf
    for channel_name, binary, contrast_channel in masks:
        candidates = _candidates_for_mask(
            binary, contrast_channel, lab, channel_name, opts
        )
        for candidate in candidates:
            # 前景覆盖接近整幅图说明没有可用的背景边界，不能当作板面。
            # 同时看四边形面积：轮廓会因为板上低饱和部件内凹而明显小于四边形，
            # 只按轮廓面积判断会让“整个画面被当成板”的候选漏网（实测一张
            # 浅灰桌面 + 小板的图，轮廓占比 0.9747 刚好低于 0.98 的门槛）。
            image_area = float(image.shape[0] * image.shape[1])
            quad_ratio = abs(float(cv2.contourArea(candidate.quad))) / image_area
            if (
                candidate.area_ratio > opts.max_area_ratio
                or quad_ratio > opts.max_area_ratio
            ):
                continue
            # 评分优先“轮廓完整”：实心度低说明轮廓被低饱和区域（丝印、焊盘、
            # 磨痕）切出了内凹，这类缺口会在矫正时被当成板外压黑。
            # contrast 来自不同通道（饱和度/灰度），尺度不可直接比较：饱和度
            # 天然比灰度差异大，旧公式因此会让内凹的 saturation 候选胜出。
            # 六张真实板图实测：实心度权重 2、contrast 权重 0.1 时，胜出的候选
            # 都是轮廓完整的那一个（shape 或 value），其它场景排序不变。
            #
            # edge_contrast 专门对付“轮廓完整但把背景一并吞下”的候选：它衡量
            # 四边形四条边两侧的色差，取最小值。吞了背景的那条边落在同一种
            # 颜色内部，几乎为 0，其余三条边再强也压不住这个信号。
            # 必须封顶后再计入：不封顶的话，板上一个高对比的小元件（蜂鸣器、
            # 黑色接插件）自己就能凑出一个边边对比强烈的四边形，靠这一项逆袭
            # 成候选。封顶之后，贴边的候选一律拿满分，只惩罚“有边落在同色
            # 区域里”的候选。
            # 封顶值必须为正；配置/调用方传 0 时按极小值处理，避免除零。
            contrast_cap = max(float(opts.edge_contrast_cap), 1e-9)
            score = (
                2.0 * candidate.solidity
                + candidate.area_ratio
                + 0.1 * min(candidate.contrast or 0.0, 255.0) / 255.0
                + opts.edge_contrast_weight
                * min(candidate.edge_contrast, contrast_cap)
                / contrast_cap
            )
            if score > best_score:
                best = candidate
                best_score = score
    return best


def _otsu(channel: np.ndarray) -> np.ndarray:
    _, binary = cv2.threshold(
        channel, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
    )
    return binary


def _candidates_for_mask(
    binary: np.ndarray,
    contrast_channel: np.ndarray,
    lab: np.ndarray,
    channel_name: str,
    opts: BoardOptions,
) -> list[_BoardCandidate]:
    """对二值掩码及其反相各取最大外轮廓，返回可能的前景候选。"""

    kernel = _morph_kernel(binary.shape, opts.morph_kernel_ratio)
    image_area = float(binary.shape[0] * binary.shape[1])

    candidates: list[_BoardCandidate] = []
    for mask in (binary, cv2.bitwise_not(binary)):
        cleaned = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
        cleaned = cv2.morphologyEx(cleaned, cv2.MORPH_OPEN, kernel)
        contours, _ = cv2.findContours(
            cleaned, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )
        if not contours:
            continue

        contour = max(contours, key=cv2.contourArea)
        area = abs(float(cv2.contourArea(contour)))
        if area <= 0:
            continue

        hull = cv2.convexHull(contour)
        hull_area = abs(float(cv2.contourArea(hull)))
        solidity = area / hull_area if hull_area > 0 else 0.0
        quad = _extract_quad(contour, opts)
        if quad is None:
            continue

        contour_mask = np.zeros_like(contrast_channel)
        cv2.drawContours(contour_mask, [contour], -1, 255, thickness=cv2.FILLED)
        candidates.append(
            _BoardCandidate(
                quad=quad,
                contour=contour,
                area_ratio=area / image_area,
                solidity=solidity,
                contrast=_mask_contrast(contrast_channel, contour_mask),
                edge_contrast=_edge_contrast(quad, lab, opts),
                channel=channel_name,
            )
        )
    return candidates


def _edge_contrast(
    quad: np.ndarray, lab: np.ndarray, opts: BoardOptions
) -> float:
    """四边形四条边两侧的平均色差，返回其中最小值。

    四边形贴边时每条边两侧都是“板面 vs 背景”的突变；候选把大片背景一并吞下
    时，至少有一条边落在背景内部，这条边两侧颜色几乎相同。取最小值而不是均值，
    就是要让这一条失效边直接否掉整个候选。采样点越界（板贴图边）按丢弃处理，
    有效点太少时该边记 0，同样起到否决作用。
    """

    height, width = lab.shape[:2]
    band = max(1, opts.edge_contrast_band)
    samples = 64
    offsets = np.arange(1, band + 1, dtype=np.float64)
    values: list[float] = []
    for index in range(4):
        start = quad[index].astype(np.float64)
        end = quad[(index + 1) % 4].astype(np.float64)
        vector = end - start
        length = float(np.linalg.norm(vector))
        if length < 8.0:
            values.append(0.0)
            continue
        # quad 顺序是 tl→tr→br→bl（图像坐标下顺时针），该法线指向四边形内部。
        normal = np.array([-vector[1], vector[0]], dtype=np.float64) / length
        centers = start[None, :] + vector[None, :] * np.linspace(0.15, 0.85, samples)[:, None]
        inner_points = centers[:, None, :] + normal[None, None, :] * offsets[None, :, None]
        outer_points = centers[:, None, :] - normal[None, None, :] * offsets[None, :, None]
        inner = _sample_lab(lab, inner_points)
        outer = _sample_lab(lab, outer_points)
        if inner is None or outer is None:
            values.append(0.0)
            continue
        values.append(
            float(np.linalg.norm(inner.mean(axis=0) - outer.mean(axis=0)))
        )
    return min(values) if values else 0.0


def _sample_lab(lab: np.ndarray, points: np.ndarray) -> np.ndarray | None:
    """按坐标采样 Lab；越界点丢弃，有效点不足四分之一时返回 None。"""

    height, width = lab.shape[:2]
    xs = np.round(points[..., 0]).astype(np.int32)
    ys = np.round(points[..., 1]).astype(np.int32)
    valid = (xs >= 0) & (xs < width) & (ys >= 0) & (ys < height)
    if int(valid.sum()) < max(8, xs.size // 4):
        return None
    return lab[ys[valid], xs[valid]]


def _extract_quad(contour: np.ndarray, opts: BoardOptions) -> np.ndarray | None:
    """确定矫正坐标系：优先四边形逼近保留透视，失败时退回最小外接矩形。

    逼近出的四边形必须包住整个凸包，否则会切掉圆角或异形板的边角；
    这种情况下改用最小外接矩形，它只做旋转矫正但不会丢轮廓。
    """

    hull = cv2.convexHull(contour)
    perimeter = cv2.arcLength(hull, True)
    if perimeter <= 0:
        return None

    approx = cv2.approxPolyDP(hull, opts.approx_epsilon_ratio * perimeter, True)
    if len(approx) == 4:
        ordered = _order_quad(approx.reshape(4, 2).astype(np.float32))
        if (
            ordered is not None
            and _quad_is_valid(ordered)
            and _quad_encloses(ordered, hull, opts)
        ):
            return ordered

    rect = cv2.minAreaRect(hull)
    if rect[1][0] < 1.0 or rect[1][1] < 1.0:
        return None
    ordered = _order_quad(cv2.boxPoints(rect).astype(np.float32))
    if ordered is None or not _quad_is_valid(ordered):
        return None
    return ordered


def _quad_overshoot(quad: np.ndarray, outline: np.ndarray) -> float:
    """矫正四边形面积相对板面凸包面积的倍数，用于判断四边是否带进背景。"""

    hull_area = abs(float(cv2.contourArea(cv2.convexHull(outline))))
    if hull_area <= 0.0:
        return 1.0
    return abs(float(cv2.contourArea(quad))) / hull_area


def _quad_encloses(
    quad: np.ndarray, points: np.ndarray, opts: BoardOptions
) -> bool:
    """检查四边形是否包住所有轮廓点，避免矫正时裁掉板角。"""

    side = min(
        float(np.linalg.norm(quad[1] - quad[0])),
        float(np.linalg.norm(quad[3] - quad[0])),
    )
    tolerance = max(1.0, side * opts.quad_containment_tolerance_ratio)
    quad32 = quad.reshape(-1, 1, 2).astype(np.float32)
    for point in points.reshape(-1, 2):
        distance = cv2.pointPolygonTest(
            quad32, (float(point[0]), float(point[1])), True
        )
        if distance < -tolerance:
            return False
    return True


def _order_quad(quad: np.ndarray) -> np.ndarray | None:
    """按左上、右上、右下、左下排序，并拒绝重复点。"""

    points = np.asarray(quad, dtype=np.float32).reshape(4, 2)
    if not np.all(np.isfinite(points)):
        return None

    sums = points.sum(axis=1)
    diffs = points[:, 1] - points[:, 0]
    ordered = np.stack(
        [
            points[int(np.argmin(sums))],
            points[int(np.argmin(diffs))],
            points[int(np.argmax(sums))],
            points[int(np.argmax(diffs))],
        ]
    ).astype(np.float32)
    if len(np.unique(ordered, axis=0)) != 4:
        return None
    return ordered


def _quad_is_valid(quad: np.ndarray) -> bool:
    if quad.shape != (4, 2) or not np.all(np.isfinite(quad)):
        return False
    if not cv2.isContourConvex(quad.reshape(-1, 1, 2)):
        return False
    return abs(float(cv2.contourArea(quad))) > 1.0


def _rectified_size(
    quad: np.ndarray, opts: BoardOptions
) -> tuple[int, int, float] | None:
    """按四边形边长确定矫正图尺寸，并限制最大输出。"""

    tl, tr, br, bl = quad
    width = max(
        float(np.linalg.norm(tr - tl)),
        float(np.linalg.norm(br - bl)),
    )
    height = max(
        float(np.linalg.norm(bl - tl)),
        float(np.linalg.norm(br - tr)),
    )
    if width < opts.min_side_pixels or height < opts.min_side_pixels:
        return None

    scale = 1.0
    longest = max(width, height)
    if longest > opts.max_output_dimension:
        scale = min(scale, opts.max_output_dimension / longest)
    if width * height * scale * scale > opts.max_output_pixels:
        scale = min(scale, math.sqrt(opts.max_output_pixels / (width * height)))
    if opts.target_width > 0 and width > 0:
        # 目标宽度优先：模板与待测统一尺度，后续对齐只做几何变换。
        scale = opts.target_width / width
    if scale < 0.05:
        return None

    return (
        max(1, int(round(width * scale))),
        max(1, int(round(height * scale))),
        scale,
    )


def _collect_warnings(
    *,
    area_ratio: float,
    solidity: float,
    contrast: float | None,
    touches_edge: bool,
    output_scale: float,
    quad_overshoot: float,
    opts: BoardOptions,
) -> list[dict[str, str]]:
    warnings: list[dict[str, str]] = []
    if touches_edge:
        warnings.append(
            {
                "code": "board_touches_edge",
                "message": "PCB 板轮廓贴近图像边缘，可能没有拍全。",
            }
        )
    if area_ratio < opts.small_board_area_ratio:
        warnings.append(
            {
                "code": "board_small_in_frame",
                "message": f"PCB 板只占画面 {area_ratio:.0%}，细节可能不足。",
            }
        )
    if contrast is not None and contrast < opts.min_contrast:
        warnings.append(
            {
                "code": "board_low_contrast",
                "message": f"板面与背景差异较小（{contrast:.1f}），请改善光照或背景。",
            }
        )
    if solidity < opts.min_solidity:
        warnings.append(
            {
                "code": "board_irregular_shape",
                "message": (
                    f"板面轮廓实心度 {solidity:.2f} 偏低；异形板属正常，"
                    "否则请检查分割是否混入了背景。"
                ),
            }
        )
    if quad_overshoot > opts.quad_overshoot_warn_ratio:
        # 圆形板、胶囊板和异形板的四边形本来就外接，这里的数字对它们是正常的；
        # 几何上没法把“板形如此”和“矩形板拍歪”分开（实测轮廓内缩比例两者
        # 重叠），所以只在措辞上说明，不当成错误。
        warnings.append(
            {
                "code": "board_quad_overshoot",
                "message": (
                    f"矫正坐标系比板面大约 {quad_overshoot - 1.0:.1%}，"
                    "四角可能带进背景（异形板属正常，矩形板请正对板面重新拍摄）。"
                ),
            }
        )
    if output_scale < 0.99:
        warnings.append(
            {
                "code": "board_output_downscaled",
                "message": f"矫正图按 {output_scale:.2f} 倍缩放以控制输出尺寸。",
            }
        )
    return warnings


def _mask_contrast(channel: np.ndarray, mask: np.ndarray) -> float | None:
    """板内与板外通道均值的绝对差，用来发现低对比度场景。"""

    kernel = np.ones((5, 5), dtype=np.uint8)
    inside = cv2.erode(mask, kernel, iterations=1) > 0
    outside = cv2.erode(cv2.bitwise_not(mask), kernel, iterations=1) > 0
    if not np.any(inside) or not np.any(outside):
        return None
    return abs(float(channel[inside].mean()) - float(channel[outside].mean()))


def _morph_kernel(shape: tuple[int, ...], ratio: float) -> np.ndarray:
    size = max(3, int(round(min(shape[:2]) * ratio)))
    if size % 2 == 0:
        size += 1
    return np.ones((size, size), dtype=np.uint8)


def _resize_for_analysis(image: np.ndarray, max_dimension: int) -> tuple[np.ndarray, float]:
    """缩放供轮廓分析使用的副本，并返回缩放比例（原图坐标 × scale = 副本坐标）。"""

    height, width = image.shape[:2]
    longest = max(height, width)
    if max_dimension <= 0 or longest <= max_dimension:
        return image, 1.0

    scale = max_dimension / longest
    resized = cv2.resize(
        image,
        (max(1, int(round(width * scale))), max(1, int(round(height * scale)))),
        interpolation=cv2.INTER_AREA,
    )
    return resized, scale


def _scale_outline(
    contour: np.ndarray,
    factor: float,
    shape: tuple[int, int],
) -> np.ndarray | None:
    """把分析分辨率下的轮廓按 ``factor`` 换算坐标并裁剪到图像内。"""

    height, width = shape
    points = contour.reshape(-1, 2).astype(np.float32) * float(factor)
    points[:, 0] = np.clip(points[:, 0], 0.0, width - 1.0)
    points[:, 1] = np.clip(points[:, 1], 0.0, height - 1.0)
    if len(points) < 3 or abs(float(cv2.contourArea(points))) <= 1.0:
        return None
    return points


def _simplify_outline(
    outline: np.ndarray, opts: BoardOptions
) -> np.ndarray | None:
    """轻量简化轮廓用于记录与绘制，弦高不超过 ``contour_max_deviation_px``。

    容差取“周长比例”和“像素上限”的较小者：小图上按比例会得到更小的容差、
    保留更多细节；正常尺寸（周长数千像素）时 1.5px 上限生效，圆弧边不会被
    简化成折线。
    """

    points = outline.reshape(-1, 1, 2)
    perimeter = cv2.arcLength(points, True)
    if perimeter <= 0:
        return None
    epsilon = min(
        opts.contour_epsilon_ratio * perimeter, opts.contour_max_deviation_px
    )
    approx = cv2.approxPolyDP(points, epsilon, True)
    polygon = approx.reshape(-1, 2).astype(np.float32)
    if len(polygon) < 3 or abs(float(cv2.contourArea(polygon))) <= 1.0:
        return None
    return polygon


def _content_mask(
    image: np.ndarray,
    contour_mask: np.ndarray,
    quad: np.ndarray,
    outline: np.ndarray,
    opts: BoardOptions,
) -> np.ndarray:
    """在轮廓掩码上补回四边形内“与背景不同色”的区域，再填补小块缺口。

    饱和度/灰度分割会把板面的深色元件（蜂鸣器、黑色接插件、黑色 IC）判成
    背景，外轮廓因此在元件处内凹；透视矫正后这些元件会被压黑丢掉。四边形
    已由候选评分保证贴住板边，所以四边形内、轮廓外、颜色又明显不同于背景的
    像素仍属于板面，补回来。

    背景色取四边形外一圈环带的 Lab 中位数：环带大概率是背景，但板角元件
    常常压在四边形边上，会污染少量样本，因此阈值用中位距离的倍数而不是高分位。
    颜色补不回的（尼龙隔离柱、白色按键帽、白色接插件与浅色桌面同色）交给
    ``_fill_small_gaps`` 按面积补。
    """

    height, width = image.shape[:2]
    quad_mask = _polygon_mask((height, width), quad)
    margin = max(4, int(round(min(height, width) * opts.background_ring_ratio)))
    kernel = np.ones((margin * 2 + 1, margin * 2 + 1), dtype=np.uint8)
    ring = (cv2.dilate(quad_mask, kernel) > 0) & (quad_mask == 0)
    if int(ring.sum()) < 64:
        # 四边形贴着画面边缘（板占满画面）时取不到背景，保持原轮廓。
        return contour_mask

    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
    background = np.median(lab[ring].astype(np.float32), axis=0)
    distance = _distance_blocks(lab, background)
    threshold = max(
        opts.background_min_distance,
        float(np.percentile(distance[ring], 50)) * opts.background_distance_factor,
    )
    background = _background_mask(
        image, contour_mask, distance, threshold, opts, lab=lab
    )
    content = (distance > threshold) & ~background
    # 分割偶尔会把板边桌面并进轮廓；这些像素与外部桌面连通，由
    # ``_background_mask`` 识别，即使落在轮廓内也必须压黑。
    board = np.where(((contour_mask > 0) | content) & ~background, 255, 0).astype(
        np.uint8
    )
    return _fill_small_gaps(board, quad_mask, outline, opts, background)


def _distance_blocks(
    lab: np.ndarray, background: np.ndarray, block: int = 256
) -> np.ndarray:
    """分块计算每个像素到背景色的 Lab 距离。

    原实现一次生成全图 float32 距离，36MP 图单张就要 144MB；分块后临时缓冲
    只有 ``block`` 行。结果与整图 ``np.linalg.norm`` 逐像素一致。
    """

    height, width = lab.shape[:2]
    out = np.empty((height, width), dtype=np.float32)
    background_color = background.astype(np.float32)
    for y0 in range(0, height, block):
        chunk = lab[y0 : y0 + block].astype(np.float32) - background_color
        out[y0 : y0 + block] = np.sqrt(
            np.einsum("ijk,ijk->ij", chunk, chunk)
        )
    return out


def _wall_blocks(
    lab: np.ndarray, image: np.ndarray, opts: BoardOptions, block: int = 256
) -> np.ndarray:
    """分块计算 Lab 相邻像素差 + Canny 边缘构成的墙。

    分块时向前多取一行/一列，保证块边界上的相邻差与整图计算一致。
    """

    height, width = lab.shape[:2]
    wall = np.zeros((height, width), dtype=bool)
    threshold = opts.background_wall_distance
    # 2026-11-30：np.linalg.norm(axis=2) 对 4K 图偏慢，改用 einsum 求三通道
    # 平方和再开方，结果与 norm 逐像素一致（实测 0 像素差异），单张省约 0.13s。
    for y0 in range(0, height, block):
        start = max(0, y0 - 1)
        chunk = lab[start : y0 + block].astype(np.float32)
        if chunk.shape[0] > 1:
            diff = chunk[1:] - chunk[:-1]
            wall[start + 1 : y0 + block] |= (
                np.sqrt(np.einsum("ijk,ijk->ij", diff, diff)) > threshold
            )
    for x0 in range(0, width, block):
        start = max(0, x0 - 1)
        chunk = lab[:, start : x0 + block].astype(np.float32)
        if chunk.shape[1] > 1:
            diff = chunk[:, 1:] - chunk[:, :-1]
            wall[:, start + 1 : x0 + block] |= (
                np.sqrt(np.einsum("ijk,ijk->ij", diff, diff)) > threshold
            )
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    wall |= cv2.Canny(gray, opts.background_edge_low, opts.background_edge_high) > 0
    size = opts.background_wall_dilate * 2 + 1
    return (
        cv2.dilate(wall.astype(np.uint8), np.ones((size, size), np.uint8)) > 0
    )


def _background_wall(
    image: np.ndarray, opts: BoardOptions, *, lab: np.ndarray | None = None
) -> np.ndarray:
    """Lab 相邻像素差与 Canny 边缘构成的“墙”，膨胀后保证连续。"""

    if lab is None:
        lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
    return _wall_blocks(lab, image, opts)


def _select_background_wall(
    image: np.ndarray, opts: BoardOptions, *, lab: np.ndarray | None = None
) -> np.ndarray:
    """选用于背景生长的墙：桌面噪声打满时改用平滑图的墙。

    桌面细纹理会在墙里留下密集成片的小孔，生长顺孔漏进板边，板边留一圈
    压不掉的背景带。只有「原墙很密、平滑后几乎消失」才认定原墙整片是噪声；
    真实板边被平滑后会残留明显边缘，此时保留原图墙，避免紧裁框跟着变化。
    """

    if lab is None:
        lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
    wall = _background_wall(image, opts, lab=lab)
    if opts.background_smooth_size < 3:
        return wall
    ring = _edge_ring(image.shape[:2], opts.background_edge_ring_ratio)
    if not ring.any():
        return wall
    if float(wall[ring].mean()) <= opts.background_noise_wall_ratio:
        return wall
    size = min(opts.background_smooth_size, min(image.shape[:2]) | 1)
    if size < 3:
        return wall
    smooth = cv2.medianBlur(image, size)
    smooth_lab = cv2.cvtColor(smooth, cv2.COLOR_BGR2LAB)
    smooth_wall = _background_wall(smooth, opts, lab=smooth_lab)
    if float(smooth_wall[ring].mean()) >= opts.background_noise_smooth_ratio:
        return wall
    return smooth_wall


def _edge_ring(shape: tuple[int, int], ratio: float) -> np.ndarray:
    """画面四周宽度为 ``ratio * 短边`` 的环带，用来估计桌面区域的墙密度。"""

    height, width = shape
    band = max(8, int(round(min(height, width) * ratio)))
    ring = np.zeros(shape, dtype=bool)
    ring[:band] = True
    ring[-band:] = True
    ring[:, :band] = True
    ring[:, -band:] = True
    return ring


def _background_mask(
    image: np.ndarray,
    contour_mask: np.ndarray,
    distance: np.ndarray,
    threshold: float,
    opts: BoardOptions,
    *,
    lab: np.ndarray | None = None,
) -> np.ndarray:
    """从画面边缘出发，沿颜色连续的桌面区域生长，标出板外背景。

    四边形对带透视的板必然外接，板边外侧会留一条桌面背景带；板角隔离柱、
    白色接线端子又和桌面同色，单看颜色或连通性都分不开。这里换用“从画面
    边缘长进来”的判据：桌面阴影是缓慢渐变，墙拦不住，会一路长进四边形；
    板面、板上元件和端子都有明确边缘，会被墙隔开，不算背景。

    墙由 Lab 相邻像素差和 Canny 边缘共同构成，并膨胀若干像素保证连续。不按
    轮廓掩码限制生长范围：分割经常把板边桌面阴影并进轮廓，而阴影与外部桌面
    颜色连续、应当压黑；板面与阴影之间有真实板边，只会被墙挡住。若生长结果
    侵入轮廓内过多（板面与桌面同色、板边没有墙），说明放得过宽，退回“轮廓内
    只允许色近背景的像素生长”的保守判据，避免整块板面被压黑。

    画面边缘取不到种子（板贴边）时返回空掩码，调用方沿用颜色判据。
    """

    wall = _select_background_wall(image, opts, lab=lab)

    background = _grow_from_edges(~wall)
    contour_area = int(np.count_nonzero(contour_mask))
    if contour_area > 0:
        claimed = int(np.count_nonzero(background & (contour_mask > 0)))
        if claimed / contour_area > opts.background_guard_ratio:
            inside = (contour_mask > 0) & (distance >= threshold)
            near = np.zeros_like(inside)
            if opts.background_band_px > 0:
                border = cv2.distanceTransform(contour_mask, cv2.DIST_L2, 5)
                near = (contour_mask > 0) & (border <= opts.background_band_px)
                inside &= ~(near & (distance < threshold * opts.background_band_factor))
            background = _grow_from_edges(~wall & ~inside)
            if opts.background_band_px > 0 and opts.background_band_force > 0:
                # 板边倒角/阴影与板面之间色差明确，墙会挡住生长，但它们的颜色
                # 仍明显偏桌面；边界带内按颜色直接判背景，避免板边留一圈。
                background |= near & (distance < threshold * opts.background_band_force)
    return background


def _grow_from_edges(free: np.ndarray) -> np.ndarray:
    """从画面四边的自由像素出发，返回与它们连通的所有自由像素。"""

    count, labels = cv2.connectedComponents(free.astype(np.uint8), connectivity=4)
    edge = np.zeros_like(free)
    edge[0, :] = edge[-1, :] = True
    edge[:, 0] = edge[:, -1] = True
    seeds = np.unique(labels[edge & free])
    seeds = seeds[seeds != 0]
    if seeds.size == 0:
        return np.zeros_like(free)
    lookup = np.zeros(int(labels.max()) + 1, dtype=bool)
    lookup[seeds] = True
    return lookup[labels]


def _fill_small_gaps(
    board: np.ndarray,
    quad_mask: np.ndarray,
    outline: np.ndarray,
    opts: BoardOptions,
    background: np.ndarray,
) -> np.ndarray:
    """把四边形内的小块背景缺口补进板面。

    板上的尼龙隔离柱、按键帽、白色接插件与浅色桌面颜色接近，颜色补回失效，
    外轮廓在它们处内凹，矫正时照旧被压黑。它们和真正的形状缺口（异形板的
    切角、被遮挡的一角）在几何上无法区分，只能按面积取舍：单个缺口占四边形
    面积 ``gap_fill_max_ratio`` 以内视为板上部件补回，更大的留作背景。

    圆形板四角是纯背景而不是部件，按轮廓圆度排除，避免被填成方形。
    缺口里属于 ``background``（从画面边缘生长得到的板外背景）的像素保持
    压黑，避免把刚压黑的桌面又填回来；板角隔离柱面积很小，整块补回。
    """

    perimeter = float(cv2.arcLength(outline.astype(np.float32), True))
    area = abs(float(cv2.contourArea(outline.astype(np.float32))))
    if perimeter > 0 and 4 * math.pi * area / (perimeter * perimeter) > (
        opts.gap_fill_max_circularity
    ):
        return board

    quad_area = float((quad_mask > 0).sum())
    if quad_area <= 0:
        return board
    gap = (quad_mask > 0) & (board == 0)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(
        gap.astype(np.uint8), connectivity=8
    )
    filled = board
    touched = False
    for index in range(1, count):
        left, top, width, height, area = stats[index]
        area_ratio = float(area) / quad_area
        if area_ratio > opts.gap_fill_max_ratio:
            continue
        region = labels[top : top + height, left : left + width] == index
        # 压着板角的隔离柱与桌面同色，背景生长会把它们也算成背景；它们只是
        # 角上一小块，按面积无条件补回。大缺口只补回不是背景的像素，这样
        # 顶在四边形边上的白色接线端子能救回来，旁边的桌面背景带仍保持压黑。
        if area_ratio < opts.gap_fill_small_ratio:
            target = region
        else:
            target = region & ~background[top : top + height, left : left + width]
        if not np.any(target):
            continue
        if not touched:
            filled = board.copy()
            touched = True
        filled[top : top + height, left : left + width][target] = 255
    return filled


def _polygon_mask(shape: tuple[int, int], polygon: np.ndarray) -> np.ndarray:
    mask = np.zeros(shape, dtype=np.uint8)
    cv2.fillPoly(mask, [np.round(polygon).astype(np.int32)], 255)
    return mask


def _apply_mask(
    image: np.ndarray,
    mask: np.ndarray,
    background: tuple[int, int, int] = (0, 0, 0),
) -> np.ndarray:
    """按板面掩码把板外像素涂成 ``background``，保留真实轮廓和边缘过渡。"""

    alpha = (mask.astype(np.float32) / 255.0)[:, :, None]
    fill = np.asarray(background, dtype=np.float32).reshape(1, 1, 3)
    blended = image.astype(np.float32) * alpha + fill * (1.0 - alpha)
    return np.clip(blended, 0, 255).astype(np.uint8)


def _quad_axis_aligned(quad: np.ndarray, tolerance_deg: float) -> bool:
    """四边形四条边是否都平行于画布坐标轴（允许 ``tolerance_deg`` 偏差）。

    四边形是矫正坐标系：它自带旋转时，透视矫正已经把板边摆正，矫正图里再按
    掩码边缘拟合出的倾角只反映分割形变（板角被啃掉、板边被啃得深浅不一），
    是假倾斜，按它回正反而把端正的板边转斜。只有四边形本身轴对齐（板摆得
    很正、四边形被近似成外接框）时，矫正图里才可能残留真实倾斜。
    ``tolerance_deg < 0`` 时不做限制，始终允许回正。
    """

    if tolerance_deg < 0:
        return True
    for index in range(4):
        vector = quad[(index + 1) % 4] - quad[index]
        angle = abs(math.degrees(math.atan2(float(vector[1]), float(vector[0])))) % 90.0
        if min(angle, 90.0 - angle) > tolerance_deg:
            return False
    return True


def _tighten_rectified(
    mask: np.ndarray,
    homography: np.ndarray,
    opts: BoardOptions,
    allow_tilt: bool = True,
) -> tuple[np.ndarray, int, int] | None:
    """算出「矫正坐标 → 板面外接矩形」的变换和输出尺寸。

    透视四边形是外接的，直接输出会在板边外留一圈背景。矫正后板近似轴对齐
    矩形，逐行/逐列取板面边界、剔除离群（端子凸出、局部凹陷）后鲁棒拟合出
    四条边，再按拟合倾角把板面回正，最后把矩形外扩到囊括所有凸出块（接线
    端子、板角隔离柱）。矩形内不作任何压色，因此隔离柱与端子必然保留。

    ``allow_tilt`` 为假时不按拟合倾角回正：调用方已经确认透视四边形自带
    旋转，矫正后的板边理应轴对齐，此时的拟合倾角不可信。

    拟合覆盖率低于 ``tight_crop_min_cover`` 时说明板不是矩形（圆板、异形板），
    返回 ``None``，由调用方按原轮廓处理。
    """

    if not opts.tight_crop or mask.size == 0:
        return None
    binary = mask > 127
    if not binary.any():
        return None

    fitted_edges = _fit_edges(binary)
    if fitted_edges is None:
        return None
    polygon, tilt = fitted_edges

    height, width = binary.shape
    fitted = _polygon_mask((height, width), polygon) > 0
    area = int(np.count_nonzero(binary))
    if area == 0 or float(np.count_nonzero(fitted & binary)) / area < opts.tight_crop_min_cover:
        return None

    final = fitted | _protrusion_mask(binary, fitted, opts)
    transform = np.eye(3, dtype=np.float64)
    if allow_tilt and abs(math.degrees(tilt)) >= opts.tight_crop_min_tilt:
        # 透视四边形往往是轴对齐的外接矩形，板面在矫正图里仍是斜的；
        # 按拟合四边的倾角回正，板边才会平行于输出画布。tilt 的定义见
        # _fit_edges：正值对应板面在图像坐标里顺时针倾斜，转 +tilt 度回正。
        final, transform = _rotate_mask(final, math.degrees(tilt))

    rows, cols = np.nonzero(final)
    if rows.size == 0:
        return None
    left = max(0, int(cols.min()))
    right = min(final.shape[1], int(cols.max()) + 1)
    top = max(0, int(rows.min()))
    bottom = min(final.shape[0], int(rows.max()) + 1)
    if right - left < 8 or bottom - top < 8:
        return None

    shift = np.array(
        [[1.0, 0.0, -float(left)], [0.0, 1.0, -float(top)], [0.0, 0.0, 1.0]]
    )
    return shift @ transform, right - left, bottom - top


def _rotate_mask(mask: np.ndarray, degrees: float) -> tuple[np.ndarray, np.ndarray]:
    """绕画布中心旋转掩码，并把画布扩到能容纳整张图。

    返回旋转后的掩码和对应的 3×3 齐次变换，供 homography 串接。
    """

    height, width = mask.shape[:2]
    center = (width / 2.0, height / 2.0)
    matrix = cv2.getRotationMatrix2D(center, degrees, 1.0)
    cos = abs(matrix[0, 0])
    sin = abs(matrix[0, 1])
    new_width = int(round(height * sin + width * cos))
    new_height = int(round(height * cos + width * sin))
    matrix[0, 2] += new_width / 2.0 - center[0]
    matrix[1, 2] += new_height / 2.0 - center[1]
    rotated = cv2.warpAffine(
        mask.astype(np.uint8) * 255,
        matrix,
        (new_width, new_height),
        flags=cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    return rotated > 127, np.vstack([matrix, [0.0, 0.0, 1.0]])


def _fit_edges(binary: np.ndarray) -> tuple[np.ndarray, float] | None:
    """用四条鲁棒直线拟合板面边界。

    返回左上/右上/右下/左下交点和板面倾角（弧度，正值表示板沿顺时针倾斜）。
    """

    height, width = binary.shape
    rows = np.arange(height, dtype=np.float64)
    cols = np.arange(width, dtype=np.float64)
    has_row = binary.any(axis=1)
    has_col = binary.any(axis=0)
    if np.count_nonzero(has_row) < 10 or np.count_nonzero(has_col) < 10:
        return None

    left = np.argmax(binary, axis=1).astype(np.float64)[has_row]
    right = (width - 1 - np.argmax(binary[:, ::-1], axis=1)).astype(np.float64)[has_row]
    top = np.argmax(binary, axis=0).astype(np.float64)[has_col]
    bottom = (height - 1 - np.argmax(binary[::-1, :], axis=0)).astype(np.float64)[has_col]
    row_axis = rows[has_row]
    col_axis = cols[has_col]

    left_line = _fit_edge_line(left, row_axis)
    right_line = _fit_edge_line(right, row_axis)
    top_line = _fit_edge_line(top, col_axis)
    bottom_line = _fit_edge_line(bottom, col_axis)
    if None in (left_line, right_line, top_line, bottom_line):
        return None

    corners = []
    for horizontal, vertical in (
        (top_line, left_line),
        (top_line, right_line),
        (bottom_line, right_line),
        (bottom_line, left_line),
    ):
        point = _line_meet(horizontal, vertical)
        if point is None:
            return None
        corners.append(point)
    # 左右边界拟合 x = a*y + b，上下边界拟合 y = a*x + b，两者的斜率方向约定
    # 相反；直接相加会把板面倾角抵消成 0（12° 斜板只算出 1.2°）。统一取
    # 「板边相对画布的倾角」再平均：左右边取 -atan(a)，上下边取 +atan(a)。
    tilt = (
        -math.atan(left_line[0])
        - math.atan(right_line[0])
        + math.atan(top_line[0])
        + math.atan(bottom_line[0])
    ) / 4.0
    return np.asarray(corners, dtype=np.float32), float(tilt)


def _fit_edge_line(
    values: np.ndarray, coords: np.ndarray, iterations: int = 3
) -> tuple[float, float] | None:
    """拟合一条边界直线，按残差反复剔除离群点（凸出元件、分割凹陷）。"""

    keep = np.ones(values.size, dtype=bool)
    for _ in range(iterations):
        if np.count_nonzero(keep) < 10:
            return None
        slope, intercept = np.polyfit(coords[keep], values[keep], 1)
        residual = np.abs(values - (slope * coords + intercept))
        mad = float(np.median(residual[keep])) + 1e-6
        keep = residual <= max(3.0 * mad, 4.0)
    if np.count_nonzero(keep) < 10:
        return None
    slope, intercept = np.polyfit(coords[keep], values[keep], 1)
    if not (np.isfinite(slope) and np.isfinite(intercept)):
        return None
    return float(slope), float(intercept)


def _line_meet(
    horizontal: tuple[float, float], vertical: tuple[float, float]
) -> tuple[float, float] | None:
    """求 y = a*x + b 与 x = c*y + d 的交点。"""

    slope_y, offset_y = horizontal
    slope_x, offset_x = vertical
    denominator = 1.0 - slope_y * slope_x
    if abs(denominator) < 1e-6:
        return None
    y = (slope_y * offset_x + offset_y) / denominator
    return float(slope_x * y + offset_x), float(y)


def _protrusion_mask(
    binary: np.ndarray, fitted: np.ndarray, opts: BoardOptions
) -> np.ndarray:
    """拟合矩形外的原板面小块（凸出板边的端子、板角隔离柱）。

    板边外残留的背景带会碎成几十到几百像素的小点，原样保留会把紧裁框一路
    撑到画布边缘。真实凸出块贴着拟合矩形、离板边不远，因此按面积、到矩形的
    距离和越过板边的距离三重过滤；背景碎点通常很远或很细长。
    """

    extra = (binary & ~fitted).astype(np.uint8)
    if not extra.any():
        return np.zeros_like(binary)
    height, width = fitted.shape
    count, labels, stats, _ = cv2.connectedComponentsWithStats(extra, connectivity=8)
    limit = opts.tight_crop_outlier_ratio * binary.size
    to_fitted = cv2.distanceTransform((~fitted).astype(np.uint8), cv2.DIST_L2, 5)
    has_row = fitted.any(axis=1)
    has_col = fitted.any(axis=0)
    lefts = np.where(has_row, np.argmax(fitted, axis=1), 0)
    rights = np.where(
        has_row, width - 1 - np.argmax(fitted[:, ::-1], axis=1), width - 1
    )
    tops = np.where(has_col, np.argmax(fitted, axis=0), 0)
    bottoms = np.where(
        has_col, height - 1 - np.argmax(fitted[::-1, :], axis=0), height - 1
    )
    keep = np.zeros_like(fitted)
    for index in range(1, count):
        area = int(stats[index, cv2.CC_STAT_AREA])
        if area > limit or area < opts.tight_crop_protrusion_min_area:
            continue
        x, y, w, h = (int(v) for v in stats[index, :4])
        region = labels[y : y + h, x : x + w] == index
        rows, cols = np.nonzero(region)
        rows += y
        cols += x
        if float(to_fitted[rows, cols].min()) > opts.tight_crop_protrusion_max_gap:
            continue
        overshoot = np.maximum.reduce(
            [
                lefts[rows] - cols,
                cols - rights[rows],
                tops[cols] - rows,
                rows - bottoms[cols],
            ]
        )
        if int(overshoot.max()) > opts.tight_crop_protrusion_max_overshoot:
            continue
        keep[y : y + h, x : x + w] |= region
    return keep


def _polygon_bbox(
    polygon: np.ndarray, width: int, height: int
) -> tuple[int, int, int, int]:
    x, y, w, h = cv2.boundingRect(np.round(polygon).astype(np.int32))
    x = max(0, min(int(x), width - 1))
    y = max(0, min(int(y), height - 1))
    w = max(1, min(int(w), width - x))
    h = max(1, min(int(h), height - y))
    return x, y, w, h


def _quad_angle(quad: np.ndarray) -> float:
    """板面上边缘相对水平方向的夹角，归一化到 (-45, 45]。"""

    tl, tr, _, _ = quad
    angle = math.degrees(
        math.atan2(float(tr[1] - tl[1]), float(tr[0] - tl[0]))
    )
    while angle > 45.0:
        angle -= 90.0
    while angle < -45.0:
        angle += 90.0
    return round(angle, 2)


def _touches_edge(
    polygon: np.ndarray, shape: tuple[int, int], margin_ratio: float
) -> bool:
    height, width = shape
    margin = max(2.0, min(height, width) * margin_ratio)
    return bool(
        np.any(polygon[:, 0] <= margin)
        or np.any(polygon[:, 0] >= (width - 1) - margin)
        or np.any(polygon[:, 1] <= margin)
        or np.any(polygon[:, 1] >= (height - 1) - margin)
    )


def _round_optional(value: float | None, digits: int) -> float | None:
    return None if value is None else round(value, digits)


def _failure(
    code: FailureCode,
    message: str,
    *,
    area_ratio: float | None = None,
    solidity: float | None = None,
    contrast: float | None = None,
    segmentation: str | None = None,
) -> BoardResult:
    logger.warning("板提取失败：%s - %s", code, message)
    return BoardResult(
        image=None,
        mask=None,
        quad=None,
        contour=None,
        bbox=None,
        angle=None,
        homography=None,
        quality=BoardQuality(
            passed=False,
            area_ratio=_round_optional(area_ratio, 4),
            solidity=_round_optional(solidity, 4),
            angle=None,
            contrast=_round_optional(contrast, 2),
            segmentation_channel=segmentation,
            touches_edge=False,
            warnings=[],
            failure_code=code,
            failure_message=message,
        ),
    )
