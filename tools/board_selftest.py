"""阶段 B：板面提取/矫正自测与基线。

做三件事：

1. 把六个真实会话的采集帧拼成板图，第一次运行固化到
   ``data/test_runs/board_v1/inputs/``，之后默认复用，不再重拼；
2. 对每张板图跑 ``extract_board``，输出矫正图、轮廓叠加图、掩码与指标；
3. 跑合成真值场景（已知角度与板面尺寸），把角度/尺寸/IoU 量化后与
   ``tools/baselines/board_v1.json`` 比对。

不需要相机，也不需要启动后端：

    .\\.venv\\Scripts\\python.exe tools\\board_selftest.py

重建样本集（拼接行为变化时才需要）：

    .\\.venv\\Scripts\\python.exe tools\\board_selftest.py --rebuild --write-baseline

退出码 0 表示真实图全部提取成功、合成场景达到门槛、基线一致。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.tests.helpers import (  # noqa: E402
    make_background_band_scene,
    make_board_scene,
    make_glare_board_scene,
    make_irregular_board_scene,
    make_occluded_board_scene,
    make_perspective_board_scene,
    make_round_board_scene,
)
from backend.vision.board import BoardOptions, extract_board  # noqa: E402
from backend.vision.stitcher import StitchOptions, stitch_frames  # noqa: E402

DEFAULT_SESSIONS = [
    "be2a9a67",
    "ee181124",
    "40d777e3",
    "d5bae9eb",
    "ab71723d",
    "0ced4a7e",
]
DEFAULT_OUTPUT = PROJECT_ROOT / "data" / "test_runs" / "board_v1"
DEFAULT_BASELINE = PROJECT_ROOT / "tools" / "baselines" / "board_v1.json"
BEIJING = timezone(timedelta(hours=8))

# 合成场景：(名称, 场景构造, 已知旋转角, 已知板面宽高)。None 表示该场景不判这一项。
SYNTHETIC_CASES: list[
    tuple[str, Callable[[], tuple[np.ndarray, np.ndarray]], float | None, tuple[int, int] | None]
] = [
    ("upright", make_board_scene, 0.0, (720, 520)),
    ("rotated-12", lambda: make_board_scene(angle=12.0), 12.0, (720, 520)),
    ("rotated-30", lambda: make_board_scene(angle=30.0), 30.0, (720, 520)),
    ("perspective", make_perspective_board_scene, None, None),
    ("irregular", make_irregular_board_scene, None, None),
    ("glare", make_glare_board_scene, 0.0, (720, 520)),
    ("occluded", make_occluded_board_scene, 0.0, (720, 520)),
    ("round", make_round_board_scene, None, None),
    ("background-band", make_background_band_scene, None, None),
]

# 合成场景门槛。实测值：角度误差 <0.1°，尺寸误差 <0.5%，IoU ≥0.994。
ANGLE_TOLERANCE_DEG = 0.5
SIZE_TOLERANCE_REL = 0.01
MIN_MASK_IOU = 0.98


def load_session_frames(prefix: str) -> tuple[str, list[np.ndarray]]:
    """按会话前缀读取落盘采集帧，顺序与拍摄顺序一致。"""

    sessions_root = PROJECT_ROOT / "data" / "camera" / "sessions"
    registry = json.loads(
        (PROJECT_ROOT / "data" / "file_registry.json").read_text(encoding="utf-8")
    )
    for session_file in sessions_root.glob("*/session.json"):
        session = json.loads(session_file.read_text(encoding="utf-8"))
        session_id = session["session_id"]
        if not session_id.startswith(prefix):
            continue
        frames: list[np.ndarray] = []
        for capture in sorted(session["captures"], key=lambda item: item["sequence"]):
            entry = registry.get(capture["capture_id"])
            if entry is None:
                raise SystemExit(
                    f"会话 {prefix} 的帧 {capture['capture_id']} 不在 file_registry"
                )
            path = PROJECT_ROOT / "data" / entry["relative_path"]
            frame = cv2.imread(str(path))
            if frame is None:
                raise SystemExit(f"无法读取帧 {path}")
            frames.append(frame)
        if len(frames) < 2:
            raise SystemExit(f"会话 {prefix} 只有 {len(frames)} 帧")
        return session_id, frames
    raise SystemExit(f"找不到会话 {prefix}，请检查 data/camera/sessions")


def build_inputs(
    targets: list[str], inputs_dir: Path, manifest_path: Path
) -> dict[str, Any]:
    """拼接六个会话并固化输入图；返回 manifest。"""

    inputs_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "version": 1,
        "created_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "sessions": {},
    }
    for target in targets:
        session_id, frames = load_session_frames(target)
        started = time.perf_counter()
        result = stitch_frames(frames, StitchOptions())
        seconds = time.perf_counter() - started
        if result.image is None or not result.quality.passed:
            raise SystemExit(
                f"{target} 拼接失败：{result.quality.failure_code} "
                f"{result.quality.failure_message}"
            )
        path = inputs_dir / f"{target}_stitched.jpg"
        cv2.imwrite(str(path), result.image, [cv2.IMWRITE_JPEG_QUALITY, 95])
        record = {
            "session_id": session_id,
            "frames": len(frames),
            "canvas": [int(result.image.shape[1]), int(result.image.shape[0])],
            "seconds": round(seconds, 2),
        }
        manifest["sessions"][target] = record
        print(
            f"{target} 固化 {seconds:5.2f}s 帧={record['frames']} "
            f"画布={record['canvas'][0]}x{record['canvas'][1]}"
        )
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def read_manifest(manifest_path: Path) -> dict[str, Any] | None:
    if not manifest_path.is_file():
        return None
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def mask_iou(actual: np.ndarray | None, expected: np.ndarray) -> float:
    if actual is None:
        return 0.0
    left = actual > 0
    right = expected > 0
    union = np.logical_or(left, right).sum()
    if union == 0:
        return 0.0
    return float(np.logical_and(left, right).sum() / union)


def stable_metrics(result, image_shape: tuple[int, ...]) -> dict[str, Any]:
    """只保留可复现的字段；耗时另放，不参与基线比对。"""

    quality = result.quality
    rectified = None
    if result.image is not None:
        rectified = [int(result.image.shape[1]), int(result.image.shape[0])]
    return {
        "passed": quality.passed,
        "failure_code": quality.failure_code,
        "angle": quality.angle,
        "area_ratio": quality.area_ratio,
        "solidity": quality.solidity,
        "contrast": quality.contrast,
        "segmentation_channel": quality.segmentation_channel,
        "touches_edge": quality.touches_edge,
        "warnings": [item["code"] for item in quality.warnings],
        "canvas": [int(image_shape[1]), int(image_shape[0])],
        "rectified": rectified,
    }


def render_overlay(image: np.ndarray, result, name: str, target: Path) -> None:
    canvas = image.copy()
    if result.contour is not None:
        cv2.polylines(
            canvas,
            [np.round(result.contour).astype(np.int32)],
            True,
            (0, 255, 0),
            4,
            cv2.LINE_AA,
        )
    if result.quad is not None:
        quad = np.round(result.quad).astype(np.int32)
        cv2.polylines(canvas, [quad], True, (0, 0, 255), 2, cv2.LINE_AA)
        for index, point in enumerate(quad):
            cv2.circle(canvas, tuple(int(value) for value in point), 10, (0, 255, 255), -1)
            cv2.putText(
                canvas,
                str(index),
                (int(point[0]) + 12, int(point[1]) - 12),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.9,
                (0, 255, 255),
                2,
                cv2.LINE_AA,
            )

    quality = result.quality
    lines = [
        f"{name} passed={quality.passed}",
        f"angle={quality.angle} area={quality.area_ratio} solidity={quality.solidity}",
        f"channel={quality.segmentation_channel} edge={quality.touches_edge}",
        "warnings=" + ",".join(item["code"] for item in quality.warnings),
    ]
    if quality.failure_code:
        lines.append(f"failure={quality.failure_code}")
    box_height = 24 * len(lines) + 12
    box_width = max(len(line) for line in lines) * 11 + 20
    overlay = canvas.copy()
    cv2.rectangle(overlay, (0, 0), (box_width, box_height), (0, 0, 0), -1)
    canvas = cv2.addWeighted(overlay, 0.6, canvas, 0.4, 0)
    for index, line in enumerate(lines):
        cv2.putText(
            canvas,
            line,
            (10, 26 + index * 24),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.65,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )
    cv2.imwrite(str(target), canvas, [cv2.IMWRITE_JPEG_QUALITY, 90])


def evaluate_sessions(
    targets: list[str],
    inputs_dir: Path,
    output_dir: Path,
    options: BoardOptions,
) -> dict[str, Any]:
    outputs_dir = output_dir / "outputs"
    outputs_dir.mkdir(parents=True, exist_ok=True)
    records: dict[str, Any] = {}
    for target in targets:
        path = inputs_dir / f"{target}_stitched.jpg"
        if not path.is_file():
            raise SystemExit(f"缺少输入图 {path}，请加 --rebuild 重新生成")
        image = cv2.imread(str(path))
        if image is None:
            raise SystemExit(f"无法读取 {path}")

        started = time.perf_counter()
        result = extract_board(image, options)
        seconds = time.perf_counter() - started
        record = stable_metrics(result, image.shape)
        record["seconds"] = round(seconds, 3)
        records[target] = record

        if result.image is not None:
            cv2.imwrite(
                str(outputs_dir / f"{target}_rectified.jpg"),
                result.image,
                [cv2.IMWRITE_JPEG_QUALITY, 95],
            )
        if result.mask is not None:
            cv2.imwrite(str(outputs_dir / f"{target}_mask.png"), result.mask)
        render_overlay(image, result, target, outputs_dir / f"{target}_overlay.jpg")

        rectified = record["rectified"]
        print(
            f"{target} 提取 {seconds * 1000:6.0f}ms passed={record['passed']} "
            f"angle={record['angle']} area={record['area_ratio']} "
            f"solidity={record['solidity']} channel={record['segmentation_channel']} "
            f"rectified={rectified} warnings={record['warnings']}"
        )
    return records


def evaluate_synthetic(
    output_dir: Path, options: BoardOptions
) -> tuple[dict[str, Any], list[str]]:
    """跑合成真值场景，返回 (指标, 未达门槛项)。"""

    outputs_dir = output_dir / "outputs"
    outputs_dir.mkdir(parents=True, exist_ok=True)
    records: dict[str, Any] = {}
    problems: list[str] = []
    for name, factory, truth_angle, truth_size in SYNTHETIC_CASES:
        scene, truth = factory()
        started = time.perf_counter()
        result = extract_board(scene, options)
        seconds = time.perf_counter() - started
        record = stable_metrics(result, scene.shape)
        record["iou"] = round(mask_iou(result.mask, truth), 5)
        record["seconds"] = round(seconds, 3)
        if truth_angle is not None:
            record["truth_angle"] = truth_angle
            record["angle_error"] = (
                None
                if result.quality.angle is None
                else round(abs(abs(result.quality.angle) - truth_angle), 3)
            )
        if truth_size is not None:
            record["truth_size"] = list(truth_size)
            if result.image is not None:
                short_side, long_side = sorted(result.image.shape[:2])
                truth_short, truth_long = sorted(truth_size)
                record["size_error"] = round(
                    max(
                        abs(short_side - truth_short) / truth_short,
                        abs(long_side - truth_long) / truth_long,
                    ),
                    4,
                )
            else:
                record["size_error"] = None

        records[name] = record
        if not record["passed"]:
            problems.append(f"{name} 未通过：{record['failure_code']}")
        angle_error = record.get("angle_error")
        if angle_error is not None and angle_error > ANGLE_TOLERANCE_DEG:
            problems.append(
                f"{name} 角度误差 {angle_error}° > {ANGLE_TOLERANCE_DEG}°"
            )
        size_error = record.get("size_error")
        if size_error is not None and size_error > SIZE_TOLERANCE_REL:
            problems.append(
                f"{name} 尺寸误差 {size_error:.2%} > {SIZE_TOLERANCE_REL:.0%}"
            )
        if record["iou"] < MIN_MASK_IOU:
            problems.append(
                f"{name} 掩码 IoU {record['iou']} < {MIN_MASK_IOU}"
            )

        if result.image is not None:
            cv2.imwrite(
                str(outputs_dir / f"synthetic_{name}_rectified.jpg"),
                result.image,
                [cv2.IMWRITE_JPEG_QUALITY, 95],
            )
        if result.mask is not None:
            # 合成场景同时落一张“场景 + 真值/提取轮廓”，方便人工复核。
            scene_overlay = scene.copy()
            if result.contour is not None:
                cv2.polylines(
                    scene_overlay,
                    [np.round(result.contour).astype(np.int32)],
                    True,
                    (0, 255, 0),
                    3,
                    cv2.LINE_AA,
                )
            truth_contours, _ = cv2.findContours(
                truth, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
            )
            cv2.drawContours(scene_overlay, truth_contours, -1, (255, 0, 255), 2)
            cv2.imwrite(
                str(outputs_dir / f"synthetic_{name}_overlay.jpg"),
                scene_overlay,
                [cv2.IMWRITE_JPEG_QUALITY, 90],
            )

        print(
            f"合成 {name:12s} {seconds * 1000:5.0f}ms passed={record['passed']} "
            f"angle={record['angle']} err={record.get('angle_error')} "
            f"size_err={record.get('size_error')} iou={record['iou']}"
        )
    return records, problems


def compare_baseline(
    baseline: dict[str, Any], actual: dict[str, Any]
) -> list[str]:
    """逐项比对稳定字段；浮点用实测可复现的窄容差。"""

    problems: list[str] = []
    tolerances = {
        "angle": 0.05,
        "area_ratio": 0.002,
        "solidity": 0.002,
        "contrast": 0.5,
        "iou": 0.002,
        "angle_error": 0.05,
        "size_error": 0.002,
        # 紧裁边界要经过旋转插值和 bbox 取整，±2px 是数值噪声；真实回归
        # （板面被切或框被背景撑大）是几十像素起步。
        "rectified": 2,
    }
    for group in ("sessions", "synthetic"):
        expected_group = baseline.get(group, {})
        actual_group = actual.get(group, {})
        if set(expected_group) != set(actual_group):
            problems.append(
                f"{group} 集合不一致：期望 {sorted(expected_group)}，"
                f"实际 {sorted(actual_group)}"
            )
            continue
        for name, expected in expected_group.items():
            observed = actual_group[name]
            for key, want in expected.items():
                if key in {"seconds", "truth_angle", "truth_size"}:
                    continue
                got = observed.get(key)
                tolerance = tolerances.get(key)
                if tolerance is not None and isinstance(want, (int, float)) and isinstance(got, (int, float)):
                    if abs(want - got) > tolerance:
                        problems.append(
                            f"{group}/{name} {key}: 期望 {want!r}，实际 {got!r}"
                        )
                elif tolerance is not None and isinstance(want, (list, tuple)) and isinstance(got, (list, tuple)):
                    if len(want) != len(got) or any(
                        abs(float(a) - float(b)) > tolerance
                        for a, b in zip(want, got)
                    ):
                        problems.append(
                            f"{group}/{name} {key}: 期望 {want!r}，实际 {got!r}"
                        )
                elif want != got:
                    problems.append(
                        f"{group}/{name} {key}: 期望 {want!r}，实际 {got!r}"
                    )
    return problems


def write_summary(path: Path, payload: dict[str, Any]) -> None:
    lines = [
        "# 阶段 B 板面提取自测",
        "",
        f"- 生成时间：{payload['generated_at']}",
        f"- 输入目录：`data/test_runs/board_v1/inputs/`",
        "",
        "## 真实会话",
        "",
        "| 会话 | 通过 | 角度 | 面积比 | 实心度 | 通道 | 矫正尺寸 | 告警 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, record in payload["sessions"].items():
        lines.append(
            f"| {name} | {record['passed']} | {record['angle']} | "
            f"{record['area_ratio']} | {record['solidity']} | "
            f"{record['segmentation_channel']} | {record['rectified']} | "
            f"{','.join(record['warnings']) or '-'} |"
        )
    lines.extend(
        [
            "",
            "## 合成真值",
            "",
            "| 场景 | 通过 | 角度误差 | 尺寸误差 | 掩码 IoU |",
            "|---|---|---|---|---|",
        ]
    )
    for name, record in payload["synthetic"].items():
        lines.append(
            f"| {name} | {record['passed']} | {record.get('angle_error', '-')} | "
            f"{record.get('size_error', '-')} | {record['iou']} |"
        )
    lines.extend(
        [
            "",
            "人工复核：`outputs/<会话>_overlay.jpg`（绿色=真实轮廓，红色=矫正四边形），",
            "`outputs/synthetic_<场景>_overlay.jpg`（品红=合成真值，绿色=提取轮廓）。",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="阶段 B 板面提取/矫正自测")
    parser.add_argument(
        "--sessions", default=",".join(DEFAULT_SESSIONS), help="逗号分隔的会话前缀"
    )
    parser.add_argument("--inputs-dir", type=Path, default=DEFAULT_OUTPUT / "inputs")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument(
        "--write-baseline",
        action="store_true",
        help=f"把本次结果写入 {DEFAULT_BASELINE}",
    )
    parser.add_argument(
        "--rebuild", action="store_true", help="重新拼接会话并覆盖固化输入图"
    )
    args = parser.parse_args()

    targets = [item.strip() for item in args.sessions.split(",") if item.strip()]
    if not targets:
        raise SystemExit("--sessions 不能为空")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = args.inputs_dir / "manifest.json"

    manifest = read_manifest(manifest_path)
    missing = [
        target for target in targets if not (args.inputs_dir / f"{target}_stitched.jpg").is_file()
    ]
    if args.rebuild or manifest is None or missing:
        manifest = build_inputs(targets, args.inputs_dir, manifest_path)
    else:
        covered = set(manifest.get("sessions", {}))
        if not set(targets).issubset(covered):
            manifest = build_inputs(targets, args.inputs_dir, manifest_path)

    options = BoardOptions()
    sessions = evaluate_sessions(targets, args.inputs_dir, args.output_dir, options)
    synthetic, synthetic_problems = evaluate_synthetic(args.output_dir, options)
    payload = {
        "version": 1,
        "generated_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "inputs_manifest": manifest,
        "sessions": sessions,
        "synthetic": synthetic,
    }
    (args.output_dir / "metrics.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (args.output_dir / "synthetic.json").write_text(
        json.dumps(synthetic, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    write_summary(args.output_dir / "summary.md", payload)

    problems = list(synthetic_problems)
    failed_sessions = [
        name for name, record in sessions.items() if not record["passed"]
    ]
    for name in failed_sessions:
        problems.append(f"会话 {name} 板面提取未通过：{sessions[name]['failure_code']}")

    if args.write_baseline:
        args.baseline.parent.mkdir(parents=True, exist_ok=True)
        baseline_payload = {
            "version": 1,
            "created_at": payload["generated_at"],
            "sessions": {
                name: {
                    key: value
                    for key, value in record.items()
                    if key not in {"seconds"}
                }
                for name, record in sessions.items()
            },
            "synthetic": {
                name: {
                    key: value
                    for key, value in record.items()
                    if key not in {"seconds"}
                }
                for name, record in synthetic.items()
            },
        }
        args.baseline.write_text(
            json.dumps(baseline_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\n基线已写入 {args.baseline}")
    elif args.baseline.is_file():
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        problems.extend(compare_baseline(baseline, payload))
    else:
        print(f"\n未找到基线 {args.baseline}，跳过比对（可用 --write-baseline 生成）")

    if problems:
        print("\n失败项：")
        for item in problems:
            print(f"  - {item}")
    else:
        print("\n阶段 B 自测通过")
    print(f"产物目录：{args.output_dir}")
    return 0 if not problems else 2


if __name__ == "__main__":
    raise SystemExit(main())
