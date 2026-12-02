# PCB 元件检测与识别

从 LabelMe 标注出发，训练「切片候选检测 + 裁图分类 + 几何规则」三级流水线，
对校正后的 PCB 正视图输出每个元件的位置与类别。

**当前指标**（2 张未见板 / 88 个真值框）：

| 召回 | 类别正确 | 误报 | 端到端「检出且类别对」 |
|---|---|---|---|
| 0.955 | 0.909 | 5 个（≈2.5/板） | 0.909 |

> 数据只有 17 张图 / 22 类（13 类 <20 实例），这个数字是**当前数据量下的上限附近**，
> 换全新板型会下降。补数据流程见第 7 节。

---

## 1. 快速开始

```powershell
pip install ultralytics opencv-python pillow numpy pyyaml

# 单图推理（Python API）
python -c "from pcb_api import load_inspector; i = load_inspector('configs/pcb_inspect.yaml'); print(i.to_json(i.inspect(r'D:\datasets\pcb_rectified\IMG20261125192124.jpg')))"

# 命令行推理 + 叠加图 + JSON
python pcb_api.py --image D:\board.jpg --overlay out.png --json out.json

# 整目录批量
python pcb_api.py --images D:\boards --overlay-dir out\png --json-dir out\json
```

---

## 2. 目录结构

```
pcb_yolo/
├─ pcb_api.py            # ★ 对外接口（PCBInspector / load_inspector / CLI）
├─ pipeline.py           # ★ 流水线编排（refresh / train / eval / all）
├─ configs/
│  └─ pcb_inspect.yaml   # 推理配置（模型路径 + 全部阈值）
├─ rules.py              # L3 规则层：先验统计 + 过滤
├─ rules_priors.json     # 每类几何先验（补数据后自动重算）
├─ labelme2yolo.py       # 数据转换 + 体检
├─ make_crops.py         # L2 前置：标注框 -> 分类裁剪图
├─ make_single_class.py  # 实验：多类 -> 单类（已否决，保留备查）
├─ train.py              # L1 检测训练（支持 --resume）
├─ train_cls.py          # L2 分类训练
├─ eval_two_stage.py     # 四层串联评估
├─ tile_predict.py       # 切片推理 + 召回/PR 实验（eval 复用其工具函数）
├─ predict_show.py       # 可视化：左 GT / 右预测（eval、crop_sheet 复用）
├─ crop_sheet.py         # 抽查裁剪图是否裁对（加数据时用）
├─ validate_dataset.py   # 数据集独立校验
├─ dataset/              # 22 类数据集（train/val）
├─ crops22/              # 分类裁剪图（由 refresh 生成，可随时重建）
├─ runs/                 # 训练产物（best.pt / results.csv）
├─ PIPELINE.md           # 本文（唯一文档）
└─ .gitignore
```

> `dataset/`、`crops22/`、`runs/` 都由脚本生成，仓库里不提交（见 `.gitignore`）。

---

## 3. 系统架构

单模型做不到「又准又全」，所以把两种目标拆给不同层：

| 层 | 职责 | 实现 | 关键参数 | 实测贡献 |
|---|---|---|---|---|
| **L1 候选** | 只求「不漏」，多报无妨 | 320 切片 + 22 类检测器（低阈值） | `tile/overlap/conf_candidate` | 召回 0.67 → 0.955 |
| **L2 分类** | 只求「类别对」 | 裁剪图分类器（224） | `conf_class/crop_pad` | 类别正确 0.489 → 0.932 |
| **L3 规则** | 求「不误报」 | 几何先验 + 跨类/同类去重 + 每类上限 | `cross_iou/min_side` | 误报 36 → 5 |
| **L4 复核** | 兜底（未实现） | 低置信度 → unknown → 人工队列 | — | — |

### 为什么 L1 要切片

640 的图里 0603 电阻只有约 20px。切成 320 的块再放大到 640 输入，**等效分辨率翻倍**。
实测（同 88 个真值框）：

