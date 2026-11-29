# -*- coding: utf-8 -*-
"""跑推理并出对比图：左=标注真值(绿)，右=模型预测(红)，中文标签用系统字体。

  python predict_show.py --model pcb_yolo/runs/pcb26n/weights/best.pt --split val
  python predict_show.py --model ... --images D:\\datasets\\pcb_rectified\\IMG20261124110854.jpg
"""
import argparse
import sys
from pathlib import Path

import yaml
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhl.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
]
COLORS = [(0, 255, 0), (255, 170, 0), (0, 200, 255), (255, 80, 80), (200, 120, 255)]


def get_font(size):
    for p in FONT_CANDIDATES:
        if Path(p).is_file():
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


def draw_box(d, box, text, color, font):
    x1, y1, x2, y2 = box
    d.rectangle([x1, y1, x2, y2], outline=color, width=2)
    if not text:
        return
    tb = d.textbbox((0, 0), text, font=font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    ty = y1 - th - 4 if y1 - th - 4 > 0 else y1 + 1
    d.rectangle([x1, ty, x1 + tw + 4, ty + th + 4], fill=color)
    d.text((x1 + 2, ty + 1), text, fill=(0, 0, 0), font=font)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--split", default="val", choices=["val", "train", "all"])
    ap.add_argument("--images", nargs="*", default=None)
    ap.add_argument("--conf", type=float, default=0.15)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--out", default=str(ROOT / "pred"))
    args = ap.parse_args()

    import os
    os.environ.setdefault("YOLO_CONFIG_DIR", str(ROOT / ".ultralytics"))
    from ultralytics import YOLO

    ds = ROOT / "dataset"
    names = yaml.safe_load((ds / "data.yaml").read_text(encoding="utf-8"))["names"]
    if isinstance(names, dict):
        names = [names[i] for i in sorted(names)]

    if args.images:
        imgs = [Path(p) for p in args.images]
        split_of = {}
    else:
        splits = ["train", "val"] if args.split == "all" else [args.split]
        imgs = []
        for s in splits:
            for p in sorted((ds / "images" / s).glob("*")):
                imgs.append(p)
                split_of[p] = s

    def find_label(stem):
        """任意图片都能找到对应 GT：先看 map，再把 train/val 都扫一遍"""
        if stem in split_of:
            lp = ds / "labels" / split_of[stem] / f"{stem}.txt"
            if lp.is_file():
                return lp
        for s in ("train", "val"):
            lp = ds / "labels" / s / f"{stem}.txt"
            if lp.is_file():
                return lp
        return None

    model = YOLO(args.model)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    font = get_font(13)

    for p in imgs:
        res = model.predict(str(p), conf=args.conf, imgsz=args.imgsz, verbose=False)[0]
        im = Image.open(p).convert("RGB")
        gt_im = im.copy()
        pred_im = im.copy()
        dg, dp = ImageDraw.Draw(gt_im), ImageDraw.Draw(pred_im)

        lp = find_label(p.stem)
        n_gt = 0
        if lp is not None:
            for line in lp.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                c, xc, yc, w, h = line.split()
                c, xc, yc, w, h = int(c), *map(float, (xc, yc, w, h))
                W, H = im.size
                box = [(xc - w / 2) * W, (yc - h / 2) * H, (xc + w / 2) * W, (yc + h / 2) * H]
                draw_box(dg, box, None, (0, 255, 0), font)
                n_gt += 1

        n_pred = 0
        if len(res.boxes):
            xyxy = res.boxes.xyxy.cpu().numpy()
            cls = res.boxes.cls.cpu().numpy().astype(int)
            conf = res.boxes.conf.cpu().numpy()
            for (x1, y1, x2, y2), c, cf in zip(xyxy, cls, conf):
                draw_box(dp, (x1, y1, x2, y2), f"{names[c]} {cf:.2f}", (255, 60, 60), font)
                n_pred += 1

        W, H = im.size
        canvas = Image.new("RGB", (W * 2 + 8, H + 26), (18, 18, 18))
        canvas.paste(gt_im, (0, 26))
        canvas.paste(pred_im, (W + 8, 26))
        dc = ImageDraw.Draw(canvas)
        dc.text((6, 6), f"GT  {n_gt} boxes", fill=(0, 255, 0), font=font)
        dc.text((W + 14, 6), f"PRED {n_pred} boxes @conf>={args.conf}", fill=(255, 90, 90), font=font)
        op = out_dir / f"{p.stem}_cmp.png"
        canvas.save(op)
        print(f"{op.name}  GT={n_gt}  PRED={n_pred}")


if __name__ == "__main__":
    sys.exit(main())
