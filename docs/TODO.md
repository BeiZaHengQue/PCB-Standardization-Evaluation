# TODO

## 已完成（2026-10-20）

- [x] 只读审计真实仓库、依赖、Git 状态
- [x] FastAPI 应用工厂与唯一启动入口
- [x] 每请求 `request_id`、`X-Request-ID`
- [x] 统一成功/错误响应，覆盖 FastAPI 默认 422
- [x] 套件创建、列表、详情、修改、删除
- [x] 标准图 JPEG/PNG 上传、解码校验、大小/像素限制
- [x] 图片列表、按 `file_id` 访问
- [x] 本地 JSON + 目录持久化、原子写、上传回滚
- [x] 删除套件清理图片和文件登记
- [x] pytest：38 个用例通过
- [x] 真实 uvicorn 进程 health 验证
- [x] README / 架构 / API 口径 / 开发记录

## 已完成（2026-10-20，拼接优先）

- [x] 纯拼接引擎 `backend/vision/stitcher.py`
  - [x] SIFT + FLANN + Lowe ratio + RANSAC 相邻帧配准
  - [x] 特征尺度单应换算回原图、顺序单应链、画布边界计算
  - [x] 距离变换权重按帧选区合成（接缝窄带过渡），避免重叠区平均产生重影、输出尺寸/像素上限
  - [x] 模糊、重叠区域曝光差、特征不足、重叠不足、几何异常、输出过大等失败原因
  - [x] 每帧清晰度/亮度、每对匹配数/内点数/重叠率/重投影误差、诊断图
  - [x] 合成 PCB 重叠切片测试 10 个用例，全量 48 passed
- [x] 硬件探测：OpenCV 4.13、SIFT/Stitcher 可用；本机多个相机索引，index 0 最高 1280×720（疑似电子显微镜）
- [x] 相机设备枚举（OpenCV DirectShow，0..3，缓存 5s，不伪造设备名）
- [x] 采集会话：打开、查询、同设备互斥、关闭、退出释放、重启遗留会话恢复
- [x] 后台抓帧线程 + JPEG 快照预览（`GET .../preview`，契约补充）
- [x] 逐帧 JPEG 保存、文件登记、序列与 label、帧列表
- [x] 读帧连续失败自动关闭会话并记录 `last_error`
- [x] 真实 index 0 验证：1280×720 打开、预览、拍摄、文件访问、关闭均成功
- [x] 相机测试 11 个用例，全量 59 passed

## 已完成（2026-10-20，拼接任务闭环）

- [x] 异步拼接任务：持久化到 `data/jobs/{job_id}.json`、单工作线程、进度/阶段更新
- [x] `POST /kits/{kit_id}/stitching-jobs`（202）、`GET /stitching-jobs/{job_id}`、`GET /jobs/{job_id}`
- [x] 拼接结果落盘、文件登记、追加套件图片列表（`standard_stitched`）
- [x] 失败原因、质量指标与诊断图 URL 通过任务 `error.details` 返回
- [x] 重启时遗留 `queued/running` 任务标记 `failed`，错误码 `job_interrupted`
- [x] `POST /kits/{kit_id}/standard-image/from-stitch`，只接受本套件成功拼接图
- [x] 拼接任务与 from-stitch 测试 7 个用例，全量 66 passed

## 已完成（2026-10-21，系统能力自检）

- [x] `GET /api/v1/system/capabilities`：真实探测 Python、torch、CUDA、摄像头、拼接与检测器状态，不硬编码
- [x] `dependencies`：逐项对照 `backend/requirements.txt` 与实际安装版本，返回缺失/版本不一致明细
- [x] 启动时执行依赖自检并写警告日志，避免环境问题只在请求时才暴露
- [x] 修复 `backend/requirements.txt` 的 `pyqt5_sip==2.18.0` 版本号错误（应为 `12.18.0`）
- [x] 能力测试 7 个用例

## 已完成（2026-10-22，板面处理与全流程）

