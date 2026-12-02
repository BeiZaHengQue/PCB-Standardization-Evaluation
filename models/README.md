# 检测模型

## 文件怎么放

权重统一放在 `models/checkpoint/`，一个模型一个文件：

```text
models/
├── README.md                              # 本文件
├── pcb_yolo/                              # 两级流程代码（检测 + 分类 + 几何规则）
└── checkpoint/
    ├── PcbA-Yolo26n-640-174-Best.pt       # A 组检测（外接摄像头）
    ├── PcbA-Yolo26n-640-174-Last.pt       # A 组续训快照
    ├── PcbA-Cls-224-80-Best.pt            # A 组分类
    ├── PcbB-Yolo26n-960-163-Best.pt       # B 组检测（正常环境，当前默认）
    ├── PcbB-Yolo26n-960-163-Last.pt       # B 组续训快照
    └── PcbB-Cls-224-80-Best.pt            # B 组分类
```

五条规则：

1. **只放权重**。数据集、训练脚本、实验输出、临时文件都不要放进来。
2. **文件名写清楚**：`<模型>-<规格>-<训练轮次>.pt`，一眼能看出是什么、训了多少轮。
3. **必须走 Git LFS**。根目录 `.gitattributes` 已按后缀配好
   （`.pt`/`.pth`/`.onnx`/`.engine`/`.ckpt`/`.safetensors`/`.h5`/`.tflite`/`.pb`），
   直接 `git add` 就行；不要用 `git add -f` 绕开，也不要把权重复制到别的目录。
4. **换了权重就更新下面的表格**：文件、大小、SHA256、来源、用途。
5. **一个权重只留一份**。仓库里的路径就是运行时加载的路径，不再额外拷一份。

完整流程代码放 `models/pcb_yolo/`（该目录自带 README 与 PIPELINE.md）。
两级流程（检测候选 + 裁剪分类 + 几何规则）无法只靠一个 `.pt` 表达，
代码、类别表、阈值、几何先验集中在该子目录；**权重仍只放 `checkpoint/`**。

克隆后如果权重只有几十字节，是没拉 LFS：

```powershell
git lfs install
git lfs pull
```

后端会跳过这种指针文件（`backend/vision/detector.py`），能力自检显示
`weights_missing`，不会误报可用。

## 当前权重

2026-12-02 起只保留 A/B/X 三组，旧的 14 类权重、PcbYolo26n-156 / 189-Field、
PcbClsYolo26n、PcbB-640-200 已全部删除（需要时从 Git 历史恢复）。

| 文件 | 大小 | SHA256 前 12 位 | 用途 |
|---|---|---|---|
| `checkpoint/PcbA-Yolo26n-640-174-Best.pt` | 5,477,246 B | `AA1AAD1D0613` | **A 组检测**（外接摄像头，14 张高清整板照，元件 150~290px） |
| `checkpoint/PcbA-Yolo26n-640-174-Last.pt` | 5,477,246 B | `BBD99246E8DB` | A 组续训快照 |
| `checkpoint/PcbA-Cls-224-80-Best.pt` | 3,224,187 B | `4C7B8BA3ED69` | A 组元件分类（165 张裁剪图） |
| `checkpoint/PcbB-Yolo26n-960-163-Best.pt` | 5,558,654 B | `183BEFB7A597` | **B 组检测（当前默认）**：正常环境，imgsz 960 |
| `checkpoint/PcbB-Yolo26n-960-163-Last.pt` | 5,558,654 B | `4A2B1B6CAE05` | B 组续训快照 |
| `checkpoint/PcbB-Cls-224-80-Best.pt` | 3,242,235 B | `839FA71DBC26` | B 组元件分类（1512 张裁剪图） |
| `checkpoint/PcbX-Yolo26n-640-191-Best.pt` | 5,473,022 B | `7119C8880D0F` | **X 组检测**（14 类，24 张 740~770px 图，imgsz 640） |
| `checkpoint/PcbX-Yolo26n-640-191-Last.pt` | 5,473,022 B | `ABEE20F63347` | X 组续训快照 |
| `checkpoint/PcbX-Cls-224-80-Best.pt` | 3,221,563 B | `ABB0E074A133` | X 组元件分类（227 张裁剪图） |

