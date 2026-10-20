# 开发记录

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
