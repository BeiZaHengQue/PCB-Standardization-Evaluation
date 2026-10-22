from __future__ import annotations

import logging
import math
from dataclasses import asdict, dataclass
from typing import Any, Sequence

import cv2
import numpy as np

from backend.vision.image_ops import to_bgr

logger = logging.getLogger(__name__)

# 归一化距离权重是 0..1，相差不超过该值的两帧视为处在同一条接缝上。
# 对应的实际宽度与画面尺寸相关（720p 约数像素），只用于柔化接缝、不参与配准。
_SEAM_BLEND_BAND = 0.02


@dataclass(frozen=True, slots=True)
class StitchOptions:
    """拼接参数。默认值面向 720p/1080p 的 PCB 局部照片。"""

    max_feature_dimension: int = 1600
    max_output_pixels: int = 24_000_000
    max_output_dimension: int = 12_000
    min_images: int = 2
    sift_features: int = 8000
    sift_contrast_threshold: float = 0.01
    min_matches: int = 20
    min_inliers: int = 12
    min_inlier_ratio: float = 0.20
    min_overlap_ratio: float = 0.15
    min_overlap_correlation: float = 0.30
    min_blur_variance: float = 20.0
    max_exposure_delta: float = 40.0
    max_reprojection_error: float = 4.0
    ransac_threshold: float = 5.0
    lowe_ratio: float = 0.7
    correct_exposure: bool = False


@dataclass(slots=True)
class FrameQuality:
    index: int
    width: int
    height: int
    blur_variance: float
    mean_brightness: float


@dataclass(slots=True)
class PairQuality:
    index: int
    matches: int
    inliers: int
    inlier_ratio: float
    overlap_ratio: float
    reprojection_error: float
    ok: bool
    exposure_delta: float = 0.0
    overlap_correlation: float = 0.0
    reason_code: str | None = None
    reason_message: str | None = None


@dataclass(slots=True)
class StitchQuality:
    passed: bool
    score: float | None
    warnings: list[dict[str, str]]
    failure_code: str | None
    failure_reason: str | None
    failure_message: str | None
    coverage_ratio: float | None
    frames: list[FrameQuality]
    pairs: list[PairQuality]

    def to_dict(self, *, include_internal: bool = False) -> dict[str, Any]:
        quality = {
            "passed": self.passed,
            "score": self.score,
            "warnings": self.warnings,
        }
        if include_internal:
            quality.update(
                {
                    "coverage_ratio": self.coverage_ratio,
                    "failure_code": self.failure_code,
                    "failure_reason": self.failure_reason,
                    "failure_message": self.failure_message,
                    "frames": [asdict(frame) for frame in self.frames],
                    "pairs": [asdict(pair) for pair in self.pairs],
                }
            )
        return quality


@dataclass(slots=True)
class StitchResult:
    image: np.ndarray | None
    diagnostic_image: np.ndarray | None
    quality: StitchQuality
    scale: float


@dataclass(slots=True)
class _PreparedFrame:
    bgr: np.ndarray
    feature_gray: np.ndarray
    scale_x: float
    scale_y: float


@dataclass(slots=True)
class _FrameFeatures:
    keypoints: Sequence[cv2.KeyPoint]
    descriptors: np.ndarray | None


@dataclass(frozen=True, slots=True)
class _OverlapStats:
    exposure_delta: float
    correlation: float


