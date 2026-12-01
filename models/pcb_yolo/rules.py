# -*- coding: utf-8 -*-
"""L3 规则层：几何先验 + 同类去重 + 每类上限。

先统计先验（从标注里学，不需要手工填）：
  python rules.py --dataset dataset --out rules_priors.json
看看统计结果：
  python rules.py --priors rules_priors.json --show

在被两阶段流程调用时用 apply_rules()。
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent


# ---------------- 先验统计 ----------------
def compute_priors(dataset="dataset", out="rules_priors.json", loosen=1.0):
    """统计每类的宽/高/长宽比分位数，以及单图最大实例数"""
    ds = ROOT / dataset
    names = {}
    import yaml
    yc = yaml.safe_load((ds / "data.yaml").read_text(encoding="utf-8"))["names"]
    if isinstance(yc, dict):
        yc = [yc[i] for i in sorted(yc)]
    names = {i: n for i, n in enumerate(yc)}

    per_cls = defaultdict(list)
    per_img = defaultdict(lambda: defaultdict(int))
    for split in ("train", "val"):
        img_dir, lab_dir = ds / "images" / split, ds / "labels" / split
        if not img_dir.is_dir():
            continue
        from PIL import Image
        for lp in sorted(lab_dir.glob("*.txt")):
            ip = next((img_dir / f"{lp.stem}{e}" for e in (".jpg", ".jpeg", ".png") if (img_dir / f"{lp.stem}{e}").is_file()), None)
            if ip is None:
                continue
            W, H = Image.open(ip).size
            for line in lp.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                c, _, _, bw, bh = line.split()
                c = int(c)
                w, h = float(bw) * W, float(bh) * H
                per_cls[c].append((w, h, max(w, h) / max(1e-6, min(w, h))))
                per_img[lp.stem][c] += 1

    priors = {}
    for c, arr in per_cls.items():
        a = np.array(arr)
        priors[names[c]] = dict(
            n=len(arr),
            w=[round(float(np.percentile(a[:, 0], q)), 1) for q in (5, 50, 95)],
            h=[round(float(np.percentile(a[:, 1], q)), 1) for q in (5, 50, 95)],
            aspect=[round(float(np.percentile(a[:, 2], q)), 2) for q in (5, 50, 95)],
            max_per_img=int(max((d[c] for d in per_img.values()), default=1)),
        )
    p = ROOT / out
    p.write_text(json.dumps(priors, ensure_ascii=False, indent=2), encoding="utf-8")
    return priors, p


def print_priors(priors):
    print(f"{'类别':<12}{'n':>5}  {'宽(p5/p50/p95)':>22}  {'高(p5/p50/p95)':>22}  {'长宽比':>16} {'单图max':>7}")
    for name, v in sorted(priors.items(), key=lambda kv: -kv[1]["n"]):
        w = "/".join(f"{x:g}" for x in v["w"])
        h = "/".join(f"{x:g}" for x in v["h"])
        a = "/".join(f"{x:g}" for x in v["aspect"])
        print(f"{name:<12}{v['n']:>5}  {w:>22}  {h:>22}  {a:>16} {v['max_per_img']:>7}")


# ---------------- 规则应用 ----------------
def _nms_idx(boxes, scores, iou_thr):
    if len(boxes) == 0:
        return []
    x1, y1, x2, y2 = boxes.T
    areas = np.maximum(0, x2 - x1) * np.maximum(0, y2 - y1)
    order = np.argsort(-scores)
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.maximum(0, xx2 - xx1) * np.maximum(0, yy2 - yy1)
        iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-9)
        order = order[1:][iou <= iou_thr]
    return keep


def apply_rules(boxes, scores, labels, names, priors,
                tol=(0.4, 2.5), aspect_tol=1.6, aspect_lo=0.6, min_side=6,
                same_cls_iou=0.55, cross_iou=0.35, cap_scale=1.3, verbose=False):
    """返回 (keep_mask, stats)。

    boxes: (N,4) xyxy 像素
    scores: (N,) 分类置信度
    labels: (N,) 类别 id
    rules:
      R1 几何：宽/高落在 [tol0*p5, tol1*p95] 之外 -> 拒
      R2 长宽比超过 p95*aspect_tol -> 拒
      R3 短边 < min_side -> 拒
      R6 跨类去重：不同类别但 IoU > cross_iou 的重复框，留 conf 高的
         （切片会让同一元件产生偏移框，被分到不同类，同类 NMS 管不到）
      R4 同类去重：同类 IoU > same_cls_iou 只留 conf 高的
      R5 每类上限：单图该类别框数 > max_per_img*cap_scale 时，按 conf 截断
    """
    boxes = np.asarray(boxes, dtype=float).reshape(-1, 4)
    scores = np.asarray(scores, dtype=float).reshape(-1)
    labels = np.asarray(labels, dtype=int).reshape(-1)
    n = len(boxes)
    keep = np.ones(n, dtype=bool)
    st = defaultdict(int)

    w = boxes[:, 2] - boxes[:, 0]
    h = boxes[:, 3] - boxes[:, 1]
    short = np.minimum(w, h)
    aspect = np.maximum(w, h) / np.maximum(1e-6, np.minimum(w, h))

    for i in range(n):
        pr = priors.get(names[labels[i]])
        if pr is None:
            continue
        if short[i] < min_side:
            keep[i] = False
            st["R3_过小"] += 1
            continue
        lo_w, hi_w = tol[0] * pr["w"][0], tol[1] * pr["w"][2]
        lo_h, hi_h = tol[0] * pr["h"][0], tol[1] * pr["h"][2]
        if not (lo_w <= w[i] <= hi_w) or not (lo_h <= h[i] <= hi_h):
            keep[i] = False
            st["R1_尺寸不符"] += 1
            continue
        if aspect[i] > pr["aspect"][2] * aspect_tol or aspect[i] < pr["aspect"][0] * aspect_lo:
            keep[i] = False
            st["R2_长宽比不符"] += 1

    # R6 跨类去重（切片产生的偏移框，常被判成不同类）
    idx = np.where(keep)[0]
    if cross_iou and len(idx):
        k = _nms_idx(boxes[idx], scores[idx], cross_iou)
        kept_sub = {int(idx[t]) for t in k}
        dropped = [int(j) for j in idx if int(j) not in kept_sub]
        for j in dropped:
            keep[j] = False
        st["R6_跨类重复"] += len(dropped)

    # R4 同类去重
    idx = np.where(keep)[0]
    if len(idx):
        dropped = set()
        for c in np.unique(labels[idx]):
            sub = idx[labels[idx] == c]
            k = _nms_idx(boxes[sub], scores[sub], same_cls_iou)
            for j in sub:
                if int(j) not in {int(sub[t]) for t in k}:
                    dropped.add(int(j))
        for j in dropped:
            keep[j] = False
        st["R4_同类重复"] += len(dropped)

    # R5 每类上限
    for c in np.unique(labels[keep]):
        pr = priors.get(names[c])
        cap = int(np.ceil((pr["max_per_img"] if pr else 5) * cap_scale))
        sub = np.where(keep & (labels == c))[0]
        if len(sub) > cap:
            order = sub[np.argsort(-scores[sub])]
            for j in order[cap:]:
                keep[j] = False
            st["R5_超每类上限"] += len(sub) - cap

    if verbose and st:
        print("  规则剔除:", dict(st))
    return keep, dict(st)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="dataset")
    ap.add_argument("--out", default="rules_priors.json")
    ap.add_argument("--priors", default=None)
    ap.add_argument("--show", action="store_true")
    args = ap.parse_args()
    if args.priors:
        priors = json.loads((ROOT / args.priors).read_text(encoding="utf-8"))
        print_priors(priors)
        return
    priors, p = compute_priors(args.dataset, args.out)
    print(f"写入 {p}\n")
    print_priors(priors)


if __name__ == "__main__":
    main()
