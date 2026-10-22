# PCB 教学智能评估系统

面向校园电子教学的 PCB 装配检查工具，单机、离线、网页应用。前端由其他开发者负责；本仓库当前以后端为主。

> 本文件描述**真实已实现状态**。计划中的能力会明确标注为未实现，不会把接口占位当作功能完成。

## 当前状态（2026-10-22）

已实现：

- FastAPI 单一启动入口
- 统一 `request_id`、成功响应包裹和错误响应
- 套件创建、列表、详情、修改、删除
- 标准 PCB 图片上传（JPEG/PNG，真实解码校验、大小/像素限制）
- 套件图片列表、已登记文件访问
- 本地 JSON + 目录持久化，重启后数据仍在
- 相机设备枚举、采集会话、JPEG 快照预览、逐帧保存、单帧删除与关闭释放
- 离线图像拼接引擎（SIFT/FLANN/RANSAC、顺序单应链、羽化融合、质量门槛、失败诊断）
- 异步拼接任务：持久化、进度查询、重启中断恢复、失败原因与诊断图
- 把成功拼接结果设为套件标准图
- 系统能力与依赖自检（真实探测 Python/PyTorch/CUDA、相机、SIFT、模型权重）
- 测试图对齐到标准图坐标系（SIFT/FLANN/RANSAC、质量指标、双色叠加图）
- PCB 板提取与旋转/透视矫正
- 图像归一化流水线：标准图/待测图分别提取板面 → 待测板对齐到标准板坐标系（纯视觉模块，尚未接入 API/任务流）
- pytest 自动化测试（124 个用例）

**未实现**：BOM 解析、标注 CRUD、发布接口、自动标注、评估、报告。接口契约中的其余部分见 `docs/TODO.md`。

## 环境

- Windows
- Python 3.11.9
- 虚拟环境目录：`.venv/`
- 默认只监听 `127.0.0.1:8765`，不向局域网开放

## 安装

在项目根目录执行（PowerShell）：

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

`backend/requirements.txt` 中 PyQt5 相关依赖只用于运行旧桌面版参考代码，新 Web 后端不导入它们。

## 启动

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8765
```

或：

```powershell
.\.venv\Scripts\python.exe -m backend.main
```

健康检查：

```powershell
Invoke-RestMethod http://127.0.0.1:8765/api/v1/health
```

## 测试

```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests -q
```

测试使用临时目录，不会写入真实 `data/`。

## API

- Prefix：`/api/v1`
- OpenAPI：`http://127.0.0.1:8765/openapi.json`
- Swagger UI 已禁用：FastAPI 默认页面依赖 CDN，与断网运行要求冲突。当前请以 `docs/后端接口规范与前后端联调契约.md` 和 `/openapi.json` 为准。

已实现接口：

| 方法 | 路径 |
|---|---|
| GET | `/api/v1/health` |
| GET | `/api/v1/system/capabilities` |
| GET | `/api/v1/kits` |
| POST | `/api/v1/kits` |
| GET | `/api/v1/kits/{kit_id}` |
| PATCH | `/api/v1/kits/{kit_id}` |
| DELETE | `/api/v1/kits/{kit_id}` |
| POST | `/api/v1/kits/{kit_id}/standard-image` |
| GET | `/api/v1/kits/{kit_id}/images` |
| GET | `/api/v1/files/{file_id}` |
| GET | `/api/v1/camera/devices` |
| POST | `/api/v1/camera/sessions` |
| GET | `/api/v1/camera/sessions/{session_id}` |
| POST | `/api/v1/camera/sessions/{session_id}/captures` |
| GET | `/api/v1/camera/sessions/{session_id}/captures` |
| DELETE | `/api/v1/camera/sessions/{session_id}/captures/{capture_id}` |
| GET | `/api/v1/camera/sessions/{session_id}/preview` |
| DELETE | `/api/v1/camera/sessions/{session_id}` |
| GET | `/api/v1/jobs/{job_id}` |
| POST | `/api/v1/kits/{kit_id}/stitching-jobs` |
| GET | `/api/v1/stitching-jobs/{job_id}` |
| POST | `/api/v1/kits/{kit_id}/standard-image/from-stitch` |

