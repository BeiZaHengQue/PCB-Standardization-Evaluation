# pcb_yolo —— PCB 元件检测/识别流程

从 LabelMe 标注到「切片候选检测 + 裁图分类 + 几何规则」三级流水线，
输出每个元件的类别与位置。

| 文档 | 内容 |
|---|---|
| **[WORKFLOW.md](WORKFLOW.md)** | **操作手册**：拍图 → 标注 → 体检 → 建数据集 → 训练 → 评估 → 部署 → 迭代，每步命令与验收标准 |
| [PIPELINE.md](PIPELINE.md) | 架构设计、实测对比、参数取舍的理由、已知短板 |
| [PARAM_FORENSICS.md](PARAM_FORENSICS.md) | 参数取证：还原别人跑的权重 / tile / imgsz / conf，附 `identify_run.py` 反查工具 |
| [FEEDBACK_20261201.md](FEEDBACK_20261201.md) | 问题反馈处理：GS/EO 开关、MOS 引脚三条问题的原因与改动 |

- 代码在本目录；**权重在 `models/checkpoint/`**（Git LFS），一个权重只留一份。
- 依赖：`ultralytics`、`torch`、`pillow`、`numpy`、`pyyaml`（不加进 `backend/requirements.txt`，
  按机器装 CPU/GPU 版本，见 `models/README.md`「运行依赖」）。

## 30 秒跑通

```powershell
cd models\pcb_yolo
python pcb_api.py --image "D:\board.jpg" --overlay out.png --json out.json
```

批量：

```powershell
python pcb_api.py --images "D:\boards" --overlay-dir out\png --json-dir out\json
```

代码里调用：

```python
from pcb_api import load_inspector

insp = load_inspector("configs/pcb_inspect.yaml")
dets = insp.inspect("board.jpg")          # list[Detection]
payload = insp.to_json(dets, image="board.jpg")
```

## 指标

| 数据 | 召回 | 类别正确 | 误报 |
|---|---|---|---|
| **A 组**（3 张 val / 27 框，tile 0，PcbA） | **1.000** | **0.963** | **0** |
| **B 组**（7 张 val / 290 框，tile 0，imgsz 960，PcbB） | 0.938 | 0.872 | 1.4/板 |
| **X 组**（5 张 val / 75 框，tile 0，PcbX） | 1.000 | 1.000 | 0 |
| X 组（整块板留出重测，66 框） | 0.788 | 0.682 | 7 |

> 2026-12-02 起只保留 A/B 两组。旧的 Field / 640-156 权重已删除，
> 历史数字见 PIPELINE.md 第 13 节。

⚠️ **`tile` 必须跟输入分辨率匹配**：现场照片（短边 1000~2200px）用 640；
640px 小图用 320。配错会掉 20+ 个点召回，详见 WORKFLOW.md 第 7.2 节。

## 换数据重训

```powershell
# 现场数据已标好、体检通过后
python build_field_dataset.py --new D:\datasets\field --out dataset_field --val-new 4
python train.py --data dataset_field/data.yaml --model yolo26n.pt --epochs 250 --batch 4 --imgsz 640 --multi-scale 0.5 --seq-scan --name pcb_field
python eval_two_stage.py --dataset dataset_field --det runs/pcb_field/weights/best.pt --tile 640 --rules --cross-iou 0.10
```

训练产物在 `runs/`（不入库）。训完按 `models/README.md` 的命名规则把 `best.pt`
放进 `models/checkpoint/`，再改 `configs/pcb_inspect.yaml` 的权重路径。

## 与 backend 默认模型的关系（2026-12-02 起）

backend 默认引擎已切到本目录的两级流程，默认权重是 **B 组**
（`checkpoint/PcbB-Yolo26n-960-163-Best.pt`，22 类），与这里完全一致。
旧的 14 类 `YoloV8n-1024-200-Best.pt` 已删除，不再存在两套类名并存的问题。

A 组（外接摄像头）在 `configs/pcb_a.yaml`，由 backend 按图片来源路由。
