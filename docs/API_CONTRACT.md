# API 实现口径与契约补充

本文不替代《后端接口规范与前后端联调契约》（下称“主契约”），只记录**已实现部分的具体口径**以及主契约未写明、需要前后端共同遵守的细节。字段冲突时以主契约为准；本文新增的约定需要前端同步确认。

- Base URL：`http://127.0.0.1:8765`
- Prefix：`/api/v1`
- OpenAPI：`GET /openapi.json`
- Swagger UI：已禁用（默认页面依赖 CDN，与离线要求冲突）
- 简易前端：`frontend/mvp` 存在时挂到 `/`（`PCB_FRONTEND_DIR` 可改），
  与 API 同源；路由优先于静态目录，`/api/v1/*` 不受影响

## 1. 通用响应

### 成功

单项：

```json
{"data": {}, "request_id": "uuid"}
```

列表：

```json
{"data": [], "meta": {"total": 0, "limit": 50, "offset": 0}, "request_id": "uuid"}
```

- `request_id` 同时出现在响应体和 `X-Request-ID` 响应头。
- 列表默认 `limit=50`、最大 `100`，`offset>=0`。
- 时间使用带本机时区的 ISO 8601，精确到微秒。

### 错误

```json
{
  "error": {
    "code": "kit_not_found",
    "message": "未找到该套件",
    "details": {},
    "request_id": "uuid"
  }
}
```

参数校验失败固定返回 `422 validation_error`，`details.errors` 为：

```json
{
  "errors": [
    {"loc": ["body", "name"], "msg": "...", "type": "value_error"}
  ]
}
```

未预期异常只返回 `500 internal_error`，堆栈只写日志。

## 2. 已实现接口

| 方法 | 路径 | 状态码 | 说明 |
|---|---|---|---|
| GET | `/api/v1/health` | 200 | 进程存活 |
| GET | `/api/v1/system/capabilities` | 200 | 真实环境与依赖自检 |
| GET | `/api/v1/kits` | 200 | 列表/分页/筛选/搜索 |
| POST | `/api/v1/kits` | 201 | 创建套件 |
| GET | `/api/v1/kits/{kit_id}` | 200 | 详情 |
| PATCH | `/api/v1/kits/{kit_id}` | 200 | 修改名称/描述/检查项 |
| DELETE | `/api/v1/kits/{kit_id}` | 200 | 删除套件及其数据；存在排队/运行中任务时 409 |
| POST | `/api/v1/kits/{kit_id}/standard-image` | 201 | 上传标准图 |
| POST | `/api/v1/kits/{kit_id}/images` | 201 | 上传待测图（新增） |
| GET | `/api/v1/kits/{kit_id}/images` | 200 | 图片列表 |
| GET | `/api/v1/files/{file_id}` | 200 | 访问登记文件 |
| GET | `/api/v1/camera/devices` | 200 | 枚举可用相机 |
| POST | `/api/v1/camera/sessions` | 201 | 打开采集会话 |
| GET | `/api/v1/camera/sessions/{session_id}` | 200 | 会话状态 |
| POST | `/api/v1/camera/sessions/{session_id}/captures` | 201 | 拍一帧 |
| GET | `/api/v1/camera/sessions/{session_id}/captures` | 200 | 帧列表 |
| DELETE | `/api/v1/camera/sessions/{session_id}/captures/{capture_id}` | 200 | 删除单帧 |
| GET | `/api/v1/camera/sessions/{session_id}/preview` | 200 | 原始 JPEG 预览（新增） |
| DELETE | `/api/v1/camera/sessions/{session_id}` | 200 | 关闭会话 |
| GET | `/api/v1/jobs` | 200 | 任务列表（新增） |
| GET | `/api/v1/jobs/{job_id}` | 200 | 通用任务查询 |
| POST | `/api/v1/jobs/{job_id}/cancel` | 200 | 取消排队中的任务（新增） |
| POST | `/api/v1/kits/{kit_id}/stitching-jobs` | 202 | 创建异步拼接任务 |
| GET | `/api/v1/stitching-jobs/{job_id}` | 200 | 查询拼接任务 |
| POST | `/api/v1/kits/{kit_id}/standard-image/from-stitch` | 201 | 把成功拼接图设为标准图 |
| POST | `/api/v1/kits/{kit_id}/processing-jobs` | 202 | 创建异步板面处理任务 |
| GET | `/api/v1/processing-jobs/{job_id}` | 200 | 查询板面处理任务 |
| POST | `/api/v1/kits/{kit_id}/standard-template` | 201 | 从板面处理结果冻结标准模板 |
| POST | `/api/v1/kits/{kit_id}/detection-jobs` | 202 | 创建异步检测任务 |
| GET | `/api/v1/detection-jobs/{job_id}` | 200 | 查询检测任务 |
| GET | `/api/v1/detection-jobs/{job_id}/report` | 200 | 读取检测报告 JSON |
| POST | `/api/v1/kits/{kit_id}/annotations/auto` | 202 | 创建异步自动标注任务（新增） |
| GET | `/api/v1/kits/{kit_id}/annotations` | 200 | 标注列表（支持 image_id/status/source 过滤） |
| POST | `/api/v1/kits/{kit_id}/annotations` | 201 | 人工新增标注 |
| PATCH | `/api/v1/kits/{kit_id}/annotations/{annotation_id}` | 200 | 部分更新标注 |
| DELETE | `/api/v1/kits/{kit_id}/annotations/{annotation_id}` | 200 | 删除标注 |
| POST | `/api/v1/kits/{kit_id}/annotations/bulk-review` | 200 | 批量确认/拒绝/待复核 |

### 系统能力自检

`GET /api/v1/system/capabilities` 按当前进程真实探测，示例：

```json
{
  "data": {
    "offline_mode": true,
    "detector": {"status": "not_ready", "reason_code": "weights_missing", "message": "未找到本地模型权重"},
    "camera": {"status": "available", "reason_code": null, "message": "检测到 1 个摄像头设备", "device_count": 1},
    "stitching": {"status": "available", "reason_code": null, "message": "拼接模块可用"},
    "checks": {
      "assembly": "not_ready",
      "orientation": "not_ready",
      "solder": "not_ready",
      "cleanliness": "not_ready"
    },
    "runtime": {
      "python_version": "3.11.9",
      "torch_available": false,
      "torch_cuda_available": false,
      "cuda_runtime": null,
      "gpu_name": null
    },
    "dependencies": {
      "requirements_file": "backend/requirements.txt",
      "status": "ok",
      "checked": 11,
      "issues": [],
      "message": null
    }
  },
  "request_id": "uuid"
}
```

- 状态值：`available`、`not_ready`、`failed`、`disabled`。
- `dependencies` 是主契约之外的新增字段：逐项比较 `backend/requirements.txt` 中的
  `package==version` 与 `importlib.metadata` 报告的实际版本；问题项 `code` 为
  `missing` 或 `version_mismatch`。清单不可读或无固定版本条目时 `status=unavailable`。
- 探测失败只影响对应字段的 `status`，接口本身仍返回 `200`；异常细节只写日志。

## 3. 具体模型

### Health

```json
{"data": {"status": "ok", "app_version": "0.1.0"}, "request_id": "uuid"}
```

### KitSummary（列表项）