响应包裹、字段结构和实现口径见 `docs/API_CONTRACT.md`。

### 环境与依赖自检

`GET /api/v1/system/capabilities` 按**当前运行的后端进程**探测环境，不返回预置状态：

```powershell
Invoke-RestMethod http://127.0.0.1:8765/api/v1/system/capabilities | ConvertTo-Json -Depth 8
```

- `runtime`：Python 版本、PyTorch 是否可导入、CUDA 是否可用、GPU 名称。
- `dependencies`：把已安装包版本与 `backend/requirements.txt` 的 `==` 固定版本逐项对照，
  返回 `missing` / `version_mismatch` 明细；`status` 为 `ok`、`mismatch` 或 `unavailable`。
- `detector`、`camera`、`stitching`、`checks`：分别探测模型权重、相机设备、SIFT 和评估器；
  未实现或缺少硬件时明确返回 `not_ready` / `failed`，不会假装可用。

服务启动时也会执行同一份依赖检查，不一致时直接写警告日志。安装依赖只以
`backend/requirements.txt` 为准。

### 相机预览（契约补充）

原契约没有实时预览接口，但用户必须先看到画面才能对准 PCB。当前新增：

```text
GET /api/v1/camera/sessions/{session_id}/preview?width=960
```

- 返回 `image/jpeg` 原始图片，不是 JSON 包裹。
- `Cache-Control: no-store`；自测页约 15 FPS（66 ms）轮询，等上一张加载完再请求下一张，避免请求堆积。
- 会话响应同时返回驱动报告的 `fps`、像素格式 `fourcc` 和实测读取帧率 `read_fps`，用于区分相机瓶颈与预览页瓶颈。
- `width` 可选，范围 160–1920，只缩小不放大。
- 会话关闭或读取失败返回契约错误 JSON（`camera_session_closed` / `camera_unavailable`）。
- 该接口和 `camera_session_not_found`、`camera_session_closed` 两个错误码需要前端同步。

### 采集帧删除（契约补充）

```text
DELETE /api/v1/camera/sessions/{session_id}/captures/{capture_id}
```

- 响应 `{"deleted": true, "capture_id": "uuid"}`。
- 打开中或已关闭的会话都可以删除；同时删除元数据、文件登记和 JPEG 文件。
- 剩余帧的 `sequence` 重新连续编号为 `1..N`，后续新拍摄从 `N+1` 继续。
- 未知会话返回 `404 camera_session_not_found`；未知帧返回 `404 file_not_found`。
- 删除正在被排队/运行拼接任务引用的帧，会让该任务以 `stitching_failed` / `details.reason=capture_missing` 失败，需重新提交任务。

## 图像拼接

### 算法引擎

`backend/vision/stitcher.py` 是纯函数模块，不依赖 FastAPI 或存储：

- 输入：按拍摄顺序排列的 BGR/灰度图，相邻帧需要有重叠。
- 输出：拼接图、诊断图、每帧清晰度/亮度、每对匹配的内点数/重叠率/重投影误差。
- 失败时返回明确原因：`blur`、`exposure_mismatch`、`feature_insufficient`、`overlap_insufficient`、`geometry_inconsistent`、`homography_failed`、`output_too_large`。
- 质量分 `score` 固定为 `null`：当前没有经过验证的客观评分方法，不编造分数。
- 测试使用合成 PCB 重叠切片；真实 PCB 多帧仍待实测复调阈值。

### 拼接任务接口

```text
POST /api/v1/kits/{kit_id}/stitching-jobs
GET  /api/v1/stitching-jobs/{job_id}
GET  /api/v1/jobs/{job_id}
POST /api/v1/kits/{kit_id}/standard-image/from-stitch
```

