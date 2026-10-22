from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from backend.vision.image_ops import to_bgr

logger = logging.getLogger(__name__)

FailureCode = str

CODE_INVALID_IMAGE = "align_invalid_image"
CODE_INSUFFICIENT_FEATURES = "align_insufficient_features"
CODE_TOO_FEW_MATCHES = "align_too_few_matches"
CODE_HOMOGRAPHY_FAILED = "align_homography_failed"
CODE_UNSTABLE_MATCHES = "align_unstable_matches"
CODE_NO_OVERLAP = "align_no_overlap"


@dataclass(frozen=True, slots=True)
class AlignOptions:
    """测试图对齐到标准图的参数。

    特征在缩放副本上提取以控制耗时，单应矩阵会换算回原图分辨率后再做透视变换，
    因此输出始终与标准图同尺寸且保留测试图原始细节。
    """

    max_working_dimension: int = 2000
    sift_features: int = 5000
    lowe_ratio: float = 0.7
    min_matches: int = 15
    min_inlier_ratio: float = 0.30
    ransac_threshold: float = 5.0
    # 变换后的测试图与标准图的重叠面积至少占标准图的比例。
    min_overlap_ratio: float = 0.05


@dataclass(frozen=True, slots=True)
class ReferenceFeatures:
    """标准图特征。可在同一标准图上复用于多张待测图，避免重复检测 SIFT。

    特征在缩放副本上提取，``scale`` 与 ``image_shape`` 用于确认缓存与当前
    参考图、对齐参数一致；不一致时调用方应重新提取，而不是硬用旧特征。
    """

    image_shape: tuple[int, int]
    keypoints: tuple[cv2.KeyPoint, ...]
    descriptors: np.ndarray
    scale: float
    max_working_dimension: int
    sift_features: int

    def matches(self, options: "AlignOptions", image_shape: tuple[int, int]) -> bool:
        return (
            self.image_shape == image_shape
            and self.max_working_dimension == options.max_working_dimension
            and self.sift_features == options.sift_features
        )


@dataclass(slots=True)
class AlignQuality:
    passed: bool
    matches: int
    inliers: int
    inlier_ratio: float
    reprojection_error: float | None
    overlap_ratio: float | None
    failure_code: FailureCode | None = None
    failure_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "matches": self.matches,
            "inliers": self.inliers,
            "inlier_ratio": self.inlier_ratio,
            "reprojection_error": self.reprojection_error,
            "overlap_ratio": self.overlap_ratio,
            "failure_code": self.failure_code,
            "failure_message": self.failure_message,
        }


@dataclass(slots=True)
class AlignResult:
    """对齐结果。失败时 ``image`` 与 ``homography`` 均为 ``None``。"""

    image: np.ndarray | None
    homography: np.ndarray | None
    quality: AlignQuality


def extract_reference_features(
    reference: np.ndarray | None,
    options: AlignOptions | None = None,
) -> ReferenceFeatures | None:
    """提取标准图 SIFT 特征，供多次对齐复用；图像不可用或无特征时返回 ``None``。"""

    reference_bgr = to_bgr(reference)
    if reference_bgr is None:
        return None
    opts = options or AlignOptions()
    scaled, scale = _resize_for_features(reference_bgr, opts.max_working_dimension)
    keypoints, descriptors = _detect_features(scaled, opts.sift_features)
    if descriptors is None:
        return None
    return ReferenceFeatures(
        image_shape=reference_bgr.shape[:2],
        keypoints=tuple(keypoints),
        descriptors=descriptors,
        scale=scale,
        max_working_dimension=opts.max_working_dimension,
        sift_features=opts.sift_features,
    )


