# -*- coding: utf-8 -*-
"""流水线编排：加完标注后，一条命令把 数据 -> 训练 -> 评估 全跑完。

  # 1) 新数据（LabelMe 目录）-> 数据集 -> 裁剪图 -> 几何先验
  python pipeline.py refresh --src D:\\datasets\\pcb_rectified

  # 2) 训练 L1 检测 + L2 分类
  python pipeline.py train --det-model .\\weights\\yolo26n.pt --epochs 250 --cls-epochs 60 --seq-scan

  # 3) 评估（四层串联）
  python pipeline.py eval

  # 一把梭
  python pipeline.py all --src D:\\datasets\\pcb_rectified --seq-scan

每一步都是独立可重跑的；`refresh` 会先清空 dataset/images、dataset/labels。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _call(mod_name: str, argv: list[str]):
    """复用各脚本的 main()，避免 subprocess（沙箱里管道会被拒）"""
    import importlib
    mod = importlib.import_module(mod_name)
    old = sys.argv
    sys.argv = [mod_name] + [str(a) for a in argv]
    try:
        mod.main()
    finally:
        sys.argv = old


def cmd_refresh(a):
    print("\n=== [1/3] LabelMe -> YOLO 数据集 ===")
    argv = ["--src", a.src, "--dst", str(ROOT / a.dataset)]
    if a.alias:
        argv += ["--alias", a.alias]
    if a.mode:
        argv += ["--mode", a.mode]
    _call("labelme2yolo", argv)

    print("\n=== [2/3] 生成分类裁剪图 ===")
    _call("make_crops", ["--dataset", a.dataset, "--out", a.crops, "--pad", str(a.pad)])

    print("\n=== [3/3] 重算 L3 几何先验 ===")
    _call("rules", ["--dataset", a.dataset, "--out", "rules_priors.json"])


def cmd_train(a):
    print("\n=== L1 训练检测器 ===")
    det_argv = ["--data", f"{a.dataset}/data.yaml", "--model", a.det_model,
                "--epochs", a.epochs, "--imgsz", a.imgsz, "--batch", a.batch,
                "--workers", a.workers, "--name", a.det_name,
                "--patience", a.patience, "--multi-scale", a.multi_scale]
    if a.seq_scan:
        det_argv.append("--seq-scan")
    _call("train", det_argv)

    print("\n=== L2 训练分类器 ===")
    cls_argv = ["--data", a.crops, "--model", a.cls_model, "--epochs", a.cls_epochs,
                "--imgsz", a.cls_imgsz, "--batch", a.cls_batch, "--name", a.cls_name]
    if a.seq_scan:
        cls_argv.append("--seq-scan")
    _call("train_cls", cls_argv)


def cmd_eval(a):
    print("\n=== 四层串联评估 ===")
    det = a.det_weights or f"runs/{a.det_name}/weights/best.pt"
    cls = a.cls_weights or f"runs/{a.cls_name}/weights/best.pt"
    det = det if Path(det).is_absolute() else str(ROOT / det)
    cls = cls if Path(cls).is_absolute() else str(ROOT / cls)
    argv = ["--det", det, "--cls", cls, "--tile", a.tile, "--conf1", a.conf1,
            "--conf2", a.conf2, "--cross-iou", a.cross_iou, "--dump-fp"]
    if a.no_rules:
        pass
    else:
        argv.append("--rules")
    _call("eval_two_stage", argv)


def main():
    ap = argparse.ArgumentParser(description="PCB 元件识别流水线")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--dataset", default="dataset")
        p.add_argument("--crops", default="crops22")

    # refresh
    p = sub.add_parser("refresh", help="标注 -> 数据集 -> 裁剪图 -> 先验")
    common(p)
    p.add_argument("--src", required=True, help="LabelMe 标注目录（含 json+jpg）")
    p.add_argument("--alias", default=None, help="类别合并表，如 alias_merge.json")
    p.add_argument("--mode", default="detect", choices=["detect", "seg"])
    p.add_argument("--pad", type=float, default=0.15)
    p.set_defaults(func=cmd_refresh)

    # train
    p = sub.add_parser("train", help="训练 L1 检测 + L2 分类")
    common(p)
    p.add_argument("--det-model", default="yolo26n.pt")
    p.add_argument("--cls-model", default="yolo26n-cls.pt")
    p.add_argument("--epochs", default=250)
    p.add_argument("--cls-epochs", default=60)
    p.add_argument("--imgsz", default=640)
    p.add_argument("--cls-imgsz", default=224)
    p.add_argument("--batch", default=4, help="小数据集务必保持小 batch（15 张图 batch16 = 每 epoch 1 步）")
    p.add_argument("--cls-batch", default=32)
    p.add_argument("--workers", default=0)
    p.add_argument("--patience", default=40)
    p.add_argument("--multi-scale", default=0.0, help="多尺度训练幅度；混尺度数据建议 0.5")
    p.add_argument("--det-name", default="pcb_det")
    p.add_argument("--cls-name", default="pcb_cls")
    p.add_argument("--seq-scan", action="store_true", help="无命名管道环境（DSH 沙箱）")
    p.set_defaults(func=cmd_train)

    # eval
    p = sub.add_parser("eval", help="评估并输出每类指标")
    p.add_argument("--det-name", default="pcb26n_b4")
    p.add_argument("--cls-name", default="pcb_cls")
    p.add_argument("--det-weights", default=None)
    p.add_argument("--cls-weights", default=None)
    p.add_argument("--tile", default=320)
    p.add_argument("--conf1", default=0.10)
    p.add_argument("--conf2", default=0.30)
    p.add_argument("--cross-iou", default=0.10)
    p.add_argument("--no-rules", action="store_true")
    p.set_defaults(func=cmd_eval)

    # all
    p = sub.add_parser("all", help="refresh + train + eval")
    common(p)
    p.add_argument("--src", required=True)
    p.add_argument("--alias", default=None)
    p.add_argument("--mode", default="detect", choices=["detect", "seg"])
    p.add_argument("--pad", type=float, default=0.15)
    p.add_argument("--det-model", default="yolo26n.pt")
    p.add_argument("--cls-model", default="yolo26n-cls.pt")
    p.add_argument("--epochs", default=250)
    p.add_argument("--cls-epochs", default=60)
    p.add_argument("--imgsz", default=640)
    p.add_argument("--cls-imgsz", default=224)
    p.add_argument("--batch", default=4)
    p.add_argument("--cls-batch", default=32)
    p.add_argument("--workers", default=0)
    p.add_argument("--patience", default=40)
    p.add_argument("--multi-scale", default=0.0, help="多尺度训练幅度；混尺度数据建议 0.5")
    p.add_argument("--det-name", default="pcb_det")
    p.add_argument("--cls-name", default="pcb_cls")
    p.add_argument("--seq-scan", action="store_true")
    p.add_argument("--tile", default=320)
    p.add_argument("--conf1", default=0.10)
    p.add_argument("--conf2", default=0.30)
    p.add_argument("--cross-iou", default=0.10)
    p.add_argument("--no-rules", action="store_true")
    p.add_argument("--det-weights", default=None)
    p.add_argument("--cls-weights", default=None)

    def cmd_all(a):
        cmd_refresh(a)
        cmd_train(a)
        cmd_eval(a)
        print("\n完成。配置文件记得把 det_weights/cls_weights 指向新权重："
              f"runs/{a.det_name}/weights/best.pt / runs/{a.cls_name}/weights/best.pt")

    p.set_defaults(func=cmd_all)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
