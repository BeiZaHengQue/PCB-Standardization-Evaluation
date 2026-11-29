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
| `backend/api/v1/system.py` | 能力自检（Python/torch/CUDA、依赖、相机、检测器） |
| `backend/api/v1/kits.py` | 套件 CRUD |
| `backend/api/v1/images.py` | 标准图/待测图上传、图片列表、上传限流读取 |
| `backend/api/v1/files.py` | 按 `file_id` 返回已登记文件 |
| `backend/services/capabilities_service.py` | 真实环境探测、requirements 版本对照、启动依赖告警 |
| `backend/services/kit_service.py` | 套件状态、视图组装、标准图/标准模板切换、发布前检查（只读计算） |
| `backend/services/image_service.py` | 图片校验、落盘、登记、回滚、按文件 ID 解码 |
| `backend/services/artifact_service.py` | 派生图/来源图/JSON 报告统一写盘、登记与回滚 |
| `backend/services/stitching_service.py` | 采集帧校验、读取、拼接、保存拼接图与诊断图；**2026-11-14 起保留但不被产品代码引用** |
| `backend/services/preparation_service.py` | 板面提取/矫正、保存矫正图与 `preparations.json` 记录 |
| `backend/services/template_service.py` | 冻结/读取标准模板，按模板 ID 缓存标准板特征，兼容旧标准图 |
| `backend/services/detection_service.py` | 已准备待测板对齐到标准模板，输出对齐图/叠加图/质量 |
| `backend/services/processing_pipeline.py` | 顺序编排板面准备与检测对齐；只负责进度与失败阶段映射 |
| `backend/services/quality_review.py` | `review_required` 判定：质量未通过、命中配置的风险告警码，或闭环残差超阈值 |
| `backend/services/warning_tags.py` | 告警统一补来源阶段，保留上游更具体标记 |
| `backend/services/report_service.py` | 生成并保存带溯源信息的检测报告 JSON |
| `backend/services/model_result_service.py` | 自动标注成功后保存模型原始输出的整图快照，按 `image_id` 覆盖与清理 |
| `backend/vision/model_result_draw.py` | 把检测框、类别名与置信度画到整图上（OpenCV ASCII 标签） |
| `backend/storage/kit_store.py` | 套件目录与 JSON 文件唯一入口 |
| `backend/storage/file_registry.py` | `file_id → 相对路径` 登记表 |
| `backend/storage/json_store.py` | 进程内锁 + 临时文件 + `os.replace` 原子写 |
| `backend/vision/image_ops.py` | 图像输入校验与统一 BGR 转换（严格 uint8 / 拼接可转换） |
| `backend/vision/stitcher.py` | 帧对图配准（相邻帧 + 预测重叠的额外帧对）、最大生成树定位、闭环残差、按帧选区合成、质量门槛与诊断 |
| `backend/vision/board.py` | PCB 板面分割（饱和度/灰度/联合掩码）、最大轮廓、真实外轮廓与四边形矫正坐标系、按轮廓压暗板外像素、mask/contour/quad/angle 与告警 |
| `backend/vision/alignment.py` | SIFT/FLANN/RANSAC 把待测图对齐到标准图坐标系、质量指标与双色叠加图 |
| `backend/vision/normalization.py` | 标准图/待测图板提取 + 对齐的纯视觉流水线，按阶段输出失败原因与质量摘要；`prepare_reference` 支持复用旧标准图结果 |
| `backend/vision/camera.py` | OpenCV 设备探测、MJPG/分辨率/帧率协商与回读、打开/读取/释放、JPEG 编码、预览缩放 |
| `backend/services/camera_service.py` | 采集会话、后台抓帧线程、单帧保存、预览、关闭与重启恢复 |
| `backend/storage/camera_store.py` | 会话 JSON、采集帧 JPEG 的原子落盘 |
| `backend/api/v1/camera.py` | 相机设备、会话、拍摄、帧列表、预览、关闭路由 |
| `backend/services/job_service.py` | 单工作线程任务执行（板面处理/检测/自动标注）、输入校验、结果落盘、进度持久化、任务列表与排队任务取消、重启中断恢复 |
| `backend/services/container.py` | 组合根：按依赖顺序装配存储、基础服务、流水线与任务层 |
| `backend/storage/job_store.py` | `data/jobs/{job_id}.json` 的原子读写 |
| `backend/api/v1/jobs.py` | 通用任务查询、任务列表、取消排队任务 |
| `backend/services/stitching_jobs.py` | 拼接任务与 from-stitch 入口；**2026-11-14 起保留模块，产品不引用**，重新启用见 `docs/拼接重新启用_20261114.md` |
| `backend/api/v1/stitching.py` | 创建/查询拼接任务、把拼接图设为标准图；**路由已不注册**，保留待重新启用 |
| `backend/api/v1/processing.py` | 创建/查询板面处理任务、手动冻结标准模板（deprecated） |
| `backend/api/v1/detection.py` | 创建/查询检测任务、读取检测报告 |