| 配置 | 召回 | 精确率 |
|---|---|---|
| 整图 conf 0.25 | 0.670 | 0.94 |
| 切片 320 conf 0.15 | 0.909 | 0.79 |
| 切片 320 conf 0.10 | 0.966 | 0.70 |

切片是「提高召回」最有效的一招，代价是约 3 倍推理时间（17ms → 50ms/图）。
注意 `tile=256` 反而更差（0.739）：切太小会让元件相对尺度偏离训练分布。

### 为什么 L2 要单独分类

检测器被迫同时回答「在哪里」和「是什么」，而 22 类里 13 类样本 <20，类别只能乱猜。
把裁剪图单独喂给分类器：

| | 检测器自带类别 | L2 分类器 |
|---|---|---|
| top-1 | 0.489 | **0.932** |
| LED灯 | 3/20 | **20/20** |
| 排针 | 8/30 | **26/30** |

### L3 的规则（`rules.py`）

| 规则 | 内容 | 依据 |
|---|---|---|
| R1/R2/R3 | 宽高落在 `[0.4×p5, 2.5×p95]` 外、长宽比超 `p95×1.6`、短边 <6px → 拒 | 从标注统计每类分布 |
| **R6 跨类去重** | 不同类别但 IoU > `cross_iou` → 只留置信度高的 | 切片重叠区会产生同一元件的偏移框，被分到不同类，同类 NMS 管不到 |
| R4 同类去重 | 同类 IoU > 0.55 → 留一个 | — |
| R5 每类上限 | 单图某类框数 > 单板历史最大 ×1.3 → 按置信度截断 | 一块板不可能有 200 个蜂鸣器 |

实测误报来源：30 个误报里 **23 个是「同一元件被框两次」**，只有 7 个是凭空误检。
所以 R6 是主力（去掉 26 个框），几何规则只值 6 个。

---

## 4. 数据规范

### 输入：LabelMe 标注

```
D:\datasets\pcb_rectified\
  IMG20261124110757.jpg
  IMG20261124110757.json      # labelme 4.2.0，shape_type: rectangle/polygon/quadrilateral
```

转换后：

```
dataset/
  data.yaml                 # nc + names（类别 id 的唯一真源）
  images/train|val/*.jpg
  labels/train|val/*.txt    # cls xc yc w h（归一化）
```

转换规则：
- 只处理 `rectangle / polygon / quadrilateral / circle`，统一转**轴对齐 bbox**；
- 坐标越界先裁剪，裁剪后短边 <2px 的框丢弃并计数；
- 默认按**拍摄批次**切分（连拍的多张不跨 train/val，避免 val 泄漏）；
- 输出 `audit_report.txt`：类别分布 / 越界 / 丢弃 / 切分 / 无标注图。

### 类别表（当前 22 类，`class_id` 以 data.yaml 为准）

| id | 名称 | 实例 | id | 名称 | 实例 | id | 名称 | 实例 |
|---|---|---|---|---|---|---|---|---|
| 0 | 贴片电阻 | 326 | 8 | 芯片 | 25 | 16 | 数码显示屏 | 4 |
| 1 | 贴片发光二极管 | 223 | 9 | 接口 | 16 | 17 | 场效应管 | 4 |
| 2 | 贴片二级管 | 66 | 10 | AMS1117 | 15 | 18 | 电源 | 4 |
| 3 | 色环电阻 | 54 | 11 | 电解电容 | 12 | 19 | 光敏电阻 | 4 |
| 4 | 排针 | 49 | 12 | 三极管 | 10 | 20 | 二极管 | 3 |
| 5 | 按钮开关 | 36 | 13 | 电容 | 9 | 21 | 电位器 | 2 |
| 6 | 拨动开关 | 34 | 14 | 瓷片电容 | 9 | | | |
| 7 | LED灯 | 25 | 15 | 蜂鸣器 | 8 | | | |

共 938 个框 / 17 张图（train 15 / val 2）。

