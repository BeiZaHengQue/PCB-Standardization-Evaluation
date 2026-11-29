# -*- coding: utf-8 -*-
"""L2 训练：元件裁剪图 -> 分类器。

  python train_cls.py --data crops22 --epochs 60 --imgsz 224
  python train_cls.py --data crops22 --model yolo26n-cls.yaml      # 无预训练（离线）

--seq-scan：DSH 沙箱里必须加（无命名管道权限）。
"""
import argparse
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("YOLO_CONFIG_DIR", str(ROOT / ".ultralytics"))

from ultralytics import YOLO  # noqa: E402


def _patch_sequential_scan():
    import importlib

    class _SeqPool:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def imap(self, func, iterable):
            return map(func, iterable)

    for name in ("ultralytics.data.dataset", "ultralytics.data.base",
                 "ultralytics.data.loaders", "ultralytics.utils.downloads"):
        try:
            m = importlib.import_module(name)
            if hasattr(m, "ThreadPool"):
                m.ThreadPool = _SeqPool
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "crops22"))
    ap.add_argument("--model", default="yolo26n-cls.yaml")
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--imgsz", type=int, default=224)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--device", default="0")
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--name", default="pcb_cls")
    ap.add_argument("--seq-scan", action="store_true")
    args = ap.parse_args()

    if args.seq_scan:
        _patch_sequential_scan()

    model = YOLO(args.model)
    model.train(
        data=args.data,
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        device=args.device,
        workers=args.workers,
        project=str(ROOT / "runs"),
        name=args.name,
        exist_ok=True,
        plots=False,
        seed=0,
        # 小样本 + 长尾：适度增广，别用太狠的
        fliplr=0.5, flipud=0.2, degrees=15, translate=0.05, scale=0.3,
        hsv_h=0.015, hsv_s=0.3, hsv_v=0.3,
    )


if __name__ == "__main__":
    main()
