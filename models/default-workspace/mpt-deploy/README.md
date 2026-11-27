# MoneyPrinterTurbo 部署方案（2026-11）

> 配套文件：`docker-compose.yml`（生产编排）、`.env.example`、`Caddyfile.example`、`scripts/cleanup.sh`
> 适用版本：main 分支 / v1.3.11 前后；官方镜像 `ghcr.io/harry0703/moneyprinterturbo:latest`
> 结论先行：**个人选桌面版，长期本地选 Windows + Docker，团队/7×24 选 Linux 云服务器 + Docker + Tailscale。**

---

## 0. 先选路线

| 方案 | 适合谁 | 现金成本 | 上手时间 | 优点 | 缺点 |
|---|---|---|---|---|---|
| **A. Windows 桌面版** | 个人试水、非技术用户 | ¥0 | 10 分钟 | 解压即用、自带环境 | 不能长期后台、升级靠换包、无法 API 化 |
| **B. Windows + Docker Desktop** | 个人长期、单机批量 | ¥0（电费） | 30–60 分钟 | 环境隔离、官方镜像、易升级 | 需要 WSL2；C 盘路径性能一般 |
| **C. Linux 云服务器 + Docker** | 团队、对外服务、7×24 | ¥60–300/月 | 1–2 小时 | 稳定、可远程、可 API、可备份 | 需要 Linux 基础；国内拉镜像/素材要处理网络 |
| **D. 源码 + GPU** | 开发者、二次开发 | ¥0–2,000/月 | 2–4 小时 | 可改代码、可上 Whisper/硬件编码 | 依赖冲突、升级麻烦、要自己维护 |
| **E. NAS（群晖/威联通）** | 家里有 NAS、想挂机 | ¥0（硬件已有） | 1 小时 | 低功耗、常开、内网安全 | 性能弱、Docker 版本旧、渲染慢 |
| **F. Colab / Agent** | 只想看效果 | ¥0 | 5 分钟 | 零部署 | 不持久、文件会丢、不能生产 |

**推荐组合：**

- 第一次用 → **A**，先确认能出片、素材能下载。
- 准备长期做 → **B**（Windows 本机）或 **C**（有服务器）。
- 要给团队/客户用、要接自动化 → **C**。
- 要改代码/接 Whisper/上 GPU → **D**。

### 0.1 推荐架构（方案 C）

```
公网 / Tailscale
      │
Caddy（HTTPS + Basic Auth）或 Tailscale Serve
      │
      ├── mpt.example.com ──► 127.0.0.1:8501 ──► mpt-webui ─┐
      └── api.example.com ──► 127.0.0.1:8080 ──► mpt-api   ─┤
                                                            ├── ./config.toml
                                                            ├── ./storage
                                                            └── （可选）mpt-redis
```

- 两个容器用同一个镜像，只是启动命令不同（Streamlit / uvicorn）。
- 端口只绑宿主机 `127.0.0.1`，由 Caddy 或 Tailscale 对外。
- `storage/` 是唯一需要备份/清理的业务数据（配置另备）。

---

## 1. 共同前置

### 1.1 需要准备的东西

| 项目 | 是否必须 | 说明 |
|---|---|---|
| LLM API Key | 必须（除非手写脚本） | 推荐 DeepSeek（便宜）；也可用 Kimi/通义/OpenAI 兼容网关 |
| Pexels API Key | 必须（默认素材源） | <https://www.pexels.com/api/>，免费 |
| TTS | Edge 免费、无需 Key | 要更好音质再上 Azure/ElevenLabs |
| 磁盘 | ≥ 20GB 空闲 | 单条素材+成片约 100–300MB |
| 内存 | ≥ 8GB | Whisper/并发渲染建议 16GB |
| 网络 | 能访问 Pexels/Pixabay | 国内服务器通常需要代理，见第 8 节 |

### 1.2 三个必须先知道的坑

