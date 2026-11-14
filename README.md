# PCB 教学智能评估系统

面向校园电子教学的 PCB 装配检查工具，单机、离线、网页应用。

> 本文件描述**真实已实现状态**。计划中的能力会明确标注为未实现，不会把接口占位当作功能完成。

## 当前状态（2026-11-08）

已实现：

- FastAPI 单一启动入口，默认监听 `0.0.0.0:8765`，手机与电脑同网段即可访问
- 统一 `request_id`、成功响应包裹和错误响应
- 套件创建、列表、详情、修改、删除
- 图片上传（JPEG/PNG/HEIC；HEIC 服务端转 JPEG，本地运行不限制大小与像素）
- 图片直传套件：手机扫码直传（`/c/{token}`）或电脑端本地选图，直接进目标套件；
  未分配池已于 2026-11-07 三期退场删除，不再有池接口
- 套件图片列表、已登记文件访问
- 本地 JSON + 目录持久化，重启后数据仍在
- 相机设备枚举、采集会话、JPEG 快照预览、逐帧保存、单帧删除与关闭释放
- 离线图像拼接引擎（SIFT/FLANN/RANSAC 帧对图、最大生成树定位、按帧选区合成、质量门槛、失败诊断）——**保留模块，2026-11-14 起不在产品流程中**
- 异步拼接任务与「把拼接图设为标准图」——保留实现，路由已不注册
- 系统能力与依赖自检（真实探测 Python/PyTorch/CUDA、相机、模型权重）
- 测试图对齐到标准图坐标系（SIFT/FLANN/RANSAC、质量指标、双色叠加图）
- PCB 板提取与旋转/透视矫正
- 板面处理任务：单张图片 → 提取/矫正板面，保存可复用准备结果
- 标准模板冻结：从板面准备结果生成带版本的模板，检测只消费已冻结模板
- 异步检测任务：加载标准模板 → 处理待测板 → 对齐，输出对齐图、叠加图与 JSON 报告
- 检测报告：记录来源、模板版本、各阶段质量、产物与逐框元件评估结论
- 检测记录：一次检测一条记录（成功与业务失败都记），摘要走列表、完整报告走详情，
  支持单条删除与批量删除，不设容量上限
- 检测互斥：同一套件同一时间只允许一个检测任务，以 `detection.claim` 文件为准，多进程有效
- 元件评估：按已确认标注逐一做归一化互相关比对，输出 `pass/shifted/changed/unknown`
  与分数；再按《PCB 通用装配质量评分公式 V1.0》折算完整性/正确性/方向/位置
  四维分数、缺陷列表与总分（合格线 60，四维等权）
- 自动标注：YOLO 权重检测元器件，产出 `candidate` 候选框；支持人工增删、移动、缩放与批量复核
- 模型结果图：自动标注成功后保存模型原始输出的整图快照，供标注查看页对照，
  重跑覆盖、删图连带清理
- 标注 CRUD 与按图片/状态/来源过滤
- 重复位号校验：发布检查与标注确认（新增、PATCH 转确认/改位号、批量确认）共用同一规则，
  位号未知（`null`/空白）不参与；冲突提示带位号与冲突框定位
- 确认框位置重叠提示：与同图已确认框 IoU ≥ 0.6 时返回 `warnings`，只警告不拦截
- pytest 自动化测试（356 个用例，2026-11-09 全量通过）

**未实现**：BOM 解析、元件类型识别、`archived` 入口。
面向前端的完整接口说明见
`docs/前端接口文档.md`（含未实现清单）。

**分工（2026-10-27 起）**：正式 Vue 前端与检测模型训练由两位同事负责；本仓库后端
只维护接口与模型加载约定，不跟随同事的前端/训练改动。

### 业务流程（当前实现）

相机采集与拼接的实现都保留在仓库里，但当前流程不使用；拼接自 2026-11-14 起
已从产品代码中断开关联（路由不注册、请求不再收 `capture_ids`），重新启用见
`docs/拼接重新启用_20261114.md`。图片直接传进目标套件：

```text
手机：   扫套件二维码 → 拍照/选图 → 直接上传到目标套件
电脑：   创建套件（草稿）→ 本地选图上传 / 更换标准图
草稿：   板面处理 → 冻结标准模板 → 自动标注候选框 → 人工增删/移动/缩放 → 确认标注 → 发布
检测页： 选已发布套件 → 上传待测图 → 逐张提交检测
检测：   板面处理 → 对齐标准板 → 逐框元件评估 → 报告
下线：   已发布套件要改标准侧，先从检测页下线（回到 annotating）
```

套件库点进的草稿页只装标准侧；检测页点进的套件只装待测侧，是两个独立页面。
未分配池（`/inbox`）已于 2026-11-07 三期删除，图片只能进套件。

标准模板冻结后，检测任务内部实际执行：

```text
标准模板：读取已保存的矫正图 → 计算 SIFT 特征（进程内缓存）
待测图：  提取板面 → 透视/旋转矫正
对齐：    待测板配准到标准板坐标系 → 输出对齐图 + 双色叠加图
报告：    记录模板版本、各阶段质量、产物 URL 与逐框评估结论
```

当前边界：

- 拼接实现保留在 `backend/vision/stitcher.py`、`backend/services/stitching_service.py`
  与 `backend/services/stitching_jobs.py`，产品代码不引用；
