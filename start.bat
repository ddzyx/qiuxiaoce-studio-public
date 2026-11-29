@echo off
rem ==========================================================================
rem 球小策 Studio 一键启动脚本（Windows）
rem
rem 用途：开源用户 git clone 或解压发行版 zip 之后，双击本脚本即可启动工作台；
rem       不需要 Tauri 桌面壳、不需要安装包、不需要证书，服务只监听本机回环地址。
rem
rem 职责（按执行顺序）：
rem   1. 定位 Python 3.12 / 3.13（依次尝试 py -3.13、py -3.12、python）；
rem      找不到时打印中文说明与官方下载地址、暂停后退出，绝不自动安装；
rem   2. 首次创建 server\.venv 并安装 server\requirements.txt；依赖指纹
rem      （requirements.txt 的 sha256，记在 server\.venv\.qxc-req-hash）变化时自动重装；
rem      默认走 PyPI 官方源，失败自动换清华镜像重试一次；
rem   3. web\dist\index.html 缺失时：本机有 node 与 npm 就先构建界面，没有就提示改用发行版 zip 并退出；
rem   4. 端口被占用时先问 /api/health：是本程序就直接打开浏览器退出 0，否则说明占用并退出非零；
rem   5. 前台运行 server\entry.py（含内嵌足球数据 MCP），健康检查通过后打开浏览器，
rem      日志同时写 data\logs\server-YYYYMMDD.log；按 Ctrl+C 或关闭窗口即停止。
rem
rem 可选环境变量：
rem   QXC_PORT      覆盖端口，默认 8620（端口被占用时可换，例如 set QXC_PORT=8630 后运行）
rem   QXC_HOST      覆盖监听地址，默认 127.0.0.1（不要改成 0.0.0.0，否则会把本机服务暴露到局域网）
rem   QXC_DATA_DIR  覆盖数据根目录，默认本目录下 data
rem
rem 本脚本不会创建、修改或删除 server\.env（模型密钥由用户在界面填写或自行配置）。
rem ==========================================================================
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul 2>&1
cd /d "%~dp0"

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "HELPER=%ROOT%\scripts\launcher_check.py"
set "VENV=%ROOT%\server\.venv"
set "VENVPY=%VENV%\Scripts\python.exe"
set "REQ=%ROOT%\server\requirements.txt"
set "REQ_CORE=%ROOT%\server\requirements-core.txt"
set "HASHFILE=%VENV%\.qxc-req-hash"
set "MIRROR=https://pypi.tuna.tsinghua.edu.cn/simple"

set "PORT=8620"
if not "%QXC_PORT%"=="" set "PORT=%QXC_PORT%"
set "HOST=127.0.0.1"
if not "%QXC_HOST%"=="" set "HOST=%QXC_HOST%"
set "PROBE_HOST=%HOST%"
if "%HOST%"=="0.0.0.0" set "PROBE_HOST=127.0.0.1"
set "DATA_DIR=%ROOT%\data"
if not "%QXC_DATA_DIR%"=="" set "DATA_DIR=%QXC_DATA_DIR%"

rem 发布页地址：优先取 VERSION 同目录下可选的 RELEASE-URL 文件首行（离线可用，不联网），没有则用内置地址
set "RELEASE_URL="
if exist "%ROOT%\RELEASE-URL" (
    for /f "usebackq delims=" %%U in ("%ROOT%\RELEASE-URL") do (
        if not defined RELEASE_URL if not "%%U"=="" set "RELEASE_URL=%%U"
    )
)
if "%RELEASE_URL%"=="" set "RELEASE_URL=https://studio.qiuxiaoce.com/downloads/"

if not exist "%HELPER%" goto :bad_package

rem Git 克隆安装时自动启用仓库内置 .githooks 防泄密预检钩子（未自定义 hooksPath 时生效）
if exist "%ROOT%\.git" if exist "%ROOT%\.githooks\pre-commit" (
    where git >nul 2>&1 && (
        git -C "%ROOT%" config --local --get core.hooksPath >nul 2>&1 || git -C "%ROOT%" config --local core.hooksPath .githooks >nul 2>&1
    )
)

rem ---- 1. 定位 Python（只认 3.12 与 3.13，缺失不自动安装）----
set "PYEXE="
for %%V in (3.13 3.12) do (
    if not defined PYEXE (
        py -%%V -c "import sys" >nul 2>&1 && set "PYEXE=py -%%V"
    )
)
if not defined PYEXE (
    python -c "import sys; raise SystemExit(0 if sys.version_info[:2] in ((3,12),(3,13)) else 1)" >nul 2>&1 && set "PYEXE=python"
)
if not defined PYEXE goto :no_python

