# 参数取证与复现

目的：别人那边跑出"完美结果"，要弄清他到底用了什么组合（权重 / tile / imgsz / conf / 后处理），
以便在本机复现。**不需要问人**——参数要么在仓库代码里，要么可以从他给的结果 JSON 反查。

> **2026-12-02 更新**：旧 14 类权重 `YoloV8n-1024-200`、`PcbYolo26n-640-156`、
> `PcbYolo26n-640-189-Field`、`PcbClsYolo26n-224-60` 已从仓库删除。
> 本文的历史对比数据保留备查，但当前实际运行的只有 A/B 两组：
> A 组 `pcb_a.yaml`（外接摄像头）、B 组 `pcb_b.yaml`（正常环境，默认）。

---

## 1. 先搞清楚：可能是哪三条链路

同一张矫正图，三种跑法参数完全不同，结果自然不同：

| 链路 | 权重 | 输入尺寸 | 后处理 | 在哪定义 |
|---|---|---|---|---|
| **A. 旧 backend 单模型**（已删除） | `YoloV8n-1024-200-Best.pt`（14 类） | `imgsz=1920` | 同类 IoU 0.6 / 跨类 0.9 去重 | `backend/config/settings.py`、`backend/services/box_overlap.py` |
| **B. backend 两级流水线**（当前默认） | `pcb_a.yaml` / `pcb_b.yaml`（22 类） | 由 yaml 的 `tile`/`imgsz` 决定 | 几何规则 + 跨类去重 | `models/pcb_yolo/configs/` |
| **C. 离线脚本**（`pcb_api.py` / `eval_two_stage.py`） | `--model` / `--det` 指定 | `tile` + `imgsz` | 同 B | 命令行参数 |

**B 和 C 用的是同一个 `pcb_api.PCBInspector`，所以参数可以逐项对齐；A 完全不是一套东西。**

---

## 2. 代码里能确定的默认值（带出处）

| 参数 | 值 | 出处 |
|---|---|---|
| 默认引擎 | `pcb_yolo`（两级流水线） | `settings.py`，可用 `PCB_DETECTOR_ENGINE` 回退旧 `yolo` 分支 |
| 默认配置 | `pcb_b.yaml`（B 组） | `settings.py` 的 `detector_pipeline_config_path` |
| A 组配置 | `pcb_a.yaml`（外接摄像头） | `PCB_DETECTOR_PIPELINE_CONFIG_A` |
| 路由器 | `pcb_inspect.yaml` 等价于 `pcb_b.yaml` | `models/pcb_yolo/configs/` |
| 旧 `yolo` 分支 `imgsz` / `conf` | **1920** / **0.15** | `settings.py`、`backend/vision/detector.py` |
| 去重：同类 | IoU ≥ **0.6** 只留最高分 | `backend/services/box_overlap.py:19` |
| 去重：跨类 | IoU ≥ **0.9**（几乎只删完全重合） | `box_overlap.py:21` |
| 重跑匹配 | IoU ≥ 0.5 视为同一元件 | `box_overlap.py:17` |

关键背景（`settings.py:97-101` 的注释）：矫正图实测 **2707×1103**，
`imgsz` 太小小元件会被压没；0.25 → 0.15 的出框数是「红板 6→15、绿板 94→120、蓝板 26→45」。

> 也就是说：**如果他是在 backend 里点的自动标注，`imgsz=1920`、`conf=0.15` 才是他的组合**，
> 拿 640/tile 320/conf 0.30 去比，本来就不可能一致。

### 2.1 他的 tile 不是固定值，是自适应的（2026-11-30 已进仓库）

`17a5548 fix(backend): 模型切片尺寸按输入短边自适应` 之后，backend 会**覆盖**配置里的 `tile`：

```python
# backend/vision/pcb_pipeline_detector.py
TILE_SMALL_IMAGE_MAX_SHORT_SIDE = 1200
TILE_SMALL_IMAGE = 640      # 短边 ≤ 1200 用 640
TILE_LARGE_IMAGE = 320      # 短边 > 1200 用 320
```

提交里记录的实测（同一权重、不同输入尺寸）：

| 输入 | tile 640 | tile 320 |
|---|---|---|
| 矫正图 1116 短边 | **命中 42/54、误报 3** | 37/54、误报 13 |
| 2636×1651 | 只出 22 框 | **57 框** |
| 4096×3072 | 27 框 | **66 框** |

结论：**"完美结果"里的 tile 是自动算出来的**，不是他手填的。
本仓库的 `pcb_api.py` 已同步这套规则：配置里写 `tile: -1` 即按短边自适应（`resolve_tile()`）。

> 注意：≤800px 的小图按这条规则会得到 640（等于不切片），而旧 640px 板图实测 320 更好。
> 所以 `configs/pcb_inspect.yaml` 默认仍写死 640；只有输入尺寸跨 1200 时才建议用 `-1`。

⚠️ 能力自检接口（`backend/services/capabilities_service.py:149-157`）只返回
`weights / engine / config / device`，**不返回 imgsz 和 conf**，别指望从界面看出来。

