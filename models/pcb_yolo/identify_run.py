# -*- coding: utf-8 -*-
"""参数指纹：拿到别人跑出的 JSON + 同一张图，扫参数组合，找出复现它的是哪一套。

  python identify_run.py --image D:\\e1_rectified.jpg --ref D:\\his_result.json
  python identify_run.py --image ... --ref ... --conf 0.10 0.15 0.20 --imgsz 640 960 1920

原理：同一张图 + 不同（权重, tile, imgsz, conf）会给出不同的框集合。
对每个组合跑一遍完整流程，和他给的结果做贪心 IoU 匹配，按「命中率 - 多报率」排序。
命中率高 = 这套参数就是他用的。

支持三种参考 JSON：
  1) 本项目 pcb_api 输出：{"objects":[{"bbox":[x1,y1,x2,y2],"label":"..","score":0.9}]}
  2) LabelMe：{"shapes":[{"label":"..","points":[[x1,y1],[x2,y2]]}], "imageWidth":W}
  3) 通用列表：[{"label"/"class":"..", "bbox"/"box":[...], "conf"/"score":0.9}]
"""
import argparse
import itertools
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pcb_api import load_inspector  # noqa: E402


def _box_of(item, W, H):
    """从一个标注项里取出像素框（兼容多种写法）"""
    for key in ("bbox", "box", "xyxy", "rect"):
        v = item.get(key)
        if isinstance(v, (list, tuple)) and len(v) == 4 and all(isinstance(x, (int, float)) for x in v):
            return [float(x) for x in v]
    pts = item.get("points") or item.get("segmentation")
    if isinstance(pts, list) and pts:
        if isinstance(pts[0], (list, tuple)):
            xs = [float(p[0]) for p in pts]
            ys = [float(p[1]) for p in pts]
            return [min(xs), min(ys), max(xs), max(ys)]
    # 归一化 xywh
    v = item.get("xywh") or item.get("yolo")
    if isinstance(v, (list, tuple)) and len(v) == 4:
        cx, cy, w, h = (float(x) for x in v)
        return [(cx - w / 2) * W, (cy - h / 2) * H, (cx + w / 2) * W, (cy + h / 2) * H]
    return None


def load_ref(path, W, H):
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        items = raw.get("objects") or raw.get("shapes") or raw.get("detections") or []
    else:
        items = raw
    ref = []
    for it in items:
        if not isinstance(it, dict):
            continue
        b = _box_of(it, W, H)
        if b is None:
            continue
        ref.append({"box": b,
                    "label": str(it.get("label") or it.get("class") or it.get("name") or ""),
                    "score": float(it.get("score") or it.get("conf") or it.get("confidence") or 0)})
    return ref


def iou_mat(a, b):
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)))
    x1 = np.maximum(a[:, None, 0], b[None, :, 0]); y1 = np.maximum(a[:, None, 1], b[None, :, 1])
    x2 = np.minimum(a[:, None, 2], b[None, :, 2]); y2 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.maximum(0, x2 - x1) * np.maximum(0, y2 - y1)
    aa = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1]); bb = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return inter / (aa[:, None] + bb[None, :] - inter + 1e-9)


