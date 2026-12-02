# 操作手册：从拍图到部署

本文是**可执行流程**（每一步的命令、输入、输出、验收标准）。
原理、实测数据和取舍理由见 [PIPELINE.md](PIPELINE.md)。

```text
拍图 → 标注 → 体检 → 建数据集 → 训练(L1+L2) → 评估 → 部署 → 错误分析 ─┐
  ↑                                                                  │
  └──────────────────── 补标 / 补拍 ←────────────────────────────────┘
```

所有命令都在本目录（`models/pcb_yolo`）下执行：

```powershell
cd models\pcb_yolo
```

---

## 0. 环境

```powershell
python -c "import ultralytics, torch; print(ultralytics.__version__, torch.__version__, torch.cuda.is_available())"
```

需要 `ultralytics` / `torch` / `pillow` / `numpy` / `pyyaml`。
GPU 版 torch 安装见 `models/README.md`「运行依赖」。

**DSH 沙箱或没有命名管道权限的环境**：训练和评估要加 `--seq-scan`（或 `--workers 0`），
否则报 `PermissionError [WinError 5]`。

---

## 1. 拍图（最容易被忽视的一步）

| 项 | 要求 | 原因 |
|---|---|---|
| 分辨率 | 长边 ≥ 1200px，元件在画面里 ≥ 25px | 0603 电阻在 640 图里只有 20px，再小就无解 |
| 光照 | 能用 1/60s、ISO ≤ 400 拍清楚即可；不够亮就补环形灯 | 实测：亮度/色温/反光都能扛，**暗光高 ISO 噪声是致命的**（0.955 → 0.07） |
| 对焦 | 整板清晰，别拍虚 | 失焦 r=1.2 时召回 0.955 → 0.76 |
| 压缩 | 原图直传，不要经过微信/二次转存 | JPEG q45 就掉 20 个点 |
| 角度 | 尽量正对，板面占画面 60%~90% | 透视变形会让 L3 的尺寸先验失效 |
| 一致性 | 同一个部署场景就用同一个拍法 | 训练/推理分布越接近，指标越可信 |

> 一个场景拍 **3~5 张不同板**，比同一块板拍 20 张有用得多。

---

## 2. 标注

```powershell
labelme D:\datasets\field
```

### 2.1 类别名必须用现成的 22 类

```
贴片电阻 贴片发光二极管 贴片二级管 色环电阻 排针 按钮开关 拨动开关 LED灯
芯片 接口 AMS1117 电解电容 三极管 电容 瓷片电容 蜂鸣器 数码显示屏 场效应管
电源 光敏电阻 二极管 电位器
```

⚠️ `贴片二级管` 是历史错别字，**照抄**；写"贴片二极管"会变成另一个类。
新类别不要随手加——22 类里 13 类实例 <30，再加只会更糟。

### 2.2 先预标注，再人工改（省一半时间）

```powershell
python prelabel.py --src "D:\datasets\field" --out "D:\datasets\field" --conf 0.15
```

- 生成 LabelMe json，框由模型给，`description` 是置信度（`pred 0.63`）
- `flags.low_conf=true` 的框优先检查
- **已有 json 默认跳过**（不会覆盖你改过的），要覆盖加 `--overwrite`

预标注能给的：**框位置**（基本准）。不能给的：**类别**（对没见过的板会乱猜）。

### 2.3 三条硬要求

1. **框要包住元件本体**，别把丝印、焊盘、旁边元件圈进来
2. **不能漏**：漏一个就是一条"这是背景"的错误信号，直接压召回
3. 密集板逐块看一遍，别只看中间

---

## 3. 标注体检（不过就别往下走）

```powershell
python check_new_labels.py --src "D:\datasets\field"
```

验收标准：

| 检查项 | 必须 |
|---|---|
| 缺图 / 缺 json | 0 |
| `❌ 不在 data.yaml 里的类别` | **必须为空**（否则整类被丢弃） |
| 每类实例数 | 新增部分每类 ≥ 30；<10 的类建议合并 |

出现新类名的两个处理办法：

- **改名**（推荐）：在 labelme 里改成现成的类
- **别名映射**：改 `build_field_dataset.py` 顶部的 `ALIAS`，例如
  `{"贴片电解电容": "电解电容", "贴片电容": "电容"}`
- **确实要新增类**：先补到 100+ 实例再改 `data.yaml`，否则只会拉低指标