```json
{
  "id": "uuid",
  "name": "八路抢答器",
  "description": "",
  "status": "draft",
  "standard_image": null,
  "standard_template": null,
  "bom": null,
  "annotation_summary": {
    "total": 0,
    "confirmed": 0,
    "candidate": 0,
    "needs_review": 0,
    "rejected": 0
  },
  "created_at": "2026-10-20T10:00:00.000000+08:00",
  "updated_at": "2026-10-20T10:00:00.000000+08:00"
}
```

`annotation_summary` 由 `annotations.json` 实时统计；`total` 包含所有状态，四个分类只统计对应状态。

`standard_template` 是冻结后的模板记录：`id`、`version`、`preparation_id`、
`source_image_id`、`rectified_image_id`、`rectified_image_url`、`board`、`options`、
`created_at`。尚未冻结时为 `null`。重新上传/更换标准图会清空该字段。

### KitDetail（创建/详情/修改）

在 `KitSummary` 基础上增加：

```json
{
  "enabled_checks": {
    "assembly": true,
    "orientation": false,
    "solder": false,
    "cleanliness": false
  },
  "images_count": 1,
  "publish_check": {
    "publishable": false,
    "blocking_issues": [
      {"code": "no_confirmed_annotations", "message": "至少需要一个已确认的元器件标注"}
    ],
    "warnings": []
  }
}
```

`publish_check` 当前规则：

- `standard_image_missing`：没有标准图
- `no_confirmed_annotations`：没有 `confirmed` 标注
- `duplicate_reference_designator`：已确认标注位号重复（空位号不算重复）
- `invalid_bbox`：已确认标注坐标非法
- `unconfirmed_candidates`：仅 warning

### BomSummary

BOM 接口尚未实现。当前所有套件的 `bom` 均为 `null`。后续结构：

```json
{
  "bom_id": "uuid",
  "filename": "bom.csv",
  "status": "parsed",
  "items_count": 42,
  "matched_columns": {
    "reference_designator": "位号",
    "component_name": "元件名称",
    "value": null,
    "model": null
  },
  "warnings": []
}
```

### ImageAsset

```json
{
  "id": "uuid",
  "kind": "standard_uploaded",
  "original_filename": "pcb.png",
  "content_type": "image/png",
  "width": 2048,
  "height": 1824,
  "relative_url": "/api/v1/files/uuid",
  "created_at": "2026-10-20T10:00:00.000000+08:00"
}
```

- `id` 即文件访问用的 `file_id`。
- 实际格式由解码结果决定，`content_type` 只可能是 `image/jpeg` 或 `image/png`。
- `original_filename` 已去除路径、不可打印字符并截断到 255 字符，仅用于展示。

## 4. 套件接口细节

### 创建

请求只允许 `name`、`description`，未知字段返回 422。

- `name` 去首尾空格后长度 1–100
- `description` 默认空字符串；显式 `null` 返回 422
- 初始 `status=draft`

### 列表

Query：`limit`、`offset`、`status`、`q`。

- `status` 仅接受 `draft`、`annotating`、`ready`、`archived`
- `q` 对 `name` 做不区分大小写的包含匹配；空白字符串视为不过滤
- 固定按 `created_at` 降序、`id` 兜底排序；当前不开放自定义排序字段

### 修改

只允许 `name`、`description`、`enabled_checks`，未知字段或显式 `null` 返回 422。

`enabled_checks` 支持部分更新，未提交的检查项保持原值。

### 删除

成功 `200`：

```json
{"data": {"deleted": true, "kit_id": "uuid"}, "request_id": "uuid"}
```

删除套件目录、图片文件和文件登记记录。删除时尚未检查运行中的拼接任务，
因此当前没有 `kit_has_running_jobs` 检查。

## 5. 标准图上传

`multipart/form-data`：

- `file`：必填
- `auto_annotate`：可选，默认 `true`

成功 `201`：

```json
{
  "data": {
    "image": { "id": "uuid", "kind": "standard_uploaded", "...": "..." },
    "annotation_job": {"job_id": "uuid", "status": "queued", "deduplicated": false},
    "warnings": []
  },
  "request_id": "uuid"
}
```

实现约定：

- 只接受可真实解码的 JPEG/PNG；声明类型与扩展名只作参考。
- 默认上限 20 MB、8000 万像素；超限分别返回 `413 file_too_large`、`422 image_decode_failed`。
- `auto_annotate=true` 时标准图保存成功后创建 `auto_annotation` 任务，用
  `annotation_job` 返回；任务通过通用 `GET /api/v1/jobs/{job_id}` 轮询。
- 检测模型不可用时标准图仍保存成功，此时 `annotation_job=null`，
  `warnings` 含 `model_not_ready`，不创建假任务或假框；可稍后调用
  `POST /kits/{kit_id}/annotations/auto` 重试。
- 允许重新上传标准图：旧图片保留并可访问，`standard_image` 切换到新图，
  `standard_template` 清空，状态变为 `annotating`。旧标注仍绑定旧 `image_id`/旧模板，需重新标注。
- `GET .../annotations` 支持可选 `image_id` 过滤（见第 11 节），前端按图片取标注时直接传。

### 待测图上传（新增）

`POST /api/v1/kits/{kit_id}/images`，multipart 字段 `file`，返回 `201`：

```json
{
  "data": {
    "image": {
      "id": "uuid",
      "kind": "detection_uploaded",
      "original_filename": "board.png",
      "content_type": "image/png",
      "width": 1280,
      "height": 720,
      "relative_url": "/api/v1/files/uuid",
      "created_at": "..."
    }
  },
  "request_id": "uuid"
}
```

- 校验与标准图上传一致：真实解码 JPEG/PNG，受 `max_upload_bytes` / `max_image_pixels` 限制。
- 文件落在 `kits/{kit_id}/detection/uploads/`，登记后追加到 `images.json`。
- **不修改** `kit.standard_image` 与 `kit.standard_template`；登记失败时回滚文件、文件登记与图片记录。
- 返回的 `image_id` 可直接用于 `processing-jobs` 与 `detection-jobs` 的 `image_id` 入参。
- 待测上传图不能作为标准模板来源（见标准模板小节）。

## 6. 图片列表与文件访问

`GET /api/v1/kits/{kit_id}/images?limit=&offset=` 按上传顺序返回 `ImageAsset`。

`GET /api/v1/files/{file_id}`：

- 只接受 UUID；非法 UUID 返回 `422 validation_error`
- 未登记或磁盘文件不存在返回 `404 file_not_found`
- `Content-Type` 使用实际图片类型，禁止目录穿越
- 返回 `Cache-Control: private, max-age=3600`、`X-Content-Type-Options: nosniff`
- 不向前端暴露本机绝对路径

## 7. 相机采集

设备：

```json
{"data":[{"index":0,"name":null,"available":true,"backend":"opencv"}],"request_id":"uuid"}
```

- OpenCV 不提供设备友好名称，`name` 为 `null`，不伪造名称。
- 当前探测 `index=0..3`；设备索引不固定，必须按设备列表和实际首帧判断。本机自测使用的电子显微镜是 `index=1`（`name=null`）。
- 设备被占用时不出现在新会话可用列表里，打开会返回 `503 camera_unavailable`。

打开会话请求：

```json
{"device_index":0,"width":1280,"height":720}
```

