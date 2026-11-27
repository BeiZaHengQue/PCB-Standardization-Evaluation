# 方案 B：Windows + Docker 临时使用（30 分钟）

> 适用：Windows 10/11 x64、只想用一阵子、自己接 API。
> 目标：本机起 WebUI + HTTP API，数据都在 `D:\mpt`，用完一条命令拆掉。

---

## 0. 前提检查

```powershell
wsl --status          # 需要 WSL2
docker version        # 需要 Docker Desktop（含 compose v2）
docker compose version
```

没有 Docker Desktop：先装 <https://www.docker.com/products/docker-desktop/>，安装时勾选 **Use WSL 2 based engine**，重启。

机器要求：内存 ≥ 8GB、磁盘 ≥ 20GB、BIOS 开启虚拟化。

---

## 1. 准备目录（路径要短、全英文）

> 下面统一用 `D:\mpt` 举例。**C 盘够大也可以放 `C:\mpt`，整套命令只换盘符即可**：
> compose 里挂载的是 `./config.toml`、`./storage` 相对路径，搬目录不用改文件。
> 注意目标盘必须是 NTFS 本地盘（不能是 exFAT/FAT32、网络盘或压缩盘）。
>
> 另外，**Docker Desktop 自己的镜像和 WSL2 虚拟磁盘默认在 C 盘**（约 2–5GB）。
> 如果 C 盘只剩十几 GB，可在 Docker Desktop → Settings → Resources → Advanced
> 把 Disk image location 改到 D 盘（会迁移，临时用也可不改，跑完 `docker system prune` 回收）。

```powershell
mkdir D:\mpt
# 把本仓库的 mpt-deploy 内容拷进去（或手动复制 4 个文件）
Copy-Item -Recurse "C:\Users\Lenovo\Documents\deepseek-harness\default-workspace\mpt-deploy\*" D:\mpt\
cd D:\mpt

# 环境变量（端口/时区）
Copy-Item .env.example .env

# 必须先有 config.toml，否则 Docker 会把它建成目录
curl.exe -fsSL https://raw.githubusercontent.com/harry0703/MoneyPrinterTurbo/main/config.example.toml -o config.toml
```

目录应长这样：

```
D:\mpt\
  ├─ docker-compose.yml
  ├─ .env
  ├─ config.toml
  ├─ storage\
  └─ scripts\cleanup.sh
```

---

## 2. 启动

```powershell
cd D:\mpt
docker compose up -d
docker compose ps
```

首次会拉镜像（约 1–2GB，视网络 5–20 分钟）。两个容器都 `healthy` 即成功：

- WebUI：<http://127.0.0.1:8501>
- API 文档：<http://127.0.0.1:8080/docs>

> 拉不动镜像：Docker Desktop → Settings → Resources → Proxies 配代理，或换网络重试。
> 端口冲突：改 `.env` 里的 `WEBUI_PORT` / `API_PORT`，再 `docker compose up -d`。

---

## 3. 接 API（两种方式，二选一）

### 方式 A：WebUI 里填（推荐，最快）

打开 <http://127.0.0.1:8501> → 基础设置：

- LLM Provider 选 `deepseek`（或你的供应商），填 API Key；
- 填 Pexels API Key（<https://www.pexels.com/api/>，免费）；
- 保存。

WebUI 会把配置写进 `D:\mpt\config.toml`。

### 方式 B：直接改 `config.toml`

```toml
[app]
llm_provider = "deepseek"
deepseek_api_key = "sk-你的key"
deepseek_model_name = ""          # 留空用默认模型

pexels_api_keys = ["你的pexels key"]

# 本机临时用可以留空；要让别的机器调 API 再设
api_key = ""
```

改完重启两个容器：

```powershell
docker compose restart api webui
```

> 常用可选：`video_source`（`pexels`/`local`）、`subtitle_provider`（`edge`/`whisper`）、
> `max_concurrent_tasks`（4C8G 建议 2）、`material_concurrency`（2）。

---

## 4. 用 API 生成第一条

```powershell
$body = @{
  video_subject   = "人工智能如何改变普通人的生活"
  video_aspect    = "9:16"
  video_source    = "pexels"
  paragraph_number = 2
  voice_name      = "zh-CN-XiaoxiaoNeural-Female"
  subtitle_enabled = $true
  bgm_type        = "random"
  video_count     = 1
} | ConvertTo-Json

$resp = Invoke-RestMethod -Method Post `
  -Uri "http://127.0.0.1:8080/api/v1/videos" `
  -ContentType "application/json" `
  -Body $body

$resp | ConvertTo-Json -Depth 5
$taskId = $resp.data.task_id
$taskId
```

拿到 `task_id` 后，成片在：

```
D:\mpt\storage\tasks\<task_id>\final-1.mp4
```

查询任务（以 `/docs` 为准）：

```powershell
Invoke-RestMethod "http://127.0.0.1:8080/api/v1/tasks/$taskId"
```

> 如果设了 `api_key`，每个请求加头：`-Headers @{ "x-api-key" = "你的key" }`。

---

## 5. 日常命令

```powershell
docker compose ps                     # 状态
docker compose logs -f --tail=100 api # API 日志
docker compose restart api            # 改完配置重启
docker compose stop                   # 暂停，数据保留
docker compose up -d                  # 继续
```

---

## 6. 用完清理（临时使用的关键）

```powershell
cd D:\mpt
docker compose down

# 确认不再需要成片后再删（会删掉所有任务和素材）
Remove-Item -Recurse -Force D:\mpt\storage

# 可选：删镜像，省约 2GB
docker image rm ghcr.io/harry0703/moneyprinterturbo:latest
```

想彻底清干净：删掉 `D:\mpt` 整个目录即可。配置里有 Key，删前确认不需要留档。

---

## 7. 临时使用的注意事项

| 事项 | 说明 |
|---|---|
| 不要开公网 | 默认只绑 `127.0.0.1`，临时用别改；要远程用 Tailscale |
| 关机/睡眠会中断 | 渲染中休眠 = 任务失败，跑长任务时把电源计划设为“高性能/不睡眠” |
| 磁盘 | 单条 100–300MB；跑几十条后清理 `storage\tasks` |
| 防火墙 | 首次启动 Windows 可能弹窗，允许 Docker 的专用网络即可 |
| 浏览器 | WebUI 用 Chrome/Edge；空白页先强刷 |
| 不要同时跑太多 | 4C8G 建议并发 2，风扇会明显加速 |

---

## 8. 快速排错

| 现象 | 处理 |
|---|---|
| `config.toml is a directory` | `Remove-Item D:\mpt\config.toml -Recurse`，重新 `curl` 下载文件 |
| 容器一直 `starting` | `docker compose logs api` 看报错；多数是 config.toml 格式错 |
| WebUI 打不开 | `docker compose ps` 看 8501 是否映射；换端口 |
| API 404 | 端口用错，API 在 8080，WebUI 在 8501 |
| Pexels 401/429 | Key 错/超额；降 `material_concurrency` |
| Edge TTS 超时 | 网络问题，重试或改用 Azure TTS |
| 拉镜像超时 | 配 Docker 代理；或换时间段重试 |

---

> 更完整的生产部署（云服务器、Tailscale/Caddy、备份升级、容量规划）见同目录 `README.md`。