---

## 4. 建数据集

### 4.1 全量重建（改了原数据集时）

```powershell
python pipeline.py refresh --src "D:\datasets\pcb_rectified"
```

做三件事：LabelMe → YOLO（自动体检 `dataset/audit_report.txt`）→ 重建裁剪图 → 重算几何先验。

### 4.2 现场数据增量并入（推荐）

```powershell
python build_field_dataset.py --new "D:\datasets\field" --out dataset_field --val-new 4
```

- 旧 `dataset/` 的 train/val **原样保留**（回归对比不能动）
- 新图按 `--val-new` 随机留几张进 val，其余进 train
- 输出 `dataset_field/`，`data.yaml` 里类别仍按 `dataset/data.yaml`
- 会打印：`train 31 张/1639 框，val 6 张/257 框`，以及被剔除的标签数

切分原则：**同一块板的连拍不能跨 train/val**，否则指标虚高。

---

## 5. 训练

### 5.1 L1 检测

```powershell
python train.py --data dataset_field/data.yaml --model yolo26n.pt `
  --epochs 250 --batch 4 --imgsz 640 --multi-scale 0.5 --patience 40 `
  --seq-scan --name pcb_field
```

| 参数 | 取值 | 说明 |
|---|---|---|
| `--batch` | **4**（数据少时） | 15 张图 + batch16 = 每 epoch 只 1 步，mAP 0.28 vs 0.85 的教训 |
| `--epochs` | 250 + `patience 40` | 实际 150~190 就会早停 |
| `--imgsz` | 640 | 现场图 1000+ 时训练尺度偏小，可试 960 |
| `--multi-scale` | 0.5 | 混尺度数据时开，让模型见过大小不一的元件 |
| `--seq-scan` | 沙箱必需 | 进程池降级为串行 |

### 5.2 L2 分类

```powershell
python make_crops.py --dataset "D:\datasets\field" --out crops22   # 追加现场裁剪图
python train_cls.py --data crops22 --model yolo26n-cls.pt --epochs 80 --imgsz 224 --seq-scan
```

裁剪图是**累加**的：整板图 + 微距图都往里加。
微距图**只喂分类器**（分类输入固定 224，尺度被归一化），不要喂检测器。

### 5.3 中断续训

```powershell
python train.py --resume runs/pcb_field/weights/last.pt --seq-scan
```

---

## 6. 评估

```powershell
python eval_two_stage.py --dataset dataset_field --det runs/pcb_field/weights/best.pt `
  --tile 640 --conf1 0.10 --conf2 0.30 --rules --cross-iou 0.10
