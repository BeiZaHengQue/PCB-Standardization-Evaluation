# 开发记录

> 本文件按时间倒序记录。每条记录反映当时状态；当前测试数字、已实现模块和未实现清单
> 以顶部最新记录、README、TODO 和 API_CONTRACT 为准。

## 2026-10-26：元件评估换成归一化互相关，跨板第一次跑通

北子指出两点：产品语义是「拿标准板标注框去评估同型号的另一块板」，同板自比对
没有意义；而且交接前用 PyQt 做的旧版在同样的跨板上是可用的，只需微调阈值。
据此回查旧实现并重做评估相似度。

### 旧实现为什么可用

旧代码在 `backend/core/region_evaluator.py`（PyQt 版，新 API 一直没导入）：

- 相似度是 `cv2.matchTemplate(..., TM_CCOEFF_NORMED)` 的最高分，不是灰度 SSIM；
- 阈值 `th_ok=0.65`、`th_partial=0.45`、`margin=0.10`；
- 搜索窗按框**短边**的 1/3 外扩，`padding = max(10, min(w//3, h//3))`，无上限；
- 对比度低（灰度标准差 < 35）时先做 `CLAHE(clipLimit=1.5, tileGridSize=(4,4))`；
- 旧实现在状态判定里根本不用位移，只看相似度。

新实现原本是 SSIM + `ComponentBody=0.82 / Lead=0.83 / SolderJoint=0.72`，
外扩 0.15 且被 `search_max_px=24` 截断。

### 新旧在同一对跨板图上的对照

同一对图（标准板 8807836b、待测板 26c6e664）、同一批 34 个框、同一张 ECC 对齐图
（`cc=0.58685`）：

| 算法与阈值 | 结果 | 置信度 中位/最高 |
|---|---|---|
| 旧算法 0.65 / 0.45 | 13 PRESENT_OK / 13 PARTIAL / 6 PRESENT_BAD / 2 UNKNOWN | 0.547 / 0.806 |
| 旧算法 0.75 / 0.55 | 5 OK / 12 PARTIAL / 15 BAD / 2 UNKNOWN | 同上 |
| 旧算法 0.85 / 0.65 | 3 OK / 10 PARTIAL / 19 BAD / 2 UNKNOWN | 同上 |
| 新算法 SSIM 0.82（改前） | 0 pass / 31 changed / 3 unknown | 0.438 / 0.704 |

新旧分数相关性 0.649，说明两者看的是同一信号，差别在门槛位置：跨板这块板
最高只到 0.806，任何 0.85 级门槛都注定全 changed。

### 阈值标定

对 34 个框做两类分布统计：真实跨板（标准框 vs 待测同位置外扩 1/3）、模拟错件
（标准框 vs 待测板面最远处的另一个框位置）。

| 类别 | n | 真实 NCC 中位/最低 | 错件 NCC 中位/最高 | 采用阈值 |
|---|---|---|---|---|
| MountingHole | 5 | 0.877 / 0.576 | 0.274 / 0.329 | 0.50 |
| ComponentBody | 10 | 0.589 / 0.407 | 0.203 / 0.406 | 0.41 |
| Lead | 8 | 0.676 / 0.516 | 0.299 / 0.581 | 0.52 |
| SolderJoint | 11 | 0.408 / 0.225 | 0.211 / 0.512 | 0.40（不可分） |

共用阈值搜索的最优解是 0.33（误判真实 2、漏检错件 3），说明**单一阈值不可用**，
必须按类别分开。`ComponentBody` 的边界只有 0.406/0.407 之差，很窄。

位移容差同步从 5px 调到 15px：跨板实测 `offset_px` 中位 5.1、p90 13.89、max 14.32，
小于该量的位移分不清是拼接形变还是元件偏移；同板重拍实测 3~4px，不受影响。
按 5/10/15 三档实测，移位数分别是 16 / 4 / 0。

### 改动

- `backend/vision/region_evaluator.py`：分数改为 `TM_CCOEFF_NORMED` 最高分；
  搜索窗改按短边 1/3（`search_min_px=10`、`search_max_px=240`）；
  新增 `enhance_contrast*` 选项，低对比度时做 CLAHE；删除 `_ssim`；
  新增 `WARNING_SOLDER_JOINT_UNRELIABLE`。
- `backend/config/settings.py`：`region_pass_score` 0.85→0.45；
  分类阈值改为上表；`region_shift_px` 5→15；
  `DEFAULT_REVIEW_WARNING_CODES` 纳入 `region_solder_joint_unreliable`。
- `backend/services/evaluation_service.py`：`evaluation` 新增 `warnings` 与
  `review_required`；有焊点标注时产出 `region_solder_joint_unreliable`。
- `backend/services/report_service.py`：报告顶层 `warnings` 汇总评估告警
  （`stage=evaluation`），`review_required` 与评估结果取或。
- `backend/vision/alignment.py`：`min_inlier_ratio` 0.30→0.25，压在同型号不同板
  实测下沿（多次取最优后 0.2632~0.3041）之上；跨板通过后必然低于稳定线 0.55，
  因此一律带 `align_marginally_stable` 复核。

### 实测（真实图，HTTP 全流程）

| 场景 | 对齐 inlier | 评估结果 | review_required |
|---|---|---|---|
| 跨板 8807836b vs 26c6e664 | 0.2981（range 0.2727~0.2981），error 1.854px，overlap 0.9913 | 34 框：**23 pass / 1 shifted / 7 changed / 3 unknown** | true（两类告警） |
| 自比对 标准图 vs 自己 | 0.997 | 34 框：31 pass / 3 unknown | true（仅焊点告警） |

跨板分类别：ComponentBody 8 pass/2 changed、Lead 7 pass/1 changed、
MountingHole 1 pass/1 shifted/3 unknown、SolderJoint 7 pass/4 changed。
报告顶层告警实测为 `align_marginally_stable@alignment` +
`region_solder_joint_unreliable@evaluation`。

测试：`236 passed`（新增焊点告警端到端用例、亮度/对比度不敏感用例，
SSIM 数值断言按 NCC 语义改写）。

### 局限（未验证）

- 只有两块同型号板、零真实缺陷样本；错件分布是用板面其他位置模拟的**乐观**估计，
  真实错件/虚焊/立碑可能比模拟更接近正常件，漏检率未验证。
- `SolderJoint` 在跨板下两类分布完全重叠，阈值只落在真实分布中部，
  焊点结论一律要求人工复核。
- 小于 15px 的真实元件偏移在跨板场景检不出。
- 对齐门槛 0.25 让跨板通过，但没有任何机制区分「跨板真实可用」与「对错位置」，
  只能靠 `overlap_ratio`（实测 0.9913）和人工看叠加图。
- 板面整洁度（污渍、残胶）仍未从元件判定里剥离，是下一步。

## 2026-10-26：对齐稳定性复核（多次匹配取最优 + 灰区）

北子在前端实测同一对图（标准板 8807836b、待测板 26c6e664，同型号不同板）
连续检测三次，结果 0.2727 / 0.2798 失败、0.3041 通过，且通过那次
`review_required=false`。按他选定的「灰区 + 多次取一致」处理。

### 根因实测

- **RANSAC 本身不随机**：固定同一组匹配点连续 20 次 `cv2.findHomography`，
  内点数恒为 49/180，比例 0.2722，一次不变。
- **随机性来自 FLANN 的 KD-tree 索引**：同一组描述子连续 8 次
  `FlannBasedMatcher.knnMatch`，matches 163~187、ratio 0.2652~0.2955。
  日志里 165/168/171 就是它造成的。
- `cv2.setRNGSeed(42)` 后连续 8 次结果完全一致（176 matches / 50 inliers）。
- `BFMatcher` 确定性且更快给出更好结果（160 matches / 47 inliers /
  0.2938，约 52ms），但会改变匹配口径，本次未切换。
- **「多次取最优」比单次更容易越过阈值**：同一对不同板 5 次完整运行中
  1 次通过（0.3000），单次 3 次中 1 次通过（0.3046）。灰区必须兜住。

### 改动

- `AlignOptions` 增加 `stability_runs=3`（完整「匹配 + RANSAC」重复次数，
  取内点比例最高的一次）和 `review_inlier_ratio=0.55`（稳定线）。
- `AlignQuality` 增加 `warnings`、`stability_runs`、`inlier_ratio_min/max`；
  比例低于稳定线时产出 `align_marginally_stable` 告警。
- `DEFAULT_REVIEW_WARNING_CODES` 纳入 `align_marginally_stable`；
  `Settings.align_review_inlier_ratio`（`PCB_ALIGN_REVIEW_INLIER_RATIO`，默认 0.55）
  由 `Container` 传给 `DetectionService`。
- `DetectionService` 把对齐告警并入 `quality.warnings`（`stage=alignment`）；
  `normalization` 同样合并，保持两条路径口径一致。
- 简易前端在检测结果上方显示「需要人工复核」及原因，并在日志打告警码。

### 实测（真实图，新逻辑）

| 组合 | 3 次取最优 ratio | 告警 | 判定 |
|---|---|---|---|
| 同板 a9f0e378 vs 0d296c26（5 轮） | 0.8317~0.9045 | 无 | 通过，无需复核 |
| 同板单次（3 轮） | 0.7649~0.7962 | 无 | 通过 |
| 同型号不同板 8807836b vs 26c6e664（5 轮） | 0.2717~0.3000，1 轮通过 | 通过那轮带 `align_marginally_stable` | 通过但强制复核 |

稳定线 0.55 的依据：同板最低 0.79、不同板最高 0.30，取中间偏保守值；
样本仍只有两块板，后续需补测。

验证：全量 `234 passed`；新增
`test_repeated_matching_keeps_best_attempt`、`test_alignment_below_review_ratio_requires_manual_review`、
`test_stable_alignment_has_no_review_warning`、
`test_marginal_alignment_marks_detection_for_manual_review`（HTTP 全链路断言
`quality.review_required=true` 且报告同步）。前端脚本 `node --check` 通过。

## 2026-10-26：简易前端改版（套件命名 / 摄像头拍照拼接 / 图片竖排）

按北子的要求重写 `frontend/mvp/index.html`：

- **套件**：必须人工输入名字才能创建；页面只显示名字，不显示 `id`；
  日志里写 `id` 与保存路径 `data/kits/{kit_id}/kit.json`。
- **两条输入路径**（标准板、待测板各一套）：
  - 本地选文件上传；
  - 打开摄像头（`device_index=1`）→ 预览（`/camera/sessions/{id}/preview` 轮询）
    → 拍多张（`captures`）→ 拼接（`stitching-jobs`，标准板带
    `set_as_standard=true`）→ 关闭会话。
- **图片竖行排列**：拼接图 → 提取矫正图 → 标注框图（标准板）/ 评估总览（待测板）。
  标注框在前端 canvas 上按 `bbox_norm` 画，`candidate` 橙色、`confirmed` 绿色，
  不额外落盘。
- 两条路径在“得到图片 id”之后复用同一段流程：标准板走
  `processing-jobs → standard-template → annotations/auto`；待测板走
  `detection-jobs → report`。
- 日志增加拼接图 URL、评估报告 URL、拍照的 `capture_id` 与图片路径，便于排查。

验证：本地文件路径按同一调用序列冒烟通过（91 框、确认 91、
`evaluation=available` 37/0/30/24）；页面脚本 `node --check` 通过；
`GET /` 返回新版页面。摄像头链路只按现有接口顺序接线，未在真实摄像头上验证
（硬件由北子操作）。

## 2026-10-26：简易前端（一次性验证版）与全流程闭环

北子要求 1.5 小时内把“按钮点得通”的闭环做出来，布局不讲究。

### 后端

- `Settings` 增加 `frontend_dir`（`PCB_FRONTEND_DIR`，默认 `frontend/mvp`）。
  `create_app` 在 `include_router` 之后挂 `StaticFiles(html=True)` 到 `/`：
  路由先匹配，`/api/v1/*` 不受影响；目录不存在时静默跳过（只部署后端也照常）。
- 同源访问，不依赖 CORS 跨域配置；不再需要另起 `http.server`。

### 前端 `frontend/mvp/index.html`

零依赖单文件，四步按钮：

1. 创建套件 → 显示 `kit_id`；
2. 选标准图 → `/standard-image`（`auto_annotate=false`，避免和下一步重复）
   → `processing-jobs` → 冻结模板 → `annotations/auto` → 列出标注；
3. “全部确认标注” → `annotations/bulk-review {action: confirm}`；
4. 选待测图 → `/images` → `detection-jobs` → 报告里的 `evaluation`
   渲染为表格（状态/类别/分数/偏移/原因/证据图链接）并显示评估总览图。

所有任务走统一轮询（`processing-jobs` / `jobs` / `detection-jobs`），失败直接显示
任务 `error`；日志区按时间打印每一步，出错不中断后续按钮。

### 验证

- 新增两条测试：静态挂载可访问且不吞 API 路由、目录缺失时不挂载。
- 冒烟：启动后端后按前端同一调用序列跑绿板两张矫正图（1558x1507），
  自动标注 91 框 → 确认 91 → 检测 `evaluation=available`
  （pass 37 / changed 30 / unknown 24）→ 评估总览图与 54 张证据图可取。
- 页面脚本 `node --check` 通过；`GET /` 返回简易前端页面。