## 请求生命周期

1. 外层中间件生成 `request_id`（UUID4），写入 `request.state` 和 `contextvars`，响应头 `X-Request-ID` 使用同一值。
2. CORS 只放行 `http://localhost:*` / `http://127.0.0.1:*`，由 `Settings.cors_origin_regex` 控制。
3. 路由依赖 `Container`，从 `app.state` 取得单例服务集合。
4. 成功响应显式构造 `SingleResponse` / `ListResponse`，包含 `data`、可选 `meta`、`request_id`。
5. 业务错误抛 `AppError(status, code, message, details)`；异常处理器输出契约错误结构。
6. 未预期异常写日志（含堆栈），对外只返回 `internal_error`，不暴露绝对路径或环境变量。
7. FastAPI lifespan 启动时执行依赖版本自检并记录警告；退出时先关闭任务执行器，再调用 `camera_service.close_all()` 释放所有相机句柄。
8. 拼接、板面处理与检测任务由进程内 `ThreadPoolExecutor` 串行执行；HTTP 请求只创建/查询任务，不阻塞等待算法完成。

## 存储

```text
data/kits/{kit_id}/kit.json          套件主记录
data/kits/{kit_id}/images.json       图片资产列表（按上传顺序）
data/kits/{kit_id}/annotations.json  后续标注切片使用
data/kits/{kit_id}/preparations.json 板面处理记录（矫正图、板面几何、质量）
data/kits/{kit_id}/detection_records.json 检测记录摘要（一次检测一条）
data/kits/{kit_id}/model_results.json 模型结果快照索引（image_id → 文件与模型信息）
data/kits/{kit_id}/model_results/    模型原始输出叠加图（自动标注成功后按图覆盖）
data/kits/{kit_id}/detection.claim   检测互斥标记（O_CREAT|O_EXCL，崩溃残留自愈）
data/kits/{kit_id}/standard/uploads/ 上传的标准原图（upload_{时间}_{短ID}.png|jpg）
data/kits/{kit_id}/detection/uploads/ 上传的待测原图（不改写标准图引用）
data/kits/{kit_id}/standard/runs/{时间}_{任务短ID}/   标准侧任务产物
    stitched/    拼接图、拼接质量 JSON、失败诊断图
    processed/   矫正后的标准板面
    run.json     该任务的输入、状态与结果摘要
data/kits/{kit_id}/detection/runs/{时间}_{任务短ID}/  检测侧任务产物
    stitched/    待测拼接图与拼接质量 JSON
    processed/   待测矫正板、对齐图、叠加图
    report/      检测报告 JSON
    run.json     该任务的输入、状态与结果摘要
data/kits/{kit_id}/images/           旧版平铺目录，仅历史数据仍在此
data/file_registry.json              file_id → 相对路径/类型/套件
data/camera/sessions/{时间}_{会话短ID}/session.json  会话状态与帧元数据
data/camera/sessions/{时间}_{会话短ID}/frames/{序号}_{采集短ID}.jpg 相机原始帧（逐帧独立保存）
data/jobs/{job_id}.json              任务状态、进度、结果/错误
data/trash/{kit_id}/{record_id}/     检测记录回收站：记录、任务、被摘除的登记与 run 产物
data/trash/images/{kit_id}/{entry_id}/  图片回收站：原图、缩略图、登记项与删除时间
```