---

## 3. 两条自查命令（在那台跑出好结果的机器上执行）

### 3.1 A 链路（backend 单模型）

```powershell
cd D:\pcb\PCB-Standardization-Evaluation
.\start.ps1 -WhatIf 2>$null   # 或直接看环境变量
$env:PCB_DETECTOR_ENGINE; $env:PCB_DETECTOR_WEIGHTS; $env:PCB_DETECTOR_IMGSZ; $env:PCB_DETECTOR_CONF
# 空值 = 用代码默认（imgsz 1920 / conf 0.15 / 14 类权重）
```

### 3.2 B/C 链路（两级流水线）

```powershell
cd models\pcb_yolo
python -c "import json; from pcb_api import load_inspector; i=load_inspector('configs/pcb_inspect.yaml'); print(json.dumps(i.cfg.__dict__, ensure_ascii=False, indent=2))"
python -c "import torch; ck=torch.load(r'../checkpoint/PcbB-Yolo26n-960-163-Best.pt', map_location='cpu', weights_only=False); print('epoch',ck.get('epoch'),'date',ck.get('date'),'nc',len(ck.get('train_args',{}).get('names',{}) or {}))"
```

第二条同时给出**权重指纹**（epoch / 训练日期 / 类别数），比文件名可靠——
同名 `best.pt` 可能是不同批次训出来的。

---

## 4. 拿到他的结果 JSON，用 `identify_run.py` 反查

```powershell
cd models\pcb_yolo
python identify_run.py --image D:\e1_rectified.jpg --ref D:\his_result.json `
  --weights ..\checkpoint\PcbA-Yolo26n-640-174-Best.pt ..\checkpoint\PcbB-Yolo26n-960-163-Best.pt `
  --tile 0 320 640 --imgsz 640 960 1920 --conf 0.10 0.14 0.30 --cross-iou 0.10 0.20
```

它把每个参数组合都真跑一遍，和他给的框做贪心 IoU(0.5) 匹配，按「命中率 − 多报率」排序：

```
    匹配分     命中率     多报率     类别一致  权重                                 tile  imgsz  conf  cross    框数
  1.000   1.000   0.000    1.000  pcb26n_b4/best.pt                   640    640   0.3    0.1    47
  0.704   0.809   0.208    1.000  pcb_field/best.pt                   640    640   0.3    0.1    48
```

**命中率 100% 的那一行就是他用的组合**（上表是本机自测：用已知参数造参考 JSON 再反查，能精确复现）。

### 支持的参考 JSON 格式

```jsonc
// 1) 本项目 pcb_api 输出
{"objects":[{"bbox":[x1,y1,x2,y2],"label":"贴片电阻","score":0.93}]}

// 2) LabelMe
{"shapes":[{"label":"贴片电阻","points":[[x1,y1],[x2,y2]]}],"imageWidth":2707,"imageHeight":1103}

// 3) 通用列表（class/conf/x1y1x2y2 等常见写法都认）
[{"class":"贴片电阻","conf":0.93,"x1":..,"y1":..,"x2":..,"y2":..}]
```

### 怎么判断"反查失败"

- 所有组合命中率都 < 0.8 → 他用的权重不在候选里（找他要 `.pt` 的 SHA256，或把仓库里所有
  `checkpoint/*.pt` 都塞进 `--weights`）
- 命中率高但**类别一致率**低 → 他做了类别映射/过滤（比如只保留某几类），或用了 14 类那一版权重
- 框数差很多但位置对 → 差异在 `conf` 或后处理去重阈值，扩大 `--conf` 与 `--cross-iou` 的候选范围

---

## 5. 复现时最容易忽略的三件事

1. **输入图必须同一张**（同一份矫正图，尺寸一致）。他的 2707×1103、你的 2211×1573，
   指标不可比。
2. **`imgsz` 优先对齐**：backend 默认 1920，我们离线默认 640 —— 这是最大的单项差异。
3. **去重阈值不同**：backend 跨类 IoU 0.9（几乎不删），我们的 L3 `cross_iou` 默认 0.10（删得狠）。
   同样一张图，我们框数会明显更少。

---

## 6. 结论（当前已知）

| 问题 | 答案 |
|---|---|
| 他用的权重 | 当前默认 B 组 `PcbB-Yolo26n-960-163`；外接摄像头走 A 组 `PcbA-Yolo26n-640-174` |
| tile | A/B 两组都固定 `tile: 0`（整图推理） |
| conf | 当前默认 `conf_candidate 0.14` / `conf_class 0.30` |
| imgsz | B 组 **960**，A 组 **640** |
| 他跑 e1 的输出 JSON | 拿到后按第 4 节反查即可精确定位；格式不限，三种都认 |

要精确到"哪一个权重文件"，只有两条路：拿到他的 JSON 反查（第 4 节），或者拿到他的
`.pt` 做 SHA256 比对（第 3.2 节的指纹命令）。