- 单张图片若已覆盖整块板，直接提交板面处理；
- 标准模板是检测的坐标基准，检测不会重新提取标准图；
- 自动标注产出元件类别候选框（默认权重为 14 类：色环电阻、LED灯、电容、芯片、蜂鸣器、
  开关、引脚、三极管、贴片电阻、发光二极管、电源接口、数码屏幕、接口、二极管），
  位号与参数留空，必须人工修正；旧的四类结构权重（`MountingHole`/`ComponentBody`/
  `SolderJoint`/`Lead`）已从仓库移除，需要对比时从 Git 历史恢复；
- 位号识别不做：现有条件需要先拍空板读丝印再比对，复杂度不值得，位号由人工填；
- 元件评估已接入（归一化互相关 + 分类别阈值 + 四维评分）；漏装用细节强度比判定，
  阈值尚无真实漏装样本标定，首版结论需人工抽查；
  `SolderJoint` 区分度不足，报告会要求人工复核；
- BOM 解析已降级，等检测主流程稳定后再接。

## 环境

- Windows
- Python 3.11.9
- 虚拟环境目录：`.venv/`
- 默认监听 `0.0.0.0:8765`，手机与电脑在同一 Wi-Fi 下即可访问；不需要局域网访问时
  设 `PCB_HOST=127.0.0.1`

## 安装

在项目根目录执行（PowerShell）：

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

`backend/requirements.txt` 中 PyQt5 相关依赖只用于运行旧桌面版参考代码，新 Web 后端不导入它们。
`pillow-heif` 用于解码手机 HEIC 原图，缺失时上传 HEIC 会失败，JPEG/PNG 不受影响。

## 启动

```powershell
.\.venv\Scripts\python.exe -m backend.main
```

启动后会打印本机地址和可用的局域网地址，手机浏览器直接打开局域网地址即可：

```text
本机访问：http://127.0.0.1:8765
手机访问（同一 Wi-Fi）：
  http://192.168.1.23:8765
```

装了 `psutil`（`backend/requirements.txt` 已含）时按网卡名排除 VMware/Hyper-V/TUN 等
虚拟网卡，只列真实局域网地址；**必须用项目 `.venv` 启动**，系统 Python 缺 `psutil`
会把虚拟网卡地址排到前面，手机扫码连不上。缺 `psutil` 时仍会一并列出，以手机能打开的那个为准。
端口与监听地址可用 `PCB_PORT`、`PCB_HOST` 覆盖。

> 手机拍的照片必须保持原图上传，不要经过微信等应用的压缩转发，否则板面细节会丢失。

健康检查：

```powershell
Invoke-RestMethod http://127.0.0.1:8765/api/v1/health
```

## 测试

每次测试必须留存记录，一次运行一个子目录：

```powershell
.\.venv\Scripts\python.exe tools\run_tests.py --label 用途说明
```

记录写入 `data/test_runs/<时间>_<label>/`，包含 `meta.json`（分支、提交、脏文件、
Python、命令、耗时、退出码）、`stdout.log`、`junit.xml`。`--` 之后的参数原样传给 pytest：

```powershell
.\.venv\Scripts\python.exe tools\run_tests.py --label board -- -k board -x
```

测试用例本身使用临时目录，不会写入真实 `data/`；留存记录只在本机，`data/` 已被忽略。

## API

- Prefix：`/api/v1`
- OpenAPI：`http://127.0.0.1:8765/openapi.json`
- Swagger UI 已禁用：FastAPI 默认页面依赖 CDN，与断网运行要求冲突。
- **面向前端的完整接口文档：`docs/前端接口文档.md`**（响应格式、字段结构、错误码、
  前端实现注意都在这里）。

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
| POST | `/api/v1/kits/{kit_id}/publish` |
| POST | `/api/v1/kits/{kit_id}/unpublish` |
| POST | `/api/v1/kits/{kit_id}/standard-image` |
| POST | `/api/v1/kits/{kit_id}/images` |
| GET | `/api/v1/kits/{kit_id}/images` |
| DELETE | `/api/v1/kits/{kit_id}/images/{image_id}` |
| GET | `/api/v1/kits/{kit_id}/images/trash` |
| POST | `/api/v1/kits/{kit_id}/images/trash/{entry_id}/restore` |
| DELETE | `/api/v1/kits/{kit_id}/images/trash/{entry_id}` |
| GET | `/api/v1/kits/{kit_id}/images/trash/{entry_id}/thumbnail` |
| GET | `/api/v1/files/{file_id}` |
| POST | `/api/v1/kits/{kit_id}/capture-sessions` |
| DELETE | `/api/v1/capture-sessions/{token}` |
| GET | `/api/v1/capture/{token}` |
| POST | `/api/v1/capture/{token}/images` |
| GET | `/api/v1/capture/{token}/qr.png` |
| GET | `/api/v1/camera/devices` |
| POST | `/api/v1/camera/sessions` |
| GET | `/api/v1/camera/sessions/{session_id}` |
| POST | `/api/v1/camera/sessions/{session_id}/captures` |
| GET | `/api/v1/camera/sessions/{session_id}/captures` |
| DELETE | `/api/v1/camera/sessions/{session_id}/captures/{capture_id}` |
| GET | `/api/v1/camera/sessions/{session_id}/preview` |
| DELETE | `/api/v1/camera/sessions/{session_id}` |
| GET | `/api/v1/jobs` |
| GET | `/api/v1/jobs/{job_id}` |
| POST | `/api/v1/jobs/{job_id}/cancel` |
| ~~POST~~ | ~~`/api/v1/kits/{kit_id}/stitching-jobs`~~（已下线） |
| ~~GET~~ | ~~`/api/v1/stitching-jobs/{job_id}`~~（已下线） |
| ~~POST~~ | ~~`/api/v1/kits/{kit_id}/standard-image/from-stitch`~~（已下线） |
| POST | `/api/v1/kits/{kit_id}/processing-jobs` |
| GET | `/api/v1/processing-jobs/{job_id}` |
| POST | `/api/v1/kits/{kit_id}/standard-template` |
| POST | `/api/v1/kits/{kit_id}/detection-jobs` |
| GET | `/api/v1/detection-jobs/{job_id}` |
| GET | `/api/v1/detection-jobs/{job_id}/report` |
| GET | `/api/v1/kits/{kit_id}/detection-records` |
| GET | `/api/v1/kits/{kit_id}/detection-records/{record_id}` |
| DELETE | `/api/v1/kits/{kit_id}/detection-records/{record_id}` |
| POST | `/api/v1/kits/{kit_id}/detection-records/bulk-delete` |
| GET | `/api/v1/kits/{kit_id}/detection-records/trash` |
| POST | `/api/v1/kits/{kit_id}/detection-records/trash/{record_id}/restore` |
| DELETE | `/api/v1/kits/{kit_id}/detection-records/trash/{record_id}` |
| DELETE | `/api/v1/kits/{kit_id}/detection-records/trash` |
| POST | `/api/v1/kits/{kit_id}/annotations/auto` |
| GET | `/api/v1/kits/{kit_id}/annotations` |
| POST | `/api/v1/kits/{kit_id}/annotations` |
| PATCH | `/api/v1/kits/{kit_id}/annotations/{annotation_id}` |
| DELETE | `/api/v1/kits/{kit_id}/annotations/{annotation_id}` |
| POST | `/api/v1/kits/{kit_id}/annotations/bulk-review` |
| GET | `/api/v1/kits/{kit_id}/model-result` |