> `贴片二级管` 是标注错别字（原样保留）；`AMS1117` 是型号不是器件类别；
> `电容/瓷片电容/电解电容` 三者是否细分需业务确认。合并方案见下一节。

### 数据体检摘要

| 项 | 结果 |
|---|---|
| json 总数 / 可用 | 18 / 17（1 个 json 的图片缺失，已跳过） |
| 框总数 | 938 |
| 坐标越界 | 0 |
| shape 类型 | rectangle 877 / polygon 50 / quadrilateral 11（统一转 bbox） |
| 重复框 | 0 |
| 有图无标注 | 1 张（未纳入） |

详细报告由 `labelme2yolo.py` 生成到 `dataset/audit_report.txt`。

### 类别合并（可选）

`dataset/data.yaml` 里 22 类，`class_id` 以它为准。合并类别只需一个表：

```json
// alias_merge.json
{ "贴片二级管": "二极管", "AMS1117": "芯片", "排针": "连接器" }
```

```powershell
python labelme2yolo.py --src <dir> --dst dataset_merge --alias alias_merge.json
```

> 建议正式项目合并到 8~10 类：13 个类只有 2~4 个实例，模型学不会，还制造误报。

---

## 5. 训练

```powershell
# 一条命令：转换 + 裁剪 + 先验 + 训练 + 评估
python pipeline.py all --src D:\datasets\pcb_rectified --epochs 250 --cls-epochs 60 --seq-scan
```

拆开跑：

```powershell
python pipeline.py refresh --src D:\datasets\pcb_rectified          # 数据/裁剪/先验
python pipeline.py train --det-model yolov8n.pt --epochs 250 --batch 4 --seq-scan
python pipeline.py eval --cross-iou 0.10
```

### 两条实测结论（都是踩过的坑）

1. **batch 决定步数，不是 epoch**：15 张图 + `batch=16` → 每 epoch 只有 1 次参数更新，
   100 epoch 才 100 步，mAP50 只有 0.28；改 `batch=4`（4 步/epoch）后 mAP50 0.85。
   **小数据集必须用小 batch。**
2. **单类检测器方案已否决**：把 22 类合并成「元件」一类重训，候选框从 121 涨到 217、
   误报 5 → 18。原因是类别竞争本身就在抑制噪声（焊盘/通孔/丝印在 22 类上都拿不到分）。
   代码保留在 `make_single_class.py`，结论见第 10 节。

### 训练参数建议

| 参数 | 建议 | 说明 |
|---|---|---|
| `batch` | 4 | 15 张图的极限，保证每 epoch ≥4 步 |
| `epochs` | 250 + `patience 40` | 实际会在 100~160 早停 |
| `imgsz` | 640 | 源图 640 就别设 960（插值无增益） |
| `--seq-scan` | DSH 沙箱必需 | 把 ultralytics 的进程池降级为串行 |
| `--workers 0` | 同上 | 沙箱里 DataLoader 子进程也会被拒 |

---

## 6. 评估

```powershell
python pipeline.py eval --cross-iou 0.10
```

输出四项（以 GT 框为基准，IoU≥0.5 匹配）：

| 指标 | 含义 |
|---|---|
| ① 检测器自带类别 top-1 | 不拆层的情况（对照基线） |
| ② L2 分类器 top-1 | 假设定位完美，衡量分类能力 |
| ③ 两阶段 recall | 检出了多少（不看类别） |
| ③ 两阶段 误报 | 多出来的框数/板 |
| ③ 端到端正确 | 检出 **且** 类别对（最终交付指标） |

另外 `--dump-fp` 会打印误报来源（部分重叠/完全无重叠）与按类分布。

数据集本身的质量检查：

```powershell
python validate_dataset.py --data dataset    # 配对/范围/退化框/重复框，0 error 才算过
```

---

## 7. 加数据的流程

**只做两件事：把新标注丢进同一个目录，跑 `pipeline.py all`。**

