# pcb_yolo —— PCB 元件检测/识别流程

从 LabelMe 标注到「切片候选检测 + 裁图分类 + 几何规则」三级流水线，
输出每个元件的类别与位置。**完整说明见 [PIPELINE.md](PIPELINE.md)**，本文只讲怎么用。

- 代码在本目录；**权重在 `models/checkpoint/`**（Git LFS），一个权重只留一份。
- 依赖：`ultralytics`、`torch`、`pillow`、`numpy`、`pyyaml`（不加进 `backend/requirements.txt`，
  按机器装 CPU/GPU 版本，见 `models/README.md`「运行依赖」）。

## 跑一张图

```powershell
cd models\pcb_yolo
python pcb_api.py --image "D:\datasets\pcb_rectified\IMG20261124194804.jpg"
python pcb_api.py --image "D:\board.jpg" --overlay out\boxed.png --json out\result.json
```

批量：

```powershell
python pcb_api.py --images "D:\boards" --overlay-dir out\png --json-dir out\json
```

## 在代码里调用

```python
from pcb_api import load_inspector

insp = load_inspector("configs/pcb_inspect.yaml")
dets = insp.inspect("board.jpg")          # list[Detection]
payload = insp.to_json(dets, image="board.jpg")
```

## 换数据重训

```powershell
# 标注（jpg+json）放进同一个目录后，一条命令跑完：转换 → 裁剪 → 先验 → 训练 → 评估
python pipeline.py all --src D:\datasets\pcb_rectified --epochs 250 --cls-epochs 60 --seq-scan
```

训练产物在 `runs/`（不入库）。训完把 `best.pt` 按 `models/README.md` 的命名规则
放进 `models/checkpoint/`，再改 `configs/pcb_inspect.yaml` 的两个权重路径。

## 指标（2 张未见板 / 88 个真值框）

| 召回 | 类别正确 | 误报 | 端到端「检出且类别对」 |
|---|---|---|---|
| 0.955 | 0.909 | 5（≈2.5/板） | 0.909 |

## 重要：与 backend 默认模型的类别不同

backend 默认权重 `checkpoint/YoloV8n-1024-200-Best.pt` 是 **14 类**（`色环电阻`/`LED灯`/
`电容`/`芯片`/`蜂鸣器`/`开关`/`引脚`/`三极管`/`贴片电阻`/`发光二极管`/`电源接口`/
`数码屏幕`/`接口`/`二极管`），本流程是 **22 类**（`贴片电阻`/`贴片发光二极管`/
`贴片二级管`/`色环电阻`/`排针`/`按钮开关`/`拨动开关`/`LED灯`/`芯片`/…）。

两套类名**不能直接互换**：`排针`≈`引脚`、`按钮开关`+`拨动开关`≈`开关`、
`电源`≈`电源接口`、`数码显示屏`≈`数码屏幕`、`贴片发光二极管`≈`发光二极管`，
其余也有差异。要替换 backend 默认权重前，先确认标注语义与库表映射。