rem ---- 1.5 自动检测操作系统与架构 ----
%PYEXE% "%HELPER%" env-detect --root "%ROOT%"

rem ---- 2. 虚拟环境与依赖（四脚本统一 req-plan 选型、指纹 <文件名>:<sha256> 与降级）----
if not exist "%VENVPY%" (
    echo 首次启动：创建虚拟环境 server\.venv ...
    %PYEXE% -m venv "%VENV%"
    if errorlevel 1 goto :venv_fail
)

set "PLAN_MODE="
set "PLAN_REASON="
set "REQ_FILE=%REQ%"
set "REQ_KEY="
set "FALLBACK_FILE="
set "FALLBACK_KEY="
set "UP_TO_DATE=0"
for /f "usebackq tokens=1,* delims==" %%A in (`%PYEXE% "%HELPER%" req-plan --root "%ROOT%" --hash-file "%HASHFILE%"`) do (
    if /i "%%A"=="MODE" set "PLAN_MODE=%%B"
    if /i "%%A"=="REASON" set "PLAN_REASON=%%B"
    if /i "%%A"=="REQ_FILE" set "REQ_FILE=%%B"
    if /i "%%A"=="REQ_KEY" set "REQ_KEY=%%B"
    if /i "%%A"=="FALLBACK_FILE" set "FALLBACK_FILE=%%B"
    if /i "%%A"=="FALLBACK_KEY" set "FALLBACK_KEY=%%B"
    if /i "%%A"=="UP_TO_DATE" set "UP_TO_DATE=%%B"
)
if not defined REQ_KEY goto :hash_fail

if /i "%PLAN_MODE%"=="core" (
    if /i "%PLAN_REASON%"=="keep_downgraded_core" (
        echo 检测到当前环境已启用纯 Python 轻量模式，沿用轻量依赖清单（如需强切完整版可先 set QXC_FORCE_FULL_DEPS=1）。
    ) else (
        echo 已自动切换纯 Python 轻量依赖清单（适配当前架构/系统，支持直出报告与数据复盘全部核心功能）。
    )
)

if "%UP_TO_DATE%"=="1" (
    echo 后端依赖已是最新（指纹未变），跳过安装。
) else (
    set "FINAL_KEY=%REQ_KEY%"
    call :install_deps "%REQ_FILE%"
    if errorlevel 1 (
        if defined FALLBACK_FILE if exist "%FALLBACK_FILE%" (
            echo 完整版 dsh 运行时安装失败，自动降级为纯 Python 轻量模式...
            call :install_deps "%FALLBACK_FILE%"
            if errorlevel 1 goto :deps_fail
            set "FINAL_KEY=%FALLBACK_KEY%"
        ) else (
            goto :deps_fail
        )
    )
    > "%HASHFILE%" echo !FINAL_KEY!
    echo 后端依赖就绪。
)

rem ---- 3. 前端页面（web\dist 缺失时才构建）----
if exist "%ROOT%\web\dist\index.html" goto :frontend_ok
where node >nul 2>&1
if errorlevel 1 goto :no_node
where npm >nul 2>&1
if errorlevel 1 goto :no_node
echo 未找到构建好的页面（web\dist），本机有 Node.js，开始构建（首次约需 1~3 分钟）...
pushd "%ROOT%\web"
call npm ci
if errorlevel 1 (popd & goto :build_fail)
call npm run build
if errorlevel 1 (popd & goto :build_fail)
popd
echo 页面构建完成。
:frontend_ok

rem ---- 4. 端口占用判定（先问 /api/health，是本程序就只打开浏览器）----
echo 检查端口 %PORT% ...
%PYEXE% "%HELPER%" probe --port %PORT% --host %PROBE_HOST%
set "PROBE_RC=%ERRORLEVEL%"
if "%PROBE_RC%"=="0" goto :already_running
if "%PROBE_RC%"=="3" goto :port_ok
echo 端口 %PORT% 已被其他程序占用，球小策 Studio 无法启动（健康检查不像本程序）。
echo 查看占用者：netstat -ano ^| findstr ":%PORT%"
echo 处理办法：停掉占用该端口的程序，或换端口启动（set QXC_PORT=8630 后重新双击本脚本）。
goto :fail

:port_ok
rem ---- 5. 前台启动 + 日志 + 健康检查通过后开浏览器 ----
set "LOG_FILE="
for /f "usebackq delims=" %%L in (`%PYEXE% "%HELPER%" log-path --data-dir "%DATA_DIR%"`) do set "LOG_FILE=%%L"
if not defined LOG_FILE goto :log_fail

