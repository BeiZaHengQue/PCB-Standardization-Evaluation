# 检测模型

## 文件怎么放

权重统一放在 `models/checkpoint/`，一个模型一个文件：

```text
models/
├── README.md                          # 本文件
└── checkpoint/
    ├── YoloV8n-1024-200-Best.pt       # 默认检测权重（14 类元件）
    └── YoloV8n-1024-200-Last.pt       # 同上模型的最后一轮快照（续训用）
```

五条规则：

1. **只放权重**。数据集、训练脚本、实验输出、临时文件都不要放进来。
2. **文件名写清楚**：`<模型>-<规格>-<训练轮次>.pt`，一眼能看出是什么、训了多少轮。
3. **必须走 Git LFS**。根目录 `.gitattributes` 已按后缀配好
   （`.pt`/`.pth`/`.onnx`/`.engine`/`.ckpt`/`.safetensors`/`.h5`/`.tflite`/`.pb`），
   直接 `git add` 就行；不要用 `git add -f` 绕开，也不要把权重复制到别的目录。
4. **换了权重就更新下面的表格**：文件、大小、SHA256、来源、用途。
5. **一个权重只留一份**。仓库里的路径就是运行时加载的路径，不再额外拷一份。
6. **例外：完整流程代码**放 `models/pcb_yolo/`（该目录自带 README 与 PIPELINE.md）。
   两级流程（检测候选 + 裁剪分类 + 几何规则）无法只靠一个 `.pt` 表达，按下面
   「除了权重还要放什么」的原则，把代码、类别表、阈值、几何先验集中在该子目录；
   **权重仍只放 `checkpoint/`**，子目录内不放权重复本。除此之外 `models/` 根下仍然只放权重与说明。

克隆后如果权重只有几十字节，是没拉 LFS：

```powershell
git lfs install
git lfs pull
```

后端会跳过这种指针文件（`backend/vision/detector.py`），能力自检显示
`weights_missing`，不会误报可用。

## 除了权重还要放什么

默认 14 类权重**不需要任何额外文件**，一个 `.pt` 就够了（`pcb_yolo/` 两级流程是唯一例外）：

| 需要的信息 | 来源 |
|---|---|
| 类别 id → 名称 | 权重内嵌的 `model.names`（`backend/vision/detector.py:190`） |
| 推理输入尺寸 | `PCB_DETECTOR_IMGSZ`，默认 1920 |
| 置信度阈值 | `PCB_DETECTOR_CONF`，默认 0.15 |
| 预处理 / NMS | Ultralytics 默认流程；自动标注写库前另做一次同类/跨类去重（`backend/services/box_overlap.py`，同类 IoU 0.6、跨类 0.9），不在此配置 |

`models/load.py` 是模型同事的独立去重脚本（2026-11-29 改为 IoS 0.85、
跨类别处理），没有接入产品链路；产品侧仍以
`box_overlap.dedupe_boxes`（IoU：同类 0.6、跨类 0.9）为准，两套口径
待用真实板统计后统一。

以后换成不带元数据的格式（ONNX、TensorRT engine 都不携带类别名）时，才需要同伴文件。
那时在 `models/` 下建 `<模型名>/` 子目录，把权重、类别表、输入尺寸、归一化参数放在一起，
并在本 README 补一段加载说明。不要把这些散放进 `checkpoint/`，那里只放单文件权重。

## 当前权重

| 文件 | 大小 | SHA256 前 12 位 | 用途 |
|---|---|---|---|
| `checkpoint/YoloV8n-1024-200-Best.pt` | 6,581,091 B | `9261346EC60A` | 默认检测权重（14 类元件，2026-11-09 重训版） |
| `checkpoint/YoloV8n-1024-200-Last.pt` | 6,581,091 B | `2A6F3BBD7595` | 同一次训练的最后一轮快照，续训用，平时不加载 |

### YoloV8n-1024-200（当前默认）

- 来源：同事本地训练，2026-11-09 重新训练后提交（`eda11ba`，原始路径
  `checkpoint/weights/best.pt`、`last.pt`，导出时间 2026-11-09 10:53 / 10:54），
  按本文件第 2 条规则改名并放到 `checkpoint/`
