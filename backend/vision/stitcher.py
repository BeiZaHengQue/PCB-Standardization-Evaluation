from __future__ import annotations

import dataclasses
import logging
import math
import os
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass
from typing import Any, Callable, Iterable, Mapping, Sequence, TypeVar

import cv2
import numpy as np

from backend.vision.image_ops import to_bgr
from backend.vision.stitch_refine import bundle_adjust, refine_edges
from backend.vision.stitch_render import (
    SeamOptions,
    apply_seam_correction,
    photometric_gains,
    render,
    warp_frames,
)

logger = logging.getLogger(__name__)

# 归一化距离权重是 0..1，相差不超过该值的两帧视为处在同一条接缝上。
# 对应的实际宽度与画面尺寸相关（720p 约数像素），只用于柔化接缝、不参与配准。
_SEAM_BLEND_BAND = 0.02

# 帧对匹配和 SIFT 提取都能释放 GIL，线程池实测约 3–4 倍加速。
# 超过 8 个线程后受内存带宽限制收益趋缓，默认封顶 8。
_AUTO_MATCH_WORKERS = 8
# 弱连接告警最多逐条列出几对，避免长会话的告警列表过长。
_MAX_WEAK_PAIR_WARNINGS = 5
# 边验证：互查只抽内点中的一部分做反向匹配，歧义度直接复用主匹配的第二候选。
_MUTUAL_SAMPLE_LIMIT = 64
# 第二候选距离小于最佳距离的该倍数时视为歧义；Lowe ratio 0.7 已保证该比值 >1.43。
_AMBIGUITY_SECOND_RATIO = 1.6

_T = TypeVar("_T")
_R = TypeVar("_R")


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
    # 帧对图：相邻帧之外，按预测重叠率补充若干帧对，用强连接分摊长链误差。
    max_extra_edges_per_frame: int = 3
    # 非树边的闭环残差超过该值（原始像素）时告警，提示拼接可能存在错位。
    max_loop_residual: float = 8.0
    # 弱相邻帧对或参与生成树的帧对内点数低于该值时告警；0 表示关闭。
    # 实测 15–35 内点的帧对已能造成可见错位，40 作为预警线而不是失败线。
    weak_pair_inliers: int = 40
    # 帧对匹配线程数；0 表示按 CPU 自动选择（最多 8），1 表示串行。
    match_workers: int = 0
    # 三角形环闭合残差超过该值（原始像素）时，认为环内存在冲突边。
    max_cycle_residual: float = 8.0
    # 三角形内某条边的置信度低于最强边的该比例时，记一次冲突票。
    cycle_conflict_ratio: float = 0.3
    # 有冲突票的边在生成树排序中的权重乘数；1 表示不降权。
    cycle_conflict_penalty: float = 0.1
    # 是否让冲突票参与选路。默认关闭：先离线 A/B，确认不会误杀再默认开启。
    gate_conflicting_edges: bool = False
    # 高阶几何精修：ECC 边精修 + 全边平差。边数或帧数超过上限时跳过，
    # 避免长会话的平方级开销；跳过时仍使用原始单应与生成树。
    refine_geometry: bool = True
    max_refine_edges: int = 160
    max_bundle_frames: int = 24
    bundle_adjust_iterations: int = 20
    bundle_huber_px: float = 5.0
    bundle_outlier_px: float = 15.0
    # 接缝网格校正（mesh）：沿归属接缝用 ECC 量残余平移，平滑成每帧
    # 位移场后直接从原帧重采样。参数默认值来自真实会话实测。
    correct_seams: bool = True
    seam_cell: int = 16
    seam_tile: int = 48
    seam_stride: int = 24
    seam_min_correlation: float = 0.65
    seam_max_shift: float = 8.0
    seam_max_displacement: float = 6.0
    seam_field_sigma: float = 1.0
    # 渲染：先把各帧低频亮度对齐到融合基准，再按距离权重硬选。
    # 帧数×画布像素超过预算时回退到原来的逐帧硬选（避免大画布内存暴涨）。
    photometric_render: bool = True
    render_feather: int = 6
    photometric_sigma: float = 1.5
    max_render_frame_pixels: int = 256_000_000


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
    # 边验证指标：只对通过门槛的帧对计算，失败帧对保持 None。
    mutual_ratio: float | None = None
    ambiguity_ratio: float | None = None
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
    pair_graph: dict[str, Any] | None = None
    chain_residuals: list[dict[str, Any]] | None = None
    refinement: dict[str, Any] | None = None
    seam_correction: dict[str, Any] | None = None

    def to_dict(self, *, include_internal: bool = False) -> dict[str, Any]:
        quality = {
            "passed": self.passed,
            "score": self.score,
            "warnings": self.warnings,
            "max_chain_residual_px": _max_residual(self.chain_residuals),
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
                    "pair_graph": self.pair_graph,
                    "chain_residuals": _serialized_residuals(self.chain_residuals),
                    "refinement": self.refinement,
                    "seam_correction": self.seam_correction,
                }
            )
        return quality


@dataclass(slots=True)
class StitchResult:
    image: np.ndarray | None
    diagnostic_image: np.ndarray | None
    quality: StitchQuality
    scale: float


def _max_residual(
    residuals: Sequence[dict[str, Any]] | None,
) -> float | None:
    if not residuals:
        return None
    return round(max(float(item["residual_px"]) for item in residuals), 2)


