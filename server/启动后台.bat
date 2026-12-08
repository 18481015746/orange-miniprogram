@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 山里红果园 - 后端服务

set PY=%LOCALAPPDATA%\Programs\Python313\python.exe
if not exist "%PY%" set PY=python

echo ====================================================
echo   正在启动后端服务...
echo   管理后台: http://127.0.0.1:8000/admin
echo   账号 18481015746 / 密码见 README
echo   关闭这个窗口就停止服务
echo ====================================================
echo.

"%PY%" -u server.py

echo.
echo 服务已停止，按任意键关闭。
pause >nul
