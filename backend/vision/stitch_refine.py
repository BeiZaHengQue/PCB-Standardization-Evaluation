"""帧对边精修与全局平差。

两件事分开做，都有自己的验收条件，任何一步不达标就退回原始单应：

- ``refine_edges``：在重叠区挑若干探针，用 ECC 量残余平移；只有精修后
  同一批探针的最大/平均残差确实下降才接受新单应；
- ``bundle_adjust``：以单应为模型同时优化所有帧位姿，Huber 核抑制离群
  采样点，再按重叠区中位残差剔除匹配到错误区域的边。

本模块不依赖 ``stitcher`` 的私有类型：帧只需要有 ``bgr``，边只需要有
``a`` / ``b`` / ``homography``，便于单独测试。
"""

from __future__ import annotations

import itertools
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Sequence

import cv2
import numpy as np

HALF_SCALE = 0.5
PROBE_HALF = 90  # 半分辨率探针半宽上限（全分辨率 180px）
PROBE_HALF_MIN = 32  # 太小的窗口 ECC 不可靠
PROBE_GRID = 9
PROBE_KEEP = 9
PROBE_MIN_CC = 0.6
PROBE_MAX_SHIFT = 25.0  # 全分辨率像素；超过视为错误锁定
ECC_SCALE = 0.45
ECC_ACCEPT_GAIN = 0.5  # 最大残差至少下降这么多像素才接受精修

OVERLAP_DENSITY = 15
OVERLAP_MAX_POINTS = 36


class FrameCache:
    """半分辨率灰度图缓存，避免每条边重复缩放。"""

    def __init__(self, prepared: Sequence[Any]) -> None:
        self.gray_half: list[np.ndarray] = []
        for frame in prepared:
            gray = cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2GRAY)
            height, width = gray.shape
            self.gray_half.append(
                cv2.resize(
                    gray,
                    (int(width * HALF_SCALE), int(height * HALF_SCALE)),
                    interpolation=cv2.INTER_AREA,
                )
            )
        height, width = self.gray_half[0].shape
        self.size = (width, height)


def _scaled_homography(homography: np.ndarray, scale: float) -> np.ndarray:
    s = np.diag([scale, scale, 1.0])
    scaled = s @ homography @ np.linalg.inv(s)
    return scaled / scaled[2, 2]


