# -*- coding: utf-8 -*-
"""把新标注的现场图并入训练集（固定切分，便于和旧模型对比）。

  python build_field_dataset.py --new "D:\\out\\图片" --out dataset_field --val-new 4

规则：
  * 类别名以 dataset/data.yaml 为准；ALIAS 里的名字自动归一，DROP 里的名字剔除
  * 旧数据集 train 全进 train，旧 val 全进 val（回归检查不能动）
  * 新图按 --val-new 随机留几张进 val，其余进 train
"""
import argparse
import json
import random
import shutil
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
IMG = (".jpg", ".jpeg", ".png", ".bmp", ".webp")

ALIAS = {
    "贴片电解电容": "电解电容",
    "贴片电容": "电容",
    "贴片三极管": "三极管",
    "引脚": "排针",
    "发光二极管": "贴片发光二极管",
}
DROP = {"短接帽"}


def labelme_to_yolo(meta, w, h, name2id, stat):
    lines = []
    for s in meta.get("shapes", []):
        lab = s.get("label", "")
        lab = ALIAS.get(lab, lab)
        if lab in DROP:
            stat["dropped_label"] += 1
            continue
        if lab not in name2id:
            stat[f"unknown:{lab}"] += 1
            continue
        pts = s.get("points") or []
        if len(pts) < 2:
            stat["bad_shape"] += 1
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x1, x2 = max(0.0, min(xs)), min(float(w), max(xs))
        y1, y2 = max(0.0, min(ys)), min(float(h), max(ys))
        bw, bh = x2 - x1, y2 - y1
        if bw < 3 or bh < 3:
            stat["too_small"] += 1
            continue
        cid = name2id[lab]
        lines.append(f"{cid} {(x1 + x2) / 2 / w:.6f} {(y1 + y2) / 2 / h:.6f} "
                     f"{bw / w:.6f} {bh / h:.6f}")
        stat["boxes"] += 1
    return lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="dataset")
    ap.add_argument("--new", default=r"D:\out\图片")
    ap.add_argument("--out", default="dataset_field")
    ap.add_argument("--val-new", type=int, default=4)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    base, out = ROOT / args.base, ROOT / args.out
    names = yaml.safe_load((base / "data.yaml").read_text(encoding="utf-8"))["names"]
    if isinstance(names, dict):
        names = [names[i] for i in sorted(names)]
    name2id = {n: i for i, n in enumerate(names)}

    for sub in ("images/train", "images/val", "labels/train", "labels/val"):
        (out / sub).mkdir(parents=True, exist_ok=True)
        for f in (out / sub).glob("*"):
            f.unlink()

    # 旧数据原样搬
    for split in ("train", "val"):
        for ip in sorted((base / "images" / split).iterdir()):
            shutil.copy2(ip, out / "images" / split / ip.name)
            lp = base / "labels" / split / f"{ip.stem}.txt"
            if lp.is_file():
                shutil.copy2(lp, out / "labels" / split / lp.name)

    # 新图：先按 json 找图，随机留 val
    new_dir = Path(args.new)
    pairs = [(p, new_dir / f"{p.stem}.json") for p in sorted(new_dir.iterdir())
             if p.suffix.lower() in IMG and (new_dir / f"{p.stem}.json").is_file()]
    rng = random.Random(args.seed)
    rng.shuffle(pairs)
    val_set = set(p for p, _ in pairs[:args.val_new])

    stat = Counter()
    for ip, jp in pairs:
        split = "val" if ip in val_set else "train"
        meta = json.loads(jp.read_text(encoding="utf-8"))
        w = int(meta.get("imageWidth") or 0)
        h = int(meta.get("imageHeight") or 0)
        if w <= 0 or h <= 0:
            stat["no_size"] += 1
            continue
        lines = labelme_to_yolo(meta, w, h, name2id, stat)
        shutil.copy2(ip, out / "images" / split / ip.name)
        (out / "labels" / split / f"{ip.stem}.txt").write_text(
            "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        stat[f"img_{split}"] += 1

    (out / "data.yaml").write_text(
        f"path: {out.as_posix()}\ntrain: images/train\nval: images/val\n"
        f"nc: {len(names)}\nnames:\n" + "".join(f"  {i}: {n}\n" for i, n in enumerate(names)),
        encoding="utf-8")

    print(f"输出: {out}")
    for split in ("train", "val"):
        imgs = list((out / "images" / split).glob("*"))
        boxes = sum(len(p.read_text(encoding='utf-8').splitlines())
                    for p in (out / "labels" / split).glob("*.txt"))
        print(f"  {split}: {len(imgs)} 张 / {boxes} 框")
    print("  统计:", dict(stat))
    print(f"  val 里的新图: {', '.join(sorted(p.stem for p in val_set))}")


if __name__ == "__main__":
    main()