### 用法

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8765
# 浏览器打开 http://127.0.0.1:8765/
```

## 2026-10-26：六张真实拼接图的泛化对比（对齐 / 评估 / 检测三层）

北子采集了 6 个网页会话并各自拼接完成，给出真值关系：a9f0e378 与 0d296c26
同板重拍；aca68590 与 8807836b 同板重拍；26c6e664 与 aca68590/8807836b 同型号
不同板；76b7ebcf 是另一块板。拼接质量问题按他的要求暂不处理，这次只看泛化。

### 新增工具

`tools/eval_generalization_selftest.py`：用**网格标注**替代自动标注，把评估层
从检测模型里隔离出来。标准图矫正后铺 M×N 个内缩网格框（默认 10x8、内缩
0.8）并直接确认为标注，再对待测板跑正常检测任务，收集 `evaluation` 分布与
对齐指标，落盘报告、总览图和 `generalization_summary.json`。
`tools/product_flow_selftest.py` 增加 `--standard-image`：直接上传已有拼接图
作标准图，跳过拼接（走 `/standard-image` 接口，不触发自动标注）。

### 对齐层（结果最好的一层）

| 关系 | 组 | 匹配/内点 | 内点比例 | 重投影误差 | 重叠 |
| --- | --- | --- | --- | --- | --- |
| 同板重拍 | a9f0e378→0d296c26 | 1393 | 0.9152 | 2.446px | 0.9925 |
| 同板重拍 | aca68590→8807836b | 1657 | 0.6856 | 2.655px | 0.9910 |
| 同型号不同板 | aca68590→26c6e664 | 39/148 | 0.2635 | — | 对齐失败 |
| 同型号不同板 | 8807836b→26c6e664 | 46/169 | 0.2722 | — | 对齐失败 |
| 不同板 | a9f0e378→76b7ebcf | 14 个匹配 | — | — | 对齐失败 |
| 自比对对照 | a9f0e378→自身 | 4734 | 0.9989 | 0.020px | 1.0 |

同板重拍能对齐，换一块板（哪怕同型号）直接判 `align_unstable_matches` /
`align_too_few_matches`。失败姿态是安全的：系统不会拿另一块板去比对。

### 评估层（这批输入上不可用，根因在上游）

10x8 网格、阈值 0.85、`shift_px=5`：

| 组 | 关系 | pass | shifted | changed | unknown | 分数中位 |
| --- | --- | --- | --- | --- | --- | --- |
| a9f0e378→0d296c26 | 同板重拍 | 4/80 | 0 | 76 | 0 | 0.7385 |
| aca68590→8807836b | 同板重拍 | 4/80 | 1 | 75 | 0 | 0.7542 |
| 绿板同板重拍（对照） | 同板重拍 | 26/80 | 0 | 44 | 10 | 0.7574 |
| 自比对（对照） | 自身 | 80/80 | 0 | 0 | 0 | 0.9933 |

20x16 细网格把通过率抬高但差距仍在：红板同板 74/320（23.1%），绿板对照组
125/320（39.1%）。自比对 80/80 通过说明评估实现与阈值本身没有偏。

同板重拍被判 `changed` 的原因不是光度：两张矫正图灰度均值 78.33 vs 78.07、
标准差 27.25 vs 27.47，几乎一致。是**拼接带来的局部几何不一致**——用最佳
单应把第二张投到第一张后，120px 块的残余位移中位 3.0px、p90 13.15px、最大
24.08px。评估的搜索窗（大框 0.15 倍外扩、上限 24px）只能补偿整块平移，补不了
块内非刚性形变，SSIM 因此掉到 0.74 左右。

### 检测层（自动标注在新板型上接近失效）

`imgsz=1920, conf=0.25`，各会话矫正图上的检出框数：

| 会话 | 板 | 框数 |
| --- | --- | --- |
| a9f0e378 | 红板 TJ-56-310 | 1 |
| 0d296c26 | 同块红板 | 6 |
| aca68590 | 蓝板 TJ-56-67 | 27 |
| 8807836b | 同块蓝板 | 34 |
| 26c6e664 | 同型号蓝板 | 27 |
| 76b7ebcf | 绿色弧形板 | 100 |
| 0ced4a7e（既有样本） | 绿板 TJ-36-55 | 110 |

权重说明写的是 640/896 训练（`mode/checkpoint/README.md`）。红板上不是分辨率
问题：同一张图 1280/1920/2560/3200 分别是 2/1/13/18 框，缩到绿板尺度后 0 框；
改成 640 分块推理能到 41~55 框，但可视化显示大量整片误检，不可用。结论是
**板色/板型域偏移**，绿板可用、蓝板召回低、红板基本不出框。

### 结论

- 泛化的硬限制不在评估阈值，而在上游：拼接局部形变（同板重拍 p90 13px）与
  检测模型对未见板型的召回崩塌。
- 这批图只能验证“对齐层对换板是安全的失败”，无法正面验证评估泛化；要验证
  元件级泛化，得先有可用的标注（检测模型补数据，或人工标注一批）。
- 网格口径是代理指标，和元件级框的通过率不可直接比较（既有绿板元件级同板
  重拍是 100/110 pass，同样输入换成 10x8 网格只有 26/80）。

产物：`data/test_runs/generalization_20261026_112008/`（四组 + 检测探针）、
`_112050/`（绿板对照）、`_112318/`（自比对 + 第二组同型号）、
`_112336/`（20x16 细网格）。全量测试 `228 passed`（仅新增/修改工具脚本，
后端未改）。

## 2026-10-26：元件评估阈值初步标定（方案 3 简化版）

### 本次完成

- `region_evaluator` 增加两项机制：
  - **板外过滤**：参考框内灰度 `< 25` 的像素占比 ≥ `outside_dark_ratio`（默认 0.3）
    时判 `unknown`，`reason=region_outside_board`，不参与通过/不通过结论。
    实测板内框近黑占比 0~0.03，板边/四角框 0.49~0.77，间隔足够。
  - **分类阈值**：新增 `category_pass_scores`，按 `component_name` 覆盖默认
    `pass_score`；未命中的类别与人工命名的标注仍用 0.85。
- 标定规则：金属/反光类别取两块真实板同板重拍（110+28=138 框）该类别分数的
  10% 分位并向下取整，其余类别保持 0.85。
  - `SolderJoint` 0.72（p10=0.720）
  - `ComponentBody` 0.82（p10=0.825）
  - `Lead` 0.83（p10=0.834）
  - `MountingHole` 0.85（非板外 p10=0.859，已在 10% 分位附近，不再放宽）
- 位移容差 `PCB_REGION_SHIFT_PX` 3→5：两组会话全局重投影误差 1.07/1.48px，
  观察到的同板“位移”集中在 3.16~4.12px，属于局部形变而不是装配偏移。
- 配置：新增 `PCB_REGION_CATEGORY_PASS_SCORES`（`类别=分数,...`，空字符串清空覆盖）
  与 `PCB_REGION_OUTSIDE_DARK_RATIO`；`Settings` 用元组保存分类阈值以保持可哈希。
- 测试：`test_region_evaluator.py` 新增板外 `unknown` 与分类阈值覆盖用例（含
  未配置类别仍用默认门槛），全量 `228 passed`，48.38s，留存
  `data/test_runs/20261026_085828_region-threshold-calibration/`。

### 真实数据效果（同一后端进程复跑两组端到端）

| 组 | 标定前 pass/shift/change/unknown | 标定后 pass/shift/change/unknown | 非 pass 占比 |
| --- | --- | --- | --- |
| 1（110 框） | 87 / 2 / 21 / 0 | 100 / 0 / 7 / 3 | 23→10（20.9%→9.1%） |
| 2（28 框） | 19 / 3 / 6 / 0 | 24 / 0 / 0 / 4 | 8→4（28.6%→14.3%，全部板外） |

产物：`data/test_runs/product_flow_20261026_085740/`、
`data/test_runs/product_flow_20261026_085802/`。

### 泛化能力评估（结论）

- **能保证的**：把参考框与别的位置（相当于元件缺失/错件）比对，SSIM 最高
  0.694，全部低于现有分类阈值，因此“大变化”检出在本次样本上是 100%。
- **不能保证的**：样本只有两块板、同板重拍、零真实缺陷；0.72~0.83 这一段只能
  区分“外观波动”和“大变化”，无法给出漏检率。细微变化（同封装换料、丝印差异、
  轻微虚焊）没有样本，未验证。
- **换条件会漂**：阈值来自这两块板的光照与镜头，LED 角度、曝光、镜头畸变变化后
  分数分布会整体移动，必须重标；建议每个产品线各留一组同板重拍做冒烟。
- **检测模型是另一个变量**：第二组只检出 28 个框（长板、密集 QFP），漏检的元件
  不会被评估，报告只能说明“已标注项”的状态。

### 已知边界

- 板外判定只看参考图黑边；待测图板面缺失/黑屏会在对齐阶段失败，不走这里。
- 板内亮金属件（装配孔环）仍有 2~3 个 `changed` 假阳性，属于 10% 分位目标的
  尾部；不为了清零继续下调阈值。
- 分类阈值对人工命名（如 `R1`）不生效，只有检测器类别名能命中覆盖。

## 2026-10-26：真实数据端到端（标准图 → 模板 → 标注确认 → 检测 → 评估证据）

### 本次完成

- `tools/product_flow_selftest.py` 补齐端到端最后一环：
  - 自动标注产出的是 `candidate`，脚本默认调用
    `POST /kits/{id}/annotations/bulk-review {action: "confirm"}` 全部确认，
    这样检测报告的 `evaluation` 才有输入；`--skip-annotations` 时跳过并反向断言
    `evaluation.status != "available"`。
  - `validate_report` 不再硬编码 `status == "not_available"`，改为按是否确认过标注
    断言 `available`，并校验 `summary` 四个分项之和等于 `total`、`items` 非空。
  - 新增 `--detection-session`：直接取另一会话的拼接结果作为待测图（走 `image_id`
    路径）；`--moving-image` 的上传路径保留，两者二选一。
  - 新增 `download_evaluation_artifacts`：下载评估总览图 `evaluation_overlay.jpg`
    与每个非 pass 项的逐项证据图 `evidence_<idx>_<status>.jpg`，同时校验
    `pass` 项不应带证据图、非 pass 项必须带。
- 两组真实同板会话（SIFT 匹配 1633 / 1336）均走完整 HTTP 流程通过：

  | 组 | 标准侧 | 待测侧 | 矫正图 | 标注 | 对齐 inliers / 误差 | 评估 pass/shift/change |
  | --- | --- | --- | --- | --- | --- | --- |
  | 1 | `0ced4a7e` | `ab71723d` | 1559x1508 | 110 | 1402 / 1.07px | 87 / 2 / 21 |
  | 2 | `d5bae9eb` | `ee181124` | 2757x1082 | 28 | 1443 / 1.48px | 19 / 3 / 6 |

  产物：`data/test_runs/product_flow_20261026_084145/`、
  `data/test_runs/product_flow_20261026_084313/`（含报告、矫正图、对齐图、
  评估总览图、逐项证据图）。
- 反向分支同样验证：`--skip-annotations` 时不产生确认标注，检测报告返回
  `evaluation.status=no_annotations`，脚本断言通过（
  `data/test_runs/product_flow_20261026_084600/`）。
- 全量测试：`226 passed`，47.59s，留存
  `data/test_runs/20261026_084402_e2e-real-board/`。

### 真实数据分析

- 非 pass 项不是板面缺失，而是**阈值未标定**：两组里 `pass` 最低分
  （0.8502 / 0.85）与 `changed` 最高分（0.8494 / 0.845）几乎贴着
  `pass_score=0.85` 的切线；框内灰度绝对差也是连续的（pass 中位 5.18，
  changed 中位 7.7）。
- 证据图目检：`changed` 主要落在焊点高光（TQFP/SOP 引脚、插件焊盘）、
  板边黑边与装配孔边缘，同一位置两次拍摄的差异来自反光与局部 1–2px 残差，
  不是元件有无。第二组 `MountingHole` 的 `shifted`（位移 6–11px）全部位于
  椭圆板四角黑边，属于矫正裁剪边界，不应作为缺陷。
- 结论：评估链路已可用，但 `pass_score`/`shift_px` 需要真实同板样本标定，
  并按元件类型（或至少排除板边/黑边区域）区分阈值；这是下一步，不在本次范围。

### 已知边界

- 端到端用的是已落盘真实拼接图，没有驱动相机；相机在用户身边，硬件采集由用户本人执行。
- 自动标注确认是脚本全量确认，真实使用时仍需要人工复核。
- 板边/黑边区域的标注目前仍参与评估，可能产生 `shifted` 噪声。

## 2026-10-26：阶段 D 剩余（任务列表、取消、删除套件保护）

### 本次完成

- `GET /api/v1/jobs` 任务列表：`kit_id` / `type` / `status` 过滤，`limit`（1–100，默认 50）
  与 `offset` 分页，按 `created_at` 倒序、`id` 兜底排序。列表项用 `JobSummary`，
  不含 `result`；`error` 只保留 `code`/`message`——真实数据里失败任务的
  `error.details.quality` 带完整逐帧/逐对指标，原样返回会把列表响应撑到百 KB 级。
- `POST /api/v1/jobs/{job_id}/cancel`：
  - 只允许取消 `queued` 任务，返回与查询接口相同的 `JobData`；
  - 已取消的任务重复取消幂等返回 `200`；
  - `running` 或终态返回 `409 job_not_cancellable`（新增稳定码）。
  - `ThreadPoolExecutor` 无法从队列摘除已提交任务，因此取消只改状态；
    新增 `JobService._begin_run`，四个 `_run_*` 入口统一用它，在服务锁内复核状态，
    已取消则直接返回，不执行也不覆盖状态。
- `DELETE /api/v1/kits/{kit_id}` 在套件存在 `queued`/`running` 任务时返回
  `409 kit_has_running_jobs`，`details` 为 `{"count": n, "jobs": [...]}`（最多 5 条）。
  检查放在路由层调用 `JobService.assert_kit_idle`，避免 `KitService` 反向依赖 `JobService`。
- 新增错误码常量 `job_not_cancellable`、`kit_has_running_jobs`，同步 `errors.py` 注释约定。
- 创建幂等（窄版本）：`_create_job` 在服务锁内先查同套件、同类型、同 payload 的
  `queued`/`running` 任务，命中则复用并返回 `deduplicated=true`；任务结束后允许重新提交。
  payload 用 `json.dumps(sort_keys=True)` 做指纹，`capture_ids` 顺序不同视为不同请求。
  检查与落盘同锁完成，并发重复提交不会各建一个任务。
- 测试：`backend/tests/test_jobs_api.py` 14 个用例——列表排序/过滤/分页/非法 type、
  取消排队任务及幂等、取消运行中/已完成 409、取消不存在任务 404、
  已取消任务被工作线程跳过、删除套件拦截与任务结束后可删、创建幂等
  （复用活跃任务、终态后重新提交、不同输入/套件/类型不误合并、processing 接口端到端）。
- 真实进程验证（独立临时数据目录）：连续两次提交同一 `processing` 任务，第一次
  返回 `deduplicated=false, status=queued`，第二次复用同一 `job_id` 并返回
  `deduplicated=true, status=running`；任务成功后再次提交则新建任务
  （`deduplicated=false`）。
- 全量测试：`226 passed`，48.06s，留存
  `data/test_runs/20261026_082833_stage-d-dedup/`。
- 真实进程冒烟（`uvicorn` + 本地历史数据，77 个任务）：`GET /jobs?limit=100`
  返回 26.2KB / 21ms；未裁剪 `error.details` 时单个失败拼接任务的 `quality`
  就有上百 KB，因此列表项只保留 `code`/`message`。

### 已知边界

- 运行中任务不支持中断取消，只能等它结束。
- 创建幂等只在任务仍活跃时生效：两个请求先后提交且第一个已经成功，会各建一个任务。
- 优先级与并发数配置未做，仍是单工作线程串行。
- 真实板端到端未在本轮验证（当日随后用真实同板拼接图补做，见下一条记录）。

## 2026-10-26：元件评估 MVP（模板逐框比对）

### 本次完成

- 新增 `RegionEvaluator`（`backend/vision/region_evaluator.py`）：
  - 灰度 SSIM 自实现，不引入 scikit-image；
  - `cv2.matchTemplate(TM_CCOEFF_NORMED)` 在小窗口内找最佳位移；
  - 输出 `pass` / `shifted` / `changed` / `unknown`，带分数、位移与像素框；
  - 框太小或参考区纹理太少时判 `unknown`，不硬判通过。
- 新增 `EvaluationService`：只评估 `confirmed` 标注，且要求
  `annotation.image_id == template.rectified_image_id`；坐标系不符的只计入 `skipped`。
- 报告 `evaluation` 从固定 `not_available` 变为四态：
  `available` / `no_annotations` / `not_available` / `error`；
  输出 `summary` 与逐项 `items`，**不出总分**。
- 新增配置：`PCB_REGION_EVAL_ENABLED`、`PCB_REGION_PASS_SCORE`（默认 0.85）、
  `PCB_REGION_SHIFT_PX`（默认 3）、`PCB_REGION_MIN_SIZE_PX`（默认 8）。
- 新增证据图（`backend/vision/evaluation_draw.py`）：
  - 总览图：模板矫正图上按状态着色画框，统计条放在图外顶栏，不遮挡标注；
  - 逐项图：参考与待测 patch 左右并排，小框自动放大，文字超宽时自动缩字号；
  - 只对非 `pass` 项生成逐项图，避免文件数量随标注量膨胀；
  - 图保存失败只丢图，不影响任务成功与评估结论。
- 测试：6 个评估纯函数用例 + 5 个绘制用例 + 3 个端到端用例
  （正常板、涂改区域、标注坐标系不符）。
  合成场景实测：正常板 `score=0.9251, offset=0px`；涂改区域 `score=0.1964`。
- 全量测试：`212 passed`，48.08s。

### 已知边界

- 阈值只在合成场景验证过，真实板需要用同板样本标定。
- 不识别元件类型、不做位号识别、不计算总分。
- 标注必须落在模板矫正图坐标系；标在标准原图上的标注当前不评估。

## 2026-10-26：阶段 D（第一项）三种检测输入与报告同构

### 本次完成

- 新增 `test_detection_accepts_three_inputs_with_consistent_reports`：
  同一组 4 帧采集分别走三条检测输入
  - `capture_ids`：检测任务内部拼接并提取；
  - `preparation_id`：复用已处理好的待测板（矫正图 JPEG q95）；
  - `image_id`：以拼接产物（JPEG q95）作为待测图。
- 断言对齐画布由标准模板决定，三条路径 `aligned` 尺寸完全一致；内容差异
  只来自 JPEG 往返，mean_abs ≤5/255（沿用阶段 C 口径）。
- 断言三份报告顶层 key 集合一致、`evaluation.status=not_available`、
  `stages` 与 `artifacts` 字段齐全、告警带 `stage`。
- 复用阶段 C 的 `capture_tiles` / `make_overlapping_tiles` / 处理与冻结模板辅助。
- 全量测试：`198 passed`，45.40s，留存
  `data/test_runs/20261026_073944_stage-d-detection-inputs/`。

### 已有覆盖（本次核实，不重复实现）

- 重启后遗留任务标记 `job_interrupted`（`test_stitching_jobs.py:419`）。
- 检测失败原因：待测板/标准板提取失败、对齐失败均有用例。
- 套件与相机会话重启后的持久化/恢复。

### 未做（阶段 D 剩余）

- 任务取消、任务列表 `GET /jobs`、创建幂等。
- 并发与优先级（当前单工作线程，无取消）。
- 真实标准图/待测图端到端验证（相机不在身边）。
- 删除套件时检查运行中任务。

## 2026-10-26：阶段 C 拼接与提取矫正联调

### 本次完成

- 两条输入路径对比：`POST /stitching-jobs` → `POST /processing-jobs {image_id}`
  与直接 `POST /processing-jobs {capture_ids}`。两者最终都走
  `ProcessingPipeline.run_standard` → `PreparationService.prepare`，差异只来自
  `image_id` 路径读取拼接产物（JPEG q95）的往返。
- 新增 HTTP 单测 `test_processing_from_stitched_image_matches_capture_path`：
  同一组 4 张合成采集帧走两条路径，断言拼接图逐字节一致、两路径成功、
  矫正尺寸/角度/通道/面积比/实心度/quad 在容差内。
- 新增 `tools/stage_c_selftest.py`：六个真实会话复跑，比较内存拼接图与
  JPEG 往返图的 `extract_board` 结果，输出 `data/test_runs/stage_c/`。
- 抽出 `capture_tiles` / `make_overlapping_tiles` 测试辅助，原
  `test_processing_from_captures_stitches_before_extracting` 同步复用。
- 阶段记录：`docs/plans/阶段C_两条输入路径一致性_20261026.md`。

### 实测结果

- 六会话全部达标：角度差 ≤0.16°、quad 最大差 ≤5.41px、mask IoU ≥0.99916、
  面积比差 ≤0.0003、实心度差 ≤0.0003；两路径 `passed` 与告警列表一致。
- 拼接图两次独立产出逐字节一致（拼接确定性）。
- 系统性差异：`image_id` 路径多一次 JPEG q95 往返，两个真实会话矫正尺寸差
  1px；合成锐边场景最多差 5px、实心度差 0.0069。下游配准坐标系由模板决定，
  不影响对齐，但报告 `width`/`height` 不应被前端假设为两路径相同。
- 全量测试：`197 passed`，41.98s，留存
  `data/test_runs/20261026_073540_stage-c-consistency/`。

### 未做

- 真实六会话没有走完整 HTTP 两条路径（策略与理由见阶段记录）；任务编排
  改动后需要补一次。
- 检测任务的三条输入（`image_id` / `preparation_id` / `capture_ids`）属于阶段 D。
- 阶段 C 未改动拼接与板面提取行为，`stitch-v1.0.0` / `board-v1.0.0` 基线不受影响。

### 下一步

阶段 D 产品全流程：三种检测输入、报告字段、异常与重启、并发与取消。

## 2026-10-25：阶段 B 板面提取/矫正验证

### 背景

- 五阶段验证计划里，阶段 A（拼接冻结）已完成，阶段 B（板面提取/矫正单独验证）
  一直没做；而自动标注的候选框落在模板矫正图坐标系里，阶段 B 是框稳定性的前提。
- 相机不在身边，只能用已落盘的六个真实会话 + 合成真值做无相机验证。

### 本次完成

- 新增 `tools/board_selftest.py`：六个会话 → 拼接 → 固化到
  `data/test_runs/board_v1/inputs/`（`inputs/manifest.json` 记录来源），
  对每张图跑 `extract_board`，输出矫正图、轮廓叠加图、mask 与 `metrics.json`；
  合成真值场景输出 `synthetic.json` 与 `summary.md`；默认与
  `tools/baselines/board_v1.json` 逐项比对。
- 新增合成场景 `make_glare_board_scene`（板面强反光）与
  `make_occluded_board_scene`（圆形遮挡物从板角侵入，真值扣除遮挡区域），
  并补 `test_strong_glare_is_not_treated_as_background`、
  `test_occluded_board_extracts_visible_silhouette` 两个用例。
- 收紧旋转板量化断言：角度误差 ≤0.5°、矫正尺寸误差 ≤1%、mask IoU >0.98
  （旧断言只要求角度落在 8–16°，无法发现偏差）。

### 发现并修复

`_segment_board` 的候选评分 `solidity + contrast/255 + area_ratio` 里，`contrast`
由各通道自己的均值差计算，跨通道不可比。`ab71723d`（绿板 + 大面积白色丝印）
的 `saturation` 候选把低饱和丝印判成背景，轮廓内凹，却因 contrast 高而胜出；
`_apply_mask` 按该轮廓把板面压黑，矫正图出现大量黑色锯齿。

改为 `2.0 * solidity + area_ratio + 0.1 * min(contrast,255)/255`。修复后
`ab71723d` 面积比 0.8100→0.8976、实心度 0.9037→0.9975，矫正图黑块消失；
`0ced4a7e` 面积比 0.8473→0.8787、实心度 0.9633→0.9974；合成场景结果与排序不变。

### 第二轮修复（北子目视复核后）

第一轮结果被否，指出三个问题，逐条量化后修复：

1. **`be2a9a67` 顶部把背景并进板面**：轮廓出现 `y=0` 尖刺。实测顶部背景带与
   板面饱和度几乎相同（81.8/133 vs 81.2/83.3），亮度可分开（49.5 vs 90.8）；
   `shape = saturation | value` 把饱和度通道的误检放大。修复：亮度掩码作为
   独立候选 `value` 参与评分，`be2a9a67` 上得分 2.9019 > `shape` 2.8633，
   轮廓贴顶点数 27→0。
2. **`40d777e3` / `d5bae9eb` 切边**：`contour_epsilon_ratio=0.003` 按周长取容差，
   原图坐标下 21px 左右，圆弧轮廓只剩 17–18 点、最大弦高 14.3/17.1px，
   `_polygon_mask` 沿弦填充，弦外板面被压黑。修复：掩码改用未简化轮廓
   （`_scale_outline`），`contour` 单独轻量简化（`_simplify_outline`，
   弦高上限 `contour_max_deviation_px=1.5`）。
3. **圆边被切成多边形**：同 2，是同一根因的视觉效果。

新增合成场景 `make_round_board_scene`（圆形板）与 `make_background_band_scene`
（板贴画布顶边 + 饱和度相近的背景带）及对应测试；旧行为下圆板 IoU 0.9888
（门槛 0.99）、背景带轮廓 top=0（门槛 ≥54），新断言能抓住这两类回归。

### 实际执行与结果

```powershell
.\.venv\Scripts\python.exe tools\board_selftest.py --rebuild --write-baseline
.\.venv\Scripts\python.exe tools\board_selftest.py
.\.venv\Scripts\python.exe tools\run_tests.py --label stage-b-board-fix2
.\.venv\Scripts\python.exe tools\product_flow_selftest.py
```

- 真实图：6/6 提取通过，六张 overlay/rectified 已逐张目视确认贴合，
  `be2a9a67` 的 `board_touches_edge` 消失
- 合成：9/9 达标，最差角度误差 0.08°、尺寸误差 0.38%、掩码 IoU 0.9948
- 全量测试：`196 passed`，留存 `data/test_runs/20261025_200650_stage-b-board-fix2/`
- 产品全流程（六会话拼接 → 板面处理 → 自动标注）通过
- 两次自测逐项一致，基线比对通过

### 复核与冻结（2026-10-26）

- 北子目视复核六张 `*_overlay.jpg` / `*_rectified.jpg` 确认通过，顶部背景带、
  圆弧切边与圆边多边形化均已修复。
- 收尾复跑：`196 passed`，60.96s，留存
  `data/test_runs/20261026_072559_stage-b-board-commit/`。
- `tools/board_selftest.py` 复跑与基线逐项一致（真实 6/6、合成 9/9）。
- 阶段 B 冻结为 tag `board-v1.0.0`；后续板面提取行为改动必须重跑基线并打新 tag。

### 未做 / 待确认

- 评分与简化参数只回归六张真实图与九个合成场景；换板/换背景/换镜头必须
  `--rebuild --write-baseline` 重新确认。
- 拼接行为未改动，`stitch-v1.0.0` 基线不受影响。

## 2026-10-25：自动标注接口（检测模型接入第一步）

### 背景

- 产品核心能力是自动标注：模型先出候选框，人工增删、移动、缩放后确认。
- 同事交付的权重放在仓库 LFS（`mode/checkpoint/YoloV12-Medium-160-FineTuned.pt`），
  经代理拉取后放进本地 `models/checkpoint/`（`models/` 不入库，`models/README.md` 例外）。
- 权重 `model.names` 实测为 `{0: MountingHole, 1: ComponentBody, 2: SolderJoint, 3: Lead}`，
  早期文档写的 `0: Background` 是错的；权重只训练了 4 个结构类别，没有电阻/电容和位号。

### 本次完成

- `backend/vision/detector.py`：`YoloDetector` 延迟加载权重、CUDA 可用走 GPU、
  线程锁保护模型加载；推理异常统一抛 `DetectorError`，不返回假框。
  `find_detector_weights()` 从 `capabilities_service` 移入，权重目录递归查找逻辑共用。
- `backend/schemas/annotation.py`：`BBoxNorm`（越界容忍 1e-6）、`AnnotationCreate`、
  `AnnotationPatch`（空对象与关键字段显式 null 直接 422）、`AutoAnnotationCreate`、
  `BulkReviewCreate`、`AnnotationView`。
- `backend/services/annotation_service.py`：list（`image_id`/`status`/`source` 过滤）、
  create、update、delete、bulk_review、auto_annotate、resolve_target_image。
- `backend/api/v1/annotations.py`：`POST /annotations/auto`（202 任务）、
  `GET/POST /annotations`、`PATCH/DELETE /annotations/{annotation_id}`、
  `POST /annotations/bulk-review`；路由已注册，`test_health` 的 OpenAPI 清单同步。
- `JobService`：新增 `auto_annotation` 任务类型、`_run_auto_annotation`、
  `create_auto_annotation_job`（检测器不可用提前 503）；上传标准图与
  `from-stitch` 在 `auto_annotate=true` 时真正创建任务，失败只追加 warning。
- 能力自检 `detector` 不再固定 `not_ready`：权重 + `ultralytics` 都齐时返回
  `available`，缺依赖返回 `detector_dependency_missing`。
- 权重定位统一为 `Settings.detector_weight_candidates` + `first_detector_weights()`：
  显式 `PCB_DETECTOR_WEIGHTS` 优先，否则依次查 `models/` 与同事交付的
  `mode/checkpoint/`；容器与能力自检共用同一解析，不会出现“自检说有、实际没有”。
- 扫描权重时跳过 Git LFS 指针文件（`version https://git-lfs.github.com/spec/v1`），
  未 `git lfs pull` 的环境显示 `weights_missing`，而不是拿着 130 字节指针去加载。