相机接口后端保留，但当前业务流程不使用，前端不再加入口。拼接接口自 2026-11-14
起已不注册，调用返回 404。

### 图片上传（直接进套件）

- `POST /api/v1/kits/{kit_id}/standard-image` 上传/更换标准图，
  `POST /api/v1/kits/{kit_id}/images` 上传待测图（可多张）；电脑端在套件页直接选
  本地文件。
- 接收手机常见图片：JPG/PNG 原样保存不缩放；HEIC/HEIF、MPO（Android/iPhone 多图
  JPEG）、WebP、AVIF、GIF、BMP、TIFF 转 JPEG（质量 95，分辨率不变）。服务端按 EXIF
  方向校正宽高；带透明通道的图合成到白底。
- 标准图直传**不自动**跑板面处理/冻结模板/自动标注，由前端显式串
  `processing-jobs` → `standard-template` → `annotations/auto`；待测图不修改标准图
  或标准模板。
- 同套件同用途重复上传按内容 SHA-256 去重：返回已有图片、`duplicate=true`、HTTP 200
  （新建仍 201）；去重只在套件内、同 `kind` 之间比对。
- 已发布（`ready`）套件的待测图可以继续上传和删除；标准侧仍锁定。

### 未分配池（2026-11-07 已删除）

三期退场完成：`backend/api/v1/inbox.py`、`inbox_service.py`、`inbox_store.py`、
`schemas/inbox.py` 与 5 个池接口（`POST/GET /inbox/images`、缩略图、
`DELETE /inbox/images/{file_id}`、`POST /kits/{id}/inbox-images`）以及旧批量检测
`detection-jobs/from-inbox` 全部删除，`data/inbox` 存量图（21 个文件 3.43 MB）已清理。
「分配标准图后自动跑板面处理 → 冻结 → 自动标注」的 `auto_setup` 链一并删除，
标准图改为直传后由前端显式串三步。前端需同步删除的文件清单见
[`docs/前端接口文档.md`](docs/前端接口文档.md) 第 5 节。

删除图片不再进池，而进**图片回收站** `data/trash/images/{kit_id}/{entry_id}/`
（7 天，按 `standard`/`detection` 分类，可还原/彻底删除）；换标准图时旧图也进这里；
标准图只能换不能删。接口：`GET /kits/{id}/images/trash`、
`POST .../{entry_id}/restore`、`DELETE .../{entry_id}`、`GET .../{entry_id}/thumbnail`。

### 扫码直传（2026-11-03，真机验证通过）

替代「上传池 → 电脑端分配」的手机入口：电脑端按用途生成二维码，手机扫码拍照/
选图，本地预览确认后直接传进目标套件。真机（iPhone 15 Pro Max，微信内置浏览器）
已验证拍照、相册多选、逐张上传；完整方案见
[`docs/扫码直传方案.md`](docs/扫码直传方案.md)。
未分配池已于 2026-11-07 三期删除，扫码直传与电脑端直传是仅有的两个上传入口。

- `POST /api/v1/kits/{kit_id}/capture-sessions`（JSON `{"role": "standard"|"detection"}`）
  创建会话，返回 `token`、手机地址 `url`、二维码图片地址 `qr_png_url`。
  同一套件同一用途的旧有效码自动作废。
- `GET /c/{token}` 是手机页入口，二维码固定指向它。**手机页由前端用 Vue
  实现**（2026-11-03 北子拍板），后端不再有兜底页（2026-11-12 北子要求）：
  配置了 `PCB_MOBILE_PAGE_URL` 就按模板跳转，否则按请求 Host 自动 302 到
  `http://<电脑IP>:5173/#/c/<token>`。前端契约见
  [`docs/前端接口文档.md`](docs/前端接口文档.md) 2.2.2、需求见
  [`docs/前端接口需求.md`](docs/前端接口需求.md) 2.7。
