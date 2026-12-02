"""评估阈值分布标定：真实组 vs 模拟错件组。

用真实套件里的 confirmed 标注，在模板矫正图与对齐后的待测图上算归一化
互相关分数；再用"板面上其他位置"的同尺寸窗口模拟错件，得到对照分布。
类别标签来自当前默认模型（B 组，正常环境）的推理结果，与真实框按 IoU 匹配。

输出全局、按板（同板/跨板）、按类别的分布，用来决定
``region_category_pass_scores`` 该怎么配。

用法：
    .venv/Scripts/python.exe tools/eval_threshold_distribution.py
    .venv/Scripts/python.exe tools/eval_threshold_distribution.py --sim-per-box 3
    .venv/Scripts/python.exe tools/eval_threshold_distribution.py --kits 1657ba37 5eb12975
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.vision.alignment import AlignOptions, align_to_reference  # noqa: E402
from backend.vision.board import BoardOptions, extract_board  # noqa: E402
from backend.vision.detector import DetectorAdapter, DetectorError  # noqa: E402
from backend.vision.pcb_pipeline_detector import PcbPipelineDetector  # noqa: E402
from backend.vision.region_evaluator import (  # noqa: E402
    RegionEvalOptions,
    evaluate_regions,
)

DATA_DIR = ROOT / "data"
# 类别标签用当前默认模型（B 组，正常环境）推理；旧的 14 类权重已删除。
DEFAULT_CONFIG = ROOT / "models" / "pcb_yolo" / "configs" / "pcb_b.yaml"
DETECTION_KINDS = {"detection_uploaded"}
# 对齐内点比例达到稳定线，视为同一块板重拍；否则是跨板。
SAME_BOARD_INLIER = 0.55
# 模型框与真实框的匹配下限；低于它认为模型没框到这个元件。
CLASS_MATCH_IOU = 0.30


@dataclass(slots=True)
class Sample:
    kit_id: str
    image_id: str
    kind: str  # real / anomaly
    class_name: str
    matched: bool
    score: float
    status: str
    offset_px: float | None
    inlier_ratio: float
    detail_ratio: float | None = None


@dataclass(slots=True)
class KitResult:
    kit_id: str
    name: str
    annotations: int
    images: int
    skipped: list[dict[str, str]] = field(default_factory=list)


def load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def file_path(registry: dict[str, Any], file_id: str) -> Path | None:
    record = registry.get(file_id)
    if not record:
        return None
    return DATA_DIR / str(record["relative_path"])


def norm_to_px(bbox: dict[str, float], width: int, height: int) -> tuple[float, ...]:
    x = float(bbox["x"]) * width
    y = float(bbox["y"]) * height
    w = float(bbox["width"]) * width
    h = float(bbox["height"]) * height
    return x, y, x + w, y + h


def px_to_norm(
    box: tuple[float, ...], width: int, height: int
) -> dict[str, float]:
    x1, y1, x2, y2 = box
    return {
        "x": x1 / width,
        "y": y1 / height,
        "width": (x2 - x1) / width,
        "height": (y2 - y1) / height,
    }


def iou_px(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    ix1 = max(a[0], b[0])
    iy1 = max(a[1], b[1])
    ix2 = min(a[2], b[2])
    iy2 = min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0:
        return 0.0
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def inside_board(
    gray: np.ndarray, box: tuple[float, ...], dark_level: int = 25
) -> bool:
    """框内黑像素占比不超过 30%，才当作板内位置。"""

    x1, y1, x2, y2 = (int(round(v)) for v in box)
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(gray.shape[1], x2), min(gray.shape[0], y2)
    if x2 <= x1 or y2 <= y1:
        return False
    patch = gray[y1:y2, x1:x2]
    if patch.size == 0:
        return False
    return float((patch < dark_level).mean()) <= 0.30


def sample_foreign_patch(
    image: np.ndarray,
    gray: np.ndarray,
    target_box: tuple[float, ...],
    real_boxes: list[tuple[float, ...]],
    rng: random.Random,
    *,
    attempts: int = 300,
) -> np.ndarray | None:
    """从板面其他位置取一块与目标框同尺寸的补丁。

    补丁会替换模板图上该框的内容，模拟“标准板这个位置有元件、待测板没有”。
    与任何真实框有重叠的位置都跳过，避免采到元件自身。
    """

    height, width = gray.shape[:2]
    bw = int(round(target_box[2] - target_box[0]))
    bh = int(round(target_box[3] - target_box[1]))
    if bw < 4 or bh < 4 or bw > width or bh > height:
        return None
    for _ in range(attempts):
        sx = rng.randint(0, width - bw)
        sy = rng.randint(0, height - bh)
        candidate = (float(sx), float(sy), float(sx + bw), float(sy + bh))
        if any(iou_px(candidate, other) > 0.0 for other in real_boxes):
            continue
        if not inside_board(gray, candidate):
            continue
        return image[sy : sy + bh, sx : sx + bw].copy()
    return None


def match_classes(
    ann_boxes: list[tuple[float, ...]],
    detections: list[Any],
    width: int,
    height: int,
) -> list[tuple[str, bool, float]]:
    """每个真实框取 IoU 最大的模型框类名；返回 (类名, 是否匹配, IoU)。"""

    det_boxes = [
        (box.x1, box.y1, box.x2, box.y2, box.class_name) for box in detections
    ]
    result: list[tuple[str, bool, float]] = []
    for ann in ann_boxes:
        best_iou = 0.0
        best_name = "未匹配"
        for det in det_boxes:
            value = iou_px(ann, det[:4])
            if value > best_iou:
                best_iou = value
                best_name = det[4]
        result.append(
            (best_name, best_iou >= CLASS_MATCH_IOU, best_iou)
        )
    return result


def percentiles(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"n": 0, "min": None, "p05": None, "p50": None, "p95": None, "max": None}
    array = np.asarray(values, dtype=float)
    return {
        "n": int(array.size),
        "min": round(float(np.min(array)), 4),
        "p05": round(float(np.percentile(array, 5)), 4),
        "p50": round(float(np.percentile(array, 50)), 4),
        "p95": round(float(np.percentile(array, 95)), 4),
        "max": round(float(np.max(array)), 4),
    }


def suggested_threshold(
    real: list[float], anomaly: list[float]
) -> float | None:
    """真实下沿与异常上沿能分开时，取两者中点；否则不可分。"""

    if not real or not anomaly:
        return None
    real_low = float(np.percentile(real, 5))
    anomaly_high = float(np.percentile(anomaly, 95))
    if real_low > anomaly_high:
        return round((real_low + anomaly_high) / 2, 2)
    return None


def process_kit(
    kit_dir: Path,
    registry: dict[str, Any],
    detector: DetectorAdapter,
    options: RegionEvalOptions,
    *,
    sim_per_box: int,
    seed: int,
) -> tuple[list[Sample], KitResult]:
    kit_path = kit_dir / "kit.json"
    if not kit_path.is_file():
        return [], KitResult(kit_dir.name, "", 0, 0, [])
    kit = load_json(kit_path)
    template = kit.get("standard_template") or {}
    rectified_id = template.get("rectified_image_id")
    if not rectified_id:
        return [], KitResult(kit["id"], kit.get("name", ""), 0, 0, [])

    annotations_path = kit_dir / "annotations.json"
    images_path = kit_dir / "images.json"
    if not annotations_path.is_file() or not images_path.is_file():
        return [], KitResult(kit["id"], kit.get("name", ""), 0, 0, [])
    annotations = load_json(annotations_path)
    images = load_json(images_path)

    confirmed = [
        item
        for item in annotations
        if item.get("status") == "confirmed"
        and str(item.get("image_id")) == str(rectified_id)
    ]
    result = KitResult(kit["id"], kit.get("name", ""), len(confirmed), 0)
    if not confirmed:
        return [], result

    reference_path = file_path(registry, str(rectified_id))
    if reference_path is None or not reference_path.is_file():
        result.skipped.append({"reason": "template_file_missing"})
        return [], result
    reference = cv2.imread(str(reference_path), cv2.IMREAD_COLOR)
    if reference is None:
        result.skipped.append({"reason": "template_decode_failed"})
        return [], result
    height, width = reference.shape[:2]

    ann_boxes = [
        norm_to_px(item["bbox_norm"], width, height) for item in confirmed
    ]
    gray = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY)

    # 类别标签直接取已确认标注的 component_name（2026-11-30 改）。
    # 以前用模型在模板图上推理再按 IoU 匹配，旧 14 类模型漏检贴片电阻等类别时
    # 会把大量框标成「未匹配」，按类统计失真；标注类别本来就是人工确认过的。
    class_info = [
        (str(item.get("component_name") or "未分类"), True, 1.0)
        for item in confirmed
    ]

    # 错件模拟在每张待测图上逐框进行：把模板该框的像素替换成板面其他位置的
    # 同尺寸补丁，再和真实待测图比较。随机位置不替换的话，同板重拍处处相似，
    # 模拟不出“错件”。
    rng = random.Random(seed)
    wrong_base = reference.copy()

    moving_images = [
        item
        for item in images
        if item.get("kind") in DETECTION_KINDS
    ]
    result.images = len(moving_images)

    align_options = AlignOptions()
    board_options = BoardOptions()
    real_records = [
        {"id": str(item["id"]), "bbox_norm": item["bbox_norm"]}
        for item in confirmed
    ]

    samples: list[Sample] = []
    for moving_asset in moving_images:
        moving_id = str(moving_asset.get("id"))
        moving_path = file_path(registry, moving_id)
        if moving_path is None or not moving_path.is_file():
            result.skipped.append({"image_id": moving_id, "reason": "file_missing"})
            continue
        moving = cv2.imread(str(moving_path), cv2.IMREAD_COLOR)
        if moving is None:
            result.skipped.append({"image_id": moving_id, "reason": "decode_failed"})
            continue
        board = extract_board(moving, board_options)
        if not board.quality.passed or board.image is None:
            result.skipped.append(
                {"image_id": moving_id, "reason": "board_failed"}
            )
            continue
        alignment = align_to_reference(
            reference, board.image, align_options
        )
        if not alignment.quality.passed or alignment.image is None:
            result.skipped.append(
                {
                    "image_id": moving_id,
                    "reason": f"align_failed: {alignment.quality.failure_code}",
                }
            )
            continue
        aligned = alignment.image
        inlier_ratio = float(alignment.quality.inlier_ratio)

        real_results = evaluate_regions(reference, aligned, real_records, options)
        for index, evaluation in enumerate(real_results):
            if evaluation.score is None:
                continue
            class_name, matched, _ = class_info[index]
            samples.append(
                Sample(
                    kit_id=kit["id"],
                    image_id=moving_id,
                    kind="real",
                    class_name=class_name,
                    matched=matched,
                    score=float(evaluation.score),
                    status=evaluation.status,
                    offset_px=evaluation.offset_px,
                    inlier_ratio=inlier_ratio,
                    detail_ratio=evaluation.detail_ratio,
                )
            )

        if sim_per_box > 0:
            for index, box in enumerate(ann_boxes):
                class_name, matched, _ = class_info[index]
                x1, y1, x2, y2 = (int(round(v)) for v in box)
                x1, y1 = max(0, x1), max(0, y1)
                x2, y2 = min(width, x2), min(height, y2)
                if x2 - x1 < 4 or y2 - y1 < 4:
                    continue
                for repeat in range(sim_per_box):
                    patch = sample_foreign_patch(
                        reference, gray, box, ann_boxes, rng
                    )
                    if patch is None:
                        continue
                    if patch.shape[:2] != (y2 - y1, x2 - x1):
                        patch = cv2.resize(
                            patch, (x2 - x1, y2 - y1),
                            interpolation=cv2.INTER_AREA,
                        )
                    original = wrong_base[y1:y2, x1:x2].copy()
                    wrong_base[y1:y2, x1:x2] = patch
                    record = {
                        "id": f"wrong-{index}-{repeat}",
                        "bbox_norm": px_to_norm(box, width, height),
                    }
                    evaluation = evaluate_regions(
                        wrong_base, aligned, [record], options
                    )[0]
                    wrong_base[y1:y2, x1:x2] = original
                    if evaluation.score is None:
                        continue
                    samples.append(
                        Sample(
                            kit_id=kit["id"],
                            image_id=moving_id,
                            kind="anomaly",
                            class_name=class_name,
                            matched=matched,
                            score=float(evaluation.score),
                            status=evaluation.status,
                            offset_px=evaluation.offset_px,
                            inlier_ratio=inlier_ratio,
                            detail_ratio=evaluation.detail_ratio,
                        )
                    )

    return samples, result


def group_report(
    samples: list[Sample],
    *,
    group_key: str,
    title: str,
) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, list[float]]] = {}
    for sample in samples:
        if group_key == "board":
            label = (
                "同板"
                if sample.inlier_ratio >= SAME_BOARD_INLIER
                else "跨板"
            )
        else:
            label = sample.class_name
        bucket = groups.setdefault(label, {"real": [], "anomaly": []})
        bucket[sample.kind].append(sample.score)

    rows: list[dict[str, Any]] = []
    for label, bucket in sorted(groups.items()):
        real = bucket["real"]
        anomaly = bucket["anomaly"]
        row: dict[str, Any] = {
            "group": title,
            "label": label,
            "real": percentiles(real),
            "anomaly": percentiles(anomaly),
            "suggested": suggested_threshold(real, anomaly),
        }
        if real:
            row["real_below_045"] = int(
                sum(1 for value in real if value < 0.45)
            )
        if anomaly:
            row["anomaly_above_045"] = int(
                sum(1 for value in anomaly if value >= 0.45)
            )
        rows.append(row)
    return rows


def print_table(rows: list[dict[str, Any]]) -> None:
    print(
        f"{'分组':<10}{'标签':<12}{'真实n':>6}{'真实min':>9}{'真实p05':>9}"
        f"{'真实p50':>9}{'异常n':>7}{'异常p95':>9}{'异常max':>9}"
        f"{'建议阈值':>9}"
    )
    for row in rows:
        real = row["real"]
        anomaly = row["anomaly"]
        suggested = row["suggested"]
        print(
            f"{row['group']:<10}{row['label'][:10]:<12}"
            f"{real['n']:>6}{(real['min'] if real['min'] is not None else '-'):>9}"
            f"{(real['p05'] if real['p05'] is not None else '-'):>9}"
            f"{(real['p50'] if real['p50'] is not None else '-'):>9}"
            f"{anomaly['n']:>7}"
            f"{(anomaly['p95'] if anomaly['p95'] is not None else '-'):>9}"
            f"{(anomaly['max'] if anomaly['max'] is not None else '-'):>9}"
            f"{(suggested if suggested is not None else '不可分'):>9}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kits", nargs="*", default=None, help="套件 id 前缀")
    parser.add_argument("--sim-per-box", type=int, default=3)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--out",
        type=Path,
        default=DATA_DIR / "selftest" / "threshold_distribution_20261030",
    )
    args = parser.parse_args()

    registry = load_json(DATA_DIR / "file_registry.json")
    detector = PcbPipelineDetector(DEFAULT_CONFIG)
    if not detector.available():
        print("检测配置或 ultralytics 不可用，类别标签会全部是「未匹配」")
    options = RegionEvalOptions()

    kit_dirs = sorted(path for path in (DATA_DIR / "kits").iterdir() if path.is_dir())
    if args.kits:
        wanted = tuple(args.kits)
        kit_dirs = [
            path for path in kit_dirs if path.name.startswith(wanted)
        ]

    all_samples: list[Sample] = []
    kit_results: list[KitResult] = []
    for kit_dir in kit_dirs:
        samples, result = process_kit(
            kit_dir,
            registry,
            detector,
            options,
            sim_per_box=args.sim_per_box,
            seed=args.seed,
        )
        if samples:
            print(
                f"套件 {kit_dir.name[:8]} 标注 {result.annotations} 张，"
                f"待测图 {result.images} 张，样本 {len(samples)}"
            )
        for item in result.skipped:
            print(f"  跳过 {item}")
        all_samples.extend(samples)
        kit_results.append(result)

    if not all_samples:
        print("没有可用样本")
        return 1

    rows = [
        *group_report(all_samples, group_key="global", title="全局"),
        *group_report(all_samples, group_key="board", title="按板"),
        *group_report(all_samples, group_key="class", title="按类"),
    ]
    print()
    print_table(rows)

    args.out.mkdir(parents=True, exist_ok=True)
    payload = {
        "samples": [asdict(sample) for sample in all_samples],
        "groups": rows,
        "kits": [
            {
                "kit_id": item.kit_id,
                "name": item.name,
                "annotations": item.annotations,
                "images": item.images,
                "skipped": item.skipped,
            }
            for item in kit_results
            if item.annotations
        ],
    }
    (args.out / "distribution.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (args.out / "samples.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "kit_id",
                "image_id",
                "kind",
                "class_name",
                "matched",
                "score",
                "status",
                "offset_px",
                "inlier_ratio",
            ]
        )
        for sample in all_samples:
            writer.writerow(
                [
                    sample.kit_id,
                    sample.image_id,
                    sample.kind,
                    sample.class_name,
                    sample.matched,
                    f"{sample.score:.4f}",
                    sample.status,
                    sample.offset_px,
                    f"{sample.inlier_ratio:.4f}",
                ]
            )
    print()
    print(f"结果已写入 {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
