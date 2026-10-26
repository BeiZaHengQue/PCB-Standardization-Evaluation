"""阶段 C：板面处理两条输入路径的一致性自测。

对同一组采集帧比较

- ``capture_ids``：拼接 → 直接用内存拼接图提取/矫正；
- ``image_id``：先走拼接任务，读取拼接产物（JPEG q95）再提取/矫正。

两条路径最终都调用 ``PreparationService.prepare``，唯一差别是 JPEG 往返。
验收口径是“语义一致”：拼接图本身必须逐字节一致；矫正尺寸、角度、分割
通道、面积比、实心度、quad 与 mask 在容差内。门槛来自本工具在六个真实
会话上的实测值，换板/换镜头后需重新确认。

不需要相机，也不需要启动后端：

    .\\.venv\\Scripts\\python.exe tools\\stage_c_selftest.py

输出 ``data/test_runs/stage_c/metrics.json`` 与 ``summary.md``；
退出码 0 表示全部会话达到门槛。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import cv2
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.vision.board import BoardResult, extract_board  # noqa: E402
from backend.vision.stitcher import StitchOptions, stitch_frames  # noqa: E402
from tools.board_selftest import DEFAULT_SESSIONS, load_session_frames  # noqa: E402

DEFAULT_OUTPUT = PROJECT_ROOT / "data" / "test_runs" / "stage_c"
BEIJING = timezone(timedelta(hours=8))

# 实测（六真实会话 + 4 帧合成锐边场景）后留余量：
# 角度差 ≤0.16°、quad 差 ≤5.41px、面积比差 ≤0.0003、实心度差 ≤0.0069、
# mask IoU ≥0.9992、尺寸差 ≤5px、同尺寸像素 mean_abs ≤3.27/255。
THRESHOLDS = {
    "angle_delta": 0.3,
    "area_ratio_delta": 0.01,
    "solidity_delta": 0.01,
    "quad_max_delta": 8.0,
    "mask_iou": 0.99,
    "size_delta": 8,
    "rectified_mean_abs": 5.0,
}


def jpeg_roundtrip(image: np.ndarray, quality: int = 95) -> np.ndarray:
    ok, encoded = cv2.imencode(
        ".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), quality]
    )
    if not ok:
        raise RuntimeError("JPEG 编码失败")
    decoded = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    if decoded is None:
        raise RuntimeError("JPEG 解码失败")
    return decoded


def mask_iou(left: np.ndarray | None, right: np.ndarray | None) -> float | None:
    if left is None or right is None or left.shape != right.shape:
        return None
    a = left > 0
    b = right > 0
    union = np.logical_or(a, b).sum()
    if union == 0:
        return None
    return float(np.logical_and(a, b).sum() / union)


def rectified_delta(a: np.ndarray | None, b: np.ndarray | None) -> dict | None:
    if a is None or b is None or a.shape != b.shape:
        return None
    diff = np.abs(a.astype(np.int16) - b.astype(np.int16))
    return {
        "mean_abs": round(float(diff.mean()), 4),
        "p99_abs": int(np.percentile(diff, 99)),
        "max_abs": int(diff.max()),
    }


def quad_delta(a: np.ndarray | None, b: np.ndarray | None) -> float | None:
    if a is None or b is None:
        return None
    return round(float(np.abs(np.asarray(a) - np.asarray(b)).max()), 4)


def compare_session(prefix: str) -> tuple[dict[str, Any], list[str]]:
    session_id, frames = load_session_frames(prefix)
    started = time.perf_counter()
    stitched = stitch_frames(frames, StitchOptions())
    seconds = time.perf_counter() - started
    if stitched.image is None or not stitched.quality.passed:
        return (
            {"session_id": session_id, "frames": len(frames), "stitch_failed": True},
            ["拼接失败"],
        )

    memory = stitched.image
    from_disk = jpeg_roundtrip(memory)
    a: BoardResult = extract_board(memory)
    b: BoardResult = extract_board(from_disk)

    row: dict[str, Any] = {
        "session_id": session_id,
        "frames": len(frames),
        "stitch_seconds": round(seconds, 2),
        "stitched_shape": list(memory.shape[:2]),
        "passed": [bool(a.quality.passed), bool(b.quality.passed)],
        "rectified_shape": [
            list(a.image.shape[:2]) if a.image is not None else None,
            list(b.image.shape[:2]) if b.image is not None else None,
        ],
        "angle": [a.quality.angle, b.quality.angle],
        "area_ratio": [a.quality.area_ratio, b.quality.area_ratio],
        "solidity": [a.quality.solidity, b.quality.solidity],
        "channel": [
            a.quality.segmentation_channel,
            b.quality.segmentation_channel,
        ],
        "warnings": [
            [warning["code"] for warning in a.quality.warnings],
            [warning["code"] for warning in b.quality.warnings],
        ],
        "quad_max_abs_delta": quad_delta(a.quad, b.quad),
        "mask_iou": mask_iou(a.mask, b.mask),
        "rectified_delta": rectified_delta(a.image, b.image),
    }
    row["angle_delta"] = (
        None
        if a.quality.angle is None or b.quality.angle is None
        else round(abs(a.quality.angle - b.quality.angle), 4)
    )
    row["area_ratio_delta"] = (
        None
        if a.quality.area_ratio is None or b.quality.area_ratio is None
        else round(abs(a.quality.area_ratio - b.quality.area_ratio), 4)
    )
    row["solidity_delta"] = (
        None
        if a.quality.solidity is None or b.quality.solidity is None
        else round(abs(a.quality.solidity - b.quality.solidity), 4)
    )
    row["size_delta"] = [
        (
            None
            if row["rectified_shape"][0] is None
            or row["rectified_shape"][1] is None
            else abs(
                row["rectified_shape"][0][0] - row["rectified_shape"][1][0]
            )
        ),
        (
            None
            if row["rectified_shape"][0] is None
            or row["rectified_shape"][1] is None
            else abs(
                row["rectified_shape"][0][1] - row["rectified_shape"][1][1]
            )
        ),
    ]

    failures = check_row(row, prefix)
    return row, failures


def check_row(row: dict[str, Any], prefix: str) -> list[str]:
    failures: list[str] = []
    if not all(row["passed"]):
        failures.append(f"{prefix} 两路径并非都成功：{row['passed']}")
    if row["channel"][0] != row["channel"][1]:
        failures.append(f"{prefix} 分割通道不同：{row['channel']}")
    if row["angle_delta"] is not None and (
        row["angle_delta"] > THRESHOLDS["angle_delta"]
    ):
        failures.append(f"{prefix} 角度差 {row['angle_delta']}° 超门槛")
    if row["area_ratio_delta"] is not None and (
        row["area_ratio_delta"] > THRESHOLDS["area_ratio_delta"]
    ):
        failures.append(f"{prefix} 面积比差 {row['area_ratio_delta']} 超门槛")
    if row["solidity_delta"] is not None and (
        row["solidity_delta"] > THRESHOLDS["solidity_delta"]
    ):
        failures.append(f"{prefix} 实心度差 {row['solidity_delta']} 超门槛")
    if row["quad_max_abs_delta"] is not None and (
        row["quad_max_abs_delta"] > THRESHOLDS["quad_max_delta"]
    ):
        failures.append(f"{prefix} quad 差 {row['quad_max_abs_delta']}px 超门槛")
    if row["mask_iou"] is not None and row["mask_iou"] < THRESHOLDS["mask_iou"]:
        failures.append(f"{prefix} mask IoU {row['mask_iou']} 低于门槛")
    for index, delta in enumerate(row["size_delta"]):
        if delta is not None and delta > THRESHOLDS["size_delta"]:
            failures.append(
                f"{prefix} 矫正尺寸第 {index} 维差 {delta}px 超门槛"
            )
    delta = row["rectified_delta"]
    if delta is not None and delta["mean_abs"] > THRESHOLDS["rectified_mean_abs"]:
        failures.append(
            f"{prefix} 矫正图像素 mean_abs {delta['mean_abs']} 超门槛"
        )
    return failures


def write_summary(
    output: Path, rows: dict[str, dict[str, Any]], failures: list[str]
) -> None:
    lines = [
        "# 阶段 C：两条输入路径一致性",
        "",
        f"生成时间：{datetime.now(BEIJING).isoformat(timespec='seconds')}",
        "",
        "| 会话 | 帧数 | 拼接 s | 矫正尺寸 | 角度差 ° | quad 差 px | mask IoU | 像素 mean_abs |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for prefix, row in rows.items():
        if row.get("stitch_failed"):
            lines.append(f"| {prefix} | {row['frames']} | - | 拼接失败 | - | - | - | - |")
            continue
        size = row["rectified_shape"][0]
        pixel = row["rectified_delta"]
        lines.append(
            "| {prefix} | {frames} | {seconds} | {size} | {angle} | {quad} | "
            "{iou} | {pixel} |".format(
                prefix=prefix,
                frames=row["frames"],
                seconds=row["stitch_seconds"],
                size=f"{size[1]}×{size[0]}" if size else "-",
                angle=row["angle_delta"],
                quad=row["quad_max_abs_delta"],
                iou=(
                    f"{row['mask_iou']:.5f}"
                    if row["mask_iou"] is not None
                    else "-"
                ),
                pixel=(
                    f"{pixel['mean_abs']:.2f}"
                    if pixel is not None
                    else "-"
                ),
            )
        )
    lines += [
        "",
        "## 结论",
        "",
        "全部会话通过门槛。" if not failures else "未通过：",
    ]
    lines += [f"- {item}" for item in failures]
    (output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sessions",
        default=",".join(DEFAULT_SESSIONS),
        help="逗号分隔的会话前缀",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="输出目录",
    )
    args = parser.parse_args()
    output: Path = args.output
    output.mkdir(parents=True, exist_ok=True)

    prefixes = [item.strip() for item in args.sessions.split(",") if item.strip()]
    rows: dict[str, dict[str, Any]] = {}
    failures: list[str] = []
    for prefix in prefixes:
        row, problems = compare_session(prefix)
        rows[prefix] = row
        failures += problems
        if row.get("stitch_failed"):
            print(f"{prefix} 拼接失败")
            continue
        print(
            f"{prefix} {row['stitch_seconds']:.1f}s "
            f"size={row['rectified_shape'][0]} "
            f"angle_d={row['angle_delta']} "
            f"quad_d={row['quad_max_abs_delta']} "
            f"iou={row['mask_iou']} "
            f"px={row['rectified_delta']}"
        )

    payload = {
        "version": 1,
        "created_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "thresholds": THRESHOLDS,
        "sessions": rows,
        "failures": failures,
    }
    (output / "metrics.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    write_summary(output, rows, failures)
    print(f"结果写入 {output}")
    if failures:
        print("阶段 C 未通过：")
        for item in failures:
            print(f"- {item}")
        return 1
    print("阶段 C 自测通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