- 新配置 `PCB_DETECTOR_IMGSZ`（默认 1920）、`PCB_DETECTOR_CONF`（默认 0.25）。

### 合并规则（自动标注）

- `confirmed` 永不覆盖；`rejected` 保留，重跑不复活；
- 默认只替换旧的 `source=detector` 候选，人工草稿保留；
- `replace_existing_candidates=true` 时替换所有未确认候选；
- 默认目标图：冻结模板的矫正图 → 标准图 → `409 kit_not_ready`；
- `use_bom=true` 只返回 `bom_warning`，不伪造位号匹配。

### 实际执行的验证

```powershell
.\.venv\Scripts\python.exe tools\run_tests.py --label annotations-full
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8765
.\.venv\Scripts\python.exe tools\product_flow_selftest.py
```

全量测试三次均为 `passed`：`annotations-full`（190，40.36s）、改默认 imgsz 后的
`detector-1920`（190，41.21s）、加权重回退后的 `detector-weights-fallback`
（192，40.88s），记录分别在
`data/test_runs/20261025_141229_annotations-full/`、
`data/test_runs/20261025_141854_detector-1920/`、
`data/test_runs/20261025_143753_detector-weights-fallback/`，`exit_code` 均为 0。
新增 `backend/tests/test_annotations.py` 9 个用例：CRUD 与分页、越界拒绝、
PATCH 部分更新与空/null 拒绝、跨套件图片 404、批量复核、模型不可用 503、
假检测器自动标注（坐标换算、越界裁剪、confirmed 保留、候选替换）、
`replace_existing_candidates` 全量替换、`review_notes=null` 归一化。

GPU 环境：torch 2.14.1+cu126、torchvision 0.29.1+cu126、CUDA 12.6、
RTX 4050 Laptop GPU 6GB；`/system/capabilities` 返回
`detector.status=available`、`torch_cuda_available=true`。

同图（2707×1103 矫正图）imgsz 对比：896→7 框/1.43s、1280→11 框/1.50s、
1600→42 框/1.62s、1920→69 框/1.81s、2560→163 框/2.30s；显存峰值
1280→0.27GB、1920→0.75GB、2560→1.96GB。因此默认值定为 `1920`：
2560 虽然框更多，但丝印文字被大量误检成 MountingHole。

端到端（真实权重 + GPU）：`tools/product_flow_selftest.py` 全部通过，
`data/test_runs/product_flow_20261025_142131/`。6 个采集会话拼接、
板面提取与矫正（2707×1103）、冻结模板、自动标注均成功；自动标注任务
0.54s 产出 69 个候选框（SolderJoint 47、ComponentBody 8、MountingHole 7、
Lead 7），`source` 全为 `detector`、`status` 全为 `candidate`，
置信度 0.259–0.945（中位 0.376），bbox 全部在 `[0,1]` 内。

### 本轮范围决策（2026-10-25 用户确认）

- **位号识别不做**：现有条件下只能先拍空板读丝印再与贴装板比对，会明显增加采集
  与对齐复杂度。`reference_designator` 保留字段由人工填写，模型不产出。
- **当前只要求稳定框住元器件**：候选框覆盖是否完整、人工微调是否顺手是验收点，
  精度指标不是。
- 切片推理、元件评估接入、前端标注画布都属于“多的”，本阶段不做，按需再排期。

### 待办

- 大图小目标仍需切片推理；继续放大 `imgsz` 收益已递减且误检上升；
- 标注尚未喂给元件评估，报告 `evaluation` 仍为 `not_available`；
- 最小标注画布（前端）未做，目前只能通过接口人工增删改。

## 2026-10-25：测试留存规范

### 背景

- 用户要求每次测试保留一份可独立追溯的记录，一个测试一次一个子文件夹；
  此前测试结果只输出到控制台，失败后无法回看当时的代码状态与完整输出。

### 本次完成

- 新增 `tools/run_tests.py`，每次运行创建 `data/test_runs/<YYYYMMDD_HHMMSS>_<label>/`，
  写入：
  - `meta.json`：分支、提交、提交标题、工作区是否脏及脏文件、Python 版本、平台、
    完整命令、耗时、退出码；
  - `stdout.log`：pytest 完整输出；
  - `junit.xml`：结构化结果，便于按失败用例检索。
- 三个自测工具的输出根目录统一改为 `data/test_runs/`，并在每次运行时自动创建
  `stitching_<时间>/`、`detection_<时间>/`、`product_flow_<时间>/` 子目录。
- `data/` 已由 `data/.gitignore` 整体忽略，留存只在本机，不会污染仓库。

### 实际执行的验证

```powershell
.\.venv\Scripts\python.exe tools\run_tests.py --label baseline-doc
```

结果：`180 passed, 1 warning`，耗时 40.40s，记录目录
`data/test_runs/20261025_002332_baseline-doc/`（`exit_code=0`）。

## 2026-10-24：拼接冻结（阶段 A 完成）

### 本次完成

- `aa76cfb`：拼接后处理升级为 ECC 边精修 → 全量 BA20（Huber 5px）→ 接缝 mesh
  位移场 → 逐帧光度补偿 + 归属边界窄带混合。保护与降级：边数 >160 跳过精修，
  帧数 >24 跳过平差，帧数×画布像素 >256M 回退旧硬选并告警 `render_fallback`。
