from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 出现这些风险告警时，即使任务成功也标记为需要人工复核。
# chain_drift 不在此列：按残差阈值单独判定，见 chain_drift_review_px。
DEFAULT_REVIEW_WARNING_CODES = frozenset(
    {
        "low_coverage",
        "duplicate_capture",
        "board_touches_edge",
        "board_small_in_frame",
        "board_low_contrast",
        "board_irregular_shape",
        # 对齐内点比例刚过通过线、尚未到稳定线：结果可用但必须人工复核。
        "align_marginally_stable",
        # 焊点在跨板比对下与错件分布重叠，结论不可靠，必须人工复核。
        "region_solder_joint_unreliable",
    }
)


# 按类别的相似度合格线与偏移合格线。2026-12-01 按 B 组实测重标：
# 排针 0.35、接口 0.42；高件偏移放宽（拨动开关/芯片/接口 25、电解电容 40）。
# 唯一来源：dataclass 字段与 load_settings 的默认值都引用这里，避免两处漂移
# （曾因 load_settings 单独写死旧四类，生产环境丢掉按类阈值）。
DEFAULT_REGION_CATEGORY_PASS_SCORES: tuple[tuple[str, float], ...] = (
    # 旧四类结构权重产物
    ("SolderJoint", 0.40),
    ("ComponentBody", 0.41),
    ("Lead", 0.52),
    ("MountingHole", 0.50),
    # 2026-11-30 实测：真实 p05 / 模拟错件 p95
    ("发光二极管", 0.68),   # 0.875 / 0.487
    ("贴片发光二极管", 0.68),
    ("场效应管", 0.67),     # 0.903 / 0.439
    ("开关", 0.61),         # 0.835 / 0.378
    ("按钮开关", 0.61),
    ("拨动开关", 0.61),
    ("引脚", 0.61),         # 0.851 / 0.359
    # 2026-12-01 实测 B 组整图：同板重拍真实排针 0.35~0.60，
    # 0.61 会把在位排针全判不合格；先降到 0.35，后续用焊点判据替代。
    ("排针", 0.35),
    ("数码屏幕", 0.34),     # 0.491 / 0.183
    ("数码显示屏", 0.34),
    ("电容", 0.54),         # 0.609 / 0.469
    ("电解电容", 0.54),
    ("瓷片电容", 0.54),
    ("芯片", 0.55),         # 0.700 / 0.392
    ("AMS1117", 0.55),
    ("蜂鸣器", 0.59),       # 0.784 / 0.391
    ("贴片电阻", 0.63),     # 0.877 / 0.378
    ("色环电阻", 0.63),
    # 2026-12-01 实测同板真实接口 0.43~0.54；0.63 会误进错装识别。
    ("接口", 0.42),
)

# 按类别的偏移合格线（像素）；未命中的类别用 region_shift_px。
# 斜拍时有高度的元件会产生投影偏移（2026-12-01 实测 8 张同板图：
# 矮件贴片电阻/LED/瓷片电容 0~1.4px，高件 15~35px），按类别放宽；
# 放宽会漏判高件真实偏移，先保演示，后续用垂直拍摄或视差补偿根治。
# 有方向元件类别表：装反判断只对这些类别生效。写法必须和模型输出类名对齐；
# 贴片/色环电阻、瓷片电容、排针、按钮开关本身没有方向要求，列进来会误报装反。
# 与按类阈值同理，dataclass 与 load_settings 共用这一份，避免默认值漂移。
DEFAULT_SCORING_DIRECTION_CATEGORIES: tuple[str, ...] = (
    "LED灯",
    "发光二极管",
    "贴片发光二极管",
    "二极管",
    "贴片二极管",
    "贴片二级管",
    "电容",
    "电解电容",
    "芯片",
    "AMS1117",
    "三极管",
    "场效应管",
    "蜂鸣器",
    "数码屏幕",
    "数码显示屏",
    "接口",
    "电源接口",
    "电源",
    "光敏电阻",
    "电位器",
    # 拨动开关有方向要求：模拟 180° 后 180°分数 1.0、0° 0.73，
    # 好板重拍翻转分 0.41~0.66（不高于 0°），列入不会误报。
    "拨动开关",
)