- `width`/`height` 必须同时提供或同时为 `null`；只是请求值，响应里的 `actual_width`/`actual_height` 是实际首帧尺寸。
- 两者都省略时，后端默认请求 `1280×720`（16:9），避免部分相机在 `640×480`（4:3）下把 16:9 画面非等比压缩，导致采集和拼接结果纵向拉长。可用环境变量 `PCB_CAMERA_WIDTH` / `PCB_CAMERA_HEIGHT` 覆盖默认值。
- 打开时优先请求 `MJPG` 像素格式和 30 FPS（`PCB_CAMERA_FPS` 可覆盖目标帧率，`PCB_CAMERA_FOURCC` 可改格式或设为空字符串禁用）。MJPG 能显著降低 USB2 带宽占用，是 720p/1080p 高帧率的前提；驱动仍可能拒绝请求，需以响应字段为准。
- 同设备同时只允许一个会话；打开失败或被占用返回 `503 camera_unavailable`，`details.reason` 为 `open_failed` 或 `busy`。

会话响应（新增 `requested_width`/`requested_height`，旧会话可能为 `null`）：

```json
{
  "session_id":"uuid",
  "status":"open",
  "device_index":0,
  "requested_width":1280,
  "requested_height":720,
  "actual_width":1280,
  "actual_height":720,
  "fps":30.0,
  "fourcc":"MJPG",
  "read_fps":28.6,
  "capture_count":0,
  "created_at":"2026-10-20T03:25:14.737891-04:00",
  "closed_at":null,
  "last_error":null
}
```

- `fps`：驱动回读的名义帧率；`fourcc`：实际像素格式；两者在旧会话中可能为 `null`。
- `read_fps`：抓帧线程启动以来的平均实际读取帧率；会话刚打开、采样不足 0.2 秒时为 `null`，会话关闭后不再返回。
- 只有 `read_fps` 能反映“相机实际能跑多快”；预览页帧率还受前端轮询间隔和 JPEG 编码影响。

拍摄请求：`{"label":"top_left"}`，`label` 可省略，最长 80 字符。响应：

```json
{
  "capture_id":"uuid",
  "image":{
    "id":"uuid","kind":"camera_capture","original_filename":"capture_001.jpg",
    "content_type":"image/jpeg","width":1280,"height":720,
    "relative_url":"/api/v1/files/uuid","created_at":"..."
  },
  "sequence":1,
  "label":"top_left"
}
```

- 每帧独立写盘，不覆盖旧帧；存储为 JPEG（质量 95）。
- `GET /captures` 返回 `data` 数组，按拍摄顺序排列，无 `meta`。
- 关闭会话幂等；关闭后拍摄/预览返回 `409 camera_session_closed`。
- 连续读帧失败达到阈值时，会话自动转 `closed`，`last_error` 记录原因。
- 进程重启后，遗留 `open` 会话转 `closed`，`last_error=server_restarted`；已拍帧仍可通过列表和文件接口读取。

### 删除单帧

```text
DELETE /api/v1/camera/sessions/{session_id}/captures/{capture_id}
```

```json
{"data": {"deleted": true, "capture_id": "uuid"}, "request_id": "uuid"}
```

- 打开中或已关闭的会话都可以删除；删除后同时移除元数据、文件登记和 JPEG 文件。
- 剩余帧按原顺序重新编号 `sequence=1..N`；后续新拍摄从 `N+1` 继续，不保留空洞。
- 被删除帧的 `image.original_filename` 不重命名，仅展示用；新的 `sequence` 以列表返回为准。
- 未知会话返回 `404 camera_session_not_found`；会话存在但帧不存在返回 `404 file_not_found`；非法 UUID 返回 `422 validation_error`。
- 删除正在被 `queued`/`running` 拼接任务引用的帧，不会回滚任务，但任务加载帧时会以 `stitching_failed`、`details.reason=capture_missing` 失败。

### 预览（主契约缺失，需前端同步）

```text
GET /api/v1/camera/sessions/{session_id}/preview?width=960
```

- 成功返回原始 `image/jpeg`，不是 JSON 包裹。
- `Cache-Control: no-store`；建议前端约 15 FPS（66 ms）轮询，并在 `img.onload` 后再发下一次请求，避免请求堆积。
- `width` 可选，160–1920，只缩小不放大。
- 关闭后返回 `409 camera_session_closed`；暂无画面返回 `503 camera_unavailable`。

## 8. 拼接任务

### 创建

```text
POST /api/v1/kits/{kit_id}/stitching-jobs
```

```json
{"capture_ids": ["uuid", "uuid"], "set_as_standard": false}
```

- `capture_ids` 顺序即拍摄顺序；相邻拍摄必须在空间上连续且有重叠。引擎会额外补配预测重叠
  ≥15% 的非相邻帧对，额外帧对失败只丢弃该边，不影响相邻帧的门槛。
- 至少 2 张，最多 `PCB_MAX_CAPTURE_FRAMES` 张（默认 500，板面处理与检测任务共用该上限）；
  少于 2 张返回 `422 stitching_insufficient_images`，`details` 为 `{"provided": 1, "minimum": 2}`；
  超过上限返回 `422 capture_limit_exceeded`，`details` 为 `{"provided": 501, "maximum": 500}`。
- 重复的 `capture_id` 返回 `422 validation_error`，`details.duplicates` 列出重复值。
- 非 UUID 或不属于任何采集会话的 `capture_id` 返回 `422 validation_error`。
- 套件不存在返回 `404 kit_not_found`；套件存在于 `draft`/`annotating`/`ready` 均可创建任务。
- `set_as_standard` 可选，默认 `false`。

成功 `202`：

```json
{
  "data": {"job_id": "uuid", "status": "queued", "deduplicated": false},
  "request_id": "uuid"
}
```

### 创建幂等（去重）

所有创建任务接口（拼接、板面处理、检测、自动标注）共用同一条规则：

- 同套件、同任务类型、`payload` 完全相同，且已有任务仍处于 `queued`/`running` 时，
  不再新建任务，直接返回已有任务的 `job_id`/`status`，并把 `deduplicated` 置为 `true`。
- 任务进入终态（`succeeded`/`failed`/`cancelled`）后可重新提交，会创建新任务。
- `payload` 按字段比较：`capture_ids` 顺序不同视为不同请求（拍摄顺序有意义）。
- 检查与落盘在同一把锁内完成，并发重复提交不会各建一个任务。
- `annotation_job`（上传标准图/拼接图设为标准图时自动创建）同样适用。

### 查询

```text
GET /api/v1/stitching-jobs/{job_id}
GET /api/v1/jobs/{job_id}
```

两个接口返回相同结构；后者是通用任务入口，路径不存在或任务不存在均返回 `404 job_not_found`。

```json
{
  "data": {
    "id": "uuid",
    "type": "stitching",
    "status": "running",
    "progress": 0.2,
    "stage": "matching",
    "message": "正在配准相邻帧",
    "result": null,
    "error": null
  },
  "request_id": "uuid"
}
```

- `status`：`queued`、`running`、`succeeded`、`failed`、`cancelled`。排队中的任务可取消（见下节）。
- `progress` 为 0–1；`stage` 依次为 `queued`、`loading`、`matching`、`saving`、`completed` / `failed`；取消后 `stage=cancelled`。
- 任务串行执行（默认 1 个工作线程），建议前端每 500 ms 左右轮询一次。
- 任务持久化在 `data/jobs/{job_id}.json`。服务重启后，遗留 `queued`/`running` 统一变为 `failed`，`error.code=job_interrupted`，需重新提交。

### 任务列表