def stitch_frames(
    frames: Sequence[np.ndarray],
    options: StitchOptions | None = None,
) -> StitchResult:
    """按拍摄顺序拼接图像。

    只处理相邻帧，调用方需保证 capture sequence 是空间上连续的拍摄顺序。
    任何一对相邻帧失败都会整体失败，并保留诊断图和数值指标。
    """

    opts = options or StitchOptions()
    frame_quality: list[FrameQuality] = []
    warnings: list[dict[str, str]] = []

    if len(frames) < opts.min_images:
        return _failure(
            code="stitching_insufficient_images",
            reason="insufficient_images",
            message=f"至少需要 {opts.min_images} 张图片才能拼接",
            frame_quality=frame_quality,
            pairs=[],
        )

    prepared: list[_PreparedFrame] = []
    raw_frames: list[np.ndarray] = []
    for index, frame in enumerate(frames):
        normalized = to_bgr(frame, convert_non_uint8=True)
        if normalized is None:
            return _failure(
                code="stitching_failed",
                reason="invalid_frame",
                message=f"第 {index} 张图片为空或格式不支持",
                frame_quality=frame_quality,
                pairs=[],
            )
        raw_frames.append(normalized)

        gray = cv2.cvtColor(normalized, cv2.COLOR_BGR2GRAY)
        blur_variance = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        mean_brightness = float(gray.mean())
        frame_quality.append(
            FrameQuality(
                index=index,
                width=int(normalized.shape[1]),
                height=int(normalized.shape[0]),
                blur_variance=blur_variance,
                mean_brightness=mean_brightness,
            )
        )
        if blur_variance < opts.min_blur_variance:
            return _failure(
                code="stitching_failed",
                reason="blur",
                message=f"第 {index} 张图片模糊，清晰度 {blur_variance:.1f} 低于阈值",
                frame_quality=frame_quality,
                pairs=[],
                diagnostic=_frames_diagnostic(prepared_frames=raw_frames, quality=frame_quality),
            )

        resized, scale_x, scale_y = _resize_for_features(
            normalized, opts.max_feature_dimension
        )
        prepared.append(
            _PreparedFrame(
                bgr=normalized,
                feature_gray=cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY),
                scale_x=scale_x,
                scale_y=scale_y,
            )
        )

    # 单帧平均亮度只作为预警；真正的曝光判断在配准后的重叠区域做，
    # 否则两帧拍到不同比例的 PCB/背景也会被误判。
    for index in range(1, len(frame_quality)):
        delta = abs(
            frame_quality[index].mean_brightness
            - frame_quality[index - 1].mean_brightness
        )
        if delta > opts.max_exposure_delta * 0.5:
            warnings.append(
                {
                    "code": "exposure_difference",
                    "message": f"第 {index - 1} 张与第 {index} 张整体亮度差异较大，请留意接缝",
                }
            )

    pairs: list[PairQuality] = []
    homographies: list[np.ndarray] = []
    diagnostic: np.ndarray | None = None
    # 每帧特征只提取一次；相邻帧复用，避免长链重复做 SIFT。
    feature_cache: list[_FrameFeatures | None] = [None] * len(prepared)

    for index in range(1, len(prepared)):
        previous = prepared[index - 1]
        current = prepared[index]
        pair, homography_feature, visual = _match_pair(
            previous.feature_gray,
            current.feature_gray,
            _cached_features(feature_cache, prepared, index - 1, opts),
            _cached_features(feature_cache, prepared, index, opts),
            opts,
            index,
        )
        pairs.append(pair)
        diagnostic = visual
        if not pair.ok:
            logger.info(
                "拼接失败 pair=%s reason=%s matches=%s inliers=%s overlap=%.3f",
                index,
                pair.reason_code,
                pair.matches,
                pair.inliers,
                pair.overlap_ratio,
            )
            return _failure(
                code="stitching_failed",
                reason=pair.reason_code or "pair_failed",
                message=pair.reason_message or f"第 {index - 1} 张与第 {index} 张无法配准",
                frame_quality=frame_quality,
                pairs=pairs,
                diagnostic=visual,
            )

        if pair.overlap_ratio > 0.98:
            warnings.append(
                {
                    "code": "duplicate_capture",
                    "message": f"第 {index - 1} 张与第 {index} 张几乎完全重叠，可能重复拍摄",
                }
            )

        homographies.append(
            _feature_homography_to_full(
                homography_feature, previous, current
            )
        )

    cumulative: list[np.ndarray] = [np.eye(3, dtype=np.float64)]
    for homography in homographies:
        cumulative.append(cumulative[-1] @ homography)

    corners: list[np.ndarray] = []
    for frame, transform in zip(prepared, cumulative):
        height, width = frame.bgr.shape[:2]
        rect = np.float32([[0, 0], [width, 0], [width, height], [0, height]])
        corners.append(cv2.perspectiveTransform(rect.reshape(-1, 1, 2), transform).reshape(-1, 2))
    all_corners = np.concatenate(corners, axis=0)
    if not np.all(np.isfinite(all_corners)):
        return _failure(
            code="stitching_failed",
            reason="geometry_inconsistent",
            message="累计变换出现非法坐标，无法拼接",
            frame_quality=frame_quality,
            pairs=pairs,
            diagnostic=diagnostic,
        )

    min_x, min_y = all_corners.min(axis=0)
    max_x, max_y = all_corners.max(axis=0)
    raw_width = float(max_x - min_x)
    raw_height = float(max_y - min_y)
    if raw_width <= 1 or raw_height <= 1:
        return _failure(
            code="stitching_failed",
            reason="geometry_inconsistent",
            message="拼接画布尺寸非法",
            frame_quality=frame_quality,
            pairs=pairs,
            diagnostic=diagnostic,
        )

    scale = 1.0
    if max(raw_width, raw_height) > opts.max_output_dimension:
        scale = min(scale, opts.max_output_dimension / max(raw_width, raw_height))
    if raw_width * raw_height * scale * scale > opts.max_output_pixels:
        scale = min(scale, math.sqrt(opts.max_output_pixels / (raw_width * raw_height)))
    if scale < 0.05:
        return _failure(
            code="stitching_failed",
            reason="output_too_large",
            message="拼接结果尺寸过大，请减少拍摄数量或降低分辨率",
            frame_quality=frame_quality,
            pairs=pairs,
            diagnostic=diagnostic,
        )
    if scale < 0.99:
        warnings.append(
            {
                "code": "downscaled_output",
                "message": f"拼接结果按 {scale:.2f} 倍缩放以控制输出尺寸",
            }
        )

    canvas_width = max(1, int(math.ceil(raw_width * scale)))
    canvas_height = max(1, int(math.ceil(raw_height * scale)))
    translate = np.array(
        [
            [scale, 0.0, -min_x * scale],
            [0.0, scale, -min_y * scale],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    output_transforms = [translate @ transform for transform in cumulative]

    reference_brightness = frame_quality[0].mean_brightness
    mosaic = np.zeros((canvas_height, canvas_width, 3), dtype=np.uint8)
    best_weight = np.zeros((canvas_height, canvas_width), dtype=np.float32)

    for index, (frame, transform) in enumerate(zip(prepared, output_transforms)):
        source = frame.bgr
        if opts.correct_exposure:
            gain = _exposure_gain(reference_brightness, frame_quality[index].mean_brightness)
            if abs(gain - 1.0) > 0.01:
                source = np.clip(source.astype(np.float32) * gain, 0, 255).astype(np.uint8)

        warped = cv2.warpPerspective(
            source,
            transform,
            (canvas_width, canvas_height),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(0, 0, 0),
        )
        mask = cv2.warpPerspective(
            np.full(source.shape[:2], 255, dtype=np.uint8),
            transform,
            (canvas_width, canvas_height),
            flags=cv2.INTER_NEAREST,
        )
        inside = mask > 0
        if not np.any(inside):
            return _failure(
                code="stitching_failed",
                reason="geometry_inconsistent",
                message=f"第 {index} 张图片变换后不在画布内",
                frame_quality=frame_quality,
                pairs=pairs,
                diagnostic=diagnostic,
            )

        distance = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
        peak = float(distance.max())
        weight = np.zeros_like(distance, dtype=np.float32)
        if peak > 0:
            weight[inside] = distance[inside] / peak
        weight[inside] = np.maximum(weight[inside], 1e-3)

        # 每个像素以“离自己画面边界最远”的一帧为准，而不是把重叠帧加权平均：
        # 累计单应存在像素级残差，平均会把这些错位叠成重影。
        delta = weight - best_weight
        replace = (best_weight <= 0) | (delta > _SEAM_BLEND_BAND)
        mosaic[replace] = warped[replace]
        best_weight[replace] = weight[replace]

        # 只在两帧权重几乎相同的位置（自然接缝的数像素内）做线性过渡，
        # 既不会把大片重叠区平均成重影，又不会留下硬切口。
        blend = inside & (~replace) & (np.abs(delta) <= _SEAM_BLEND_BAND)
        if np.any(blend):
            new_weight = weight[blend][:, None]
            old_weight = best_weight[blend][:, None]
            mosaic[blend] = np.rint(
                (
                    warped[blend].astype(np.float32) * new_weight
                    + mosaic[blend].astype(np.float32) * old_weight
                )
                / np.maximum(new_weight + old_weight, 1e-6)
            ).astype(np.uint8)
            best_weight[blend] = np.maximum(best_weight[blend], weight[blend])

    image = mosaic
    coverage_ratio = float((best_weight > 0).mean())

    if coverage_ratio < 0.35:
        warnings.append(
            {
                "code": "low_coverage",
                "message": f"拼接图有效覆盖比例仅 {coverage_ratio:.0%}，请确认是否漏拍",
            }
        )

    logger.info(
        "拼接完成 frames=%s pairs=%s canvas=%sx%s scale=%.3f coverage=%.3f",
        len(prepared),
        len(pairs),
        canvas_width,
        canvas_height,
        scale,
        coverage_ratio,
    )
    return StitchResult(
        image=image,
        diagnostic_image=diagnostic,
        quality=StitchQuality(
            passed=True,
            score=None,
            warnings=warnings,
            failure_code=None,
            failure_reason=None,
            failure_message=None,
            coverage_ratio=coverage_ratio,
            frames=frame_quality,
            pairs=pairs,
        ),
        scale=scale,
    )


def _extract_features(
    gray: np.ndarray, opts: StitchOptions
) -> _FrameFeatures:
    sift = cv2.SIFT_create(
        nfeatures=opts.sift_features,
        contrastThreshold=opts.sift_contrast_threshold,
    )
    keypoints, descriptors = sift.detectAndCompute(gray, None)
    return _FrameFeatures(
        keypoints=keypoints if keypoints is not None else (),
        descriptors=descriptors,
    )


def _cached_features(
    cache: list[_FrameFeatures | None],
    prepared: Sequence[_PreparedFrame],
    index: int,
    opts: StitchOptions,
) -> _FrameFeatures:
    features = cache[index]
    if features is None:
        features = _extract_features(prepared[index].feature_gray, opts)
        cache[index] = features
    return features


def _match_pair(
    gray_a: np.ndarray,
    gray_b: np.ndarray,
    features_a: _FrameFeatures,
    features_b: _FrameFeatures,
    opts: StitchOptions,
    index: int,
) -> tuple[PairQuality, np.ndarray | None, np.ndarray | None]:
    """估计 current(b) 到 previous(a) 的单应矩阵。"""

    keypoints_a = features_a.keypoints
    keypoints_b = features_b.keypoints
    descriptors_a = features_a.descriptors
    descriptors_b = features_b.descriptors

    if (
        descriptors_a is None
        or descriptors_b is None
        or len(keypoints_a) < opts.min_matches
        or len(keypoints_b) < opts.min_matches
    ):
        return (
            PairQuality(
                index=index,
                matches=0,
                inliers=0,
                inlier_ratio=0.0,
                overlap_ratio=0.0,
                reprojection_error=0.0,
                ok=False,
                reason_code="feature_insufficient",
                reason_message=f"第 {index - 1} 张与第 {index} 张可用于匹配的特征不足",
            ),
            None,
            None,
        )

    matcher = cv2.FlannBasedMatcher(
        {"algorithm": 1, "trees": 5}, {"checks": 50}
    )
    knn = matcher.knnMatch(descriptors_b, descriptors_a, k=2)
    good = [
        pair[0]
        for pair in knn
        if len(pair) == 2 and pair[0].distance < opts.lowe_ratio * pair[1].distance
    ]
    if len(good) < opts.min_matches:
        return (
            PairQuality(
                index=index,
                matches=len(good),
                inliers=0,
                inlier_ratio=0.0,
                overlap_ratio=0.0,
                reprojection_error=0.0,
                ok=False,
                reason_code="feature_insufficient",
                reason_message=(
                    f"第 {index - 1} 张与第 {index} 张稳定匹配点只有 {len(good)} 个，"
                    "请增加重叠区域"
                ),
            ),
            None,
            None,
        )

    source = np.float32([keypoints_b[match.queryIdx].pt for match in good]).reshape(-1, 1, 2)
    target = np.float32([keypoints_a[match.trainIdx].pt for match in good]).reshape(-1, 1, 2)
    homography, mask = cv2.findHomography(
        source, target, cv2.RANSAC, opts.ransac_threshold
    )

    if homography is None or mask is None:
        return (
            PairQuality(
                index=index,
                matches=len(good),
                inliers=0,
                inlier_ratio=0.0,
                overlap_ratio=0.0,
                reprojection_error=0.0,
                ok=False,
                reason_code="homography_failed",
                reason_message=f"第 {index - 1} 张与第 {index} 张无法计算稳定的透视变换",
            ),
            None,
            _draw_pair_visual(gray_a, keypoints_a, gray_b, keypoints_b, good, None),
        )

    inlier_mask = mask.ravel().astype(bool)
    inliers = int(inlier_mask.sum())
    inlier_ratio = inliers / len(good) if good else 0.0
    visual = _draw_pair_visual(
        gray_a, keypoints_a, gray_b, keypoints_b, good, inlier_mask
    )

    if inliers < opts.min_inliers or inlier_ratio < opts.min_inlier_ratio:
        return (
            PairQuality(
                index=index,
                matches=len(good),
                inliers=inliers,
                inlier_ratio=inlier_ratio,
                overlap_ratio=0.0,
                reprojection_error=0.0,
                ok=False,
                reason_code="geometry_inconsistent",
                reason_message=(
                    f"第 {index - 1} 张与第 {index} 张内点 {inliers} 个"
                    f"（{inlier_ratio:.0%}），未达到内点 ≥{opts.min_inliers} 个"
                    f"且比例 ≥{opts.min_inlier_ratio:.0%} 的要求；"
                    "可能是重复纹理、跳拍或翻面，请确认相邻两张拍到同一区域"
                ),
            ),
            None,
            visual,
        )

    geometry_ok, geometry_reason = _validate_homography(
        homography, (gray_b.shape[1], gray_b.shape[0]), (gray_a.shape[1], gray_a.shape[0])
    )
    if not geometry_ok:
        return (
            PairQuality(
                index=index,
                matches=len(good),
                inliers=inliers,
                inlier_ratio=inlier_ratio,
                overlap_ratio=0.0,
                reprojection_error=0.0,
                ok=False,
                reason_code="geometry_inconsistent",
                reason_message=f"第 {index - 1} 张与第 {index} 张几何关系异常: {geometry_reason}",
            ),
            None,
            visual,
        )

    overlap = _overlap_ratio(
        homography, (gray_b.shape[1], gray_b.shape[0]), (gray_a.shape[1], gray_a.shape[0])
    )
    error = _reprojection_error(homography, source[inlier_mask], target[inlier_mask])

    if overlap < opts.min_overlap_ratio:
        return (
            PairQuality(
                index=index,
                matches=len(good),
                inliers=inliers,
                inlier_ratio=inlier_ratio,
                overlap_ratio=overlap,
                reprojection_error=error,
                ok=False,
                reason_code="overlap_insufficient",
                reason_message=(
                    f"第 {index - 1} 张与第 {index} 张重叠约 {overlap:.0%}，"
                    f"低于 {opts.min_overlap_ratio:.0%}"
                ),
            ),
            None,
            visual,
        )

    stats = _overlap_stats(gray_a, gray_b, homography)
    if stats.exposure_delta > opts.max_exposure_delta:
        return (
            PairQuality(
                index=index,
                matches=len(good),
                inliers=inliers,
                inlier_ratio=inlier_ratio,
                overlap_ratio=overlap,
                reprojection_error=error,
                ok=False,
                exposure_delta=stats.exposure_delta,
                overlap_correlation=stats.correlation,
                reason_code="exposure_mismatch",
                reason_message=(
                    f"第 {index - 1} 张与第 {index} 张重叠区域亮度差 "
                    f"{stats.exposure_delta:.1f} 过大，请固定曝光后重新拍摄"
                ),
            ),
            None,
            visual,
        )

    # 低纹理板的内点比例天然偏低；用重叠区域的相关性补一道独立校验，
    # 避免放宽内点门槛后接受错误的重复纹理配准。
    if stats.correlation < opts.min_overlap_correlation:
        return (
            PairQuality(
                index=index,
                matches=len(good),
                inliers=inliers,
                inlier_ratio=inlier_ratio,
                overlap_ratio=overlap,
                reprojection_error=error,
                ok=False,
                exposure_delta=stats.exposure_delta,
                overlap_correlation=stats.correlation,
                reason_code="overlap_mismatch",
                reason_message=(
                    f"第 {index - 1} 张与第 {index} 张重叠区域纹理相关性仅 "
                    f"{stats.correlation:.2f}，配准结果不可信，请确认重叠区域是否拍全"
                ),
            ),
            None,
            visual,
        )

    if error > opts.max_reprojection_error:
        return (
            PairQuality(
                index=index,
                matches=len(good),
                inliers=inliers,
                inlier_ratio=inlier_ratio,
                overlap_ratio=overlap,
                reprojection_error=error,
                ok=False,
                exposure_delta=stats.exposure_delta,
                overlap_correlation=stats.correlation,
                reason_code="geometry_inconsistent",
                reason_message=(
                    f"第 {index - 1} 张与第 {index} 张重投影误差 {error:.2f}px 过大"
                ),
            ),
            None,
            visual,
        )

    return (
        PairQuality(
            index=index,
            matches=len(good),
            inliers=inliers,
            inlier_ratio=inlier_ratio,
            overlap_ratio=overlap,
            reprojection_error=error,
            ok=True,
            exposure_delta=stats.exposure_delta,
            overlap_correlation=stats.correlation,
        ),
        homography,
        visual,
    )


def _feature_homography_to_full(
    homography: np.ndarray,
    previous: _PreparedFrame,
    current: _PreparedFrame,
) -> np.ndarray:
    """把特征尺度上的 b→a 单应矩阵换算到原始分辨率。"""

    scale_previous_inv = np.array(
        [
            [1.0 / previous.scale_x, 0.0, 0.0],
            [0.0, 1.0 / previous.scale_y, 0.0],
            [0.0, 0.0, 1.0],
        ]
    )
    scale_current = np.array(
        [
            [current.scale_x, 0.0, 0.0],
            [0.0, current.scale_y, 0.0],
            [0.0, 0.0, 1.0],
        ]
    )
    full = scale_previous_inv @ homography @ scale_current
    return full / full[2, 2]


def _validate_homography(
    homography: np.ndarray,
    source_shape: tuple[int, int],
    target_shape: tuple[int, int],
) -> tuple[bool, str]:
    if not np.all(np.isfinite(homography)):
        return False, "矩阵包含非法数值"
    if abs(float(np.linalg.det(homography))) < 1e-9:
        return False, "矩阵不可逆"
    if float(np.linalg.det(homography[:2, :2])) <= 0:
        return False, "疑似镜像或翻转"

    source_width, source_height = source_shape
    target_width, target_height = target_shape
    max_dimension = max(source_width, source_height, target_width, target_height)
    if (
        abs(homography[2, 0]) * max_dimension > 0.5
        or abs(homography[2, 1]) * max_dimension > 0.5
    ):
        return False, "透视畸变过大"

    corners = np.float32(
        [[0, 0], [source_width, 0], [source_width, source_height], [0, source_height]]
    ).reshape(-1, 1, 2)
    transformed = cv2.perspectiveTransform(corners, homography).reshape(-1, 2)
    if not np.all(np.isfinite(transformed)):
        return False, "变换后坐标非法"

    area = abs(float(cv2.contourArea(transformed)))
    original_area = float(source_width * source_height)
    if original_area <= 0 or area <= 0:
        return False, "变换后面积非法"
    ratio = area / original_area
    if ratio < 0.2 or ratio > 5.0:
        return False, "变换后尺度异常"

    center = transformed.mean(axis=0)
    target_center = np.array([target_width / 2.0, target_height / 2.0])
    if float(np.linalg.norm(center - target_center)) > 2.0 * max(target_width, target_height):
        return False, "变换位移过大"

    return True, ""


def _overlap_ratio(
    homography: np.ndarray,
    source_shape: tuple[int, int],
    target_shape: tuple[int, int],
) -> float:
    source_width, source_height = source_shape
    target_width, target_height = target_shape
    source_rect = np.float32(
        [[0, 0], [source_width, 0], [source_width, source_height], [0, source_height]]
    )
    target_rect = np.float32(
        [[0, 0], [target_width, 0], [target_width, target_height], [0, target_height]]
    )
    transformed = cv2.perspectiveTransform(
        source_rect.reshape(-1, 1, 2), homography
    ).reshape(-1, 2)
    intersection, _ = cv2.intersectConvexConvex(target_rect, transformed)
    source_area = abs(float(cv2.contourArea(transformed)))
    target_area = float(target_width * target_height)
    denominator = max(1.0, min(source_area, target_area))
    return min(1.0, max(0.0, float(intersection) / denominator))


def _reprojection_error(
    homography: np.ndarray, source: np.ndarray, target: np.ndarray
) -> float:
    if len(source) == 0:
        return 0.0
    projected = cv2.perspectiveTransform(source.reshape(-1, 1, 2), homography).reshape(-1, 2)
    return float(np.linalg.norm(projected - target.reshape(-1, 2), axis=1).mean())


def _overlap_stats(
    gray_a: np.ndarray, gray_b: np.ndarray, homography: np.ndarray
) -> _OverlapStats:
    """统计重叠区域的亮度差与纹理相关性。

    相关性是零均值归一化互相关，对曝光差异不敏感，只反映结构是否对齐；
    低纹理板特征点少、内点比例低，但正确配准的重叠区域仍有明显相关性。
    """

    height, width = gray_a.shape[:2]
    warped_b = cv2.warpPerspective(
        gray_b,
        homography,
        (width, height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    mask = cv2.warpPerspective(
        np.full(gray_b.shape[:2], 255, dtype=np.uint8),
        homography,
        (width, height),
        flags=cv2.INTER_NEAREST,
    )
    eroded = cv2.erode(mask, np.ones((5, 5), dtype=np.uint8))
    if not np.any(eroded > 0):
        eroded = mask
    valid = eroded > 0
    if not np.any(valid):
        return _OverlapStats(exposure_delta=0.0, correlation=0.0)

    samples_a = gray_a[valid].astype(np.float32)
    samples_b = warped_b[valid].astype(np.float32)
    exposure_delta = abs(float(samples_a.mean()) - float(samples_b.mean()))
    return _OverlapStats(
        exposure_delta=exposure_delta,
        correlation=_correlation(samples_a, samples_b),
    )


def _correlation(samples_a: np.ndarray, samples_b: np.ndarray) -> float:
    if samples_a.size < 100:
        return 0.0
    centered_a = samples_a - samples_a.mean()
    centered_b = samples_b - samples_b.mean()
    denominator = float(np.linalg.norm(centered_a) * np.linalg.norm(centered_b))
    if denominator <= 1e-6:
        return 0.0
    return float(np.clip(np.dot(centered_a, centered_b) / denominator, -1.0, 1.0))


def _draw_pair_visual(
    gray_a: np.ndarray,
    keypoints_a: Sequence[cv2.KeyPoint],
    gray_b: np.ndarray,
    keypoints_b: Sequence[cv2.KeyPoint],
    matches: Sequence[cv2.DMatch],
    inlier_mask: np.ndarray | None,
) -> np.ndarray:
    mask = None
    if inlier_mask is not None:
        mask = inlier_mask.astype(np.uint8).ravel().tolist()
    visual = cv2.drawMatches(
        gray_b,
        list(keypoints_b),
        gray_a,
        list(keypoints_a),
        list(matches),
        None,
        matchColor=(0, 220, 0),
        singlePointColor=(0, 0, 255),
        matchesMask=mask,
        flags=cv2.DrawMatchesFlags_NOT_DRAW_SINGLE_POINTS,
    )
    return _limit_width(visual, 1600)


def _frames_diagnostic(
    prepared_frames: Sequence[np.ndarray], quality: Sequence[FrameQuality]
) -> np.ndarray | None:
    if not quality:
        return None
    tiles: list[np.ndarray] = []
    for item in quality:
        if item.index < len(prepared_frames):
            frame = prepared_frames[item.index]
        else:
            frame = np.full((240, 320, 3), 40, dtype=np.uint8)
        tile = _resize_height(to_bgr(frame, convert_non_uint8=True), 240)
        cv2.putText(
            tile,
            f"#{item.index} blur={item.blur_variance:.0f} mean={item.mean_brightness:.0f}",
            (6, 20),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (0, 255, 255),
            1,
            cv2.LINE_AA,
        )
        tiles.append(tile)
    if not tiles:
        return None
    height = max(tile.shape[0] for tile in tiles)
    width = sum(tile.shape[1] for tile in tiles)
    canvas = np.zeros((height, width, 3), dtype=np.uint8)
    x = 0
    for tile in tiles:
        canvas[: tile.shape[0], x : x + tile.shape[1]] = tile
        x += tile.shape[1]
    return _limit_width(canvas, 1600)


def _failure(
    *,
    code: str,
    reason: str,
    message: str,
    frame_quality: list[FrameQuality],
    pairs: list[PairQuality],
    diagnostic: np.ndarray | None = None,
) -> StitchResult:
    return StitchResult(
        image=None,
        diagnostic_image=diagnostic,
        quality=StitchQuality(
            passed=False,
            score=None,
            warnings=[],
            failure_code=code,
            failure_reason=reason,
            failure_message=message,
            coverage_ratio=None,
            frames=frame_quality,
            pairs=pairs,
        ),
        scale=1.0,
    )


def _resize_for_features(
    frame: np.ndarray, max_dimension: int
) -> tuple[np.ndarray, float, float]:
    height, width = frame.shape[:2]
    longest = max(height, width)
    if longest <= max_dimension:
        return frame, 1.0, 1.0
    scale = max_dimension / longest
    new_width = max(1, int(round(width * scale)))
    new_height = max(1, int(round(height * scale)))
    resized = cv2.resize(frame, (new_width, new_height), interpolation=cv2.INTER_AREA)
    return resized, new_width / width, new_height / height


def _resize_height(frame: np.ndarray, target_height: int) -> np.ndarray:
    height, width = frame.shape[:2]
    scale = target_height / height
    return cv2.resize(
        frame,
        (max(1, int(round(width * scale))), target_height),
        interpolation=cv2.INTER_AREA,
    )


def _limit_width(frame: np.ndarray, max_width: int) -> np.ndarray:
    height, width = frame.shape[:2]
    if width <= max_width:
        return frame
    scale = max_width / width
    return cv2.resize(
        frame,
        (max_width, max(1, int(round(height * scale)))),
        interpolation=cv2.INTER_AREA,
    )


def _exposure_gain(reference: float, current: float) -> float:
    if current <= 1e-3:
        return 1.0
    return min(1.25, max(0.8, reference / current))