- 每次任务产出一个独立目录：`{标准|待测}/runs/{时间}_{任务短ID}/`，时间前缀保证按时间排序，
  短 ID 对应 `data/jobs/{job_id}.json`，人工浏览时无需再对照 UUID。
- 拼接已从产品流程摘除（2026-11-14），新任务不再产生 `stitched/` 目录；历史拼接数据仍可读取。
- 旧版目录（`kits/{kit}/images/*`、`camera/sessions/{session_id}/captures/*`）仍可读取；
  文件实际位置以 `file_registry` 的 `relative_path` 为准，因此目录调整不影响既有数据。
- `run.json` 只供人工排查，不登记 `file_registry`，也不通过 API 暴露；写失败只记日志，不影响任务结果。
- `kit_id` 必须是 UUID，解析后再拼接路径，防止目录穿越。
- `file_registry.json` 只保存相对 `data/` 的路径；访问时 `resolve()` 并校验仍在 `data/` 内。
- JSON 写入使用同目录临时文件 + `os.replace`，避免读到半截文件。
- 写入失败不静默返回空数据：损坏 JSON 会抛 `StorageError`，最终表现为 500 并记录日志。
  列表扫描（`kit_store.list_all`、`camera_store.list_sessions`、`job_store.list_jobs`）
  会跳过损坏文件并记日志，避免单个坏文件拖垮整体列表或启动。
- 图片上传失败时回滚：登记表、`images.json`、物理文件按顺序清理。
- 套件删图（2026-11-06 一期起）走「图片回收站」：待测图连同标注、处理记录、派生矫正图
  与模型结果快照移入 `data/trash/images/{kit_id}/{entry_id}/`（含 `meta.json`、
  `image.<ext>`、`thumbnail.jpg`），按 `standard` / `detection` 分类，保留 7 天
  （复用 `trash_retention_days`），可还原、可提前彻底删除；标准图只能换不能删，
  换标准图时旧图以 `source=replace_standard` 进同一个回收站。
- 图片回收站与检测记录回收站同在 `data/trash/` 下：记录回收站清理时跳过
  `images` 子目录，删套件时两者各自按 `kit_id` 清空并回报条数。
- 模型结果快照是旁路产物：生成失败只记日志，不影响自动标注写入的标注数据；
  查询接口只读，不会触发生成。
- 自动标注的位置规则（2026-11-09，集中在 `backend/services/box_overlap.py`）：
  检测结果写库前按位置去重——同类别 IoU ≥ 0.6、不同类别 IoU ≥ 0.9 时只保留
  置信度最高的框；重跑时新旧框 IoU ≥ 0.5 视为同一元件，复用旧记录（保留 `id`、
  位号与状态），这次没检出的旧检测框删除，人工框优先、拒绝记录不复活。
  位号重复由 `annotation_checks.py` 单独负责，两套规则互不替代。
- 已确认标注的位置冻结（2026-11-09）：`status=confirmed` 时 PATCH
  `bbox_norm` 返回 `409 annotation_locked`，要移动先改为 `candidate`
  （同一请求同时改状态和坐标也放行）；位号、名称、值、封装仍可改，删除不受限。
- 确认框的位置重叠提示（2026-11-09）：新增 `confirmed`、PATCH 转 `confirmed`、
  批量 `confirm` 时与**同图已确认**框比较，IoU ≥ 0.6（`OVERLAP_WARN_IOU`）在响应
  `warnings` 里返回 `overlapping_annotation`，**只警告不拦截**，框仍保存为
  `confirmed`。不同图片坐标不可比、未确认候选允许重叠，都不提示；警告不落库，
  列表接口恒为空。发布检查不加重叠（模型自身重复框去重仍由模型侧负责）。

## 套件状态

- 创建：`draft`
- 上传/更换标准图：仅 `draft` / `annotating`（`ready` 返回 409，需先下线）→ `annotating`，
  并清空 `standard_preparation` 与 `standard_template`
