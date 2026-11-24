@echo off
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion
title 医文译 - 医学文献翻译

cd /d "%~dp0"
echo.
echo   ================================================
echo      医文译 · 医学文献翻译
echo      首次使用会自动检查环境，请稍等
echo   ================================================
echo.

set PY=
for %%P in (python.exe) do if not defined PY if exist "%%~$PATH:P" set PY=%%~$PATH:P
if not defined PY (
  for %%P in (py.exe) do if not defined PY if exist "%%~$PATH:P" set PY=%%~$PATH:P
)
if not defined PY (
  echo   [X] 没找到 Python。
  echo.
  echo   请先装 Python 3.10 或更新版本：
  echo       https://www.python.org/downloads/
  echo.
  echo   安装时务必勾选 "Add python.exe to PATH"
  echo.
  pause
  exit /b 1
)
for /f "tokens=*" %%v in ('"%PY%" --version 2^>^&1') do set PYVER=%%v
echo   [OK] 找到 %PYVER%

echo.
echo   检查依赖...
"%PY%" -c "import flask, requests" >nul 2>&1
if errorlevel 1 (
  echo   [..] 缺少基础依赖，正在安装（约 30 秒）
  "%PY%" -m pip install --quiet --disable-pip-version-check flask requests
  if errorlevel 1 (
    echo.
    echo   [X] 安装失败。可能是网络问题，试试：
    echo       %PY% -m pip install flask requests -i https://pypi.tuna.tsinghua.edu.cn/simple
    echo.
    pause
    exit /b 1
  )
  echo   [OK] 基础依赖装好了
) else (
  echo   [OK] 基础依赖齐全
)

echo.
if exist "models\terms.vectors.npz" (
  echo   [OK] 语义搜索已启用
) else (
  echo   [--] 语义搜索未启用（可选功能）
  echo        装了之后能搜"心梗"找到"心肌梗死"。
  echo        需要额外 542 MB 模型。想装的话，用完关掉窗口后运行：
  echo            python setup-models.py --mirror https://hf-mirror.com
)

echo.
echo   启动服务...
echo.
start "" /b "%PY%" server.py

set READY=
for /l %%i in (1,1,30) do (
  if not defined READY (
    ping -n 2 127.0.0.1 >nul 2>&1
    "%PY%" -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8770/api/info',timeout=2)" >nul 2>&1
    if not errorlevel 1 set READY=1
  )
)

if defined READY (
  echo   [OK] 服务已就绪
  echo.
  echo   浏览器马上打开。用完后直接关掉这个黑窗口即可。
  echo.
  start "" "http://127.0.0.1:8770"
) else (
  echo   [!] 服务启动较慢，请手动打开： http://127.0.0.1:8770
  echo       如果一直打不开，看同目录下的 server.err
)

echo.
echo   关闭本窗口 = 停止服务
echo.
pause >nul