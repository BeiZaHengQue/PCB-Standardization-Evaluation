"""批量板面提取/矫正：把一批带背景的 PCB 照片转成回正、紧裁后的板图。

只做 ``backend.vision.board.extract_board`` 这一步，**不做板面对齐**
（``normalization.normalize_pair`` 需要套件标准图，属于评测链路，训练集用不上）。
参数沿用默认 ``BoardOptions``，与服务端评测、自测工具完全一致，避免训练集和
推理时的板面口径漂移。

用法：

    .\\.venv\\Scripts\\python.exe tools\\rectify_images.py `
        --input D:\\datasets\\pcb_raw --output D:\\datasets\\pcb_rectified --recursive

    # 额外导出掩码和矫正四边形叠加图，方便人工抽查
    .\\.venv\\Scripts\\python.exe tools\\rectify_images.py `
        --input D:\\datasets\\pcb_raw --output D:\\datasets\\pcb_rectified `
        --recursive --mask --overlay

输出目录结构与输入一致，文件名不变、扩展名统一为 ``.jpg``；``metrics.json``
记录每张的提取质量与失败原因。提取失败的图不落盘，只记在报告里。

退出码：正常跑完返回 0；一张都没成功返回 2（通常是路径或参数写错）。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.vision.board import BoardOptions, BoardResult, extract_board  # noqa: E402
from backend.vision.image_ops import load_bgr_image  # noqa: E402

BEIJING = timezone(timedelta(hours=8))
DEFAULT_EXTENSIONS = ("jpg", "jpeg", "png", "bmp", "tif", "tiff", "webp")


def collect_inputs(
    source: Path, *, recursive: bool, extensions: set[str]
) -> list[Path]:
    """列出待处理图片；单文件输入也支持。"""

    if source.is_file():
        return [source]
    if not source.is_dir():
        raise SystemExit(f"输入路径不存在：{source}")

    pattern = "**/*" if recursive else "*"
    paths = [
        path
        for path in source.glob(pattern)
        if path.is_file() and path.suffix.lower().lstrip(".") in extensions
    ]
    return sorted(paths)


def unique_target(root: Path, relative: Path, taken: set[Path]) -> Path:
    """同名不同扩展（a.jpg 与 a.png）会撞到同一个目标名，加序号避免静默覆盖。"""

    target = root / relative.with_suffix(".jpg")
    if target not in taken:
        taken.add(target)
        return target
    index = 2
    while True:
        candidate = target.with_name(f"{target.stem}_{index}.jpg")
        if candidate not in taken:
            taken.add(candidate)
            return candidate
        index += 1


def write_jpeg(path: Path, image: np.ndarray, quality: int) -> bool:
    """按字节写盘，绕开 OpenCV 在 Windows 上的中文路径问题。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buffer = cv2.imencode(
        ".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality]
    )
    if not ok:
        return False
    buffer.tofile(str(path))
    return True


def write_png(path: Path, image: np.ndarray) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buffer = cv2.imencode(".png", image)
    if not ok:
        return False
    buffer.tofile(str(path))
    return True


def render_overlay(source: np.ndarray, result: BoardResult) -> np.ndarray:
    """原图 + 真实轮廓（绿）+ 矫正四边形（红），用来抽查提取是否贴合板边。"""

    canvas = source.copy()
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
            cv2.circle(
                canvas,
                tuple(int(value) for value in point),
                10,
                (0, 255, 255),
                -1,
            )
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
    return canvas