```powershell
# 1) 新板子的 jpg+json 放进同一个 LabelMe 目录（文件名不要冲突）
copy D:\new_boards\*.jpg D:\datasets\pcb_rectified\
copy D:\new_boards\*.json D:\datasets\pcb_rectified\

# 2) 一把梭：重新切分 -> 重建裁剪图 -> 重算先验 -> 重训两模型 -> 评估
python pipeline.py all --src D:\datasets\pcb_rectified --epochs 250 --cls-epochs 60 --seq-scan

# 3) 把 configs/pcb_inspect.yaml 里的权重指到新产物
#    det_weights: runs/pcb_det/weights/best.pt
#    cls_weights: runs/pcb_cls/weights/best.pt
```

注意事项：

- **必须重算先验**（`refresh` 会自动做）：`rules_priors.json` 里的尺寸/长宽比/单板最大数量
  是从标注统计的，数据变了不重算，L3 会用旧分布误杀新元件。
- **必须重训分类器**（`refresh` 会重建 `crops22`）：新增类别只改检测器是不够的。
- 新增类别时改 `data.yaml` 的 `names`（由 labelme2yolo 自动生成，或手工维护 alias 表）。
- 新板型建议先只跑推理看漏检：`--conf 0.15`，不要急着重训。

---

## 8. 接口

### Python

```python
from pcb_api import load_inspector, InspectConfig

insp = load_inspector("configs/pcb_inspect.yaml")   # 也可 PCBInspector(InspectConfig(...))

dets = insp.inspect("board.jpg")                    # list[Detection]
for d in dets:
    print(d.label, round(d.score, 3), [round(v) for v in d.box])

payload = insp.to_json(dets, image="board.jpg")
insp.save_overlay("board.jpg", "overlay.png", dets)

# 需要把「不确定」的也拿出来（给 L4 人工复核）
all_boxes = insp.inspect("board.jpg", keep_unknown=True)
```

`Detection` 字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `label` | str | 类别名（`unknown` 表示低置信度） |
| `score` | float | 分类置信度 |
| `det_score` | float | 候选层置信度 |
| `box` | (x1,y1,x2,y2) | 像素坐标，左上-右下 |
| `class_id` | int | 以 `data.yaml` 为准；-1 = 未知 |

### JSON 输出

```json
{
  "image": "board.jpg",
  "count": 2,
  "objects": [
    {"label": "贴片电阻", "score": 0.93, "det_score": 0.62,
     "bbox": [120.5, 88.1, 141.2, 108.9], "class_id": 0}
  ],
  "config": {"tile": 320, "conf_candidate": 0.1, "conf_class": 0.3, "cross_iou": 0.1, "rules": true}
}
```

### 命令行

```powershell
python pcb_api.py --config configs/pcb_inspect.yaml --image board.jpg --overlay out.png --json out.json
python pcb_api.py --images D:\boards --overlay-dir out\png --json-dir out\json
python pcb_api.py --image board.jpg --conf 0.15        # 临时覆盖 conf_class
```

### 阈值怎么选

| 参数 | 默认 | 调大 | 调小 |
|---|---|---|---|
| `conf_candidate` (L1) | 0.10 | 误报少、漏检多 | 更全、噪声多 |
| `conf_class` (L2) | 0.30 | 只留高把握，可能漏 | 保留更多 unknown |
| `cross_iou` (L3) | 0.10 | 更保守（少删） | 删得更狠，**密集板慎用 <0.15** |
| `tile` | 320 | 更快、小目标变差 | 更全、更慢 |

---

## 9. 实测记录

### 效果分解（2 张 val / 88 个真值框）

| 阶段 | 召回 | 类别正确 | 误报 |
|---|---|---|---|
| 原始单模型 conf 0.25 | 0.670 | 0.489 | — |
| + 切片 320 / conf 0.10 | 0.966 | 0.489 | 36 |
| + L2 分类 | 0.966 | 0.920 | 36 |
| + L3 几何规则 | 0.966 | 0.920 | 30 |
| + L3 跨类去重 0.35 | 0.966 | 0.920 | 22 |
| + L3 跨类去重 0.25 | 0.966 | 0.920 | 18 |
| + L3 跨类去重 0.10 | 0.955 | 0.909 | **5** |

