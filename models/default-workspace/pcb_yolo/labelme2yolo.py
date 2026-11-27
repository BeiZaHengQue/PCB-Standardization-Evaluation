# -*- coding: utf-8 -*-
"""
LabelMe -> YOLO (detect / seg) 转换器，附带数据体检报告。

用法:
  python labelme2yolo.py --src D:\\datasets\\pcb_rectified --dst ./dataset
  python labelme2yolo.py --src D:\\datasets\\pcb_rectified --dst ./dataset --mode seg
  python labelme2yolo.py ... --split random          # 不按拍摄批次分组
  python labelme2yolo.py ... --alias alias.json      # 自定义类别合并

要点:
  * 只处理 rectangle / polygon / quadrilateral / circle，统一转轴对齐 bbox
  * 坐标越界先裁剪再判有效，太小(<min-px)或退化的框直接丢弃并计数
  * 默认按"拍摄批次"分组切分（同一块板连拍的多张只进同一个 split），避免数据泄漏
"""
import argparse
import json
import math
import random
import re
import shutil
import sys
from collections import Counter, OrderedDict
from datetime import datetime
from pathlib import Path

IMG_EXTS = [".jpg", ".jpeg", ".png", ".bmp", ".webp"]


def load_json(p: Path):
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def find_image(src: Path, meta: dict, stem: str):
    cands = []
    ip = meta.get("imagePath")
    if ip:
        cands.append(src / ip)
        cands.append(src / Path(ip).name)
    for ext in IMG_EXTS:
        cands.append(src / (stem + ext))
    for c in cands:
        if c.is_file():
            return c
    return None


def shape_points(shape: dict):
    """返回该 shape 的点集（用来取外接框 / 或生成 seg 多边形）"""
    st = shape.get("shape_type", "rectangle")
    pts = [(float(x), float(y)) for x, y in shape.get("points", [])]
    if not pts:
        return []
    if st == "circle" and len(pts) >= 2:
        (cx, cy), (ex, ey) = pts[0], pts[1]
        r = math.hypot(ex - cx, ey - cy)
        return [(cx - r, cy - r), (cx + r, cy - r), (cx + r, cy + r), (cx - r, cy + r)]
    return pts


def parse_stamp(stem: str):
    m = re.search(r"(\d{14})", stem)
    if not m:
        m = re.search(r"(\d{8})", stem)
        if not m:
            return None
        return datetime.strptime(m.group(1), "%Y%m%d")
    try:
        return datetime.strptime(m.group(1), "%Y%m%d%H%M%S")
    except ValueError:
        return None


def build_groups(items, gap_sec: int):
    """按文件名时间戳把连拍图归为一组；无时间戳的各自单独成组"""
    timed, untimed = [], []
    for it in items:
        t = parse_stamp(it["stem"])
        (timed if t else untimed).append((t, it))
    timed.sort(key=lambda x: x[0])
    groups, cur = [], []
    for t, it in timed:
        if cur and (t - cur[-1][0]).total_seconds() > gap_sec:
            groups.append([x[1] for x in cur])
            cur = []
        cur.append((t, it))
    if cur:
        groups.append([x[1] for x in cur])
    groups.extend([[it] for _, it in untimed])
    return groups