1. **Docker 部署前必须先有 `config.toml` 文件**，否则 Compose 会把该路径创建成目录，容器起不来。
2. **默认 `listen_host = "0.0.0.0"` 且 `api_key` 为空**，裸奔到公网等于把生成接口和文件目录送人。
3. **官方 compose 只把端口绑到 `127.0.0.1`**，远程访问要自己加反向代理或 Tailscale，不要直接把端口改成 `0.0.0.0`。

---

## 2. 方案 A：Windows 桌面版（10 分钟）

1. 打开 <https://github.com/harry0703/MoneyPrinterTurbo/releases/latest>。
2. 下载 `MoneyPrinterTurbo-Desktop-windows-x64.zip`。
3. **解压整个压缩包**（不要只拖 exe 出来），双击 `MoneyPrinterTurbo.exe`。
4. 首次启动会创建配置和数据目录：

```
%LOCALAPPDATA%\MoneyPrinterTurbo\
  ├─ config.toml
  ├─ storage\tasks\...
  └─ resource\fonts / songs
```

5. 在 WebUI「基础设置」里填 LLM Key 和 Pexels Key，生成第一条视频。

**注意：**

- 如果 SmartScreen 拦截，选「更多信息 → 仍要运行」。
- 桌面版升级 = 下载新包覆盖，配置在 `%LOCALAPPDATA%` 不会丢。
- 想换数据目录：启动前设 `MPT_HOME=D:\mpt-data`。

---

## 3. 方案 B：Windows + Docker Desktop

### 3.1 安装

1. 启用 WSL2：`wsl --install`，重启。
2. 安装 Docker Desktop，设置里启用 WSL2 后端。
3. 确认：`docker version`、`docker compose version`。

### 3.2 部署

```powershell
# 1. 准备目录（别放中文/空格路径）
mkdir C:\mpt
cd C:\mpt

# 2. 拷入本方案的文件（docker-compose.yml / .env.example / Caddyfile.example / scripts）
#    或者直接从仓库拉官方 compose：
curl.exe -fsSL https://raw.githubusercontent.com/harry0703/MoneyPrinterTurbo/main/docker-compose.release.yml -o docker-compose.release.yml

# 3. 必须先创建 config.toml
curl.exe -fsSL https://raw.githubusercontent.com/harry0703/MoneyPrinterTurbo/main/config.example.toml -o config.toml

# 4. 环境变量
Copy-Item .env.example .env

# 5. 启动
docker compose up -d

# 6. 看状态
docker compose ps
docker compose logs -f --tail=100 api
```

访问：

- WebUI：<http://127.0.0.1:8501>
- API 文档：<http://127.0.0.1:8080/docs>

### 3.3 目录结构

```
C:\mpt\
  ├─ docker-compose.yml
  ├─ .env
  ├─ config.toml          # 配置（含 Key，注意备份/别提交）
  ├─ storage\             # 任务、素材缓存、成片
  │   ├─ tasks\
  │   └─ cache_videos\
  └─ redis-data\          # 仅启用 Redis 时
```

### 3.4 局域网访问（可选）

默认只绑 `127.0.0.1`。如果要在手机/平板上用：

- 临时：把 compose 的 `127.0.0.1:8501` 改成 `8501`（注意防火墙只放行内网）。
- 更安全：装 Tailscale，手机和 PC 加入同一 tailnet，用 tailnet IP 访问。

---

## 4. 方案 C：Linux 云服务器 + Docker（推荐生产）

### 4.1 规格建议

| 用途 | CPU | 内存 | 磁盘 | 带宽 | 月成本（参考） |
|---|---|---|---|---|---|
| 试水/1–30 条 | 2C | 4G | 40G | 3M | ¥30–80 |
| 30–300 条 | 4C | 8G | 100G | 5M | ¥60–300 |
| 300–1000 条 | 8C | 16G | 200G | 10M | ¥300–800 |
| Whisper large + 并发 | 8C+ | 16–32G | 300G | 10M | ¥500–1,500 |
| 需要 GPU 编码/转写 | + 6–8G 显存 | — | — | — | +¥1–3/小时 |