### 模型对比

| 方案 | 结论 |
|---|---|
| YOLO26n 22 类（batch 4） | ✅ 采用，mAP50 0.834 |
| YOLO26n 22 类（batch 16） | ❌ 每 epoch 1 步，mAP50 0.28 |
| YOLO26n 单类（元件） | ❌ 误报 5 → 18，召回不变 |
| YOLOR (PyTorch) | ❌ 无 C++ 训练框架，生态停滞，不划算 |

### 数据问题清单

- `IMG20261124195140.json` 的图缺失（已跳过）；`IMG20261125192104.jpg` 无标注（未纳入）。
- `110757~110817` 每张约 20 框，同批其它图 51 框 —— **疑似漏标**，这些漏标在训练时是假负样本，
  直接压 recall，补数据时优先复查。
- 22 类里 13 类实例 <20：`数码显示屏/场效应管/电源/光敏电阻/电位器` 只有 2~4 个。
- 图片尺寸混用 640×640 与 640×480，YOLO 会 letterbox，但混比例让小目标更糊。

---

## 10. 已知限制与下一步

**限制（都是数据决定的）**

1. val 只有 2 张图（同一块直插板），所有指标偏乐观，且这 5 个误报是在同批图上调出来的。
2. 只见过约 5 种板型，换全新布局精度会掉；类别靠 L2 撑，位置靠 L1 撑。
3. L4 未实现：剩余 4 个凭空误检只能靠人工复核兜底。

**下一步（按收益排序）**

| 优先级 | 事项 | 预期 |
|---|---|---|
| P0 | 采集 1280+ 分辨率，补到 150 张、每类 100+ 实例 | 召回 0.955 → 0.98 |
| P0 | 复查漏标（尤其 110757~110817） | 直接抬 recall |
| P1 | 类别合并到 8~10 类 | 类别正确率提升、误报下降 |
| P1 | L4 复核队列（低置信度 + unknown → 人工） | 流程上「零误放」 |
| P2 | 固定板型模板对齐（位置表逐点验证） | 已知板型接近 100% |
| P2 | 旋转框（OBB）支持斜置元件 | 贴合度、极性判断 |

---

## 11. 环境与依赖

| 项 | 版本 |
|---|---|
| Python | 3.11 |
| ultralytics | 8.4.187 |
| torch | 2.5.1+cu121 |
| GPU | RTX 4050 Laptop 6GB |
| onnx（导出用，需另装） | `pip install "onnx>=1.12,<2" onnxruntime onnxslim` |

导出给 C++/TensorRT：

```powershell
yolo export model=runs/pcb_det/weights/best.pt format=onnx imgsz=640 quantize=16 simplify=True
yolo export model=runs/pcb_det/weights/best.pt format=engine imgsz=640 quantize=16 workspace=4
```

> 中文类别名需要字体：`pcb_yolo/.ultralytics/Ultralytics/Arial.Unicode.ttf`
> （缺失时 ultralytics 会自动下载 22MB，网络差会卡住）。换机器先补这个文件。

---

## 12. 提交仓库前的建议

`.gitignore` 已包含：权重 / runs / 裁剪图 / 预测输出 / 数据集图片（见仓库根 `.gitignore`）。
需要入库的只有：`*.py`、`configs/`、`rules_priors.json`、`dataset/data.yaml`、本文件。

体积参考：17 张图约 2MB，权重 5.2MB + 5.5MB。若要连数据集一起提交，
建议用 git-lfs 或只提交 `data.yaml` + 转换脚本。

---

## 14. 两组数据 → 两套模型（2026-12-01）

两批数据分布差别很大，训练成**两套独立模型**，各自配一份配置与几何先验。

