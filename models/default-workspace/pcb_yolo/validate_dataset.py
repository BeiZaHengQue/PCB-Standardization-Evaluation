# -*- coding: utf-8 -*-
"""独立校验 YOLO 数据集（不依赖 ultralytics）：
图片/label 配对、类别 id 范围、坐标范围、退化框、重复框、图片可读性。

  python validate_dataset.py --data ./dataset
退出码 0 = 通过，1 = 有问题（详情打印）
"""
import argparse
import sys
from collections import Counter
from pathlib import Path

import yaml
from PIL import Image


def load_names(data_yaml: Path):
    d = yaml.safe_load(data_yaml.read_text(encoding="utf-8"))
    names = d["names"]
    if isinstance(names, dict):
        names = [names[i] for i in sorted(names)]
    return d, names


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(Path(__file__).resolve().parent / "dataset"))
    ap.add_argument("--eps", type=float, default=1e-6)
    args = ap.parse_args()

    root = Path(args.data).resolve()
    cfg, names = load_names(root / "data.yaml")
    nc = len(names)
    errors, warns = [], []
    per_class = Counter()
    n_boxes = 0

    print(f"data.yaml: nc={nc}  names={names}")
    print(f"root     : {root}")

    for split in ("train", "val", "test"):
        imgs = sorted((root / "images" / split).glob("*")) if (root / "images" / split).is_dir() else []
        if not imgs:
            continue
        labels = root / "labels" / split
        lab_files = {p.stem for p in labels.glob("*.txt")} if labels.is_dir() else set()
        img_stems = {p.stem for p in imgs}
        for extra in sorted(lab_files - img_stems):
            errors.append(f"[{split}] 有 label 无图片: {extra}.txt")
        for stem in sorted(img_stems - lab_files):
            warns.append(f"[{split}] 无 label 文件（视为负样本）: {stem}")

        for p in imgs:
            try:
                with Image.open(p) as im:
                    W, H = im.size
            except Exception as e:
                errors.append(f"[{split}] 图片打不开 {p.name}: {e}")
                continue
            lp = labels / f"{p.stem}.txt"
            if not lp.is_file():
                continue
            seen = set()
            for ln, line in enumerate(lp.read_text(encoding="utf-8").splitlines(), 1):
                s = line.split()
                if not s:
                    continue
                if len(s) != 5:
                    errors.append(f"[{split}] {p.stem}:{ln} 字段数={len(s)}（应为 5）")
                    continue
                try:
                    c = int(s[0])
                    xc, yc, w, h = (float(v) for v in s[1:])
                except ValueError:
                    errors.append(f"[{split}] {p.stem}:{ln} 非数字: {line!r}")
                    continue
                if not (0 <= c < nc):
                    errors.append(f"[{split}] {p.stem}:{ln} 类别 id {c} 超出 0..{nc - 1}")
                if w <= 0 or h <= 0:
                    errors.append(f"[{split}] {p.stem}:{ln} 退化框 w={w} h={h}")
                if min(xc, yc, xc - w / 2, yc - h / 2) < -args.eps or \
                   max(xc, yc, xc + w / 2, yc + h / 2) > 1 + args.eps:
                    errors.append(f"[{split}] {p.stem}:{ln} 框越界 {line!r}")
                key = (c, round(xc, 4), round(yc, 4), round(w, 4), round(h, 4))
                if key in seen:
                    warns.append(f"[{split}] {p.stem}:{ln} 重复框 {line!r}")
                seen.add(key)
                per_class[c] += 1
                n_boxes += 1
        print(f"[{split}] {len(imgs)} 张图")

    print(f"\n总框数: {n_boxes}")
    for c in range(nc):
        print(f"  {c:>2} {names[c]:<12} {per_class[c]}")
    empty = [names[c] for c in range(nc) if per_class[c] == 0]
    if empty:
        warns.append("这些类别 0 个实例（训练时报不到 mAP）: " + ", ".join(empty))

    for w in warns:
        print("[WARN]", w)
    for e in errors[:50]:
        print("[ERR ]", e)
    if len(errors) > 50:
        print(f"... 还有 {len(errors) - 50} 条错误")
    print("\n结果:", "FAIL" if errors else "OK", f"(errors={len(errors)}, warns={len(warns)})")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