- `d2c7864`：新增无相机产品全流程自测 `tools/product_flow_selftest.py`，只走公开
  HTTP 接口，复用本机已落盘采集会话；新增拼接基线 `tools/baselines/stitching_v1.json`。
- 打 tag `stitch-v1.0.0`（指向 `d2c7864`）。

### 实测结果

- 六会话（`be2a9a67` `ee181124` `40d777e3` `d5bae9eb` `ab71723d` `0ced4a7e`）
  连续两次回归结果完全一致。
- `40d777e3` 接缝 0–1：3.75 → 0.73px；4–5：9.21 → 3.75px；全图 p90：3.17 → 0.98px。
- 下游板面提取 6/6 通过；新旧矫正尺寸比 0.99–1.08，配准重投影 0.73–1.52px。
- 全量 180 passed。

### 约束

拼接行为任何改动都必须重跑六会话基线并打新 tag，不得直接修改已冻结参数。

## 2026-10-23：帧对边验证指标（P1 前置）

### 背景

- P1 spike 证明全局平差前必须先验证边。先实现只记录、不影响拼接输出的边验证指标，
  在 21 个真实会话上离线评估区分度，再决定是否参与选路。

### 本次完成

- 每条成功帧对新增 `mutual_ratio`：从内点抽样（最多 64 个），对对方**完整特征集**
  做反向 BF 匹配，统计仍指回同一特征的比例。
- 新增 `ambiguity_ratio`：主匹配第二候选距离小于最佳距离 1.6 倍的内点比例。
  Lowe ratio 0.7 已保证该比值 >1.43，因此 1.6 专门标记“几乎同分”的重复纹理候选。
- 新增三角形环闭合校验：任意三条边构成三角形时，比较「a→b→c」与直接 a→c 两条
  路径把 c 帧角点映射到 a 帧的偏差；每条边记录 `cycle_residual_px` / `cycle_count`。
- 新增 4 个测试；全量 171 passed。

### 离线结论（21 会话，16 通过）

- 歧义度有区分度：内点 ≥100 的边（252 条）中位数 0.255、p90 0.333；
  内点 <100 的边（104 条）中位数 0.345、p90 0.500。典型坏边：
  `40d777e3` 4-5 = 0.639、`ee181124` 0-1 = 0.485、`ab71723d` 3-5 = 0.525。
- 互查率单独不可用：弱边中位数 0.946 反而高于强边 0.906，低纹理区域候选少导致
  互查率天然偏高；保留作诊断，不作为判定依据。
- 三角形环残差能发现 `ab71723d` 的 526px 错边，但同一环的三条边都会记上相同残差
  （4-5 有 312 内点也被记 526px），需要结合边置信度投票才能定位坏边。
- 耗时：205 帧 20.1s → 20.7s，普通会话 +0.1–0.5s。

## 2026-10-23：拼接方向复审与 P0（确定性、并行、弱边告警）

### 背景

- 用户复核 15 个通过会话，确认其中 5 个存在肉眼可见错位（`ee181124` 左边、
  `40d777e3` 左上右下、`9dbe9666` 上边、`be2a9a67` 右边、`c5ac6301` 左侧轻微/右侧焊盘），
  同时反馈 205 帧会话耗时偏长。据此重审拼接方向、实现思路与可行性，
  结论写入 `docs/plans/拼接方向复审_20261022.md`。
- 关键结论：相邻链 + MST 的树边残差恒为 0，只能发现漂移、不能重新分配误差；
  全边单应平差在未验证的额外边上实测更差（`ee181124` 渲染出现成排芯片重复曝光）。
  下一步需要“冗余图 + 边验证 + 鲁棒平差”，不在 P0 里改几何。

### 本次完成（P0）

- 每个相邻帧对/额外帧对在匹配前按帧对编号固定 RANSAC 随机种子；
  同一会话多次运行得到完全相同的生成树、闭环残差与拼接图。
  修复前同一输入三次运行的闭环残差为 30.4 / 41.4 / 36.6px。
- SIFT 提取与帧对匹配改为线程池并行（`_parallel_map`），`match_workers` 默认按 CPU
  自动选择并封顶 8，1 表示串行；不同线程数的完整质量 JSON 和输出图像逐字节一致。
- 205 帧会话 `c96e2f18`：串行 54.2s → 4 线程 22.7s → 8 线程 20.1s；
  `40d777e3`：串行 6.8s → 8 线程 3.6s。
- 诊断匹配图只在最后一对成功帧或失败帧上渲染，不再为每个帧对执行 `drawMatches`；
  成功/失败诊断图 URL 行为不变。
- 新增 `weak_pair` 告警：内点少于 `weak_pair_inliers`（默认 40）的相邻帧对，
  以及参与定位的弱树边会指出具体帧对；最多逐条列出 5 对，其余汇总。
  该告警不改变拼接是否成功，也不进入默认复核告警码。
- 新增 `StitchOptions.match_workers` / `weak_pair_inliers`；
  新增并行/串行一致性、确定性、弱边告警与告警上限测试。

### 验证

- 全量测试：167 passed。
- 真实会话重放：`40d777e3` 与 `c96e2f18` 在 1/4/8 线程下质量 JSON 完全一致；
  连续三次重放 `40d777e3` 的残差与生成树完全一致。
- 弱边告警覆盖到此前漏掉的会话：`40d777e3`（4-5，36 内点）、
  `9dbe9666`（0-1，31；3-4，36）、`d5bae9eb`（5 对）、`ee181124`（0-1，33）。

### P1 spike（只做离线验证，未改产品代码）

- OpenCV Stitcher SCANS + 全分辨率注册：`40d777e3`、`c5ac6301`、`9dbe9666`、
  `be2a9a67` 的几何明显更连贯，芯片无重复曝光；但 `ee181124` 丢帧，
  只返回状态码，16 帧耗时 49s，不能直接替换。
- 自研 similarity/affine + Huber 平差：`ee181124` 最大采样点误差 80px → 41/37px，
  `40d777e3` 45px → 38/37.5px，渲染中重复芯片基本消失，单次 0.1–0.8s；
  但 `ab71723d` 被 527px 错边拉垮到 489–1407px，`c5ac6301` 的 affine 反而变差。
- 结论：降自由度方向成立；P1 必须先做边验证和稳定求解器，
  验收必须包含目视 A/B。详见 `docs/plans/拼接方向复审_20261022.md` 第九节。

### 顺带修复

- 任务进入终态时先写 `run.json` 再发布任务状态，消除“接口已返回 succeeded、
  磁盘清单仍为 queued”的短暂不一致（`test_stitching_job_writes_products_into_a_readable_run_folder`
  偶发失败即为此竞态）。

### 已知限制

- P1 尚未实现：当前仍可能在弱边/歧义边存在时产生可见错位；
  `ab71723d` 仍有 527px 闭环残差（来自一条高内点的重复纹理错边）。
- 205 帧会话仍在第 157→158 帧因 13.9% 重叠失败，需要补拍；
  采集时的重叠门控与全局平差是下一步。

## 2026-10-22（晚）：真实错位复核阈值与采集帧上限

### 本次完成

- 用 15 个通过的真实会话核对拼接图：最大闭环残差 16.5px 及以上的会话
  （`be2a9a67`、`c5ac6301`、`9dbe9666`、`ee181124`、`40d777e3` 等）出现肉眼可见错位；
  7.9px 及以下的会话未见错位。据此给 `chain_drift` 单独设复核阈值
  `PCB_CHAIN_DRIFT_REVIEW_PX`（默认 10px，0 关闭），不按告警码一刀切。
- 拼接质量新增 `max_chain_residual_px`，`needs_review` 在告警码之外按该残差判定；
  检测输入为 `capture_ids` 时结果增加 `quality.stitching`，拼接需复核会传递给检测质量。
- 取消 schema 里 `capture_ids` 最多 200 帧的硬编码上限；新增
  `max_capture_frames`（默认 500，`PCB_MAX_CAPTURE_FRAMES` 可调），
  超限返回 `422 capture_limit_exceeded`，`details` 带 `provided`/`maximum`；
  拼接、板面处理、检测共用 `validate_captures`，行为一致。

### 验证

- 全量测试：162 passed。
- 按 10px 阈值重跑 15 个通过会话：10 个需要复核（其中 5 个用户已确认存在明显错位），
  5 个无需复核（`045783c2`、`0ced4a7e`、`9d57f04b`、`a7b495c1`、`ecf81fa6`）。
- 205 帧极端会话 `c96e2f18`：离线重放 42.3s，其余相邻对全部通过，
  仅第 156→157 帧重叠 13.9%（151 匹配 / 60 内点），低于 15% 门槛而整体失败；
  该处属于真实漏拍，需在两帧之间补拍。

### 已知限制

- 长会话中单个相邻对低于重叠门槛仍会使整个任务失败，不会输出半成品；
  失败信息会给出具体帧序号，需补拍该处。
- `ab71723d` 的 525px 残差来自 3-4 帧对（78 内点），与同会话其他边 1.4–5.5px 矛盾，
  可能是重复纹理导致的自洽错误匹配；当前按“需复核”处理，不据此改算法。

## 2026-10-22（晚）：待测图上传、复核标记与告警阶段

### 本次完成

- 新增 `POST /api/v1/kits/{kit_id}/images`（`detection_uploaded`）：上传逻辑与标准图
  共用 `_store_uploaded_image`，落 `detection/uploads/`，不改写标准图/模板，失败回滚。
- 冻结标准模板拒绝待测上传图来源，返回 `422 standard_source_invalid`；标准图、
  拼接图、相机采集图仍可冻结。
- 拼接、板面处理、检测结果与报告增加 `quality.review_required`；
  `passed=false` 恒为 `true`，通过时由 `PCB_REVIEW_WARNING_CODES` 的告警码触发。
- 告警统一带 `stage`：拼接 `stitching`、设标准图失败 `saving`、板面处理
  `preparation`、检测 `reference_board`/`moving_board`；抽出 `with_stage` 替换
  检测/模板服务里的两份重复实现。
- 报告顶层 `warnings` 按阶段汇总拼接与检测告警，板面告警不重复。
- 自测脚本 `tools/detection_selftest.py` 的待测图改走正式上传接口。

### 验证

- 全量测试：160 passed。
- 18 个真实采集会话按默认复核规则统计：15 个通过中只有 2 个命中复核
  （`40d777e3`、`ab71723d`，都是 `duplicate_capture`）；`chain_drift` 出现 40 次、
  涉及 10 个通过会话，因此默认不纳入复核触发码。

### 已知限制

- `chain_drift` 的复核档位仍未定，需要按残差分布和板面尺寸确定阈值后再启用。
- 报告顶层告警目前只有拼接与检测阶段；板面告警随检测质量的
  `reference_board`/`moving_board` 提供，不额外平铺。

## 2026-10-22：拼接从顺序链改为帧对图

落实同日确认的方向（见下一条记录），不改变对外接口。

### 本次完成

- `StitchOptions` 新增：`max_extra_edges_per_frame=3`（每帧额外连边上限）、
  `max_loop_residual=8.0`（闭环残差告警阈值，原始像素）。
- 相邻帧配准成功后，用顺序链 `cumulative` 预测任意两帧的重叠率，对预测重叠
  ≥`min_overlap_ratio` 的非相邻帧对补做配准；特征沿用按帧缓存，不额外提点。
- 额外帧对走与相邻帧完全相同的质量门槛（匹配/内点/几何/重叠率/相关性/重投影），
  失败的帧对只记入 `pair_graph` 并丢弃该边，不会让整个拼接失败；相邻帧失败仍整体失败。
- 以 `inliers × inlier_ratio` 为权重建最大生成树（Kruskal + 并查集），沿树把各帧
  变换到第 0 帧坐标系，合成与画布计算改用树的变换。图不连通或单应退化时回退到
  原顺序单应链。
- 对非树边计算闭环残差（实际帧对单应与树上路径预测的角点平均偏差），超过阈值时
  追加 `chain_drift` warning，消息指出具体帧对；残差在内存保留原始精度，落盘时
  四舍五入到两位小数。
- `StitchQuality` 新增 `pair_graph`（`edges` + `tree_edges`）与 `chain_residuals`，
  随质量 JSON 落盘；成功边与失败边共用同一套字段，便于人工按表阅读。
- 额外帧对不再渲染匹配诊断图（`draw_visual=False`）：这些图不会成为最终诊断图，
  渲染纯属浪费。
- 新增 7 个测试：帧对图打通两排、`chain_drift` 触发、质量 JSON 可序列化与字段一致、
  最大生成树优先强边、树变换方向的数值断言、不连通图返回 `None`、闭环残差几何。

### 实际执行的验证

- 全量测试：146 passed。
- 18 个真实采集会话重跑：15 个通过，3 个失败与改动前完全一致
  （`1550e34e` 重叠 5% 漏拍；`4e248de8`、`adb5293a` 相邻帧几何不一致），无回归。
- 留一法外推基准（排除权重最高的 2 条额外边，比较顺序链与帧对图对它的预测误差）：
  均值 12.7px → 7.6px，15 个会话中 9 个改善。提升集中在长链漂移明显的会话：
  `40d777e3` 34.9→3.3px、`c5ac6301` 31.4→9.6px、`de7c9960` 22.9→3.6px、
  `19bee26b` 10.3→4.7px、`be2a9a67` 7.9→2.2px。
- 也试过按“帧间隔”折扣树权重（hop discount），局部断开检查从 7/15 降到 2/15，
  但留一法均值反而退到 11.3px、仅 8/15 改善，因此保留原始权重。
- 闭环残差在真实数据上能抓到门的质量门槛漏掉的错误约束：`ab71723d` 的相邻帧对
  3–4（78 内点）与树路径相差 525px，该边权重低、未进入生成树，拼接结果不受影响，
  但 `chain_drift` 会把矛盾暴露出来。

### 已知限制

- 原始权重下，个别低漂移会话会略变差（`d5bae9eb` 留一法 21.2→27.3px）：生成树
  信任 0–7 长边，而不是相邻 0–1（相关性 0.58→0.27–0.35），导致相邻接缝局部被拆开。
  当前 15 个会话中有 7 个存在“某条相邻帧对的实际纹理一致性明显下降”
  （重叠区 ZNCC 降幅 >0.15）的现象，但全局外推误差仍是帧对图更好，暂按全局指标取舍。
- 重复纹理上额外帧对仍可能通过质量门槛而给出错误单应；闭环残差只能报警，不能
  自动剔除。彻底解决需要全局平差（联合最小二乘 + 鲁棒核），留到下一步评估。

## 2026-10-22（晚）：确认拼接改进方向与新观察（均未开始实现）

### 方向确认

用户确认拼接不再只依赖相邻帧，改为帧对图：先用顺序链估算各帧位置，预筛出预测重叠
≥15% 的额外帧对（如 6 帧蛇形的纵向 1↔4、2↔5、3↔6），复核质量门槛后建图，
以最大生成树分摊误差，并对非树边算闭环残差，超阈值报 `chain_drift`。
全局平差（最小二乘联合优化）留到看清剩余漂移后再决定。
具体任务清单见 `docs/TODO.md` 的“P1 待实现”一节。

### 新观察

用户反馈拼接图视觉上“右侧像被按了一下，略微向右后倾斜”，暂不确定是否影响使用。
待用真实会话检查板边直线度/角度，区分单应累计残差与拍摄透视后再决定处理方式。

## 2026-10-22：任务产物按“标准/待测 → 运行目录 → 类别”归档

### 背景

此前所有派生图共用 `kits/{kit_id}/images/`，质量 JSON 在 `quality/`、报告在 `reports/`，
文件名只有 UUID，人工排查时无法判断某张图属于哪次任务、是标准侧还是待测侧；
相机会话目录也只有 `{session_id}`，帧文件名同样是纯 UUID。

### 本次完成

- 新增 `RunWorkspace`（`backend/services/run_workspace.py`）：一次任务一个目录
  `{standard|detection}/runs/{时间}_{任务短ID}/`，短 ID 为 job_id 前 8 位。
