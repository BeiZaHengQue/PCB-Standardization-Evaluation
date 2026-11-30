# -*- coding: utf-8 -*-
"""预标注：用现有模型生成 LabelMe json，人工只需改类别/删错框/补漏框。

  python prelabel.py --src D:\\out\\图片 --out D:\\out\\图片
  python prelabel.py --src D:\\out\\图片 --conf 0.15 --overwrite

规则：
  * 切片大小按图像短边自动选（≤1000 → 640，≤1600 → 480，否则 320）
  * 已有 json 默认跳过，避免覆盖人工标注（--overwrite 才覆盖）
  * 每个框的置信度写进 description，方便在 labelme 里按分数判断先看哪个
  * 低置信度框（<0.5）额外打 flags.low_conf，可在 labelme 里筛
"""
import argparse
import json
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent
import sys
sys.path.insert(0, str(ROOT))

from pcb_api import load_inspector  # noqa: E402

IMG = (".jpg", ".jpeg", ".png", ".bmp", ".webp")


def tile_for(w, h):
    s = min(w, h)
    if s <= 1000:
        return 640
    if s <= 1600:
        return 480
    return 320


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", default=None, help="默认写回 --src")
    ap.add_argument("--conf", type=float, default=None, help="覆盖 conf_class，建议 0.15 更全")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--low-conf", type=float, default=0.5)
    args = ap.parse_args()

    src = Path(args.src)
    out = Path(args.out) if args.out else src
    out.mkdir(parents=True, exist_ok=True)

    insp = load_inspector(str(ROOT / "configs/pcb_inspect.yaml"))
    if args.conf is not None:
        insp.cfg.conf_class = args.conf

    files = [p for p in sorted(src.iterdir()) if p.suffix.lower() in IMG]
    total = low = skipped = 0
    for p in files:
        dst = out / f"{p.stem}.json"
        if dst.exists() and not args.overwrite:
            skipped += 1
            continue
        im = Image.open(p).convert("RGB")
        W, H = im.size
        insp.cfg.tile = tile_for(W, H)
        dets = insp.inspect(p)

        shapes = []
        for d in dets:
            x1, y1, x2, y2 = d.box
            x1, x2 = max(0.0, min(x1, W - 1)), max(0.0, min(x2, W - 1))
            y1, y2 = max(0.0, min(y1, H - 1)), max(0.0, min(y2, H - 1))
            if x2 - x1 < 3 or y2 - y1 < 3:
                continue
            flags = {"low_conf": bool(d.score < args.low_conf)}
            shapes.append({
                "label": d.label,
                "points": [[round(x1, 2), round(y1, 2)], [round(x2, 2), round(y2, 2)]],
                "group_id": None,
                "description": f"pred {d.score:.2f}",
                "difficult": False,
                "shape_type": "rectangle",
                "flags": flags,
                "attributes": {},
                "kie_linking": [],
            })
            low += int(d.score < args.low_conf)

        payload = {
            "version": "4.2.0",
            "flags": {},
            "checked": False,
            "shapes": shapes,
            "imagePath": p.name,
            "imageData": None,
            "imageHeight": H,
            "imageWidth": W,
        }
        dst.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        total += len(shapes)
        print(f"{p.name[:26]:<26} {W}x{H}  tile={insp.cfg.tile:<4} {len(shapes):>4} 框"
              f"（低置信 {sum(1 for s in shapes if s['flags']['low_conf'])}）")

    print(f"\n共 {len(files)} 张：生成 {len(files) - skipped} 份 json，{total} 个框，"
          f"其中低置信度 {low} 个；跳过已存在 {skipped} 份")


if __name__ == "__main__":
    main()