def align_to_reference(
    reference: np.ndarray,
    moving: np.ndarray,
    options: AlignOptions | None = None,
    *,
    reference_features: ReferenceFeatures | None = None,
) -> AlignResult:
    """把 ``moving`` 透视变换到 ``reference`` 的坐标系。

    ``reference`` 通常是套件的标准图，``moving`` 是拼接并提取后的待测图。
    成功时返回与标准图同高宽的对齐图，供 ``RegionEvaluator`` 在统一坐标系下比较。
    ``reference_features`` 是 ``extract_reference_features`` 的缓存结果；
    参数或参考图尺寸不一致时会被忽略并重新提取。
    """

    opts = options or AlignOptions()

    reference_bgr = to_bgr(reference)
    moving_bgr = to_bgr(moving)
    for name, image in (("标准图", reference_bgr), ("待测图", moving_bgr)):
        if image is None:
            return _failure(
                CODE_INVALID_IMAGE,
                f"{name}不可用：需要非空、uint8、通道数为 1/3/4 的图像。",
            )

    reference_shape = reference_bgr.shape[:2]
    if reference_features is not None and reference_features.matches(opts, reference_shape):
        keypoints_ref = reference_features.keypoints
        descriptors_ref: np.ndarray | None = reference_features.descriptors
        reference_scale = reference_features.scale
    else:
        if reference_features is not None:
            logger.debug("标准图特征缓存与当前参数/尺寸不一致，重新提取")
        reference_scaled, reference_scale = _resize_for_features(
            reference_bgr, opts.max_working_dimension
        )
        keypoints_ref, descriptors_ref = _detect_features(
            reference_scaled, opts.sift_features
        )

    moving_scaled, moving_scale = _resize_for_features(moving_bgr, opts.max_working_dimension)
    keypoints_mov, descriptors_mov = _detect_features(moving_scaled, opts.sift_features)
    if descriptors_ref is None or descriptors_mov is None:
        return _failure(CODE_INSUFFICIENT_FEATURES, "图像特征点过少，无法进行对齐。")

    matches = _match_features(descriptors_ref, descriptors_mov, opts.lowe_ratio)
    if len(matches) < opts.min_matches:
        return _failure(
            CODE_TOO_FEW_MATCHES,
            f"对齐失败：匹配点不足，找到 {len(matches)} 个，至少需要 {opts.min_matches} 个。",
            matches=len(matches),
        )

    reference_points = np.float32([keypoints_ref[m.queryIdx].pt for m in matches]).reshape(-1, 1, 2)
    moving_points = np.float32([keypoints_mov[m.trainIdx].pt for m in matches]).reshape(-1, 1, 2)

    homography, inlier_mask = _find_homography(
        moving_points, reference_points, opts.ransac_threshold
    )
    if homography is None:
        return _failure(
            CODE_HOMOGRAPHY_FAILED,
            "无法计算透视变换矩阵，对齐失败。",
            matches=len(matches),
        )

    inlier_mask = inlier_mask.ravel().astype(bool)
    inliers = int(inlier_mask.sum())
    inlier_ratio = inliers / len(matches)
    if inliers < 4 or inlier_ratio < opts.min_inlier_ratio:
        return _failure(
            CODE_UNSTABLE_MATCHES,
            f"对齐失败：内点比例过低（{inliers}/{len(matches)}），匹配结果不稳定。",
            matches=len(matches),
            inliers=inliers,
            inlier_ratio=inlier_ratio,
        )

    # 单应矩阵在缩放坐标系中求解，换算回原图后再作用于原始待测图。
    homography_full = _rescale_homography(homography, moving_scale, reference_scale)

    reference_height, reference_width = reference_bgr.shape[:2]
    overlap_ratio = _overlap_ratio(moving_bgr.shape[:2], homography_full, (reference_width, reference_height))
    if overlap_ratio < opts.min_overlap_ratio:
        return _failure(
            CODE_NO_OVERLAP,
            f"对齐失败：变换后与标准图的重叠区域过小（{overlap_ratio:.1%}）。",
            matches=len(matches),
            inliers=inliers,
            inlier_ratio=inlier_ratio,
            overlap_ratio=overlap_ratio,
        )

    aligned = cv2.warpPerspective(
        moving_bgr,
        homography_full,
        (reference_width, reference_height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0),
    )

    reprojection_error = _reprojection_error(
        moving_points[inlier_mask],
        reference_points[inlier_mask],
        homography,
    )

    logger.info(
        "对齐完成：matches=%d inliers=%d ratio=%.2f overlap=%.2f error=%.2f",
        len(matches),
        inliers,
        inlier_ratio,
        overlap_ratio,
        reprojection_error,
    )

    return AlignResult(
        image=aligned,
        homography=homography_full,
        quality=AlignQuality(
            passed=True,
            matches=len(matches),
            inliers=inliers,
            inlier_ratio=round(inlier_ratio, 4),
            reprojection_error=round(reprojection_error, 3),
            overlap_ratio=round(overlap_ratio, 4),
        ),
    )


def build_overlay(reference: np.ndarray, aligned: np.ndarray) -> np.ndarray:
    """生成双色叠加图，用于人工核对对齐效果。

    标准图映射到蓝色通道、对齐图映射到绿色通道，错位会显示为蓝/绿色边缘。
    """

    reference_bgr = to_bgr(reference)
    aligned_bgr = to_bgr(aligned)
    if reference_bgr is None or aligned_bgr is None:
        raise ValueError("叠加图需要两张可用的 BGR 图像。")
    if reference_bgr.shape[:2] != aligned_bgr.shape[:2]:
        raise ValueError(
            f"叠加图尺寸必须一致：{reference_bgr.shape[:2]} != {aligned_bgr.shape[:2]}"
        )

    overlay = np.zeros_like(reference_bgr)
    overlay[:, :, 0] = cv2.cvtColor(reference_bgr, cv2.COLOR_BGR2GRAY)
    overlay[:, :, 1] = cv2.cvtColor(aligned_bgr, cv2.COLOR_BGR2GRAY)
    return overlay


def _resize_for_features(image: np.ndarray, max_dimension: int) -> tuple[np.ndarray, float]:
    """缩放供特征提取使用的副本，并返回缩放比例（原图坐标 × scale = 副本坐标）。"""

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