```text
GET /api/v1/jobs?kit_id={uuid}&type={type}&status={status}&limit=50&offset=0
```

- 全部参数可选。`type` 取值 `stitching`、`processing`、`detection`、`auto_annotation`，其他值返回 `422`；
  `status` 取值同任务状态枚举；`kit_id` 非 UUID 返回 `422 validation_error`。
- 按 `created_at` 倒序，同一时间戳用 `id` 兜底；`limit` 默认 50、范围 1–100，`offset` ≥ 0。
- 列表项不含 `result`，`error` 只保留 `code`/`message`（`details` 为空对象），
  需要图像链接、报告或失败细节时再调 `GET /api/v1/jobs/{job_id}`：

```json
{
  "data": [
    {
      "id": "uuid",
      "type": "detection",
      "status": "running",
      "progress": 0.4,
      "stage": "matching",
      "message": "标准板与待测板对齐",
      "kit_id": "uuid",
      "created_at": "2026-10-25T20:00:00.000000+08:00",
      "updated_at": "2026-10-25T20:00:05.000000+08:00",
      "error": null
    }
  ],
  "meta": {"total": 1, "limit": 50, "offset": 0},
  "request_id": "uuid"
}
```

### 取消任务

```text
POST /api/v1/jobs/{job_id}/cancel
```

- `queued` → `cancelled`，返回与查询接口相同结构的 `JobData`；任务不会真正开始执行。
  工作线程从队列取出时会再检查一次状态，已取消则直接跳过。
- 已取消的任务重复取消按幂等处理，仍返回 `200` 与 `cancelled` 状态。
- `running` 或已进入终态（`succeeded`/`failed`）的任务返回 `409 job_not_cancellable`，原因是当前实现不做执行中中断。
- 任务不存在返回 `404 job_not_found`。

### 删除套件的前置检查

`DELETE /api/v1/kits/{kit_id}` 在该套件存在 `queued` 或 `running` 任务时返回 `409 kit_has_running_jobs`：

```json
{
  "error": {
    "code": "kit_has_running_jobs",
    "message": "套件存在排队或运行中的任务，请等待完成或取消后再删除",
    "details": {"count": 2, "jobs": [{"job_id": "uuid", "type": "detection", "status": "running"}]},
    "request_id": "uuid"
  }
}
```

`details.jobs` 最多列出 5 条，`details.count` 是实际数量。先取消排队任务或等运行任务结束即可删除。


成功时：

```json
{
  "status": "succeeded",
  "progress": 1.0,
  "stage": "completed",
  "message": "拼接完成",
  "result": {
    "image_id": "uuid",
    "width": 2310,
    "height": 1740,
    "relative_url": "/api/v1/files/uuid",
    "quality": {
      "passed": true,
      "review_required": false,
      "score": null,
      "warnings": []
    },
    "diagnostic_image_url": "/api/v1/files/uuid",
    "quality_report_url": "/api/v1/files/uuid"
  },
  "error": null
}
```

- `quality.warnings` 每条带 `stage`：拼接算法告警为 `stitching`，
  `set_as_standard` 失败产生的告警为 `saving`。
- 拼接图追加到套件图片列表，`ImageAsset.kind=standard_stitched`。
- 诊断图是可访问的登记文件，但不加入 `images.json`，因此不会出现在套件图片列表中。
- `quality_report_url` 是落盘的拼接质量 JSON（任务目录下的 `stitched/stitching_quality_*.json`），不进入套件图片列表；
  无论成功或失败都会写出，内容包含 `capture_ids`、本次生效的 `options`、逐帧清晰度/亮度、
  逐对 `matches`/`inliers`/`inlier_ratio`/`overlap_ratio`/`overlap_correlation`/`reprojection_error`
  和失败原因，便于人工记录与复调阈值。写盘失败时该字段为 `null`，不影响拼接结果。
  另外包含帧对图 `pair_graph`（`edges`：`a`/`b`/`adjacent`/`ok`/`matches`/`inliers`/`inlier_ratio`/
  `overlap_ratio`/`weight`/`tree`/`mutual_ratio`/`ambiguity_ratio`/`cycle_residual_px`/
  `cycle_count`/`reason_code`/`predicted_overlap_ratio`，以及 `tree_edges`）
  和非树边闭环残差 `chain_residuals`（`a`/`b`/`residual_px`/`inliers`，按残差降序）。
  `mutual_ratio` 是内点抽样对完整特征集做反向匹配的互查率；`ambiguity_ratio` 是
  第二候选距离小于最佳 1.6 倍的内点比例；`cycle_residual_px`/`cycle_count` 是该边
  所在三角形环的最大闭合残差与环数。这些指标目前只记录、不改变拼接选路。
- `quality.score` 固定为 `null`，当前没有经验证的质量评分方法；`warnings` 目前可能包含 `duplicate_capture`、`exposure_difference`、`weak_pair`、`chain_drift`、`low_coverage`、`downscaled_output`、`set_standard_failed`。
  `weak_pair` 表示某个相邻帧对（或参与定位的树边）内点少于 40，拍摄重叠偏弱，
  该处接缝可能错位；它只是告警，不改变拼接是否成功。
  `chain_drift` 表示某个非树边的帧对变换与生成树预测相差超过 `max_loop_residual`（默认 8px），
  拼接结果可能错位；它只是告警，不改变拼接是否成功。
- `set_as_standard=true` 但切换标准图失败时，任务仍为 `succeeded`，`warnings` 增加 `set_standard_failed`，可改用 `from-stitch` 重试。

失败时：

```json
{
  "status": "failed",
  "progress": 1.0,
  "stage": "failed",
  "message": "第 1 张与第 2 张特征匹配不足",
  "result": null,
  "error": {
    "code": "stitching_failed",
    "message": "第 1 张与第 2 张特征匹配不足",
    "details": {
      "reason": "feature_insufficient",
      "quality": {
        "passed": false,
        "score": null,
        "warnings": [],
        "coverage_ratio": null,
        "failure_code": "stitching_failed",
        "failure_reason": "feature_insufficient",
        "failure_message": "...",
        "frames": [],
        "pairs": []
      },
      "diagnostic_image_url": "/api/v1/files/uuid",
      "quality_report_url": "/api/v1/files/uuid"
    }
  }
}
```

- `details.reason` 取值：`blur`、`exposure_mismatch`、`feature_insufficient`、`overlap_insufficient`、`overlap_mismatch`、`geometry_inconsistent`、`homography_failed`、`output_too_large`、`invalid_frame`、`capture_decode_failed`、`capture_missing`、`kit_deleted`。
- `details.quality` 含每帧清晰度/亮度、每对匹配数/内点数/内点比例/重叠率/重叠区纹理相关性（`overlap_correlation`）/重投影误差，供前端提示补拍。
- 失败任务不会产生 `result`，也不会生成拼接图资产；诊断图仍可访问。
- `error.code` 直接返回 HTTP 的只有创建请求的 `stitching_insufficient_images`。`stitching_failed`、`job_interrupted` 是任务状态里的错误码，不是 HTTP 响应错误。

### 设为标准图

```text
POST /api/v1/kits/{kit_id}/standard-image/from-stitch
```

```json
{"image_id": "uuid", "auto_annotate": true}
```

