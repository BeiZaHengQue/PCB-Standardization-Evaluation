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
#>
[CmdletBinding()]
param(
    [ValidateSet('all', 'backend', 'frontend')]
    [string]$Target = 'all'
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $root '.venv\Scripts\python.exe'
$frontend = Join-Path $root 'frontend'

function Start-Backend {
    if (-not (Test-Path $python)) {
        throw "找不到虚拟环境 Python：$python`n先按 README 创建 .venv 并安装依赖。"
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

switch ($Target) {
    'backend'  { Start-Backend }
    'frontend' { Start-Frontend }
    default    { Start-Backend; Start-Frontend }
}