# 按类偏移合格线。2026-12-03 复核：好板重拍与缺陷板的 offset 分布大幅重叠，
# 暂保留 12-01 的视差容忍值，等垂直拍摄样本齐了再按数据重标。
DEFAULT_REGION_CATEGORY_SHIFT_PX: tuple[tuple[str, float], ...] = (
    ("拨动开关", 25.0),
    ("按钮开关", 25.0),
    ("芯片", 25.0),
    ("电解电容", 40.0),
    ("数码显示屏", 25.0),
    ("数码屏幕", 25.0),
    ("接口", 25.0),
    ("排针", 30.0),
    ("电源", 25.0),
    ("电源接口", 25.0),
    ("场效应管", 20.0),
    ("蜂鸣器", 20.0),
)

# 分数已过匹配阈值、但中心亮度变化超出该范围时仍转人工。
# 差值为「标准图 L 中位 - 待测图 L 中位」：（下界, 上界），None 表示该侧不限。
# 2026-12-03 D-82DDC067 垂直拍摄实测：
# 漏装 R12 -45、漏装 LED12 +17.5、错装 LED13 +52.4、装反 C1 +12.7；
# 同板正常件：贴片电阻 -34~+23.5、贴片发光二极管 -17~-7、电解电容 -15~-11。
# 这些阈值只用一块板标定，先作为「转人工」证据，不直接判漏装/错装。
DEFAULT_SCORING_LUMA_LIMITS: tuple[
    tuple[str, float | None, float | None], ...
] = (
    ("贴片发光二极管", None, 10.0),
    ("发光二极管", None, 10.0),
    ("贴片电阻", -40.0, 40.0),
    ("色环电阻", -40.0, 40.0),
    ("电解电容", None, 8.0),
)