- [x] `ArtifactService` 统一派生图/来源图/报告 JSON 的写盘、登记与回滚
- [x] `StitchingService` 抽出采集帧校验、读取、拼接与结果保存
- [x] `PreparationService`：单图或多帧输入 → 板面提取/旋转透视矫正 → `preparations.json`
- [x] `POST/GET /kits/{id}/processing-jobs`、`GET /processing-jobs/{job_id}`
- [x] `POST /kits/{id}/standard-template`：从处理结果冻结带版本标准模板
- [x] `TemplateService`：模板读取、`(template_id, AlignOptions)` 特征缓存、旧标准图兼容
- [x] `DetectionService` + `ProcessingPipeline`：先加载模板，再处理待测板并对齐
- [x] 检测来源支持 `preparation_id` / `image_id` / `capture_ids` 三选一
- [x] `ReportService`：输出模板版本、阶段质量、产物与 `evaluation=not_available`
- [x] `GET /detection-jobs/{job_id}/report`
- [x] 处理/模板/检测/报告测试；全量 132 passed
- [x] `tools/detection_selftest.py` 改为“标准板处理 → 冻结模板 → 检测 → 报告”
- [x] 删除已被新流水线取代的 `NormalizationService`；纯视觉 `vision/normalization.py` 保留
- [x] 板面提取保留真实外轮廓：`contour` 落盘、`mask` 按轮廓填充、矫正图板外压黑；
      联合 `saturation | value` 分割补回焊盘/丝印/磨损等低饱和区域；四点逼近不包住
      凸包时退回最小外接矩形；L 形异形板测试（全量 134 passed）
- [ ] 用真实 PCB 逐张复核轮廓（圆角、缺口、磨损、反光导致的局部内缩），
      并决定是否引入背景颜色建模或轮廓后处理
- [ ] 异形板的透视展开（当前异形板只做旋转矫正）

## 已完成（2026-10-22，数据目录可读性）

- [x] 任务产物按 `{standard|detection}/runs/{时间}_{任务短ID}/{类别}/` 归档，
      类别为 `stitched` / `processed` / `report`，每次任务写 `run.json`
- [x] 上传标准图改为 `standard/uploads/upload_{时间}_{短ID}.png|jpg`
- [x] 相机会话改为 `sessions/{时间}_{会话短ID}/session.json` + `frames/{序号}_{短ID}.jpg`
- [x] 旧版 `images/`、`captures/`、UUID 会话目录继续可读（以 file_registry 路径为准）
- [x] 全量 139 passed

## 已完成（2026-10-22，待测图上传与标准来源约束）

- [x] `POST /api/v1/kits/{kit_id}/images`：待测图上传，`kind=detection_uploaded`，
      落在 `detection/uploads/`，不修改标准图/标准模板，失败自动回滚
- [x] 上传逻辑抽出 `ImageService._store_uploaded_image`，标准图与待测图共用校验、落盘、登记与回滚
- [x] 标准模板冻结拒绝待测上传图来源：`422 standard_source_invalid`
      （标准图、拼接图、相机采集图仍可冻结）
- [x] `ImageKind` 增加 `detection_uploaded`；API 契约同步新接口、新错误码
- [x] `quality.review_required`：任务成功与质量可用分离；拼接/板面处理/检测结果与报告
      均带标记，规则由 `PCB_REVIEW_WARNING_CODES` 配置（默认不含 `chain_drift`）
- [x] 告警统一带 `stage`：拼接 `stitching`、设标准图失败 `saving`、板面处理
      `preparation`、检测 `reference_board`/`moving_board`；抽出 `with_stage`
- [x] 报告顶层 `warnings` 按阶段汇总拼接与检测告警，板面告警不重复
- [x] 测试：上传成功/校验/回滚、待测图可检测但不能冻结模板、复核规则、告警阶段与报告聚合（全量 160 passed）
- [x] 按真实会话定档 `chain_drift` 复核：16.5px 以上确认可见错位、7.9px 以下未见，
      默认阈值 10px，可用 `PCB_CHAIN_DRIFT_REVIEW_PX` 调整或关闭
- [x] 拼接质量返回 `max_chain_residual_px`；检测输入为采集帧时返回 `quality.stitching`
- [x] 取消 `capture_ids` 的 200 帧硬上限，改为 `PCB_MAX_CAPTURE_FRAMES`（默认 500），
      超限返回 `422 capture_limit_exceeded`（全量 162 passed）