> 渲染是 CPU 密集型：4C 一条 45 秒 1080p 约 3–6 分钟；8C 约 2–4 分钟；开 NVENC 可到 1–2 分钟。

### 4.2 初始化服务器

```bash
# 以 Ubuntu 22.04/24.04 为例
sudo adduser --disabled-password --gecos "" mpt

# 安装 Docker（官方脚本或发行版仓库二选一）
curl -fsSL https://get.docker.com | sudo sh
sudo systemctl enable --now docker
sudo usermod -aG docker mpt   # 装完 Docker 后再加组

# 防火墙：只开 SSH，业务端口不对外
sudo ufw allow 22/tcp
sudo ufw enable
```

### 4.3 部署

```bash
sudo -iu mpt
mkdir -p /opt/mpt && cd /opt/mpt

# 1. 放入本方案的 docker-compose.yml、.env.example、scripts/
#    例如从本机 scp：
#    scp -r mpt-deploy/* mpt@server:/opt/mpt/

# 2. config.toml 必须先存在
curl -fsSL https://raw.githubusercontent.com/harry0703/MoneyPrinterTurbo/main/config.example.toml -o config.toml
chmod 600 config.toml

# 3. 环境变量
cp .env.example .env

# 4. 启动
docker compose up -d

# 5. 验证
docker compose ps
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/docs
curl -s http://127.0.0.1:8501/_stcore/health

# 6. 提交一条测试任务（字段以 http://127.0.0.1:8080/docs 为准）
curl -s -X POST http://127.0.0.1:8080/api/v1/videos \
  -H 'Content-Type: application/json' \
  -H 'x-api-key: 你的api_key' \
  -d '{
    "video_subject": "人工智能如何改变普通人的生活",
    "video_aspect": "9:16",
    "video_source": "pexels",
    "paragraph_number": 2,
    "voice_name": "zh-CN-XiaoxiaoNeural-Female",
    "subtitle_enabled": true,
    "bgm_type": "random",
    "video_count": 1
  }'
```

首次启动会拉镜像（约 1–2GB），国内网络见第 8 节。

### 4.4 必须改的配置（`config.toml`）

| 配置项 | 建议值 | 原因 |
|---|---|---|
| `[app] llm_provider` | `"deepseek"` | 默认 `moonshot`，DeepSeek 写口播更便宜 |
| `deepseek_api_key` | `"sk-..."` | 填自己的 Key |
| `pexels_api_keys` | `["..."]` | 默认素材源，必填 |
| `[app] video_source` | `"pexels"` | 有实拍素材再改 `"local"` |
| `[app] subtitle_provider` | `"edge"` | 零成本、无需 GPU；要更准改 `"whisper"` |
| `[app] listen_host` | `"0.0.0.0"` | 容器内必须 0.0.0.0；宿主机端口由 compose 限制 |
| `[app] listen_port` | `8080` | 与 compose 一致 |
| `[app] api_key` | 随机长字符串 | 只要 API 可能被非本机访问就必须设 |
| `[app] max_concurrent_tasks` | `2`（4C）～`5`（8C） | 太高会 OOM/卡渲染 |
| `[app] material_concurrency` | `2` | 超过 4 容易触发 Pexels 429 |
| `[app] video_clip_concurrency` | `2` | 同上，吃 CPU |
| `[app] video_codec` | `"h264_nvenc"`（有 N 卡） | 没有就删掉，回退 libx264 |
| `[app] enable_redis` | `true`（可选） | 多进程/重启不丢任务；同时设 `redis_host = "redis"` |
| `[whisper] model_size` | `"large-v3-turbo"` | 比 large-v3 快 3–5 倍 |

改完配置后重启 API 容器让新配置生效：

```bash
docker compose restart api
```