- 上一版是 2026-10-30 交付的同配置权重，已被本版替换并从仓库删除
- 框架：Ultralytics YOLO，`yolov8n.pt` 预训练起步，3,141,162 参数
- 训练：200 轮，`imgsz 1024`、`batch 8`、AdamW；训练集 `D:\78\dataset`
- 权重内嵌元数据为 `epoch=-1`、`best_fitness=None`（导出时已剥离）。上一版
  记录的第 200 轮指标（Precision 0.936、Recall 0.772、mAP@0.5 0.858、
  mAP@0.5:0.95 0.446）**不能套用到本版**，新版权重指标待同事补充
- 直接输出中文元件类别，自动标注的 `component_name` 就是这些名字，不用再人工改名

### YoloV12-Medium-160-FineTuned（已移除）

- 来源：上游 PCBInspect-AI 交付的 Git LFS 对象（2026-10-25 拉取）
- 框架：Ultralytics YOLO（`.pt`）
- 训练：两阶段微调共 160 轮（100 轮 640px + 60 轮 896px）
- 上游报告指标：mAP@0.5 0.839、mAP@0.5:0.95 0.741、Precision 0.974、Recall 0.779
- 只认 4 个结构类别，说不出元件是什么
- 2026-11-09 按北子指示从仓库删除，不再保留备查。需要对比或回退时从 Git
  历史恢复：`git checkout <旧提交> -- models/checkpoint/YoloV12-Medium-160-FineTuned.pt`，
  再 `git lfs pull` 拉取对象

上游还交付过 RF-DETR Medium（368 MB，Precision 0.991 / Recall 0.700）。
当前适配层只支持 YOLO 且优先 `.pt`，它从未被加载过，已从仓库移除。
以后要用，下载后放进 `checkpoint/` 并同步更新本表。

## 类别

`model.names` 随权重变化，换权重会整体改变标注语义。当前仓库只有一个模型。

### YoloV8n-1024-200（默认）

`model.names` 实测为 14 个中文元件类：

| id | 名称 | id | 名称 |
|---|---|---|---|
| 0 | 色环电阻 | 7 | 三极管 |
| 1 | LED灯 | 8 | 贴片电阻 |
| 2 | 电容 | 9 | 发光二极管 |
| 3 | 芯片 | 10 | 电源接口 |
| 4 | 蜂鸣器 | 11 | 数码屏幕 |
| 5 | 开关 | 12 | 接口 |
| 6 | 引脚 | 13 | 二极管 |

### YoloV12-Medium-160-FineTuned（已移除）

| id | 名称 |
|---|---|
| 0 | MountingHole |
| 1 | ComponentBody |
| 2 | SolderJoint |
| 3 | Lead |

上游 README 写的 `0: Background ... 4: Lead` 是错的，以权重里的 `model.names` 为准。

`backend/config/settings.py` 的 `region_category_pass_scores` 仍按旧的四个英文类名配置，
换到 14 类模型后这些覆盖全部不命中，评估阈值回退到统一的 `region_pass_score`（0.63，
2026-10-30 阈值分布实测标定），按类阈值需要按新类别重新标定。

## 运行依赖

推理依赖不在 `backend/requirements.txt` 里（体积大、按机器选 CPU/GPU）：

```powershell
# GPU（RTX 4050 Laptop 6GB，CUDA 12.6）
.\.venv\Scripts\python.exe -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cu126
.\.venv\Scripts\python.exe -m pip install ultralytics
```

CPU 版把 `--index-url` 换成默认索引即可。验证：

```powershell
.\.venv\Scripts\python.exe -c "import torch; print(torch.__version__, torch.cuda.is_available())"
```

## 配置

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `PCB_DETECTOR_WEIGHTS` | `checkpoint/YoloV8n-1024-200-Best.pt` | 权重文件或目录；未设置时先用默认权重，缺失或未拉 LFS 时回退扫描 `models/` |
| `PCB_DETECTOR_IMGSZ` | `1920` | 推理输入边长 |
| `PCB_DETECTOR_CONF` | `0.15` | 置信度阈值（产候选框，漏检代价高于误检） |

未设置 `PCB_DETECTOR_WEIGHTS` 时先查默认权重，再递归扫描 `models/`；扫描到的多个
权重优先 `.pt`，并按路径排序保证结果稳定。要临时换别的权重（例如续训快照）：

```powershell
$env:PCB_DETECTOR_WEIGHTS = "models/checkpoint/YoloV8n-1024-200-Last.pt"
```

## 推理尺寸实测

同一张矫正图（`product_flow_20261024_105947/40d777e3_rectified.jpg`，2707×1103），
GPU（RTX 4050 Laptop 6GB，torch 2.14.1+cu126）单次推理：