echo 启动球小策 Studio：http://%PROBE_HOST%:%PORT%
echo 日志同时写入：%LOG_FILE%
echo 停止服务：在本窗口按 Ctrl+C，或直接关闭窗口。
rem 后台等健康检查通过再开浏览器；前台留给服务进程，关窗即停
start "qxc-health" /b %PYEXE% "%HELPER%" wait-and-open --port %PORT% --host %PROBE_HOST% --timeout 60 --quiet
%PYEXE% "%HELPER%" run-with-log --log "%LOG_FILE%" "%VENVPY%" "%ROOT%\server\entry.py"
set "ENTRY_RC=%ERRORLEVEL%"
if not "%ENTRY_RC%"=="0" (
    echo 服务已退出（退出码 %ENTRY_RC%）。排障线索见日志：%LOG_FILE%
    call :show_rescue
)
endlocal & exit /b %ENTRY_RC%

rem ========================== 子过程 ==========================
:show_rescue
echo 提示：可双击打开本目录的零依赖离线急救页（无需 Python/Node）：
echo   %ROOT%\rescue.html
echo       打开后可一键复制脱敏求救指令给 WorkBuddy / 豆包工作台 / 千问工作台 / Codex 排查。
if not "%QXC_NO_BROWSER%"=="1" if exist "%ROOT%\rescue.html" (
    start "" "%ROOT%\rescue.html" >nul 2>&1
)
exit /b 0

:install_deps
set "CUR_REQ=%~1"
echo 安装后端依赖（%CUR_REQ%）...
"%VENVPY%" -m pip install --disable-pip-version-check -r "%CUR_REQ%"
if not errorlevel 1 exit /b 0
echo 官方源安装失败，改用国内镜像重试一次：%MIRROR%
"%VENVPY%" -m pip install --disable-pip-version-check -i "%MIRROR%" -r "%CUR_REQ%"
if errorlevel 1 exit /b 1
exit /b 0

rem ========================== 失败出口 ==========================
:no_python
echo.
echo 未找到 Python 3.12 或 3.13，无法启动球小策 Studio。
echo 本项目需要 Python 3.12 或 3.13（3.11 及以下不支持）；本脚本不会替你安装系统软件。
echo 请安装 Python 后重新双击本脚本：
echo   https://www.python.org/downloads/windows/
echo 安装时务必勾选 Add python.exe to PATH（或安装 py 启动器）。
echo 国内镜像下载：https://mirrors.huaweicloud.com/python/
echo.
call :show_rescue
pause
endlocal & exit /b 1

:bad_package
echo.
echo 安装包不完整：缺少 scripts\launcher_check.py，请重新下载完整的发行版 zip。
echo 发布页：%RELEASE_URL%
echo.
call :show_rescue
pause
endlocal & exit /b 1

:venv_fail
echo.
echo 创建虚拟环境失败（server\.venv）。请确认 Python 安装完整后重试。
echo.
call :show_rescue
pause
endlocal & exit /b 1

:hash_fail
echo.
echo 无法计算依赖指纹（%REQ%），安装包可能不完整。
echo.
call :show_rescue
pause
endlocal & exit /b 1

:deps_fail
echo.
echo 后端依赖安装失败，请检查网络后重试；国内网络可先设置 PIP_INDEX_URL=%MIRROR%
echo.
call :show_rescue
pause
endlocal & exit /b 1

:no_node
echo.
echo 未找到构建好的页面（web\dist），且本机没有 Node.js 与 npm，无法现场构建页面。
echo 请下载发行版 zip（已含页面）：%RELEASE_URL%
echo 解压后双击本脚本即可，发行版 zip 不需要 Node.js。
echo.
call :show_rescue
pause
endlocal & exit /b 1

:build_fail
echo.
echo 前端构建失败。可先删掉 web\node_modules\.vite 缓存后重试，
echo 或直接下载已含页面的发行版 zip：%RELEASE_URL%
echo.
call :show_rescue
pause
endlocal & exit /b 1

:log_fail
echo.
echo 无法准备日志目录：%DATA_DIR%\logs
echo.
call :show_rescue
pause
endlocal & exit /b 1

:already_running
echo 球小策 Studio 已在运行，直接打开浏览器：http://%PROBE_HOST%:%PORT%
%PYEXE% "%HELPER%" open --port %PORT% --host %PROBE_HOST%
endlocal & exit /b 0

:fail
echo.
call :show_rescue
pause
endlocal & exit /b 1