> 也可以在 WebUI 里改，但 WebUI 和 API 是两个容器，改完同样建议 `restart api`。
>
> **非容器部署（pip/源码）请把 `listen_host` 改成 `127.0.0.1`**，除非你确实要让局域网访问。
>
> 启用 Redis：`docker compose --profile redis up -d`，并把 `enable_redis` 设为 `true`、`redis_host` 设为 `redis`。

### 4.5 远程访问（二选一）

**方式 1：Tailscale（最省事、最安全）**

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
sudo tailscale serve --bg 8501     # 在 tailnet 内提供 HTTPS 访问
sudo tailscale serve --bg 8080
```

手机/电脑加入同一 tailnet 后，用 Tailscale 分配的域名访问，公网完全不可见。

**方式 2：Caddy + 域名 + Basic Auth**

```bash
sudo apt install -y caddy
caddy hash-password --plaintext '你的强密码'   # 把输出填进 Caddyfile
sudo cp Caddyfile.example /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

DNS 把 `mpt.example.com`、`api.example.com` 解析到服务器，Caddy 自动签 HTTPS。

### 4.6 备份、升级、回滚

```bash
# 备份配置（每天一次即可，配置里有关键 Key）
tar czf /var/backups/mpt-config-$(date +%F).tar.gz -C /opt/mpt config.toml

# 升级
cd /opt/mpt
docker compose pull
docker compose up -d

# 回滚：.env 里把 MPT_IMAGE 换成上一个版本 tag，再 up -d
```

> 生产环境建议在 `.env` 里锁具体版本，不要长期用 `latest`。

### 4.7 清理与监控

```bash
# 清理 30 天前的任务目录（先 dry-run 看一眼）
DRY_RUN=1 ./scripts/cleanup.sh
KEEP_DAYS=30 ./scripts/cleanup.sh

# 加到 cron：每天 4 点
crontab -e
0 4 * * * /opt/mpt/scripts/cleanup.sh >> /var/log/mpt-cleanup.log 2>&1
```

监控最小集：

- `docker compose ps` 两个容器都是 `healthy`；
- 磁盘使用率 < 80%；
- `docker compose logs api | grep -c "task failed"` 每天递增说明有系统性问题；
- 任务目录数量/大小趋势。

---

## 5. 方案 D：源码 + GPU（开发者）

### 5.1 先看：pip 安装（无 Docker，最轻量）

```bash
python3.11 -m venv ~/mpt-venv
source ~/mpt-venv/bin/activate
pip install -U mpt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 指定数据目录，避免配置/视频散落在用户目录
export MPT_HOME=/opt/mpt-data
mpt webui --host 127.0.0.1 --port 8501 --headless
mpt cli --help
```

需要长期运行就用 systemd 托管 `mpt webui --headless`；需要 HTTP API 则按 5.2 用源码部署。

### 5.2 源码部署

```bash
git clone https://github.com/harry0703/MoneyPrinterTurbo.git
cd MoneyPrinterTurbo

uv python install 3.11
uv sync --frozen

# WebUI
uv run streamlit run ./webui/Main.py --server.address=127.0.0.1 --server.port=8501

# API
uv run python main.py

# CLI（无浏览器）
uv run python cli.py --video-subject "人工智能如何改变普通人的生活"
```

### 5.3 GPU 与编码

```toml
[app]
video_codec = "h264_nvenc"   # N 卡；A 卡用 h264_amf；Intel 用 h264_qsv

[whisper]
model_size = "large-v3-turbo"
device = "cuda"
compute_type = "float16"
```

Docker 里用 GPU 需要宿主机装 NVIDIA Container Toolkit，并在 compose 的服务上加：

```yaml
    gpus: all
    environment:
      NVIDIA_VISIBLE_DEVICES: all
```

验证：`docker exec -it mpt-api ffmpeg -encoders | grep nvenc`。

### 5.4 用 systemd 托管（API）