- 拼接/板面处理写 `standard/`，检测写 `detection/`；任务内按类别分目录：
  `stitched/`（拼接图、拼接质量 JSON、诊断图）、`processed/`（矫正板、对齐图、叠加图）、
  `report/`（检测报告）。
- 每个任务目录写 `run.json`（输入、状态、结果/错误摘要），不登记 `file_registry`，
  不通过 API 暴露；任务成功、失败时更新。
- 上传的标准图改为 `standard/uploads/upload_{时间}_{短ID}.png|jpg`。
- 相机会话目录改为 `camera/sessions/{时间}_{会话短ID}/`，帧改为
  `frames/{序号}_{采集短ID}.jpg`，`session.json` 位于会话根目录。
- 旧布局仍可读取：文件访问始终以 `file_registry.relative_path` 为准；
  相机会话按 `session.json` 中的 `session_id` 定位目录，兼容旧 UUID 目录与 `captures/`。
- 新增测试：拼接任务的运行目录/清单/类别文件断言、上传图目录断言、相机会话目录断言。

### 实际执行的验证

- 全量测试：139 passed。
- 未改动拼接算法与质量阈值，产物内容与上一条记录一致。

## 2026-10-22：拼接合成改为按帧选区，消除重叠区重影

### 背景

实测反馈“一个大致区域如果被拍了至少两次，最终生成出来的图片会有重影”。原实现用
距离变换权重对重叠帧做加权平均：两帧内容基本一致，但累计单应仍有像素级残差，
平均后同一元件会留下两条错开的边，看起来就是重影/发虚。重叠越大、重拍次数越多，
越明显。

### 本次完成

- 合成从“全重叠区加权平均”改为“按帧选区”：每个像素只取距离自身画面边界最远的
  那一帧（距离变换权重最大），不再混合两帧内容。
- 仅在两帧权重相差不超过 `_SEAM_BLEND_BAND`（归一化权重 0.02，约数像素宽）的
  接缝带内做线性过渡，去掉硬切口；大片重叠区仍只保留一帧。
- 画布改为 `uint8`，不再用 `float32` 累积，长链大画布内存降到约 1/4。
- 新增回归用例：构造重叠区亮度相差 25% 的两帧，断言接缝两侧像素分别等于各自源帧，
  而不是中间亮度（旧实现会得到平均值）；拼接用例 15 个。

### 实际执行的验证

- 全量测试：137 passed。
- 18 个真实采集会话重跑：15 个通过，3 个失败且原因与之前一致
  （`1550e34e` 重叠 5% 漏拍；`4e248de8` 与 `adb5293a` 几何不一致），
  说明合成改动不影响配准门槛。
- 人工对比 `be2a9a67`（16 帧）：旧图在多个电阻位号处出现“6949/6945”叠影，
  新图位号、丝印、板边均为单一清晰边缘，重叠区无重影。

### 仍未解决

- 硬接缝处仍有曝光/照明台阶：各帧亮度基本一致（真实会话重叠区亮度差 0.1–4.3 灰阶），
  但镜头渐晕和局部反光会让两块区域的整体观感不同，选区合成后边界可见。
  下一步可在配准后按重叠区均值做逐帧增益链，或做低频光照补偿。
- 长链累积漂移：`d5bae9eb`（8 帧，蛇形两排）首尾排间存在约 20px 错位，
  源自 15 内点级别的弱连接逐级累积，不是合成本身的问题。需要全局/回环优化
  （所有重叠帧对联合平差）才能真正消除；当前先记录为已知限制。
- 上一条记录中“拼接图无错位重影”的结论是在缩略图下观察得到的，全分辨率下
  弱连接会话仍有错位，特此更正。

## 2026-10-22：拼接稳健性——内点门槛拆分与重叠区相关性校验

### 背景

实测反馈“拼接成功概率极其灵异，只有一张板能稳定拼接”。继续核查 2026-10-22 的
8 个采集会话，发现此前“门槛不变”的结论下得太早：低纹理/重复纹理板（绿色圆形板）
的正确配准经常只有 15–30 个内点、内点比例 0.25 左右，被 `min_matches=30`
和 `min_inlier_ratio=0.30` 误杀。失败帧对经人工查看和参数扫描确认几何正确
（重叠 38%–67%、重投影误差 1–1.6px），不是拍错。

### 本次完成

- `StitchOptions` 拆开“稳定匹配下限”和“内点下限”：
  `min_matches=20`、`min_inliers=12`、`min_inlier_ratio=0.20`。
- SIFT 提点更敏感：`sift_features=8000`、`sift_contrast_threshold=0.01`
  （原 5000/0.03），并作为可配置参数，便于换板后复调。
- 新增重叠区域纹理相关性校验 `_overlap_stats`：同一遍 warp 同时计算亮度差和
  零均值归一化互相关；`min_overlap_correlation=0.30`。重复纹理/错误配准会在
  相关性上暴露，因此可以安全降低内点门槛。
- `PairQuality` 新增 `overlap_correlation`，诊断 JSON 可直接看到该值。
- 新增失败原因 `overlap_mismatch`（重叠区域纹理不一致），与
  `overlap_insufficient`（重叠面积不足）区分。
- 新增合成重复焊盘板回归用例：低内点比例仍能拼接、不同板面不能拼出假图。

### 实际执行的验证

- 全量测试：`136 passed, 1 warning in 21.05s`（拼接 14 个用例）。
- 8 个真实采集会话：6 个通过（此前 4 个），耗时 1.0–5.9s（9–16 帧）。
  - `d5bae9eb`：7 对全部通过，最低 15 内点/31%/重叠 58%/相关 0.58。
  - `ee181124`：10 帧 9 对通过，最低 31 内点/39%/重叠 66%/相关 0.56。
  - `be2a9a67`：16 帧 15 对通过，最低相关 0.40；拼接图无错位重影。
  - `4e248de8`：帧 1→2 内点 45、比例 25%、重叠 38%、相关 0.70，按新门槛通过；
    但帧 3→4 只有 8 内点、重叠 0，联系表显示两张拍到板子不同区域/面，属拍摄问题。
  - `1550e34e`：帧 2→3 重叠 5%，确为移动幅度过大漏拍，仍以
    `overlap_insufficient` 失败。
- 真实 HTTP 链路（隔离数据目录，端口 8766）：`d5bae9eb` 8 帧拼接成功，
  输出 2870×1247；随后板面处理成功，矫正图 2718×1111，`quality.passed=true`，
  轮廓 18 点。
- 人工查看 3 张新通过的拼接图，板边、丝印与元件位置连续，无错位重影。

### 补充：逐帧/逐对指标落盘

人工测试时发现内点数、内点比例、重叠率、重投影误差只在失败响应的
`error.details.quality` 里，成功任务没有地方记录。现在每次拼接都会写出
`data/kits/{kit_id}/quality/{file_id}.json`，登记为可下载文件：

- 成功：`result.quality_report_url`；失败：`error.details.quality_report_url`。
- 内容：`capture_ids`、本次生效的 `options`、`coverage_ratio`、逐帧清晰度/亮度、
  逐对的 `matches`/`inliers`/`inlier_ratio`/`overlap_ratio`/`overlap_correlation`/
  `reprojection_error`，以及失败码与原因。
- 处理/检测任务如果输入是 `capture_ids`，结果增加 `stitching_quality_report_url`，
  复用同一份 JSON；输入 `image_id` 时为 `null`。
- 写盘失败只记录日志，不把已经成功的拼接任务改成失败。
- 回归测试检查成功/失败两条路径的 JSON 内容与可访问性；全量仍 136 passed。

### 未执行/未验证

- 只复调了两块板（蓝色重复焊盘板、绿色圆形板）；换板、换镜头或改变拍摄距离后
  仍需重新验证阈值。
- 拼接仍要求相邻帧空间连续且有重叠；跳拍、漏拍、翻面拍摄不会自动恢复，
  目前只能通过失败原因提示重新采集。

## 2026-10-22：板面轮廓按真实形状保留

### 背景

实测反馈“提取的是完整 PCB 轮廓，不管什么形状，但结果都是硬矩形”。检查确认
`board.py` 的 `mask` 一直按四点 `quad` 填充，`warpPerspective` 也保留整个矩形，
所以圆角、缺口和异形边全部丢失。进一步用真实拼接图验证发现，只按饱和度做
Otsu 会把焊盘、丝印、磨损等低饱和区域判成背景，若直接改用真实轮廓，板边会
出现大块缺口。

### 本次完成

- `BoardResult` 新增 `contour`：板面真实外轮廓（原图坐标，可多于四点）；
  `mask` 改为按该轮廓填充，`quad` 继续只负责旋转/透视矫正坐标系。
- 矫正图把 `mask` 用同一单应矩阵变换后乘到图像上，板外像素压成黑色；
  圆角、缺口、圆形等形状得以保留，而不是填成矩形。
- `_extract_quad` 增加包含性检查：四点逼近必须包住整个凸包，否则退回最小外接
  矩形，避免圆角或异形边角在矫正时被裁掉。
- 分割增加第三种掩码 `saturation | value`（`shape` 通道），补回板内低饱和区域；
  原有饱和度、灰度及其反相候选保留。真实图上该通道同时解决了
  “板面占满画面时误把内部圆形丝印当板”和“低饱和磨损区咬掉轮廓”两类问题。
- `preparations.json` / 报告中的 `board` 新增 `contour`；`bbox` 取轮廓与四边形的并集。
- 测试新增 L 形异形板（正放、旋转）用例，检查真实轮廓点数、mask IoU 和
  矫正图缺口区域仍为背景色。

### 实际执行的验证

- 全量测试：`134 passed, 1 warning in 22.32s`。
- 6 张真实拼接图全部提取成功，`shape` 通道把两块占满画面的板从“内部圆形/缺口”
  纠正为完整矩形；其中 2266×1488、solidity=0.992，1566×1512、solidity=0.998。
- 真实 HTTP 全流程复跑：标准图处理 → 冻结模板 → 检测 → 报告，
  1560×1506，matches=2196，inlier_ratio=94.1%，overlap=99.8%，reproj=0.38px；
  报告中的 `board.contour` 可读。

### 未执行/未验证

- 异形板在明显透视下只做旋转矫正（退回最小外接矩形），尚未实现任意轮廓的
  透视展开。
- 板面磨损、反光严重时轮廓仍可能局部内缩，需要真实 PCB 逐张复核。

### 拼接反馈核查

用户同时反馈“拼接难度疑似上升”。用当时未改动的 `stitcher.py` 重跑 2026-10-22
的 8 个采集会话：4 个成功、4 个失败。最初把失败全部归因为拍摄重叠/顺序问题，
并要求“质量门槛保持不变”。后续复核推翻了其中一部分结论：绿色圆形板的多个
失败对几何正确、重叠充足，只是内点比例低于 0.30；真正的拍摄问题只剩
`1550e34e`（重叠约 5%）和 `4e248de8` 帧 3→4（拍到板子不同区域/面）。
处理方式与复调结果见顶部“拼接稳健性”记录。

## 2026-10-22：板面处理、标准模板与检测报告全流程

### 背景

此前“板面提取/矫正”藏在检测任务内部，标准图每次检测都要重新准备，也没有地方
承载“处理结果确认”和“标准模板冻结”。本次把图片处理能力拆成独立阶段，同时保持
外部仍是一条可一次跑通的全流程：拼接、板面处理、模板冻结、检测对齐、报告。

### 本次完成

- 新增基础服务：
  - `ArtifactService`：派生图/来源图/报告 JSON 统一写盘、文件登记、失败回滚；
    派生图不追加 `images.json`。
  - `StitchingService`：采集帧校验/读取、拼接、保存拼接图与诊断图。
  - `PreparationService`：板面提取/矫正，保存矫正图和 `preparations.json` 记录。
  - `TemplateService`：冻结/读取标准模板，按 `(template_id, AlignOptions)` 缓存
    模板矫正图与 SIFT 特征；保留旧标准图兼容路径。
  - `DetectionService`：把已准备待测板对齐到模板，输出对齐图/叠加图/质量。
  - `ProcessingPipeline`：只负责阶段顺序、进度和失败阶段映射，服务之间互不调用。
  - `ReportService`：生成并保存检测报告 JSON。
- 新增/调整接口：
  - `POST /kits/{id}/processing-jobs`、`GET /processing-jobs/{job_id}`；
    输入 `image_id` 或 `capture_ids` 二选一。
  - `POST /kits/{id}/standard-template`：从 `preparation_id` 冻结模板。
  - `POST /kits/{id}/detection-jobs`：来源扩展为
    `preparation_id` / `image_id` / `capture_ids` 三选一。
  - `GET /detection-jobs/{job_id}/report`：读取报告 JSON。
- `KitSummary`/`KitDetail` 新增 `standard_template`；上传/切换标准图会清空模板。
- `JobService` 改为任务层：输入校验、任务持久化/进度/重启恢复，实际流程委托给
  `ProcessingPipeline`；对齐图、叠加图和报告统一经 `ArtifactService`/`ReportService` 保存。
- 报告明确输出 `evaluation.status=not_available`、
  `reason=component_inspection_unavailable`，不伪造元件结论。
- 删除已由新流水线取代的 `NormalizationService`；`backend/vision/normalization.py`
  作为旧标准图兼容与纯视觉测试保留。
- `tools/detection_selftest.py` 改为完整流程：标准图处理 → 冻结模板 → 检测 →
  下载矫正图/对齐图/叠加图/报告。
- 决策：后端不生成 HTML 报告，只提供结构化报告 JSON；美观展示交给前端，
  但所有数据、状态和结论仍以后端返回为准，文件访问与路径校验继续由后端负责。

### 实际执行的验证

- 全量测试：`132 passed, 1 warning in 20.07s`。
- 用已有两张真实拼接图跑通完整 HTTP 自测（临时 uvicorn，未操作相机）：
  标准图处理成功 → 冻结模板 version=1 → 检测成功（1525×1462，matches=2343，
  inlier_ratio=93.5%，overlap=99.8%，reproj=0.39px）→ 报告下载成功。
- 新增 `backend/tests/test_processing_jobs.py`（3 个用例）：单图处理 + 冻结模板 +
  检测报告 + 模板缓存命中；多帧采集先拼接再处理；处理/模板/检测参数校验。
- 既有拼接、检测、套件、图片、相机和纯视觉测试全部保持通过。

### 未执行/未验证

- 未操作相机/PCB；真实 PCB 的板面处理与模板冻结仍需用户在显微镜（index 1）上验证。
- 元件检测模型、标注和逐项评估未接入，报告没有元件级结论。
- BOM 解析仍暂停。

## 2026-10-22：检测手动自测、测试日志隔离与预览帧率回归

### 背景

检测任务接入后只有拼接自测脚本，没有不依赖相机的手动检测入口；同时发现运行
pytest 会向真实 `logs/backend.log` 追加日志。排查后确认根因是
`backend/main.py` 在模块导入时执行 `app = create_app()`：测试收集阶段导入模块就会
创建容器、配置项目日志，并触发重启恢复逻辑改写真实 `data/` 中的任务/会话状态。

### 本次完成

- `backend/main.py` 的模块级 `app` 改为 PEP 562 惰性创建：只导入模块不再创建容器；
  `uvicorn backend.main:app`、`python -m backend.main` 和测试里的 `create_app()` 行为不变。
- 新增 `tools/detection_selftest.py`：只用标准库和公开 HTTP 接口，接收显式的
  `--standard`/`--moving` 两张图，上传、创建套件、提交并轮询检测任务、下载对齐图与
  叠加图；结束后删除临时套件（`--keep-kit` 可保留）。不做“自动取最近两张”的猜测，
  避免把不同板子的拼接图配成一对后给出误导性失败。
- 恢复 `tools/stitching_selftest.py` 预览页的 15 FPS 链式加载（上一张 `onload` 后再请求
  下一帧），并新增 `--preview-fps`（1–30）。页面实时显示“显示 FPS / 相机 read_fps /
  实际分辨率”，用于区分预览页瓶颈和相机读取瓶颈；终端恢复驱动报告帧率打印。
- README 增加“手动测试检测（不需要相机）”，TODO 与目录结构同步。