| | **A 组** | **B 组** |
|---|---|---|
| 数据目录 | `D:\datasets\pcb_rectified` | `D:\datasets\图片` |
| 图片 / 框 | 14 张（train 11 / val 3）/ 192 框 | 35 张（train 28 / val 7）/ 1887 框 |
| 数据特点 | 高清整板照，元件 **150~290 px**，画面几乎被板占满 | 混合来源（整板照+微距），贴片元件 **15~60 px**，板型多 |
| 适用场景 | 外接摄像头 | 正常环境（当前默认使用） |
| 调用规则 | 图片来源是外接摄像头拍照时调用 A 组 | 其他来源一律用 B 组 |
| 类别 | 15 类有标注 | 22 类 |
| 检测权重 | `PcbA-Yolo26n-640-174-Best.pt` | `PcbB-Yolo26n-960-163-Best.pt` |
| 分类权重 | `PcbA-Cls-224-80-Best.pt` | `PcbB-Cls-224-80-Best.pt` |
| 配置 | `configs/pcb_a.yaml` | `configs/pcb_b.yaml` |
| 几何先验 | `rules_a.json` | `rules_b.json` |

### 14.1 指标（各自的 val 集）

| | A 组 | B 组 |
|---|---|---|
| 检测 mAP50 / mAP50-95 | **0.979 / 0.766** | 0.702 / 0.528 |
| 检测 P / R | 0.890 / 0.836 | 0.887 / 0.672 |
| L2 分类 top-1 | 0.963 | 0.948 |
| **两阶段召回** | **1.000** | **0.938** |
| **端到端「检出且类别对」** | **0.963** | **0.872** |
| 误报 / 板 | **0** | 10 个 / 7 张 ≈ 1.4 |

> A 组只有 3 张 val（27 个框），指标很乐观；B 组 7 张 val（290 个框）更有代表性。

B 组的短板集中在少样本类：`三极管 0/7`、`接口 0/4`、`电容 0/6`、`二极管 0/4`
——检测阶段就漏了（这些类在训练集里只有 5~23 个实例）。分类器一旦被喂到框是能判对的。

### 14.2 重要更正：`tile` 取决于训练的等效缩放，不是分辨率

之前按"图大就用小 tile"的经验，在 A/B 两套数据上**完全反了**。实测：

| 推理 tile | A 组召回 | B 组召回 |
|---|---|---|
| **0（整图）** | **1.000** | **0.914** |
| 320 | 0.111 | 0.379 |
| 480 | 0.222 | 0.738 |
| 640 | 0.556 | 0.824 |
| 960 | 0.667 | — |

原因很直接：**训练时 `imgsz=640` 就是把整图缩到 640**。推理时再切成小块放大，
元件在模型眼里就比训练时大 3~6 倍，直接掉到 0.1~0.6。
之前"切片有效"是在**640px 小图 + 元件只有 20px** 的旧数据上得到的结论——
那时切片是放大到接近训练尺度，方向恰好相反。

**正确规则：推理的等效缩放要和训练一致。**

| 训练方式 | 推理 |
|---|---|
| 整图缩放到 640（本仓库当前做法） | `tile: 0` |
| 切片训练（每块 640） | 推理用同样大小的 tile |

### 14.3 另一个坑：几何先验必须按数据集重算

`rules_priors.json` 是**从标注统计出来的**。A 组的元件有 150~290px，旧的 640px 数据是 20~40px；
直接套旧先验，L3 的尺寸规则会把 A 组 95/127 个框全部判成"尺寸不符"：

```
用旧先验: recall 0.000 （R1_尺寸不符 95 个）
用 rules_a.json: recall 1.000
```

所以每套模型都要有自己的一份 `rules_*.json`，`configs/pcb_a.yaml` / `pcb_b.yaml`
里已分别指向。

### 14.4 用法

