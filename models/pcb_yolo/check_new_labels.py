# -*- coding: utf-8 -*-
"""标注体检：新标的图在进训练集之前，先查类别名是否和现有体系一致。

  python check_new_labels.py --src D:\\datasets\\pcb_field --data dataset/data.yaml

检查项：
  1. 有 json 没图 / 有图没 json
  2. 标注里的类别名不在 data.yaml 里（会导致训练时整类被丢弃）
  3. 每类实例数（太少会被长尾拖死）
  4. 与现有数据集的冲突候选（错别字/近义名），只提示不修改
"""
import argparse
import json
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
IMG = (".jpg", ".jpeg", ".png", ".bmp", ".webp")

ALIAS_HINTS = {
    "贴片二级管": "贴片二极管",
    "发光二极管": "贴片发光二极管",
    "引脚": "排针",
    "数码屏幕": "数码显示屏",
    "电源接口": "电源",
    "开关": "按钮开关 / 拨动开关",
    "色环电阻": "色环电阻",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--data", default=str(ROOT / "dataset/data.yaml"))
    args = ap.parse_args()

    src = Path(args.src)
    names = yaml.safe_load(Path(args.data).read_text(encoding="utf-8"))["names"]
    if isinstance(names, dict):
        names = [names[i] for i in sorted(names)]
    known = set(names)

    jsons = sorted(src.glob("*.json"))
    imgs = [p for p in src.iterdir() if p.suffix.lower() in IMG]
    print(f"目录: {src}")
    print(f"  json: {len(jsons)}  图片: {len(imgs)}")

    stems_json = {p.stem for p in jsons}
    stems_img = {p.stem for p in imgs}
    miss_img = sorted(stems_json - stems_img)
    unlabeled = sorted(stems_img - stems_json)
    if miss_img:
        print(f"  ⚠ 有 json 缺图 {len(miss_img)} 个: {', '.join(miss_img[:5])}")
    if unlabeled:
        print(f"  ⚠ 有图缺 json {len(unlabeled)} 个（待标注）: {', '.join(unlabeled[:5])}"
              + (" ..." if len(unlabeled) > 5 else ""))

    cnt = Counter()
    shapes = Counter()
    bad = Counter()
    for p in jsons:
        try:
            meta = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:
            bad[f"解析失败: {e}"] += 1
            continue
        for s in meta.get("shapes", []):
            lab = s.get("label", "")
            shapes[s.get("shape_type", "rectangle")] += 1
            cnt[lab] += 1
            if lab not in known:
                bad[lab] += 1

    print(f"  框总数: {sum(cnt.values())}  shape: {dict(shapes)}")
    if bad:
        print("\n  ❌ 不在 data.yaml 里的类别（训练时会被丢弃）:")
        for lab, n in bad.most_common():
            hint = ALIAS_HINTS.get(lab)
            print(f"     {lab:<12} {n:>4} 个" + (f"   → 建议改成 {hint}" if hint else ""))
        print("\n  处理方式：要么在标注里改名成已知类别，要么用 --alias 合并表，")
        print("  要么确认要新增类别后把它加进 dataset/data.yaml 并重训。")
    else:
        print("  ✅ 所有类别名都在现有体系内")

    print("\n  各类实例数（进入训练前看这个）:")
    small = [(k, v) for k, v in sorted(cnt.items(), key=lambda kv: -kv[1]) if v < 30]
    for k, v in sorted(cnt.items(), key=lambda kv: -kv[1]):
        flag = "  ← 样本过少" if v < 30 else ""
        print(f"     {k:<12} {v:>4}{flag}")
    if small:
        print(f"\n  有 {len(small)} 类实例数 <30；少于 10 个的类基本学不会，建议补标或合并。")


if __name__ == "__main__":
    main()
