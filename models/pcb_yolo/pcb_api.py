# -*- coding: utf-8 -*-
"""PCB 元件检测/识别 对外接口（唯一入口，外部只需要 import 这个模块）。

    from pcb_api import load_inspector
    insp = load_inspector("configs/pcb_inspect.yaml")     # 或直接 PCBInspector(InspectConfig(...))
    dets = insp.inspect("board.jpg")                      # -> list[Detection]
    insp.save_overlay("board.jpg", "out.png")
    json.dump(insp.to_json(dets), fp, ensure_ascii=False)

命令行：
    python pcb_api.py --image board.jpg --json out.json --overlay out.png
    python pcb_api.py --images D:\\datasets\\pcb_rectified --json-dir out/

流程（与 PIPELINE.md 的四层对应）：
    L1 切片候选  -> ultralytics 检测模型（tile + overlap，低 conf 保召回）
    L2 裁图分类  -> 分类模型逐框判类（留 15% 上下文）
    L3 规则过滤  -> 几何先验 / 跨类去重 / 同类去重 / 每类上限
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np
import yaml
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:          # 允许外部任意 CWD 下 import
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("YOLO_CONFIG_DIR", str(ROOT / ".ultralytics"))

IMG_EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".webp")


# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #
@dataclass
class Detection:
    """一个元件检测结果（像素坐标，左上-右下）"""
    label: str
    score: float                     # 最终置信度（分类置信度）
    box: tuple[float, float, float, float]
    det_score: float = 0.0           # 候选层置信度
    class_id: int = -1

    @property
    def xyxy(self) -> tuple[float, float, float, float]:
        return self.box

    @property
    def wh(self) -> tuple[float, float]:
        x1, y1, x2, y2 = self.box
        return x2 - x1, y2 - y1

    @property
    def center(self) -> tuple[float, float]:
        x1, y1, x2, y2 = self.box
        return (x1 + x2) / 2, (y1 + y2) / 2

    def to_dict(self) -> dict:
        x1, y1, x2, y2 = (round(float(v), 1) for v in self.box)
        return {
            "label": self.label,
            "score": round(float(self.score), 4),
            "det_score": round(float(self.det_score), 4),
            "bbox": [x1, y1, x2, y2],
            "class_id": int(self.class_id),
        }


@dataclass
class InspectConfig:
    """一次检测的全部参数；写在 yaml 里就是一个配置文件"""
    det_weights: str = str(ROOT / "runs/pcb26n_b4/weights/best.pt")
    cls_weights: str | None = str(ROOT / "runs/pcb_cls/weights/best.pt")
    priors: str | None = str(ROOT / "rules_priors.json")
    data_yaml: str = str(ROOT / "dataset/data.yaml")

    tile: int = 320                  # 0 = 不切片，整图推理
    overlap: float = 0.25
    imgsz: int = 640                 # 检测输入尺寸
    cls_imgsz: int = 224             # 分类输入尺寸
    conf_candidate: float = 0.10     # L1：偏低，保召回
    conf_class: float = 0.30         # L2：低于此判 unknown
    cross_iou: float = 0.10          # L3：跨类去重（0 关闭）
    same_cls_iou: float = 0.55       # L3：同类去重
    aspect_lo: float = 0.6           # L3：长宽比下限（p5×该值以下拒，压方形误判）
    min_side: float = 6              # L3：最小短边（像素）
    crop_pad: float = 0.15           # L2 裁图留的上下文
    apply_rules: bool = True
    device: str = "0"

    def resolve_tile(self, w: int, h: int) -> int:
        """算出实际切片尺寸。

        tile > 0：固定值；tile == 0：整图不切；
        tile < 0（auto）：按短边自适应，规则与 backend/vision/pcb_pipeline_detector.py 一致：
            短边 ≤ 1200 → 640（小图别切太碎）
            短边 > 1200 → 320（大图小电阻需要放大）
        实测依据见 PIPELINE.md 13.3 与 PARAM_FORENSICS.md 第 2 节。
        """
        if self.tile >= 0:
            return self.tile
        return 640 if min(w, h) <= 1200 else 320

    @classmethod
    def from_yaml(cls, path: str | Path) -> "InspectConfig":
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        known = {f for f in cls.__dataclass_fields__}
        cfg = cls(**{k: v for k, v in raw.items() if k in known})
        # 相对路径一律相对项目根目录，避免受 CWD 影响
        for attr in ("det_weights", "cls_weights", "priors", "data_yaml"):
            val = getattr(cfg, attr)
            if val and not Path(val).is_absolute():
                setattr(cfg, attr, str(ROOT / val))
        return cfg


# --------------------------------------------------------------------------- #
# 工具函数
# --------------------------------------------------------------------------- #
def _iou_matrix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)))
    x1 = np.maximum(a[:, None, 0], b[None, :, 0])
    y1 = np.maximum(a[:, None, 1], b[None, :, 1])
    x2 = np.minimum(a[:, None, 2], b[None, :, 2])
    y2 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.maximum(0, x2 - x1) * np.maximum(0, y2 - y1)
    aa = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1])
    bb = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return inter / (aa[:, None] + bb[None, :] - inter + 1e-9)


def _nms(boxes: np.ndarray, scores: np.ndarray, iou_thr: float) -> np.ndarray:
    if len(boxes) == 0:
        return np.zeros((0,), dtype=int)
    x1, y1, x2, y2 = boxes.T
    areas = np.maximum(0, x2 - x1) * np.maximum(0, y2 - y1)
    order = np.argsort(-scores)
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.maximum(0, xx2 - xx1) * np.maximum(0, yy2 - yy1)
        iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-9)
        order = order[1:][iou <= iou_thr]
    return np.array(keep, dtype=int)


def make_tiles(w: int, h: int, tile: int, overlap: float) -> list[tuple[int, int, int, int]]:
    step = max(1, int(tile * (1 - overlap)))
    xs = list(range(0, max(1, w - tile + 1), step))
    ys = list(range(0, max(1, h - tile + 1), step))
    if xs[-1] + tile < w:
        xs.append(max(0, w - tile))
    if ys[-1] + tile < h:
        ys.append(max(0, h - tile))
    return [(x, y, min(tile, w - x), min(tile, h - y)) for y in ys for x in xs]


def crop_with_pad(im: Image.Image, box: Sequence[float], pad: float) -> Image.Image:
    W, H = im.size
    x1, y1, x2, y2 = box
    px, py = (x2 - x1) * pad, (y2 - y1) * pad
    return im.crop((max(0, int(x1 - px)), max(0, int(y1 - py)),
                    min(W, int(x2 + px) + 1), min(H, int(y2 + py) + 1)))


def _to_pil(src) -> Image.Image:
    if isinstance(src, Image.Image):
        return src.convert("RGB")
    if isinstance(src, np.ndarray):
        arr = src[:, :, ::-1] if src.ndim == 3 and src.shape[2] == 3 else src  # BGR -> RGB
        return Image.fromarray(arr.astype(np.uint8)).convert("RGB")
    p = Path(src)
    if not p.is_file():
        raise FileNotFoundError(f"找不到图片: {src}")
    return Image.open(p).convert("RGB")


# --------------------------------------------------------------------------- #
# 主类
# --------------------------------------------------------------------------- #
class PCBInspector:
    """一个板子的元件识别器：load 一次模型，之后可反复调用。"""

    def __init__(self, cfg: InspectConfig | None = None, config_path: str | Path | None = None):
        if cfg is None:
            cfg = InspectConfig.from_yaml(config_path) if config_path else InspectConfig()
        self.cfg = cfg
        self._det = None
        self._cls = None
        self.priors = {}
        self.names: list[str] = []
        self._loaded = False

    # ---------------- 惰性加载 ----------------
    def _ensure_loaded(self):
        if self._loaded:
            return
        from ultralytics import YOLO

        self._det = YOLO(self.cfg.det_weights)
        if self.cfg.cls_weights:
            p = Path(self.cfg.cls_weights)
            if p.is_file():
                self._cls = YOLO(str(p))
        # 类别 id 以 data.yaml 为准（稳定），分类器的名字只作为标签来源
        names_src = self._cls.names if self._cls is not None else self._det.names
        cls_names = [names_src[i] for i in sorted(names_src)] if isinstance(names_src, dict) else list(names_src)
        ds_names = []
        dy = Path(self.cfg.data_yaml) if self.cfg.data_yaml else None
        if dy and dy.is_file():
            raw = yaml.safe_load(dy.read_text(encoding="utf-8")).get("names") or {}
            ds_names = [raw[i] for i in sorted(raw)] if isinstance(raw, dict) else list(raw)
        self.names = ds_names or cls_names
        self._cls_names = cls_names
        if self.cfg.apply_rules and self.cfg.priors:
            p = Path(self.cfg.priors)
            if p.is_file():
                self.priors = json.loads(p.read_text(encoding="utf-8"))
        self._loaded = True

    # ---------------- 核心流程 ----------------
    def inspect(self, image, *, keep_unknown: bool = False) -> list[Detection]:
        """对一张图做 L1->L2->L3，返回 Detection 列表"""
        self._ensure_loaded()
        im = _to_pil(image)
        W, H = im.size

        # ---- L1 候选 ----
        boxes, dsc = self._candidates(im)
        if not len(boxes):
            return []
        keep = _nms(boxes, dsc, 0.5)
        boxes, dsc = boxes[keep], dsc[keep]

        # ---- L2 分类 ----
        if self._cls is not None:
            crops = [crop_with_pad(im, b, self.cfg.crop_pad) for b in boxes]
            res = self._cls.predict(crops, imgsz=self.cfg.cls_imgsz, verbose=False)
            cnames = self._cls.names
            labels = [cnames[int(r.probs.top1)] for r in res]
            scores = np.array([float(r.probs.top1conf) for r in res])
        else:  # 没有分类器就用检测器自己的类
            res = self._det.predict(im, conf=self.cfg.conf_candidate,
                                    imgsz=self.cfg.imgsz, verbose=False)[0]
            labels = [self._det.names[int(c)] for c in res.boxes.cls.cpu().numpy()]
            scores = res.boxes.conf.cpu().numpy().astype(float)
            boxes = res.boxes.xyxy.cpu().numpy()
            dsc = scores.copy()

        ids = np.array([self.names.index(n) if n in self.names else -1 for n in labels])

        # ---- L3 规则 ----
        alive = np.ones(len(boxes), dtype=bool)
        if self.cfg.apply_rules and self.priors and len(boxes):
            from rules import apply_rules
            alive, _ = apply_rules(boxes, scores, np.maximum(ids, 0), self.names, self.priors,
                                   same_cls_iou=self.cfg.same_cls_iou, aspect_lo=self.cfg.aspect_lo,
                                   cross_iou=self.cfg.cross_iou,
                                   min_side=self.cfg.min_side)
        alive &= ids >= 0
        alive &= scores >= self.cfg.conf_class

        out = []
        for i in np.where(alive)[0]:
            out.append(Detection(label=self.names[ids[i]], score=float(scores[i]),
                                 box=tuple(float(v) for v in boxes[i]),
                                 det_score=float(dsc[i]), class_id=int(ids[i])))
        out.sort(key=lambda d: (d.box[1], d.box[0]))
        if keep_unknown:
            for i in np.where(~alive & (scores > 0))[0]:
                out.append(Detection(label="unknown", score=float(scores[i]),
                                     box=tuple(float(v) for v in boxes[i]),
                                     det_score=float(dsc[i]), class_id=-1))
        return out

    def _candidates(self, im: Image.Image):
        W, H = im.size
        tile = self.cfg.resolve_tile(W, H)
        boxes, scores = [], []
        if tile and tile < min(W, H):
            tiles = make_tiles(W, H, tile, self.cfg.overlap)
            crops = [im.crop((x, y, x + tw, y + th)) for x, y, tw, th in tiles]
            res = self._det.predict(crops, conf=self.cfg.conf_candidate,
                                    imgsz=self.cfg.imgsz, verbose=False)
            for (x0, y0, _, _), r in zip(tiles, res):
                if len(r.boxes):
                    b = r.boxes.xyxy.cpu().numpy().astype(float)
                    b[:, [0, 2]] += x0
                    b[:, [1, 3]] += y0
                    boxes.append(b)
                    scores.append(r.boxes.conf.cpu().numpy().astype(float))
        else:
            r = self._det.predict(im, conf=self.cfg.conf_candidate,
                                  imgsz=self.cfg.imgsz, verbose=False)[0]
            if len(r.boxes):
                boxes.append(r.boxes.xyxy.cpu().numpy().astype(float))
                scores.append(r.boxes.conf.cpu().numpy().astype(float))
        if not boxes:
            return np.zeros((0, 4)), np.zeros((0,))
        return np.concatenate(boxes), np.concatenate(scores)

    def inspect_batch(self, sources: Iterable) -> list[list[Detection]]:
        return [self.inspect(s) for s in sources]

    # ---------------- 输出 ----------------
    def to_json(self, dets: list[Detection], image: str | None = None) -> dict:
        payload = {"objects": [d.to_dict() for d in dets], "count": len(dets)}
        if image:
            payload["image"] = str(image)
        payload["config"] = {
            "tile": self.cfg.tile, "conf_candidate": self.cfg.conf_candidate,
            "conf_class": self.cfg.conf_class, "cross_iou": self.cfg.cross_iou,
            "rules": self.cfg.apply_rules,
        }
        return payload

    def draw(self, image, dets: list[Detection], line_width: int = 2) -> Image.Image:
        im = _to_pil(image).copy()
        d = ImageDraw.Draw(im)
        font = _default_font(12)
        for det in dets:
            x1, y1, x2, y2 = det.box
            color = (255, 60, 60) if det.label != "unknown" else (255, 200, 0)
            d.rectangle([x1, y1, x2, y2], outline=color, width=line_width)
            text = f"{det.label} {det.score:.2f}"
            tb = d.textbbox((0, 0), text, font=font)
            ty = y1 - (tb[3] - tb[1]) - 4 if y1 - (tb[3] - tb[1]) - 4 > 0 else y1 + 1
            d.rectangle([x1, ty, x1 + (tb[2] - tb[0]) + 4, ty + (tb[3] - tb[1]) + 4], fill=color)
            d.text((x1 + 2, ty + 1), text, fill=(0, 0, 0), font=font)
        return im

    def save_overlay(self, image, path, dets: list[Detection] | None = None):
        dets = dets if dets is not None else self.inspect(image)
        self.draw(image, dets).save(path)
        return path

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._det = self._cls = None
        self._loaded = False


_FONT_CANDIDATES = [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf",
                    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]


def _default_font(size: int):
    for p in _FONT_CANDIDATES:
        if Path(p).is_file():
            try:
                from PIL import ImageFont
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    from PIL import ImageFont
    return ImageFont.load_default()


def load_inspector(config_path: str | Path | None = None) -> PCBInspector:
    """按 yaml 配置构造（默认 configs/pcb_inspect.yaml）"""
    if config_path is None:
        default = ROOT / "configs" / "pcb_inspect.yaml"
        config_path = default if default.is_file() else None
    return PCBInspector(config_path=config_path)


# --------------------------------------------------------------------------- #
# 命令行
# --------------------------------------------------------------------------- #
def _cli():
    ap = argparse.ArgumentParser(description="PCB 元件识别")
    ap.add_argument("--config", default=None)
    ap.add_argument("--image", default=None)
    ap.add_argument("--images", default=None, help="图片目录")
    ap.add_argument("--json", default=None, help="单图结果写这里")
    ap.add_argument("--json-dir", default=None, help="目录模式下每张图一个 json")
    ap.add_argument("--overlay", default=None, help="单图叠加图输出路径")
    ap.add_argument("--overlay-dir", default=None)
    ap.add_argument("--conf", type=float, default=None, help="覆盖 conf_class")
    ap.add_argument("--keep-unknown", action="store_true",
                    help="把低置信度框也输出（label=unknown），供人工复核，防止静默漏检")
    ap.add_argument("--tile", type=int, default=None,
                    help="切片边长（0=整图）；现场照片分辨率高时调大，如 640")
    args = ap.parse_args()

    insp = load_inspector(args.config)
    if args.conf is not None:
        insp.cfg.conf_class = args.conf
    if args.tile is not None:
        insp.cfg.tile = args.tile

    files = []
    if args.images:
        files = [p for p in sorted(Path(args.images).iterdir()) if p.suffix.lower() in IMG_EXTS]
    elif args.image:
        files = [Path(args.image)]
    else:
        ap.error("需要 --image 或 --images")

    for f in files:
        dets = insp.inspect(f, keep_unknown=args.keep_unknown)
        if args.json_dir:
            Path(args.json_dir).mkdir(parents=True, exist_ok=True)
            (Path(args.json_dir) / f"{f.stem}.json").write_text(
                json.dumps(insp.to_json(dets, f), ensure_ascii=False, indent=2), encoding="utf-8")
        if args.overlay_dir:
            Path(args.overlay_dir).mkdir(parents=True, exist_ok=True)
            insp.save_overlay(f, Path(args.overlay_dir) / f"{f.stem}.png", dets)
        if args.json and len(files) == 1:
            Path(args.json).write_text(
                json.dumps(insp.to_json(dets, f), ensure_ascii=False, indent=2), encoding="utf-8")
        if args.overlay and len(files) == 1:
            insp.save_overlay(f, args.overlay, dets)
        print(f"{f.name}: {len(dets)} 个元件 -> "
              + ", ".join(f"{d.label}×{sum(1 for x in dets if x.label == d.label)}"
                          for d in _uniq(dets)))


def _uniq(dets):
    seen = []
    for d in dets:
        if d.label not in {x.label for x in seen}:
            seen.append(d)
    return seen


if __name__ == "__main__":
    sys.exit(_cli())