### 实际执行的验证

- 全量测试 `129 passed, 1 warning in 17.71s`；运行前后 `logs/backend.log` 均为 828 行，
  确认测试不再写真实日志；新增子进程回归测试验证仅导入 `backend.main` 不会创建
  `data/`、`logs/`。
- 用临时数据目录启动真实 uvicorn，运行 `tools/detection_selftest.py`：
  标准图 `data/selftest/stitched_d1f26608.jpg`、待测图 `stitched_d3a0c176.jpg`，
  任务成功，输出 `1534x1458`，`matches=2285`、`inliers=2169`（94.9%）、
  `overlap=99.7%`、重投影 `0.39 px`；对齐图与叠加图均下载成功。
- 预览页脚本通过 `node --check` 语法检查，目标间隔 67 ms（约 15 FPS）。

### 未执行/未验证

- 未操作相机；预览流畅度与 `read_fps` 仍需用户在显微镜（index 1）上确认。
- 检测仍不执行元件检查，元件评估与阈值调优未开始。

## 2026-10-22：接入检测任务流与标准图缓存

### 背景

归一化流水线此前只是纯视觉模块。批量检测时，如果每张待测图都重新提取标准板并计算
SIFT 特征，会重复消耗同一次板提取和特征计算；同时还没有接口把“标准图 → 待测图 →
对齐结果”跑成异步任务。

### 本次完成

- 新增 `backend/services/normalization_service.py`：
  - `resolve_inputs` 校验套件、标准图、待测图归属与文件可用性；缺少标准图返回
    `409 kit_not_ready`，待测图不属于套件返回 `404 file_not_found`。
  - `NormalizationService` 按 `(kit_id, 标准图 ID, NormalizeOptions)` 缓存
    `prepare_reference` 的结果（标准板矫正图 + SIFT 特征），使用线程安全的有界 LRU；
    失败的标准图结果同样缓存，避免反复处理不可用标准图。
  - 容量由 `Settings.reference_cache_size` / `PCB_REFERENCE_CACHE_SIZE` 控制，默认 8。
  - `normalize_kit_image` 只解码待测图，再调用 `normalize_with_prepared` 复用缓存。
- 扩展 `backend/vision/normalization.py`：
  - 新增 `PreparedReference`、`prepare_reference`、`normalize_with_prepared`；
    `normalize_pair` 保持原有行为，内部改为两步调用。
  - `alignment.py` 新增 `ReferenceFeatures` 与 `extract_reference_features`；
    `align_to_reference` 可接收已计算特征，形状/参数不匹配时自动重算并写 debug 日志。
- 新增检测任务：
  - `JobService.create_detection_job` / `get_detection_job` / `_run_detection`；
    复用拼接任务的持久化、单工作线程、进度与重启中断恢复。
  - 成功时保存对齐图（JPEG 95）与双色叠加图到套件目录并登记，但不追加
    `images.json`；任务结果包含 `aligned_image_url`、`overlay_image_url`、
    `reference_cache_hit`、尺寸与对齐质量。
  - 失败时把归一化阶段码、`cause_code` 和完整质量指标放进 `error.details`。
  - 消息明确写“元件检查尚未接入”，不把归一化成功当成完整评估结论。
- 新增接口：`POST /api/v1/kits/{kit_id}/detection-jobs`（202）、
  `GET /api/v1/detection-jobs/{job_id}`；`JobData.result` 扩展检测结果模型。
- 抽出 `_write_registered_jpeg` 统一派生图落盘/登记/清理；拼接读取帧改用
  `load_bgr_image`，任务服务不再直接依赖 OpenCV 解码。
- 新增 `backend/tests/test_detection_jobs.py`（4 个用例）：成功结果与文件访问、
  缓存命中/标准图更换后失效、创建参数校验、待测图/标准图两类失败。
- 全量测试：`128 passed, 1 warning`。

### 实际执行的验证

- 全量测试：`128 passed, 1 warning in 17.37s`。
- 用 `data/selftest/` 的两张真实拼接图通过检测任务接口跑通：
  标准图 `board_stitched_d1f26608.jpg`，待测图 `board_stitched_d3a0c176.jpg`。
  - 任务成功，输出对齐图 `1533x1457`，对齐质量 `matches=2348`、`inliers=2215`
    （0.943）、`overlap=0.997`、重投影误差 `0.39 px`。
  - 对齐图与叠加图均可通过文件接口访问；第二次检测 `reference_cache_hit=true`。
  - 两张真实图都带 `board_touches_edge` / `board_irregular_shape` 告警：板面靠近
    画面边缘，不能自动证明已拍全。当前按告警继续输出结果，仍需人工确认拼接/拍摄范围。

### 尚未验证

- 检测任务不执行元件检查，批量检测/评估接口仍未实现。
- 真实标准图/待测图的阈值与告警处理仍需在稳定性测试中系统验证。

## 2026-10-22：图像归一化流水线

### 背景

`RegionEvaluator` 要求标准图与待测图同尺寸、共用坐标系。拼接只解决“拍不全”，
板提取只解决“板在画面里的位置/角度不固定”，两者还没有串成一条可直接调用的流程。

### 本次完成

- 新增 `backend/vision/normalization.py`：
  - `normalize_pair(reference, moving, options)` 依次执行
    `extract_board(标准图)` → `extract_board(待测图)` → `align_to_reference(标准板, 待测板)`。
  - 成功返回 `reference_image`（标准板矫正图）与 `aligned_image`（同高宽待测图）；
    板提取得到的 quad/mask/homography 仍保留在 `reference_board`/`moving_board` 中。
  - 标准图同样重新提取板面；标准图没有可分割背景时明确失败，避免两边坐标系不一致。
  - 失败码按阶段划分：`normalize_reference_board_failed`、
    `normalize_moving_board_failed`、`normalize_alignment_failed`；
    `stage` 指明阶段，`cause_code` 保留底层 `board_*` / `align_*` 失败码。
  - 失败不返回半成品图像，但保留已执行阶段的质量指标；板提取告警附加
    `stage=reference_board|moving_board`。
  - `NormalizeOptions` 组合 `BoardOptions` 与 `AlignOptions`，默认值可直接用于 720p/1080p。
- 修复 `alignment.py` 的重叠率计算：近似恒等变换会把边界坐标算成 `-1e-13`，
  OpenCV `intersectConvexConvex` 在这种输入下把重叠面积少算近一半
  （同尺寸同内容时 `overlap_ratio=0.52`）。先把贴近边界的坐标吸附到边界，
  修正后为 `1.0`，并新增恒等对齐回归测试。
- 新增 `backend/tests/test_normalization.py`（12 个用例）：旋转/透视矫正后归一化、
  灰度输入、标准图/待测图/对齐三类失败、紧裁标准图失败、告警阶段标记、`to_dict` 口径。
- 全量测试：`124 passed, 1 warning`。

### 实际执行的验证

- 全量测试：`124 passed, 1 warning in 15.61s`。
- 用 `data/selftest/` 的三张真实拼接图交叉验证（同一块板、同一套光照）：

| 标准图 | 待测图 | matches / inliers | overlap | 重投影误差 | 结果 |
|---|---|---|---|---|---|
| stitched_d1e73a75.jpg | stitched_d1f26608.jpg | 426 / 306 | 0.988 | 0.65 px | 通过 |
| stitched_d1e73a75.jpg | stitched_d3a0c176.jpg | 361 / 259 | 0.989 | 0.60 px | 通过 |

两张都无板提取告警；标准板矫正图 987×758，待测图对齐后同尺寸。

### 当前边界

- 归一化仍是纯视觉模块，未接入 API/任务流。
- 每次调用都会重新提取标准板并计算特征；批量检测接入服务层时应缓存标准图结果。
- 阈值只在合成图和同一块真实板/同一套光照上验证过；标准图必须带背景的约束
  还需要用真实上传图确认。

### 下一步

1. 把归一化接入检测任务流，输出 `reference_image`/`aligned_image` 与阶段失败详情。
2. 缓存标准板提取与特征，避免每张待测图重复计算。
3. 用真实标准图/待测图复调阈值，再做稳定性测试。

## 2026-10-21：合并板提取模块与文档口径对齐

### 本次完成

- 将 `feature/board-extraction` 合入 `main`；当前 `main` 同时包含 OCR 移除、
  系统能力自检和 PCB 板提取。
- 合并后全量测试：`111 passed, 1 warning in 11.93s`。
- 逐份检查 README、API 口径、主契约、架构、TODO、开发记录和交接说明，
  统一已实现模块、测试数字与下一步口径。

### 当时边界

- 板提取当时仍是纯视觉模块，尚未接入 API/任务流；归一化流水线在 2026-10-22 实现。
- 根目录未跟踪的 `requirements.txt` 已删除；依赖只以 `backend/requirements.txt` 为准。
- 合并提交使用 Conventional Commits 的 `feat:` 类型；已有历史提交保持不变。

## 2026-10-21：系统能力自检与依赖可见性

### 背景

同事拿到代码后无法判断“依赖是否真的装对了”：服务能启动不代表版本与
`backend/requirements.txt` 一致，缺包或版本漂移往往要等到某个接口调用才暴露。
项目根目录还出现过一份未跟踪的 `requirements.txt`，容易与仓库内的清单混淆。

### 本次完成

- 新增 `GET /api/v1/system/capabilities`，全部按当前进程探测：
  - `runtime`：Python 版本；`importlib.util.find_spec("torch")` 判断是否安装，
    可导入时读取 `torch.cuda.is_available()`、`torch.version.cuda`、GPU 名称；
    探测结果进程内缓存，避免重复导入。
  - `dependencies`：解析 `backend/requirements.txt` 的 `package==version`，
    用 `importlib.metadata.version()` 对照实际版本，输出
    `missing` / `version_mismatch` 明细；清单不可读或无固定条目时
    `status=unavailable`。只暴露清单名，不返回绝对路径。
  - `camera`：调用 `CameraService.list_devices()`；无设备为 `not_ready`，
    探测异常为 `failed`，异常细节只写日志。
  - `stitching`：实际调用 `cv2.SIFT_create()`。
  - `detector`：扫描 `models/` 下 `.pt/.pth/.onnx/.engine/.ckpt`；有权重也只报
    `detector_not_implemented`，不假装检测器可用。四类评估器统一 `not_ready`。
- 服务启动时执行同一份依赖检查，缺失/版本不一致写 `WARNING` 日志。
- 新增 `backend/services/capabilities_service.py`、`backend/schemas/system.py`、
  `backend/api/v1/system.py`；`Container` 注入服务，路由挂到 `/api/v1`。
- 同步 README、API 口径、主契约、架构与 TODO。

### 实际执行的验证

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_capabilities.py backend/tests/test_health.py -q
```

结果：`13 passed, 1 warning in 0.39s`。

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -q
```

结果：当时的能力分支为 `96 passed, 1 warning in 11.29s`；与板提取合并后为
`111 passed`（见顶部合并记录）。

依赖自检第一次运行就发现 `backend/requirements.txt` 里 `pyqt5_sip==2.18.0`
写错（PyPI 只有 `12.x`），而实际安装的是 `12.18.0`，这正是新环境安装会失败、
但已有环境不容易察觉的问题。已修正为 `pyqt5_sip==12.18.0`。

修正后：

```powershell
.\.venv\Scripts\python.exe -m pip install --dry-run -r backend\requirements.txt
```

可以完整解析且全部 satisfied；自检返回 `dependencies.status=ok`，
`checked=11`。mismatch 路径由临时 requirements 用例覆盖。

### 未执行/未验证

- 未在真实相机上调用能力接口，避免占用硬件；相机分支由 FakeCameraBackend 覆盖。
- 当前 `.venv` 未安装 torch，`runtime` 实际返回 `torch_available=false`；
  CUDA/GPU 分支需在装有 PyTorch 的环境验证。
- 根目录未跟踪的 `requirements.txt` 已删除；安装以 `backend/requirements.txt` 为准。

## 2026-10-21：PCB 板提取与透视矫正

### 背景

拼接解决“相机拍不全一块板”，但拼接图仍带背景，且板面位置和角度每次手摆都不同。
下游 `RegionEvaluator` 需要无背景、方向一致的板图，因此新增纯算法模块
`backend/vision/board.py`，每张图独立提取，不依赖固定坐标或母版。

### 本次完成

- 新增 `backend/vision/board.py`：
  - `extract_board(image, options)` → `BoardResult`，成功时返回矫正图 +
    原图坐标 `mask` / `quad` / `bbox` / `angle` + `homography` + 质量指标；
    失败时不返回半成品图。
  - 分割优先 HSV 饱和度（阻焊层有颜色，背景通常中性/黑色），失败回退灰度；
    两种极性都尝试，避免深色板面被 Otsu 判成背景。
  - 形态学闭/开运算去噪，`RETR_EXTERNAL` 取最大轮廓，凸包实心度作为质量指标。
  - 四边形优先 `approxPolyDP` 保留透视，失败退回 `minAreaRect`；按
    左上/右上/右下/左下排序并拒绝重复点。
  - 轮廓分析在 `max_working_dimension` 副本上完成，四边形换算回原图坐标后
    再对原图做 `warpPerspective`，输出保留原始细节；尺寸受最大边/像素数限制。
  - 失败码：`board_invalid_image` / `board_not_found` / `board_area_invalid` /
    `board_perspective_invalid`。
  - 告警：`board_touches_edge`、`board_small_in_frame`、`board_low_contrast`、
    `board_irregular_shape`、`board_output_downscaled`。
- 新增共享 `backend/vision/image_ops.py::to_bgr`；`stitcher.py` 与 `alignment.py`
  改为共用，拼接保留“非 uint8 截断转换”，对齐/板提取保持严格校验。
- 新增测试辅助 `make_board_scene` / `make_perspective_board_scene` /
  `rotate_with_alpha`，可生成带背景、旋转、透视的合成板面。
- 新增 `backend/tests/test_board.py`（15 个用例）：直立/旋转/透视矫正、
  分析缩放后仍输出原分辨率、输出尺寸上限、空背景、过小板面、触边告警、
  低对比度告警、灰度输入、非法输入、mask/quad/bbox/单应一致性。

### 实际执行的验证

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_board.py -q
```

结果：`15 passed, 1 warning in 0.88s`。

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -q
```

结果：板提取分支当时为 `104 passed, 1 warning in 15.34s`；与能力自检合并后为
`111 passed`（见顶部合并记录）。

真实拼接图（`data/selftest/`，不提交）验证：

| 文件 | 尺寸 | area | solidity | angle | contrast | 结果 |
|---|---|---|---|---|---|---|
| stitched_d3a0c176.jpg | 1665×1592 | 0.851 | 0.967 | -0.26° | 109.9 | 通过 |
| stitched_d1f26608.jpg | 1649×1590 | 0.858 | 0.967 | -0.34° | 121.2 | 通过 |
| stitched_d1e73a75.jpg | 862×1059 | 0.844 | 0.988 | 1.21° | 120.8 | 通过 |

三张都走饱和度通道，无告警；矫正图、mask、四边形叠加图保存到
`data/selftest/board_*`，人工检查板边贴合、无背景残留。

### 未执行/未验证

- 只用了同一块板、同一套光照的三张拼接图；其他板色（黑/蓝/白阻焊）、
  强反光、浅色背景、板面被裁切时仍需实测复调阈值。
- 当时尚未接入归一化流水线或 API/任务流；归一化流水线于 2026-10-22 实现。
- 未实现用板面 mask 对矫正图二次裁边；当前四边形即板面边界，
  `minAreaRect` 回退路径可能包含少量背景三角区。

### 下一步

1. 归一化流水线：拼接图 → `extract_board` → `align_to_reference` → 同尺寸图。
2. 用更多真实板/背景组合复调 `BoardOptions` 与 `AlignOptions`。
3. 再进入稳定性测试与产品功能。

## 2026-10-21：统一坐标系——测试图对齐到标准图

### 背景与方案修正

产品流程是：标准图建套件 → 选择套件 → 上传待测图 → 与标准图对比 → 输出结果。
拼接只解决“相机拍不全一块板”的问题；拼出完整板图后，待测板由人工摆放，
位置和角度都不固定，因此不能依赖固定坐标或母版标定。