| imgsz | 框数 | 耗时 | 显存峰值 |
|---|---|---|---|
| 896 | 7 | 1.43s | — |
| 1280 | 11 | 1.50s | 0.27GB |
| 1600 | 42 | 1.62s | — |
| 1920 | 69 | 1.81s | 0.75GB |
| 2560 | 163 | 2.30s | 1.96GB |

`imgsz` 是当前漏检的主因：小元件在原图里只有几十像素，缩到 896 后基本消失。
默认取 `1920` 是框数与显存/耗时之间的折中；2560 会把丝印文字也大量框成
MountingHole（误检明显上升），暂不作为默认。（上表与这句都是 2026-10-24 用
四类旧模型实测的，14 类模型未按同样方法复测。）

## 已知限制

- 切片推理（SAHI 等）尚未接入。若要更高召回率，应先切片再合并，而不是继续放大 `imgsz`。
- 默认的 YoloV8n 只训练了 14 个元件类别，没有位号；候选框仍需人工增删。
- 默认权重是 3.1M 参数的小模型，六张真实矫正图上出框 20~88 个，明显少于旧的四类
  模型（48~200 个）——旧模型把每个焊点、每根引脚都框了一遍，新模型框的是元件本体，
  两者框的含义不同，数量不可直接比较。
- `region_category_pass_scores` 尚未按 14 个新类别重新标定，评估阈值目前统一走 0.63
  （2026-10-30 阈值分布实测：同板真实误判 0/80、错件漏检 0/230）。

### PcbYolo26n-640-156 / PcbClsYolo26n-224-60（已废弃 · 被 A/B 取代）
> ⚠️ **已废弃，请勿用于新场景。** 实测它在上线数据上明显劣于专用模型：
> 在 A 组数据（14 张高清整板照）上召回仅 0.333、类别正确 0.074；
> 在 B 组数据上类别 0.745（且该 val 集它训练时见过，数字偏乐观）。
> 现在按场景选 `PcbA-*`（高清整板）或 `PcbB-*`（混合小件），见下方"两组数据"一节。
> 保留这些文件只为复现历史结果与回退。

| 文件 | 大小 | SHA256 前 12 位 | 用途 |
|---|---|---|---|
| `checkpoint/PcbYolo26n-640-156-Best.pt` | 5,478,974 B | `8337594A9BDB` | L1 候选检测（22 类，切片推理） |
| `checkpoint/PcbYolo26n-640-156-Last.pt` | 5,480,254 B | `FF6B1A272AC6` | 同上最后一轮，续训用 |
| `checkpoint/PcbClsYolo26n-224-60-Best.pt` | 3,240,763 B | `7AC8E037320E` | L2 元件分类（938 张裁剪图） |
| `checkpoint/PcbClsYolo26n-224-60-Last.pt` | 3,240,763 B | `C53FBFEBF0E7` | 同上最后一轮 |

- 来源：本地训练，2026-11-26（检测）/ 11-27（分类）；流程与完整说明见 `pcb_yolo/PIPELINE.md`
- 框架：Ultralytics YOLO26n；检测 2.39M 参数（fused），imgsz 640、batch 4，实际 156 轮
  （patience 40 早停，best@128）
- 分类：YOLO26n-cls，imgsz 224、60 轮，850 张裁剪图训练 / 88 张未见板验证（top-1 0.932）
- **两个权重必须一起用**：检测只出「元件候选」，类别由分类器给。单独加载检测权重时
  22 类判对率仅 0.49（框对、类别乱）
- 指标（2 张未见板 / 88 个真值框）：召回 0.955、类别正确 0.909、误报 5 个（≈2.5/板）
- **类别与默认 14 类权重不同**（`排针`≈`引脚`、`按钮开关`+`拨动开关`≈`开关`、
  `电源`≈`电源接口`、`数码显示屏`≈`数码屏幕`、`贴片发光二极管`≈`发光二极管`），
  替换 backend 默认权重前必须先对齐库表映射
- 加载：`pcb_yolo/configs/pcb_inspect.yaml` 已指向上述权重，
  `from pcb_api import load_inspector`；backend 的 `PCB_DETECTOR_WEIGHTS` 默认值未改动


### PcbYolo26n-640-189-Field（2026-11-30 更新，现场数据版，当前默认）