def record_item(
    source: Path,
    result: BoardResult,
    *,
    target: Path | None,
    mask_path: Path | None = None,
    overlay_path: Path | None = None,
) -> dict[str, object]:
    quality = result.quality
    return {
        "src": str(source),
        "out": str(target) if target is not None else None,
        "mask": str(mask_path) if mask_path is not None else None,
        "overlay": str(overlay_path) if overlay_path is not None else None,
        "passed": quality.passed,
        "failure_code": quality.failure_code,
        "failure_message": quality.failure_message,
        "angle": quality.angle,
        "area_ratio": quality.area_ratio,
        "solidity": quality.solidity,
        "segmentation_channel": quality.segmentation_channel,
        "touches_edge": quality.touches_edge,
        "warnings": [item["code"] for item in quality.warnings],
        "size": (
            [int(result.image.shape[1]), int(result.image.shape[0])]
            if result.image is not None
            else None
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="批量板面提取/矫正（只做 extract_board，不做板面对齐）"
    )
    parser.add_argument(
        "--input", type=Path, required=True, help="输入图片或目录"
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="输出目录（结构保持不变）"
    )
    parser.add_argument(
        "--recursive", action="store_true", help="递归处理子目录"
    )
    parser.add_argument(
        "--extensions",
        default=",".join(DEFAULT_EXTENSIONS),
        help="逗号分隔的图片扩展名（默认 jpg,jpeg,png,bmp,tif,tiff,webp）",
    )
    parser.add_argument(
        "--quality", type=int, default=95, help="输出 JPEG 质量（默认 95）"
    )
    parser.add_argument(
        "--mask", action="store_true", help="同时导出原图坐标的板面掩码 PNG"
    )
    parser.add_argument(
        "--overlay",
        action="store_true",
        help="同时导出原图上的轮廓/四边形叠加图，便于人工抽查",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="指标报告路径（默认 <output>/metrics.json）",
    )
    parser.add_argument(
        "--quiet", action="store_true", help="只打印汇总，不逐张输出"
    )
    args = parser.parse_args()

    if not 1 <= args.quality <= 100:
        raise SystemExit("--quality 必须在 1~100 之间")

    extensions = {
        item.strip().lower().lstrip(".")
        for item in args.extensions.split(",")
        if item.strip()
    }
    inputs = collect_inputs(
        args.input, recursive=args.recursive, extensions=extensions
    )
    if not inputs:
        raise SystemExit(f"没有找到可处理的图片：{args.input}")

    output_root = args.output
    input_root = args.input if args.input.is_dir() else args.input.parent
    if output_root.resolve() == input_root.resolve():
        raise SystemExit(
            "--output 不能与输入目录相同：矫正图会以 JPEG 重新编码覆盖原图"
        )
    output_root.mkdir(parents=True, exist_ok=True)
    report_path = args.report or (output_root / "metrics.json")
    if args.report is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)

    base = args.input if args.input.is_dir() else args.input.parent
    options = BoardOptions()
    taken: set[Path] = set()
    items: list[dict[str, object]] = []
    failures: dict[str, int] = {}

    for index, source in enumerate(inputs, start=1):
        relative = source.relative_to(base) if source != base else Path(source.name)
        target = unique_target(output_root, relative, taken)
        if target.resolve() == source.resolve():
            raise SystemExit(f"输出会覆盖原图，请更换 --output：{source}")

        image = load_bgr_image(source)
        if image is None:
            item = {
                "src": str(source),
                "out": None,
                "passed": False,
                "failure_code": "image_unreadable",
                "failure_message": "图片无法读取或解码失败",
            }
            items.append(item)
            failures["image_unreadable"] = failures.get("image_unreadable", 0) + 1
            if not args.quiet:
                print(f"[{index}/{len(inputs)}] 读取失败 {source}")
            continue

        result = extract_board(image, options)
        mask_path = None
        overlay_path = None
        if result.image is not None:
            if not write_jpeg(target, result.image, args.quality):
                raise SystemExit(f"写入失败：{target}")
            if args.mask and result.mask is not None:
                mask_path = output_root / "masks" / relative.with_suffix(".png")
                write_png(mask_path, result.mask)
            if args.overlay:
                overlay_path = (
                    output_root / "overlays" / relative.with_suffix(".jpg")
                )
                write_jpeg(overlay_path, render_overlay(image, result), 90)
        else:
            target = None

        item = record_item(
            source,
            result,
            target=target,
            mask_path=mask_path,
            overlay_path=overlay_path,
        )
        items.append(item)
        if not result.quality.passed:
            code = str(result.quality.failure_code or "unknown")
            failures[code] = failures.get(code, 0) + 1

        if not args.quiet:
            size = item["size"]
            print(
                f"[{index}/{len(inputs)}] {source.name} "
                f"passed={item['passed']} angle={item['angle']} "
                f"size={size if size else '-'} "
                f"failure={item['failure_code'] or '-'}"
            )

    passed = sum(1 for item in items if item["passed"])
    payload = {
        "version": 1,
        "generated_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "input": str(args.input),
        "output": str(output_root),
        "options": asdict(options),
        "total": len(items),
        "passed": passed,
        "failed": len(items) - passed,
        "failures": failures,
        "items": items,
    }
    report_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(
        f"\n完成：{len(items)} 张，成功 {passed}，失败 {len(items) - passed}"
    )
    for code, count in sorted(failures.items()):
        print(f"  - {code}: {count} 张")
    print(f"报告：{report_path}")
    return 0 if passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