- 处理标准图（板面矫正）：`draft` / `annotating` 时把结果写进 `standard_preparation`
  （`draft` → `annotating`），**不冻结模板**；`ready` 套件被 `assert_editable` 拦下
- 冻结标准模板：仅 `draft` / `annotating` → `annotating`；模板版本递增
- **发布 = 检查 + 冻结**（2026-11-12）：`publish` 先跑 `publish_check`（6 条阻断 +
  1 条警告，见 `KitService.publish_check`），通过后用 `standard_preparation` 冻结
  模板再置 `ready`；发布后标准图、模板、标注锁定，要改先下线。下线只改状态回
  `annotating`，标准图/模板/标注/待测图都保留
- 发布/下线接口已实现（2026-10-27）：`publish` 先跑 `publish_check`，
  未通过返回 `409 kit_not_publishable`；`unpublish` 回到 `annotating`。
  `archived` 仍只是状态位，没有接口会写入。
- **2026-11-06 拍板，一期（2026-11-06）已实现**：已发布套件允许增删待测图，标准侧仍锁。

`publish_check` 是详情响应中的只读计算结果，当前规则：

- 无标准图 → `standard_image_missing`
- 有标准图但没有板面矫正结果（`standard_preparation` 与 `standard_template` 都为空）
  → `standard_preparation_missing`：发布态必须带可判卷的坐标系
- 无 `confirmed` 标注 → `no_confirmed_annotations`
- 已确认标注位号重复 → `duplicate_reference_designator`（位号未知/空位号不参与；
  每个重复位号一条，`details` 带位号与冲突框的 `annotation_id`/`image_id`/`bbox_norm`）。
  同一规则也在**标注确认**时执行（新增、PATCH 转 confirmed/改位号、批量 confirm），
  实现在 `services/annotation_checks.py`
- 已确认标注坐标越界/非正宽高 → `invalid_bbox`
- 存在 `candidate` / `needs_review` → 仅 warning，不阻塞

## 图片上传流程

1. 分块读取，超过 `Settings.max_upload_bytes`（默认 20 MB）立即返回 413。
2. Pillow 打开并检查实际格式；只接受 JPEG/PNG，扩展名和声明的 Content-Type 不作为最终依据。
3. 检查 `width * height <= Settings.max_image_pixels`（默认 8000 万），再完整 `load()` 一次以发现截断文件。
4. 后端生成 `file_id`，以 `standard/uploads/upload_{时间}_{file_id 前 8 位}.png|.jpg` 落盘。
5. 写文件登记表、追加 `images.json`、更新套件 `standard_image`。
6. `auto_annotate=true` 时标准图保存成功后创建 `auto_annotation` 任务并返回 `annotation_job`；检测模型不可用时只返回 `model_not_ready` 警告，不创建假任务、不生成假框。

## 相机采集

- `CameraService` 每个打开的设备对应一个后台抓帧线程；HTTP 请求只读取最新帧，不在请求线程里直接 `VideoCapture.read()`，避免预览和拍摄争抢设备。
- 打开会话时先同步读首帧，拿不到帧就释放并返回 `503 camera_unavailable`，不建立“假打开”的会话。
- 未指定分辨率时默认请求 `1280×720`（可用 `PCB_CAMERA_WIDTH`/`PCB_CAMERA_HEIGHT` 覆盖）。原因：部分 16:9 USB 相机在 `640×480` 模式下会把画面非等比压缩（实测纵向 ×1.34），采集图本身就是拉伸的，拼接无法还原。
- 会话元数据同时记录 `requested_*` 和 `actual_*`，便于发现驱动未接受请求分辨率的情况。
- 打开时按 `FOURCC → 分辨率 → 帧率` 的顺序请求 `MJPG` 和目标 30 FPS（`PCB_CAMERA_FPS`/`PCB_CAMERA_FOURCC` 可覆盖）。顺序不能颠倒：部分 DirectShow 驱动只在 MJPG 下接受 720p/1080p 的高帧率。
- 回读驱动报告的 `fps` 和 `fourcc` 写入会话元数据；抓帧线程累计读取帧数，会话查询时按启动以来的平均值计算 `read_fps`，用于区分相机采集瓶颈和预览页轮询瓶颈。
- 设备枚举只探测设备能否出帧，不改动采集模式，避免干扰正在使用的设备。
- 同设备只允许一个会话；被占用同样返回 `503 camera_unavailable`。
- 拍摄：复制最新帧 → JPEG 编码 → 写 `frames/{序号:03d}_{采集短ID}.jpg` → 登记 `file_registry` → 追加 `session.json`；任一步失败按逆序清理。
- 单帧删除：删除 `session.json` 中的元数据、`file_registry` 登记和 JPEG 文件；剩余帧 `sequence` 重排为连续编号。打开中或已关闭的会话都允许。
- 拍摄、删除、关闭修改 `session.json` 时共用按会话 ID 哈希分片的记录锁，避免并发覆盖；分片锁数量固定，不随会话数增长。
- 预览：原契约没有预览接口，当前补充 `GET .../preview`，返回原始 JPEG，前端轮询。
- 关闭：先置停止标志并释放句柄以解除阻塞，再等待抓帧线程退出；重复关闭幂等。
- 连续读帧失败达到阈值时，会话标记 `closed`，`last_error` 记录原因，后续拍摄/预览返回 409。
- 进程重启时，持久化为 `open` 的会话统一改为 `closed`、`last_error=server_restarted`；已拍帧仍可读取和用于后续拼接。