- 创建请求：`{"capture_ids": ["uuid", "..."], "set_as_standard": false}`，返回 `202`。
- `capture_ids` 的顺序就是拍摄顺序；引擎只配准相邻帧，因此相邻拍摄必须在空间上连续且有重叠。
- 至少 2 张；重复、非 UUID、不属于任何采集会话的 `capture_id` 返回 `422`。
- 任务在单工作线程中串行执行，避免与相机抓帧线程抢满 CPU；状态和进度写入 `data/jobs/{job_id}.json`。
- 轮询 `GET /api/v1/stitching-jobs/{job_id}`，状态为 `queued`、`running`、`succeeded`、`failed`、`cancelled`。当前没有取消接口，不会产生 `cancelled`。
- 失败时 `error.code` 为 `stitching_failed`，`error.details.reason` 给出具体原因，`error.details.quality` 给出数值指标，失败诊断图 URL 在 `error.details.diagnostic_image_url`。
- 成功时 `result` 包含 `image_id`、尺寸、`relative_url`、质量摘要和诊断图 URL；拼接图会追加到套件图片列表，`kind=standard_stitched`。
- `from-stitch` 只接受“本套件中已成功的拼接任务产出的图片”；其他图片返回 `422 image_quality_rejected`，避免把任意图片冒充拼接结果。
- 服务重启时，遗留的 `queued`/`running` 任务统一标记为 `failed`，错误码 `job_interrupted`；需重新提交。
- 拼接质量门槛不能自动证明“PCB 已拍全”；前端仍需展示拼接结果供人工确认，必要时补拍重拼。

### 手动测试拼接（当前没有前端时）

用 `tools/stitching_selftest.py` 直接驱动相机与拼接接口。终端 1 启动后端：

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8765
```

终端 2 运行自测（脚本默认请求 1280×720；本机显微镜是 `USB Camera`，即 index 1）：

```powershell
.\.venv\Scripts\python.exe tools\stitching_selftest.py --device 1
```

> 不要用 `--width 640 --height 480` 采集拼接素材：部分 16:9 相机在 4:3 模式下会把画面非等比压缩，采集图本身就会纵向拉长，拼接只是如实保留。若相机不接受 1280×720，脚本会打印提示。

1. 脚本打开相机会话，并用浏览器打开实时预览页；先固定曝光和对焦。
2. 脚本打印驱动报告帧率、像素格式和实测读取帧率。预览页约 15 FPS；若实测读取明显更高而预览仍卡，瓶颈在预览页；若实测也低，瓶颈在相机模式或驱动。
3. 按蛇形顺序移动 PCB，相邻两张保留约 30%–50% 重叠。
4. 每移动一次按 Enter 拍摄；拍错输入 `d` 删除上一张；输入 `q` 结束拍摄并自动创建套件、提交拼接任务。
5. 成功后脚本把拼接图和诊断图下载到 `data/selftest/` 并打开；失败时打印 `reason`、每对相邻帧的匹配指标和诊断图。
6. 退出时关闭相机会话，采集帧保留。`--keep-session` 保留会话，`--no-browser` 不自动打开图片，`--help` 查看全部参数。

脚本不会自动把拼接图设为标准图；需要时再调用 `from-stitch`。

## 图像归一化（纯视觉模块）

`backend/vision/normalization.py` 把标准图和待测图串联处理：

```text
extract_board(标准图) + extract_board(待测图) → align_to_reference(标准板, 待测板)
```

```python
from backend.vision.normalization import normalize_pair

result = normalize_pair(reference_image, moving_image)
if result.quality.passed:
    standard = result.reference_image   # 标准板矫正图
    aligned = result.aligned_image      # 待测板，与标准板同高宽