- [x] 对齐稳定性复核（2026-10-26）：`stability_runs=3` 多次「匹配 + RANSAC」取内点
      比例最高的一次；内点比例低于稳定线 `PCB_ALIGN_REVIEW_INLIER_RATIO`（默认 0.55）
      时输出 `align_marginally_stable` 并标 `review_required=true`。实测不稳定来源是
      FLANN 索引而非 RANSAC；同板 0.83~0.90、同型号不同板 0.27~0.30（全量 234 passed）
- [x] 对齐通过线下调 0.30→0.25（2026-10-26）：压在同型号不同板实测下沿
      （多次取最优 0.2632~0.3041）之上，跨板才能进评估；跨板通过后必然低于稳定线，
      一律带 `align_marginally_stable` 复核
- [x] 元件评估相似度换成归一化互相关（2026-10-26）：照 PyQt 旧实现改用
      `TM_CCOEFF_NORMED` 最高分 + 短边 1/3 外扩 + 低对比度 CLAHE，删掉灰度 SSIM；
      阈值按 34 个跨板框与「板面最远处作错件」对照分布重新标定
      （`SolderJoint=0.40, ComponentBody=0.41, Lead=0.52, MountingHole=0.50`），
      `region_shift_px` 5→15（跨板形变实测 0~14.32px）。实测跨板
      23 pass / 1 shifted / 7 changed / 3 unknown，自比对 31 pass / 3 unknown
      （全量 236 passed）
- [x] 焊点不可靠显式化：评估存在焊点标注时输出 `region_solder_joint_unreliable`，
      `evaluation.warnings` / `evaluation.review_required` 与报告顶层同步汇总
      （实测跨板焊点真实分布 0.225~0.498 与错件 0.091~0.512 完全重叠）
- [ ] 板面整洁度独立指标：把污渍、残胶、氧化从元件判定里剥离（低频 LAB ΔE +
      高亮低饱和/暗棕占比，实测待测板残胶占比是标准板 4 倍）；需要更多板标定阈值
- [ ] 跨板对齐鲁棒性：SIFT 内点比例只有 0.26~0.30，当前靠降门槛通过；
      可评估用板框约束或 ECC 精修替代/补强 SIFT

## 已完成（2026-10-25，自动标注接口）

- [x] 检测适配层 `backend/vision/detector.py`：YOLO 权重延迟加载、CUDA 可用走 GPU、
      推理失败抛 `DetectorError`，不返回假框
- [x] 标注契约 `backend/schemas/annotation.py`：`bbox_norm` 越界校验、PATCH 空对象与
      显式 null 拒绝、批量复核入参校验
- [x] `AnnotationService`：list（支持 `image_id`/`status`/`source` 过滤）/create/
      update/delete/bulk_review/auto_annotate
- [x] 自动标注合并规则：`confirmed` 永不覆盖、`rejected` 重跑不复活、默认只替换旧
      `source=detector` 候选；图片优先模板矫正图，其次标准图
- [x] `POST /kits/{id}/annotations/auto` 返回 `202` 与 `auto_annotation` 任务；
      `GET/POST/PATCH/DELETE /annotations`、`POST /annotations/bulk-review`
- [x] 上传标准图 / 拼接图设为标准图时，`auto_annotate=true` 真正创建自动标注任务；
      模型不可用只返回 `model_not_ready` 警告，标准图仍保存成功
- [x] 能力自检 `detector` 改为反映真实状态（权重 + ultralytics）；
      `PCB_DETECTOR_WEIGHTS` / `PCB_DETECTOR_IMGSZ` / `PCB_DETECTOR_CONF`
- [x] 标注测试 9 个用例：CRUD、越界、部分更新、批量复核、假检测器自动标注与合并规则
- [x] GPU 环境：torch 2.14.1+cu126、torchvision 0.29.1+cu126，CUDA 12.6，
      RTX 4050 Laptop 6GB；`torch.cuda.is_available()` 为 True
- [x] imgsz 实测对比（同张 2707×1103 图）：896→7 框、1280→11、1600→42、
      1920→69、2560→163；显存峰值 1920→0.75GB、2560→1.96GB。默认改为 `1920`
- [x] 真实权重 + GPU 端到端验证：`product_flow_selftest.py` 全流程通过，
      自动标注 0.54s 产出 69 个候选框（SolderJoint 47、ComponentBody 8、
      MountingHole 7、Lead 7），bbox 全在 `[0,1]`，留存
      `data/test_runs/product_flow_20261025_142131/`
