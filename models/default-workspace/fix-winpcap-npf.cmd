@echo off
setlocal
chcp 65001 >nul
title WinPcap npf.sys 解锁工具

echo ================================================
echo   WinPcap 4.1.2 - 解锁 npf.sys 以便重新安装
echo ================================================
echo.

net session >nul 2>&1
if errorlevel 1 (
    echo [错误] 需要管理员权限。
    echo         请右键此文件 -^> "以管理员身份运行"。
    echo.
    pause
    exit /b 1
)

echo [1/3] 当前 npf 驱动状态：
sc.exe query npf
echo.

echo [2/3] 正在停止 npf 驱动（解除对 npf.sys 的占用）...
sc.exe stop npf
echo.

echo [3/3] 停止后的状态（STATE 应为 STOPPED）：
sc.exe query npf
echo.

echo ------------------------------------------------
echo 如果上面显示 STATE : 4 STOPPED，请立刻回到
echo WinPcap 安装窗口，点击 "重试(R)"。
echo.
echo 如果提示 STOP_PENDING，等 2-3 秒后再点重试。
echo 如果停止失败，请执行下面的命令后重启再安装：
echo     sc.exe config npf start= demand
echo ------------------------------------------------
echo.
pause