```

- 两张输入都应是包含完整 PCB 板及周围背景的图（标准图或拼接图）。
- 成功时 `aligned_image` 与 `reference_image` 同尺寸，可直接交给 `RegionEvaluator`。
- 失败时 `quality.stage` 指明阶段（`reference_board` / `moving_board` / `alignment`），
  `quality.cause_code` 保留板提取/对齐的原始失败码；不返回半成品图像。
- 标准图也会重新提取板面，因此不能是紧裁到板边、四周没有背景的图；否则以
  `normalize_reference_board_failed` 失败，避免标准图与待测图坐标系口径不一致。
- 两层板提取的告警会附加 `stage=reference_board|moving_board`，便于区分来源。
- 当前每次调用都会重新提取标准板并计算特征；批量评估时应在服务层缓存标准图结果。

## 数据目录

```text
data/
├── kits/
│   └── {kit_id}/
│       ├── kit.json
│       ├── images.json
│       ├── annotations.json     # 后续标注切片写入
│       └── images/
│           └── {file_id}.png|.jpg
├── camera/
│   └── sessions/
│       └── {session_id}/
│           ├── session.json          # 设备、实际分辨率、状态、帧元数据
│           └── captures/
│               └── {capture_id}.jpg  # 每帧独立保存，JPEG 质量 95
├── jobs/
│   └── {job_id}.json                 # 异步任务状态、进度、结果或失败原因
└── file_registry.json
logs/
└── backend.log
```

- `data/`、`logs/` 不进 Git。
- 存储文件名由后端生成 UUID，不使用用户上传的文件名作为路径。
- 前端只能通过 `/api/v1/files/{file_id}` 访问文件，不能传磁盘路径。

## 目录结构

```text
backend/
├── main.py              # 唯一 Web 启动入口
├── api/                 # HTTP 路由、中间件、异常处理
├── schemas/             # Pydantic 请求/响应模型
├── services/            # 套件、图片业务流程
├── storage/             # JSON/文件持久化
├── config/              # 路径、限制、端口
├── core/                # 跨层错误、日志；另有旧 PyQt 模块
├── utils/               # 时间、图片校验、文件名字符串处理
├── vision/              # 纯图像算法（拼接、板提取、对齐、归一化）
├── tests/               # 后端测试
├── ui/                  # 旧 PyQt 界面（仅参考，不被新 API 导入）
├── main_teacher.py      # 旧教师端入口（仅参考）
├── main_student.py      # 旧学生端入口（仅参考）
└── requirements.txt
docs/
├── 后端工程交接说明.txt
├── 后端接口规范与前后端联调契约.md
├── 开发记录与 Git 管理规则.txt
├── API_CONTRACT.md      # 实现口径与契约补充
├── ARCHITECTURE.md
├── DEVELOPMENT_LOG.md
└── TODO.md
tools/
└── stitching_selftest.py  # 无前端时的手动拼接自测脚本
```

## 已知限制

- 自动标注未接入：上传标准图时返回 `annotation_job=null` 和 `auto_annotation_unavailable` 警告，不生成假框。
- 拼接流程已在真实显微镜上跑通，但质量门槛仍主要基于合成图，尚未用真实 PCB 多帧系统复调。
- 拼接任务只有单工作线程，没有取消、优先级或并发配置接口。
- “拍全 PCB”不能仅凭拼接自动保证；当前依赖质量门槛、拼接结果预览和人工确认。
- 相机采集只支持当前机器的普通 UVC 摄像头；不保证所有相机都支持分辨率、曝光/对焦锁定。
- 不要再以 640×480 采集拼接素材：16:9 相机可能非等比压缩画面，导致拼接结果纵向拉长；后端默认请求 1280×720，必要时用 `PCB_CAMERA_WIDTH`/`PCB_CAMERA_HEIGHT` 覆盖。
- OpenCV 不提供设备友好名称，`name` 返回 `null`，不伪造设备名。
- 没有评估、报告接口。
- 没有 BOM 解析和标注接口。
- 板提取、对齐与归一化流水线目前只是纯视觉模块，尚未接入 API/任务流；批量评估前需要在服务层缓存标准图提取结果。
- 归一化要求标准图保留板外背景；已是紧裁板面图的标准图会提取失败，当前需重新上传带背景的标准图。
- 未安装 PyTorch，未验证 CUDA/模型；`capabilities` 会如实返回 torch/CUDA 状态。
- 旧 PyQt 代码保留用于参考，不得被新 API 导入。
