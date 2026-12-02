from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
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

# 内点比例刚过通过线、尚未到稳定线时给出的告警码，用于触发人工复核。
WARNING_MARGINAL_STABILITY = "align_marginally_stable"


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
    min_inlier_ratio: float = 0.25
    # 内点比例达到 ``min_inlier_ratio`` 但低于该值时仍判通过，只是要求人工复核。
    # 实测同一块板重拍 0.79~0.90、同型号不同板 0.26~0.30，取中间偏保守的 0.55。
    # 通过线取 0.25 压在同型号不同板实测下沿（多次运行取最优后 0.2632~0.3041）：
    # 跨板是该产品的核心场景，0.30 会把真实可用样本挡在门外；放行后必然低于
    # 稳定线 0.55，因此这类结果一律带 ``align_marginally_stable`` 复核要求。
    review_inlier_ratio: float = 0.55
    # 首次匹配 + RANSAC 的轮数。2026-11-30 从 3 改为 1：单轮内点 0.636→0.633
    # 几乎不变，对齐耗时从 0.67s 降到 0.47s。
    # 随机性来自 FLANN 的 KD-tree 索引而不是 RANSAC：在同一组匹配点上连续调用
    # ``findHomography`` 结果完全一致，而重复匹配时匹配点数和内点比例都会漂
    # （实测同一对图 matches 163~187、ratio 0.2652~0.2955）。
    stability_runs: int = 1
    # 首次结果的内点比例低于 ``retry_inlier_ratio`` 时，再补跑 ``retry_runs`` 轮
    # 取最优，兜住个别不稳定的图；否则只跑一次。0 表示关闭重试。
    retry_runs: int = 3
    retry_inlier_ratio: float = 0.45
    ransac_threshold: float = 5.0
    # 变换后的测试图与标准图的重叠面积至少占标准图的比例。
    min_overlap_ratio: float = 0.05
    # SIFT 内点偏低时用 ECC 精修平移/旋转，兜住弱纹理或光照差异大的图；
    # 内点本来就高（>=触发线）的图不跑，避免破坏稳定对齐。
    ecc_refine: bool = True
    ecc_trigger_inlier_ratio: float = 0.70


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
    # 稳定性相关的告警（例如内点比例落在通过线与稳定线之间），由调用方
    # 并入 quality.warnings 后统一走人工复核判定。
    warnings: list[dict[str, str]] = field(default_factory=list)
    stability_runs: int = 1
    inlier_ratio_min: float | None = None
    inlier_ratio_max: float | None = None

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
            "warnings": self.warnings,
            "stability_runs": self.stability_runs,
            "inlier_ratio_min": self.inlier_ratio_min,
            "inlier_ratio_max": self.inlier_ratio_max,
        }