- [ ] 切片推理（SAHI）二阶段优化：大图小目标漏检
- [x] 元件评估接入（MVP）：`RegionEvaluator` 模板逐框比对作为备用引擎，报告标记
      `engine=template_compare`；只评估模板坐标系下的 `confirmed` 标注，输出
      `pass`/`shifted`/`changed`/`unknown` 与分数，不出总分
- [ ] 最小静态标注页：画布上增删、拖动、缩放候选框并确认

## 已完成（2026-10-25，测试留存规范）

- [x] 新增 `tools/run_tests.py`：每次测试创建 `data/test_runs/<时间>_<label>/`，
      留存 `meta.json`（分支/提交/脏文件/Python/命令/耗时/退出码）、`stdout.log`、`junit.xml`
- [x] 三个自测工具（拼接/检测/全流程）默认输出统一到 `data/test_runs/`，每次自动建子目录
- [x] 首次留存：180 passed，40.40s，commit `d2c7864`
- [x] `data/` 为本地运行数据，留存记录不入库

## 已完成（2026-10-24，拼接冻结与全流程自测）

- [x] 接入 ECC 边精修、全量 BA20、接缝 mesh 位移场与光度补偿硬选渲染（`aa76cfb`）
- [x] 新增无相机全流程自测 `tools/product_flow_selftest.py` 与拼接基线
      `tools/baselines/stitching_v1.json`（`d2c7864`）
- [x] 六会话 HTTP 回归连续两次结果一致；`40d777e3` 接缝 3.75→0.73px / 9.21→3.75px，
      全图 p90 3.17→0.98px；下游板面提取 6/6
- [x] 冻结 `stitch-v1.0.0`；规则：拼接行为改动必须重跑基线并打新 tag
- [x] 全量 180 passed

## 已完成（2026-10-23，拼接 P0：确定性、并行与弱边告警）

- [x] 每个帧对固定 RANSAC 随机种子，同一输入多次运行结果完全一致
- [x] SIFT 提取与帧对匹配线程池并行（自动封顶 8 线程，可设 `match_workers=1` 串行）；
      205 帧会话 54.2s → 20.1s，1/4/8 线程质量 JSON 与输出图像逐字节一致
- [x] 诊断匹配图只渲染最后一对成功帧或失败帧，去掉逐对 `drawMatches` 固定开销
- [x] 新增 `weak_pair` 告警（默认内点 <40）：弱相邻帧对 + 弱树边，最多逐条列 5 对
- [x] 复审结论与 P1 方案落 `docs/plans/拼接方向复审_20261022.md`
- [x] 全量 167 passed

## 阶段 B（板面提取/矫正单独验证：2026-10-25 自动化完成，2026-10-26 复核冻结）

- [x] 固定六会话拼接图样本集到 `data/test_runs/board_v1/inputs/`，
      `--rebuild` 可重建；`inputs/manifest.json` 记录会话、帧数与画布
- [x] 合成真值量化：已知角度/板面尺寸，角度误差 ≤0.5°、尺寸误差 ≤1%、
      掩码 IoU ≥0.98（九个场景全部达标，实测最差 0.08° / 0.38% / 0.9948）
- [x] 边界用例：强反光、非矩形遮挡、异形板、贴边、低对比、圆形板、背景带
      （新增 `glare` / `occluded` / `round` / `background-band` 四个合成场景，
      全量 196 passed）
- [x] 产出基线 `tools/baselines/board_v1.json` 与报告
      `docs/plans/阶段B_板面提取验证_20261025.md`；`tools/board_selftest.py`
      复跑两次逐项一致
- [x] 修复分割通道评分缺陷：`contrast` 跨通道不可比，导致 `saturation`
      候选压黑板面（`ab71723d` 面积比 0.8100→0.8976、实心度 0.9037→0.9975，
      矫正图黑块消失）
- [x] 修复目视复核发现的三类缺陷（2026-10-25 第二轮）：
      `shape = saturation | value` 会把饱和度相近的板外背景带并进轮廓
      （`be2a9a67` 顶部凸到画布 y=0）→ 亮度掩码单独作为候选参与评分；
      轮廓简化容差 21–27px 把圆弧切成折线并压黑弦外板面
      （`40d777e3` 偏差 14.3px、`d5bae9eb` 17.1px）→ 掩码改用未简化轮廓，
      `contour` 简化弦高上限 1.5px