正确做法是每张图独立处理：拼接 → 提取 PCB 板并去除背景 → 旋转/透视矫正 →
用特征匹配求单应矩阵，把待测图变换到标准图坐标系。这样后续
`RegionEvaluator` 始终在同尺寸、同坐标系的图像上比较，标准图与待测图的
坐标误差不会直接影响检测。旧代码 `backend/core/cv_align.py` 的
`PCBAligner.align_image` 正是这一步，但它依赖 `PathManager` 读写路径、
没有质量指标，且缩放后的待测图直接按标准图尺寸输出会损失细节。

### 本次完成

- 新增 `backend/vision/alignment.py`（纯算法、无 IO）：
  - `align_to_reference(reference, moving, options)` → `AlignResult`
  - 特征在缩放到 `max_working_dimension` 的副本上提取，单应矩阵换算回原图
    分辨率后再 `warpPerspective`，输出与标准图同高宽且保留原图细节。
  - CLAHE + 亮度归一化减轻两次拍摄的曝光差异；FLANN + Lowe ratio + RANSAC。
  - 质量指标：`matches`、`inliers`、`inlier_ratio`、`reprojection_error`、
    `overlap_ratio`；失败码 `align_invalid_image` / `align_insufficient_features` /
    `align_too_few_matches` / `align_homography_failed` / `align_unstable_matches` /
    `align_no_overlap`，失败时不返回半成品图。
  - `build_overlay()` 生成蓝/绿双色叠加图，供人工核对对齐效果。
  - 防御性校验：空图、非 uint8、通道数不支持、`knnMatch` 异常、单应矩阵非有限值。
- `make_pcb_canvas` 上移到 `backend/tests/helpers.py`，拼接与对齐测试共用。
- 新增 `backend/tests/test_alignment.py`（11 个用例）：旋转/缩放/平移后可对齐、
  低分辨率特征求解仍输出原分辨率、平坦图特征不足、阈值不可达时匹配不足、
  非法输入、灰度输入、叠加图通道与尺寸校验。

### 实际执行的验证

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_alignment.py -q
```

结果：`11 passed, 1 warning in 1.80s`。

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -q
```

结果：`89 passed, 1 warning in 12.00s`。

### 未执行/未验证

- 尚未用真实 PCB 拼接图验证对齐成功率和阈值。
- PCB 板轮廓提取/旋转矫正模块（`backend/vision/board.py`）当时尚未实现
  （后续已完成，见本文件 2026-10-21 板提取记录）。
- 对齐模块尚未接入 API/任务流，暂不影响现有契约。

## 2026-10-21：提高相机预览帧率并暴露实测帧率

### 问题

用户观察到的低帧率来自自测预览页：原来每 300 ms 轮询一次（约 3.3 FPS），
不是相机原生帧率，抓帧线程本身没有节流。OpenCV 打开时只设置分辨率，
没有请求 MJPG 或目标帧率；DirectShow 默认可能使用 YUY2，USB2 带宽
无法支撑 720p/1080p 的高帧率。

### 本次完成

- `OpenCVCameraBackend` 打开时按 `FOURCC → 分辨率 → 帧率` 请求 MJPG 和
  30 FPS；新增可单测的 `configure_capture()`。设备枚举只探测出帧，不改采集模式。
- 回读 `CAP_PROP_FPS` / `CAP_PROP_FOURCC` 写入会话元数据，并在打开日志和
  自测脚本中显示。
- 抓帧线程累计 `frames_read`；会话响应新增 `read_fps`（启动以来平均实际读取
  帧率，采样不足 0.2 秒为 `null`），用于区分相机瓶颈与预览页瓶颈。
- 自测预览页改为 66 ms（约 15 FPS），并在 `img.onload` 后再请求下一帧，
  避免上一张未加载完就堆积请求。
- `Settings` 新增 `camera_target_fps=30`（`PCB_CAMERA_FPS` 可覆盖）和
  `camera_preferred_fourcc="MJPG"`（`PCB_CAMERA_FOURCC` 可覆盖，空字符串表示不请求）。
- 会话响应新增 `fps`/`fourcc`/`read_fps`，旧会话缺省为 `null`；
  API 契约、README、架构文档同步。
- 自测脚本收敛输出：移除成功后的手工检查提示，预览页只保留状态信息。

### 实际执行的验证

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_camera.py -q
```

结果：`20 passed, 1 warning in 2.05s`。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

结果：`78 passed, 1 warning in 12.07s`。warning 仍是 TestClient 对 `httpx` 的弃用提示。

### 用户实测

2026-10-21 用户确认：预览流畅，拼接测试通过。

### 未执行/未验证

- 驱动可能拒绝 MJPG 或目标帧率；代码只回读和记录，不做强制或反复重试。
- 分辨率自适应尚未实现；计划按“试开候选模式 + 实测 FPS”实现。

## 2026-10-20：修复 640×480 采集导致的拼接纵向拉伸

### 问题

最后一次成功拼接 `d1e73a75-36cf-45fd-a3f3-52be7cbea417`（15 帧、设备 index 1）输出
862×1059，PCB、丝印和元件在纵向明显被拉长。

### 定位

- 拼接引擎没有引入拉伸：用 SIFT + `estimateAffine2D` 把每一帧和拼接结果对齐，
  局部缩放各向同性（`sx≈sy≈1.00`，各向异性 < 2%）；相邻帧单应矩阵的奇异值也接近相等。
- 拉伸来自采集帧本身。同一设备、同一块 PCB 的 1920×1080 历史帧与本次 640×480 帧对齐：
  `sx=0.2144`、`sy=0.2868`，`sy/sx=1.3376`，约等于
  `(1920/640)/(1080/480)=1.333`。说明该相机的 640×480 模式是把 16:9 画面
  非等比压缩到 4:3（纵向放大 4/3），拼接只是如实保留。
- 因此历史 640×480 采集数据不能再用于阈值校准，需要按 16:9 重拍。

### 本次完成

- `Settings` 新增 `camera_default_width=1280`、`camera_default_height=720`；
  可用 `PCB_CAMERA_WIDTH`/`PCB_CAMERA_HEIGHT` 覆盖。
- 打开采集会话未指定 `width`/`height` 时，后端请求 1280×720，不再落到驱动默认的 640×480。
- 会话元数据与响应新增 `requested_width`/`requested_height`，与 `actual_*` 对照，
  能发现驱动未接受请求分辨率；旧会话字段为 `null`。
- `tools/stitching_selftest.py` 默认请求 1280×720；相机返回的分辨率与请求不一致时打印
  拉伸风险提示。
- README、API 契约、架构文档同步说明 4:3 采集的拉伸风险和默认值。

### 实际执行的验证

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_camera.py -q
```

结果：`15 passed, 1 warning in 1.55s`。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

结果：`73 passed, 1 warning in 9.91s`。warning 仍是 TestClient 对 `httpx` 的弃用提示。

### 未执行/未验证

- 需要用户用真实相机在 1280×720 或 1920×1080 下重拍 PCB 多帧，确认画面比例和拼接结果；
  当前机器上的相机不能由自动化测试直接占用。
- 没有自动检测“传感器原生宽高比”的方法：OpenCV/DirectShow 不暴露模式列表，
  因此只能在默认值、会话字段和自测脚本提示上规避；驱动仍可能忽略请求。

## 2026-10-20：拼接手动自测脚本

### 本次完成

- 新增 `tools/stitching_selftest.py`，只依赖标准库，通过公开 HTTP 接口完成：
  - 相机枚举、打开会话、浏览器实时预览页
  - Enter 拍摄、`d` 删除上一张、`q` 结束并自动创建套件和拼接任务
  - 轮询任务进度，成功时下载拼接图/诊断图，失败时打印 reason、相邻帧指标和诊断图
  - 退出时关闭相机会话；支持 `--device`、`--width/--height`、`--no-browser`、`--keep-session`、`--wait`
- README 增加“手动测试拼接（当前没有前端时）”步骤

### 实际执行的验证

用临时数据目录启动后端（端口 8766），真实相机 index 0：

- 默认分辨率：打开 640×480，拍摄 2 张未移动画面的帧，任务成功，输出 640×480，warning 为 `duplicate_capture`
- 指定 `--width 1280 --height 720`：实际打开 1280×720，拍摄 2 张，任务成功，输出 1280×720
- 两次脚本退出后都成功关闭相机会话；`--no-browser`、临时输出目录正常
- 后端不可用时的提示信息已验证

### 未执行/未验证

- 没有移动 PCB，两次都是同一画面，只验证了脚本、真实相机和任务链路，**不是**真实多帧拼接质量验证。
- 没有测试拍摄中 `d` 删除后的重新拍摄、任务失败诊断图打开等交互分支。
- 没有在前端接入后复测；前端仍应负责预览、拍摄引导和结果确认。

## 2026-10-20：拼接特征按帧缓存

### 本次完成

- `stitch_frames` 为每帧增加 SIFT 特征缓存
  - 之前每对相邻帧都重新提取两侧特征，N 帧共 2(N-1) 次
  - 现在每帧最多提取 1 次，相邻帧复用；配准提前失败时只计算到失败对涉及的帧
  - 匹配、几何门槛、曝光校验、融合和输出逻辑未改变
- 测试从 12 个拼接用例到全量 72 个用例均通过，行为不变

### 实际执行的验证

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_stitcher.py -q
```

结果：`12 passed, 1 warning in 3.73s`。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

结果：`72 passed, 1 warning in 10.19s`。warning 仍是 TestClient 对 `httpx` 的弃用提示。

### 未执行/未验证

- 未在真实 1280×720 多帧上测耗时；合成用例只能说明逻辑正确和大致趋势。
- 未做内存峰值测量；缓存只保留关键点和描述子，不保留整帧副本。

## 2026-10-20：修复拼接任务标准图切换 warning 丢失

### 问题

`_run_stitching` 在 `set_as_standard=true` 且切换失败时，把 `set_standard_failed`
追加到局部 `warnings`，但随后用 `result.quality.to_dict()` 重建 `quality` 时没有合并
该列表，导致接口返回的 `result.quality.warnings` 丢失这条提示，与架构文档的描述不一致。
拼接图本身未丢失，任务仍为 `succeeded`。

### 本次完成

- `job_service._run_stitching`：把额外 warnings 合并到 `result.quality.warnings`
- 新增用例：monkeypatch 让 `KitService.set_standard_image` 抛异常，断言
  - 任务仍为 `succeeded`，拼接图 URL 可访问
  - `result.quality.warnings` 包含 `set_standard_failed`
  - 任务消息包含“设为标准图失败”
  - 套件仍无标准图、状态仍为 `draft`

### 实际执行的验证

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_stitching_jobs.py -q
```

结果：`8 passed, 1 warning in 3.53s`。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

结果：`72 passed, 1 warning in 10.81s`。warning 仍是 TestClient 对 `httpx` 的弃用提示。

### 未执行/未验证

- 失败场景通过 monkeypatch 模拟，未复现真实磁盘写失败。
- `set_standard_failed` 只在任务结果中出现；前端重试链路尚未联调。

## 2026-10-20：拼接链多帧与 JPEG 压缩用例

### 本次完成

- 新增 `test_six_jpeg_tiles_stitch_with_accumulated_homographies`
  - 1300×700 合成 PCB 画布，500×400 切片按 2 行 × 3 列蛇形顺序拍摄
  - 每帧先 JPEG 质量 95 编码再解码，模拟相机采集落盘后的真实输入
  - 校验 5 对相邻帧全部配准、输出不小于 1250×650、覆盖率 > 0.5
- 新增 `test_nine_jpeg_tiles_cover_three_by_three_pcb`
  - 1300×1000 画布，3×3 蛇形 9 帧，单应链累积 8 对
  - JPEG 质量 90，校验输出不小于 1250×950、覆盖率 > 0.6
- 仅新增测试，未修改拼接算法；用于防止顺序单应链累积误差和 JPEG 伪影回归

### 实际执行的验证

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_stitcher.py -q
```

结果：`12 passed, 1 warning in 4.25s`。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

结果：`71 passed, 1 warning in 9.86s`。warning 仍是 TestClient 对 `httpx` 的弃用提示。

### 未执行/未验证

- 仍是合成图，不代表真实显微镜画面的纹理、反光、暗角、桶形畸变和自动曝光变化。
- 未覆盖拍摄顺序错误（跳拍、回头拍）；当前要求相邻帧空间连续且有重叠。
- 未验证帧数继续增加、或某对配准精度下降时的全局误差；引擎目前遇到失败对即整体失败。

## 2026-10-20：相机单帧删除

### 本次完成

- 新增 `DELETE /api/v1/camera/sessions/{session_id}/captures/{capture_id}`
  - 删除 `session.json` 中的帧元数据、`file_registry` 登记和 JPEG 文件
  - 打开中或已关闭的会话都允许删除
  - 剩余帧 `sequence` 重排为连续 `1..N`，后续拍摄从 `N+1` 继续
  - 响应 `{"deleted": true, "capture_id": "uuid"}`
- `CameraService` 增加按会话 ID 哈希分片的记录锁（固定 64 把），拍摄、删除、关闭共用同一分片锁，避免并发覆盖 `session.json`；分片锁不随会话数增长
- 拼接任务加载帧时，如果帧已被删除，转换为 `stitching_failed` / `details.reason=capture_missing`，不把 `file_not_found` 漏进任务错误
- 补充 3 个相机用例，覆盖删除、重排、重新拍摄、关闭后删除、未知会话/帧、非法 UUID

### 实际执行的验证

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_camera.py backend/tests/test_health.py -q
```

结果：`20 passed, 1 warning in 1.65s`。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

结果：`69 passed, 1 warning in 8.11s`。warning 仍是 TestClient 对 `httpx` 的弃用提示。

### 未执行/未验证

- 未用并发请求实际压测“拍摄 + 删除 + 关闭”同时发生；目前只通过锁设计保证串行化。
- 未专门触发“删除正在被运行中任务引用的帧”的时序；`capture_missing` 分支尚未有自动化用例。
- 未测试删除大量帧或大量历史会话后的性能；记录锁使用固定 64 个分片，不随会话增长。

### 已知问题与风险

- 元数据已删除但文件删除失败时，可能留下孤儿 JPEG；已记日志，不影响帧列表和拼接。
- 删除不会阻止正在排队/运行的拼接任务；任务会在加载阶段明确失败，需重新提交。
- 不同会话哈希到同一分片时会短暂互相等待；分片锁只保护 `session.json` 的读改写，不覆盖图像算法。

## 2026-10-20：拼接任务 API 与标准图闭环

### 本次完成

- `backend/services/job_service.py`
  - `ThreadPoolExecutor(max_workers=1)` 串行执行拼接，避免与相机抓帧线程抢 CPU
  - 任务持久化、进度/阶段更新、成功结果落盘、失败原因与诊断图返回
  - 成功拼接图写入套件图片目录、登记文件、追加 `images.json`（`kind=standard_stitched`）
  - 可选 `set_as_standard`；切换失败只加 warning，不丢弃已生成拼接图
  - `from-stitch` 核对“本套件 + 成功拼接任务”，拒绝任意图片冒充拼接结果
  - 启动扫描遗留任务，`queued/running` 统一改为 `failed`（`job_interrupted`）
- `backend/storage/job_store.py`
  - 每任务一个 JSON：`data/jobs/{job_id}.json`，原子写
  - 损坏任务文件跳过并记日志，不阻塞服务启动
- `backend/schemas/job.py`：创建、查询、结果、错误、from-stitch 模型
- `backend/api/v1/jobs.py`、`backend/api/v1/stitching.py`
- `Container` 增加 `job_store`/`job_service`；lifespan 退出时先关闭任务执行器
- 新增稳定错误码：`job_not_found`（404）、`job_interrupted`、`stitching_insufficient_images`（422）、`stitching_failed`（任务状态）、`image_quality_rejected`（422）

### 设计原因