## 拼接引擎（保留模块）

> 2026-11-14 起拼接已从产品流程摘除：本节与下一节描述的实现保留在仓库中，
> 但不被产品代码引用，路由不注册。重新启用见
> `docs/拼接重新启用_20261114.md`。

- 输入是按拍摄顺序排列的图像列表；相邻拍摄必须在空间上连续且有重叠。引擎先配准相邻帧，
  再用顺序链预测的非相邻帧对补成帧对图；只要相邻帧配准成功，图就必然连通。
- 每帧 SIFT 特征只提取一次并缓存；相邻帧和额外帧对共用同一份特征，避免重复提取。
  特征提取与帧对匹配放进线程池（SIFT/FLANN/RANSAC 都会释放 GIL），
  `match_workers` 默认按 CPU 自动选择并封顶 8，1 表示串行；不同线程数结果逐字节一致。
- 每个帧对在匹配前按帧对编号固定 RANSAC 随机种子（线程局部），
  同一输入多次运行得到相同生成树、闭环残差和拼接图，避免质量判定忽高忽低。
- 候选帧对由顺序链的累计变换预测重叠率得到：预测重叠 ≥ `min_overlap_ratio`、每帧额外
  边数不超过 `max_extra_edges_per_frame`（默认 3）。相邻帧与额外帧对走同一套门槛：
  SIFT 特征 → FLANN + Lowe ratio → RANSAC 单应 → 内点/几何/重叠率/纹理相关性/重投影校验。
  额外帧对失败只丢弃该边并记入 `pair_graph`，不会让整个拼接失败；相邻帧失败仍整体失败。
- 稳定匹配下限与内点下限分开（`min_matches` / `min_inliers`）；低纹理板内点比例低但几何
  与重叠区相关性成立时仍接受，避免重复纹理板被误杀。
- 单应矩阵按特征缩放尺度换算回原始分辨率；以“内点数 × 内点比”为权重建最大生成树，
  沿树把各帧变换到第 0 帧坐标系，让强连接承担误差传播，不再由单条弱边承担整排误差。
- 内点少于 `weak_pair_inliers`（默认 40）的相邻帧对，以及参与定位的弱树边，
  在 `quality.warnings` 报 `weak_pair` 并指出帧对；最多逐条列出 5 对，其余汇总。
  这是拍摄重叠不足的预警，不改变拼接是否成功。
- 对非树边计算闭环残差（实际帧对变换与树上路径预测的角点平均偏差），超过
  `max_loop_residual`（默认 8px）时在 `quality.warnings` 报 `chain_drift` 并指出具体帧对；
  质量里同时给 `max_chain_residual_px`，供复核阈值（默认 10px）判定。
  `pair_graph` / `chain_residuals` 随质量 JSON 落盘；全局平差（联合最小二乘）尚未实现，
  当前先用闭环残差暴露问题。