def _probe_points(
    cache: FrameCache,
    a: int,
    b: int,
    homography: np.ndarray,
    density: int = PROBE_GRID,
    keep: int = PROBE_KEEP,
) -> list[tuple[int, int, int]]:
    """在重叠区里挑互相远离的探针；窗口按每个点自身的重叠深度收缩。"""

    width, height = cache.size
    half_h = _scaled_homography(homography, HALF_SCALE)
    mask = cv2.warpPerspective(
        np.full(cache.gray_half[b].shape, 255, np.uint8),
        half_h,
        (width, height),
        flags=cv2.INTER_NEAREST,
    )
    mask = cv2.erode(mask, np.ones((11, 11), np.uint8))
    inside = (mask > 0).astype(np.uint8)
    if inside.sum() < 4000:
        return []
    depth = cv2.distanceTransform(inside, cv2.DIST_L2, 5)

    candidates: list[tuple[int, int, int]] = []
    for gy, gx in itertools.product(range(density), repeat=2):
        cx = int(width * (gx + 0.5) / density)
        cy = int(height * (gy + 0.5) / density)
        if inside[cy, cx] == 0 or depth[cy, cx] < PROBE_HALF_MIN:
            continue
        half = int(min(PROBE_HALF, max(PROBE_HALF_MIN, depth[cy, cx] * 0.9)))
        x0, x1 = max(0, cx - half), min(width, cx + half)
        y0, y1 = max(0, cy - half), min(height, cy + half)
        if x1 - x0 < 2 * half or y1 - y0 < 2 * half:
            continue
        if inside[y0:y1, x0:x1].min() == 0:
            continue
        if cache.gray_half[a][y0:y1, x0:x1].std() < 8:
            continue
        candidates.append((cx, cy, half))

    if len(candidates) <= keep:
        return candidates
    chosen = [candidates[len(candidates) // 2]]
    while len(chosen) < keep:
        best: tuple[float, tuple[int, int, int]] | None = None
        for point in candidates:
            if point in chosen:
                continue
            distance = min(
                (point[0] - other[0]) ** 2 + (point[1] - other[1]) ** 2
                for other in chosen
            )
            if best is None or distance > best[0]:
                best = (distance, point)
        if best is None:
            break
        chosen.append(best[1])
    return chosen


def _probe_shifts(
    cache: FrameCache,
    a: int,
    b: int,
    homography: np.ndarray,
    points: Sequence[tuple[int, int, int]],
) -> list[tuple[int, int, float | None, float]]:
    """每个探针的残余平移（全分辨率像素）与相关系数。"""

    width, height = cache.size
    half_h = _scaled_homography(homography, HALF_SCALE)
    warped = cv2.warpPerspective(
        cache.gray_half[b], half_h, (width, height), flags=cv2.INTER_LINEAR
    )
    output: list[tuple[int, int, float | None, float]] = []
    for cx, cy, half in points:
        x0, x1, y0, y1 = cx - half, cx + half, cy - half, cy + half
        patch_a = cache.gray_half[a][y0:y1, x0:x1].astype(np.float32)
        patch_b = warped[y0:y1, x0:x1].astype(np.float32)
        if patch_a.std() < 5 or patch_b.std() < 5:
            output.append((cx, cy, None, 0.0))
            continue
        warp = np.eye(2, 3, dtype=np.float32)
        try:
            cc, warp = cv2.findTransformECC(
                patch_a,
                patch_b,
                warp,
                cv2.MOTION_EUCLIDEAN,
                (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 80, 1e-6),
            )
        except cv2.error:
            output.append((cx, cy, None, 0.0))
            continue
        shift = float(np.hypot(warp[0, 2], warp[1, 2])) / HALF_SCALE
        output.append((cx, cy, shift, float(cc)))
    return output


def _usable_indices(
    before: Sequence[tuple[int, int, float | None, float]],
    after: Sequence[tuple[int, int, float | None, float]],
) -> list[int]:
    """两轮都可信的探针索引。"""

    indices = []
    for index, (item_before, item_after) in enumerate(zip(before, after)):
        if item_before[2] is None or item_after[2] is None:
            continue
        if item_before[3] < PROBE_MIN_CC or item_after[3] < PROBE_MIN_CC:
            continue
        if item_before[2] > PROBE_MAX_SHIFT or item_after[2] > PROBE_MAX_SHIFT:
            continue
        indices.append(index)
    return indices


def _summarize(values: Sequence[float]) -> tuple[float, float, int] | None:
    if not values:
        return None
    return float(np.mean(values)), float(np.max(values)), len(values)


def _refine_edge(cache: FrameCache, edge: Any) -> tuple[np.ndarray, dict[str, Any]]:
    """返回 (新单应, 信息字典)；不改动传入的边。"""

    a, b = edge.a, edge.b
    info: dict[str, Any] = {"a": a, "b": b, "reason": "", "ecc": False}
    points = _probe_points(cache, a, b, edge.homography)
    if len(points) < 2:
        info["reason"] = "probe_insufficient"
        return edge.homography, info

    before = _probe_shifts(cache, a, b, edge.homography, points)
    stats_before = _summarize(
        [item[2] for item in before if item[2] is not None and item[3] >= PROBE_MIN_CC]
    )
    info["before"] = stats_before
    if stats_before is None:
        info["reason"] = "probe_unreliable"
        return edge.homography, info
    if stats_before[1] <= 1.5:
        info["reason"] = "already_aligned"
        info["after"] = stats_before
        return edge.homography, info

    width, height = cache.size
    size = (int(width * ECC_SCALE), int(height * ECC_SCALE))
    s_ecc = np.diag([ECC_SCALE, ECC_SCALE, 1.0])
    inv_s_ecc = np.linalg.inv(s_ecc)
    a_small = cv2.resize(
        cache.gray_half[a], size, interpolation=cv2.INTER_AREA
    ).astype(np.float32)
    b_small = cv2.resize(
        cache.gray_half[b], size, interpolation=cv2.INTER_AREA
    ).astype(np.float32)
    half_h = _scaled_homography(edge.homography, HALF_SCALE)
    ecc_h = _scaled_homography(half_h, ECC_SCALE)
    merged = cv2.warpPerspective(b_small, ecc_h, size, flags=cv2.INTER_LINEAR)
    mask = cv2.warpPerspective(
        np.full(b_small.shape, 255, np.uint8), ecc_h, size, flags=cv2.INTER_NEAREST
    )
    mask = cv2.erode(mask, np.ones((9, 9), np.uint8))
    if mask.mean() < 3.0:
        info["reason"] = "overlap_small"
        return edge.homography, info

    # 高通，抑制曝光差与渐晕对 ECC 的偏置。
    merged_hp = merged - cv2.GaussianBlur(merged, (0, 0), 2)
    a_hp = a_small - cv2.GaussianBlur(a_small, (0, 0), 2)

    warp = np.eye(3, dtype=np.float32)
    try:
        cc, warp = cv2.findTransformECC(
            merged_hp,
            a_hp,
            warp,
            cv2.MOTION_HOMOGRAPHY,
            (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 50, 1e-5),
            inputMask=mask,
        )
    except cv2.error:
        info["reason"] = "ecc_failed"
        return edge.homography, info
    info["ecc"] = True
    info["correlation"] = float(cc)

    warp_half = inv_s_ecc @ warp.astype(np.float64) @ s_ecc
    refined_half = warp_half @ half_h
    s_half = np.diag([HALF_SCALE, HALF_SCALE, 1.0])
    refined = np.linalg.inv(s_half) @ refined_half @ s_half
    refined /= refined[2, 2]
    if not np.all(np.isfinite(refined)):
        info["reason"] = "non_finite"
        return edge.homography, info
    if np.linalg.det(refined[:2, :2]) <= 0:
        info["reason"] = "flipped"
        return edge.homography, info

    after = _probe_shifts(cache, a, b, refined, points)
    indices = _usable_indices(before, after)
    stats_after = _summarize([after[index][2] for index in indices])
    info["after"] = stats_after
    if stats_after is None:
        info["reason"] = "verify_failed"
        return edge.homography, info
    # 用同一批探针重新总结 before，保证可比。
    stats_before_same = _summarize([before[index][2] for index in indices])
    if stats_before_same is None:
        info["reason"] = "verify_failed"
        return edge.homography, info
    max_gain = stats_before_same[1] - stats_after[1]
    mean_gain = stats_before_same[0] - stats_after[0]
    if max_gain >= ECC_ACCEPT_GAIN or (mean_gain >= ECC_ACCEPT_GAIN and max_gain >= -0.5):
        info["reason"] = "accepted"
        return refined, info
    info["reason"] = "rejected"
    return edge.homography, info


def refine_edges(
    prepared: Sequence[Any],
    edges: Sequence[Any],
    workers: int = 8,
) -> tuple[list[np.ndarray], list[dict[str, Any]]]:
    """并行精修所有边，返回与 ``edges`` 一一对应的单应和诊断信息。"""

    if not edges:
        return [], []
    cache = FrameCache(prepared)

    def run(edge: Any) -> tuple[np.ndarray, dict[str, Any]]:
        return _refine_edge(cache, edge)

    if workers <= 1 or len(edges) <= 1:
        results = [run(edge) for edge in edges]
    else:
        with ThreadPoolExecutor(max_workers=min(workers, len(edges))) as pool:
            results = list(pool.map(run, edges))
    return [item[0] for item in results], [item[1] for item in results]


def _grid_points(frame: Any, density: int = 5) -> np.ndarray:
    height, width = frame.bgr.shape[:2]
    steps = np.linspace(0.0, 1.0, density)
    return np.float32(
        [[u * width, v * height] for v in steps for u in steps]
    ).reshape(-1, 1, 2)


def _edge_samples(
    edge: Any, prepared: Sequence[Any], overlap_only: bool = False
) -> tuple[np.ndarray, np.ndarray]:
    """该边的采样点及其在帧 a 里的测量位置；与优化变量无关，可缓存。"""

    if not overlap_only:
        points = _grid_points(prepared[edge.b])
        return points, cv2.perspectiveTransform(points, edge.homography).reshape(-1, 2)

    points = _grid_points(prepared[edge.b], OVERLAP_DENSITY)
    actual = cv2.perspectiveTransform(points, edge.homography).reshape(-1, 2)
    height, width = prepared[edge.a].bgr.shape[:2]
    inside = (
        (actual[:, 0] >= 2)
        & (actual[:, 0] < width - 2)
        & (actual[:, 1] >= 2)
        & (actual[:, 1] < height - 2)
    )
    points = points[inside]
    actual = actual[inside]
    # 重叠点太少时退回整帧网格：宁可保留带外推的弱约束，
    # 也不要把这条边从图里删掉（删掉会让该帧失去约束而漂移）。
    if len(points) < 9:
        return _edge_samples(edge, prepared, overlap_only=False)
    if len(points) > OVERLAP_MAX_POINTS:
        stride = int(np.ceil(len(points) / OVERLAP_MAX_POINTS))
        points = points[::stride]
        actual = actual[::stride]
    return points, actual


def _edge_errors(
    edge: Any,
    transforms: Sequence[np.ndarray],
    sample_cache: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]],
    overlap_only: bool,
    prepared: Sequence[Any],
) -> np.ndarray:
    key = (edge.a, edge.b)
    if key not in sample_cache:
        sample_cache[key] = _edge_samples(edge, prepared, overlap_only)
    points, actual = sample_cache[key]
    local = cv2.perspectiveTransform(points, transforms[edge.b]).reshape(-1, 2)
    homogeneous = np.vstack([local.T, np.ones(len(local))])
    mapped = (np.linalg.inv(transforms[edge.a]) @ homogeneous).T
    mapped = mapped[:, :2] / mapped[:, 2:3]
    return np.linalg.norm(mapped - actual, axis=1)