- [x] 人工目视复核六张 `*_overlay.jpg` / `*_rectified.jpg`（北子确认通过；
      第一轮复核提出的背景误提取、切边、圆边多边形化均已修复）
- [x] 冻结 `board-v1.0.0`：基线 `tools/baselines/board_v1.json`；板面提取行为
      改动必须重跑 `tools/board_selftest.py` 并打新 tag

## 阶段 C（拼接与提取矫正联调，2026-10-26 完成）

- [x] 定义两条输入路径：先拼接 + `image_id`，与 `capture_ids` 一步走；
      确认两者最终走同一个 `PreparationService.prepare`
- [x] HTTP 单测：同一组 4 帧合成采集走两条路径，拼接图逐字节一致，
      矫正尺寸/角度/通道/面积比/实心度/quad 在容差内（197 passed）
- [x] 真实六会话自测 `tools/stage_c_selftest.py`：角度差 ≤0.16°、
      quad 差 ≤5.41px、mask IoU ≥0.99916，六会话全部达标
- [x] 明确验收口径为“语义一致”：JPEG 往返会让矫正尺寸最多差 1px（真实）/
      5px（合成锐边），不要求像素级相同
- [ ] 真实六会话走完整 HTTP 两条路径（当前真实数据只到 vision 层，
      任务编排改动后补）

## 阶段 D（产品全流程，进行中）

- [x] 三种检测输入一致性：`capture_ids` / `preparation_id` / `image_id`
      对齐画布尺寸完全一致，像素 mean_abs ≤5/255，报告同构（2026-10-26，
      198 passed）
- [x] 核实已有覆盖：重启遗留任务 `job_interrupted`、检测失败原因、会话恢复
- [x] 任务列表 `GET /jobs`：`kit_id`/`type`/`status` 过滤、分页、按创建时间倒序，
      列表项不返回 `result`
- [x] 任务取消 `POST /jobs/{job_id}/cancel`：仅 `queued` 可取消，工作线程取出时
      再查一次状态并跳过；`running`/终态返回 `409 job_not_cancellable`
- [x] 删除套件时检查排队/运行中任务（`409 kit_has_running_jobs`），
      `details` 带 `count` 与最多 5 条任务摘要
- [x] 创建幂等（窄版本）：同套件、同类型、同 payload 且任务仍在 `queued`/`running`
      时复用已有任务并返回 `deduplicated=true`；任务结束可重新提交
- [ ] 并发与优先级（当前单工作线程；运行中任务不支持中断取消）
- [x] 真实标准图/待测图端到端验证：两组真实同板会话（`0ced4a7e`→`ab71723d`、
      `d5bae9eb`→`ee181124`）走完整 HTTP 流程通过，评估 `available`，
      证据图可下载（2026-10-26，226 passed）
- [x] 评估阈值初步标定（2026-10-26）：按两块真实板同板重拍（138 框）取金属反光
      类别的 10% 分位，SolderJoint 0.72 / ComponentBody 0.82 / Lead 0.83，其余 0.85；
      板外黑边（近黑占比 ≥0.3）判 `unknown`；位移容差 3→5px（全局重投影 1~1.5px）。
      同板非 pass 从 23/110 降到 10/110、8/28 降到 4/28
- [ ] 评估泛化验证：需要多板型 + 真实缺陷样本（缺件/错件/偏移），当前只用
      “错位补丁”代理验证大变化可检出；换镜头/换光照后阈值需重标
- [x] 六张真实拼接图泛化对比（2026-10-26，`tools/eval_generalization_selftest.py`）：
      对齐层同板可对齐（内点比例 0.69~0.92）、换板直接拒绝（0.26~0.27）；
      评估层自比对 80/80 通过，但同板重拍 10x8 网格只有 4/80 通过——拼接局部
      形变中位 3.0px、p90 13.15px 是主因；检测模型红板 1~6 框（绿板 100~110 框），
      自动标注在新板型上不可用。详见 DEVELOPMENT_LOG 同日记录