def score_combo(dets, ref, iou_thr=0.5):
    rb = np.array([r["box"] for r in ref], dtype=float).reshape(-1, 4)
    pb = np.array([d.box for d in dets], dtype=float).reshape(-1, 4)
    if len(rb) == 0 or len(pb) == 0:
        return 0.0, 0.0, 0.0, 0.0
    m = iou_mat(rb, pb)
    used, hit, cls_ok = set(), 0, 0
    for ri in range(len(rb)):
        for pi in np.argsort(-m[ri]):
            if m[ri, pi] < iou_thr:
                break
            if pi not in used:
                used.add(int(pi)); hit += 1
                if ref[ri]["label"] and ref[ri]["label"] == dets[pi].label:
                    cls_ok += 1
                break
    recall = hit / len(rb)
    excess = (len(pb) - hit) / max(1, len(pb))
    cls_acc = cls_ok / max(1, hit)
    f = recall - 0.5 * excess
    return f, recall, excess, cls_acc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--ref", required=True, help="别人跑出的 JSON")
    ap.add_argument("--config", default=str(ROOT / "configs/pcb_inspect.yaml"))
    ap.add_argument("--weights", nargs="*", default=None,
                    help="候选权重，默认用 config 里的一个 + ../checkpoint/*.pt")
    ap.add_argument("--tile", nargs="*", type=int, default=[0, 320, 480, 640])
    ap.add_argument("--imgsz", nargs="*", type=int, default=[640, 960, 1920])
    ap.add_argument("--conf", nargs="*", type=float, default=[0.10, 0.15, 0.25, 0.30])
    ap.add_argument("--cross-iou", nargs="*", type=float, default=[0.10, 0.35])
    ap.add_argument("--top", type=int, default=10)
    args = ap.parse_args()

    im = Image.open(args.image)
    W, H = im.size
    ref = load_ref(args.ref, W, H)
    print(f"参考结果: {len(ref)} 个框（图 {W}x{H}）")
    if not ref:
        sys.exit("参考 JSON 里没解析出框，检查字段名")

    weights = args.weights
    if not weights:
        cfg = load_inspector(args.config).cfg
        weights = [cfg.det_weights]
        ck = ROOT.parent / "checkpoint"
        if ck.is_dir():
            weights += [str(p) for p in sorted(ck.glob("*.pt")) if str(p) not in weights]
    weights = [w for w in weights if Path(w).is_file()]
    if not weights:
        sys.exit("没有可用的权重文件，检查 --weights 或 --config")

    insp = load_inspector(args.config)
    if insp.cfg.apply_rules and not insp.priors:
        print("⚠ 没找到 rules_priors.json，L3 几何规则会被跳过，框数会偏多。")
        print("  先在 pcb_yolo 目录跑一次 rules.py 生成先验，或确认 --config 指向仓库里的配置。\n")
    print(f"候选权重 {len(weights)} 个，参数组合 "
          f"{len(weights)*len(args.tile)*len(args.imgsz)*len(args.conf)*len(args.cross_iou)} 种\n")

    rows = []
    for w, tile, imgsz, conf, cross in itertools.product(weights, args.tile, args.imgsz, args.conf, args.cross_iou):
        insp.cfg.det_weights = w
        insp.cfg.tile = tile
        insp.cfg.imgsz = imgsz
        insp.cfg.conf_class = conf          # 分类阈值；无分类器时等于检测阈值
        insp.cfg.conf_candidate = min(conf, 0.10)
        insp.cfg.cross_iou = cross
        insp._loaded = False
        insp._det = insp._cls = None
        try:
            dets = insp.inspect(im)
        except Exception as e:
            print(f"  跳过 {Path(w).name} tile={tile} imgsz={imgsz}: {type(e).__name__}")
            continue
        f, rec, exc, cls = score_combo(dets, ref)
        rows.append((f, rec, exc, cls, w, tile, imgsz, conf, cross, len(dets)))

    def short(p, n=34):
        p = Path(p)
        tag = p.parent.parent.name if p.parent.name == "weights" else p.parent.name
        return f"{tag}/{p.name}"[-n:]

    rows.sort(key=lambda r: -r[0])
    print(f"{'匹配分':>7}{'命中率':>8}{'多报率':>8}{'类别一致':>9}  {'权重':<34}{'tile':>5}{'imgsz':>7}{'conf':>6}{'cross':>7}{'框数':>6}")
    for f, rec, exc, cls, w, tile, imgsz, conf, cross, n in rows[:args.top]:
        print(f"{f:>7.3f}{rec:>8.3f}{exc:>8.3f}{cls:>9.3f}  {short(w):<34}{tile:>5}{imgsz:>7}{conf:>6}{cross:>7}{n:>6}")

    if rows:
        best = rows[0]
        print(f"\n最可能: 权重={short(best[4])}  tile={best[5]}  imgsz={best[6]}  "
              f"conf={best[7]}  cross_iou={best[8]}")
        print(f"        命中 {best[1]:.1%} / 多报 {best[2]:.1%} / 类别一致 {best[3]:.1%}")
        if best[1] < 0.8:
            print("        ⚠ 命中率偏低：他可能用了不在候选里的权重或额外后处理（如只保留某些类别）")


if __name__ == "__main__":
    main()