- `POST /api/v1/capture/{token}/images`（multipart `file`）上传一张图并直接落进套件：
  标准图上传成功即消费会话（`status=consumed`）并替换旧标准图；待测图在 1 小时
  有效期内**不限张数**（会话视图里 `limit` 为 `null`），传满一批不用重新扫码。
  标准图上传后由前端跑板面处理，不设「开始处理」按钮（2026-11-12 北子拍板）：
  调 `processing-jobs` 并轮询，成功即拿到 `result.standard_preparation` 的矫正图
  坐标；模板不在这里冻结，由发布（`POST /kits/{id}/publish`）检查通过后冻结并转
  `ready`。**当前实现**是用户点「确认并进入套件详情」时才触发处理、完成后跳套件
  详情页，尚未做到会话 `consumed` 后自动处理并直接跳标注页（见 `docs/TODO.md`）。
  详见 [`docs/扫码直传方案.md`](docs/扫码直传方案.md) 1.1。
- 二维码内容在创建时固定为局域网地址：请求 Host 只有确实挂在本机网卡上才采信，
  否则回退到默认路由网卡 IP（换网络后浏览器仍带旧网段地址时，不会生成手机打不开
  的死码）。选地址时用 psutil 排除 VMware/Hyper-V/VirtualBox/Clash TUN/蓝牙等
  虚拟网卡，它们有 IPv4 但手机连不到。
- 创建码的响应带 `network: {ip, ssid}`，电脑端在二维码下面显示「当前网络：
  <ssid>（<ip>）」，方便对着手机核对是不是同一个 Wi-Fi；`ssid` 取不到时为空串。
- 有效期 1 小时；过期返回 `410 capture_session_expired`，已用/作废返回
  `409 capture_session_closed`，未知码返回 `404 capture_session_not_found`。
- `GET /api/v1/capture/{token}/qr.png` 用 `qrcode` 库离线生成；`DELETE
  /api/v1/capture-sessions/{token}` 手动作废。
- 会话存在 `data/capture_sessions.json`，启动与创建新码时清理过期超过 1 天的记录。
- 真机验证脚本：`python tools/capture_qr.py --role standard`（不带 `--kit-id`
  会列出套件）。脚本会打印「当前网络」和手机 health 自检地址。
- 图片格式：JPEG/PNG 直存；HEIC/HEIF、MPO、WebP、AVIF、GIF、BMP、TIFF、JPEG2000
  转 JPEG，透明通道合成白底。iPhone「兼容性最佳」的 JPEG 会被识别成 MPO，按 JPEG 处理。
- 排查顺序：先核对二维码下面的网络与手机 Wi-Fi 是否一致 → 手机访问
  `http://<ip>:8765/api/v1/health` → 仍不通多半是路由器 AP 隔离/访客网络，
  改用手机热点或 iPhone USB 共享。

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
- `Cache-Control: no-store`；自测页默认约 15 FPS（66 ms）链式加载，等上一张加载完再请求下一张，
  避免请求堆积；`--preview-fps` 可调（1–30）。
- 会话响应同时返回驱动报告的 `fps`、像素格式 `fourcc` 和实测读取帧率 `read_fps`，用于区分
  相机瓶颈与预览页瓶颈；自测页显示实际显示帧率，以及启动时的 `read_fps`/驱动帧率快照。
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
- 输出：拼接图、诊断图、每帧清晰度/亮度、每对匹配的内点数/内点比例/重叠率/重叠区纹理相关性/重投影误差，
  以及帧对图（`pair_graph`、`chain_residuals`）供排查与后续平差使用。
- 帧对图：先配准相邻帧，再用顺序链预测重叠 ≥15% 的非相邻帧对补充连接（每帧最多 3 条额外边）；
  额外帧对走同一套质量门槛，失败只丢弃该边。各帧位置由“内点数×内点比”最大生成树确定，
  误差优先走强连接。
- 非树边的闭环残差超过 8px 时在 `quality.warnings` 返回 `chain_drift` 并指出具体帧对，
  提示拼接结果可能错位；该告警不影响拼接是否成功。
- 匹配门槛：稳定匹配 ≥20、内点 ≥12 且内点比例 ≥20%；重叠率 ≥15%；重叠区纹理相关性 ≥0.30；重投影误差 ≤4px。
  相关性用于低纹理板：重复焊盘会让内点比例天然偏低，只要配准后的重叠区域结构一致，就仍然接受。
- 失败时返回明确原因：`blur`、`exposure_mismatch`、`feature_insufficient`、`overlap_insufficient`、`overlap_mismatch`、`geometry_inconsistent`、`homography_failed`、`output_too_large`。
- 质量分 `score` 固定为 `null`：当前没有经过验证的客观评分方法，不编造分数。
- 已用 18 组真实采集会话复调：15 组通过；剩余 3 组为拍摄本身的问题
  （相邻帧重叠约 5% 漏拍，或相邻两帧几何关系不一致），不是阈值问题。

### 拼接任务接口

```text
POST /api/v1/kits/{kit_id}/stitching-jobs
GET  /api/v1/stitching-jobs/{job_id}
GET  /api/v1/jobs/{job_id}
POST /api/v1/kits/{kit_id}/standard-image/from-stitch
```