1. 拼接是 CPU 长任务，放线程池而不是 HTTP 请求线程，接口用 `202 + job_id` 立即返回。
2. 默认只开 1 个工作线程：相机抓帧线程需要持续运行，多个拼接并发会拖垮预览和拍摄。
3. 任务先持久化再提交执行器，保证前端拿到 `job_id` 后一定能查到；执行器不可用时任务写入失败状态。
4. 失败不生成拼接图，只在 `error.details` 返回原因、数值指标和诊断图，避免前端误用半成品。
5. `from-stitch` 不信任调用方传入的任意 `image_id`，必须能反查到本套件的成功任务；这是防止“随便上传一张图当拼接结果”的边界。
6. 服务重启不尝试恢复拼接：线程和 OpenCV 状态已丢失，恢复半成品风险高于重新提交，因此统一标记 `job_interrupted`。
7. `score` 继续返回 `null`，不因任务化而编造质量分。

### 实际执行的验证

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_stitching_jobs.py -q
```

结果：`7 passed, 1 warning in 2.53s`。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

结果：`66 passed, 1 warning in 7.56s`。warning 仍是 TestClient 对 `httpx` 的弃用提示。

测试覆盖：
- 假相机连续采集 4 张蛇形重叠切片 → 拼接成功 → 文件/诊断图可访问 → `from-stitch` 切换标准图
- `set_as_standard=true` 自动切换标准图
- 空白帧导致 `blur` 失败，错误详情包含质量指标和诊断图
- 少于 2 帧、重复 ID、非 UUID、缺失 ID、未知套件、未知字段的 422/404
- `from-stitch` 拒绝非拼接图片
- 二次调用 `from-stitch` 幂等、`auto_annotate=false` 无 warning
- `queued`/`running` 任务重启后变为 `job_interrupted`
- 未知任务、非法任务 UUID 的稳定错误

### 未执行/未验证

- 未用真实电子显微镜 + 真实 PCB 多帧走完整“拍摄 → 拼接任务 → 标准图”链路；本次使用假相机和合成 PCB。
- 未测试高分辨率多帧（如 4K × 10 张）的耗时、内存峰值和前端轮询体验。
- 未测试多个任务排队、服务退出时仍在运行的任务、磁盘写满等异常。
- 未实现任务取消、队列上限、历史任务清理。
- 未做前端实际联调；任务结构和新增错误码需前端确认。

### 已知问题与风险

- 任务队列无上限：短时间提交大量任务会占用内存和磁盘，后续需要限制或拒绝。
- 任务 JSON 永久保留，尚无清理策略。
- 单进程内存状态：多 worker 部署会让任务文件锁失效，且执行器不共享；当前只支持单进程 uvicorn。
- `from-stitch` 只验证任务来源，不重新验证图片内容；若拼接图文件后来被外部篡改，不会再次检查。
- 拼接图质量门槛基于合成图，真实 PCB 仍需复调阈值。

### 下一步

1. 真实显微镜多帧拍摄验证与阈值复调。
2. 单帧删除接口与前端拍摄引导。
3. `system/capabilities`、BOM 上传/解析（无法提取位号返回 422）。
4. 模型就绪后再做自动标注，不提前造框。

## 2026-10-20：相机采集与预览接口

### 本次完成

- `backend/vision/camera.py`
  - OpenCV DirectShow 设备探测（0..3，5 秒缓存），失败回退默认后端
  - 打开设备后同步读取首帧，失败即释放并报错，不建立假会话
  - 手柄封装、JPEG 编码、预览等比缩小
- `backend/services/camera_service.py`
  - 每个设备一个后台抓帧线程，HTTP 请求只读取最新帧
  - 同设备会话互斥；打开、查询、关闭；退出时 `close_all()`
  - 拍摄：JPEG 写盘 → 文件登记 → 会话元数据，失败逆序清理
  - 连续读帧失败自动关闭会话并记录 `last_error`
  - 进程重启遗留 `open` 会话统一转 `closed`，已拍帧保留
- `backend/storage/camera_store.py`
  - `data/camera/sessions/{session_id}/session.json`
  - `data/camera/sessions/{session_id}/captures/{capture_id}.jpg` 原子写
- 新增接口：设备枚举、会话打开/查询/关闭、拍摄、帧列表、JPEG 预览
- 预览是主契约缺失的补充接口，已在 `docs/API_CONTRACT.md` 标注需前端同步
- 新增稳定错误码：`camera_session_not_found`（404）、`camera_session_closed`（409）
- `ImageAsset.kind` 增加 `camera_capture`

### 实际执行的验证

```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests\test_camera.py -q
```

结果：`11 passed, 1 warning in 1.20s`。

```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests -q
```

结果：`59 passed, 1 warning in 4.66s`。

真实设备（仅在临时目录写入，验证后删除）：
- `GET /camera/devices` 返回 index 0、1、3，`name=null`
- index 0 请求 1280×720，实际 1280×720
- 预览返回 `image/jpeg`，约 16 KB
- 拍摄返回 `camera_capture`，JPEG 约 119 KB，`GET /files/{capture_id}` 正常
- 关闭返回 `closed`，抓帧线程退出

### 未执行/未验证

- 未在真实相机上做多帧移动拍摄，因此未用真实 PCB 验证拼接链路。
- 未验证曝光/白平衡/对焦锁定；部分 UVC 相机不支持 OpenCV 设置。
- 未验证拔插摄像头、设备被其他程序独占、长时间运行的内存稳定性。
- 未实现单帧删除、相机参数设置、设备友好名称。
- 未做前端实际联调；预览接口和新增错误码需前端确认。

### 已知问题与风险

- OpenCV 无法提供设备名称，前端只能显示索引和实际分辨率。
- 设备探测会短暂打开每个索引，可能让摄像头指示灯闪烁；已加 5 秒缓存。
- 关闭时先 `release()` 再等线程退出，是为了解除阻塞中的 `read()`；若驱动不响应，线程可能延迟退出，已记 warning。
- 相机帧存 JPEG（质量 95），不是无损原始传感器数据；满足“逐帧保留”但不保留相机 RAW。
- 采集线程和拼接引擎同时跑会抢 CPU；后续拼接任务需要串行或限并发。

## 2026-10-20：图像拼接引擎（纯算法切片）

### 背景与优先级调整

用户明确：标注需要先训练元器件检测模型，暂不做；当前最高优先级是图像拼接。相机一次拍不到 PCB 全貌，需要拍 X 张后拼成完整图。BOM 无法提取位号时必须返回 422；`bom_already_exists`（409）与 `job_interrupted` 两个稳定错误码已确认。

### 本次完成

- `backend/vision/stitcher.py` 纯函数拼接引擎
  - 输入按拍摄顺序排列的图像，只配准相邻帧
  - SIFT 特征、FLANN KDTree、Lowe ratio、RANSAC 单应
  - 特征尺度单应矩阵换算回原始分辨率
  - 顺序单应链、全局画布边界、输出尺寸/像素上限与整体缩放
  - 距离变换羽化融合
  - 质量门槛：模糊、重叠区域曝光差、稳定匹配不足、内点比例、重叠率、几何合理性、重投影误差
  - 失败返回明确原因，不伪造成功图或质量分；`score` 固定 `null`
  - 诊断图：失败帧条或匹配连线（绿=内点，红=未采用）
- `backend/tests/test_stitcher.py` 10 个合成 PCB 重叠切片用例
- 硬件探测：OpenCV 4.13.0，SIFT/Stitcher 可用；本机多个摄像头索引，默认 640×480，index 0 最高 1280×720（疑似 USB 电子显微镜），index 1/3 可到 4K

### 新增/修改文件

| 文件 | 职责 |
|---|---|
| `backend/vision/__init__.py` | 视觉包 |
| `backend/vision/stitcher.py` | 拼接算法、质量诊断、失败原因 |
| `backend/tests/test_stitcher.py` | 合成重叠图成功/失败用例 |
| `README.md`、`docs/ARCHITECTURE.md`、`docs/TODO.md` | 同步真实状态与下一步优先级 |

### 设计原因

1. 拼接引擎不依赖 FastAPI/存储，先用合成图做可重复验证，再接相机与任务 API，避免把算法问题和 HTTP/硬件问题混在一起。
2. 只配准相邻帧并依赖拍摄顺序，计算量线性增长；代价是前端必须引导连续、有重叠的蛇形拍摄路径。
3. 曝光差异在配准后的实际重叠区域计算，避免两帧拍到不同比例的 PCB/背景时被单帧平均亮度误判。
4. 输出画布设像素/边长上限；超限时整体缩放并返回 `downscaled_output` warning，避免内存爆掉。
5. 任何一对相邻帧失败就整体失败，不输出“看起来拼上了”的假结果；失败原因和数值指标进入诊断对象，后续由任务 API 返回给前端。
6. `quality.score` 保持 `null`：目前没有经过真实样本验证的客观评分方法，不编造分数。
7. 合成测试覆盖 `R1-R6` 类丝印、走线、焊盘和随机纹理，确保裁切重叠区有足够 SIFT 特征。

### 实际执行的验证

```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests\test_stitcher.py -q
```

结果：`10 passed, 1 warning in 2.50s`。

```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests -q
```

结果：`48 passed, 1 warning in 3.44s`。warning 仍是 TestClient 对 `httpx` 的弃用提示。

### 未执行/未验证

- 未用真实电子显微镜拍摄的 PCB 多帧验证；阈值（模糊 20、曝光差 40、重叠 15%、内点 30%）目前只经过合成图验证，必须用真实帧复调。
- 未接入相机采集会话、实时预览、拼接任务、标准图切换；这些接口仍不存在。
- 未测试大图（4K×多帧）内存峰值与耗时。
- 未验证自动对焦/自动曝光/自动白平衡能否锁定；不同 UVC 相机支持程度不同。
- 未验证“完整 PCB”自动判定；当前只能给质量警告，最终需人工看拼接预览确认。

### 已知问题与风险

- 顺序相邻帧策略对拍摄顺序敏感；用户跳拍或返回补拍时可能失败。
- PCB 大面积均匀阻焊、重复丝印可能导致 SIFT 匹配歧义；RANSAC 与几何/重叠检查可拦截一部分，但不能保证全部。
- 输出画布含四边形外接矩形，长条形或斜向拍摄时有效覆盖率可能偏低，因此低覆盖只 warning、不直接失败。
- 拼接是 CPU 计算，多帧高分辨率时耗时会明显增加；后续需要任务化，不能阻塞 HTTP 请求。

### 下一步

1. 相机设备枚举、采集会话、实时预览（快照轮询）、多帧保存。
2. 拼接任务持久化与查询，把引擎失败原因映射为契约错误。
3. `standard-image/from-stitch` 与前端拍摄引导。
4. 真实显微镜 + 真实 PCB 校准重叠比例、曝光和清晰度阈值。

## 2026-10-20：第一垂直切片（后端启动 + 套件 CRUD + 标准图）

### 本次完成

- FastAPI 应用工厂与唯一 Web 启动入口
- 每请求 UUID、`X-Request-ID`、日志上下文
- 统一成功响应包裹、分页 meta、统一错误响应
- 套件创建、列表（分页/状态筛选/名称搜索）、详情、修改、删除
- 标准 JPEG/PNG 上传：大小、像素数、真实解码、截断文件校验
- 套件图片列表、按 `file_id` 访问文件
- 本地 JSON + 目录持久化、原子写入、上传失败回滚
- 删除套件时清理图片目录与文件登记
- pytest 测试：38 个用例

### 新增/修改文件

| 文件 | 职责 |
|---|---|
| `backend/main.py` | `create_app()` 工厂、uvicorn 启动 |
| `backend/config/settings.py` | 路径、端口、上传限制、CORS 正则 |
| `backend/core/errors.py` | `AppError`、`StorageError`、稳定错误码 |
| `backend/core/logging.py` | 控制台 + 滚动文件日志，注入 request_id |
| `backend/utils/images.py` | Pillow 校验、格式判定、原文件名清洗 |
| `backend/utils/time.py` | 带时区 ISO 8601 |
| `backend/schemas/common.py` | 通用响应/错误模型 |
| `backend/schemas/kit.py` | 套件请求/响应模型 |
| `backend/schemas/image.py` | 图片资产与上传响应模型 |
| `backend/storage/json_store.py` | 进程内锁 + 原子 JSON 写 |
| `backend/storage/kit_store.py` | 套件目录与 JSON 唯一入口 |
| `backend/storage/file_registry.py` | `file_id → 相对路径` 登记 |
| `backend/services/kit_service.py` | 套件流程、视图、发布前检查 |
| `backend/services/image_service.py` | 图片校验、落盘、回滚、文件解析 |
| `backend/services/container.py` | 服务集合 |
| `backend/api/deps.py` | 依赖注入 |
| `backend/api/middleware.py` | CORS、request_id |
| `backend/api/errors.py` | 异常处理器 |
| `backend/api/v1/*.py` | health、kits、images、files 路由 |
| `backend/tests/*` | 测试与临时目录夹具 |
| `backend/requirements.txt` | 补齐 Web/测试依赖，标注旧 PyQt 依赖 |
| `.gitignore` | 移除误伤 CSV 测试数据的 `*.csv` |
| `README.md`、`docs/ARCHITECTURE.md`、`docs/API_CONTRACT.md`、`docs/TODO.md` | 记录真实实现状态与口径 |

旧 PyQt 代码未修改、未删除、未被新 API 导入。

### 设计原因

1. `create_app(settings)` 工厂让测试注入临时数据目录，避免污染真实 `data/`。
2. API → Service → Storage 单向依赖；Service 不导入 FastAPI，图像校验放在 `utils`，路由只处理 HTTP。
3. 文件只通过 `file_id` 访问，写入名为后端生成的 UUID，防止用户文件名变成任意路径。
4. JSON 原子替换 + 进程内锁；读取损坏文件抛错而不是静默清空，避免伪装成功。
5. 标准图上传使用 Pillow 实际解码结果判定格式，不信任扩展名/声明 Content-Type；完整 `load()` 一次以发现截断文件。
6. `auto_annotate` 当前没有检测器：返回 `annotation_job=null` 和 `auto_annotation_unavailable`，不创建假任务、不生成假框。
7. 重新上传标准图时保留旧图与旧标注，只切换 `standard_image` 并把状态改为 `annotating`，避免静默丢数据。
8. Swagger UI 依赖 CDN，与离线要求冲突，因此禁用；保留 `/openapi.json`。

### 实际执行的验证

1. 测试命令：

```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests -q
```

结果：`38 passed, 1 warning in 1.00s`。唯一 warning 为 FastAPI/Starlette TestClient 对 `httpx` 的弃用提示，不影响用例结果。其中包含未预期异常用例：响应为 `500 internal_error`，不泄露堆栈和本机路径。

2. 真实进程启动：

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8766 --log-level warning
```

请求 `GET /api/v1/health` 返回：

```json
{"data":{"status":"ok","app_version":"0.1.0"},"request_id":"c506feef-b776-479c-8072-d422065369fc"}
```

3. OpenAPI 路径检查由测试覆盖：当前仅包含 6 条已实现路径，不包含未实现接口。

### 未执行/未验证

- 未做前端实际联调（仓库无前端工程）。
- 未实现/未测试 BOM、标注、发布接口、jobs、capabilities、相机、拼接、评估、报告。
- 未安装 PyTorch，未验证 CUDA、显存或模型推理。
- 未做并发、压力、断网重启等系统级测试。
- 未验证真实 USB 摄像头/电子显微镜。

### 已知问题与风险

- JSON 锁是进程内锁，当前只适用于单进程 uvicorn；多 worker 会失效。本项目默认单机单进程。
- 列表接口会为每个套件读取 `annotations.json`，套件数量很大时需要索引或缓存。
- Windows 控制台可能因代码页显示中文日志乱码；文件日志为 UTF-8。
- 测试环境会出现 TestClient 对 `httpx` 的弃用 warning；如后续升级 Starlette/FastAPI 需复核。
- `publish_check` 已计算但发布接口尚未实现，前端暂不能据此发布。
- 标准图重传后的旧标注保留，`GET annotations` 的 `image_id` 过滤尚未实现。

### 下一步

1. `system/capabilities` 与 `jobs` 基础（持久化、重启恢复）。
2. BOM 上传/解析（逐位号展开）与读取。
3. 标注 CRUD、`image_id` 过滤、发布接口。
4. 再进入 P1 相机/拼接。
