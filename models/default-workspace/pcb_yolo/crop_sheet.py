# -*- coding: utf-8 -*-
"""把裁剪图拼成一张对照表（每类一行，看裁得对不对）。

  python crop_sheet.py --crops crops22 --per-class 6 --out crops_sheet.png
"""
import argparse
import random
from pathlib import Path

from PIL import Image, ImageDraw

from predict_show import get_font

ROOT = Path(__file__).resolve().parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--crops", default="crops22")
    ap.add_argument("--split", default="train")
    ap.add_argument("--per-class", type=int, default=6)
    ap.add_argument("--size", type=int, default=96)
    ap.add_argument("--out", default="crops_sheet.png")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    rng = random.Random(args.seed)
    root = ROOT / args.crops / args.split
    classes = sorted([d.name for d in root.iterdir() if d.is_dir()],
                     key=lambda c: -len(list((root / c).glob("*.png"))))
    classes = classes[:10]
    S = args.size
    label_w = 96
    sheet = Image.new("RGB", (label_w + S * args.per_class, 22 + S * len(classes)), (24, 24, 24))
    d = ImageDraw.Draw(sheet)
    font = get_font(12)

    for r, c in enumerate(classes):
        files = sorted((root / c).glob("*.png"))
        d.text((4, 26 + r * S + S // 2 - 8), f"{c}({len(files)})", fill=(230, 230, 230), font=font)
        for i, f in enumerate(rng.sample(files, min(args.per_class, len(files)))):
            im = Image.open(f).convert("RGB")
            im.thumbnail((S - 4, S - 4))
            x = label_w + i * S + (S - im.width) // 2
            y = 22 + r * S + (S - im.height) // 2
            sheet.paste(im, (x, y))
            d.rectangle([label_w + i * S, 22 + r * S, label_w + (i + 1) * S, 22 + (r + 1) * S],
                        outline=(60, 60, 60))
    out = ROOT / args.out
    sheet.save(out)
    print(out, sheet.size)


if __name__ == "__main__":
    main()