- 创建请求：`{"capture_ids": ["uuid", "..."], "set_as_standard": false}`，返回 `202`。
- `capture_ids` 的顺序就是拍摄顺序；相邻拍摄必须在空间上连续且有重叠。引擎会在此基础上
  自动补配预测重叠 ≥15% 的非相邻帧对，额外帧对配准失败只丢弃该边。
- 至少 2 张；重复、非 UUID、不属于任何采集会话的 `capture_id` 返回 `422`。
- 任务在单工作线程中串行执行，避免与相机抓帧线程抢满 CPU；状态和进度写入 `data/jobs/{job_id}.json`。
- 轮询 `GET /api/v1/stitching-jobs/{job_id}`，状态为 `queued`、`running`、`succeeded`、`failed`。
  `POST /api/v1/jobs/{job_id}/cancel` 会直接删除任务记录与 run 目录（运行中的任务在阶段检查点删除），
  因此不会产生 `cancelled` 终态；轮询收到 `404` 即表示任务已取消。
- 失败时 `error.code` 为 `stitching_failed`，`error.details.reason` 给出具体原因，`error.details.quality` 给出数值指标，失败诊断图 URL 在 `error.details.diagnostic_image_url`。
- 成功时 `result` 包含 `image_id`、尺寸、`relative_url`、质量摘要和诊断图 URL；拼接图会追加到套件图片列表，`kind=standard_stitched`。
- 无论成功还是失败，逐帧/逐对指标都会写成质量 JSON：
  `data/kits/{kit_id}/standard/runs/{时间}_{任务短ID}/stitched/stitching_quality_*.json`，
  接口通过 `result.quality_report_url`（成功）或 `error.details.quality_report_url`（失败）返回。
  内容包括 `capture_ids`、本次生效的 `options`、每帧清晰度/亮度，以及每对的
  `matches`、`inliers`、`inlier_ratio`、`overlap_ratio`、`overlap_correlation`、`reprojection_error`，
  可直接用于记录成功率和复调阈值。该 JSON 不进入套件图片列表。
- `from-stitch` 只接受“本套件中已成功的拼接任务产出的图片”；其他图片返回 `422 image_quality_rejected`，避免把任意图片冒充拼接结果。
- 服务重启时，遗留的 `queued`/`running` 任务统一标记为 `failed`，错误码 `job_interrupted`；需重新提交。
- 拼接质量门槛不能自动证明“PCB 已拍全”；前端仍需展示拼接结果供人工确认，必要时补拍重拼。

### 手动测试拼接（当前没有前端时）

用 `tools/stitching_selftest.py` 直接驱动相机与拼接接口。终端 1 启动后端：

```powershell
.\.venv\Scripts\python.exe -m backend.main
```

终端 2 运行自测（脚本默认请求 1280×720；本机显微镜是 `USB Camera`，即 index 1）：

```powershell
.\.venv\Scripts\python.exe tools\stitching_selftest.py --device 1 --process
```

> 不要用 `--width 640 --height 480` 采集拼接素材：部分 16:9 相机在 4:3 模式下会把画面非等比压缩，采集图本身就会纵向拉长，拼接只是如实保留。若相机不接受 1280×720，脚本会打印提示。

1. 脚本打开相机会话，并用浏览器打开实时预览页；先固定曝光和对焦。
2. 脚本打印驱动报告帧率、像素格式和实测读取帧率。预览页约 15 FPS；若实测读取明显更高而预览仍卡，瓶颈在预览页；若实测也低，瓶颈在相机模式或驱动。
3. 按蛇形顺序移动 PCB，相邻两张保留约 30%–50% 重叠；低于 15% 会直接以 `overlap_insufficient` 失败，移动幅度过大也会表现为 `geometry_inconsistent`，这是拍摄重叠问题，不应通过放宽门槛绕开。
4. 每移动一次按 Enter 拍摄；拍错输入 `d` 删除上一张；输入 `q` 结束拍摄并自动创建套件、提交拼接任务。
5. 成功后脚本把拼接图、诊断图和拼接质量 JSON（含逐帧/逐对指标）下载到 `data/selftest/` 并打开；失败时打印 `reason`、每对相邻帧的匹配指标，并下载诊断图与质量 JSON。
6. 加 `--process` 时，拼接成功后会继续提交板面处理任务，下载矫正图并打印板面质量与告警，可直接验证“拼接 → 提取矫正”链路。
7. 退出时关闭相机会话，采集帧保留。`--keep-session` 保留会话，`--no-browser` 不自动打开图片，`--help` 查看全部参数。

脚本不会自动把拼接图设为标准图；需要时再调用 `from-stitch`。

## 板面处理、标准模板与检测报告

### 板面处理任务

```text
POST /api/v1/kits/{kit_id}/processing-jobs
GET  /api/v1/processing-jobs/{job_id}
GET  /api/v1/jobs/{job_id}
```

创建请求二选一：

```json
{"image_id": "uuid"}
{"capture_ids": ["uuid", "uuid"]}
```

- `image_id` 必须是本套件图片列表中的图片；`capture_ids` 至少 2 帧，顺序即拍摄顺序。
- 多帧输入先拼接，再对拼接图提取/矫正板面；单张输入直接提取/矫正。
- 成功结果包含 `preparation_id`、`rectified_image_url`、来源图片/拼接图、板面质量与告警；
  输入为 `capture_ids` 时另有 `stitching_quality_report_url`，指向与拼接任务相同的质量 JSON。
