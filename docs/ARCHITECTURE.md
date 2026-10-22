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
| `backend/api/v1/system.py` | 能力自检（Python/torch/CUDA、依赖、相机、拼接、检测器） |
| `backend/api/v1/kits.py` | 套件 CRUD |
| `backend/api/v1/images.py` | 标准图上传、图片列表、上传限流读取 |
| `backend/api/v1/files.py` | 按 `file_id` 返回已登记文件 |
| `backend/services/capabilities_service.py` | 真实环境探测、requirements 版本对照、启动依赖告警 |
| `backend/services/kit_service.py` | 套件状态、视图组装、发布前检查（只读计算） |
| `backend/services/image_service.py` | 图片校验、落盘、登记、回滚 |
| `backend/storage/kit_store.py` | 套件目录与 JSON 文件唯一入口 |
| `backend/storage/file_registry.py` | `file_id → 相对路径` 登记表 |
| `backend/storage/json_store.py` | 进程内锁 + 临时文件 + `os.replace` 原子写 |
| `backend/vision/image_ops.py` | 图像输入校验与统一 BGR 转换（严格 uint8 / 拼接可转换） |
| `backend/vision/stitcher.py` | 相邻帧 SIFT/FLANN/RANSAC 配准、单应链、羽化融合、质量门槛与诊断 |
| `backend/vision/board.py` | PCB 板面分割、最大轮廓、四边形/最小外接矩形、旋转与透视矫正、mask/quad/angle 与告警 |
| `backend/vision/alignment.py` | SIFT/FLANN/RANSAC 把待测图对齐到标准图坐标系、质量指标与双色叠加图 |
| `backend/vision/normalization.py` | 标准图/待测图板提取 + 对齐的组合流水线，按阶段输出失败原因与质量摘要 |
| `backend/vision/camera.py` | OpenCV 设备探测、MJPG/分辨率/帧率协商与回读、打开/读取/释放、JPEG 编码、预览缩放 |
| `backend/services/camera_service.py` | 采集会话、后台抓帧线程、单帧保存、预览、关闭与重启恢复 |
| `backend/storage/camera_store.py` | 会话 JSON、采集帧 JPEG 的原子落盘 |
| `backend/api/v1/camera.py` | 相机设备、会话、拍摄、帧列表、预览、关闭路由 |
| `backend/services/job_service.py` | 单工作线程任务执行、拼接结果落盘、进度持久化、重启中断恢复 |
| `backend/storage/job_store.py` | `data/jobs/{job_id}.json` 的原子读写 |
| `backend/api/v1/jobs.py` | 通用任务查询 |
| `backend/api/v1/stitching.py` | 创建/查询拼接任务、把拼接图设为标准图 |

## 请求生命周期

1. 外层中间件生成 `request_id`（UUID4），写入 `request.state` 和 `contextvars`，响应头 `X-Request-ID` 使用同一值。
2. CORS 只放行 `http://localhost:*` / `http://127.0.0.1:*`，由 `Settings.cors_origin_regex` 控制。
3. 路由依赖 `Container`，从 `app.state` 取得单例服务集合。
4. 成功响应显式构造 `SingleResponse` / `ListResponse`，包含 `data`、可选 `meta`、`request_id`。
5. 业务错误抛 `AppError(status, code, message, details)`；异常处理器输出契约错误结构。
6. 未预期异常写日志（含堆栈），对外只返回 `internal_error`，不暴露绝对路径或环境变量。
7. FastAPI lifespan 启动时执行依赖版本自检并记录警告；退出时先关闭任务执行器，再调用 `camera_service.close_all()` 释放所有相机句柄。
8. 拼接任务由进程内 `ThreadPoolExecutor` 串行执行；HTTP 请求只创建/查询任务，不阻塞等待算法完成。

## 存储