def _param_to_homography(params: np.ndarray) -> np.ndarray:
    a, b, c, d, e, f, g, h = params
    return np.array([[a, b, c], [d, e, f], [g, h, 1.0]], dtype=np.float64)


def _homography_to_param(homography: np.ndarray) -> np.ndarray:
    return np.array(
        [
            homography[0, 0],
            homography[0, 1],
            homography[0, 2],
            homography[1, 0],
            homography[1, 1],
            homography[1, 2],
            homography[2, 0],
            homography[2, 1],
        ],
        dtype=np.float64,
    )


def _optimize(
    edges: Sequence[Any],
    init: Sequence[np.ndarray],
    prepared: Sequence[Any],
    *,
    iterations: int,
    huber_px: float,
    overlap_only: bool,
    sample_cache: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]],
) -> list[np.ndarray]:
    """Levenberg–Marquardt + Huber；第 0 帧固定为单位阵作为基准。"""

    frame_count = len(init)
    per_frame = 8
    params = np.concatenate(
        [_homography_to_param(transform / transform[2, 2]) for transform in init[1:]]
    )
    damping = 1e-3

    def transforms_of(values: np.ndarray) -> list[np.ndarray]:
        output = [np.eye(3)]
        for index in range(frame_count - 1):
            output.append(
                _param_to_homography(values[index * per_frame : (index + 1) * per_frame])
            )
        return output

    def residual(values: np.ndarray) -> np.ndarray:
        current = transforms_of(values)
        return np.concatenate(
            [
                _edge_errors(edge, current, sample_cache, overlap_only, prepared)
                for edge in edges
            ]
        )

    def robust_cost(values: np.ndarray) -> float:
        error = residual(values)
        absolute = np.abs(error)
        return float(
            np.sum(
                np.where(
                    absolute <= huber_px,
                    0.5 * error**2,
                    huber_px * (absolute - 0.5 * huber_px),
                )
            )
        )

    for _ in range(iterations):
        error = residual(params)
        # Huber 权重按每个采样点的误差。
        huber = np.where(error <= huber_px, 1.0, huber_px / np.maximum(error, 1e-6))
        jacobian = np.zeros((len(error), len(params)))
        epsilon = 1e-6
        for k in range(len(params)):
            step = params.copy()
            step[k] += epsilon * max(1.0, abs(params[k]))
            jacobian[:, k] = (residual(step) - error) / (
                epsilon * max(1.0, abs(params[k]))
            )
        weights = np.sqrt(huber)
        weighted_j = jacobian * weights[:, None]
        weighted_r = error * weights
        normal = weighted_j.T @ weighted_j
        gradient = weighted_j.T @ weighted_r
        diagonal = np.diag(normal).copy()
        diagonal[diagonal <= 0] = 1.0
        current_cost = robust_cost(params)

        # LM 线搜索：只接受让鲁棒代价下降的步，否则加大阻尼重试。
        accepted = False
        delta = np.zeros_like(params)
        for _ in range(8):
            try:
                delta = np.linalg.solve(normal + damping * np.diag(diagonal), -gradient)
            except np.linalg.LinAlgError:
                return transforms_of(params)
            if robust_cost(params + delta) < current_cost:
                params = params + delta
                damping = max(damping * 0.3, 1e-7)
                accepted = True
                break
            damping *= 5.0
        if not accepted or np.linalg.norm(delta) < 1e-8:
            break
    return transforms_of(params)