- 只接受“本套件中已成功拼接任务产出的图片”；其他图片返回 `422 image_quality_rejected`。
- 成功 `201`，响应与标准图上传相同：`image.kind=standard_stitched`。
- `auto_annotate=true`（默认）时创建 `auto_annotation` 任务并返回 `annotation_job`；
  检测模型不可用时 `annotation_job=null`，`warnings` 含 `model_not_ready`，不创建假任务。
- 幂等：重复调用同一张成功拼接图仍返回 `201`。
- 切换后套件状态为 `annotating`（`draft`/`ready` 均如此），并清空旧 `standard_template`；
  需要重新走“板面处理 → 冻结标准模板”。

### 前端注意

1. 拍摄时必须给用户明确的蛇形/连续路径引导，并保证相邻视野重叠；引擎不会自动重排帧。
2. 质量门槛只能证明帧之间能稳定配准，不能证明 PCB 已拍全；必须展示拼接结果让人工确认，必要时补拍。
3. 拼接任务耗时取决于帧数和分辨率，不要把创建任务当作同步上传处理。

## 9. 板面处理与标准模板

### 创建板面处理任务

```text
POST /api/v1/kits/{kit_id}/processing-jobs
```

请求二选一：

```json
{"image_id": "uuid"}
{"capture_ids": ["uuid", "uuid"]}
```

- `capture_ids` 至少 2 帧，顺序即拍摄顺序；多帧先拼接，再提取/矫正板面。
- `image_id` 必须是本套件图片列表中的图片；不存在或属于其他套件返回 `404 file_not_found`。
- 同时提供或都不提供返回 `422 validation_error`。
- 成功返回 `202`：`{"data": {"job_id": "uuid", "status": "queued", "deduplicated": false}}`，
  去重规则见第 8 节。

### 查询板面处理任务

```text
GET /api/v1/processing-jobs/{job_id}
GET /api/v1/jobs/{job_id}
```

- 任务 `type=processing`；`stage` 依次为 `queued`、`loading`、
  `stitching`（多帧输入时）、`preparing`、`saving`、`completed` / `failed`。
- 轮询、持久化与重启中断规则同拼接任务。

成功结果：

```json
{
  "preparation_id": "uuid",
  "source_image_id": "uuid",
  "source_image_url": "/api/v1/files/uuid",
  "rectified_image_id": "uuid",
  "rectified_image_url": "/api/v1/files/uuid",
  "stitched_image_id": null,
  "stitched_image_url": null,
  "diagnostic_image_url": null,
  "stitching_quality_report_url": null,
  "width": 718,
  "height": 519,
  "board": {
    "quad": [],
    "contour": [],
    "bbox": [],
    "angle": 0.0,
    "homography": [],
    "quality": {}
  },
  "quality": {
    "passed": true,
    "review_required": false,
    "warnings": [],
    "board": {},
    "stitching": null
  }
}
```

`quality.stitching`（输入为 `capture_ids` 时非空）与拼接任务结果同结构，
同样带 `review_required`；任一需要复核时，板面处理结果的 `review_required` 也为 `true`。
`quality.warnings` 每条带 `stage=preparation`，`quality.stitching.warnings` 带
`stage=stitching`。

- 矫正图、拼接图、诊断图均单独登记；矫正图不追加到 `images.json`。
- 输入为 `capture_ids` 时，`stitching_quality_report_url` 指向本次拼接落盘的质量 JSON，
  结构与拼接任务的 `quality_report_url` 相同；输入为 `image_id` 时为 `null`。
- 处理记录追加到 `preparations.json`，可通过 `preparation_id` 冻结模板或直接检测。
- 标准板处理无需事先有标准图；`preparation_id` 不能作为处理任务输入。
- 失败码：标准板提取失败为 `processing_board_failed`，阶段 `preparing`；
  拼接、保存、输入文件错误沿用 `stitching_failed` / `file_not_found` / `validation_error`。

### 冻结标准模板

```text
POST /api/v1/kits/{kit_id}/standard-template
```

```json
{"preparation_id": "uuid"}
```

- `preparation_id` 必须属于该套件，否则 `404 preparation_not_found`。
- 成功 `201`：

```json
{
  "template": {
    "id": "uuid",
    "version": 1,
    "kit_id": "uuid",
    "preparation_id": "uuid",
    "source_image_id": "uuid",
    "rectified_image_id": "uuid",
    "rectified_image_url": "/api/v1/files/uuid",
    "board": {},
    "options": {},
    "created_at": "..."
  },
  "image": { "id": "uuid", "kind": "standard_uploaded", "...": "..." },
  "warnings": []
}
```

- 冻结后 `KitSummary.standard_template` 更新，套件状态变为 `annotating`，
  标准图指向模板来源图；版本号递增。
- 来源图已不在套件图片列表时 `image=null`，并返回 `standard_source_image_missing` 告警。
- 来源图的 `kind` 为 `detection_uploaded` 时拒绝冻结，返回 `422 standard_source_invalid`；
  标准图、拼接图和相机采集图仍可作为标准模板来源。
- 重新上传/更换标准图会清空 `standard_template`；旧模板不再参与检测。
- 标注（尚未实现）必须绑定模板 ID/版本，不能只绑定标准图。

## 10. 检测任务与报告

### 创建

```text
POST /api/v1/kits/{kit_id}/detection-jobs
```

请求三选一：

```json
{"preparation_id": "uuid"}
{"image_id": "uuid"}
{"capture_ids": ["uuid", "uuid"]}
```

- `preparation_id`：复用本套件已有板面处理结果，不再重新提取待测板。
- `image_id`：本套件图片列表（拼接图、采集帧、上传图），任务内先处理板面。
- `capture_ids`：至少 2 帧，任务内先拼接再处理板面。
- 套件不存在返回 `404 kit_not_found`；既无冻结模板也无标准图返回 `409 kit_not_ready`。
- 来源非 UUID 返回 `422 validation_error`；图片不属于套件返回 `404 file_not_found`；
  准备结果不存在返回 `404 preparation_not_found`。
- 创建时提前确认模板/标准图与来源文件可访问，避免创建必然失败的任务。
- 成功 `202`，结构同拼接任务。

### 查询

```text
GET /api/v1/detection-jobs/{job_id}
GET /api/v1/jobs/{job_id}
GET /api/v1/detection-jobs/{job_id}/report
```

- 任务 `type=detection`；`stage` 依次为 `queued`、`loading`、`loading_template`、
  `stitching`（多帧输入时）、`preparing`、`aligning`、`saving`、`completed` / `failed`。
- 检测先加载标准模板，再处理待测板；模板失败时仍返回标准侧质量。
- 元件评估为模板逐框比对（MVP）；成功消息在 `evaluation.status=available` 时为
  “检测完成；已按 N 个已确认标注输出逐框结论，未计算总分。”，否则为
  “检测完成；本次未输出元件结论。”。逐框结论不等于装配合格。

成功结果：

