# -*- coding: utf-8 -*-
"""阈值扫描：在 val 上找 B 组的最优后处理组合（F1 / 误报权衡）。

  python sweep_thresholds.py --dataset dataset_b --det runs/pcb_b_det/weights/best.pt --cls runs/pcb_b_cls/weights/best.pt --priors rules_b.json
"""
import argparse
import itertools
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def run(dataset, det, cls, priors, tile, conf1, conf2, cross, imgsz):
    cmd = [sys.executable, str(ROOT / "eval_two_stage.py"),
           "--dataset", dataset, "--det", det, "--cls", cls,
           "--tile", str(tile), "--imgsz", str(imgsz), "--priors", priors,
           "--conf1", str(conf1), "--conf2", str(conf2), "--rules",
           "--cross-iou", str(cross)]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    m = re.search(r"recall=([\d.]+)\s+类别正确=([\d.]+)\s+误报=(\d+)", out)
    if not m:
        return None
    return float(m.group(1)), float(m.group(2)), int(m.group(3))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="dataset_b")
    ap.add_argument("--det", default="runs/pcb_b_det/weights/best.pt")
    ap.add_argument("--cls", default="runs/pcb_b_cls/weights/best.pt")
    ap.add_argument("--priors", default="rules_b.json")
    ap.add_argument("--tile", type=int, default=0)
    ap.add_argument("--imgsz", nargs="*", type=int, default=[640])
    ap.add_argument("--conf1", nargs="*", type=float, default=[0.08, 0.10])
    ap.add_argument("--conf2", nargs="*", type=float, default=[0.30, 0.50])
    ap.add_argument("--cross", nargs="*", type=float, default=[0.10, 0.20])
    args = ap.parse_args()

    print(f"{'imgsz':>6}{'conf1':>7}{'conf2':>7}{'cross':>7}   {'召回':>6}{'类别':>7}{'误报':>6}{'F1(类别)':>9}")
    rows = []
    for imgsz, c1, c2, cr in itertools.product(args.imgsz, args.conf1, args.conf2, args.cross):
        r = run(args.dataset, args.det, args.cls, args.priors, args.tile, c1, c2, cr, imgsz)
        if not r:
            print(f"{imgsz:>6}{c1:>7}{c2:>7}{cr:>7}   解析失败")
            continue
        rec, cls_acc, fp = r
        f1 = 2 * rec * cls_acc / (rec + cls_acc) if rec + cls_acc else 0
        rows.append((f1, rec, cls_acc, fp, imgsz, c1, c2, cr))
        print(f"{imgsz:>6}{c1:>7}{c2:>7}{cr:>7}   {rec:>6.3f}{cls_acc:>7.3f}{fp:>6}{f1:>9.3f}")

    if rows:
        rows.sort(key=lambda r: -r[0])
        b = rows[0]
        print(f"\n最优 F1={b[0]:.3f}: imgsz={b[4]} conf1={b[5]} conf2={b[6]} cross_iou={b[7]} "
              f"(召回 {b[1]:.3f} / 类别 {b[2]:.3f} / 误报 {b[3]})")
        fewest = min(rows, key=lambda r: (r[3], -r[1]))
        print(f"最少误报 {fewest[3]} 个: imgsz={fewest[4]} conf1={fewest[5]} conf2={fewest[6]} "
              f"cross_iou={fewest[7]} (召回 {fewest[1]:.3f} / 类别 {fewest[2]:.3f})")


if __name__ == "__main__":
    main()