```ini
# /etc/systemd/system/mpt-api.service
[Unit]
Description=MoneyPrinterTurbo API
After=network.target

[Service]
Type=simple
User=mpt
WorkingDirectory=/opt/MoneyPrinterTurbo
Environment=MPT_HOME=/opt/mpt-data
ExecStart=/opt/MoneyPrinterTurbo/.venv/bin/python main.py
Restart=always
RestartSec=5
TimeoutStopSec=120

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now mpt-api
journalctl -u mpt-api -f
```

> 源码部署最容易踩的坑：Python 不是 3.11、FFmpeg 不在 PATH、项目路径含中文/空格、`requirements.txt` 与 `pyproject.toml` 混用。优先 `uv sync --frozen`。

---

## 6. 方案 E：NAS

群晖/威联通装 Docker（Container Manager），步骤同方案 C，但注意：

- 镜像选 `linux/amd64` 或 `arm64` 对应机型；
- 存储卷映射到 NAS 的 `/volume1/docker/mpt`；
- NAS CPU 通常较弱，建议 `max_concurrent_tasks = 1`、`material_concurrency = 1`；
- 不要用 NAS 的「自动更新镜像」功能，升级前先备份 `config.toml`。

---

## 7. 方案 F：Colab / Agent（只适合试水）

- Colab：仓库自带 `docs/MoneyPrinterTurbo.ipynb`，点开即可跑；运行时重启文件会丢。
- Agent：把 `docs/skill/SKILL.md` 给支持终端的 Agent，让它自动装环境、生成视频；适合非技术用户，但不适合长期服务。

---

## 8. 国内网络适配

| 环节 | 问题 | 解决办法 |
|---|---|---|
| 拉镜像 `ghcr.io` | 可能超时/被墙 | 配 Docker 代理；或本地构建（Dockerfile 默认走阿里/清华源）：`DOCKER_BUILD_MIRROR=china docker build -t mpt .` |
| Pexels / Pixabay | 国内服务器访问慢/失败 | `config.toml` 的 `[proxy]` 配 HTTP/SOCKS 代理；或换海外 VPS |
| pip | 官方源慢 | `-i https://pypi.tuna.tsinghua.edu.cn/simple` |
| Whisper 模型 | HuggingFace 下载失败 | 设 `HF_ENDPOINT=https://hf-mirror.com`；或手动下载放到 `models/whisper-large-v3/` |
| LLM | OpenAI/Claude 直连不稳 | 用国内模型（DeepSeek/Qwen/Kimi）或合规网关，注意数据合规 |

> 代理只给「素材下载」用，不要把整个容器的流量都绕出去，否则 API 延迟和成本都会上升。

---

## 9. 性能与容量

### 9.1 单条耗时（45 秒 1080p，实测区间）

| 配置 | 渲染 | 配音 | 素材下载 | 合计 |
|---|---|---|---|---|
| 4C8G CPU | 3–6 min | 5–15s | 20–60s | **4–8 min** |
| 8C16G CPU | 2–4 min | 5–15s | 20–60s | **3–5 min** |
| 8C + NVENC | 1–2 min | 5–15s | 20–60s | **2–3 min** |
| Whisper large-v3 CPU | +15–40s/条 | — | — | 明显变慢 |
| Whisper turbo CPU | +5–15s/条 | — | — | 可接受 |

### 9.2 磁盘容量公式

```
月增磁盘 ≈ 月产量 × 单条占用（100–300MB）
例：300 条/月 × 200MB ≈ 60GB/月
```

保留 30 天 + 20% 余量 → 100GB 起步；开了素材缓存复用会更大，务必配 `cleanup.sh`。

### 9.3 并发建议

| 机器 | max_concurrent_tasks | material_concurrency | video_clip_concurrency |
|---|---|---|---|
| 4C8G | 2 | 2 | 2 |
| 8C16G | 3–5 | 2–4 | 2–4 |
| NAS/2C4G | 1 | 1 | 1 |

> 并发不是越高越好：FFmpeg 会吃满 CPU，内存不足直接 OOM；Pexels 免费额度约 200 次/小时，超了 429。

