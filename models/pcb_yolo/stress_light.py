# -*- coding: utf-8 -*-
"""光照/成像扰动压力测试：模拟"没有专门打光的现场"，看四层流程的真实退化幅度。

  python stress_light.py

对每张 val 图施加若干扰动，跑完整 pcb_api 流程，和真值比对：
召回（IoU>=0.5 匹配，不看类别）、类别正确率、误报数。
"""
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pcb_api import load_inspector  # noqa: E402


def load_gt(p, w, h):
    boxes, labels = [], []
    if not p.is_file():
        return np.zeros((0, 4)), np.zeros((0,), dtype=int)
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        c, xc, yc, bw, bh = line.split()
        c, xc, yc, bw, bh = int(c), *map(float, (xc, yc, bw, bh))
        boxes.append([(xc - bw / 2) * w, (yc - bh / 2) * h, (xc + bw / 2) * w, (yc + bh / 2) * h])
        labels.append(c)
    return np.array(boxes, dtype=float), np.array(labels, dtype=int)


def iou_mat(a, b):
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)))
    x1 = np.maximum(a[:, None, 0], b[None, :, 0]); y1 = np.maximum(a[:, None, 1], b[None, :, 1])
    x2 = np.minimum(a[:, None, 2], b[None, :, 2]); y2 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.maximum(0, x2 - x1) * np.maximum(0, y2 - y1)
    aa = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1]); bb = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return inter / (aa[:, None] + bb[None, :] - inter + 1e-9)


def evaluate(insp, img, gt, gt_cls):
    dets = insp.inspect(img)
    bx = np.array([d.box for d in dets], dtype=float).reshape(-1, 4)
    cls = np.array([d.class_id for d in dets], dtype=int)
    if len(gt) and len(bx):
        m = iou_mat(gt, bx)
        used, hit, ok = set(), 0, 0
        for gi in range(len(gt)):
            for pi in np.argsort(-m[gi]):
                if m[gi, pi] < 0.5:
                    break
                if pi not in used:
                    used.add(int(pi)); hit += 1
                    if cls[pi] == gt_cls[gi]:
                        ok += 1
                    break
        fp = len(bx) - hit
    else:
        hit = ok = 0
        fp = len(bx)
    return hit, ok, fp, len(bx)


# ---------------- 扰动 ----------------
def p_brightup(im, f=1.35):
    return ImageEnhance.Brightness(im).enhance(f)


def p_dark(im, f=0.55):
    return ImageEnhance.Brightness(im).enhance(f)


def p_lowlight(im):
    a = np.asarray(ImageEnhance.Brightness(im).enhance(0.35)).astype(np.float32)
    a += np.random.normal(0, 12, a.shape)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def p_warm(im):
    a = np.asarray(im).astype(np.float32)
    a[..., 2] *= 0.80   # 降蓝
    a[..., 0] *= 1.12   # 提红
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def p_cool(im):
    a = np.asarray(im).astype(np.float32)
    a[..., 2] *= 1.15
    a[..., 0] *= 0.85
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def p_lowcontrast(im, f=0.65):
    return ImageEnhance.Contrast(im).enhance(f)


def p_blur(im, r=1.2):
    return im.filter(ImageFilter.GaussianBlur(r))


def p_noise(im):
    a = np.asarray(im).astype(np.float32) + np.random.normal(0, 18, np.asarray(im).shape)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def p_glare(im):
    """模拟顶灯高光：右上角一块亮斑"""
    a = np.asarray(im).astype(np.float32)
    h, w = a.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    mask = np.exp(-(((xx - w * 0.75) ** 2 + (yy - h * 0.2) ** 2) / (2 * (min(h, w) * 0.18) ** 2)))
    a = a + 110 * mask[..., None]
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def p_jpeg(im, q=35):
    import io
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=q)
    buf.seek(0)
    return Image.open(buf).convert("RGB")


RIG = [("baseline 原图", lambda im: im),
       ("亮度 +35%", p_brightup),
       ("亮度 -45%", p_dark),
       ("低照度+噪声", p_lowlight),
       ("暖色偏(白炽灯)", p_warm),
       ("冷色偏(日光灯)", p_cool),
       ("低对比度", p_lowcontrast),
       ("轻微失焦", p_blur),
       ("传感器噪声", p_noise),
       ("顶部高光", p_glare),
       ("JPEG q35", p_jpeg)]


def main():
    np.random.seed(0)
    insp = load_inspector(str(ROOT / "configs/pcb_inspect.yaml"))
    ds = ROOT / "dataset"
    imgs = sorted((ds / "images" / "val").iterdir())
    gts = [load_gt(ds / "labels" / "val" / f"{p.stem}.txt", *Image.open(p).size) for p in imgs]

    print(f"{'扰动':<16}{'召回':>7}{'类别正确':>9}{'误报':>6}{'框数':>6}")
    print("-" * 46)
    rows = []
    for name, fn in RIG:
        tot_hit = tot_ok = tot_fp = tot_n = tot_gt = 0
        for p, (gt, gt_cls) in zip(imgs, gts):
            im = fn(Image.open(p).convert("RGB"))
            hit, ok, fp, n = evaluate(insp, im, gt, gt_cls)
            tot_hit += hit; tot_ok += ok; tot_fp += fp; tot_n += n; tot_gt += len(gt)
        rows.append((name, tot_hit / tot_gt, tot_ok / tot_gt, tot_fp, tot_n))
        print(f"{name:<16}{tot_hit / tot_gt:>7.3f}{tot_ok / tot_gt:>9.3f}{tot_fp:>6}{tot_n:>6}")

    base = rows[0][1]
    print("\n相对原图的召回跌幅：")
    for name, r, _, _, _ in rows[1:]:
        print(f"  {name:<16} {r - base:+.3f}")


if __name__ == "__main__":
    main()