@dataclass(frozen=True, slots=True)
class Settings:
    """集中管理路径、上传限制和服务参数。

    默认监听所有网卡，手机在同一局域网内可直接访问；只想本机用时把
    ``PCB_HOST`` 设成 ``127.0.0.1``。测试通过构造 Settings 指向临时目录，
    避免污染真实运行数据。
    """

    project_root: Path
    data_dir: Path
    logs_dir: Path
    app_version: str = "0.1.0"
    host: str = "0.0.0.0"
    port: int = 8765
    # 本地运行、本机即数据库，不设人为上传门槛；0 表示不限制。
    # 误传超大文件会整块进内存，日志记录实际字节数便于排查。
    max_upload_bytes: int = 0
    max_image_pixels: int = 0
    # 检测记录回收站保留天数：删除的记录连同任务与产物暂存，超期物理删除。
    trash_retention_days: int = 7
    default_page_size: int = 50
    max_page_size: int = 100
    cors_origin_regex: str = r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$"
    # 设备枚举探测到该索引（含）。本机 DirectShow 顺序：内置 0、相册 1、
    # USB Camera 2、WebcastMate 3、OBS 4；默认 5 能列全，可用
    # PCB_CAMERA_PROBE_MAX_INDEX 调整。
    camera_probe_max_index: int = 5
    # 不指定分辨率时请求 16:9 模式。部分 USB 相机在 640x480（4:3）下会把
    # 16:9 传感器画面非等比压缩，导致采集和拼接结果整体纵向拉长。
    camera_default_width: int = 1280
    camera_default_height: int = 720
    # USB2 带宽下未压缩的 YUY2 无法支撑 720p/1080p 高帧率；
    # 优先请求 MJPG，再由驱动协商目标帧率。
    camera_target_fps: int = 30
    camera_preferred_fourcc: str = "MJPG"
    camera_preview_quality: int = 80
    camera_capture_quality: int = 95
    camera_max_preview_width: int = 1920
    camera_read_failure_limit: int = 10
    # 采集会话空闲多久自动关闭（秒）；0 表示不回收。页面崩溃或刷新未发
    # 关闭请求时，过期会话会一直占着摄像头；下一次打开/列设备前惰性回收。
    camera_session_idle_timeout: int = 120
    # 后台任务线程数：0 表示按硬件自适应（物理核折半、封顶 4）；
    # 显式 >0 时以配置为准。检测任务不用 GPU，并发实测 4 线程 2.38x。
    job_worker_count: int = 0
    # 单个拼接/处理/检测任务的采集帧上限。显微镜放大后拍摄一块大板可能
    # 需要数百帧；上限只防止误传超大列表，不是拼接能力评估。
    max_capture_frames: int = 500
    # 标准板提取图与 SIFT 特征的内存缓存条目数；按套件+标准图 ID 分键。
    reference_cache_size: int = 8
    # 触发 quality.review_required 的告警码，可用 PCB_REVIEW_WARNING_CODES 覆盖。
    review_warning_codes: frozenset[str] = DEFAULT_REVIEW_WARNING_CODES
    # 对齐内点比例的稳定线：低于该值即使通过也要人工复核。实测同板重拍
    # 0.79~0.90、同型号不同板 0.27~0.30，默认取中间偏保守的 0.55。
    align_review_inlier_ratio: float = 0.55
    # chain_drift 单独按最大闭环残差判定：告警码不分强弱，而真实会话中
    # 16px 级残差已出现肉眼可见错位，7.9px 及以下未见错位。0 表示不按残差复核。
    chain_drift_review_px: float = 10.0
    # 检测引擎：
    # - ``pcb_yolo``（默认）：models/pcb_yolo 的两级流水线（检测 + 分类 + 几何规则），
    #   使用模型同事交付的 A/B 两组权重，见 backend/vision/pcb_pipeline_detector.py；
    # - ``yolo``：旧的整图单模型分支，仅保留代码兼容，已无专属权重，
    #   显式启用时退回扫描 models/ 下的 .pt。
    # 用 PCB_DETECTOR_ENGINE 切换，默认值保持不变，随时可回退。
    detector_engine: str = "pcb_yolo"
    # pcb_yolo 引擎的推理配置；None 表示 models/pcb_yolo/configs/pcb_b.yaml。
    detector_pipeline_config: Path | None = None
    # A 路由（电脑摄像头 / 小板）推理配置；None 表示 models/pcb_yolo/configs/pcb_x.yaml。
    detector_pipeline_config_a: Path | None = None
    # 自动标注按图片来源路由：外接摄像头拍照 → A 组，其他来源 → B 组。
    # 关掉后用 PCB_DETECTOR_PIPELINE_CONFIG 的单一模型，行为与旧版一致。
    detector_route_by_origin: bool = True
    # 检测权重文件或目录；None 表示优先用 models/checkpoint 下的默认权重，
    # 缺失时扫描 project_root/models。用 PCB_DETECTOR_WEIGHTS 可显式指定。
    detector_weights: Path | None = None
    # 旧 yolo 引擎分支的默认权重；A/B 两组上线后旧 14 类权重已删除，
    # 这里仅指向现存权重作为兼容兜底，正常流程不会走到。
    detector_default_weights: str = "PcbB-Yolo26n-960-163-Best.pt"
    # 推理输入边长与置信度阈值。矫正图分辨率高（实测 2707x1103），
    # imgsz 过小会把小元件压缩到几乎没有像素，导致漏检。
    # conf 取 0.15：自动标注是「给候选框、人工删」，漏检比误检代价高。
    # 实测矫正图 0.25→0.15 的出框数：红板 6→15、绿板 94→120、蓝板 26→45，
    # 新增框目视多数落在真实元件上；再降到 0.10 开始出现重复框和偏移。
    detector_imgsz: int = 1920
    detector_conf: float = 0.15
    # 元件评估（模板逐框比对）：逐框状态与分数，再按 backend/vision/scoring.py
    # 折算四维分数与总分。分数是归一化互相关（TM_CCOEFF_NORMED 最高分），
    # 对亮度/对比度差异不敏感。
    # 阈值 0.63 来自 2026-10-30 的阈值分布实测（1946 个样本、7 个套件）：
    # 同板真实框 p05=0.870、最低 0.791，同板错件位置 p95=0.395、最高 0.533，
    # 取 0.63 时同板真实误判 0/80、错件漏检 0/230（0.45 时漏检 3/230）。
    # 跨板真实 p05=0.285 与错件 p95=0.440 完全重叠，任何阈值都分不开——
    # 跨板本来就不该纳入比对，靠对齐内点比例告警要求人工复核。
    region_eval_enabled: bool = True
    region_pass_score: float = 0.63
    # 按 component_name 覆盖 pass_score，未命中的类别用 region_pass_score。
    # 2026-11-30 按 tools/eval_threshold_distribution.py 重新标定：套件
    # 7441a8d4（编译码显示电路）48 个确认标注 × 60 张同板重拍、9873 个样本，
    # 每类取「真实 p05 与模拟错件 p95 的中点」。旧的四个英文类名是按四类结构
    # 权重标的，14 类/22 类模型都不再输出，保留只为兼容历史数据。
    # 新旧写法同时列上（贴片发光二极管=发光二极管、数码显示屏=数码屏幕等）。
    region_category_pass_scores: tuple[tuple[str, float], ...] = (
        DEFAULT_REGION_CATEGORY_PASS_SCORES
    )
    # 跨板拼接与单应残差实测 0~14.32px（中位 5.1、p90 13.89），小于该量的位移
    # 分不清是形变还是元件偏移，取 15 不报 shifted；同板重拍 3~4px 不受影响。
    region_shift_px: float = 15.0
    # 按类别的偏移合格线（像素）；未命中的类别用 region_shift_px。
    # 斜拍时有高度的元件会产生投影偏移（2026-12-01 实测 8 张同板图：
    # 矮件贴片电阻/LED/瓷片电容 0~1.4px，高件 15~35px），按类别放宽；
    # 放宽会漏判高件真实偏移，先保演示，后续用垂直拍摄或视差补偿根治。
    region_category_shift_px: tuple[tuple[str, float], ...] = (
        DEFAULT_REGION_CATEGORY_SHIFT_PX
    )
    # 板面矫正图目标宽度（像素）；0 保持原图尺度。模板与待测统一后，
    # 拍摄距离不同也不会在评估前被缩放丢细节。
    board_target_width: int = 1774
    region_min_size_px: int = 8
    # 电解电容极性：白条纹极角差超过该值判装反。只对所列类别计算，
    # 圆柱判定失败或条纹不清晰时不出结论（None），不影响原有 flip 判据。
    region_polarity_enabled: bool = True
    region_polarity_min_angle_deg: float = 90.0
    region_polarity_bright_level: int = 228
    # 同时覆盖旧 14 类写法「电容」和两级流水线的细分「电解电容」；
    # 瓷片电容无极性、判据也出不了结论，不列入。
    region_polarity_categories: tuple[str, ...] = ("电容", "电解电容")
    # 装配质量评分（2026-11-18 拍板改为元件扣分制）：
    # 每件满分 100/N，按缺陷严重度扣分，总分 100 − 累计扣分，超过 98 封顶；
    # 四维只展示不参与总分。系数与分档阈值都放在配置里，便于用真实板标定。
    scoring_pass_threshold: float = 60.0
    # 180° 匹配分比 0° 高出该值才判装反，避免对称元件抖动误报。
    # 2026-12-03 好板重拍：拨动开关 0°0.612 / 180°0.664 差 0.052 被误判装反；
    # 模拟真装反差 0.27，取 0.10 可分开。
    scoring_flip_margin: float = 0.10
    # 待测与标准的细节强度比低于该值判漏装；焊点组合证据也用它。
    # 2026-12-03 好板重拍实测：瓷片电容 detail 0.32、焊点 3→2 被误判漏装，
    # 0.35 偏松，收到 0.30；真实漏装（填板色）detail 多在 0.03~0.28。
    scoring_missing_detail_ratio: float = 0.30
    # 纹理极低（<该值）直接判漏装；排针实测最低约 0.11，不会被误伤。
    scoring_missing_detail_hard_ratio: float = 0.10
    # 错装候选与次高分的差门槛；0.05 实测误判明显（接口认成电解电容 0.14、
    # 数码屏认成贴片电阻 0.05~0.08），提高到 0.10 再判错装。
    scoring_wrong_gap: float = 0.20
    # 分数过阈值但中心亮度差异常（漏装/错装/装反的旁证）时转人工。
    scoring_luma_limits: tuple[
        tuple[str, float | None, float | None], ...
    ] = DEFAULT_SCORING_LUMA_LIMITS
    # 偏移分档：超过 slight 扣 0.3，超过 obvious 扣 0.5；四维位置合格线仍是
    # region_shift_px。两档阈值尚未用真实板标定。
    scoring_shift_slight_px: float = 8.0
    scoring_shift_obvious_px: float = 15.0
    # 严重度系数：漏装 / 错装 / 装反 / 偏移明显 / 偏移轻微。
    scoring_severity_missing: float = 1.0
    scoring_severity_wrong: float = 1.0
    scoring_severity_reversed: float = 0.8
    scoring_severity_shifted_obvious: float = 0.5
    scoring_severity_shifted_slight: float = 0.3
    # 总分上限（领导要求的 98 分封顶，独立于公式）。
    scoring_score_ceiling: float = 98.0
    # 有方向元件类别表：装反判断只对它们生效；见模块常量说明。
    scoring_direction_categories: tuple[str, ...] = (
        DEFAULT_SCORING_DIRECTION_CATEGORIES
    )
    # 可选静态前端目录；显式设置时挂到根路径，和 API 同源。正式前端由
    # 前端同事的 Vue 工程负责，需要托管其构建产物时用 PCB_FRONTEND_DIR 指定。
    frontend_dir: Path | None = None
    # 手机扫码页前端地址模板；配置后 /c/{token} 302 过去，未配置则按请求
    # Host 拼 http://<host>:5173/#/c/{token}（后端不再有兜底页）。
    mobile_page_url: str | None = None

    @property
    def kits_dir(self) -> Path:
        return self.data_dir / "kits"

    @property
    def file_registry_path(self) -> Path:
        return self.data_dir / "file_registry.json"

    @property
    def capture_sessions_path(self) -> Path:
        """扫码直传会话：token 绑定 kit_id + role，过期即失效。"""

        return self.data_dir / "capture_sessions.json"

    @property
    def camera_sessions_dir(self) -> Path:
        return self.data_dir / "camera" / "sessions"

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def trash_dir(self) -> Path:
        """检测记录回收站：按套件分组，到期清理或按需还原。"""

        return self.data_dir / "trash"

    @property
    def detector_weight_candidates(self) -> tuple[Path, ...]:
        """按顺序扫描的权重位置。

        显式配置 `PCB_DETECTOR_WEIGHTS` 时只查该处；否则先查
        ``models/checkpoint/`` 下的 ``detector_default_weights``，缺失或未拉
        LFS 时回退到扫描整个 ``models/``。权重统一放在 ``models/checkpoint/``，
        由 Git LFS 跟踪，放置规范见 ``models/README.md``。
        """

        if self.detector_weights is not None:
            return (self.detector_weights,)
        models_dir = self.project_root / "models"
        return (models_dir / "checkpoint" / self.detector_default_weights, models_dir)

    @property
    def detector_pipeline_config_path(self) -> Path:
        """pcb_yolo 引擎的推理配置；未显式配置时用模型目录的默认配置。"""

        if self.detector_pipeline_config is not None:
            return self.detector_pipeline_config
        # B 组是当前默认：混合来源现场图、小元件多，整图 + imgsz 960。
        return (
            self.project_root
            / "models"
            / "pcb_yolo"
            / "configs"
            / "pcb_b.yaml"
        )

    @property
    def detector_pipeline_config_path_a(self) -> Path:
        """A 组（外接摄像头）推理配置；未显式配置时用模型目录的默认配置。"""

        if self.detector_pipeline_config_a is not None:
            return self.detector_pipeline_config_a
        # A 路由（电脑摄像头 / 小板）默认用 X 组；PcbA 是上一代摄像头权重，
        # 保留在 checkpoint 里但不再默认加载。
        return (
            self.project_root
            / "models"
            / "pcb_yolo"
            / "configs"
            / "pcb_x.yaml"
        )

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.kits_dir.mkdir(parents=True, exist_ok=True)
        self.camera_sessions_dir.mkdir(parents=True, exist_ok=True)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)


