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

    分割在缩放到 ``max_working_dimension`` 的副本上完成，四边形换算回原图坐标后
    再对原图做透视矫正，因此输出保留原始细节。默认值面向 720p/1080p 的拼接图。
    """

    max_working_dimension: int = 2000
    min_area_ratio: float = 0.02
    max_area_ratio: float = 0.98
    min_solidity: float = 0.85
    approx_epsilon_ratio: float = 0.02
    border_margin_ratio: float = 0.005
    min_contrast: float = 20.0
    small_board_area_ratio: float = 0.10
    morph_kernel_ratio: float = 0.005
    min_side_pixels: int = 48
    max_output_dimension: int = 8000
    max_output_pixels: int = 24_000_000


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

    成功时 ``image`` 是矫正后的板图；``mask``、``quad``、``bbox`` 均使用原图坐标，
    原图保持不变，调用方可以把它作为事实源。失败时所有图像字段均为 ``None``。
    """

    image: np.ndarray | None
    mask: np.ndarray | None
    quad: np.ndarray | None
    bbox: tuple[int, int, int, int] | None
    angle: float | None
    homography: np.ndarray | None
    quality: BoardQuality


@dataclass(slots=True)
class _BoardCandidate:
    quad: np.ndarray
    area_ratio: float
    solidity: float
    contrast: float | None
    channel: str


def extract_board(
    image: np.ndarray | None,
    options: BoardOptions | None = None,
) -> BoardResult:
    """从带背景的图像中提取 PCB 板并做旋转/透视矫正。

    分割优先使用 HSV 饱和度（PCB 阻焊层通常比黑色/中性背景更有颜色），
    失败时回退到灰度；两种极性都会尝试，避免深色板面被 Otsu 判成背景。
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

    rectified = cv2.warpPerspective(
        bgr,
        homography,
        (output_width, output_height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0),
    )
    mask = _quad_mask((height, width), quad)
    bbox = _quad_bbox(quad, width, height)
    angle = _quad_angle(quad)
    touches_edge = _touches_edge(quad, (height, width), opts.border_margin_ratio)
    warnings = _collect_warnings(
        area_ratio=area_ratio,
        solidity=candidate.solidity,
        contrast=candidate.contrast,
        touches_edge=touches_edge,
        output_scale=output_scale,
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
    """在饱和度和灰度上分别做 Otsu 分割，选出最可信的板面候选。"""

    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    channels = (
        ("saturation", hsv[:, :, 1]),
        ("gray", cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)),
    )

    best: _BoardCandidate | None = None
    best_score = -math.inf
    for channel_name, channel in channels:
        for candidate in _candidates_for_channel(channel, channel_name, opts):
            # 前景覆盖接近整幅图说明没有可用的背景边界，不能当作板面。
            if candidate.area_ratio > opts.max_area_ratio:
                continue
            score = (
                candidate.solidity
                + min(candidate.contrast or 0.0, 255.0) / 255.0
                + candidate.area_ratio
            )
            if score > best_score:
                best = candidate
                best_score = score
    return best


def _candidates_for_channel(
    channel: np.ndarray, channel_name: str, opts: BoardOptions
) -> list[_BoardCandidate]:
    """对二值掩码及其反相各取最大外轮廓，返回可能的前景候选。"""

    blurred = cv2.GaussianBlur(channel, (5, 5), 0)
    _, binary = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    kernel = _morph_kernel(channel.shape, opts.morph_kernel_ratio)
    image_area = float(channel.shape[0] * channel.shape[1])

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

        contour_mask = np.zeros_like(channel)
        cv2.drawContours(contour_mask, [contour], -1, 255, thickness=cv2.FILLED)
        candidates.append(
            _BoardCandidate(
                quad=quad,
                area_ratio=area / image_area,
                solidity=solidity,
                contrast=_mask_contrast(channel, contour_mask),
                channel=channel_name,
            )
        )
    return candidates


def _extract_quad(contour: np.ndarray, opts: BoardOptions) -> np.ndarray | None:
    """优先用四边形逼近保留透视，失败时退回最小外接矩形。"""

    hull = cv2.convexHull(contour)
    perimeter = cv2.arcLength(hull, True)
    if perimeter <= 0:
        return None

    approx = cv2.approxPolyDP(hull, opts.approx_epsilon_ratio * perimeter, True)
    if len(approx) == 4:
        ordered = _order_quad(approx.reshape(4, 2).astype(np.float32))
        if ordered is not None and _quad_is_valid(ordered):
            return ordered

    rect = cv2.minAreaRect(hull)
    if rect[1][0] < 1.0 or rect[1][1] < 1.0:
        return None
    ordered = _order_quad(cv2.boxPoints(rect).astype(np.float32))
    if ordered is None or not _quad_is_valid(ordered):
        return None
    return ordered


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
                "message": f"板面轮廓实心度 {solidity:.2f} 偏低，可能包含缺口或背景。",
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


def _quad_mask(shape: tuple[int, int], quad: np.ndarray) -> np.ndarray:
    mask = np.zeros(shape, dtype=np.uint8)
    cv2.fillPoly(mask, [np.round(quad).astype(np.int32)], 255)
    return mask


def _quad_bbox(
    quad: np.ndarray, width: int, height: int
) -> tuple[int, int, int, int]:
    x, y, w, h = cv2.boundingRect(np.round(quad).astype(np.int32))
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
    quad: np.ndarray, shape: tuple[int, int], margin_ratio: float
) -> bool:
    height, width = shape
    margin = max(2.0, min(height, width) * margin_ratio)
    return bool(
        np.any(quad[:, 0] <= margin)
        or np.any(quad[:, 0] >= (width - 1) - margin)
        or np.any(quad[:, 1] <= margin)
        or np.any(quad[:, 1] >= (height - 1) - margin)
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