```text
data/kits/{kit_id}/kit.json         套件主记录
data/kits/{kit_id}/images.json      图片资产列表（按上传顺序）
data/kits/{kit_id}/annotations.json 后续标注切片使用
data/kits/{kit_id}/images/*.png|jpg 原图，文件名为后端生成的 file_id
data/file_registry.json             file_id → 相对路径/类型/套件
data/camera/sessions/{session_id}/session.json   会话状态与帧元数据
data/camera/sessions/{session_id}/captures/*.jpg 相机原始帧（逐帧独立保存）
data/jobs/{job_id}.json                          任务状态、进度、结果/错误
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

## 相机采集

- `CameraService` 每个打开的设备对应一个后台抓帧线程；HTTP 请求只读取最新帧，不在请求线程里直接 `VideoCapture.read()`，避免预览和拍摄争抢设备。
- 打开会话时先同步读首帧，拿不到帧就释放并返回 `503 camera_unavailable`，不建立“假打开”的会话。
- 未指定分辨率时默认请求 `1280×720`（可用 `PCB_CAMERA_WIDTH`/`PCB_CAMERA_HEIGHT` 覆盖）。原因：部分 16:9 USB 相机在 `640×480` 模式下会把画面非等比压缩（实测纵向 ×1.34），采集图本身就是拉伸的，拼接无法还原。
- 会话元数据同时记录 `requested_*` 和 `actual_*`，便于发现驱动未接受请求分辨率的情况。
- 打开时按 `FOURCC → 分辨率 → 帧率` 的顺序请求 `MJPG` 和目标 30 FPS（`PCB_CAMERA_FPS`/`PCB_CAMERA_FOURCC` 可覆盖）。顺序不能颠倒：部分 DirectShow 驱动只在 MJPG 下接受 720p/1080p 的高帧率。
- 回读驱动报告的 `fps` 和 `fourcc` 写入会话元数据；抓帧线程累计读取帧数，会话查询时按启动以来的平均值计算 `read_fps`，用于区分相机采集瓶颈和预览页轮询瓶颈。
- 设备枚举只探测设备能否出帧，不改动采集模式，避免干扰正在使用的设备。
- 同设备只允许一个会话；被占用同样返回 `503 camera_unavailable`。
- 拍摄：复制最新帧 → JPEG 编码 → 写 `captures/{capture_id}.jpg` → 登记 `file_registry` → 追加 `session.json`；任一步失败按逆序清理。
- 单帧删除：删除 `session.json` 中的元数据、`file_registry` 登记和 JPEG 文件；剩余帧 `sequence` 重排为连续编号。打开中或已关闭的会话都允许。
- 拍摄、删除、关闭修改 `session.json` 时共用按会话 ID 哈希分片的记录锁，避免并发覆盖；分片锁数量固定，不随会话数增长。
- 预览：原契约没有预览接口，当前补充 `GET .../preview`，返回原始 JPEG，前端轮询。
- 关闭：先置停止标志并释放句柄以解除阻塞，再等待抓帧线程退出；重复关闭幂等。
- 连续读帧失败达到阈值时，会话标记 `closed`，`last_error` 记录原因，后续拍摄/预览返回 409。
- 进程重启时，持久化为 `open` 的会话统一改为 `closed`、`last_error=server_restarted`；已拍帧仍可读取和用于后续拼接。

## 拼接引擎

- 输入是按拍摄顺序排列的图像列表；仅配准相邻帧，因此调用方必须保证相邻拍摄在空间上连续且有重叠。
- 每帧 SIFT 特征只提取一次并缓存，相邻帧复用；N 帧最多提取 N 次，而不是 2(N-1) 次。
- 每对相邻帧：SIFT 特征 → FLANN + Lowe ratio → RANSAC 单应 → 内点/几何/重叠率/重投影校验。
- 单应矩阵按特征缩放尺度换算回原始分辨率，再按 `C_i = C_{i-1} @ H_i` 累积到第一帧。
- 曝光差异在实际重叠区域比较；避免把“两帧拍到不同内容”误判为曝光不一致。
- 输出画布受 `max_output_dimension` 与 `max_output_pixels` 限制，超出时整体缩放并给出 warning。
- 融合使用距离变换羽化权重，不生成假质量分；`score` 为 `null`。
- 任一对相邻帧失败则整体失败，保留诊断图、匹配数、内点数、重叠率、重投影误差和明确失败原因。

## 拼接任务

- HTTP 层只做参数校验和任务创建；实际拼接在 `ThreadPoolExecutor(max_workers=job_worker_count)` 中执行，默认 1 个工作线程，避免与相机抓帧线程争抢 CPU。
- 创建任务时先校验套件、`capture_ids` 数量/重复/归属和采集帧文件存在，再写 `data/jobs/{job_id}.json`，最后提交执行器；只有已持久化的任务才会执行。
- 执行时重新解析每个采集帧；若帧在任务排队后被删除，任务以 `stitching_failed`、`details.reason=capture_missing` 失败。
- 任务状态：`queued` → `running` → `succeeded` / `failed`；`stage` 依次为 `queued`、`loading`、`matching`、`saving`、`completed`/`failed`。
- 进度和阶段在任务线程内写回 JSON；同一任务的更新由服务级锁串行化，读取方轮询接口看到的是最近一次持久化状态。
- 成功：写拼接 JPEG（质量 95）到套件图片目录、登记文件、追加 `images.json`（`kind=standard_stitched`），可选切换标准图；诊断图单独登记，不进入 `images.json`。
- `set_as_standard=true` 时，若拼接成功但切换标准图失败，任务仍记为 `succeeded` 并在 `quality.warnings` 附加 `set_standard_failed`，避免丢失已生成的拼接图。
- 失败：`error` 写入稳定错误码、中文消息、`details.reason`、完整质量指标和诊断图 URL；不生成拼接图资产。
- `from-stitch` 会核对“该图片属于本套件且来自成功拼接任务”，通过后才切换标准图；任意其他图片返回 `422 image_quality_rejected`。
- 启动时扫描任务目录，把遗留 `queued`/`running` 任务改为 `failed`，错误码 `job_interrupted`，不尝试恢复半成品。
- 进程退出时 `shutdown(wait=False, cancel_futures=True)`；被取消的排队任务在下次启动时按中断处理。

## 图像归一化流水线

- 输入：标准图和待测图（标准图或拼接图），两者都应包含完整 PCB 板及周围背景。
- 步骤：`extract_board(标准图)` → `extract_board(待测图)` → `align_to_reference(标准板, 待测板)`。
- 输出：`reference_image`（标准板矫正图）与 `aligned_image`（同高宽的待测板图），
  可直接交给 `RegionEvaluator`；两张板图都已在各自的板面坐标系中完成旋转/透视矫正。
- 标准图也必须重新提取。若标准图本身是紧裁板面图、没有背景可分割，流水线以
  `normalize_reference_board_failed` 失败，而不是跳过提取造成两边坐标系不一致。
- 失败码按阶段区分：`normalize_reference_board_failed`、
  `normalize_moving_board_failed`、`normalize_alignment_failed`；`stage` 指明阶段，
  `cause_code` 保留 `board_*` / `align_*` 原始失败码。
- 失败时不返回半成品图像，但保留各阶段质量指标与告警；板提取告警附加
  `stage=reference_board|moving_board`。
- 当前是纯函数模块，未接入 API/任务流；同一标准图批量检测时会重复提取，
  接入服务层时应缓存标准板提取结果与特征。

## 旧代码边界

- `backend/ui/`、`main_teacher.py`、`main_student.py`、`core/` 下的旧业务模块保留原位作为参考。
- 新 API 只导入 `backend/core/errors.py` 和 `backend/core/logging.py`。
- 旧模块使用 `from utils.path_manager import ...` 的相对运行方式，与新的 `backend.*` 包导入并存，互不影响。
- 不删除旧代码；需要迁移的纯逻辑（BOM 位号展开、SIFT 对齐）在后续切片中抽取并重写测试。

## 能力自检

- `GET /api/v1/system/capabilities` 不返回静态配置：Python/torch/CUDA 由当前进程探测，
  相机调用 `CameraService.list_devices()`，拼接检查 `cv2.SIFT_create()`，模型权重扫描 `models/`。
- 依赖对照读取 `backend/requirements.txt` 的 `package==version`，与
  `importlib.metadata.version()` 比较；缺失和版本不一致都进入 `issues`。
- 启动时执行同一份依赖检查并写警告日志；接口探测失败只影响对应字段，不抛 500。

## 尚未决策/未实现

- 归一化流水线已实现为纯视觉模块，但尚未接入检测任务/API；接入时需要缓存
  标准板提取与特征结果，并把阶段失败码映射为任务错误详情。
- BOM 解析与逐位号展开（已确认方向：`R1-R6` 展开为 6 条 Item）。
- 标注 CRUD、发布接口、标注任务持久化与重启恢复。
- `GET annotations` 的可选 `image_id` 过滤（已确认方向，需与前端同步）。
- 自动标注任务在模型未就绪时的 job 状态（当前未创建 job）。
- 任务取消、优先级、并发数配置；当前只有单工作线程和查询接口。
- 相机参数锁定（曝光/白平衡/对焦）与设备友好名称。
- 评估、报告。
- 前端工程与构建产物托管。