def load_settings(
    data_dir: Path | None = None,
    logs_dir: Path | None = None,
) -> Settings:
    """从环境变量和默认根目录构建配置。

    可用环境变量：
    - PCB_DATA_DIR：运行数据目录
    - PCB_LOGS_DIR：日志目录
    - PCB_HOST / PCB_PORT：监听地址与端口（默认 0.0.0.0:8765，手机可直连）
    - PCB_MAX_UPLOAD_BYTES / PCB_MAX_IMAGE_PIXELS：上传大小与像素上限，
      默认 0 表示不限制
    - PCB_TRASH_RETENTION_DAYS：检测记录回收站保留天数（默认 7）
    - PCB_CAMERA_WIDTH / PCB_CAMERA_HEIGHT：未指定分辨率时的请求值
    - PCB_CAMERA_FPS：请求的采集帧率
    - PCB_CAMERA_FOURCC：请求的像素格式（默认 MJPG；设为空字符串则不请求）
    - PCB_REFERENCE_CACHE_SIZE：标准图结果的内存缓存条目数
    - PCB_MAX_CAPTURE_FRAMES：单个任务的采集帧上限（默认 500）
    - PCB_REVIEW_WARNING_CODES：触发人工复核的告警码，逗号分隔；设为空字符串表示
      只有质量未通过时才需要复核
    - PCB_CHAIN_DRIFT_REVIEW_PX：闭环残差超过该像素值即需要复核（默认 10，0 关闭）
    - PCB_ALIGN_REVIEW_INLIER_RATIO：对齐内点比例低于该值时即使通过也要人工复核
      （默认 0.55）
    - PCB_DETECTOR_WEIGHTS：检测权重文件或目录；未设置时扫描 project_root/models
    - PCB_DETECTOR_PIPELINE_CONFIG / PCB_DETECTOR_PIPELINE_CONFIG_A：
      pcb_yolo 引擎的 B 组与 A 路由（默认 X 组）推理配置
    - PCB_DETECTOR_ROUTE_BY_ORIGIN：自动标注是否按图片来源路由 A/B
      （默认 true；设为 false 或 0 时所有来源都用 B 组）
    - PCB_DETECTOR_IMGSZ：检测推理输入边长（默认 1920）
    - PCB_DETECTOR_CONF：检测置信度阈值（默认 0.15）
    - PCB_REGION_EVAL_ENABLED：是否启用模板逐框元件评估（默认 true）
    - PCB_REGION_PASS_SCORE：归一化互相关通过门槛（默认 0.63，2026-10-30 实测标定）
    - PCB_REGION_CATEGORY_PASS_SCORES：按类别覆盖门槛，格式
      ``SolderJoint=0.40,ComponentBody=0.41``；空字符串表示不覆盖
    - PCB_REGION_SHIFT_PX：允许位移像素（默认 15；跨板形变实测 0~14.32px）
    - PCB_REGION_MIN_SIZE_PX：可评估框的最小边长（默认 8）
    - PCB_REGION_OUTSIDE_DARK_RATIO：参考框近黑像素占比达到该值判板外（默认 0.3）
    - PCB_SCORING_PASS_THRESHOLD：装配质量评分合格线（默认 60）
    - PCB_SCORING_FLIP_MARGIN：180° 分数高出多少判装反（默认 0.10）
    - PCB_SCORING_MISSING_DETAIL_RATIO：细节强度比低于该值判漏装（默认 0.30，
      真实漏装样本仍待补）
    - PCB_SCORING_DIRECTION_CATEGORIES：有方向元件类别，逗号分隔；设为空字符串
      表示全部按无方向处理
    - PCB_FRONTEND_DIR：可选的静态前端目录（如前端构建产物 ``frontend/dist``）；
      未设置或目录不存在时不挂载
    - PCB_MOBILE_PAGE_URL：手机扫码页前端地址模板，必须含 ``{token}``；
      配置后 ``/c/{token}`` 302 到该地址，未配置则按请求 Host 拼
      ``http://<host>:5173/#/c/{token}``（后端不再有兜底页）
    """

    resolved_data_dir = data_dir or Path(
        os.environ.get("PCB_DATA_DIR", PROJECT_ROOT / "data")
    )
    resolved_logs_dir = logs_dir or Path(
        os.environ.get("PCB_LOGS_DIR", PROJECT_ROOT / "logs")
    )
    return Settings(
        project_root=PROJECT_ROOT,
        data_dir=Path(resolved_data_dir).resolve(),
        logs_dir=Path(resolved_logs_dir).resolve(),
        host=os.environ.get("PCB_HOST", "0.0.0.0").strip() or "0.0.0.0",
        port=_env_int("PCB_PORT", 8765),
        max_upload_bytes=_env_int("PCB_MAX_UPLOAD_BYTES", 0),
        max_image_pixels=_env_int("PCB_MAX_IMAGE_PIXELS", 0),
        trash_retention_days=_env_int("PCB_TRASH_RETENTION_DAYS", 7),
        camera_default_width=_env_int("PCB_CAMERA_WIDTH", 1280),
        camera_default_height=_env_int("PCB_CAMERA_HEIGHT", 720),
        camera_probe_max_index=_env_int("PCB_CAMERA_PROBE_MAX_INDEX", 5),
        camera_target_fps=_env_int("PCB_CAMERA_FPS", 30),
        camera_preferred_fourcc=os.environ.get("PCB_CAMERA_FOURCC", "MJPG"),
        camera_session_idle_timeout=_env_int(
            "PCB_CAMERA_SESSION_IDLE_TIMEOUT", 120
        ),
        reference_cache_size=_env_int("PCB_REFERENCE_CACHE_SIZE", 8),
        max_capture_frames=_env_int("PCB_MAX_CAPTURE_FRAMES", 500),
        # 0 = 按物理核自适应（上限 4）；显式 >0 覆盖。
        job_worker_count=_env_int("PCB_JOB_WORKER_COUNT", 0),
        review_warning_codes=_env_codes("PCB_REVIEW_WARNING_CODES"),
        chain_drift_review_px=_env_float("PCB_CHAIN_DRIFT_REVIEW_PX", 10.0),
        align_review_inlier_ratio=_env_float("PCB_ALIGN_REVIEW_INLIER_RATIO", 0.55),
        detector_engine=(
            os.environ.get("PCB_DETECTOR_ENGINE", "pcb_yolo").strip().lower()
            or "pcb_yolo"
        ),
        detector_pipeline_config=_env_optional_path(
            "PCB_DETECTOR_PIPELINE_CONFIG"
        ),
        detector_pipeline_config_a=_env_optional_path(
            "PCB_DETECTOR_PIPELINE_CONFIG_A"
        ),
        detector_route_by_origin=_env_bool(
            "PCB_DETECTOR_ROUTE_BY_ORIGIN", True
        ),
        detector_weights=_env_optional_path("PCB_DETECTOR_WEIGHTS"),
        detector_imgsz=_env_int("PCB_DETECTOR_IMGSZ", 1920),
        detector_conf=_env_float("PCB_DETECTOR_CONF", 0.15),
        region_eval_enabled=_env_bool("PCB_REGION_EVAL_ENABLED", True),
        region_pass_score=_env_float("PCB_REGION_PASS_SCORE", 0.63),
        region_category_pass_scores=_env_category_scores(
            "PCB_REGION_CATEGORY_PASS_SCORES",
            DEFAULT_REGION_CATEGORY_PASS_SCORES,
        ),
        region_shift_px=_env_float("PCB_REGION_SHIFT_PX", 15.0),
        region_category_shift_px=_env_category_scores(
            "PCB_REGION_CATEGORY_SHIFT_PX",
            DEFAULT_REGION_CATEGORY_SHIFT_PX,
        ),
        board_target_width=_env_int("PCB_BOARD_TARGET_WIDTH", 1774),
        region_min_size_px=_env_int("PCB_REGION_MIN_SIZE_PX", 8),
        region_polarity_enabled=_env_bool("PCB_REGION_POLARITY_ENABLED", True),
        region_polarity_min_angle_deg=_env_float(
            "PCB_REGION_POLARITY_MIN_ANGLE_DEG", 90.0
        ),
        region_polarity_bright_level=_env_int(
            "PCB_REGION_POLARITY_BRIGHT_LEVEL", 228
        ),
        region_polarity_categories=_env_categories(
            "PCB_REGION_POLARITY_CATEGORIES", ("电容", "电解电容")
        ),
        scoring_pass_threshold=_env_float(
            "PCB_SCORING_PASS_THRESHOLD", 60.0
        ),
        scoring_flip_margin=_env_float("PCB_SCORING_FLIP_MARGIN", 0.10),
        scoring_missing_detail_ratio=_env_float(
            "PCB_SCORING_MISSING_DETAIL_RATIO", 0.30
        ),
        scoring_missing_detail_hard_ratio=_env_float(
            "PCB_SCORING_MISSING_DETAIL_HARD_RATIO", 0.10
        ),
        scoring_wrong_gap=_env_float("PCB_SCORING_WRONG_GAP", 0.20),
        scoring_luma_limits=DEFAULT_SCORING_LUMA_LIMITS,
        scoring_shift_slight_px=_env_float(
            "PCB_SCORING_SHIFT_SLIGHT_PX", 8.0
        ),
        scoring_shift_obvious_px=_env_float(
            "PCB_SCORING_SHIFT_OBVIOUS_PX", 15.0
        ),
        scoring_severity_missing=_env_float(
            "PCB_SCORING_SEVERITY_MISSING", 1.0
        ),
        scoring_severity_wrong=_env_float(
            "PCB_SCORING_SEVERITY_WRONG", 1.0
        ),
        scoring_severity_reversed=_env_float(
            "PCB_SCORING_SEVERITY_REVERSED", 0.8
        ),
        scoring_severity_shifted_obvious=_env_float(
            "PCB_SCORING_SEVERITY_SHIFTED_OBVIOUS", 0.5
        ),
        scoring_severity_shifted_slight=_env_float(
            "PCB_SCORING_SEVERITY_SHIFTED_SLIGHT", 0.3
        ),
        scoring_score_ceiling=_env_float("PCB_SCORING_SCORE_CEILING", 98.0),
        scoring_direction_categories=_env_categories(
            "PCB_SCORING_DIRECTION_CATEGORIES",
            DEFAULT_SCORING_DIRECTION_CATEGORIES,
        ),
        frontend_dir=_env_optional_path("PCB_FRONTEND_DIR"),
        mobile_page_url=_env_optional_str("PCB_MOBILE_PAGE_URL"),
    )


