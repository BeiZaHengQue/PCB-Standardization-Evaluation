# -*- coding: utf-8 -*-
"""两阶段串联评估：L1 切片检出候选 -> L2 裁图分类。

对比三件事（同一批 val 图、同一批真值框）：
  1) 检测器自带类别：每个 GT 框找 IoU 最高的预测，看它的类别对不对
  2) L2 分类器：把 GT 框裁出来送分类器，看 top-1
  3) 两阶段端到端：切片候选 -> 分类 -> 匹配 GT，看 recall / 类别正确率 / 误报数

  python eval_two_stage.py --det runs/pcb26n_b4/weights/best.pt --cls runs/pcb_cls/weights/best.pt
"""
import argparse
import json
import os
from collections import Counter
from pathlib import Path

import numpy as np
import yaml
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("YOLO_CONFIG_DIR", str(ROOT / ".ultralytics"))

from rules import apply_rules  # noqa: E402
from tile_predict import iou_matrix, make_tiles, nms  # noqa: E402


def load_gt(path, w, h):
    boxes, labels = [], []
    if path is None or not path.is_file():
        return np.zeros((0, 4)), np.zeros((0,), dtype=int)
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        c, xc, yc, bw, bh = line.split()
        c, xc, yc, bw, bh = int(c), *map(float, (xc, yc, bw, bh))
        boxes.append([(xc - bw / 2) * w, (yc - bh / 2) * h, (xc + bw / 2) * w, (yc + bh / 2) * h])
        labels.append(c)
    return np.array(boxes, dtype=float), np.array(labels, dtype=int)