```

输出四项：

| 指标 | 含义 | 目标 |
|---|---|---|
| ① 检测器自带类别 | 不拆层的基线 | 仅对照 |
| ② L2 分类器 top-1 | 分类能力 | ≥ 0.90 |
| ③ 召回 | 检出比例（不看类别） | ≥ 0.90 |
| ③ 误报 | 多出来的框 | ≤ 2 / 板 |

`--dump-fp` 可以看误报来源（部分重叠 = 重复框，无重叠 = 凭空误检）。

**验收前必做**：`--tile` 要按输入分辨率选（见第 7 节），用错切片会让指标虚低 20 个点。

---

## 7. 部署

### 7.1 改配置

`configs/pcb_b.yaml`（或等价的 `pcb_inspect.yaml`，2026-12-02 起已指向 B 组）：

```yaml
det_weights: ../checkpoint/PcbB-Yolo26n-960-163-Best.pt
cls_weights: ../checkpoint/PcbB-Cls-224-80-Best.pt
tile: 0            # B 组整图推理；切片会掉召回
imgsz: 960         # 与训练一致
conf_class: 0.30   # 漏检多就降到 0.15，误报多就升到 0.45
```

> 旧的 `PcbYolo26n-640-189-Field` / `PcbClsYolo26n-224-60` 已删除，
> 下文的 tile 选择表只适用于旧切片流程，A/B 两组都固定 `tile: 0`。

### 7.2 tile 选择表（最容易出错的一项）

| 输入图短边 | tile |
|---|---|
| ≤ 800 px | 320 |
| 800~1600 px | 480 |
| **≥ 1600 px / 手机照片** | **640** |

写 `tile: -1` 则按短边自适应（≤1200→640，>1200→320），与 backend 行为一致；
输入尺寸跨度大（同一批既有 1116 又有 4K）时才用它。

实测同一批现场图：`tile 320` 召回 0.510，`tile 640` 召回 0.735。

### 7.3 调用

```powershell
python pcb_api.py --images D:\boards --overlay-dir out\png --json-dir out\json
python pcb_api.py --image D:\board.jpg --tile 640 --conf 0.15 --overlay out.png --json out.json
```

```python
from pcb_api import load_inspector
insp = load_inspector("configs/pcb_inspect.yaml")
dets = insp.inspect("board.jpg")            # list[Detection]
payload = insp.to_json(dets, image="board.jpg")
```

推理耗时参考：手机照片 ~1000px、tile 640、约 100 个元件 → 60~100 ms/张（RTX 4050）。

---

## 8. 错误分析（决定下一轮标什么）

评估完**先看图再改代码**：

```powershell
python predict_show.py --model runs/pcb_field/weights/best.pt --images D:\boards\bad1.jpg
```

| 现象 | 先查什么 | 处理 |
|---|---|---|
| 整块板漏检多 | 是不是新板型 / 图太小 / 太暗 | 补同款板 3~5 张；提分辨率；补光 |
| 框对但类别老错 | L2 该类的裁剪样本够不够 | 补该类标注，或合并近义类 |
| 误报一大堆 | `--dump-fp` 看是重复框还是凭空框 | 重复框调 `cross_iou`/`tile`；凭空框补背景样本 |
| 只有某几张特别差 | 那几张是不是特殊角度/光照 | 单独补拍，或从验收集中排除 |

**一轮迭代的合理量**：补 5~10 张、每类 30+ 实例，指标通常涨 5~10 个点；一次扔 200 张不标全，涨不动。

---

## 9. 常见问题

| 报错 / 现象 | 原因 | 处理 |
|---|---|---|
| `PermissionError [WinError 5]` | 无命名管道权限 | 加 `--seq-scan`、`--workers 0`；或改用普通 PowerShell |
| 训练卡在 `Downloading ... Arial.Unicode.ttf` | 缺中文绘图字体 | 把任意中文 ttf 放到 `.ultralytics/Ultralytics/Arial.Unicode.ttf` |
| 某个类从来不出现 | 该类名不在 `data.yaml` | `check_new_labels.py` 查，改名或加 `ALIAS` |
| 训练 loss 正常但 mAP 极低 | batch 太大（每 epoch 步数太少） | `--batch 4` |
| 推理框歪、错位 | 标注时改过图片尺寸 | 重新标注，别在标注后缩放原图 |
| 同图两次结果不一致 | 混了 `cross_iou`/`tile` 参数 | 固定配置，别在评估时随手改 |

---

## 10. 一页速查

```powershell
# 预标注 → 人工改 → 体检
python prelabel.py --src D:\datasets\field --out D:\datasets\field --conf 0.15
labelme D:\datasets\field
python check_new_labels.py --src D:\datasets\field

# 建数据集
python build_field_dataset.py --new D:\datasets\field --out dataset_field --val-new 4

# 训练
python make_crops.py --dataset D:\datasets\field --out crops22
python train.py --data dataset_field/data.yaml --model yolo26n.pt --epochs 250 --batch 4 --imgsz 640 --multi-scale 0.5 --seq-scan --name pcb_field
python train_cls.py --data crops22 --model yolo26n-cls.pt --epochs 80 --seq-scan --name pcb_cls

# 评估
python eval_two_stage.py --dataset dataset_field --det runs/pcb_field/weights/best.pt --tile 640 --rules --cross-iou 0.10

# 推理
python pcb_api.py --images D:\boards --overlay-dir out\png --json-dir out\json

# 上线：把 best.pt 按规范改名放进 models/checkpoint/，改 config，更新 models/README.md
```

### 交付前检查单

- [ ] `check_new_labels.py` 无未知类别
- [ ] val 里至少 4 张**没参与训练**的板，且与部署场景同分布
- [ ] `--tile` 与输入分辨率匹配（见 7.2）
- [ ] 召回 ≥ 0.90、误报 ≤ 2/板（不达标先补数据，别先调参）
- [ ] 权重按 `models/README.md` 命名并走 Git LFS
- [ ] `models/README.md` 权重表已更新（大小 / SHA256 / 指标）