```json
{
  "image_id": "uuid",
  "standard_image_id": "uuid",
  "template_id": "uuid",
  "preparation_id": "uuid",
  "rectified_image_id": "uuid",
  "rectified_image_url": "/api/v1/files/uuid",
  "stitched_image_url": null,
  "stitching_quality_report_url": null,
  "aligned_image_id": "uuid",
  "aligned_image_url": "/api/v1/files/uuid",
  "overlay_image_url": "/api/v1/files/uuid",
  "report_file_id": "uuid",
  "report_url": "/api/v1/files/uuid",
  "width": 718,
  "height": 519,
  "reference_cache_hit": true,
  "evaluation": {
    "status": "available",
    "engine": "template_compare",
    "reason": null,
    "message": "按已确认标注逐框比对；只输出状态与分数，不计算总分。",
    "summary": {"total": 1, "pass": 1, "shifted": 0, "changed": 0, "unknown": 0},
    "items": [
      {
        "annotation_id": "uuid",
        "reference_designator": "R1",
        "component_name": "resistor",
        "bbox_norm": {"x": 0.3, "y": 0.3, "width": 0.2, "height": 0.2},
        "bbox_px": [215, 156, 144, 104],
        "status": "changed",
        "score": 0.1964,
        "offset_px": 15.65,
        "reason": "appearance_differs",
        "evidence_image_url": "/api/v1/files/uuid"
      }
    ],
    "skipped": 0,
    "overlay_image_url": "/api/v1/files/uuid"
  },
  "quality": {
    "passed": true,
    "review_required": false,
    "warnings": [],
    "reference_board": {},
    "moving_board": {},
    "alignment": {}
  }
}
```

- `width`/`height` 为模板矫正图尺寸，也是 `aligned_image` 的尺寸。
- 对齐图、叠加图、矫正图、报告均单独登记，**不**追加到套件图片列表。
- `reference_cache_hit` 表示是否复用模板矫正图与 SIFT 特征。
- `quality.warnings` 每条带 `stage`（`reference_board` / `moving_board`）。
- `evaluation` 为元件评估 MVP 结果（模板逐框比对）：
  - `status=available`：有可评估标注，`items` 为逐框结论；
  - `status=no_annotations`：没有 `confirmed` 标注；或标注不在模板矫正图坐标系，
    此时 `reason=annotations_not_in_template_coordinates`，`skipped` 为被跳过的条数；
  - `status=not_available`：评估关闭（`reason=region_evaluation_disabled`）或模板无矫正图；
  - `status=error`：评估过程异常，任务本身仍成功，但本次不出结论；
  - 逐项 `status`：`pass`（外观相似且位移在阈值内）、`shifted`（外观相似但位移超限）、
    `changed`（外观对不上）、`unknown`（框太小、纹理太少或落在板外黑边，不硬判）；
    板外项的 `reason=region_outside_board`，`score`/`offset_px` 为 `null`。
  - `score` 是**归一化互相关最高分**（`TM_CCOEFF_NORMED`，-1~1），不是灰度 SSIM；
    对整体亮度/对比度线性变化不敏感。
  - `warnings`：评估阶段自身的告警列表（结构同 `quality.warnings`，无 `stage`）；
    `review_required` 表示评估结论需要人工复核。当前只有一条：
    `region_solder_joint_unreliable`（存在焊点标注时产生，见下）。
  - 只评估 `annotation.image_id` 等于 `standard_template.rectified_image_id` 的 `confirmed` 标注；
  - 只输出逐项状态与分数，**不计算总分**；前端不能把检测成功当成装配合格。
  - 证据图：`overlay_image_url` 为总览图（模板矫正图上按状态着色画框）；
    逐项 `evidence_image_url` 仅非 `pass` 项生成（参考/待测 patch 左右并排），
    `pass` 项与不可评估时为 `null`；图保存失败时也为 `null`，不影响任务成功。
  - 阈值可用 `PCB_REGION_EVAL_ENABLED`、`PCB_REGION_PASS_SCORE`（默认 0.45）、
    `PCB_REGION_CATEGORY_PASS_SCORES`（默认
    `SolderJoint=0.40,ComponentBody=0.41,Lead=0.52,MountingHole=0.50`，按
    `component_name` 覆盖）、`PCB_REGION_SHIFT_PX`（默认 15）、
    `PCB_REGION_MIN_SIZE_PX`（默认 8）、`PCB_REGION_OUTSIDE_DARK_RATIO`（默认 0.3）调整。
    默认值来自标准板与同型号另一块板（34 个框）的实测，并与“取板面最远处作为
    错件位置”的对照分布一起标定：`ComponentBody` 真实最低 0.407 对错件最高 0.406，
    边界很窄；`SolderJoint` 两类分布完全重叠（真实 0.225~0.498、错件 0.091~0.512），
    阈值只能落在真实分布中部，结论不可靠。没有真实缺陷样本，不能当作漏检率验收依据。

失败时 `error`：

```json
{
  "code": "normalize_moving_board_failed",
  "message": "待测图板面提取失败：未检测到 PCB 板",
  "details": {
    "reason": "moving_board",
    "cause_code": "board_not_found",
    "quality": {
      "passed": false,
      "review_required": true,
      "stage": "moving_board",
      "reference_board": {"passed": true},
      "moving_board": {"passed": false},
      "alignment": null
    }
  }
}
```

- `error.code` 为阶段码：`normalize_reference_board_failed`、`normalize_moving_board_failed` 或
  `normalize_alignment_failed`；运行异常或结果保存失败时为 `detection_failed`。
- `details.reason` 为阶段，`details.cause_code` 保留 `board_*` / `align_*` 原始失败码；
  多帧或板面已生成时，`details` 还会带 `stitched_image_url`、`rectified_image_url`、
  `preparation_id`，便于排查。
- 创建/查询错误：`kit_not_ready`（409）、`preparation_not_found`（404）、
  `file_not_found`（404）、`job_not_found`（404）。

### 检测报告

- 仅 `status=succeeded` 的任务可读取；否则返回 `409 report_not_found`。
- 报告结构：

```json
{
  "report_version": 1,
  "generated_at": "...",
  "app_version": "0.1.0",
  "kit": {"id": "uuid", "name": "...", "status": "annotating"},
  "standard_template": {
    "template_id": "uuid",
    "version": 1,
    "legacy": false,
    "source_image_id": "uuid",
    "preparation_id": "uuid",
    "rectified_image_url": "/api/v1/files/uuid"
  },
  "detection": {
    "job_id": "uuid",
    "image_id": "uuid",
    "preparation_id": "uuid",
    "rectified_image_id": "uuid",
    "stitched_image_id": null
  },
  "stages": {"stitching": null, "preparation": {}, "alignment": {}},
  "artifacts": {
    "source_image_url": "/api/v1/files/uuid",
    "stitched_image_url": null,
    "rectified_image_url": "/api/v1/files/uuid",
    "aligned_image_url": "/api/v1/files/uuid",
    "overlay_image_url": "/api/v1/files/uuid"
  },
  "evaluation": {
    "status": "available",
    "engine": "template_compare",
    "reason": null,
    "message": "按已确认标注逐框比对；只输出状态与分数，不计算总分。",
    "summary": {"total": 1, "pass": 0, "shifted": 0, "changed": 1, "unknown": 0},
    "items": [{"annotation_id": "uuid", "status": "changed", "score": 0.1964, "offset_px": 15.65, "bbox_px": [215, 156, 144, 104], "reason": "appearance_differs", "evidence_image_url": "/api/v1/files/uuid"}],
    "skipped": 0,
    "overlay_image_url": "/api/v1/files/uuid"
  },
  "review_required": false,
  "warnings": []
}
```

- 报告也保存为任务目录下的 `report/detection_report_*.json`，`report_url` 可直接下载。
- 报告版本当前为 `1`；字段扩展必须保持向后兼容。
- 报告顶层 `review_required` 取检测质量里的复核标记，便于验收脚本只看报告。
- 报告顶层 `warnings` 按阶段汇总：输入为 `capture_ids` 时先列拼接告警
  （`stage=stitching`），再列检测告警（`stage=reference_board`/`moving_board`）；
  板面告警不会重复出现。

