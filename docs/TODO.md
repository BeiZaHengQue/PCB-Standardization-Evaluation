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
- [x] pytest：37 个用例通过
- [x] 真实 uvicorn 进程 health 验证
- [x] README / 架构 / API 口径 / 开发记录

## P0 剩余（建议顺序）

- [ ] `GET /api/v1/system/capabilities`：真实探测 Python、torch、CUDA、摄像头、各检查模块状态，不硬编码
- [ ] `GET /api/v1/jobs/{job_id}` 与任务持久化：重启后把遗留 `queued/running` 置失败，错误码 `job_interrupted`（需前端确认）
- [ ] BOM 上传/解析/读取：
  - [ ] CSV，编码 `utf-8-sig`/`gb18030` 回退，逗号/制表符分隔
  - [ ] 列识别失败返回 `422 bom_columns_unrecognized`
  - [ ] 位号范围逐条展开（`R1-R6` → 6 条，`quantity=1`，原行保留在 `raw_fields`）
  - [ ] “数量”列与展开数冲突时只告警
  - [ ] `PATCH /bom/items/{item_id}`
- [ ] 标注 CRUD：
  - [ ] `POST/GET/PATCH/DELETE /kits/{kit_id}/annotations`
  - [ ] 归一化坐标校验、边界检查
  - [ ] `GET annotations` 增加可选 `image_id` 过滤（需前端同步）
  - [ ] `POST /annotations/auto`：检测器未就绪时明确失败，不造假框
  - [ ] `POST /annotations/bulk-review`
- [ ] `POST /kits/{kit_id}/publish`：按 `publish_check` 规则阻塞或发布，返回风险
- [ ] 标准图重传后 `ready → annotating` 的前端提示与重新发布流程
- [ ] 删除套件时检查运行中任务（`409 kit_has_running_jobs`）
- [ ] 前端实际联调，确认 CORS、错误码、字段结构

## P1

- [ ] 相机设备枚举与采集会话
- [ ] 多帧保存、拼接任务、进度、质量门槛
- [ ] 每帧删除接口
- [ ] 拼接图设为标准图
- [ ] 检测器适配器、BOM 关联、候选框人工复核
- [ ] 评估任务、配准、逐项结果
- [ ] 报告 JSON/HTML，用户输入转义

## 待实测/决策

- [ ] CUDA 12.6 + PyTorch + RTX 4050 6GB 实际可用性
- [ ] 检测模型选型、权重来源、离线加载
- [ ] OCR 对丝印位号的可靠性
- [ ] BOM 与候选框关联方法及阈值
- [ ] 相机分辨率、视野、重叠比例、拼接质量门槛
- [ ] 是否支持 XLSX（首版仍只做 CSV）
- [ ] 评分规则（验证前只出状态统计，不出总分）
- [ ] 前端构建产物由后端托管还是独立服务

## 已知问题

- TestClient 对 `httpx` 的弃用 warning；当前不影响测试。
- Windows 控制台中文日志可能乱码，文件日志正常。
- JSON 锁仅进程内有效，多 worker 不安全。
- 列表接口逐套件读取标注文件，数据量大时需优化。
- Swagger UI 已禁用（离线要求）。