- [ ] 检测模型补数据/换模型：当前权重对红板基本不出框，蓝板召回低，绿板可用
- [ ] 拼接局部形变治理（北子 2026-10-26 明确“先不管”，记录在此）

## P0 剩余（建议顺序）

- [ ] `POST /kits/{kit_id}/publish`：按 `publish_check` 规则阻塞或发布，返回风险
- [ ] 标准图重传后 `ready → annotating` 的前端提示与重新发布流程
- [x] 删除套件时检查运行中任务（`409 kit_has_running_jobs`，已在阶段 D 完成）
- [x] 简易前端（2026-10-26）：`frontend/mvp/index.html` 零依赖单页，后端把
      `frontend_dir`（默认 `frontend/mvp`）挂到 `/`，同源点通
      套件→标准图→模板→自动标注→确认→待测图→检测→评估/证据图
- [ ] 前端实际联调，确认 CORS、错误码、字段结构（正式版仍由前端同事的 Vue 工程做）

## 延后（本轮交付不做）

### 位号识别（2026-10-25 决策）

不做。现有条件只能靠先拍一张空板、用丝印判断位号位置，再和贴装板比对；
这会显著增加采集流程与对齐复杂度，而当前目标只是**稳定框住元器件**。
标注里的 `reference_designator` 保留字段，人工可填，模型不产出。

### BOM 关联

BOM 自动关联按 2026-10-22 决策移出近期目标，不依赖 BOM 完成检测主流程；
原 P0 内容保留备查，需要时再排期：

- [ ] BOM 上传/解析/读取：CSV（`utf-8-sig`/`gb18030` 回退，逗号/制表符分隔），
      列识别失败 `422 bom_columns_unrecognized`，无法提取位号时返回 `422`
- [ ] 位号范围逐条展开（`R1-R6` → 6 条，`quantity=1`，原行保留在 `raw_fields`）；
      “数量”列与展开数冲突时只告警
- [ ] `PATCH /bom/items/{item_id}`

## 已完成（2026-10-22，拼接改为帧对图）

- [x] 用顺序链结果估算任意两帧的预测重叠率，只对重叠 ≥15% 的帧对做匹配
      （保留全部相邻对，每帧额外边数上限 3），特征沿用按帧缓存
- [x] 额外帧对走现有质量门槛复核（内点/重叠率/相关性/重投影），失败只丢弃该边
- [x] 用内点数×内点比作权重建最大生成树，误差优先摊给强连接；排间不再由单条弱边承担
- [x] 对非树边计算闭环残差，超阈值时在 `quality.warnings` 返回 `chain_drift` 与具体帧对
- [x] quality JSON 增加 `pair_graph` / `chain_residuals`；先补数据，再决定是否做全局平差
- [x] 新增 MST 选边、树变换方向、闭环残差、边记录 schema 的单测（全量 146 passed）
- [x] 18 个真实会话重跑：15 通过，3 个失败与改动前一致（拍摄问题），无回归；
      留一法外推误差均值 12.7px → 7.6px，15 个会话中 9 个改善

## P1（当前优先级：图像处理全流程与稳定性）

- [ ] 拼接 P1：冗余帧对图 + 边验证 + 鲁棒全局平差（详见
      `docs/plans/拼接方向复审_20261022.md` 第九节）
  - [x] spike：OpenCV Stitcher SCANS 全分辨率在 4 个真实会话上几何连贯，
        但 `ee181124` 丢帧、无逐对指标、16 帧 49s，不作为产品实现
  - [x] spike：自研 similarity/affine + Huber 原型在 `ee181124`/`40d777e3` 上
        目视消除大部分重复芯片，单次 0.1–0.8s；但 `ab71723d` 被 527px 错边拉垮，
        `c5ac6301` 的 affine 反而变差 → 边验证和稳定求解器是前置条件
  - [x] 边验证指标：内点反向互查率、第二候选歧义度、三角形环闭合残差；
        只记录不参与选路（21 会话离线：歧义度可区分强弱边，互查率单独不可用，
        环残差需结合置信度投票才能定位坏边）
  - [ ] 环冲突投票 + 冲突边降权（默认关闭，先离线 A/B；误杀比例按实际结果再决定）
  - [ ] 图结构补 `i→i+2`、`i→i+3` 冗余边；预测只用于提议，不用于定论
  - [ ] 平差优先 similarity + 信赖域/线搜索，affine 仅作备选；透视明确时才升 homography
  - [ ] 验收：固定样本目视 A/B + 最大闭环残差 ≤5px、p95 ≤3px、无可见重复焊盘、
        耗时 ≤ 现状 1.5 倍