### 质量状态与复核标记（新增）

- `job.status`：任务是否成功执行；算法质量合格与否不再用它表达。
- `quality.passed`：原有算法质量门槛是否通过，保留兼容。
- `quality.review_required`：结果是否仍需人工确认。`passed=false` 时恒为 `true`；
  质量通过时，由 `PCB_REVIEW_WARNING_CODES` 配置的告警码触发。
- 默认触发复核的告警码：`low_coverage`、`duplicate_capture`、`board_touches_edge`、
  `board_small_in_frame`、`board_low_contrast`、`board_irregular_shape`、
  `align_marginally_stable`、`region_solder_joint_unreliable`。
- `align_marginally_stable`：对齐内点比例达到通过线但低于稳定线时产生
  （`stage=alignment`），用于区分“能对齐”和“对齐得稳”。稳定线由
  `PCB_ALIGN_REVIEW_INLIER_RATIO` 配置（默认 0.55）；实测同板重拍 0.83~0.90、
  同型号不同板 0.26~0.30。对齐通过线取 0.25（`AlignOptions.min_inlier_ratio`），
  压在同型号不同板实测下沿之上；因此跨板对齐通过后必然带本条告警。
- `region_solder_joint_unreliable`：评估里存在焊点标注时产生
  （`stage=evaluation`，写在 `evaluation.warnings` 并由报告顶层汇总）。
  实测跨板焊点的真实分布（0.225~0.498）与错件分布（0.091~0.512）完全重叠，
  焊点的 `pass`/`changed` 结论不可靠，必须人工复核。
- `chain_drift` 不按告警码判定，而按最大闭环残差：拼接质量里的
  `max_chain_residual_px` 超过 `PCB_CHAIN_DRIFT_REVIEW_PX`（默认 10，0 关闭）即需要复核。
  真实会话中 16px 级残差已出现肉眼可见错位，7.9px 及以下未见错位。
- 环境变量 `PCB_REVIEW_WARNING_CODES` 用逗号分隔覆盖上面的列表；设为空字符串表示
  只有 `passed=false` 才需要复核。原始 `warnings` 始终完整返回，不受复核规则影响。
- 检测任务输入为 `capture_ids` 时，结果 `quality.stitching` 返回拼接质量；
  拼接阶段需要复核时，检测质量的 `review_required` 同样为 `true`。
- `quality.alignment` 新增 `warnings`、`stability_runs`、`inlier_ratio_min`、
  `inlier_ratio_max`。对齐默认重复 3 次完整「匹配 + RANSAC」并取内点比例最高的一次
  （随机性来自 FLANN 索引，不是 RANSAC）。

### 标准模板缓存

- 缓存键为 `(template_id, AlignOptions)`，值为模板矫正图与 SIFT 特征。
- 同一模板的多张待测图只计算一次特征；重新冻结模板生成新模板 ID，自动重新准备。
- 缓存为进程内 LRU，默认 8 条，可用环境变量 `PCB_REFERENCE_CACHE_SIZE` 调整；
  进程重启后首次检测重新预热。多进程部署时每个进程各有一份缓存。
- 旧套件没有 `standard_template` 时，兼容“标准图 + 即时提取”路径，
  `template_id` 返回 `legacy:<标准图ID>`，`standard_template.legacy=true`。

## 11. 标注接口（自动标注与人工微调）

产品核心流程：模型先出候选框，人工增删、移动、缩放后确认。全部标注保存在
`data/kits/{kit_id}/annotations.json`，坐标是相对 `image_id` 原图的归一化
`bbox_norm`（0–1，`x + width <= 1`、`y + height <= 1`）。

### `POST /api/v1/kits/{kit_id}/annotations/auto`

```json
{"image_id": "uuid", "use_bom": false, "replace_existing_candidates": false}
```

- 成功 `202`，返回 `{"job_id": "uuid", "status": "queued", "deduplicated": false}`，
  用通用 `GET /api/v1/jobs/{job_id}` 轮询。任务 `type=auto_annotation`。
- `image_id` 省略时优先用冻结模板的矫正图，其次标准图；两者都没有返回
  `409 kit_not_ready`。传入的图片必须属于该套件，否则 `404 file_not_found`。
- 模型不可用返回 `503 model_not_ready`，不创建任务、不生成框。
- 任务结果：

```json
{"image_id": "uuid", "detector": "yolo", "created": 18, "kept": 3, "replaced": 15}
```

- 合并规则：`confirmed` 永不覆盖；`rejected` 保留，重跑不复活；默认只替换旧的
  `source=detector` 候选，`replace_existing_candidates=true` 时替换所有未确认候选。
- 新框 `source=detector`、`status=candidate`，保留 `confidence` 与 `class_id`；
  `component_name` 直接取模型类别名，位号/参数留空，不伪造。
- `use_bom=true` 目前只在结果里返回 `bom_warning`，BOM 关联未接入。

### `GET /api/v1/kits/{kit_id}/annotations`

Query：`image_id`、`status`、`source`、`limit`（1–500，默认 200）、`offset`。
返回 `data` 数组与 `meta:{total,limit,offset}`。

### `POST /api/v1/kits/{kit_id}/annotations`

人工新增标注，成功 `201`。请求：

```json
{
  "image_id": "uuid",
  "component_name": "色环电阻",
  "reference_designator": null,
  "value": null,
  "package": null,
  "bbox_norm": {"x": 0.25, "y": 0.30, "width": 0.04, "height": 0.02},
  "status": "confirmed"
}
```

`source` 固定为 `manual`，`confidence` 为空；位号可为空。框越界或 `width/height <= 0`
返回 `422 validation_error`。

### `PATCH /api/v1/kits/{kit_id}/annotations/{annotation_id}`

只更新提交字段：`component_name`、`reference_designator`、`value`、`package`、
`bbox_norm`、`status`、`review_notes`。空对象、`component_name`/`bbox_norm`/`status`
显式 `null` 都返回 `422`；标注不存在返回 `404 annotation_not_found`。

### `DELETE /api/v1/kits/{kit_id}/annotations/{annotation_id}`

成功 `200`：`{"deleted": true, "annotation_id": "uuid"}`。

### `POST /api/v1/kits/{kit_id}/annotations/bulk-review`

```json
{"annotation_ids": ["uuid-1", "uuid-2"], "action": "confirm"}
```

`action` 为 `confirm`/`reject`/`needs_review`。返回
`{"updated": 2, "failed": [{"annotation_id": "uuid", "reason": "not_found"}]}`。

### 前端画布规则

- 第一行 `component_name`，第二行位号；位号为空显示"位号未知"或隐藏该行。
- `candidate`、`needs_review` 与 `confirmed` 必须有视觉区分。
- 拖动/缩放后提交新的 `bbox_norm`；后端只存坐标，不做吸附或自动命名。
- 标签与框绑定，缩放/平移时不漂移。

## 12. 已实现的稳定错误码