```powershell
cd models\pcb_yolo

# A 组
python pcb_api.py --config configs/pcb_a.yaml --images D:\datasets\pcb_rectified --overlay-dir out\a --json-dir out\a_json

# B 组
python pcb_api.py --config configs/pcb_b.yaml --images D:\datasets\图片 --overlay-dir out\b --json-dir out\b_json
```

```python
from pcb_api import load_inspector
insp = load_inspector("configs/pcb_b.yaml")
dets = insp.inspect("board.jpg")
```

**不要混用**：A 组权重 + B 组配置（或反之）会因类别表、先验、tile 全不一致而报废。

### 14.5 复训命令（留档）

```powershell
# 转换（alias_v2.json 把 贴片三极管/贴片电容/贴片电解电容/可调电阻/1N4148/短接帽 归并到既有 22 类）
python labelme2yolo.py --src D:\datasets\pcb_rectified --dst dataset_a --alias alias_v2.json
python labelme2yolo.py --src D:\datasets\图片         --dst dataset_b --alias alias_v2.json

# 检测
python train.py --data dataset_a/data.yaml --model yolo26n.pt --epochs 200 --batch 4 --imgsz 640 --seq-scan --name pcb_a_det
python train.py --data dataset_b/data.yaml --model yolo26n.pt --epochs 200 --batch 4 --imgsz 640 --seq-scan --name pcb_b_det

# 分类
python make_crops.py --dataset dataset_a --out crops_a
python make_crops.py --dataset dataset_b --out crops_b
python train_cls.py --data crops_a --model yolo26n-cls.pt --epochs 80 --seq-scan --name pcb_a_cls
python train_cls.py --data crops_b --model yolo26n-cls.pt --epochs 80 --seq-scan --name pcb_b_cls

# 先验 + 评估
python rules.py --dataset dataset_a --out rules_a.json
python rules.py --dataset dataset_b --out rules_b.json
python eval_two_stage.py --dataset dataset_a --det runs/pcb_a_det/weights/best.pt --cls runs/pcb_a_cls/weights/best.pt --tile 0 --priors rules_a.json --rules --cross-iou 0.10
python eval_two_stage.py --dataset dataset_b --det runs/pcb_b_det/weights/best.pt --cls runs/pcb_b_cls/weights/best.pt --tile 0 --priors rules_b.json --rules --cross-iou 0.10
```

### 14.6 A/B 之后该怎么选

- 现场拍的是**整板高清照**（板占满画面、元件大）→ 用 A 组，指标最好（0.963）。
- 现场是**混合来源、板型多变、贴片元件很小** → 用 B 组，召回 0.917、误报 2.3/板。
- 两者合训会互相拉扯（尺度与类别分布差异大），**不要合并**成一套；需要覆盖更多板型就继续扩 B 组。

### 14.7 精度提升实验（2026-12-01，B 组）

B 组原来是 0.917 召回 / 0.852 类别 / 2.3 误报每板。试了四类手段：

| 手段 | 结果 | 结论 |
|---|---|---|
| 调 `conf1`/`conf2`/`cross_iou`（16 组） | F1 0.883~0.890，几乎不动 | 后处理已到顶，别在这上面花时间 |
| 推理 `imgsz 800`（640 模型） | 召回不变、误报 16→21 | 无效，还更慢 |
| **训练 + 推理 `imgsz 960`** | mAP50-95 **0.511 → 0.528**，召回 **0.917 → 0.938**，类别 **0.852 → 0.872** | ✅ 有效，小元件细节保住了 |
| 960 模型配 `conf1=0.14` + `cross_iou=0.20` | 误报 **17 → 10**（2.4 → 1.4 每板），召回不变 0.938 | ✅ 采纳 |

最终 B 组：**召回 0.938 / 类别 0.872 / 误报 1.4 每板**（7 张 val / 290 框），
权重 `PcbB-Yolo26n-960-163-Best.pt`（best@124），配置 `configs/pcb_b.yaml`（`imgsz: 960`）。

