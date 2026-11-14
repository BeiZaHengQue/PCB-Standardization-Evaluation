"""检测模型冒烟：加载权重、打印类别、对一张图推理并留存结果。

只做验证，不写生产接口。用于确认权重可用、类别顺序、推理耗时和输出框，
结果目录遵循统一留存规范：

    data/test_runs/detector_smoke_<YYYYMMDD_HHMMSS>/

用法：

    .\\.venv\\Scripts\\python.exe tools\\detector_smoke.py `
        --image data\\selftest\\stitched_d1e73a75.jpg
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.config.settings import load_settings
from backend.vision.detector import first_detector_weights

BEIJING = timezone(timedelta(hours=8))
CLASS_COLORS = (
    (0, 180, 0),
    (0, 140, 255),
    (255, 120, 0),
    (180, 0, 180),
    (0, 0, 220),
    (120, 120, 0),
)


def main() -> int:
    parser = argparse.ArgumentParser(description="PCB 检测模型冒烟")
    parser.add_argument(
        "--weights",
        type=Path,
        default=None,
        help="权重路径；不传时与后端同源，取 settings 的权重候选",
    )
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--imgsz", type=int, default=1920, help="推理输入边长")
    parser.add_argument("--conf", type=float, default=0.15, help="置信度阈值")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "data" / "test_runs",
        help="留存根目录（每次自动创建 detector_smoke_<时间> 子目录）",
    )
    args = parser.parse_args()

    if args.weights is None:
        args.weights = first_detector_weights(
            load_settings().detector_weight_candidates
        )
    if args.weights is None:
        raise SystemExit("未找到可用检测权重，请用 --weights 指定")

    for label, path in (("权重", args.weights), ("图片", args.image)):
        if not path.is_file():
            raise SystemExit(f"{label}不存在：{path}")

    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise SystemExit(
            "ultralytics 未安装，请先执行："
            ".\\.venv\\Scripts\\python.exe -m pip install ultralytics"
        ) from exc

    model = YOLO(str(args.weights))
    names = model.names
    print(f"权重：{args.weights}")
    print(f"类别：{names}")

    started = time.perf_counter()
    results = model.predict(
        str(args.image), imgsz=args.imgsz, conf=args.conf, verbose=False
    )
    elapsed = time.perf_counter() - started
    result = results[0]

    boxes: list[dict[str, object]] = []
    annotated = cv2.imread(str(args.image))
    if annotated is None:
        raise SystemExit(f"OpenCV 无法读取图片：{args.image}")
    for box in result.boxes:
        xyxy = [float(value) for value in box.xyxy[0].tolist()]
        class_id = int(box.cls[0])
        confidence = float(box.conf[0])
        boxes.append(
            {
                "class_id": class_id,
                "class_name": names.get(class_id, str(class_id)),
                "confidence": round(confidence, 4),
                "xyxy": [round(value, 1) for value in xyxy],
            }
        )
        color = CLASS_COLORS[class_id % len(CLASS_COLORS)]
        x1, y1, x2, y2 = (int(round(value)) for value in xyxy)
        cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 2)
        label = f"{names.get(class_id, class_id)} {confidence:.2f}"
        cv2.putText(
            annotated, label, (x1, max(12, y1 - 4)),
            cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA,
        )

    run_dir = args.output_dir / f"detector_smoke_{datetime.now(BEIJING):%Y%m%d_%H%M%S}"
    run_dir.mkdir(parents=True, exist_ok=False)
    annotated_path = run_dir / "annotated.jpg"
    cv2.imwrite(str(annotated_path), annotated)
    payload = {
        "weights": str(args.weights),
        "image": str(args.image),
        "image_size": [annotated.shape[1], annotated.shape[0]],
        "imgsz": args.imgsz,
        "conf": args.conf,
        "elapsed_seconds": round(elapsed, 3),
        "class_names": names,
        "boxes_count": len(boxes),
        "boxes": boxes,
    }
    (run_dir / "result.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(f"推理耗时：{elapsed:.3f}s，框数：{len(boxes)}")
    for item in boxes[:10]:
        print(
            f"  {item['class_name']} conf={item['confidence']} "
            f"xyxy={item['xyxy']}"
        )
    print(f"结果已留存：{run_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