- 每条成功帧对同时记录边验证指标：`mutual_ratio`（内点抽样、对完整特征集做反向匹配的
  互查率）、`ambiguity_ratio`（第二候选距离小于最佳 1.6 倍的内点比例），以及
  `cycle_residual_px`/`cycle_count`（所在三角形环的最大闭合残差与环数）。
  这些指标只记录、不参与选路。三角形环能发现生成树自身边的冲突，但同一环上的三条边
  会记上相同残差，定位坏边需要结合边置信度投票。
- 曝光差异和零均值归一化互相关在同一遍重叠区 warp 中计算；相关性用于识别错误配准，
  曝光差用于提示固定曝光，避免把“两帧拍到不同内容”误判为曝光不一致。
- 输出画布受 `max_output_dimension` 与 `max_output_pixels` 限制，超出时整体缩放并给出 warning。
- 合成时每个像素只取距离自身画面边界最远的一帧（距离变换权重最大者），不做全重叠区
  加权平均，避免单应残差把同一区域拍两次的内容叠成重影；仅在两帧权重相差不超过
  `_SEAM_BLEND_BAND`（归一化权重 0.02，约数像素宽）的接缝带内做线性过渡，消除硬切口。
  不生成假质量分；`score` 为 `null`。
- 任一对相邻帧失败则整体失败，保留诊断图、匹配数、内点数、重叠率、重投影误差和明确失败原因。
  匹配诊断图只在最后一对成功帧或失败帧上渲染，避免为每个帧对都做一次 `drawMatches`。

## 拼接任务（保留模块）

- HTTP 层只做参数校验和任务创建；实际拼接在 `ThreadPoolExecutor(max_workers=job_worker_count)` 中执行，默认 1 个工作线程，避免与相机抓帧线程争抢 CPU。
- 创建任务时先校验套件、`capture_ids` 数量/重复/归属和采集帧文件存在，再写 `data/jobs/{job_id}.json`，最后提交执行器；只有已持久化的任务才会执行。
- 执行时重新解析每个采集帧；若帧在任务排队后被删除，任务以 `stitching_failed`、`details.reason=capture_missing` 失败。
- 任务状态：`queued` → `running` → `succeeded` / `failed` / `cancelled`；`stage` 依次为 `queued`、`loading`、`matching`、`saving`、`completed`/`failed`/`cancelled`。
- 进度和阶段在任务线程内写回 JSON；同一任务的更新由服务级锁串行化，读取方轮询接口看到的是最近一次持久化状态。
- 取消：排队任务直接删除；运行中任务在阶段检查点收尾删除（`detect_prepared`
  内部不可打断，延迟取决于当前阶段）。运行中任务的检查点删除与检测互斥共用
  `detection.claim` 的释放逻辑。
- 删除套件前检查该套件是否有 `queued`/`running` 任务，有则返回 `409 kit_has_running_jobs`，防止任务在套件目录被删后继续写盘。检查通过后任务 JSON 直接物理删除（不归档），套件目录、图片、标注、检测记录与 run 产物一并删除。
- 成功：写拼接 JPEG（质量 95）到本次任务的 `standard/runs/{运行目录}/stitched/`、登记文件、追加 `images.json`（`kind=standard_stitched`），可选切换标准图；诊断图单独登记，不进入 `images.json`。
- 每个任务目录同时写 `run.json`（输入、状态、结果摘要），任务结束或失败时更新；不进入文件登记表。
- `set_as_standard=true` 时，若拼接成功但切换标准图失败，任务仍记为 `succeeded` 并在 `quality.warnings` 附加 `set_standard_failed`，避免丢失已生成的拼接图。
- 失败：`error` 写入稳定错误码、中文消息、`details.reason`、完整质量指标和诊断图 URL；不生成拼接图资产。
- `from-stitch` 会核对“该图片属于本套件且来自成功拼接任务”，通过后才切换标准图；任意其他图片返回 `422 image_quality_rejected`。
- 启动时扫描任务目录：拼接/处理任务的遗留 `queued`/`running` 改为 `failed`，
  错误码 `job_interrupted`；检测任务按规则直接删除任务与产物，不留记录。