仍为 0 的少样本类没变（`三极管`、`接口`、`电容`、`二极管`，各 4~23 个实例）——
它们的瓶颈是**标注量**，不是分辨率，只能靠补数据。

复现：

```powershell
python train.py --data dataset_b/data.yaml --model yolo26n.pt --epochs 200 --batch 4 `
  --imgsz 960 --seq-scan --name pcb_b_det960
python sweep_thresholds.py --dataset dataset_b `
  --det runs/pcb_b_det960/weights/best.pt --cls runs/pcb_b_cls/weights/best.pt --priors rules_b.json `
  --tile 0 --imgsz 960 --conf1 0.10 0.14 0.16 --cross 0.10 0.20
```

---

## 15. X 组数据（2026-12-02，第三套）

| 项 | 值 |
|---|---|
| 源目录 | `E:\xb`（24 张 jpg + 24 个 json） |
| 数据集 | `dataset_x`：train 19 / val 5，**14 类**，302 框 |
| 图片 | 740~770 px，元件 40~230 px（偏大） |
| 检测权重 | `PcbX-Yolo26n-640-191-Best.pt`（best@151，mAP50 0.845 / mAP50-95 0.559） |
| 分类权重 | `PcbX-Cls-224-80-Best.pt`（80 轮，best@15，裁剪 top-1 1.000） |
| 配置 | `configs/pcb_x.yaml`（`tile: 0`、`imgsz: 640`） |
| 几何先验 | `rules_x.json` |

### 15.1 两个指标，差别很大（重要）

| 切分方式 | 召回 | 类别正确 | 误报 |
|---|---|---|---|
| 随机切分（val = a1~a5） | **1.000** | **1.000** | 0 |
| 整块板留出（train a/b/c，val d1~d6） | **0.788** | **0.682** | 7（/66 框） |

随机切分那组看着完美，但 `a1~a5` 和训练集里的 `a6` 是**同一块板连拍**（框数都是 15），
等于背答案。**只有第二行能代表"换一块没见过的板"的真实水平。**

文件名是 `a1..a6 / b1..b6 / c1..c6 / d1..d6`，没有时间戳，`labelme2yolo` 的连拍分组失效
（每张各自成组），所以随机切分把同一块板的照片拆到了 train 和 val 两边。
**以后加数据请按"板"命名并保证同板只出现在一侧**，或改用按文件名前缀分组切分。

### 15.2 用法

```powershell
cd models\pcb_yolo
python pcb_api.py --config configs/pcb_x.yaml --images E:\xb --overlay-dir out\x --json-dir out\x_json
```

### 15.3 三套模型怎么选

| 数据特征 | 用哪套 | 实测（同板随机 / 整板留出） |
|---|---|---|
| 高清整板照、元件 150~290px、板占满画面 | **A** | 1.000 / — |
| 混合来源、贴片元件 15~60px、板型多 | **B** | 0.938 / — |
| 740~770px、元件 40~230px、14 类 | **X** | 1.000 / **0.788** |

A/B 目前都只有随机切分结果（A 的 val 是 3 张、B 是 7 张）；X 组额外做了整板留出实验，
说明**同板随机切分能把召回虚高 20 个点**。评估 A/B 的真实泛化时，要按同样方法留出整板重测。

### 15.4 复训命令

```powershell
python labelme2yolo.py --src E:\xb --dst dataset_x
python train.py --data dataset_x/data.yaml --model yolo26n.pt --epochs 200 --batch 4 --imgsz 640 --seq-scan --name pcb_x_det
python make_crops.py --dataset dataset_x --out crops_x --pad 0.15
python train_cls.py --data crops_x --model yolo26n-cls.pt --epochs 80 --seq-scan --name pcb_x_cls
python rules.py --dataset dataset_x --out rules_x.json
python eval_two_stage.py --dataset dataset_x --det runs/pcb_x_det/weights/best.pt --cls runs/pcb_x_cls/weights/best.pt --tile 0 --imgsz 640 --priors rules_x.json --rules --cross-iou 0.10
```