def _detect_features(
    image: np.ndarray, max_features: int
) -> tuple[list[cv2.KeyPoint], np.ndarray | None]:
    """提取 SIFT 特征。对比度均衡与亮度归一化能减轻两次拍摄的曝光差异。"""

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = cv2.normalize(
        clahe.apply(gray), None, alpha=0, beta=255, norm_type=cv2.NORM_MINMAX, dtype=cv2.CV_8U
    )
    sift = cv2.SIFT_create(nfeatures=max_features)
    return sift.detectAndCompute(enhanced, None)


def _match_features(
    descriptors_ref: np.ndarray, descriptors_mov: np.ndarray, lowe_ratio: float
) -> list[cv2.DMatch]:
    """Lowe ratio 筛选后的稳健匹配。"""

    index_params = {"algorithm": 1, "trees": 5}
    search_params = {"checks": 50}
    matcher = cv2.FlannBasedMatcher(index_params, search_params)
    try:
        pairs = matcher.knnMatch(descriptors_ref, descriptors_mov, k=2)
    except cv2.error:
        return []
    return [
        pair[0]
        for pair in pairs
        if len(pair) == 2 and pair[0].distance < lowe_ratio * pair[1].distance
    ]


def _find_homography(
    source_points: np.ndarray, target_points: np.ndarray, ransac_threshold: float
) -> tuple[np.ndarray | None, np.ndarray | None]:
    """求解把 source 映射到 target 的单应矩阵，失败时返回 ``(None, None)``。"""

    try:
        homography, mask = cv2.findHomography(
            source_points, target_points, cv2.RANSAC, ransac_threshold
        )
    except cv2.error:
        return None, None
    if homography is None or mask is None:
        return None, None
    if not np.all(np.isfinite(homography)):
        return None, None
    return homography, mask


def _rescale_homography(homography: np.ndarray, moving_scale: float, reference_scale: float) -> np.ndarray:
    """把缩放坐标系下的单应矩阵换算到原图坐标。

    ``moving_scale`` / ``reference_scale`` 是原图 → 特征副本的缩放比例。
    """

    to_scaled = np.diag([moving_scale, moving_scale, 1.0])
    from_scaled = np.diag([1.0 / reference_scale, 1.0 / reference_scale, 1.0])
    rescaled = from_scaled @ homography @ to_scaled
    return rescaled / np.linalg.norm(rescaled)


def _overlap_ratio(
    moving_shape: tuple[int, int], homography: np.ndarray, reference_size: tuple[int, int]
) -> float:
    """变换后的待测图与标准图的重叠面积占标准图面积的比例。"""

    moving_height, moving_width = moving_shape
    reference_width, reference_height = reference_size
    corners = np.float32(
        [[0, 0], [moving_width, 0], [moving_width, moving_height], [0, moving_height]]
    ).reshape(-1, 1, 2)
    projected = cv2.perspectiveTransform(corners, homography)
    if projected is None or not np.all(np.isfinite(projected)):
        return 0.0

    projected_points = projected.reshape(-1, 2).astype(np.float64)
    # 近似恒等变换会把边界坐标算成 -1e-13 这类浮点误差，而 OpenCV 的
    # intersectConvexConvex 在这类输入上会明显少算交叠面积。先把贴近边界的
    # 坐标吸附到 0 或参考图宽高，再求交集。
    epsilon = 1e-9 * max(reference_width, reference_height)
    for axis, bound in enumerate((reference_width, reference_height)):
        column = projected_points[:, axis]
        column[np.abs(column) < epsilon] = 0.0
        column[np.abs(column - bound) < epsilon] = bound

    reference_quad = np.float32(
        [[0, 0], [reference_width, 0], [reference_width, reference_height], [0, reference_height]]
    )
    try:
        intersection_area, _ = cv2.intersectConvexConvex(
            projected_points.astype(np.float32), reference_quad
        )
    except cv2.error:
        return 0.0
    reference_area = float(reference_width * reference_height)
    if reference_area <= 0:
        return 0.0
    return float(min(1.0, max(0.0, intersection_area / reference_area)))


def _reprojection_error(
    source_points: np.ndarray, target_points: np.ndarray, homography: np.ndarray
) -> float:
    """内点在缩放坐标系下的平均重投影误差（像素）。"""

    transformed = cv2.perspectiveTransform(source_points, homography)
    distances = np.linalg.norm(transformed.reshape(-1, 2) - target_points.reshape(-1, 2), axis=1)
    return float(np.mean(distances))


def _failure(
    code: FailureCode,
    message: str,
    *,
    matches: int = 0,
    inliers: int = 0,
    inlier_ratio: float = 0.0,
    overlap_ratio: float | None = None,
) -> AlignResult:
    logger.warning("对齐失败：%s - %s", code, message)
    return AlignResult(
        image=None,
        homography=None,
        quality=AlignQuality(
            passed=False,
            matches=matches,
            inliers=inliers,
            inlier_ratio=round(inlier_ratio, 4),
            reprojection_error=None,
            overlap_ratio=overlap_ratio,
            failure_code=code,
            failure_message=message,
        ),
    )