- 矫正图按板面真实外轮廓保留形状（圆角、缺口、圆形等），默认紧裁到板面四边、板外像素填白；`board.quad` 只是矫正坐标系，`board.contour` 是真实轮廓。板内贴近板边、被分割误判成背景的深色元件（蜂鸣器、黑色接插件）会按四边形外侧估出的背景色补回；与背景同色的隔离柱、白色按键帽按缺口面积补回（单个缺口 ≤ 四边形面积 9%，圆形板按圆度排除），都不会被当成背景填掉。
- 矫正图和拼接图、诊断图分别登记；矫正图不追加到套件图片列表。
- 处理结果持久化在套件 `preparations.json`，可被标准模板冻结复用。

### 冻结标准模板

```text
POST /api/v1/kits/{kit_id}/standard-template
```

```json
{"preparation_id": "uuid"}
```

- 从板面处理结果生成带版本的 `standard_template`，并让标准图指向模板来源图。
- 冻结后套件状态变为 `annotating`；再次冻结同一套件版本号递增。
- 已发布（`ready`）的套件需先 `POST /kits/{kit_id}/unpublish` 才能冻结/更换模板。
- 重新上传/更换标准图会清空旧模板，避免检测继续使用失效坐标基准。
- 返回 `template`、`image` 和告警。来源图片已不在套件列表时返回 `standard_source_image_missing` 告警。

### 检测任务

```text
POST /api/v1/kits/{kit_id}/detection-jobs
GET  /api/v1/detection-jobs/{job_id}
GET  /api/v1/detection-jobs/{job_id}/report
GET  /api/v1/jobs/{job_id}
```

创建请求三选一：

```json
{"preparation_id": "uuid"}
{"image_id": "uuid"}
{"capture_ids": ["uuid", "uuid"]}
```

- 套件尚未冻结模板且没有旧标准图时返回 `409 kit_not_ready`。
- 检测先加载已冻结模板，再处理待测板；模板特征在进程内按模板 ID 缓存。
- 成功结果包含模板/准备/来源 ID、`rectified_image_url`、`stitched_image_url`、
  对齐图、叠加图、`report_file_id`/`report_url`、`evaluation` 与各阶段质量。
- 失败时保留阶段码 `normalize_reference_board_failed` /
  `normalize_moving_board_failed` / `normalize_alignment_failed`，
  `details.reason` 指明阶段，`details.quality` 给出完整指标和已生成产物 URL。
- 同一套件同一时间只允许一个检测任务：`data/kits/{kit_id}/detection.claim`
  由 `O_CREAT|O_EXCL` 抢占，任务进入终态即释放，跨进程有效；没有对应任务的陈旧
  标记超过 5 秒会在下次提交时清理。
- `POST /api/v1/jobs/{job_id}/cancel`：排队任务直接删除；运行中任务在阶段检查点
  收尾删除。取消和未知中断都不写检测记录；重启后遗留的检测任务同样直接删除。

### 检测记录

```text
GET /api/v1/kits/{kit_id}/detection-records?limit=20&offset=0
GET /api/v1/kits/{kit_id}/detection-records/{record_id}
```

- 每完成一次检测写一条记录到 `data/kits/{kit_id}/detection_records.json`；
  成功与业务失败都记，取消/中断不记，同一任务重复落盘按 `job_id` 更新。
- 列表只返回摘要（来源、模板、评估计数、告警数、`review_required`、错误）；
  详情额外返回当时的完整报告快照，失败记录 `report=null`。
- 删除：`DELETE .../detection-records/{record_id}` 删一条，不存在返回 404；
  `POST .../detection-records/bulk-delete` 传 `{"record_ids": [...]}` 或
  `{"all": true}`，个别 id 不存在放 `missing` 里不整批失败。
- 删除进回收站：记录连同任务 JSON 与 run 产物移到
  `data/trash/{kit_id}/{record_id}/`，超过 `PCB_TRASH_RETENTION_DAYS`（默认 7 天）
  在启动时与每次删除/还原后清理。回收站接口：`GET .../detection-records/trash`、
  `POST .../trash/{record_id}/restore`、`DELETE .../trash/{record_id}`、
  `DELETE .../trash`（清空）。
- 记录没有容量上限，由用户自行删除；删除不受发布锁定影响。
- 删除套件时其任务 JSON 直接删除，不保留归档；检测记录与 run 产物随套件目录一起
  物理删除。历史遗留的孤儿任务可用 `tools/cleanup_orphan_jobs.py` 清理（默认
  dry-run）。

### 检测报告

- 报告保存为 `data/kits/{kit_id}/detection/runs/{时间}_{任务短ID}/report/detection_report_*.json`，也通过 `report_url` 访问。
- 报告记录套件、模板版本、检测来源、各阶段质量、产物 URL 与告警。
- `evaluation.status=available` 时 `items` 给出逐框结论（`pass`/`shifted`/`changed`/
  `unknown`）、归一化互相关分数、180° 匹配分与偏移量；`scoring` 给出四维分数、
  缺陷列表与总分（口径见 `docs/plans/评分规则评审_20261111.md` 第 7 节）。
  出现 `unknown` 时 `scoring.score=null`，必须先人工复核。
- `evaluation.status=no_annotations`：没有 `confirmed` 标注可评估，先补齐标注。
  标注不在模板坐标系时 `reason=annotations_not_in_template_coordinates`。
- `evaluation.status=not_available`：评估被关闭，或模板没有矫正图；任务本身仍成功。
- `SolderJoint` 的逐框结论区分度不足，报告会带 `region_solder_joint_unreliable` 告警，
  界面应提示人工复核。

### 自动标注与人工微调

