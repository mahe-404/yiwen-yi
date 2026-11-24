@echo off
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion
title 医文译 - 安装浏览器扩展

cd /d "%~dp0"
echo.
echo   ================================================
echo      安装 / 更新 浏览器扩展
echo   ================================================
echo.
echo   注意：安装过程中会关闭浏览器，装好后自动重新打开，
echo         标签页会自动恢复（未保存的表单会丢）。
echo.

set PY=
for %%P in (python.exe) do if not defined PY if exist "%%~$PATH:P" set PY=%%~$PATH:P
if not defined PY (
  for %%P in (py.exe) do if not defined PY if exist "%%~$PATH:P" set PY=%%~$PATH:P
)
if not defined PY (
  echo   [X] 没找到 Python，请先运行「启动.bat」把环境装好。
  pause
  exit /b 1
)

"%PY%" cli.py install-extension
echo.
pause