def _edge_median_errors(
    edges: Sequence[Any],
    transforms: Sequence[np.ndarray],
    prepared: Sequence[Any],
    sample_cache: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]],
) -> list[float]:
    output = []
    for edge in edges:
        error = _edge_errors(edge, transforms, sample_cache, True, prepared)
        output.append(float(np.median(error)) if len(error) else 0.0)
    return output


def bundle_adjust(
    edges: Sequence[Any],
    init: Sequence[np.ndarray],
    prepared: Sequence[Any],
    *,
    iterations: int = 20,
    huber_px: float = 5.0,
    outlier_px: float = 15.0,
) -> tuple[list[np.ndarray], list[tuple[int, int, float]]]:
    """先整体优化，再剔除在真实重叠区也拟合不上的边并重优化。

    重复纹理会让帧对匹配出完全错误的单应（残差上百像素），这种边留在图里
    会把一整块帧位姿带偏；按重叠区中位残差门控掉。丢弃不能少于 N−1 条边，
    否则图会失去连通性，此时保留全部边。
    """

    if len(edges) < len(init) - 1:
        return list(init), []
    sample_cache: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = {}
    current = list(edges)
    dropped: list[tuple[int, int, float]] = []
    transforms = _optimize(
        current,
        init,
        prepared,
        iterations=iterations,
        huber_px=huber_px,
        overlap_only=True,
        sample_cache=sample_cache,
    )
    for _ in range(2):
        medians = _edge_median_errors(current, transforms, prepared, sample_cache)
        keep = [index for index, median in enumerate(medians) if median <= outlier_px]
        if len(keep) == len(current) or len(keep) < len(prepared) - 1:
            break
        dropped.extend(
            (current[index].a, current[index].b, medians[index])
            for index in range(len(current))
            if index not in keep
        )
        current = [current[index] for index in keep]
        transforms = _optimize(
            current,
            transforms,
            prepared,
            iterations=iterations,
            huber_px=huber_px,
            overlap_only=True,
            sample_cache=sample_cache,
        )
    return transforms, dropped
