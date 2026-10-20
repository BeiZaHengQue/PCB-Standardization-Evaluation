# PCB 教学智能评估系统

面向校园电子教学的 PCB 装配检查工具，单机、离线、网页应用。前端由其他开发者负责；本仓库当前以后端为主。

> 本文件描述**真实已实现状态**。计划中的能力会明确标注为未实现，不会把接口占位当作功能完成。

## 当前状态（2026-10-20）

已实现的第一个垂直切片：

- FastAPI 单一启动入口
- 统一 `request_id`、成功响应包裹和错误响应
- 套件创建、列表、详情、修改、删除
- 标准 PCB 图片上传（JPEG/PNG，真实解码校验、大小/像素限制）
- 套件图片列表、已登记文件访问
- 本地 JSON + 目录持久化，重启后数据仍在
- 离线图像拼接引擎（SIFT/FLANN/RANSAC、顺序单应链、羽化融合、质量门槛、失败诊断）
- pytest 自动化测试（48 个用例）

**未实现**：系统能力探测、异步任务、BOM 解析、标注 CRUD、发布接口、自动标注、相机采集接口、拼接任务 API、评估、报告。拼接引擎目前是纯算法模块，尚未暴露 HTTP 接口；接口契约中的其余部分见 `docs/TODO.md`。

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
| GET | `/api/v1/kits` |
| POST | `/api/v1/kits` |
| GET | `/api/v1/kits/{kit_id}` |
| PATCH | `/api/v1/kits/{kit_id}` |
| DELETE | `/api/v1/kits/{kit_id}` |
| POST | `/api/v1/kits/{kit_id}/standard-image` |
| GET | `/api/v1/kits/{kit_id}/images` |
| GET | `/api/v1/files/{file_id}` |

响应包裹、字段结构和实现口径见 `docs/API_CONTRACT.md`。

## 图像拼接引擎

`backend/vision/stitcher.py` 是纯函数模块，不依赖 FastAPI 或存储：

- 输入：按拍摄顺序排列的 BGR/灰度图，相邻帧需要有重叠。
- 输出：拼接图、诊断图、每帧清晰度/亮度、每对匹配的内点数/重叠率/重投影误差。
- 失败时返回明确原因：`blur`、`exposure_mismatch`、`feature_insufficient`、`overlap_insufficient`、`geometry_inconsistent`、`homography_failed`、`output_too_large`。
- 质量分 `score` 固定为 `null`：当前没有经过验证的客观评分方法，不编造分数。
- 真实接线到相机/任务接口尚未完成；测试使用合成重叠切片。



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
├── vision/              # 纯图像算法（当前为拼接引擎）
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
```

## 已知限制

- 自动标注未接入：上传标准图时返回 `annotation_job=null` 和 `auto_annotation_unavailable` 警告，不生成假框。
- 拼接引擎尚未接入相机和任务接口；当前只能通过代码/测试调用。
- 没有相机、评估、报告接口。
- 没有 BOM 解析和标注接口。
- 未安装 PyTorch，未验证 CUDA/模型；`capabilities` 接口尚未实现。
- 旧 PyQt 代码保留用于参考，不得被新 API 导入。