@dataclass(frozen=True, slots=True)
class _SolveAttempt:
    """一次完整「匹配 + RANSAC」的结果，用于多次运行取中位数。"""

    homography: np.ndarray
    inlier_mask: np.ndarray
    moving_points: np.ndarray
    reference_points: np.ndarray
    matches: int
    inliers: int
    inlier_ratio: float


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

    attempts, last_matches = _solve_repeatedly(
        keypoints_ref,
        keypoints_mov,
        descriptors_ref,
        descriptors_mov,
        opts,
    )
    # 首次内点偏低时补跑完整轮次，取最优；内点够高只跑一次（默认 1 轮）。
    if (
        opts.retry_runs > opts.stability_runs
        and (
            not attempts
            or max(attempt.inlier_ratio for attempt in attempts)
            < opts.retry_inlier_ratio
        )
    ):
        retry_options = replace(opts, stability_runs=opts.retry_runs)
        more_attempts, more_matches = _solve_repeatedly(
            keypoints_ref,
            keypoints_mov,
            descriptors_ref,
            descriptors_mov,
            retry_options,
        )
        attempts.extend(more_attempts)
        last_matches = max(last_matches, more_matches)
    if not attempts:
        if last_matches < opts.min_matches:
            return _failure(
                CODE_TOO_FEW_MATCHES,
                f"对齐失败：匹配点不足，找到 {last_matches} 个，"
                f"至少需要 {opts.min_matches} 个。",
                matches=last_matches,
                stability_runs=max(1, opts.stability_runs),
            )
        return _failure(
            CODE_HOMOGRAPHY_FAILED,
            "无法计算透视变换矩阵，对齐失败。",
            matches=last_matches,
            stability_runs=max(1, opts.stability_runs),
        )

    # 多次运行取内点比例最高的那一次：FLANN 的随机索引会让单次匹配漏掉部分
    # 正确匹配，取最优能把「本来能对齐、只是这次匹配没抽到」的情况救回来。
    # 代价是边缘样本更容易越过阈值，因此未达稳定线的结果一律加复核告警。
    selected = max(attempts, key=lambda attempt: attempt.inlier_ratio)
    homography = selected.homography
    inlier_mask = selected.inlier_mask
    moving_points = selected.moving_points
    reference_points = selected.reference_points
    inliers = selected.inliers
    inlier_ratio = selected.inlier_ratio
    match_count = selected.matches
    ratio_min = min(attempt.inlier_ratio for attempt in attempts)
    ratio_max = max(attempt.inlier_ratio for attempt in attempts)

    if inliers < 4 or inlier_ratio < opts.min_inlier_ratio:
        # 低分辨率兜底：标准图是 720p 摄像头图时，放大到 1774 后细节模糊，
        # 与手机 4K 待测图的 SIFT 特征差异大，大尺寸下匹配点很少；
        # 两边缩到 960/640 再匹配，清晰度差异被抹平，内点比例反而更高。
        # 命中后结果仍带 review 告警（内点低于稳定线），由人工复核兜底。
        for dim in (960, 640):
            if opts.max_working_dimension <= dim:
                continue
            retry = align_to_reference(
                reference_bgr,
                moving_bgr,
                replace(opts, max_working_dimension=dim),
            )
            if retry.quality.passed:
                logger.info(
                    "大尺寸对齐失败（%s/%s），降到 %spx 后通过（内点 %.3f）",
                    inliers,
                    match_count,
                    dim,
                    retry.quality.inlier_ratio,
                )
                return retry
        return _failure(
            CODE_UNSTABLE_MATCHES,
            f"对齐失败：内点比例过低（{inliers}/{match_count}），匹配结果不稳定。",
            matches=match_count,
            inliers=inliers,
            inlier_ratio=inlier_ratio,
            stability_runs=len(attempts),
            inlier_ratio_min=ratio_min,
            inlier_ratio_max=ratio_max,
        )

    # 单应矩阵在缩放坐标系中求解，换算回原图后再作用于原始待测图。
    homography_full = _rescale_homography(homography, moving_scale, reference_scale)

    reference_height, reference_width = reference_bgr.shape[:2]
    overlap_ratio = _overlap_ratio(moving_bgr.shape[:2], homography_full, (reference_width, reference_height))
    if overlap_ratio < opts.min_overlap_ratio:
        return _failure(
            CODE_NO_OVERLAP,
            f"对齐失败：变换后与标准图的重叠区域过小（{overlap_ratio:.1%}）。",
            matches=match_count,
            inliers=inliers,
            inlier_ratio=inlier_ratio,
            overlap_ratio=overlap_ratio,
            stability_runs=len(attempts),
            inlier_ratio_min=ratio_min,
            inlier_ratio_max=ratio_max,
        )

    aligned = cv2.warpPerspective(
        moving_bgr,
        homography_full,
        (reference_width, reference_height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0),
    )
    if opts.ecc_refine and inlier_ratio < opts.ecc_trigger_inlier_ratio:
        aligned = _ecc_refine(reference_bgr, aligned)

    reprojection_error = _reprojection_error(
        moving_points[inlier_mask],
        reference_points[inlier_mask],
        homography,
    )

    warnings: list[dict[str, str]] = []
    if inlier_ratio < opts.review_inlier_ratio:
        warnings.append(
            {
                "code": WARNING_MARGINAL_STABILITY,
                "message": (
                    f"对齐内点比例 {inlier_ratio:.4f} 已达到通过线 "
                    f"{opts.min_inlier_ratio:.2f}，但低于稳定线 "
                    f"{opts.review_inlier_ratio:.2f}，对齐与评估结果需要人工复核。"
                ),
            }
        )

    logger.info(
        "对齐完成：matches=%d inliers=%d ratio=%.2f runs=%d range=[%.2f, %.2f] "
        "overlap=%.2f error=%.2f",
        match_count,
        inliers,
        inlier_ratio,
        len(attempts),
        ratio_min,
        ratio_max,
        overlap_ratio,
        reprojection_error,
    )

    return AlignResult(
        image=aligned,
        homography=homography_full,
        quality=AlignQuality(
            passed=True,
            matches=match_count,
            inliers=inliers,
            inlier_ratio=round(inlier_ratio, 4),
            reprojection_error=round(reprojection_error, 3),
            overlap_ratio=round(overlap_ratio, 4),
            warnings=warnings,
            stability_runs=len(attempts),
            inlier_ratio_min=round(ratio_min, 4),
            inlier_ratio_max=round(ratio_max, 4),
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


def _ecc_refine(
    reference_bgr: np.ndarray, aligned_bgr: np.ndarray
) -> np.ndarray:
    """对已对齐的图做 ECC 平移/旋转精修；失败时原样返回。

    在降采样灰度上求解，再换算回原分辨率。ECC 对曝光差异敏感，先做
    CLAHE + 归一化；用欧氏变换（平移+旋转），不引入额外尺度自由度。
    """

    reference_gray = cv2.cvtColor(reference_bgr, cv2.COLOR_BGR2GRAY)
    moving_gray = cv2.cvtColor(aligned_bgr, cv2.COLOR_BGR2GRAY)
    height, width = reference_gray.shape[:2]
    longest = max(height, width)
    scale = 1200.0 / longest if longest > 1200 else 1.0
    if scale < 1.0:
        size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
        reference_gray = cv2.resize(
            reference_gray, size, interpolation=cv2.INTER_AREA
        )
        moving_gray = cv2.resize(
            moving_gray, size, interpolation=cv2.INTER_AREA
        )
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    reference_gray = clahe.apply(reference_gray)
    moving_gray = clahe.apply(moving_gray)
    warp = np.eye(2, 3, dtype=np.float32)
    criteria = (
        cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT,
        200,
        1e-5,
    )
    try:
        cv2.findTransformECC(
            reference_gray.astype(np.float32),
            moving_gray.astype(np.float32),
            warp,
            cv2.MOTION_EUCLIDEAN,
            criteria,
            None,
            5,
        )
    except cv2.error:
        logger.debug("ECC 精修失败，保留原对齐结果")
        return aligned_bgr

    scale_matrix = np.array(
        [[scale, 0.0, 0.0], [0.0, scale, 0.0], [0.0, 0.0, 1.0]]
    )
    warp_full = (
        np.linalg.inv(scale_matrix)
        @ np.vstack([warp, [0.0, 0.0, 1.0]])
        @ scale_matrix
    )
    return cv2.warpPerspective(
        aligned_bgr,
        warp_full,
        (width, height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )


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


def _solve_repeatedly(
    keypoints_ref: tuple[cv2.KeyPoint, ...],
    keypoints_mov: tuple[cv2.KeyPoint, ...],
    descriptors_ref: np.ndarray,
    descriptors_mov: np.ndarray,
    options: AlignOptions,
) -> tuple[list[_SolveAttempt], int]:
    """重复完整「匹配 + RANSAC」，返回有效尝试与观察到的最大匹配点数。

    随机性来自 FLANN 建索引时使用的 OpenCV 全局随机状态，同一对图重复匹配
    会得到不同的匹配点集合；RANSAC 在同一组匹配点上结果是确定的。所以这里
    重复的是整个匹配流程，而不是单次 ``findHomography``。
    """

    runs = max(1, options.stability_runs)
    attempts: list[_SolveAttempt] = []
    max_matches = 0
    for _ in range(runs):
        matches = _match_features(descriptors_ref, descriptors_mov, options.lowe_ratio)
        max_matches = max(max_matches, len(matches))
        if len(matches) < options.min_matches:
            continue
        reference_points = np.float32(
            [keypoints_ref[match.queryIdx].pt for match in matches]
        ).reshape(-1, 1, 2)
        moving_points = np.float32(
            [keypoints_mov[match.trainIdx].pt for match in matches]
        ).reshape(-1, 1, 2)
        homography, inlier_mask = _find_homography(
            moving_points, reference_points, options.ransac_threshold
        )
        if homography is None:
            continue
        mask = inlier_mask.ravel().astype(bool)
        inliers = int(mask.sum())
        attempts.append(
            _SolveAttempt(
                homography=homography,
                inlier_mask=mask,
                moving_points=moving_points,
                reference_points=reference_points,
                matches=len(matches),
                inliers=inliers,
                inlier_ratio=inliers / len(matches),
            )
        )
    return attempts, max_matches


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
    stability_runs: int = 1,
    inlier_ratio_min: float | None = None,
    inlier_ratio_max: float | None = None,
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
            stability_runs=stability_runs,
            inlier_ratio_min=(
                round(inlier_ratio_min, 4) if inlier_ratio_min is not None else None
            ),
            inlier_ratio_max=(
                round(inlier_ratio_max, 4) if inlier_ratio_max is not None else None
            ),
        ),
    )