def crop_pad(im, box, pad=0.15):
    W, H = im.size
    x1, y1, x2, y2 = box
    px, py = (x2 - x1) * pad, (y2 - y1) * pad
    return im.crop((max(0, int(x1 - px)), max(0, int(y1 - py)),
                    min(W, int(x2 + px) + 1), min(H, int(y2 + py) + 1)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--det", default=str(ROOT / "runs/pcb26n_b4/weights/best.pt"))
    ap.add_argument("--cls", default=str(ROOT / "runs/pcb_cls/weights/best.pt"))
    ap.add_argument("--split", default="val")
    ap.add_argument("--dataset", default="dataset",
                    help="数据集目录（含 data.yaml / images / labels），默认 dataset")
    ap.add_argument("--tile", type=int, default=320)
    ap.add_argument("--imgsz", type=int, default=640, help="检测输入尺寸（与训练一致最稳）")
    ap.add_argument("--overlap", type=float, default=0.25)
    ap.add_argument("--conf1", type=float, default=0.10, help="候选层阈值（偏低，保召回）")
    ap.add_argument("--conf2", type=float, default=0.30, help="分类层阈值，低于则判 unknown")
    ap.add_argument("--rules", action="store_true", help="启用 L3 规则层")
    ap.add_argument("--priors", default=str(ROOT / "rules_priors.json"))
    ap.add_argument("--same-cls-iou", type=float, default=0.55)
    ap.add_argument("--min-side", type=float, default=6)
    ap.add_argument("--tol-lo", type=float, default=0.4, help="尺寸下限 = tol_lo * p5")
    ap.add_argument("--tol-hi", type=float, default=2.5, help="尺寸上限 = tol_hi * p95")
    ap.add_argument("--aspect-tol", type=float, default=1.6)
    ap.add_argument("--aspect-lo", type=float, default=0.6, help="长宽比下限系数（p5×该值以下拒）")
    ap.add_argument("--cross-iou", type=float, default=0.35, help="跨类去重 IoU")
    ap.add_argument("--dump-fp", action="store_true", help="统计误报的来源分布")
    ap.add_argument("--save-dir", default=None, help="保存最终框叠加图")
    args = ap.parse_args()

    from ultralytics import YOLO
    det = YOLO(args.det)
    cls = YOLO(args.cls)
    single = len(det.names) == 1
    ds = Path(args.dataset)
    if not ds.is_absolute():
        ds = ROOT / ds
    names = yaml.safe_load((ds / "data.yaml").read_text(encoding="utf-8"))["names"]
    if isinstance(names, dict):
        names = [names[i] for i in sorted(names)]
    id_of = {n: i for i, n in enumerate(names)}
    priors, rule_stats = {}, Counter()
    fp_band, fp_cls = Counter(), Counter()
    if args.rules:
        priors = json.loads(Path(args.priors).read_text(encoding="utf-8"))

    imgs = sorted((ds / "images" / args.split).iterdir())
    tot = Counter()
    per_cls = Counter()      # (类名, 'ok'/'bad')
    tiles_all = []
    for p in imgs:
        im = Image.open(p).convert("RGB")
        W, H = im.size
        gt, gt_cls = load_gt(ds / "labels" / args.split / f"{p.stem}.txt", W, H)

        # ---- L1: 切片候选（类别先不看） ----
        cands, scores = [], []
        if args.tile and args.tile < min(W, H):
            tiles = make_tiles(W, H, args.tile, args.overlap)
            crops = [im.crop((x, y, x + tw, y + th)) for x, y, tw, th in tiles]
            res = det.predict(crops, conf=args.conf1, imgsz=args.imgsz, verbose=False)
            for (x0, y0, _, _), r in zip(tiles, res):
                if len(r.boxes):
                    b = r.boxes.xyxy.cpu().numpy()
                    b[:, [0, 2]] += x0
                    b[:, [1, 3]] += y0
                    cands.append(b)
                    scores.append(r.boxes.conf.cpu().numpy())
        else:
            r = det.predict(p, conf=args.conf1, imgsz=args.imgsz, verbose=False)[0]
            if len(r.boxes):
                cands.append(r.boxes.xyxy.cpu().numpy())
                scores.append(r.boxes.conf.cpu().numpy())
        bx = np.concatenate(cands) if cands else np.zeros((0, 4))
        sc = np.concatenate(scores) if scores else np.zeros((0,))
        if len(bx):
            keep = nms(bx, sc, 0.5)
            bx, sc = bx[keep], sc[keep]

        # ---- 基线：检测器自带类别（每个 GT 取 IoU 最高的预测） ----
        # 单类检测器没有类别信息，这一段跳过
        det_ok = 0
        if len(gt) and not single:
            rr = det.predict(p, conf=0.05, imgsz=args.imgsz, verbose=False)[0]
            if len(rr.boxes):
                pb = rr.boxes.xyxy.cpu().numpy()
                pc = rr.boxes.cls.cpu().numpy().astype(int)
                m2 = iou_matrix(gt, pb)
                for gi in range(len(gt)):
                    j = int(m2[gi].argmax())
                    ok = m2[gi, j] >= 0.5 and pc[j] == gt_cls[gi]
                    det_ok += int(ok)
                    per_cls[(names[gt_cls[gi]], "det_ok" if ok else "det_bad")] += 1

        # ---- L2: 把 GT 框裁出来单独分类 ----
        if len(gt):
            crops = [crop_pad(im, b) for b in gt]
            res = cls.predict(crops, imgsz=224, verbose=False)
            cls_names = cls.names
            ok = 0
            for gi, rr in enumerate(res):
                pred_name = cls_names[int(rr.probs.top1)]
                conf = float(rr.probs.top1conf)
                good = (pred_name == names[gt_cls[gi]]) and conf >= args.conf2
                ok += int(good)
                per_cls[(names[gt_cls[gi]], "cls_ok" if good else "cls_bad")] += 1
            tot["cls_top1"] += ok
        else:
            ok = 0

        # ---- 两阶段端到端：候选 -> 分类 -> (可选)L3 规则 -> 匹配 ----
        two_ok = fp = matched = 0
        if len(bx):
            crops = [crop_pad(im, b) for b in bx]
            res = cls.predict(crops, imgsz=224, verbose=False)
            ids = np.array([id_of.get(cls.names[int(rr.probs.top1)], -1) for rr in res])
            cfs = np.array([float(rr.probs.top1conf) for rr in res])
            keep = np.ones(len(bx), dtype=bool)
            if args.rules:
                keep, st = apply_rules(bx, cfs, np.maximum(ids, 0), names, priors,
                                       tol=(args.tol_lo, args.tol_hi), aspect_tol=args.aspect_tol, aspect_lo=args.aspect_lo,
                                       same_cls_iou=args.same_cls_iou, cross_iou=args.cross_iou,
                                       min_side=args.min_side)
                keep &= ids >= 0
                for k, v in st.items():
                    rule_stats[k] += v
            else:
                keep &= ids >= 0
            kx, kcfs, kids = bx[keep], cfs[keep], ids[keep]
            tot["kept"] += len(kx)
            if len(gt):
                m = iou_matrix(gt, kx)
                used = set()
                for gi in range(len(gt)):
                    order = np.argsort(-m[gi])
                    hit = None
                    for pi in order:
                        if m[gi, pi] < 0.5:
                            break
                        if pi not in used:
                            hit = int(pi)
                            break
                    if hit is None:
                        continue
                    used.add(hit)
                    matched += 1
                    if kids[hit] == gt_cls[gi] and kcfs[hit] >= args.conf2:
                        two_ok += 1
            keeps = (kx, kcfs, kids)
            fp = len(kx) - matched
            if args.save_dir:
                from predict_show import draw_box, get_font
                im2 = im.copy()
                d2 = ImageDraw.Draw(im2)
                f2 = get_font(11)
                for b, cf2, cd in zip(kx, kcfs, kids):
                    draw_box(d2, b, f"{names[cd]} {cf2:.2f}", (255, 60, 60), f2)
                outdir = Path(args.save_dir)
                outdir.mkdir(parents=True, exist_ok=True)
                im2.save(outdir / f"{p.stem}_final.png")
            if args.dump_fp and len(kx):
                mi = iou_matrix(gt, kx) if len(gt) else np.zeros((0, len(kx)))
                for pi in range(len(kx)):
                    if pi in used:
                        continue
                    best = float(mi[:, pi].max()) if len(gt) else 0.0
                    fp_band["部分重叠(0.1~0.5)" if best > 0.1 else "完全无重叠"] += 1
                    fp_cls[names[kids[pi]]] += 1

        tot["gt"] += len(gt)
        tot["det_ok"] += det_ok
        tot["matched"] += matched
        tot["two_ok"] += two_ok
        tot["fp"] += fp
        tot["cand"] += len(bx)
        print(f"{p.stem:<20} GT={len(gt):>3} 检出={matched:>3} 端到端正确={two_ok:>3} 误报={fp:>3}")

    n = max(1, tot["gt"])
    print("\n=== 汇总（{} 张图 / {} 个真值框）===".format(len(imgs), tot["gt"]))
    print(f"① 检测器自带类别 top-1 : " + ("n/a（单类检测器）" if single else
          f"{tot['det_ok'] / n:.3f}  ({tot['det_ok']}/{tot['gt']})"))
    print(f"② L2 分类器 top-1      : {tot['cls_top1'] / n:.3f}  ({tot['cls_top1']}/{tot['gt']})")
    print(f"③ 两阶段端到端         : recall={tot['matched'] / n:.3f}  "
          f"类别正确={tot['two_ok'] / n:.3f}  "
          f"误报={tot['fp']} 个（候选 {tot['cand']} 个，送分类 {tot['kept']} 个）")
    print(f"   端到端「检出且类别对」: {tot['two_ok'] / n:.3f}")
    if rule_stats:
        print("   L3 规则剔除:", dict(rule_stats), f"共 {sum(rule_stats.values())} 个框")
    if args.dump_fp:
        print("\n误报来源:")
        for k, v in fp_band.most_common():
            print(f"  {k:<16} {v}")
        print("  按预测类别:", dict(fp_cls.most_common(8)))

    print("\n按类别（检出即判对/判错）:")
    classes = sorted({k[0] for k in per_cls})
    for c in classes:
        d_ok, d_bad = per_cls[(c, "det_ok")], per_cls[(c, "det_bad")]
        c_ok, c_bad = per_cls[(c, "cls_ok")], per_cls[(c, "cls_bad")]
        if d_ok + d_bad == 0 and c_ok + c_bad == 0:
            continue
        det_s = "n/a" if single else f"{d_ok}/{d_ok + d_bad}"
        print(f"  {c:<10} 检测器 {det_s:<8} 分类器 {c_ok}/{c_ok + c_bad}")


if __name__ == "__main__":
    main()