def _env_optional_path(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    return Path(value).expanduser().resolve()


def _env_optional_str(name: str) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or None


def _env_codes(name: str) -> frozenset[str]:
    value = os.environ.get(name)
    if value is None:
        return DEFAULT_REVIEW_WARNING_CODES
    return frozenset(part.strip() for part in value.split(",") if part.strip())


def _env_float(name: str, default: float) -> float:
    value = os.environ.get(name)
    if not value:
        return default
    try:
        parsed = float(value)
    except ValueError:
        return default
    return parsed if parsed >= 0 else default


def _env_category_scores(
    name: str, default: tuple[tuple[str, float], ...]
) -> tuple[tuple[str, float], ...]:
    """解析 ``类别=分数,类别=分数``；未设置用默认，设为空字符串则清空覆盖。"""

    value = os.environ.get(name)
    if value is None:
        return default
    scores: list[tuple[str, float]] = []
    for part in value.split(","):
        category, _, raw_score = part.partition("=")
        category = category.strip()
        try:
            score = float(raw_score)
        except ValueError:
            continue
        if category and 0.0 < score <= 1.0:
            scores.append((category, score))
    return tuple(scores)


def _env_categories(
    name: str, default: tuple[str, ...]
) -> tuple[str, ...]:
    """解析逗号分隔的类别名；未设置用默认，设为空字符串则清空。"""

    value = os.environ.get(name)
    if value is None:
        return default
    return tuple(part.strip() for part in value.split(",") if part.strip())


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if not value:
        return default
    try:
        parsed = int(value)
    except ValueError:
        return default
    return parsed if parsed > 0 else default