- [ ] 采集时重叠门控：拍下一帧立即估算与上一帧的重叠/匹配质量，
      低于阈值（建议重叠 <25%）提示补拍；先在后端与自测脚本落地
- [ ] 评估拼接图“右侧像被压过、略向右后倾斜”的现象（用户 2026-10-22 观察）：
      用 P1 平差结果的板边直线度/角度对比，区分单应累计残差与拍摄透视

- [x] 相机设备枚举与采集会话（真实打开、关闭、错误上报）
- [x] 实时预览接口 `GET /camera/sessions/{id}/preview`（JPEG 快照，需前端同步）
- [x] 多帧保存（保留原帧）
- [x] 每帧删除接口（删除元数据/登记/文件，剩余 sequence 连续重排，全量 69 passed）
- [x] 6 帧 / 9 帧蛇形拍摄 + JPEG 压缩合成用例，验证顺序单应链累积（全量 71 passed）
- [x] 修复 `set_as_standard` 失败时 `set_standard_failed` 未写入 `quality.warnings` 的问题（全量 72 passed）
- [x] 拼接引擎按帧缓存 SIFT 特征，避免相邻帧重复提取
- [x] 修复 640×480 采集导致的拼接纵向拉伸：未指定分辨率时默认请求 1280×720，会话记录 `requested_*`/`actual_*`，自测脚本默认 16:9
- [x] 相机采集请求 MJPG + 30 FPS 并回读 `fps`/`fourcc`；会话返回实测 `read_fps`；自测预览页改为约 15 FPS（全量 78 passed）
- [x] 真实显微镜（index 1）验证完成：预览流畅、拼接测试通过（2026-10-21）
- [x] 特征对齐模块 `backend/vision/alignment.py`：测试图透视变换到标准图坐标系，
      缩放坐标求解后换算回原图，输出质量指标与失败码（全量 89 passed）
- [x] PCB 板提取 `backend/vision/board.py`：饱和度/灰度 Otsu 双通道与双极性候选、
      最大外轮廓、四边形逼近（退回最小外接矩形）、旋转与透视矫正；输出裁剪图 +
      原图坐标 mask/quad/bbox/angle，触边/占比/低对比度/实心度/缩放告警；
      15 个测试，三张真实拼接图验证通过（与能力自检合并后全量 111 passed）
- [x] 归一化流水线 `backend/vision/normalization.py`：标准图/待测图分别提取板面，
      待测板对齐到标准板坐标系；失败时给出阶段（`reference_board` / `moving_board` /
      `alignment`）与底层 `cause_code`，不返回半成品图像；12 个测试（全量 124 passed）
- [x] 把归一化接入检测任务：`POST/GET /kits/{id}/detection-jobs`，标准板矫正图与 SIFT 特征
      按 `(kit_id, 标准图 ID, NormalizeOptions)` 做进程内 LRU 缓存（`PCB_REFERENCE_CACHE_SIZE`，
      默认 8），结果返回 `reference_cache_hit`；对齐图与叠加图单独登记，不进入套件图片列表；
      检测任务测试 4 个用例（含导入副作用回归测试，全量 129 passed）
- [ ] 用真实标准图/待测图验证“标准图必须带背景”的约束，并确认前端提示文案
- [ ] 稳定性测试：固定条件下多次重复拍摄，人工审核拼接/提取/对齐结果并记录成功率
- [x] 用真实 PCB 多帧复调拼接门槛：拆分 `min_matches`/`min_inliers`，内点比例降到 20%，
      增加重叠区纹理相关性校验（`overlap_mismatch`）；8 组会话 6 组通过，剩余 2 组为真实漏拍/翻面
- [x] 拼接质量指标落盘：成功/失败都写任务目录的 `stitched/stitching_quality_*.json`，
      通过 `quality_report_url` 下载，含逐帧/逐对指标与本次生效参数