- 训练：`yolo26n` / `yolo26n-cls` 起步，检测 `imgsz 640`（B 组 960）、分类 224
- A：检测 174 轮（best@135），mAP50 0.979 / mAP50-95 0.766；分类 80 轮（best@56），top-1 0.963
- B：检测 **imgsz 960**、163 轮（best@124），mAP50 0.702 / mAP50-95 0.528；
  分类 80 轮（best@45），top-1 0.948
- 端到端（`tile 0` + L3 规则）：A 召回 1.000 / 类别 0.963 / 误报 0；
  B 召回 0.938 / 类别 0.872 / 误报 1.4 每板（imgsz 960 + conf 0.14）
- X：检测 191 轮（best@151），mAP50 0.845 / mAP50-95 0.559；分类 80 轮，裁剪 top-1 1.000
- X 端到端（随机切分，5 张 val / 75 框）：召回 1.000 / 类别 1.000 / 误报 0 ——
  ⚠️ 该 val 与训练集同板连拍（`a1~a5` vs `a6`），**虚高**；
  按整块板留出重训（train a/b/c，val d）后真实水平 **召回 0.788 / 类别 0.682 / 误报 7（66 框）**
- **推理必须 `tile: 0`（整图）**：训练是整图缩放，切片会让元件比训练时大 3~6 倍
- 配置：`pcb_yolo/configs/pcb_a.yaml`、`configs/pcb_b.yaml`；几何先验分别用
  `rules_a.json`、`rules_b.json`；X 组用 `configs/pcb_x.yaml` + `rules_x.json`（先验是从标注统计的，套错会大面积误杀）
- 详细对照与复训命令见 `pcb_yolo/PIPELINE.md` 第 14 节

## 场景与路由

- **A 路由（电脑摄像头 / 小板）**：默认用 X 组（`configs/pcb_x.yaml`，14 类）。
  PcbA 是上一代摄像头权重，保留在 checkpoint 但不再默认加载。
- **B 组**：正常环境（本地选图、扫码上传），也是后端默认模型。
- 后端自动标注按图片来源选模型：图片记录带 `origin`（`camera` / `qr` / `upload`），
  矫正图通过 `source_origin` 继承；`camera` 走 A 路由（X 组），其余走 B。
  A 路由不可用时自动回退 B。
- 历史图片没有来源标记，一律按 `upload` 走 B。
- 关掉路由：环境变量 `PCB_DETECTOR_ROUTE_BY_ORIGIN=0`，所有来源都用 B。

## 类别

A/B 两组是 22 类体系，权威类别表在 `pcb_yolo/dataset_b/data.yaml`；**X 组是另一套 14 类**（表在 `dataset_x/data.yaml`），与 A/B 类别不通用；
后端方向/极性类别表同时收录两套写法。旧 14 类模型的类名已不再使用。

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
| `PCB_DETECTOR_ENGINE` | `pcb_yolo` | 检测引擎；旧的 `yolo` 分支仅保留代码兼容，已无专属权重 |
| `PCB_DETECTOR_PIPELINE_CONFIG` | `pcb_yolo/configs/pcb_b.yaml` | B 组推理配置 |
| `PCB_DETECTOR_PIPELINE_CONFIG_A` | `pcb_yolo/configs/pcb_x.yaml` | A 路由（摄像头/小板）推理配置，默认 X 组 |
| `PCB_DETECTOR_ROUTE_BY_ORIGIN` | `true` | 自动标注是否按图片来源路由 A/B |
| `PCB_DETECTOR_IMGSZ` / `PCB_DETECTOR_CONF` | `1920` / `0.15` | 仅旧 yolo 分支使用 |

## 已知限制

- 两组模型都只训练了 22 个元件类别，没有位号；候选框仍需人工增删。
- 少样本类（三极管、接口、电容、二极管）检测召回仍偏低，瓶颈是标注量。
- `region_category_pass_scores` 已按 2026-11-30 的实测重新标定；新板型仍需补样本重标。
