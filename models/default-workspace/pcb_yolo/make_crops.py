# -*- coding: utf-8 -*-
"""L2 前置：把检测标注框裁成分类小图，生成 YOLO-cls 目录结构。

  python make_crops.py --dataset dataset --out crops22 --pad 0.15

输出:
  crops22/train/<类别名>/<图片名>_<序号>.png
  crops22/val/<类别名>/...
  crops22/manifest.csv    每张裁剪的来源/类别/框尺寸
  crops22/stats.txt       每类数量
裁框留 pad 比例的上下文（默认 0.15），便于分类器看到丝印/焊盘。
"""
import argparse
import csv
from collections import Counter
from pathlib import Path

import yaml
from PIL import Image


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="dataset")
    ap.add_argument("--out", default="crops22")
    ap.add_argument("--pad", type=float, default=0.15, help="四周额外留的上下文比例")
    ap.add_argument("--min-side", type=int, default=8, help="裁剪后短边小于该值丢弃")
    args = ap.parse_args()

    root = Path(__file__).resolve().parent
    ds = root / args.dataset
    out = root / args.out
    names = yaml.safe_load((ds / "data.yaml").read_text(encoding="utf-8"))["names"]
    if isinstance(names, dict):
        names = [names[i] for i in sorted(names)]

    rows, per_split = [], Counter()
    for split in ("train", "val"):
        img_dir = ds / "images" / split
        lab_dir = ds / "labels" / split
        if not img_dir.is_dir():
            continue
        for img_path in sorted(img_dir.iterdir()):
            lp = lab_dir / f"{img_path.stem}.txt"
            if not lp.is_file():
                continue
            im = Image.open(img_path).convert("RGB")
            W, H = im.size
            lines = [l for l in lp.read_text(encoding="utf-8").splitlines() if l.strip()]
            for i, line in enumerate(lines):
                c, xc, yc, bw, bh = line.split()
                c, xc, yc, bw, bh = int(c), *map(float, (xc, yc, bw, bh))
                x1, y1 = (xc - bw / 2) * W, (yc - bh / 2) * H
                x2, y2 = (xc + bw / 2) * W, (yc + bh / 2) * H
                px, py = (x2 - x1) * args.pad, (y2 - y1) * args.pad
                x1, y1 = max(0, int(x1 - px)), max(0, int(y1 - py))
                x2, y2 = min(W, int(x2 + px) + 1), min(H, int(y2 + py) + 1)
                if x2 - x1 < args.min_side or y2 - y1 < args.min_side:
                    continue
                cls_name = names[c]
                dst = out / split / cls_name
                dst.mkdir(parents=True, exist_ok=True)
                fn = f"{img_path.stem}_{i:03d}.png"
                im.crop((x1, y1, x2, y2)).save(dst / fn)
                rows.append(dict(split=split, cls=cls_name, file=str((dst / fn).relative_to(out)),
                                 src=img_path.name, box_w=int(x2 - x1), box_h=int(y2 - y1)))
                per_split[(split, cls_name)] += 1

    with open(out / "manifest.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["split", "cls", "file", "src", "box_w", "box_h"])
        w.writeheader()
        w.writerows(rows)

    classes = sorted({r["cls"] for r in rows})
    lines = [f"{'类别':<12} {'train':>6} {'val':>5}"]
    for c in classes:
        lines.append(f"{c:<12} {per_split[('train', c)]:>6} {per_split[('val', c)]:>5}")
    lines.append(f"{'合计':<12} {sum(per_split[('train', c)] for c in classes):>6} "
                 f"{sum(per_split[('val', c)] for c in classes):>5}")
    text = "\n".join(lines)
    (out / "stats.txt").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