def _serialized_residuals(
    residuals: Sequence[dict[str, Any]] | None,
) -> list[dict[str, Any]] | None:
    """闭环残差在内存里保留原始精度，落盘时统一保留两位小数。"""

    if residuals is None:
        return None
    return [
        {**item, "residual_px": round(float(item["residual_px"]), 2)}
        for item in residuals
    ]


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


@dataclass(frozen=True, slots=True, eq=False)
class _GraphEdge:
    """帧对图中的一条边；``homography`` 把 ``b`` 的坐标变换到 ``a``。"""

    a: int
    b: int
    homography: np.ndarray
    matches: int
    inliers: int
    inlier_ratio: float
    overlap_ratio: float
    adjacent: bool
    mutual_ratio: float | None = None
    ambiguity_ratio: float | None = None

    @property
    def weight(self) -> float:
        """内点数与内点比例都高的连接更可信，应优先承担误差传播。"""

        return float(self.inliers) * float(self.inlier_ratio)


def _resolve_match_workers(requested: int, task_count: int) -> int:
    """线程数不超过任务数；0 表示按 CPU 自动选择并封顶，1 表示串行。"""

    if task_count <= 1:
        return 1
    workers = requested if requested > 0 else min(_AUTO_MATCH_WORKERS, os.cpu_count() or 1)
    return max(1, min(workers, task_count))


def _parallel_map(
    func: Callable[[_T], _R], items: Iterable[_T], workers: int
) -> list[_R]:
    """顺序无关的批量任务；workers<=1 时保持串行，便于测试和复现。"""

    values = list(items)
    if workers <= 1 or len(values) <= 1:
        return [func(value) for value in values]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(func, values))


def _pair_seed(a: int, b: int) -> int:
    """每个帧对使用固定种子，RANSAC 不受线程调度顺序影响。"""

    return (a * 10007 + b * 31 + 1) & 0x7FFFFFFF


def _weak_pair_warnings(
    edges: Sequence[_GraphEdge],
    tree: Sequence[_GraphEdge],
    threshold: int,
) -> list[dict[str, str]]:
    """列出弱连接：所有弱相邻帧对，以及参与定位的弱树边。

    相邻帧对即使被生成树绕开也会告警——它说明拍摄重叠不足，
    换个路径并不代表那一段内容可靠。
    """

    if threshold <= 0:
        return []
    tree_pairs = {(edge.a, edge.b) for edge in tree}
    seen: set[tuple[int, int]] = set()
    weak: list[_GraphEdge] = []
    for edge in edges:
        if edge.inliers >= threshold:
            continue
        if not edge.adjacent and (edge.a, edge.b) not in tree_pairs:
            continue
        key = (edge.a, edge.b)
        if key not in seen:
            seen.add(key)
            weak.append(edge)
    weak.sort(key=lambda edge: (edge.a, edge.b))
    warnings = [
        {
            "code": "weak_pair",
            "message": (
                f"第 {edge.a} 张与第 {edge.b} 张仅 {edge.inliers} 个内点"
                f"（低于 {threshold}），拍摄重叠偏弱，该处接缝可能出现错位"
            ),
        }
        for edge in weak[:_MAX_WEAK_PAIR_WARNINGS]
    ]
    if len(weak) > _MAX_WEAK_PAIR_WARNINGS:
        warnings.append(
            {
                "code": "weak_pair",
                "message": (
                    f"另有 {len(weak) - _MAX_WEAK_PAIR_WARNINGS} 对弱连接未逐一列出，"
                    "建议检查拍摄重叠和清晰度"
                ),
            }
        )
    return warnings