| Code | HTTP | 场景 |
|---|---|---|
| `validation_error` | 422 | 参数或请求体不合法 |
| `kit_not_found` | 404 | 套件不存在 |
| `file_not_found` | 404 | 文件未登记或不存在 |
| `file_too_large` | 413 | 上传超限 |
| `file_type_not_supported` | 415 | 解码后不是 JPEG/PNG |
| `image_decode_failed` | 422 | 空文件、损坏、像素超限 |
| `camera_unavailable` | 503 | 摄像头打不开、被占用、无画面 |
| `capture_failed` | 500 | 拍摄/预览编码失败 |
| `camera_session_not_found` | 404 | 会话不存在（新增稳定码） |
| `camera_session_closed` | 409 | 会话已关闭（新增稳定码） |
| `job_not_found` | 404 | 任务不存在 |
| `job_not_cancellable` | 409 | 任务正在执行或已结束，无法取消（新增稳定码） |
| `kit_has_running_jobs` | 409 | 删除套件时存在排队/运行中的任务（新增稳定码） |
| `stitching_insufficient_images` | 422 | 创建拼接任务时少于 2 帧 |
| `capture_limit_exceeded` | 422 | 采集帧数超过 `PCB_MAX_CAPTURE_FRAMES`（拼接/处理/检测共用） |
| `image_quality_rejected` | 422 | `from-stitch` 的图片不是本套件成功拼接结果 |
| `stitching_failed` | 任务状态 | 拼接运行失败，出现在 `job.error.code` |
| `kit_not_ready` | 409 | 检测任务缺少标准模板/标准图（主契约中该码也用于未发布套件） |
| `preparation_not_found` | 404 | 板面处理结果不存在或不属于该套件 |
| `standard_source_invalid` | 422 | 待测上传图不能作为标准模板来源 |
| `processing_board_failed` | 任务状态 | 标准板板面提取失败 |
| `processing_failed` | 任务状态 | 板面处理运行异常 |
| `report_not_found` | 409/404 | 任务未成功完成，或该任务没有报告 |
| `normalize_reference_board_failed` | 任务状态 | 标准模板/标准图准备失败 |
| `normalize_moving_board_failed` | 任务状态 | 待测图板面提取失败 |
| `normalize_alignment_failed` | 任务状态 | 标准板与待测板对齐失败 |
| `detection_failed` | 任务状态 | 检测运行异常或结果保存失败 |
| `job_interrupted` | 任务状态 | 服务重启导致任务中断，出现在 `job.error.code` |
| `annotation_not_found` | 404 | 标注不存在或不属于该套件（新增稳定码） |
| `model_not_ready` | 503 | 自动标注缺少权重或推理依赖未安装 |
| `inference_failed` | 500/任务状态 | 检测器推理异常，出现在 HTTP 错误或 `job.error.code` |
| `not_found` | 404 | 路由不存在 |
| `method_not_allowed` | 405 | 方法不允许 |
| `internal_error` | 500 | 未预期异常 |

主契约建议表中的其余错误码会在对应功能实现时启用。

## 13. 尚未实现（不要据此联调）

- BOM 上传/读取/修改
- 发布接口
- 元件检测与逐项评估：MVP 已接入模板逐框比对（见第 10 节 `evaluation`），
  但只覆盖模板坐标系下的 `confirmed` 标注，不识别元件类型，不出总分
- 运行中任务的中断取消（当前只支持取消排队任务）、任务优先级、并发配置

## 14. 开发期 CORS

允许来源正则：`^https?://(127\.0\.0\.1|localhost)(:\d+)?$`。

生产形态下前端构建产物如何由后端托管尚未实现；Vite 开发服务器可直接跨端口调用。

## 15. 需要前端确认的扩展

1. `annotation_summary`、`publish_check`、`BomSummary` 的具体字段（见本文第 3 节）。
2. 标注接口的 `image_id` 过滤参数已实现（本文第 11 节）。
3. 异步任务重启恢复时的 `job_interrupted` 错误码（后续切片，属主契约建议表之外的新增稳定码）。
4. 相机预览接口 `GET /camera/sessions/{id}/preview`（本文第 7 节）：返回原始 JPEG，不是 JSON 包裹。
5. 相机新增错误码 `camera_session_not_found`（404）、`camera_session_closed`（409），以及会话响应中的 `capture_count`/`created_at`/`closed_at`/`last_error` 字段。
6. `ImageAsset.kind` 新增 `camera_capture`、`standard_stitched`。
7. 拼接任务接口（本文第 8 节）：`POST /kits/{id}/stitching-jobs` 返回 `202`，需要轮询任务；失败原因是任务状态里的 `stitching_failed`，不是直接 HTTP 错误。
8. `POST /kits/{id}/standard-image/from-stitch` 只接受本套件成功拼接图，其他图片返回 `422 image_quality_rejected`；`auto_annotate` 现在会创建自动标注任务。
9. 任务重启中断错误码 `job_interrupted`（任务状态），以及创建任务时少于 2 帧的 `stitching_insufficient_images`（422）。
10. 单帧删除接口 `DELETE /camera/sessions/{session_id}/captures/{capture_id}`（本文第 7 节）：响应 `{"deleted": true, "capture_id": "uuid"}`，删除后剩余帧 `sequence` 重排为连续编号。
11. 检测任务接口（本文第 10 节）：`POST /kits/{id}/detection-jobs` 返回 `202`，需要轮询；成功结果是板面处理/配准/报告，不是完整评估结论。来源三选一：`preparation_id`、`image_id`、`capture_ids`。新增 `kit_not_ready`（409）、`preparation_not_found`（404）、阶段码 `normalize_reference_board_failed` / `normalize_moving_board_failed` / `normalize_alignment_failed` 和运行失败码 `detection_failed`（均在任务 `error.code`）。结果新增 `template_id`、`preparation_id`、`rectified_image_url`、`stitched_image_url`、`report_file_id`、`report_url`、`evaluation`。
12. 板面处理任务（本文第 9 节）：`POST /kits/{id}/processing-jobs` 返回 `202`，支持 `image_id` 或 `capture_ids`；新增 `GET /processing-jobs/{job_id}`、`processing_board_failed`、`processing_failed`。
13. 标准模板冻结：`POST /kits/{id}/standard-template`，请求 `{"preparation_id": "uuid"}`，返回 201 与 `template`/`image`/`warnings`；`KitSummary`/`KitDetail` 新增 `standard_template` 字段。
14. 检测报告：`GET /detection-jobs/{job_id}/report` 返回 `{"report": {...}}`；任务失败/未完成返回 `report_not_found`。`evaluation.status=available` 时按逐项状态展示，但它只是模板比对，不等于装配合格结论。
15. 标注接口（本文第 11 节）：`POST /kits/{id}/annotations/auto` 返回 `202` 与 `auto_annotation` 任务；新增 `annotation_not_found`（404）、`model_not_ready`（503）、`inference_failed`（500/任务状态）。`GET annotations` 支持 `image_id` 过滤。`AnnotationView` 含 `class_id`（模型类别序号，人工标注为 null）。
16. 任务管理（本文第 8 节）：新增 `GET /jobs`（`kit_id`/`type`/`status` 过滤，列表项不返回 `result`，含 `kit_id`/`created_at`/`updated_at`）、`POST /jobs/{job_id}/cancel`（仅 `queued` 可取消，其余返回 `409 job_not_cancellable`），以及删除套件的 `409 kit_has_running_jobs`。
17. 创建幂等：四个创建任务接口的响应新增 `deduplicated`（默认 `false`）；同输入任务仍在排队/运行时返回已有任务与 `deduplicated=true`。上传标准图的 `annotation_job` 字段同样带该字段。