- 进程退出时 `shutdown(wait=False, cancel_futures=True)`；被取消的排队任务在下次启动时按中断处理。

## 板面处理流水线

- 输入：单张套件图片（2026-11-14 起拼接已从产品流程摘除，不再接受采集帧）。
- `PreparationService` 只接收图像，调用 `extract_board` 得到矫正板、真实外轮廓、
  四边形/外接框、旋转角、单应矩阵和质量；失败时抛 `PreparationError`，由流水线映射阶段码。
- 矫正图按真实外轮廓压暗板外像素（缺口、圆角、异形边都保留），`quad` 只用于
  确定旋转/透视坐标系；`mask` 按外轮廓填充，`contour` 随 `preparations.json` 持久化。
- 矫正图以 JPEG 95 写入本次任务的 `runs/{运行目录}/processed/` 并登记文件表，但不追加 `images.json`；
  处理记录写入 `preparations.json`，包含 `preparation_id`、来源、板面几何和选项。
- 板面准备路径只处理单张输入；拼接产物（历史数据）可按普通图片进入处理。
- 标准板处理失败码为 `processing_board_failed`，阶段 `preparing`。

## 标准模板与检测

- 冻结模板：`TemplateService.freeze(kit_id, preparation_id)` 读取处理记录，
  写入 `kit.standard_template`（含 `id`、`version`、来源、矫正图、板面几何、选项），
  并把 `standard_image` 指向来源图。模板是检测的坐标基准。
- **2026-11-12 起冻结只在发布时发生**：处理标准图只写 `standard_preparation`，
  `KitService.publish` 检查通过后把该 preparation 冻结成模板（`preparation_id`
  未变则跳过）。手动冻结接口 `POST /kits/{id}/standard-template` 已在 2026-11-29
  按拍板删除，调用返回 404；服务方法仅保留给内部与测试构造。
  标注坐标系的判定顺序是 `standard_preparation` → `standard_template`
  （`KitService._answer_rectified_image_id`），发布检查用它拦错位标注。
- 检测创建前校验套件有模板或旧标准图，来源二选一：
  `preparation_id`（复用已准备板）、`image_id`（套件图片）。
- `ProcessingPipeline.run_detection` 只做顺序与阶段映射：
  加载模板 → 板面准备 → `DetectionService.detect_prepared`。
  服务之间不互相调用；流水线把板面失败映射为 `normalize_moving_board_failed`，
  对齐失败映射为 `normalize_alignment_failed`。
- `TemplateService` 按 `(template_id, AlignOptions)` 缓存模板矫正图与 SIFT 特征，
  容量来自 `PCB_REFERENCE_CACHE_SIZE`（默认 8）；重新冻结模板会生成新键。
- 旧套件没有 `standard_template` 时兼容“标准图 + 即时 `prepare_reference`”，
  返回 `legacy:<标准图ID>` 模板 ID 和 `legacy=true` 报告标记。
- 成功时保存对齐图（JPEG 95）、叠加图（JPEG 90）到 `detection/runs/{运行目录}/processed/`，
  报告 JSON 写入同一任务的 `report/`；派生图/报告只登记文件表，不追加 `images.json`。
- `ReportService` 输出模板版本、阶段质量、产物 URL 和 `evaluation`；
  `EvaluationService` 调 `RegionEvaluator` 对模板坐标系下的 `confirmed` 标注逐框比对，
  逐框出 `pass` / `shifted` / `changed` / `unknown` 与分数；2026-11-29 起
  `backend/vision/scoring.py` 按**元件扣分制**出总分（每件 100/N，按缺陷严重度
  扣分，超过 98 封顶；四维只展示不参与总分），任一元件 `unknown` 时不出总分、
  `review_required=true`。电解电容另用白条纹极角判装反（`polarity.py`）。
- 模板没有矫正图时（如未发布套件走 legacy 路径）`evaluation` 返回
  `template_has_no_rectified_image`，不出元件结论；正常流程只在 `ready` 套件上检测。