def stitch_frames(
    frames: Sequence[np.ndarray],
    options: StitchOptions | None = None,
) -> StitchResult:
    """按拍摄顺序拼接图像。

    先配准相邻帧，再用顺序链预测的非相邻帧对补成帧对图；只要相邻帧配准
    成功，图就必然连通。任何一对相邻帧失败都会整体失败，并保留诊断图和
    数值指标。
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
                    "message": (
                        f"第 {index - 1} 张与第 {index} 张整体亮度差异较大，请留意接缝"
                    ),
                }
            )

    pairs: list[PairQuality] = []
    homographies: list[np.ndarray] = []
    edges: list[_GraphEdge] = []
    diagnostic: np.ndarray | None = None
    match_workers = _resolve_match_workers(opts.match_workers, max(1, len(prepared) - 1))

    # 每帧特征只提取一次。SIFT 提取和帧对匹配都会释放 GIL，先并行提取，
    # 后续相邻/额外帧对直接复用缓存。
    feature_cache: list[_FrameFeatures | None] = list(
        _parallel_map(
            lambda index: _extract_features(prepared[index].feature_gray, opts),
            range(len(prepared)),
            _resolve_match_workers(opts.match_workers, len(prepared)),
        )
    )
    last_index = len(prepared) - 1

    def match_adjacent(
        index: int,
    ) -> tuple[PairQuality, np.ndarray | None, np.ndarray | None]:
        # RANSAC 使用线程局部随机数，按帧对固定种子后线程调度不影响结果。
        cv2.setRNGSeed(_pair_seed(index - 1, index))
        return _match_pair(
            prepared[index - 1].feature_gray,
            prepared[index].feature_gray,
            _cached_features(feature_cache, prepared, index - 1, opts),
            _cached_features(feature_cache, prepared, index, opts),
            opts,
            index,
            # 只有最后一对会作为诊断图保留；失败帧对无论如何都要保留诊断图。
            draw_visual=index == last_index,
            draw_on_failure=True,
        )

    with ThreadPoolExecutor(max_workers=match_workers) as pool:
        futures: list[Future] = [
            pool.submit(match_adjacent, index) for index in range(1, len(prepared))
        ]
        for position, future in enumerate(futures):
            index = position + 1
            pair, homography_feature, visual = future.result()
            pairs.append(pair)
            if visual is not None:
                diagnostic = visual
            if not pair.ok:
                # 后面的帧对已经没有必要再算；尚未开始的任务直接取消。
                for pending in futures[position + 1 :]:
                    pending.cancel()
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
                    message=pair.reason_message
                    or f"第 {index - 1} 张与第 {index} 张无法配准",
                    frame_quality=frame_quality,
                    pairs=pairs,
                    diagnostic=visual,
                )

            if pair.overlap_ratio > 0.98:
                warnings.append(
                    {
                        "code": "duplicate_capture",
                        "message": (
                            f"第 {index - 1} 张与第 {index} 张几乎完全重叠，可能重复拍摄"
                        ),
                    }
                )

            homography = _feature_homography_to_full(
                homography_feature, prepared[index - 1], prepared[index]
            )
            homographies.append(homography)
            edges.append(
                _GraphEdge(
                    a=index - 1,
                    b=index,
                    homography=homography,
                    matches=pair.matches,
                    inliers=pair.inliers,
                    inlier_ratio=pair.inlier_ratio,
                    overlap_ratio=pair.overlap_ratio,
                    adjacent=True,
                    mutual_ratio=pair.mutual_ratio,
                    ambiguity_ratio=pair.ambiguity_ratio,
                )
            )

    cumulative: list[np.ndarray] = [np.eye(3, dtype=np.float64)]
    for homography in homographies:
        cumulative.append(cumulative[-1] @ homography)

    # 相邻链只能把误差逐级传下去；用链结果预测哪些非相邻帧对仍有足够重叠，
    # 再对它们复核配准门槛，补成一张帧对图。
    graph_records, extra_edges = _match_extra_pairs(
        prepared, feature_cache, cumulative, opts, workers=match_workers
    )
    edges.extend(extra_edges)

    # 边精修与全局平差只在中小会话上做：ECC 是逐边开销，平差的雅可比成本
    # 随帧数平方增长，长会话跳过时仍保留生成树结果。
    refinement: dict[str, Any] | None = None
    if opts.refine_geometry:
        refinement = {"edges": len(edges), "accepted": 0, "dropped": []}
        if 0 < len(edges) <= opts.max_refine_edges:
            started = time.perf_counter()
            refined_homographies, refine_info = refine_edges(
                prepared, edges, workers=match_workers
            )
            edges = [
                dataclasses.replace(edge, homography=homography)
                for edge, homography in zip(edges, refined_homographies)
            ]
            refinement["accepted"] = sum(
                1 for info in refine_info if info["reason"] == "accepted"
            )
            logger.info(
                "边精修完成 edges=%s accepted=%s 耗时=%.2fs",
                len(edges),
                refinement["accepted"],
                time.perf_counter() - started,
            )
        else:
            refinement["edge_refine_skipped"] = "edge_limit"

    cycles = _triangle_cycles(edges, prepared)
    cycle_stats = _triangle_stats(cycles)
    conflict_votes = _cycle_conflict_votes(cycles, edges, opts)
    penalties = (
        {pair: opts.cycle_conflict_penalty for pair in conflict_votes}
        if opts.gate_conflicting_edges
        else None
    )
    tree = _maximum_spanning_tree(edges, len(prepared), penalties)
    transforms = _transforms_from_tree(tree, len(prepared))
    tree_edges = [(edge.a, edge.b) for edge in tree]
    if transforms is None:
        # 相邻对全部成功时图必然连通；这里只是防御性回退。
        logger.warning("帧对图无法构建一致变换，回退到顺序单应链")
        transforms = cumulative
        tree_edges = []

    if refinement is not None:
        if len(prepared) <= opts.max_bundle_frames:
            started = time.perf_counter()
            transforms, dropped = bundle_adjust(
                edges,
                transforms,
                prepared,
                iterations=opts.bundle_adjust_iterations,
                huber_px=opts.bundle_huber_px,
                outlier_px=opts.bundle_outlier_px,
            )
            logger.info(
                "全局平差完成 frames=%s edges=%s dropped=%s 耗时=%.2fs",
                len(prepared),
                len(edges),
                len(dropped),
                time.perf_counter() - started,
            )
            refinement["dropped"] = [
                {"a": a, "b": b, "residual_px": round(median, 2)}
                for a, b, median in dropped
            ]
            for a, b, median in dropped:
                warnings.append(
                    {
                        "code": "edge_outlier",
                        "message": (
                            f"第 {a} 张与第 {b} 张匹配残差 {median:.1f}px，"
                            "已从全局平差中剔除"
                        ),
                    }
                )
        else:
            refinement["bundle_skipped"] = "frame_limit"

    warnings.extend(_weak_pair_warnings(edges, tree, opts.weak_pair_inliers))

    residuals = _chain_residuals(
        edges, transforms, prepared, {(a, b) for a, b in tree_edges}
    )
    for item in residuals:
        if item["residual_px"] > opts.max_loop_residual:
            warnings.append(
                {
                    "code": "chain_drift",
                    "message": (
                        f"第 {item['a']} 张与第 {item['b']} 张闭环残差 "
                        f"{item['residual_px']:.1f}px，拼接结果可能存在错位"
                    ),
                }
            )

    pair_graph = _pair_graph_record(
        edges, graph_records, tree_edges, cycle_stats, conflict_votes
    )

    corners: list[np.ndarray] = []
    for frame, transform in zip(prepared, transforms):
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
            warnings=warnings,
            pair_graph=pair_graph,
            chain_residuals=residuals,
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
            warnings=warnings,
            pair_graph=pair_graph,
            chain_residuals=residuals,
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
            warnings=warnings,
            pair_graph=pair_graph,
            chain_residuals=residuals,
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
    output_transforms = [translate @ transform for transform in transforms]

    reference_brightness = frame_quality[0].mean_brightness
    render_sources: list[np.ndarray] = []
    for index, frame in enumerate(prepared):
        source = frame.bgr
        if opts.correct_exposure:
            gain = _exposure_gain(reference_brightness, frame_quality[index].mean_brightness)
            if abs(gain - 1.0) > 0.01:
                source = np.clip(source.astype(np.float32) * gain, 0, 255).astype(np.uint8)
        render_sources.append(source)

    # 接缝网格校正和光度补偿都需要同时持有所有帧的 warp 结果，按
    # 帧数×画布像素设上限；超限时回退到原来的逐帧硬选，避免内存暴涨。
    frame_pixels = len(prepared) * canvas_width * canvas_height
    enhanced = opts.photometric_render or opts.correct_seams
    if enhanced and frame_pixels > opts.max_render_frame_pixels:
        enhanced = False
        warnings.append(
            {
                "code": "render_fallback",
                "message": "帧数×画布像素过大，已跳过接缝网格校正与光度补偿",
            }
        )

    seam_correction: dict[str, Any] | None = None
    if enhanced:
        started = time.perf_counter()
        warped_canvas = warp_frames(
            render_sources, output_transforms, canvas_width, canvas_height
        )
        for index, inside in enumerate(warped_canvas.masks):
            if not np.any(inside):
                return _failure(
                    code="stitching_failed",
                    reason="geometry_inconsistent",
                    message=f"第 {index} 张图片变换后不在画布内",
                    frame_quality=frame_quality,
                    pairs=pairs,
                    diagnostic=diagnostic,
                    warnings=warnings,
                    pair_graph=pair_graph,
                    chain_residuals=residuals,
                )
        covered = np.zeros((canvas_height, canvas_width), dtype=bool)
        for inside in warped_canvas.masks:
            covered |= inside
        coverage_ratio = float(covered.mean())

        images = warped_canvas.images
        if opts.correct_seams:
            images, seam_info = apply_seam_correction(
                render_sources,
                output_transforms,
                warped_canvas,
                SeamOptions(
                    cell=opts.seam_cell,
                    tile=opts.seam_tile,
                    stride=opts.seam_stride,
                    min_correlation=opts.seam_min_correlation,
                    max_shift=opts.seam_max_shift,
                    max_displacement=opts.seam_max_displacement,
                    field_sigma=opts.seam_field_sigma,
                ),
            )
            seam_correction = seam_info
            logger.info(
                "接缝校正完成 samples=%s max_disp=%.2fpx 耗时=%.2fs",
                seam_info["samples"],
                seam_info["max_displacement_px"],
                time.perf_counter() - started,
            )

        gains = None
        if opts.photometric_render:
            gains = photometric_gains(
                images,
                warped_canvas.weights,
                canvas_width,
                canvas_height,
                opts.photometric_sigma,
            )
        image = render(
            images,
            warped_canvas.masks,
            warped_canvas.weights,
            width=canvas_width,
            height=canvas_height,
            gains=gains,
            feather=opts.render_feather,
        )
    else:
        mosaic = np.zeros((canvas_height, canvas_width, 3), dtype=np.uint8)
        best_weight = np.zeros((canvas_height, canvas_width), dtype=np.float32)

        for index, (source, transform) in enumerate(
            zip(render_sources, output_transforms)
        ):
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
                    warnings=warnings,
                    pair_graph=pair_graph,
                    chain_residuals=residuals,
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
        "拼接完成 frames=%s pairs=%s graph_edges=%s tree_edges=%s canvas=%sx%s "
        "scale=%.3f coverage=%.3f",
        len(prepared),
        len(pairs),
        len(edges),
        len(tree_edges),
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
            pair_graph=pair_graph,
            chain_residuals=residuals,
            refinement=refinement,
            seam_correction=seam_correction,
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


def _match_extra_pairs(
    prepared: Sequence[_PreparedFrame],
    feature_cache: list[_FrameFeatures | None],
    cumulative: Sequence[np.ndarray],
    opts: StitchOptions,
    *,
    workers: int = 1,
) -> tuple[list[dict[str, Any]], list[_GraphEdge]]:
    """配准非相邻的候选帧对。

    候选帧对由顺序链的累计变换预测重叠率得到；配准仍走与相邻帧相同的
    门槛，失败的帧对只记录并丢弃，不会让整个拼接失败。
    """

    records: list[dict[str, Any]] = []
    edges: list[_GraphEdge] = []
    candidates = _extra_candidates(prepared, cumulative, opts)

    def match(candidate: tuple[float, int, int]) -> tuple[
        PairQuality, np.ndarray | None, np.ndarray | None
    ]:
        _predicted, a, b = candidate
        cv2.setRNGSeed(_pair_seed(a, b))
        return _match_pair(
            prepared[a].feature_gray,
            prepared[b].feature_gray,
            _cached_features(feature_cache, prepared, a, opts),
            _cached_features(feature_cache, prepared, b, opts),
            opts,
            b,
            label=f"第 {a} 张与第 {b} 张",
            draw_visual=False,
            draw_on_failure=False,
        )

    results = _parallel_map(match, candidates, min(workers, max(1, len(candidates))))
    for (predicted, a, b), (pair, homography_feature, _visual) in zip(
        candidates, results
    ):
        ok = pair.ok and homography_feature is not None
        weight = float(pair.inliers) * pair.inlier_ratio if ok else 0.0
        records.append(
            {
                "a": a,
                "b": b,
                "adjacent": False,
                "ok": ok,
                "matches": pair.matches,
                "inliers": pair.inliers,
                "inlier_ratio": round(pair.inlier_ratio, 4),
                "overlap_ratio": round(pair.overlap_ratio, 4),
                "weight": round(weight, 2),
                "tree": False,
                "mutual_ratio": (
                    None if pair.mutual_ratio is None else round(pair.mutual_ratio, 4)
                ),
                "ambiguity_ratio": (
                    None
                    if pair.ambiguity_ratio is None
                    else round(pair.ambiguity_ratio, 4)
                ),
                "cycle_residual_px": None,
                "cycle_count": 0,
                "conflict_votes": 0,
                "reason_code": pair.reason_code,
                "predicted_overlap_ratio": round(predicted, 4),
            }
        )
        if not ok or homography_feature is None:
            logger.info(
                "额外帧对未通过 a=%s b=%s reason=%s inliers=%s predicted_overlap=%.3f",
                a,
                b,
                pair.reason_code,
                pair.inliers,
                predicted,
            )
            continue
        edges.append(
            _GraphEdge(
                a=a,
                b=b,
                homography=_feature_homography_to_full(
                    homography_feature, prepared[a], prepared[b]
                ),
                matches=pair.matches,
                inliers=pair.inliers,
                inlier_ratio=pair.inlier_ratio,
                overlap_ratio=pair.overlap_ratio,
                adjacent=False,
                mutual_ratio=pair.mutual_ratio,
                ambiguity_ratio=pair.ambiguity_ratio,
            )
        )
    return records, edges


def _extra_candidates(
    prepared: Sequence[_PreparedFrame],
    cumulative: Sequence[np.ndarray],
    opts: StitchOptions,
) -> list[tuple[float, int, int]]:
    """按顺序链预测的重叠率挑选额外帧对，并限制每帧的额外连边数。"""

    candidates: list[tuple[float, int, int]] = []
    for a in range(len(prepared)):
        for b in range(a + 2, len(prepared)):
            relative = _relative_homography(cumulative[a], cumulative[b])
            if relative is None:
                continue
            height_a, width_a = prepared[a].bgr.shape[:2]
            height_b, width_b = prepared[b].bgr.shape[:2]
            predicted = _overlap_ratio(
                relative, (width_b, height_b), (width_a, height_a)
            )
            if predicted >= opts.min_overlap_ratio:
                candidates.append((predicted, a, b))

    # 预测重叠越大越可能配准成功；同分时优先靠近的帧对。
    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
    selected: list[tuple[float, int, int]] = []
    per_frame = [0] * len(prepared)
    for predicted, a, b in candidates:
        if (
            per_frame[a] >= opts.max_extra_edges_per_frame
            or per_frame[b] >= opts.max_extra_edges_per_frame
        ):
            continue
        selected.append((predicted, a, b))
        per_frame[a] += 1
        per_frame[b] += 1
    return selected


def _relative_homography(
    transform_a: np.ndarray, transform_b: np.ndarray
) -> np.ndarray | None:
    """返回把 ``b`` 的坐标变换到 ``a`` 的单应矩阵（两者都是到同一坐标系的变换）。"""

    try:
        relative = np.linalg.inv(transform_a) @ transform_b
    except np.linalg.LinAlgError:
        return None
    if not np.all(np.isfinite(relative)) or abs(float(relative[2, 2])) < 1e-9:
        return None
    return relative / relative[2, 2]


def _maximum_spanning_tree(
    edges: Sequence[_GraphEdge],
    node_count: int,
    penalties: Mapping[tuple[int, int], float] | None = None,
) -> list[_GraphEdge]:
    """按内点数×内点比取最大生成树，让强连接承担误差传播。

    ``penalties`` 给指定帧对的权重乘一个系数（环冲突投票用）；被降权的边
    仍然保留在图中，只有在存在替代路径时才会被绕开，避免把图拆散。
    """

    parent = list(range(node_count))

    def find(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def sort_key(edge: _GraphEdge) -> tuple[float, int, int]:
        factor = penalties.get((edge.a, edge.b), 1.0) if penalties else 1.0
        return (-edge.weight * factor, edge.a, edge.b)

    tree: list[_GraphEdge] = []
    for edge in sorted(edges, key=sort_key):
        root_a, root_b = find(edge.a), find(edge.b)
        if root_a == root_b:
            continue
        parent[root_a] = root_b
        tree.append(edge)
        if len(tree) == node_count - 1:
            break
    return tree


def _transforms_from_tree(
    tree: Sequence[_GraphEdge], node_count: int
) -> list[np.ndarray] | None:
    """沿生成树把各帧变换到第 0 帧坐标系；图不连通时返回 ``None``。"""

    if len(tree) != node_count - 1:
        return None

    adjacency: list[list[tuple[int, np.ndarray]]] = [[] for _ in range(node_count)]
    for edge in tree:
        try:
            inverse = np.linalg.inv(edge.homography)
        except np.linalg.LinAlgError:
            return None
        if not np.all(np.isfinite(inverse)) or abs(float(inverse[2, 2])) < 1e-9:
            return None
        inverse = inverse / inverse[2, 2]
        adjacency[edge.a].append((edge.b, edge.homography))
        adjacency[edge.b].append((edge.a, inverse))

    transforms: list[np.ndarray | None] = [None] * node_count
    transforms[0] = np.eye(3, dtype=np.float64)
    stack = [0]
    while stack:
        node = stack.pop()
        assert transforms[node] is not None
        for neighbor, neighbor_to_node in adjacency[node]:
            if transforms[neighbor] is not None:
                continue
            transforms[neighbor] = transforms[node] @ neighbor_to_node
            stack.append(neighbor)

    if any(transform is None for transform in transforms):
        return None
    normalized: list[np.ndarray] = []
    for transform in transforms:
        assert transform is not None
        if abs(float(transform[2, 2])) < 1e-9 or not np.all(np.isfinite(transform)):
            return None
        normalized.append(transform / transform[2, 2])
    return normalized


def _triangle_cycles(
    edges: Sequence[_GraphEdge],
    prepared: Sequence[_PreparedFrame],
) -> list[tuple[int, int, int, float]]:
    """列出图中所有三角形环及其闭合残差。

    残差是把第 ``c`` 帧角点经「a→b→c」与直接「a→c」两条路径映射到 a 坐标系后的
    平均角点偏差（原始像素）。重复纹理造成的错边通常会和多个相邻环同时冲突。
    """

    by_pair = {(edge.a, edge.b): edge for edge in edges}
    neighbours: dict[int, set[int]] = {}
    for edge in edges:
        neighbours.setdefault(edge.a, set()).add(edge.b)
        neighbours.setdefault(edge.b, set()).add(edge.a)

    cycles: list[tuple[int, int, int, float]] = []
    for a, b in by_pair:
        for c in neighbours.get(a, set()) & neighbours.get(b, set()):
            if c <= b:
                continue
            height, width = prepared[c].bgr.shape[:2]
            corners = np.float32(
                [[0, 0], [width, 0], [width, height], [0, height]]
            ).reshape(-1, 1, 2)
            direct = cv2.perspectiveTransform(
                corners, by_pair[(a, c)].homography
            ).reshape(-1, 2)
            via_b = cv2.perspectiveTransform(
                corners,
                by_pair[(a, b)].homography @ by_pair[(b, c)].homography,
            ).reshape(-1, 2)
            if not np.all(np.isfinite(direct)) or not np.all(np.isfinite(via_b)):
                continue
            residual = float(np.linalg.norm(direct - via_b, axis=1).mean())
            cycles.append((a, b, c, residual))
    return cycles


def _triangle_stats(
    cycles: Sequence[tuple[int, int, int, float]],
) -> dict[tuple[int, int], tuple[float, int]]:
    """把三角形环残差汇总到每条边上，供质量 JSON 记录。"""

    stats: dict[tuple[int, int], list[float | int]] = {}
    for a, b, c, residual in cycles:
        for key in ((a, b), (a, c), (b, c)):
            entry = stats.setdefault(key, [0.0, 0])
            entry[0] = max(float(entry[0]), residual)
            entry[1] = int(entry[1]) + 1
    return {key: (float(value[0]), int(value[1])) for key, value in stats.items()}


def _triangle_residuals(
    edges: Sequence[_GraphEdge],
    prepared: Sequence[_PreparedFrame],
) -> dict[tuple[int, int], tuple[float, int]]:
    """返回每条边的最差环残差与参与环数，供质量 JSON 记录。"""

    return _triangle_stats(_triangle_cycles(edges, prepared))


def _edge_confidence(edge: _GraphEdge) -> float:
    """边的置信度：内点权重再按歧义度打折。

    歧义度是离线实测唯一能区分强弱边的指标；互查率在低纹理边上反而偏高，
    不参与置信度，只作为诊断字段保留。
    """

    ambiguity = edge.ambiguity_ratio or 0.0
    return edge.weight * max(1.0 - ambiguity, 0.05)


def _cycle_conflict_votes(
    cycles: Sequence[tuple[int, int, int, float]],
    edges: Sequence[_GraphEdge],
    opts: StitchOptions,
) -> dict[tuple[int, int], int]:
    """给冲突环里置信度明显偏低的边记票。

    低于阈值时直接返回空，避免把正常漂移当成错边；同一环里最多给两条边记票
    （最强边不会被投），证据不足（三条边置信度接近）时一票也不投。
    """

    if opts.max_cycle_residual <= 0 or opts.cycle_conflict_ratio <= 0:
        return {}
    confidence = {(edge.a, edge.b): _edge_confidence(edge) for edge in edges}
    votes: dict[tuple[int, int], int] = {}
    for a, b, c, residual in cycles:
        if residual <= opts.max_cycle_residual:
            continue
        pairs = ((a, b), (a, c), (b, c))
        strongest = max(confidence[pair] for pair in pairs)
        if strongest <= 0:
            # 三条边都没有可靠置信度，无法定位坏边，宁可不投。
            continue
        threshold = strongest * opts.cycle_conflict_ratio
        for pair in pairs:
            if confidence[pair] < threshold:
                votes[pair] = votes.get(pair, 0) + 1
    return votes


def _chain_residuals(
    edges: Sequence[_GraphEdge],
    transforms: Sequence[np.ndarray],
    prepared: Sequence[_PreparedFrame],
    tree_pairs: set[tuple[int, int]],
) -> list[dict[str, Any]]:
    """非树边的闭环残差：实际帧对变换与树上路径预测的角点平均偏差。"""

    residuals: list[dict[str, Any]] = []
    for edge in edges:
        if (edge.a, edge.b) in tree_pairs:
            continue
        relative = _relative_homography(transforms[edge.a], transforms[edge.b])
        if relative is None:
            continue
        height, width = prepared[edge.b].bgr.shape[:2]
        corners = np.float32(
            [[0, 0], [width, 0], [width, height], [0, height]]
        ).reshape(-1, 1, 2)
        actual = cv2.perspectiveTransform(corners, edge.homography).reshape(-1, 2)
        expected = cv2.perspectiveTransform(corners, relative).reshape(-1, 2)
        residual = float(np.linalg.norm(actual - expected, axis=1).mean())
        residuals.append(
            {
                "a": edge.a,
                "b": edge.b,
                # 保留原始精度，告警门槛按真实残差比较；落盘时再四舍五入。
                "residual_px": residual,
                "inliers": edge.inliers,
            }
        )
    residuals.sort(key=lambda item: (-item["residual_px"], item["a"], item["b"]))
    return residuals


def _pair_graph_record(
    edges: Sequence[_GraphEdge],
    extra_records: Sequence[dict[str, Any]],
    tree_edges: Sequence[tuple[int, int]],
    cycle_stats: dict[tuple[int, int], tuple[float, int]] | None = None,
    conflict_votes: Mapping[tuple[int, int], int] | None = None,
) -> dict[str, Any]:
    """把帧对图整理成可落盘的摘要，供人工排查与后续全局平差使用。"""

    tree_pairs = set(tree_edges)
    cycle_stats = cycle_stats or {}
    conflict_votes = conflict_votes or {}
    extra_by_pair = {(record["a"], record["b"]): record for record in extra_records}
    records = []
    for edge in edges:
        extra = extra_by_pair.pop((edge.a, edge.b), None)
        cycle_residual, cycle_count = cycle_stats.get(
            (edge.a, edge.b), (None, 0)
        )
        records.append(
            {
                "a": edge.a,
                "b": edge.b,
                "adjacent": edge.adjacent,
                "ok": True,
                "matches": edge.matches,
                "inliers": edge.inliers,
                "inlier_ratio": round(edge.inlier_ratio, 4),
                "overlap_ratio": round(edge.overlap_ratio, 4),
                "weight": round(edge.weight, 2),
                "tree": (edge.a, edge.b) in tree_pairs,
                "mutual_ratio": (
                    None
                    if edge.mutual_ratio is None
                    else round(edge.mutual_ratio, 4)
                ),
                "ambiguity_ratio": (
                    None
                    if edge.ambiguity_ratio is None
                    else round(edge.ambiguity_ratio, 4)
                ),
                "cycle_residual_px": (
                    None if cycle_residual is None else round(cycle_residual, 2)
                ),
                "cycle_count": cycle_count,
                "conflict_votes": conflict_votes.get((edge.a, edge.b), 0),
                "reason_code": None,
                "predicted_overlap_ratio": (
                    extra["predicted_overlap_ratio"] if extra is not None else None
                ),
            }
        )
    # 剩下的是未通过门槛的额外帧对：保留原因，便于人工排查。
    records.extend(extra_by_pair.values())
    records.sort(key=lambda item: (item["a"], item["b"], item["adjacent"]))
    return {
        "edges": records,
        "tree_edges": [[a, b] for a, b in tree_edges],
    }


def _match_pair(
    gray_a: np.ndarray,
    gray_b: np.ndarray,
    features_a: _FrameFeatures,
    features_b: _FrameFeatures,
    opts: StitchOptions,
    index: int,
    label: str | None = None,
    draw_visual: bool = True,
    draw_on_failure: bool = True,
) -> tuple[PairQuality, np.ndarray | None, np.ndarray | None]:
    """估计 current(b) 到 previous(a) 的单应矩阵。

    ``draw_visual=False`` 用于不会成为最终诊断图的帧对；
    ``draw_on_failure=False`` 用于额外帧对，失败时也不渲染匹配图。
    """

    pair_name = label or f"第 {index - 1} 张与第 {index} 张"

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
                reason_message=f"{pair_name}可用于匹配的特征不足",
            ),
            None,
            None,
        )

    matcher = cv2.FlannBasedMatcher(
        {"algorithm": 1, "trees": 5}, {"checks": 50}
    )
    knn = matcher.knnMatch(descriptors_b, descriptors_a, k=2)
    good: list[cv2.DMatch] = []
    second_ratios: list[float] = []
    for candidates in knn:
        if (
            len(candidates) != 2
            or candidates[0].distance >= opts.lowe_ratio * candidates[1].distance
        ):
            continue
        good.append(candidates[0])
        second_ratios.append(
            candidates[1].distance / max(candidates[0].distance, 1e-6)
        )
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
                    f"{pair_name}稳定匹配点只有 {len(good)} 个，"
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
                reason_message=f"{pair_name}无法计算稳定的透视变换",
            ),
            None,
            (
                _draw_pair_visual(gray_a, keypoints_a, gray_b, keypoints_b, good, None)
                if draw_visual or draw_on_failure
                else None
            ),
        )

    inlier_mask = mask.ravel().astype(bool)
    inliers = int(inlier_mask.sum())
    inlier_ratio = inliers / len(good) if good else 0.0

    def visual(on_failure: bool) -> np.ndarray | None:
        """按需渲染，避免为每一对成功帧对都做一次 drawMatches。"""

        if not (draw_visual or (on_failure and draw_on_failure)):
            return None
        return _draw_pair_visual(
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
                    f"{pair_name}内点 {inliers} 个"
                    f"（{inlier_ratio:.0%}），未达到内点 ≥{opts.min_inliers} 个"
                    f"且比例 ≥{opts.min_inlier_ratio:.0%} 的要求；"
                    "可能是重复纹理、跳拍或翻面，请确认相邻两张拍到同一区域"
                ),
            ),
            None,
            visual(True),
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
                reason_message=f"{pair_name}几何关系异常: {geometry_reason}",
            ),
            None,
            visual(True),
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
                    f"{pair_name}重叠约 {overlap:.0%}，"
                    f"低于 {opts.min_overlap_ratio:.0%}"
                ),
            ),
            None,
            visual(True),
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
                    f"{pair_name}重叠区域亮度差 "
                    f"{stats.exposure_delta:.1f} 过大，请固定曝光后重新拍摄"
                ),
            ),
            None,
            visual(True),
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
                    f"{pair_name}重叠区域纹理相关性仅 "
                    f"{stats.correlation:.2f}，配准结果不可信，请确认重叠区域是否拍全"
                ),
            ),
            None,
            visual(True),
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
                    f"{pair_name}重投影误差 {error:.2f}px 过大"
                ),
            ),
            None,
            visual(True),
        )

    mutual_ratio, ambiguity_ratio = _verify_pair_matches(
        descriptors_a, descriptors_b, good, inlier_mask, second_ratios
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
            mutual_ratio=mutual_ratio,
            ambiguity_ratio=ambiguity_ratio,
        ),
        homography,
        visual(False),
    )


def _verify_pair_matches(
    descriptors_a: np.ndarray,
    descriptors_b: np.ndarray,
    matches: Sequence[cv2.DMatch],
    inlier_mask: np.ndarray,
    second_ratios: Sequence[float],
) -> tuple[float, float]:
    """统计内点的互查一致率和第二候选歧义度。

    - ``mutual_ratio``：从内点里抽样（最多 ``_MUTUAL_SAMPLE_LIMIT`` 个），
      用反向 BF 匹配在对方**完整特征集**里找最佳匹配；仍指回同一特征的比例。
      完整候选集很关键——只在已匹配子集里查会把重复图案的其他实例排除掉。
    - ``ambiguity_ratio``：主匹配时第二候选距离小于最佳距离 1.6 倍的内点比例。
      焊盘阵列、丝印这类重复图案会让多个候选几乎同分，坏边通常偏高。

    两个指标只记录、不改变配准结果，供边验证和全局平差决定是否信任该边。
    """

    positions = np.flatnonzero(inlier_mask)
    if len(positions) == 0:
        return 0.0, 0.0

    ambiguity = sum(
        1
        for position in positions
        if second_ratios[position] < _AMBIGUITY_SECOND_RATIO
    ) / len(positions)

    sample = positions
    if len(sample) > _MUTUAL_SAMPLE_LIMIT:
        sample = np.linspace(
            0, len(sample) - 1, _MUTUAL_SAMPLE_LIMIT
        ).astype(np.int64)
    expected = np.array([int(matches[position].queryIdx) for position in sample])
    from_a = descriptors_a[
        [int(matches[position].trainIdx) for position in sample]
    ]
    reverse = cv2.BFMatcher(cv2.NORM_L2).match(from_a, descriptors_b)
    mutual = sum(
        1
        for own_index, candidate in zip(expected, reverse)
        if int(candidate.trainIdx) == own_index
    )
    return mutual / len(sample), ambiguity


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
    warnings: list[dict[str, str]] | None = None,
    pair_graph: dict[str, Any] | None = None,
    chain_residuals: list[dict[str, Any]] | None = None,
) -> StitchResult:
    return StitchResult(
        image=None,
        diagnostic_image=diagnostic,
        quality=StitchQuality(
            passed=False,
            score=None,
            warnings=list(warnings or []),
            failure_code=code,
            failure_reason=reason,
            failure_message=message,
            coverage_ratio=None,
            frames=frame_quality,
            pairs=pairs,
            pair_graph=pair_graph,
            chain_residuals=chain_residuals,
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
