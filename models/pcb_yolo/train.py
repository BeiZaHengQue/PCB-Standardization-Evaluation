# -*- coding: utf-8 -*-
"""YOLO 训练入口（等价于 yolo detect train ...，方便在脚本里调参）

  python train.py --epochs 2 --imgsz 320 --model yolov8n.pt --name smoke   # 烟雾测试
  python train.py --epochs 150 --imgsz 640 --model yolo26s.pt --name pcb26s # 正式训练

--seq-scan：把 ultralytics 扫描 label 的进程池换成本进程串行实现。
无命名管道权限的环境（如 DSH 沙箱）必须加，否则报 PermissionError [WinError 5]。
"""
import argparse
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("YOLO_CONFIG_DIR", str(ROOT / ".ultralytics"))

from ultralytics import YOLO  # noqa: E402


def _patch_sequential_scan():
    """无进程池环境下的降级：把所有用到 multiprocessing ThreadPool 的地方换成本进程 map。

    ultralytics 至少三处会起进程池：data/dataset.py(扫 label)、data/base.py(缓存图片)、
    data/loaders.py。Windows 沙箱里建命名管道会被拒（WinError 5），全部降级成串行。
    """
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

    for name in (
        "ultralytics.data.dataset",
        "ultralytics.data.base",
        "ultralytics.data.loaders",
        "ultralytics.utils.downloads",
    ):
        try:
            m = importlib.import_module(name)
            if hasattr(m, "ThreadPool"):
                m.ThreadPool = _SeqPool
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(ROOT / "dataset" / "data.yaml"))
    ap.add_argument("--model", default="yolo26s.pt")
    ap.add_argument("--epochs", type=int, default=100)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--device", default="0")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--name", default="pcb")
    ap.add_argument("--patience", type=int, default=30)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--seq-scan", action="store_true", help="无命名管道环境用（DSH 沙箱）")
    ap.add_argument("--resume", default=None, help="从 last.pt 续训，只需给权重路径")
    ap.add_argument("--multi-scale", type=float, default=0.0,
                    help="多尺度训练幅度（如 0.5 = imgsz±50%%），混尺度数据时建议 0.5")
    ap.add_argument("--plots", action="store_true", help="画图（中文类别名需配字体）")
    args = ap.parse_args()

    if args.seq_scan:
        _patch_sequential_scan()

    if args.resume:
        model = YOLO(args.resume)
        model.train(resume=True)
        return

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
        patience=args.patience,
        cos_lr=True,
        close_mosaic=max(1, min(20, args.epochs // 5)),
        plots=args.plots,
        cache="ram",
        seed=args.seed,
        multi_scale=args.multi_scale,
    )


if __name__ == "__main__":
    main()
