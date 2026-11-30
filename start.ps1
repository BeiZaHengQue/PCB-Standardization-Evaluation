<#
.SYNOPSIS
    一键启动 PCB 标准件评估系统（后端 + Vue 前端开发服务器）。

.DESCRIPTION
    默认同时启动后端（http://127.0.0.1:8765）和前端开发服务器
    （http://127.0.0.1:5173）。两者各开一个 PowerShell 窗口，关窗口即停。
    只启动其中一个时用 -Target backend 或 -Target frontend。

.EXAMPLE
    .\start.ps1
    .\start.ps1 -Target backend
    .\start.ps1 -Target frontend
    .\start.ps1 -Restart
    .\start.ps1 -Restart -MobilePageUrl "http://192.168.1.5:5173/#/c/{token}"

.PARAMETER MobilePageUrl
    可选：手机扫码页前端地址模板，必须含 {token}。
    不配置时后端按请求 Host 自动 302 到 http://<IP>:5173/#/c/{token}
    （前端开发端口已固定 5173）；只有前端地址不是 5173 时才需要显式指定，
    例如正式部署 http://<域名>/#/c/{token}。

.PARAMETER Restart
    先停掉占用 8765（后端）/ 5173（前端）的旧进程，再重新启动。
    改了后端代码后重启以生效；只重启其中一个时配合 -Target 使用。
#>
[CmdletBinding()]
param(
    [ValidateSet('all', 'backend', 'frontend')]
    [string]$Target = 'all',
    [string]$MobilePageUrl = '',
    [switch]$Restart
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $root '.venv\Scripts\python.exe'
$frontend = Join-Path $root 'frontend'

function Stop-PortProcess {
    param([int]$Port, [string]$Name)

    $listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if (-not $listeners) {
        Write-Host "$Name 端口 $Port 未被占用" -ForegroundColor DarkGray
        return
    }
    $owners = $listeners | Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($owner in $owners) {
        $process = Get-Process -Id $owner -ErrorAction SilentlyContinue
        if ($null -eq $process) { continue }
        Write-Host "停止$Name（PID $owner，$($process.ProcessName)）" -ForegroundColor Yellow
        Stop-Process -Id $owner -Force -ErrorAction SilentlyContinue
    }
    # uvicorn / vite 退出后端口通常很快释放，最多等 10 秒。
    $deadline = (Get-Date).AddSeconds(10)
    while ((Get-Date) -lt $deadline) {
        if (-not (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) {
            return
        }
        Start-Sleep -Milliseconds 200
    }
    throw "端口 $Port 仍被占用，请手动结束进程后重试。"
}

function Start-Backend {
    if (-not (Test-Path $python)) {
        throw "找不到虚拟环境 Python：$python`n先按 README 创建 .venv 并安装依赖。"
    }
    # 检测引擎默认走模型同事的两级流水线（切片检测 + 裁图分类 + 几何规则）；
    # 想回退旧的整图模型：先用 $env:PCB_DETECTOR_ENGINE = 'yolo' 再启动。
    if (-not $env:PCB_DETECTOR_ENGINE) {
        $env:PCB_DETECTOR_ENGINE = 'pcb_yolo'
    }
    if ($MobilePageUrl) {
        if ($MobilePageUrl -notmatch '\{token\}') {
            throw "MobilePageUrl 必须包含 {token} 占位符。"
        }
        $env:PCB_MOBILE_PAGE_URL = $MobilePageUrl
        Write-Host "手机页跳转：$MobilePageUrl" -ForegroundColor DarkGray
    }
    Write-Host '启动后端：http://127.0.0.1:8765' -ForegroundColor Cyan
    Start-Process -FilePath $python `
        -ArgumentList '-m', 'backend.main' `
        -WorkingDirectory $root
}

function Start-Frontend {
    if (-not (Test-Path (Join-Path $frontend 'package.json'))) {
        throw "找不到前端工程：$frontend"
    }
    if (-not (Test-Path (Join-Path $frontend 'node_modules'))) {
        Write-Warning 'frontend\node_modules 不存在，先执行：cd frontend; npm install'
    }
    Write-Host '启动前端：http://127.0.0.1:5173（/api 反向代理到后端）' -ForegroundColor Cyan
    Start-Process -FilePath 'npm.cmd' `
        -ArgumentList 'run', 'dev' `
        -WorkingDirectory $frontend
}

if ($Restart) {
    if ($Target -eq 'all' -or $Target -eq 'backend') {
        Stop-PortProcess -Port 8765 -Name '后端'
    }
    if ($Target -eq 'all' -or $Target -eq 'frontend') {
        Stop-PortProcess -Port 5173 -Name '前端'
    }
}

switch ($Target) {
    'backend'  { Start-Backend }
    'frontend' { Start-Frontend }
    default    { Start-Backend; Start-Frontend }
}
