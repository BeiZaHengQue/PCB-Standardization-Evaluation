# -*- coding: utf-8 -*-
"""切片(tiling)推理：大图切成小块、每块放大到 imgsz 再检测，最后合并 + NMS。

小元件在整图缩放后只剩十几个像素，切块等于把有效分辨率翻倍，是补漏检最直接的办法。

  python tile_predict.py --model ... --split val --tile 320 --overlap 0.25
  python tile_predict.py --model ... --images "D:\\...\\a.jpg" --tile 320 --conf 0.2
  python tile_predict.py --model ... --split val --tile 0        # tile=0 = 整图基线
"""
import argparse
import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("YOLO_CONFIG_DIR", str(ROOT / ".ultralytics"))

from predict_show import draw_box, get_font  # noqa: E402


def nms(boxes, scores, iou_thr=0.5):
    """class-agnostic 的纯 numpy NMS，返回保留索引"""
    if len(boxes) == 0:
        return np.array([], dtype=int)
    x1, y1, x2, y2 = boxes.T
    areas = np.maximum(0, x2 - x1) * np.maximum(0, y2 - y1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(i)
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.maximum(0, xx2 - xx1) * np.maximum(0, yy2 - yy1)
        iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-9)
        order = order[1:][iou <= iou_thr]
    return np.array(keep, dtype=int)


def make_tiles(w, h, tile, overlap):
    step = max(1, int(tile * (1 - overlap)))
    xs = list(range(0, max(1, w - tile + 1), step))
    ys = list(range(0, max(1, h - tile + 1), step))
    if xs[-1] + tile < w:
        xs.append(max(0, w - tile))
    if ys[-1] + tile < h:
        ys.append(max(0, h - tile))
    return [(x, y, min(tile, w - x), min(tile, h - y)) for y in ys for x in xs]


def iou_matrix(a, b):
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)))
    x1 = np.maximum(a[:, None, 0], b[None, :, 0])
    y1 = np.maximum(a[:, None, 1], b[None, :, 1])
    x2 = np.minimum(a[:, None, 2], b[None, :, 2])
    y2 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.maximum(0, x2 - x1) * np.maximum(0, y2 - y1)
    aa = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1])
    bb = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return inter / (aa[:, None] + bb[None, :] - inter + 1e-9)


def load_gt(label_path, w, h):
    boxes = []
    if label_path is None or not label_path.is_file():
        return np.zeros((0, 4))
    for line in label_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        _, xc, yc, bw, bh = line.split()
        xc, yc, bw, bh = map(float, (xc, yc, bw, bh))
        boxes.append([(xc - bw / 2) * w, (yc - bh / 2) * h, (xc + bw / 2) * w, (yc + bh / 2) * h])
    return np.array(boxes, dtype=float)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--split", default="val", choices=["train", "val", "all"])
    ap.add_argument("--images", nargs="*", default=None)
    ap.add_argument("--tile", type=int, default=320, help="0 = 整图不切")
    ap.add_argument("--overlap", type=float, default=0.25)
    ap.add_argument("--conf", type=float, default=0.2)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--nms-iou", type=float, default=0.5)
    ap.add_argument("--out", default=str(ROOT / "pred_tile"))
    args = ap.parse_args()

    from ultralytics import YOLO

    ds = ROOT / "dataset"
    model = YOLO(args.model)
    names = model.names
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    font = get_font(12)

    if args.images:
        imgs = [Path(p) for p in args.images]
    else:
        splits = ["train", "val"] if args.split == "all" else [args.split]
        imgs = [p for s in splits for p in sorted((ds / "images" / s).glob("*"))]

    def find_label(stem):
        for s in ("train", "val"):
            lp = ds / "labels" / s / f"{stem}.txt"
            if lp.is_file():
                return lp
        return None

    tot_gt = tot_hit = tot_pred = 0
    for p in imgs:
        im = Image.open(p).convert("RGB")
        W, H = im.size
        boxes, scores = [], []

        if args.tile and (args.tile < min(W, H)):
            tiles = make_tiles(W, H, args.tile, args.overlap)
            crops = [im.crop((x, y, x + tw, y + th)) for x, y, tw, th in tiles]
            results = model.predict(crops, conf=args.conf, imgsz=args.imgsz, verbose=False)
            for (x0, y0, _, _), r in zip(tiles, results):
                if not len(r.boxes):
                    continue
                b = r.boxes.xyxy.cpu().numpy()
                b[:, [0, 2]] += x0
                b[:, [1, 3]] += y0
                boxes.append(b)
                scores.append(r.boxes.conf.cpu().numpy())
        else:
            r = model.predict(p, conf=args.conf, imgsz=args.imgsz, verbose=False)[0]
            if len(r.boxes):
                boxes.append(r.boxes.xyxy.cpu().numpy())
                scores.append(r.boxes.conf.cpu().numpy())

        bx = np.concatenate(boxes) if boxes else np.zeros((0, 4))
        sc = np.concatenate(scores) if scores else np.zeros((0,))
        if len(bx):
            keep = nms(bx, sc, args.nms_iou)
            bx, sc = bx[keep], sc[keep]

        gt = load_gt(find_label(p.stem), W, H)
        # 检全不全：GT 与预测做贪心 IoU>=0.5 匹配（不看类别）
        hit = 0
        if len(gt) and len(bx):
            m = iou_matrix(gt, bx)
            used = set()
            for gi in range(len(gt)):
                order = np.argsort(-m[gi])
                for pi in order:
                    if m[gi, pi] < 0.5:
                        break
                    if pi not in used:
                        used.add(int(pi))
                        hit += 1
                        break
        tot_gt += len(gt)
        tot_hit += hit
        tot_pred += len(bx)

        d = ImageDraw.Draw(im)
        # 未检出的 GT 画黄框，检出的 GT 画细绿框，预测画红框
        matched_gt = set()
        if len(gt) and len(bx):
            m = iou_matrix(gt, bx)
            for gi in range(len(gt)):
                if m[gi].max() >= 0.5:
                    matched_gt.add(gi)
        for gi, g in enumerate(gt):
            draw_box(d, g, None, (0, 255, 0) if gi in matched_gt else (255, 230, 0), font)
        for b, s in zip(bx, sc):
            draw_box(d, b, None, (255, 60, 60), font)

        tag = f"tile{args.tile}" if args.tile else "full"
        op = out_dir / f"{p.stem}_{tag}_c{tile_name(args.conf)}.png"
        im.save(op)
        print(f"{p.stem:<22} GT={len(gt):>3} 检出={hit:>3}  "
              f"recall={hit / max(1, len(gt)):.3f}  预测框={len(bx):>3}")

    print(f"\n合计: GT={tot_gt} 检出={tot_hit} recall={tot_hit / max(1, tot_gt):.3f} 预测框={tot_pred}")


def tile_name(v):
    return str(v).replace(".", "")


if __name__ == "__main__":
    main()
