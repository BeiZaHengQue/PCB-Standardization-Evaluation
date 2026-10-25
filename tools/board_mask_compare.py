"""阶段 B：对比板面 mask 的三种边界处理方式。

实验只改“矫正图边缘如何压黑”，不改 ``extract_board`` 的分割、四边形与单应
矩阵，三种方式共用同一份矫正后的原始像素：

- ``current``：现状，用未简化的真实轮廓填充 mask；
- ``smooth``：在矫正空间对 mask 做高斯平滑后取半阈值，抹掉逐像素锯齿；
- ``geometry``：在矫正空间拟合板型（圆角矩形 / 椭圆），按拟合形状生成 mask，
  拟合不上（IoU 低于门槛）时退回 ``smooth``。

用法：

    .\\.venv\\Scripts\\python.exe tools\\board_mask_compare.py
    .\\.venv\\Scripts\\python.exe tools\\board_mask_compare.py --no-detect
    .\\.venv\\Scripts\\python.exe tools\\board_mask_compare.py --targets be2a9a67 40d777e3

新拍的会话可以直接离线拼接后再对比（不依赖后端，也不改动 board_v1）：

    .\\.venv\\Scripts\\python.exe tools\\board_mask_compare.py --sessions <前缀> [...]

产物写到 ``data/test_runs/board_sessions/inputs/``，可用 ``--stitch-dir`` 改。

检测权重按 ``backend.config.settings`` 的扫描顺序查找；找不到时自动跳过检测。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.config.settings import load_settings  # noqa: E402
from backend.vision.alignment import align_to_reference  # noqa: E402
from backend.vision.board import BoardOptions, extract_board  # noqa: E402
from backend.vision.detector import YoloDetector, first_detector_weights  # noqa: E402
from backend.vision.stitcher import StitchOptions, stitch_frames  # noqa: E402
from tools.board_selftest import load_session_frames  # noqa: E402

DEFAULT_INPUTS = PROJECT_ROOT / "data" / "test_runs" / "board_v1" / "inputs"
DEFAULT_OUTPUT = PROJECT_ROOT / "data" / "test_runs" / "board_mask_compare"
DEFAULT_STITCH_DIR = PROJECT_ROOT / "data" / "test_runs" / "board_sessions" / "inputs"
DEFAULT_TARGETS = (
    "be2a9a67",
    "ee181124",
    "40d777e3",
    "d5bae9eb",
    "ab71723d",
    "0ced4a7e",
)
# 同一块板的两次拼接，用于对齐实验。
PAIRS = (("d5bae9eb", "ee181124"), ("0ced4a7e", "ab71723d"))
MODES = ("current", "smooth", "geometry")

# 拟合模型与当前 mask 的 IoU 低于该值时，视为板型不匹配，退回平滑。
# 实测六张真实板图：圆角矩形 0.990–0.994，胶囊形 0.980–0.991，椭圆模型
# 只有 0.936–0.946（说明这几块板是胶囊/圆角矩形，不是椭圆）。
GEOMETRY_MIN_IOU = 0.975
# 平滑模式的高斯 sigma（相对短边）。
SMOOTH_SIGMA_RATIO = 0.005


def warped_views(
    scene: np.ndarray, result
) -> tuple[np.ndarray, np.ndarray]:
    """把原图与 mask 投到矫正坐标系；两者使用与产品代码相同的插值。"""

    height, width = result.image.shape[:2]
    raw = cv2.warpPerspective(
        scene,
        result.homography,
        (width, height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0),
    )
    mask = cv2.warpPerspective(
        result.mask,
        result.homography,
        (width, height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    return raw, mask


def apply_mask(raw: np.ndarray, mask: np.ndarray) -> np.ndarray:
    alpha = (mask.astype(np.float32) / 255.0)[:, :, None]
    return np.clip(raw.astype(np.float32) * alpha, 0, 255).astype(np.uint8)


def smooth_mask(mask: np.ndarray) -> np.ndarray:
    """高斯平滑后取半阈值：只抹边界锯齿，基本不改变板的面积。"""

    height, width = mask.shape
    sigma = max(1.0, min(height, width) * SMOOTH_SIGMA_RATIO)
    blurred = cv2.GaussianBlur(mask.astype(np.float32), (0, 0), sigma)
    return (blurred >= 127.5).astype(np.uint8) * 255


def _largest_contour(mask: np.ndarray) -> np.ndarray | None:
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    return contour if cv2.contourArea(contour) > 0 else None


def _iou(left: np.ndarray, right: np.ndarray) -> float:
    a = left > 0
    b = right > 0
    union = np.logical_or(a, b).sum()
    if union == 0:
        return 0.0
    return float(np.logical_and(a, b).sum() / union)


def _render_roundrect(
    shape: tuple[int, int], bbox: tuple[int, int, int, int], radius: float
) -> np.ndarray:
    """按外接矩形和圆角半径画圆角矩形（半径 0 即直角矩形）。"""

    height, width = shape
    x, y, w, h = bbox
    limit = max(0, min(w, h) // 2 - 1)
    r = int(round(min(max(0.0, radius), float(limit))))
    canvas = np.zeros((height, width), dtype=np.uint8)
    # 圆角矩形 = 横竖两条中央带 + 四个角圆的并集。只画内缩矩形加角圆会在
    # 半径接近短边一半时丢掉中间区域（胶囊形只剩两个圆）。
    cv2.rectangle(canvas, (x + r, y), (x + w - 1 - r, y + h - 1), 255, -1)
    cv2.rectangle(canvas, (x, y + r), (x + w - 1, y + h - 1 - r), 255, -1)
    if r > 0:
        for cx, cy in (
            (x + r, y + r),
            (x + w - 1 - r, y + r),
            (x + r, y + h - 1 - r),
            (x + w - 1 - r, y + h - 1 - r),
        ):
            cv2.circle(canvas, (cx, cy), r, 255, -1)
    return canvas


def _fit_roundrect(
    mask: np.ndarray, contour: np.ndarray
) -> tuple[np.ndarray, float, float]:
    """在外接矩形内搜索圆角半径，取与当前 mask IoU 最高的圆角矩形。"""

    x, y, w, h = cv2.boundingRect(contour)
    best = (None, 0.0, -1.0)
    limit = max(0.0, min(w, h) / 2.0 - 1.0)
    for step in range(41):
        radius = limit * step / 40.0
        model = _render_roundrect(mask.shape, (x, y, w, h), radius)
        iou = _iou(mask, model)
        if iou > best[2]:
            best = (model, radius, iou)
    return best


def _fit_ellipse(
    mask: np.ndarray, contour: np.ndarray
) -> tuple[np.ndarray, float] | None:
    if len(contour) < 5:
        return None
    ellipse = cv2.fitEllipse(contour)
    model = np.zeros_like(mask)
    cv2.ellipse(model, ellipse, 255, -1)
    return model, _iou(mask, model)


def _deviation_stats(mask: np.ndarray, model: np.ndarray) -> tuple[float, float]:
    """mask 的外轮廓点到模型边界的距离：p50 / p95（像素）。"""

    contour = _largest_contour(mask)
    if contour is None:
        return 0.0, 0.0
    # 模型铺满画布时（矩形板）内部没有零像素，距离变换会返回 FLT_MAX；
    # 补一圈零边界，把画布边缘当作模型边界。
    padded = cv2.copyMakeBorder(model, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    inside = cv2.distanceTransform(padded, cv2.DIST_L2, 5)[1:-1, 1:-1]
    outside = cv2.distanceTransform(255 - model, cv2.DIST_L2, 5)
    points = contour.reshape(-1, 2)
    xs = np.clip(np.round(points[:, 0]).astype(np.int32), 0, mask.shape[1] - 1)
    ys = np.clip(np.round(points[:, 1]).astype(np.int32), 0, mask.shape[0] - 1)
    values = np.where(model[ys, xs] > 0, inside[ys, xs], outside[ys, xs])
    return (
        float(np.percentile(values, 50)),
        float(np.percentile(values, 95)),
    )


def geometry_mask(mask: np.ndarray) -> tuple[np.ndarray, str, float]:
    """拟合板型生成 mask；返回 (mask, 模型名, 与当前 mask 的 IoU)。"""

    contour = _largest_contour(mask)
    if contour is None:
        return smooth_mask(mask), "smooth(no-contour)", 0.0

    candidates: list[tuple[str, np.ndarray, float]] = []
    roundrect, _radius, rect_iou = _fit_roundrect(mask, contour)
    candidates.append(("rounded-rect", roundrect, rect_iou))
    ellipse = _fit_ellipse(mask, contour)
    if ellipse is not None:
        candidates.append(("ellipse", ellipse[0], ellipse[1]))

    name, model, iou = max(candidates, key=lambda item: item[2])
    if iou < GEOMETRY_MIN_IOU:
        return smooth_mask(mask), f"smooth(fallback {name} IoU={iou:.4f})", iou
    return model, name, iou


def boundary_points(mask: np.ndarray) -> int:
    contour = _largest_contour(mask)
    if contour is None:
        return 0
    approx = cv2.approxPolyDP(contour, 1.0, True)
    return len(approx)


def diff_stats(
    base: np.ndarray, other: np.ndarray, short_side: int
) -> tuple[float, float]:
    """差异像素占比，以及其中落在距边界 2% 带内的比例。"""

    distance = _border_distance(*base.shape[:2])
    changed = np.any(np.abs(base.astype(np.int16) - other.astype(np.int16)) > 8, axis=2)
    total = int(changed.sum())
    if total == 0:
        return 0.0, 100.0
    inner = changed & (distance > short_side * 0.02)
    return float(total / changed.size * 100), float(inner.sum() / total * 100)


def _border_distance(height: int, width: int) -> np.ndarray:
    border = np.ones((height, width), dtype=np.uint8) * 255
    border[1:-1, 1:-1] = 0
    return cv2.distanceTransform(border, cv2.DIST_L2, 5)


def box_iou(a, b) -> float:
    x1, y1 = max(a.x1, b.x1), max(a.y1, b.y1)
    x2, y2 = min(a.x2, b.x2), min(a.y2, b.y2)
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    area_a = max(0.0, a.x2 - a.x1) * max(0.0, a.y2 - a.y1)
    area_b = max(0.0, b.x2 - b.x1) * max(0.0, b.y2 - b.y1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def match_boxes(base: list, other: list, threshold: float = 0.9):
    """贪心匹配；返回 (匹配数, 平均 IoU, 仅 base 有的框, 仅 other 有的框)。"""

    used: set[int] = set()
    ious: list[float] = []
    only_base: list = []
    for box in base:
        best, best_index = 0.0, None
        for index, candidate in enumerate(other):
            if index in used or candidate.class_id != box.class_id:
                continue
            value = box_iou(box, candidate)
            if value > best:
                best, best_index = value, index
        if best_index is not None and best >= threshold:
            used.add(best_index)
            ious.append(best)
        else:
            only_base.append(box)
    only_other = [
        candidate for index, candidate in enumerate(other) if index not in used
    ]
    return len(ious), float(np.mean(ious)) if ious else 0.0, only_base, only_other


def stitch_sessions(prefixes: list[str], target_dir: Path) -> None:
    """离线拼接已落盘的会话，产物命名为 ``<前缀>_stitched.jpg``。"""

    target_dir.mkdir(parents=True, exist_ok=True)
    for prefix in prefixes:
        session_id, frames = load_session_frames(prefix)
        result = stitch_frames(frames, StitchOptions())
        if result.image is None or not result.quality.passed:
            raise SystemExit(
                f"{prefix} 拼接失败：{result.quality.failure_code} "
                f"{result.quality.failure_message}"
            )
        path = target_dir / f"{prefix}_stitched.jpg"
        cv2.imwrite(str(path), result.image, [cv2.IMWRITE_JPEG_QUALITY, 95])
        print(
            f"{prefix}: 会话 {session_id} {len(frames)} 帧 -> {path} "
            f"({result.image.shape[1]}x{result.image.shape[0]})"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="板面 mask 三种边界处理对比")
    parser.add_argument("--inputs", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--sessions",
        nargs="*",
        default=None,
        help="会话前缀；给出时先离线拼接，默认写到 board_sessions/inputs",
    )
    parser.add_argument(
        "--stitch-dir", type=Path, default=DEFAULT_STITCH_DIR,
        help="离线拼接产物目录（未显式给 --inputs 时作为输入目录）",
    )
    parser.add_argument("--targets", nargs="*", default=None)
    parser.add_argument("--no-detect", action="store_true", help="跳过 YOLO 检测")
    args = parser.parse_args()

    if args.sessions:
        inputs_dir = args.inputs or args.stitch_dir
        stitch_sessions(args.sessions, inputs_dir)
        args.inputs = inputs_dir
    else:
        args.inputs = args.inputs or DEFAULT_INPUTS
    args.targets = args.targets or (args.sessions or list(DEFAULT_TARGETS))

    args.output.mkdir(parents=True, exist_ok=True)
    opts = BoardOptions()
    boards: dict[str, object] = {}
    images: dict[str, dict[str, np.ndarray]] = {}

    print("== 1. 拟合与差异（相对 current）")
    print(
        "target        model              IoU     p50/p95 dev(px)  "
        "smooth差异  geometry差异  边界点 current/smooth/geometry"
    )
    for target in args.targets:
        scene_path = args.inputs / f"{target}_stitched.jpg"
        scene = cv2.imread(str(scene_path))
        if scene is None:
            raise SystemExit(f"无法读取 {scene_path}")
        board = extract_board(scene, opts)
        if board.image is None:
            raise SystemExit(f"{target} 板提取失败：{board.quality.failure_message}")
        boards[target] = board
        raw, mask = warped_views(scene, board)
        geo_mask, model_name, geo_iou = geometry_mask(mask)
        masks = {"current": mask, "smooth": smooth_mask(mask), "geometry": geo_mask}
        modes = {name: apply_mask(raw, masks[name]) for name in MODES}
        images[target] = modes

        short_side = min(mask.shape[:2])
        deviation = "-"
        if geo_iou >= GEOMETRY_MIN_IOU:
            # 重新取一次选中的模型，用于量化三种 mask 与理想边界的偏差。
            contour = _largest_contour(mask)
            roundrect, _r, rect_iou = _fit_roundrect(mask, contour)
            ellipse = _fit_ellipse(mask, contour)
            candidates = [("rounded-rect", roundrect, rect_iou)]
            if ellipse is not None:
                candidates.append(("ellipse", ellipse[0], ellipse[1]))
            model = max(candidates, key=lambda item: item[2])[1]
            values = [_deviation_stats(masks[name], model) for name in MODES]
            deviation = (
                f"{values[0][0]:.1f}/{values[0][1]:.1f}, "
                f"{values[1][0]:.1f}/{values[1][1]:.1f}, "
                f"{values[2][0]:.1f}/{values[2][1]:.1f}"
            )

        smooth_ratio, _ = diff_stats(modes["current"], modes["smooth"], short_side)
        geo_ratio, _ = diff_stats(modes["current"], modes["geometry"], short_side)
        points = "/".join(str(boundary_points(masks[name])) for name in MODES)
        print(
            f"{target:12s} {model_name:20s} {geo_iou:6.4f}  {deviation:18s}  "
            f"{smooth_ratio:5.2f}%      {geo_ratio:5.2f}%      {points}"
        )
        for name in MODES:
            cv2.imwrite(str(args.output / f"{target}_{name}.jpg"), modes[name])

    print("\n== 2. 对齐（同一块板的两次拼接）")
    for reference, moving in PAIRS:
        if reference not in images or moving not in images:
            continue
        for name in MODES:
            alignment = align_to_reference(
                images[reference][name], images[moving][name]
            )
            quality = alignment.quality
            print(
                f"{reference} <- {moving} [{name:8s}] passed={quality.passed} "
                f"inliers={quality.inliers} ratio={quality.inlier_ratio} "
                f"error={quality.reprojection_error} overlap={quality.overlap_ratio}"
            )

    if args.no_detect:
        return

    print("\n== 3. 检测（current 为基准）")
    settings = load_settings()
    weights = first_detector_weights(settings.detector_weight_candidates)
    if weights is None:
        print("未找到检测权重，跳过")
        return
    print(f"权重：{weights}")
    detector = YoloDetector(
        weights, imgsz=settings.detector_imgsz, conf=settings.detector_conf
    )
    for target in args.targets:
        base_boxes = detector.detect(images[target]["current"])
        print(f"{target}: current={len(base_boxes)} 框")
        for name in ("smooth", "geometry"):
            boxes = detector.detect(images[target][name])
            matched, mean_iou, missing, extra = match_boxes(base_boxes, boxes)
            print(
                f"    {name:8s}: {len(boxes)} 框 匹配={matched} "
                f"平均IoU={mean_iou:.4f} 丢失={len(missing)} 新增={len(extra)}"
            )


if __name__ == "__main__":
    main()