- `POST /api/v1/kits/{kit_id}/annotations/auto` 返回 `202` 与 `auto_annotation`
  任务，用 `GET /api/v1/jobs/{job_id}` 轮询；省略 `image_id` 时优先用冻结模板的
  矫正图，其次标准图。
- 新框写入 `data/kits/{kit_id}/annotations.json`，`source=detector`、
  `status=candidate`，保留模型 `confidence` 与 `class_id`；`component_name` 直接
  使用模型类别名，位号与参数留空。
- 合并规则：`confirmed` 永不覆盖；`rejected` 重跑不复活；默认只替换旧的
  `source=detector` 候选，`replace_existing_candidates=true` 时替换所有未确认候选。
- 人工微调走 `POST/PATCH/DELETE /annotations` 与 `POST /annotations/bulk-review`；
  坐标是相对 `image_id` 原图的归一化 `bbox_norm`，越界返回 `422 validation_error`。
- 模型不可用返回 `503 model_not_ready`；上传标准图时自动标注失败只给 warning，
  标准图本身仍保存成功。
- 推理默认 `imgsz=1920`、`conf=0.15`，可用 `PCB_DETECTOR_IMGSZ` /
  `PCB_DETECTOR_CONF` 覆盖；GPU 可用时自动走 CUDA。实测同一张 2707×1103 矫正图
  在 896/1280/1600/1920/2560 下分别出 7/11/42/69/163 个框，小元件漏检是
  整图推理的主要问题。阈值从 0.25 降到 0.15 后，红/绿/蓝板矫正图出框数
  分别为 6→15、94→120、26→45，新增框目视多数落在真实元件上；再降到 0.10
  开始出现重复框和偏移，降阈值救不了红板这类域偏移（见下方已知限制）。
- 权重、类别顺序、GPU 安装与尺寸对比见 `models/README.md`。

### 标准模板特征缓存

- 服务按 `(template_id, AlignOptions)` 缓存模板矫正图与 SIFT 特征；
  同一模板的多张待测图只计算一次特征。
- 缓存是进程内 LRU，默认 8 条，可用环境变量 `PCB_REFERENCE_CACHE_SIZE` 调整；
  进程重启后首次检测重新预热，命中情况通过 `reference_cache_hit` 返回。
- 重新冻结模板会生成新模板 ID，自然产生新缓存键；旧条目按最近最少使用淘汰。

### 手动测试全流程（不需要相机）

用 `tools/detection_selftest.py` 上传两张已有图片，跑“标准板处理 → 冻结模板 → 检测 → 报告”。
终端 1 启动后端：

```powershell
.\.venv\Scripts\python.exe -m backend.main
```

终端 2 指定两张同一块板的图运行自测：

```powershell
.\.venv\Scripts\python.exe tools\detection_selftest.py `
  --standard data\selftest\stitched_d1f26608.jpg `
  --moving data\selftest\stitched_d3a0c176.jpg
```

1. 脚本创建临时套件，待测图走 `POST /kits/{id}/images`（`detection_uploaded`），
   标准图走 `POST /kits/{id}/standard-image`；两者互不改写套件引用。
2. 提交标准图板面处理任务，轮询 `loading → preparing → saving → completed`。
3. 用 `preparation_id` 冻结标准模板，打印模板 ID 与版本，下载矫正图。
4. 提交检测任务并轮询，打印尺寸、`reference_cache_hit`、
   `matches/inliers/ratio/overlap/reprojection`、告警和报告路径。
5. 成功时把矫正图、对齐图、叠加图和报告 JSON 下载到 `data/selftest/` 并打开。
6. 默认结束删除临时套件；`--keep-kit` 保留，`--no-browser` 不自动打开图片，
   `--wait` 调整超时，`--help` 查看全部参数。

> 元件评估依赖套件里已有 `confirmed` 标注；未标注时报告 `evaluation.status=no_annotations`。

### 纯视觉模块用法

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
- 直接调用 `normalize_pair` 时每次都会重新提取标准板；检测任务改用
  `prepare_reference` + `normalize_with_prepared`，复用服务层缓存。

## 数据目录

```text
data/
├── kits/
│   └── {kit_id}/
│       ├── kit.json
│       ├── images.json
│       ├── annotations.json     # 后续标注切片写入
│       ├── preparations.json    # 板面处理结果（矫正图、板面几何、质量）
│       ├── detection_records.json  # 检测记录摘要（一次检测一条）
│       ├── model_results.json   # 模型结果快照索引（image_id → 文件与模型信息）
│       ├── detection.claim      # 检测互斥标记，任务结束即删除
│       ├── model_results/       # 模型原始输出叠加图，按图覆盖
│       ├── standard/
│       │   ├── uploads/         # 上传的标准原图 upload_{时间}_{短ID}.png|jpg
│       │   └── runs/
│       │       └── {时间}_{任务短ID}/
│       │           ├── stitched/    # 拼接图、拼接质量 JSON、失败诊断图
│       │           ├── processed/   # 矫正后的标准板面
│       │           └── run.json     # 本次任务输入、状态、结果摘要
│       └── detection/
│           └── runs/
│               └── {时间}_{任务短ID}/
│                   ├── stitched/    # 待测拼接图与拼接质量 JSON
│                   ├── processed/   # 待测矫正板、对齐图、叠加图
│                   ├── report/      # 检测报告 JSON
│                   └── run.json
├── camera/
│   └── sessions/
│       └── {时间}_{会话短ID}/
│           ├── session.json          # 设备、实际分辨率、状态、帧元数据
│           └── frames/
│               └── {序号}_{采集短ID}.jpg  # 每帧独立保存，JPEG 质量 95
├── jobs/
│   └── {job_id}.json                 # 异步任务状态、进度、结果或失败原因
├── trash/
│   └── {kit_id}/
│       └── {record_id}/              # 回收站：记录的 run 目录、任务、登记与元数据
│           ├── record.json
│           ├── job.json
│           ├── files.json            # 被摘除的 file_registry 登记项，还原时写回
│           ├── preparations.json
│           ├── meta.json             # 删除时间与原记录摘要
│           └── run/                  # 从套件目录移入的 run 产物
└── file_registry.json
logs/
└── backend.log
```