def load_alias(path):
    if not path:
        return {}
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return {k: v for k, v in raw.items() if isinstance(v, str) and v.strip()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--dst", default="dataset")
    ap.add_argument("--val-ratio", type=float, default=0.2)
    ap.add_argument("--split", choices=["group", "random"], default="group")
    ap.add_argument("--group-gap", type=int, default=120, help="连拍分组的时间阈值(秒)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--mode", choices=["detect", "seg"], default="detect")
    ap.add_argument("--min-px", type=float, default=2.0, help="裁剪后宽/高小于该像素值的框丢弃")
    ap.add_argument("--alias", default=None, help="类别合并表 json: {原始类别: 归一类别}")
    ap.add_argument("--no-copy", action="store_true", help="只写 label，不复制图片")
    args = ap.parse_args()

    src = Path(args.src).resolve()
    dst = Path(args.dst).resolve()
    alias = load_alias(args.alias)

    jsons = sorted([p for p in src.glob("*.json")])
    if not jsons:
        sys.exit(f"[ERR] {src} 下没有 json")

    items, skipped_missing = [], []
    report_lines = []
    label_counter = Counter()
    shape_type_counter = Counter()
    skipped_shapes = Counter()   # 原因 -> 次数
    oob_shapes = 0
    oob_coords = 0

    for jp in jsons:
        try:
            meta = load_json(jp)
        except Exception as e:
            skipped_missing.append(f"{jp.name}: 解析失败 {e}")
            continue
        h, w = int(meta.get("imageHeight") or 0), int(meta.get("imageWidth") or 0)
        img = find_image(src, meta, jp.stem)
        if img is None or w <= 0 or h <= 0:
            skipped_missing.append(f"{jp.name}: 找不到图片或尺寸为 0")
            continue
        items.append({"json": jp, "stem": jp.stem, "img": img, "w": w, "h": h,
                      "shapes": meta.get("shapes", [])})

    # ---- 有图无标注 ----
    labeled = {it["stem"] for it in items}
    unlabeled = []
    for p in sorted(src.iterdir()):
        if p.suffix.lower() in IMG_EXTS and p.stem not in labeled:
            unlabeled.append(p.name)

    # ---- 类别排序：出现次数降序，稳定 ----
    for it in items:
        for s in it["shapes"]:
            label_counter[alias.get(s.get("label", ""), s.get("label", ""))] += 1
            shape_type_counter[s.get("shape_type", "rectangle")] += 1

    classes = [c for c, _ in label_counter.most_common()]
    cls2id = {c: i for i, c in enumerate(classes)}

    # ---- 转 label ----
    for it in items:
        lines = []
        for s in it["shapes"]:
            raw_label = s.get("label", "")
            label = alias.get(raw_label, raw_label)
            if not label:
                skipped_shapes["空类别名"] += 1
                continue
            pts = shape_points(s)
            if len(pts) < 3:
                skipped_shapes["点数不足"] += 1
                continue
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            if min(xs) < 0 or min(ys) < 0 or max(xs) > it["w"] or max(ys) > it["h"]:
                oob_shapes += 1
                oob_coords += len(pts)
            x1, x2 = max(0.0, min(xs)), min(float(it["w"]), max(xs))
            y1, y2 = max(0.0, min(ys)), min(float(it["h"]), max(ys))
            bw, bh = x2 - x1, y2 - y1
            if bw < args.min_px or bh < args.min_px:
                skipped_shapes[f"框过小(<{args.min_px}px)"] += 1
                continue
            cid = cls2id[label]
            if args.mode == "detect":
                xc, yc = (x1 + x2) / 2.0, (y1 + y2) / 2.0
                lines.append(f"{cid} {xc/it['w']:.6f} {yc/it['h']:.6f} {bw/it['w']:.6f} {bh/it['h']:.6f}")
            else:
                # seg: 用原始多边形点（矩形就是 4 点），去重后归一化
                seg, seen = [], set()
                for x, y in pts:
                    nx = min(1.0, max(0.0, x / it["w"]))
                    ny = min(1.0, max(0.0, y / it["h"]))
                    k = (round(nx, 6), round(ny, 6))
                    if k in seen:
                        continue
                    seen.add(k)
                    seg.append(f"{nx:.6f} {ny:.6f}")
                if len(seg) < 3:
                    skipped_shapes["多边形退化"] += 1
                    continue
                lines.append(f"{cid} " + " ".join(seg))
        it["lines"] = lines

    # ---- 划分 ----
    rng = random.Random(args.seed)
    n = len(items)
    if args.split == "group":
        groups = build_groups(items, args.group_gap)
        n_val_target = max(1, round(n * args.val_ratio))
        val_idx = set()
        # 按组大小升序，尽量凑近目标张数但不过冲（大组整组塞进 val 会把评估集撑爆）
        for g in sorted(groups, key=len):
            if len(val_idx) >= n_val_target:
                break
            if len(val_idx) + len(g) > n_val_target:
                continue
            if len(val_idx) + len(g) > n - 1:   # 必须给 train 留样本
                continue
            val_idx.update(it["stem"] for it in g)
        if not val_idx and groups:               # 单组都比目标大时，至少取最小的一组
            smallest = min(groups, key=len)
            if len(smallest) < n:
                val_idx.update(it["stem"] for it in smallest)
        actual = len(val_idx) / n if n else 0
        if not val_idx or abs(actual - args.val_ratio) > 0.15:
            report_lines.append(
                f"[WARN] 按批次只有 {len(groups)} 组，分组切分得到 val {len(val_idx)}/{n}"
                f"（偏离目标 {args.val_ratio:.0%} 过多），已回退为随机切分"
            )
            args.split = "random"
        else:
            report_lines.append(
                f"按拍摄批次分组切分：{len(groups)} 组 -> val {len(val_idx)}/{n}（{actual:.0%}），同批连拍不跨 split"
            )
    if args.split == "random":
        order = list(range(n))
        rng.shuffle(order)
        n_val = max(1, round(n * args.val_ratio)) if n > 1 else 0
        val_idx = {items[i]["stem"] for i in order[:n_val]}
        report_lines.append(f"随机切分：val {len(val_idx)} 张 / train {n - len(val_idx)} 张")

    # ---- 落盘（先清掉上次生成的 images/labels，避免残留导致 split 串味）----
    for sub in ["images", "labels"]:
        old = dst / sub
        if old.is_dir():
            shutil.rmtree(old)
    for sub in ["images/train", "images/val", "labels/train", "labels/val"]:
        (dst / sub).mkdir(parents=True, exist_ok=True)

    used = Counter()
    empty_train, empty_val = [], []
    for it in items:
        split = "val" if it["stem"] in val_idx else "train"
        stem = it["stem"]
        lp = dst / "labels" / split / f"{stem}.txt"
        lp.write_text("\n".join(it["lines"]) + ("\n" if it["lines"] else ""), encoding="utf-8")
        if not it["lines"]:
            (empty_val if split == "val" else empty_train).append(stem)
        if not args.no_copy:
            shutil.copy2(it["img"], dst / "images" / split / it["img"].name)
        used[split] += 1

    with open(dst / "data.yaml", "w", encoding="utf-8") as f:
        f.write("# LabelMe -> YOLO 自动生成\n")
        f.write(f"path: {dst.as_posix()}\n")
        f.write("train: images/train\n")
        f.write("val: images/val\n")
        f.write("nc: %d\n" % len(classes))
        f.write("names:\n")
        for i, c in enumerate(classes):
            f.write(f"  {i}: {c}\n")

    # ---- 报告 ----
    r = []
    r.append("=" * 68)
    r.append("PCB LabelMe -> YOLO 数据体检报告")
    r.append("=" * 68)
    r.append(f"源目录      : {src}")
    r.append(f"输出目录    : {dst}")
    r.append(f"模式        : {'detect (bbox)' if args.mode == 'detect' else 'seg (polygon)'}")
    r.append(f"json 总数   : {len(jsons)}  可用 {n}  跳过 {len(skipped_missing)}")
    r.append(f"train / val : {used['train']} / {used['val']}")
    r.append(f"类别数      : {len(classes)}")
    r.append(f"实例总数    : {sum(label_counter.values())}")
    r.append(f"越界 shape  : {oob_shapes} 个（涉及 {oob_coords} 个坐标点，已裁剪）")
    r.append("")
    r.append("-- 每类实例数 --")
    for c, cnt in label_counter.most_common():
        r.append(f"  {cls2id[c]:>2}  {c:<12} {cnt}")
    r.append("")
    r.append("-- shape_type 分布 --")
    for k, v in shape_type_counter.most_common():
        r.append(f"  {k:<14} {v}")
    if skipped_shapes:
        r.append("")
        r.append("-- 被丢弃的 shape --")
        for k, v in skipped_shapes.most_common():
            r.append(f"  {k}: {v}")
    if skipped_missing:
        r.append("")
        r.append("-- 跳过 / 异常文件 --")
        for s in skipped_missing:
            r.append(f"  {s}")
    if unlabeled:
        r.append("")
        r.append("-- 有图无 json（未标注，未纳入数据集） --")
        for s in unlabeled:
            r.append(f"  {s}")
    if empty_train or empty_val:
        r.append("")
        r.append("-- 无标注样本(负样本，只参与训练不参与评估更稳妥) --")
        if empty_train:
            r.append(f"  train: {', '.join(sorted(empty_train))}")
        if empty_val:
            r.append(f"  val  : {', '.join(sorted(empty_val))}")
    r.append("")
    r.append("-- 每图实例数 --")
    for it in items:
        r.append(f"  {it['stem']:<22} {it['w']}x{it['h']}  {len(it['lines']):>4} 条")
    r.extend([""] + report_lines + [""])
    text = "\n".join(r)
    (dst / "audit_report.txt").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
