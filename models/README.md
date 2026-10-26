# 检测模型

## 当前权重

- 文件：`checkpoint/YoloV12-Medium-160-FineTuned.pt`
- 大小：40,820,590 字节
- SHA256：`ed31d287a1428ec644a9b7c0a558fcd44c61d85c76d7de1b96fec0a7f0a86ed5`
- 来源：`origin/main` 的 Git LFS 对象（`mode/checkpoint/`，2026-10-25 拉取）
- 框架：Ultralytics YOLO（`.pt`）

## 类别

`model.names` 实测为：

| id | 名称 |
|---|---|
| 0 | MountingHole |
| 1 | ComponentBody |
| 2 | SolderJoint |
| 3 | Lead |

早期说明里写的 `0: Background` 是错的，以权重里的 `model.names` 为准。
自动标注直接使用这些英文类别名作为 `component_name`，人工再改成中文名。

## 运行依赖

推理依赖不在 `backend/requirements.txt` 里（体积大、按机器选择 CPU/GPU）：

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
| `PCB_DETECTOR_WEIGHTS` | 依次扫描 `models/`、`mode/` | 权重文件或目录 |
| `PCB_DETECTOR_IMGSZ` | `1920` | 推理输入边长 |
| `PCB_DETECTOR_CONF` | `0.15` | 置信度阈值（自动标注产候选框，漏检代价高于误检） |

未设置 `PCB_DETECTOR_WEIGHTS` 时按 `models/` → `mode/` 顺序查找：`mode/checkpoint/`
是同事在仓库里用 LFS 交付的路径，`models/` 是本地存放的习惯路径。LFS 未拉取时
权重只是指针文件，会被跳过，能力自检显示 `weights_missing` 而不是误报可用。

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
MountingHole（误检明显上升），暂不作为默认。

## 已知限制

- 切片推理（SAHI 等）尚未接入。若后续要更高的召回率，应先切片再合并，
  而不是继续放大 `imgsz`。
- 权重只训练了 4 个结构类别，没有电阻/电容等具体元件类别，也没有位号；
  候选框需要人工改名与增删。
