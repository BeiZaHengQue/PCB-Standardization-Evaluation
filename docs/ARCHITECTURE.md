# 后端架构

本文描述**当前真实实现**，不是目标愿景。目标结构见《后端接口规范与前后端联调契约》第 2 节。

## 分层与依赖方向

```text
HTTP 请求
   ↓
api/        路由、参数解析、依赖注入、异常处理、request_id
   ↓
schemas/    Pydantic 请求/响应模型
   ↓
services/   套件、图片业务流程
   ↓
storage/    JSON 与文件持久化

vision/     纯图像算法（独立于 Web 与存储）
```

- `api/` 不直接读写文件、不实现图像算法。
- `services/` 不导入 FastAPI，不依赖请求对象。
- `storage/` 不依赖 API 层。
- `core/` 放跨层错误类型、日志；旧 PyQt 业务模块也在这里，但新代码不导入。
- `utils/` 只放无状态函数（时间、图片校验、文件名字符串处理）。
- `vision/` 只接收 `numpy` 图像和参数、返回图像与诊断数据，不导入 FastAPI、service 或 storage。

## 关键模块

| 模块 | 职责 |
|---|---|
| `backend/main.py` | `create_app()` 工厂；唯一 Web 启动入口 |
| `backend/api/middleware.py` | CORS、每请求 UUID、`X-Request-ID`、日志上下文 |
| `backend/api/errors.py` | `AppError`、校验错误、HTTP 错误、未预期异常的统一定制 |
| `backend/api/v1/kits.py` | 套件 CRUD |
| `backend/api/v1/images.py` | 标准图上传、图片列表、上传限流读取 |
| `backend/api/v1/files.py` | 按 `file_id` 返回已登记文件 |
| `backend/services/kit_service.py` | 套件状态、视图组装、发布前检查（只读计算） |
| `backend/services/image_service.py` | 图片校验、落盘、登记、回滚 |
| `backend/storage/kit_store.py` | 套件目录与 JSON 文件唯一入口 |
| `backend/storage/file_registry.py` | `file_id → 相对路径` 登记表 |
| `backend/storage/json_store.py` | 进程内锁 + 临时文件 + `os.replace` 原子写 |
| `backend/vision/stitcher.py` | 相邻帧 SIFT/FLANN/RANSAC 配准、单应链、羽化融合、质量门槛与诊断 |

## 请求生命周期

1. 外层中间件生成 `request_id`（UUID4），写入 `request.state` 和 `contextvars`，响应头 `X-Request-ID` 使用同一值。
2. CORS 只放行 `http://localhost:*` / `http://127.0.0.1:*`，由 `Settings.cors_origin_regex` 控制。
3. 路由依赖 `Container`，从 `app.state` 取得单例服务集合。
4. 成功响应显式构造 `SingleResponse` / `ListResponse`，包含 `data`、可选 `meta`、`request_id`。
5. 业务错误抛 `AppError(status, code, message, details)`；异常处理器输出契约错误结构。
6. 未预期异常写日志（含堆栈），对外只返回 `internal_error`，不暴露绝对路径或环境变量。

## 存储

```text
data/kits/{kit_id}/kit.json         套件主记录
data/kits/{kit_id}/images.json      图片资产列表（按上传顺序）
data/kits/{kit_id}/annotations.json 后续标注切片使用
data/kits/{kit_id}/images/*.png|jpg 原图，文件名为后端生成的 file_id
data/file_registry.json             file_id → 相对路径/类型/套件
```

- `kit_id` 必须是 UUID，解析后再拼接路径，防止目录穿越。
- `file_registry.json` 只保存相对 `data/` 的路径；访问时 `resolve()` 并校验仍在 `data/` 内。
- JSON 写入使用同目录临时文件 + `os.replace`，避免读到半截文件。
- 写入失败不静默返回空数据：损坏 JSON 会抛 `StorageError`，最终表现为 500 并记录日志。
- 图片上传失败时回滚：登记表、`images.json`、物理文件按顺序清理。

## 套件状态

- 创建：`draft`
- 上传/更换标准图：`draft` 或 `ready` → `annotating`
- `ready` 套件更换标准图后必须重新发布，不能继续冒充已验证模板
- 发布接口尚未实现；当前没有路径把状态设为 `ready` 或 `archived`

`publish_check` 是详情响应中的只读计算结果，当前规则：

- 无标准图 → `standard_image_missing`
- 无 `confirmed` 标注 → `no_confirmed_annotations`
- 已确认标注位号重复 → `duplicate_reference_designator`
- 已确认标注坐标越界/非正宽高 → `invalid_bbox`
- 存在 `candidate` / `needs_review` → 仅 warning，不阻塞

## 图片上传流程

1. 分块读取，超过 `Settings.max_upload_bytes`（默认 20 MB）立即返回 413。
2. Pillow 打开并检查实际格式；只接受 JPEG/PNG，扩展名和声明的 Content-Type 不作为最终依据。
3. 检查 `width * height <= Settings.max_image_pixels`（默认 8000 万），再完整 `load()` 一次以发现截断文件。
4. 后端生成 `file_id`，以 `{file_id}.png|.jpg` 落盘。
5. 写文件登记表、追加 `images.json`、更新套件 `standard_image`。
6. `auto_annotate=true` 时当前只返回 `auto_annotation_unavailable` 警告；不创建假任务、不生成假框。

## 拼接引擎

- 输入是按拍摄顺序排列的图像列表；仅配准相邻帧，因此调用方必须保证相邻拍摄在空间上连续且有重叠。
- 每对相邻帧：SIFT 特征 → FLANN + Lowe ratio → RANSAC 单应 → 内点/几何/重叠率/重投影校验。
- 单应矩阵按特征缩放尺度换算回原始分辨率，再按 `C_i = C_{i-1} @ H_i` 累积到第一帧。
- 曝光差异在实际重叠区域比较；避免把“两帧拍到不同内容”误判为曝光不一致。
- 输出画布受 `max_output_dimension` 与 `max_output_pixels` 限制，超出时整体缩放并给出 warning。
- 融合使用距离变换羽化权重，不生成假质量分；`score` 为 `null`。
- 任一对相邻帧失败则整体失败，保留诊断图、匹配数、内点数、重叠率、重投影误差和明确失败原因。

## 旧代码边界

- `backend/ui/`、`main_teacher.py`、`main_student.py`、`core/` 下的旧业务模块保留原位作为参考。
- 新 API 只导入 `backend/core/errors.py` 和 `backend/core/logging.py`。
- 旧模块使用 `from utils.path_manager import ...` 的相对运行方式，与新的 `backend.*` 包导入并存，互不影响。
- 不删除旧代码；需要迁移的纯逻辑（BOM 位号展开、SIFT 对齐）在后续切片中抽取并重写测试。

## 尚未决策/未实现

- BOM 解析与逐位号展开（已确认方向：`R1-R6` 展开为 6 条 Item）。
- 标注 CRUD、发布接口、异步任务持久化与重启恢复。
- `GET annotations` 的可选 `image_id` 过滤（已确认方向，需与前端同步）。
- 自动标注任务在模型未就绪时的 job 状态（当前未创建 job）。
- 相机采集接口（含实时预览，契约尚无此接口）、拼接任务 API、把拼接图设为标准图。
- 评估、报告。
- 前端工程与构建产物托管。