---

## 10. 安全清单

- [ ] `docker compose` 端口保持 `127.0.0.1` 绑定，公网只开 443。
- [ ] `config.toml` 里设置 `api_key`（长随机串），客户端用 `x-api-key` 头。
  （`api_key` 保护 `/api/v1` 和 `/tasks`；`/docs` 页面本身仍可打开，但调用会 401。）
- [ ] `chmod 600 config.toml`，不要提交到 Git。
- [ ] 远程访问优先 Tailscale/WireGuard，其次 Caddy + Basic Auth。
- [ ] 不把 `storage/` 目录暴露成静态站点。
- [ ] 定期 `docker compose pull` 更新镜像（关注 CVE），升级前备份。
- [ ] 限制容器资源：`mem_limit`、`cpus`（按机器规格设）。
- [ ] 日志轮转已配（compose 里 50MB × 3）。
- [ ] 单独的低权限用户跑容器/源码，不用 root 日常操作。
- [ ] 若开放 API 给第三方，加网关限流与用量统计。

---

## 11. 故障排查

| 现象 | 可能原因 | 处理 |
|---|---|---|
| 容器起不来，`config.toml is a directory` | 首次启动前没创建文件 | 删目录，`curl -o config.toml ...` 重建 |
| WebUI 502/打不开 | 容器没起、端口没映射、代理超时 | `docker compose ps`、`logs webui`、查 8501 |
| API 404 | 访问了 WebUI 端口 | API 在 8080，文档 `/docs` |
| Pexels 401/429 | Key 失效/超额/并发高 | 换 Key、降 `material_concurrency`、配代理 |
| Edge TTS 超时 | 网络到微软接口不稳 | 重试；改 Azure TTS；调 `edge_tts_timeout` |
| `ffmpeg not found` | 源码部署没装 FFmpeg | `apt install ffmpeg` 或设 `ffmpeg_path` |
| 字幕不显示/豆腐块 | 字体缺失/字体不支持中文 | 放字体到 `resource/fonts`，选 `MicrosoftYaHeiBold` |
| Whisper 下载失败 | HuggingFace 不可达 | 配 `HF_ENDPOINT` 或手动放 `models/` |
| 渲染卡 50% / OOM | 并发高、内存不足 | 降并发、加内存、缩短视频 |
| 磁盘满 | 任务/缓存没清理 | 跑 `cleanup.sh`，加 cron |
| 生成视频没声音 | `voice_mode = "none"`、音量为 0、TTS 产物为空 | 查 `voice_mode`/`voice_volume`；确认 `audio.mp3` 存在且能播放 |

---

## 12. 上线检查清单

- [ ] 能打开 WebUI 并生成 1 条完整视频（含配音、字幕、BGM）。
- [ ] `config.toml` 里 LLM、Pexels Key 有效，`api_key` 已设。
- [ ] 端口只绑 `127.0.0.1`，远程访问走 Tailscale/Caddy。
- [ ] `docker compose ps` 两个服务 `healthy`。
- [ ] `cleanup.sh` 已加 cron，磁盘有余量。
- [ ] 备份任务已建（至少 `config.toml`）。
- [ ] 镜像版本已锁定，升级流程演练过一次。
- [ ] 用 3 条不同主题验证：素材能下载、TTS 稳定、字幕对齐。

---

## 附录：命令速查

```bash
# 状态 / 日志
docker compose ps
docker compose logs -f --tail=200 api
docker compose logs -f --tail=200 webui

# 重启 / 停止 / 更新
docker compose restart api
docker compose down
docker compose pull && docker compose up -d

# 进容器排查
docker exec -it mpt-api bash
docker exec -it mpt-api ffmpeg -version

# 健康检查
curl -s http://127.0.0.1:8080/docs -o /dev/null -w '%{http_code}\n'
curl -s http://127.0.0.1:8501/_stcore/health

# 磁盘
du -sh /opt/mpt/storage/*
df -h
```