| 文件 | 大小 | SHA256 前 12 位 | 用途 |
|---|---|---|---|
| `checkpoint/PcbYolo26n-640-189-Field-Best.pt` | 5,496,446 B | `7B6A3D6C6687` | **当前默认**：L1 候选检测（22 类，适配 1000~2200px 现场手机照片） |
| `checkpoint/PcbYolo26n-640-189-Field-Last.pt` | 5,496,446 B | `9B53B789667B` | 同上最后一轮，续训用 |

- 训练数据：31 张（15 张原 640px 板图 + 16 张现场照片），验证 6 张（2 旧 + 4 新）
- 训练配置：`imgsz 640`、`batch 4`、189 轮（patience 40 早停，best@150），
  验证 mAP50 0.866 / mAP50-95 0.584
- 实测（6 张 val / 257 个真值框，`tile 640`）：**召回 0.735、类别正确 0.673、误报 57**
  - 同条件下旧版 `640-156` 为 0.638 / 0.595 / 63；`tile 320` 时两者都显著更差
- **必须配 `tile: 640`**（现场图短边 1000~2200px）；若输入是 640px 小图，
  仍用 `PcbYolo26n-640-156-Best.pt` + `tile 320` 更稳
- 类别仍是 22 类；与 backend 默认 14 类权重的类名差异见上一节
- 完整流程、现场数据接入与光照实测见 `pcb_yolo/PIPELINE.md` 第 13 节


### A/B 两组数据（2026-12-01，两套独立模型）

两批数据分布差别大，分别训练，**不能混用**（类别表、几何先验、tile 都不同）。

| 文件 | 大小 | SHA256 前 12 位 | 用途 |
|---|---|---|---|
| `checkpoint/PcbA-Yolo26n-640-174-Best.pt` | 5,477,246 B | `AA1AAD1D0613` | **A 组检测**（14 张高清整板照，元件 150~290px） |
| `checkpoint/PcbA-Yolo26n-640-174-Last.pt` | 5,477,246 B | `BBD99246E8DB` | A 组续训快照 |
| `checkpoint/PcbA-Cls-224-80-Best.pt` | 3,224,187 B | `4C7B8BA3ED69` | A 组元件分类（165 张裁剪图） |
| `checkpoint/PcbB-Yolo26n-960-163-Best.pt` | 5,558,654 B | `183BEFB7A597` | **B 组检测（当前默认）**：imgsz 960 训练，小元件召回更好 |
| `checkpoint/PcbB-Yolo26n-960-163-Last.pt` | 5,558,654 B | `4A2B1B6CAE05` | B 组续训快照 |
| `checkpoint/PcbB-Yolo26n-640-200-Best.pt` | 5,497,790 B | `093C6B5449E5` | B 组检测（旧版 imgsz 640，已被 960 取代，备查） |
| `checkpoint/PcbB-Yolo26n-640-200-Last.pt` | 5,497,790 B | `66859874C31D` | B 组续训快照 |
| `checkpoint/PcbB-Cls-224-80-Best.pt` | 3,242,235 B | `839FA71DBC26` | B 组元件分类（1512 张裁剪图） |

- 训练：`yolo26n` / `yolo26n-cls` 起步，`imgsz 640`（分类 224）、`batch 4`（分类 32）
- A：检测 174 轮（best@135），mAP50 0.979 / mAP50-95 0.766；分类 80 轮（best@56），top-1 0.963
- B（当前）：检测 **imgsz 960**、163 轮（best@124），mAP50 0.702 / mAP50-95 **0.528**；分类 80 轮（best@45），top-1 0.948
- B（旧版 imgsz 640）：200 轮（best@172），mAP50 0.704 / mAP50-95 0.511 —— 已被 960 版取代
- 端到端（`tile 0` + L3 规则）：A 召回 1.000 / 类别 0.963 / 误报 0；
  B 召回 0.938 / 类别 0.872 / 误报 1.4 每板（imgsz 960 + conf 0.14）
- **推理必须 `tile: 0`（整图）**：训练是整图缩放，切片会让元件比训练时大 3~6 倍，A 组召回会从
  1.000 掉到 0.111
- 配置：`pcb_yolo/configs/pcb_a.yaml`、`configs/pcb_b.yaml`；几何先验分别用
  `rules_a.json`、`rules_b.json`（先验是从标注统计的，套错会大面积误杀）
- 详细对照与复训命令见 `pcb_yolo/PIPELINE.md` 第 14 节
- 类别仍为 22 类体系；与 backend 默认 14 类权重的类名差异见上两节
