# -*- coding: utf-8 -*-
"""L1 前置：把多类检测数据集转成单类（只判"是不是元件"）。

  python make_single_class.py --src dataset --dst dataset_single --name 元件

标签里的类别 id 全部改成 0，坐标不动；图片直接复制。
"""
import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="dataset")
    ap.add_argument("--dst", default="dataset_single")
    ap.add_argument("--name", default="元件")
    args = ap.parse_args()

    src, dst = ROOT / args.src, ROOT / args.dst
    total = 0
    for split in ("train", "val"):
        (dst / "images" / split).mkdir(parents=True, exist_ok=True)
        (dst / "labels" / split).mkdir(parents=True, exist_ok=True)
        for ip in sorted((src / "images" / split).iterdir()):
            shutil.copy2(ip, dst / "images" / split / ip.name)
            lp = src / "labels" / split / f"{ip.stem}.txt"
            out = []
            if lp.is_file():
                for line in lp.read_text(encoding="utf-8").splitlines():
                    if not line.strip():
                        continue
                    parts = line.split()
                    out.append("0 " + " ".join(parts[1:]))
            (dst / "labels" / split / f"{ip.stem}.txt").write_text(
                "\n".join(out) + ("\n" if out else ""), encoding="utf-8")
            total += len(out)

    (dst / "data.yaml").write_text(
        f"# 单类：只做\"是不是元件\"\npath: {dst.as_posix()}\ntrain: images/train\nval: images/val\n"
        f"nc: 1\nnames:\n  0: {args.name}\n", encoding="utf-8")
    print(f"{dst}  框总数 {total}")
    for split in ("train", "val"):
        n = len(list((dst / "images" / split).glob("*")))
        print(f"  {split}: {n} 张")


if __name__ == "__main__":
    main()