- 证据图由 `evaluation_draw` 绘制、任务层保存：总览图一张，
  逐项对比图只对非 `pass` 项生成；绘制/保存失败只丢图，不改变结论。
- 模板逐框比对是 MVP 备用引擎（`engine=template_compare`），不做元件识别，
  阈值只经合成场景验证；标注不在模板坐标系时只计数跳过。

## 检测记录与回收站

- 每完成一次检测写一条记录到 `detection_records.json`：成功与业务失败都写，
  取消与未知中断不写（后两者任务和产物已被删除）；按 `job_id` upsert。
- 记录只存摘要（来源、模板、评估计数、告警数、`review_required`、错误），
  详情按 `report_file_id` 回读 run 目录里的报告快照，列表接口不被大 JSON 撑大。
- 删除记录进回收站：`TrashStore` 把 run 目录整体移入
  `data/trash/{kit_id}/{record_id}/run/`，同时暂存记录原文、任务 JSON、
  被摘除的 `file_registry` 登记项和关联的 `preparations.json` 记录；
  `file_id` 保持不变，还原时按反向顺序写回。
- 还原先移回 run 目录，再写回登记、任务、处理记录与记录条目；目标已存在时
  直接失败，避免写脏。条目不存在返回 `trash_record_not_found`；还原时记录已存在
  返回 `detection_record_restore_conflict`。
- 过期清理（`PCB_TRASH_RETENTION_DAYS`，默认 7 天）在启动时与每次删除/还原后
  各跑一次；`list`、`restore`、彻底删、清空都按套件隔离。
- 套件删除不走回收站：套件目录与任务 JSON 直接物理删除，该套件已进回收站的
  条目也一并清除（套件不存在后这些条目已不可达）。

## 旧代码边界

- `backend/ui/`、`main_teacher.py`、`main_student.py`、`core/` 下的旧业务模块保留原位作为参考。
- 新 API 只导入 `backend/core/errors.py` 和 `backend/core/logging.py`。
- 旧模块使用 `from utils.path_manager import ...` 的相对运行方式，与新的 `backend.*` 包导入并存，互不影响。
- 不删除旧代码；需要迁移的纯逻辑（BOM 位号展开、SIFT 对齐）在后续切片中抽取并重写测试。

## 能力自检

- `GET /api/v1/system/capabilities` 不返回静态配置：Python/torch/CUDA 由当前进程探测，
  相机调用 `CameraService.list_devices()`，模型权重扫描 `models/`。
- 依赖对照读取 `backend/requirements.txt` 的 `package==version`，与
  `importlib.metadata.version()` 比较；缺失和版本不一致都进入 `issues`。
- 启动时执行同一份依赖检查并写警告日志；接口探测失败只影响对应字段，不抛 500。

## 尚未决策/未实现

- 检测任务已产出板面处理/配准结果、报告与模板逐框评估（MVP）；前端逐张提交、
  串行执行已可用，**批量端点与结果汇总尚未实现**（2026-11-06 拍板不新增批量端点）。
  评估阈值已用两块真实板的同板重拍做初步标定
  （分类阈值 + 板外背景过滤，近黑/近白都判 unknown），但缺少真实缺陷样本，
  漏检率尚未验证。
- 标注必须绑定标准模板 ID/版本；模板变更后的标注失效提示尚未实现。
- BOM 解析与逐位号展开（已确认方向：`R1-R6` 展开为 6 条 Item）。
- 任务优先级与并发数配置；运行中取消只在阶段检查点生效，`detect_prepared`
  内部无法打断，真实生效延迟待真实相机实测（约定 2026-10-30）。
- 相机参数锁定（曝光/白平衡/对焦）与设备友好名称。
- 元件类型识别与计分规则；逐框评估（`RegionEvaluator`）已实现，但没有总分。
- 正式 Vue 工程（`frontend/src`）已接入 `/api/v1` 并靠 Vite 开发代理联调，
  但尚无构建产物；后端不再内置简易页，需要托管其构建产物时用 `PCB_FRONTEND_DIR`
  指定目录（未设置或目录不存在则不挂载）。前端实现与模型训练自 2026-10-27 起由同事负责。