- [ ] 自适应分辨率：试开候选模式并实测 FPS，优先原生宽高比，输出上限 1920×1080
- [x] 无前端时的手动拼接自测脚本 `tools/stitching_selftest.py`（真实相机 720p 两张同画面跑通）
- [x] 无前端时的手动检测自测脚本 `tools/detection_selftest.py`（不需要相机；覆盖处理 → 冻结模板 → 检测 → 报告，两张真实拼接图跑通，1525×1462）
- [x] 修复仅导入 `backend.main` 就创建容器、改写真实 `logs/` 与 `data/` 的副作用：
      模块级 `app` 改为 PEP 562 惰性创建；测试运行不再向 `logs/backend.log` 追加日志
- [x] 拼接任务持久化、查询、进度、失败原因落到 API
- [x] 把拼接图设为标准图 `POST /kits/{id}/standard-image/from-stitch`
- [x] 任务取消接口（仅排队任务）与任务列表；并发/优先级配置仍未做（单工作线程）
- [ ] 真实电子显微镜校准：分辨率、视野、重叠比例、曝光/对焦锁定能力
- [ ] 前端拍摄引导：相邻拍摄方向、重叠提示、补拍循环
- [ ] 检测器适配器、BOM 关联、候选框人工复核
- [ ] 评估任务、逐项结果
- [x] 报告 JSON（含溯源、阶段质量与逐框评估结论）
- [x] 决定后端不生成 HTML 报告：只提供结构化 JSON，HTML 由前端渲染；数据与结论仍以后端为准（2026-10-22）
- [ ] 前端与契约同步（明确放到最后，前端进度暂不同步）：预览接口、
      `camera_session_not_found`/`camera_session_closed`、`camera_capture`/`standard_stitched`
      kind、会话响应新增字段、拼接任务与 from-stitch 结构

## 待实测/决策

- [ ] CUDA 12.6 + PyTorch + RTX 4050 6GB 实际可用性
- [ ] 检测模型选型、权重来源、离线加载
- [ ] BOM 与候选框关联方法及阈值
- [x] 拼接质量门槛已用 8 组真实采集会话复调（2026-10-22）；样本仍只有两块板，
      换板/换镜头后需重新验证
- [ ] 相机分辨率、视野、最佳重叠比例仍需按实际设备固化
- [x] PCB 轮廓触边启发式已实现（`board.py` 的 `board_touches_edge`），归一化流水线已带阶段标记聚合，并随检测任务结果返回
- [x] 检测任务已输出板面处理/配准结果、报告与模板逐框评估（MVP）；
      批量检测接口未实现
- [ ] “拍全 PCB”仍不能仅凭拼接自动保证：当前用质量门槛 + 完整拼接预览 + 人工确认
- [ ] 是否支持 XLSX（首版仍只做 CSV）
- [ ] 评分规则（验证前只出状态统计，不出总分）
- [ ] 前端构建产物由后端托管还是独立服务

## 已知问题

- 拼接图硬接缝处仍有曝光/照明台阶（逐帧整体亮度差很小，但渐晕和局部反光会形成可见边界），
  需要做增益链/光照补偿。帧对图的生成树已把多数长链漂移从 30px 级降到 10px 级，
  但个别会话（如 `d5bae9eb`）的生成树会绕开弱相邻边，局部接缝仍可能错位；
  彻底消除需要全局平差。
- 用户观察到拼接图右侧有轻微“被压/向右后倾斜”的观感（2026-10-22），尚未确认是单应残差
  还是拍摄透视，待用真实会话评估。
- `be2a9a67` 的拼接画布顶部几乎没有余量（板顶边距画布边缘约 50px），早期版本
  会把板外背景带并进轮廓并报 `board_touches_edge`；2026-10-25 第二轮修复后
  轮廓贴合板顶边、告警消失。若后续换板后画布仍不留白，这条限制会再次出现。
- 长会话（如 205 帧）中单个相邻帧对低于 15% 重叠门槛会导致整个任务失败，
  当前不输出半成品；2026-10-22 的 205 帧会话在第 156→157 帧（13.9%）处失败，需补拍。
- TestClient 对 `httpx` 的弃用 warning；当前不影响测试。
- Windows 控制台中文日志可能乱码，文件日志正常。
- JSON 锁仅进程内有效，多 worker 不安全。
- 列表接口逐套件读取标注文件，数据量大时需优化。
- Swagger UI 已禁用（离线要求）。
