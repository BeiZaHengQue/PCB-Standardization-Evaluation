@echo off
setlocal
title Uninstall Wireshark 1.4.3

net session >nul 2>&1
if errorlevel 1 (
    echo.
    echo  [ERROR] Administrator rights required.
    echo          Right-click this file and choose "Run as administrator".
    echo.
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall-wireshark.ps1"

echo.
pause
