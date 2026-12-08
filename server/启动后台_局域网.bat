@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 山里红果园 - 局域网模式（真机调试）

set PY=%LOCALAPPDATA%\Programs\Python313\python.exe
if not exist "%PY%" set PY=python

rem 监听所有网卡，手机才能连进来
set HOST=0.0.0.0

echo ====================================================
echo   局域网模式启动
echo   手机和电脑必须连同一个 WiFi
echo   把下面打印的本机 IP 填进小程序 utils/config.js
echo ====================================================
echo.

"%PY%" -u server.py

echo.
echo 服务已停止，按任意键关闭。
pause >nul