- `data/`、`logs/` 不进 Git。
- 每次拼接/处理/检测任务写一个 `runs/{时间}_{任务短ID}/` 目录，按类别分子目录；
  短 ID 即 `data/jobs/{job_id}.json` 的前 8 位，便于人工对照。
- 旧版目录（`kits/{kit}/images/`、`camera/sessions/{session_id}/captures/`）仍可读取。
- 存储文件名由后端生成 UUID 短号，不使用用户上传的文件名作为路径。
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
frontend/
├── src/                 # 前端同事的 Vue 3 + Vite 工程（已接入 /api/v1，检测页收尾中）
└── package.json
models/
├── README.md            # 权重放置规范与来源说明
└── checkpoint/          # 检测权重，Git LFS 跟踪（*.pt 等）
docs/
├── 前端接口文档.md        # 面向前端同事的唯一接口文档
└── ARCHITECTURE.md
tools/
├── run_tests.py                    # 统一测试入口，留存 data/test_runs 记录
├── stitching_selftest.py           # 手动拼接自测（相机）
├── detection_selftest.py           # 手动检测自测（不需要相机）
├── board_selftest.py               # 板面提取/矫正自测
├── product_flow_selftest.py        # 真实 HTTP 单图全流程自测（拼接需显式 --sessions）
├── eval_generalization_selftest.py # 多板型泛化对比（网格标注）
├── stage_c_selftest.py             # 两条输入路径一致性
└── detector_smoke.py               # 权重加载冒烟检查
```

其余开发记录（`DEVELOPMENT_LOG.md`、`TODO.md`、交接说明、计划文档）只保留在本机，
已被 `.gitignore` 排除，不进仓库。

## 已知限制

- 自动标注已接入现成权重（默认 14 类元件模型，YOLOv8n 微调，3.1M 参数），没有位号，
  小元件仍会漏检；`region_category_pass_scores` 尚未按新类别重新标定，评估阈值统一
  走 `region_pass_score`（0.63，2026-10-30 阈值分布实测标定）。切片推理未做；
  标注画布（增删框、拖动/缩放、确认）由前端同事的 Vue 工程负责。
- 后端默认不托管静态文件；`frontend/src` 的 Vue 工程需独立 `npm run dev`，
  需要同源托管构建产物时用 `PCB_FRONTEND_DIR` 指向它（未设置或目录不存在则不挂载）。
  联调时的跨域白名单只覆盖 `127.0.0.1` / `localhost`。
- 拼接质量门槛已用 18 组真实 PCB 采集会话复调（15 组通过），但样本仍只有两块板；
  换板、换镜头或改变拍摄距离后需重新验证。
- 任务默认由单工作线程串行执行（`PCB_JOB_WORKER_COUNT`，默认 1，多线程未实测）；
  没有优先级调度；取消运行中任务只在阶段检查点生效（`detect_prepared` 内部无法打断），
  真实生效延迟待真实相机实测。
- “拍全 PCB”不能仅凭拼接自动保证；当前依赖质量门槛、拼接结果预览和人工确认。
- 相机采集只支持当前机器的普通 UVC 摄像头；不保证所有相机都支持分辨率、曝光/对焦锁定。
- 不要再以 640×480 采集拼接素材：16:9 相机可能非等比压缩画面，导致拼接结果纵向拉长；后端默认请求 1280×720，必要时用 `PCB_CAMERA_WIDTH`/`PCB_CAMERA_HEIGHT` 覆盖。
- OpenCV 不提供设备友好名称，`name` 返回 `null`，不伪造设备名。
- 没有 BOM 解析；标注的 `bom_match` 字段保留但始终为空，不伪造位号匹配。
- 检测报告已接入元件评估（归一化互相关 + 分类别阈值），但 `SolderJoint` 在跨板上
  区分度不足，结论会要求人工复核；评估结果强依赖标准模板的对齐质量。
- 标准图缓存是进程内内存，重启或超出容量后需重新预热；多进程部署时每个进程各有一份。
- 板面提取要求图片保留板外背景；已是紧裁板面图会提取失败。当前需上传/拍摄带背景的图片，检测的坐标基准来自冻结的标准模板。
- 板面分割依赖饱和度/亮度差异；背景与板面颜色相近、或少见的多材质反光仍可能让轮廓局部内缩，需结合 `board.contour` 与告警人工确认。
- 旧的四类权重（`YoloV12-Medium-160-FineTuned.pt`，已从仓库移除）存在明显的板色域偏移：同一阈值下
  绿板 120 框、蓝板 27/34、红板 1/6，红板基本检测不出；这不是分辨率问题，降阈值只会
  增加重复框和错位。默认权重已换成 14 类元件模型，新模型的板型泛化**尚未按同样方法重测**，
  换新板型前先跑 `tools/eval_generalization_selftest.py` 数框。
- 旧 PyQt 代码保留用于参考，不得被新 API 导入。
