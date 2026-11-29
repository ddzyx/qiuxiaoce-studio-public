@echo off
rem ==========================================================================
rem 球小策 Studio 更新脚本（Windows）
rem
rem 用途：开源用户在已安装的目录里把球小策 Studio 升级到最新版本，双击本脚本即可；
rem       分两种安装形态——git clone 的仓库（走 git pull）与发行版 zip 解压目录（给出 zip 指引）。
rem
rem 职责：
rem   1. 判断当前目录是不是 git 工作树（.git 目录）；
rem   2. git 形态：有本地改动就拒绝更新并说明怎么处理（不替你丢弃改动）；
rem      干净时执行 git pull --ff-only，再按依赖指纹重装后端依赖、本机有 node 时重建前端页面；
rem   3. zip 形态：打印「下载新版 zip 解压覆盖」的指引与发布页地址（地址离线可读，不联网）；
rem   4. 全程不碰运行数据 data 目录与凭据 server\.env 文件：既不读也不改，更不删除。
rem
rem 更新完成后需要重启服务（关闭旧窗口，重新双击 start.bat）才会生效。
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
set "HASHFILE=%VENV%\.qxc-req-hash"
set "MIRROR=https://pypi.tuna.tsinghua.edu.cn/simple"

rem 发布页地址：优先取 VERSION 同目录下可选的 RELEASE-URL 文件首行（离线可用，不联网），没有则用内置地址
set "RELEASE_URL="
if exist "%ROOT%\RELEASE-URL" (
    for /f "usebackq delims=" %%U in ("%ROOT%\RELEASE-URL") do (
        if not defined RELEASE_URL if not "%%U"=="" set "RELEASE_URL=%%U"
    )
)
if "%RELEASE_URL%"=="" set "RELEASE_URL=https://studio.qiuxiaoce.com/downloads/"

set "CUR_VERSION=未知"
if exist "%ROOT%\VERSION" set /p CUR_VERSION=<"%ROOT%\VERSION"
echo 球小策 Studio 更新检查（当前版本：%CUR_VERSION%）

rem ---- 判断安装形态 ----
if not exist "%ROOT%\.git" goto :zip_mode
git rev-parse --is-inside-work-tree >nul 2>&1
if errorlevel 1 goto :zip_mode

rem Git 克隆安装时自动启用仓库内置 .githooks 防泄密预检钩子（未自定义 hooksPath 时生效）
if exist "%ROOT%\.githooks\pre-commit" (
    git -C "%ROOT%" config --local --get core.hooksPath >nul 2>&1 || git -C "%ROOT%" config --local core.hooksPath .githooks >nul 2>&1
)

rem ---- git 形态：先确认没有本地改动，避免升级把用户的修改冲掉 ----
set "DIRTY="
for /f "delims=" %%S in ('git status --porcelain') do set "DIRTY=1"
if defined DIRTY goto :dirty

echo git 工作树干净，执行 git pull --ff-only（只做快进合并，不产生合并提交）...
git pull --ff-only
if errorlevel 1 goto :pull_fail

set "CUR_VERSION=未知"
if exist "%ROOT%\VERSION" set /p CUR_VERSION=<"%ROOT%\VERSION"
echo 代码已更新，版本：%CUR_VERSION%

rem ---- 按依赖指纹重装后端依赖（requirements.txt 变了才装）----
if not exist "%VENVPY%" (
    echo 提示：未找到 server\.venv，请先运行一次 start.bat 完成依赖安装。
    goto :frontend
)

set "PYEXE="
for %%V in (3.13 3.12) do (
    if not defined PYEXE (
        py -%%V -c "import sys" >nul 2>&1 && set "PYEXE=py -%%V"
    )
)
if not defined PYEXE (
    python -c "import sys; raise SystemExit(0 if sys.version_info[:2] in ((3,12),(3,13)) else 1)" >nul 2>&1 && set "PYEXE=python"
)
if not defined PYEXE (
    echo 提示：未找到 Python 3.12 / 3.13，跳过依赖重装。请安装 Python 后运行 start.bat。
    goto :frontend
)
if not exist "%HELPER%" (
    echo 提示：缺少 scripts\launcher_check.py，跳过依赖重装（请重新下载完整发行包）。
    goto :frontend
)

set "PLAN_MODE="
set "REQ_FILE=%REQ%"
set "REQ_KEY="
set "FALLBACK_FILE="
set "FALLBACK_KEY="
set "UP_TO_DATE=0"
for /f "usebackq tokens=1,* delims==" %%A in (`%PYEXE% "%HELPER%" req-plan --root "%ROOT%" --hash-file "%HASHFILE%"`) do (
    if /i "%%A"=="MODE" set "PLAN_MODE=%%B"
    if /i "%%A"=="REQ_FILE" set "REQ_FILE=%%B"
    if /i "%%A"=="REQ_KEY" set "REQ_KEY=%%B"
    if /i "%%A"=="FALLBACK_FILE" set "FALLBACK_FILE=%%B"
    if /i "%%A"=="FALLBACK_KEY" set "FALLBACK_KEY=%%B"
    if /i "%%A"=="UP_TO_DATE" set "UP_TO_DATE=%%B"
)
if not defined REQ_KEY (
    echo 提示：无法计算统一依赖指纹，跳过依赖重装。
    goto :frontend
)

if "%UP_TO_DATE%"=="1" (
    echo 后端依赖无变化（指纹一致），跳过安装。
    goto :frontend
)

if /i "%PLAN_MODE%"=="core" (
    echo 轻量依赖清单有变化，重装纯 Python 轻量依赖（%REQ_FILE%）...
) else (
    echo 依赖清单有变化，重装后端依赖（首次约需 2~5 分钟，dsh 引擎运行时约 90MB）...
)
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
echo 后端依赖已更新。

:frontend
rem ---- 有 Node 就重建前端页面 ----
where node >nul 2>&1
if errorlevel 1 goto :no_node
where npm >nul 2>&1
if errorlevel 1 goto :no_node
echo 重建前端页面（本机有 Node.js，约需 1~3 分钟）...
pushd "%ROOT%\web"
call npm ci
if errorlevel 1 (popd & goto :build_fail)
call npm run build
if errorlevel 1 (popd & goto :build_fail)
popd
echo 前端页面已重建。
goto :done

:no_node
if not exist "%ROOT%\web\dist\index.html" (
    echo 提示：本机没有 Node.js 与 npm 且 web\dist 缺失，页面无法重建。
    echo 请下载发行版 zip（已含页面）：%RELEASE_URL%
) else (
    echo 提示：本机没有 Node.js 与 npm，沿用现有 web\dist 页面（未重建）。
)

:done
echo.
echo 更新完成：当前版本 %CUR_VERSION%
echo 下一步：关闭正在运行的服务窗口，重新双击 start.bat 让新版本生效。
echo 运行数据 data 目录与凭据 server\.env 未被本脚本读取或修改。
pause
endlocal & exit /b 0

rem ========================== 拒绝与失败出口 ==========================
:zip_mode
echo 当前目录不是 git 工作树（属于解压安装的发行版 zip）。
echo 请从发布页下载新版 zip，解压覆盖到当前目录，data 目录与 server\.env 不会被覆盖。
echo 发布页：%RELEASE_URL%
echo 操作步骤：
echo   1) 关闭正在运行的服务窗口；
echo   2) 下载 qiuxiaoce-studio-新版.zip，并用 sha256 校验文件核对完整性；
echo   3) 把 zip 内容解压覆盖到本目录（保留 data 目录与 server\.env 不动）；
echo   4) 重新双击 start.bat。
echo 本次未对任何文件做修改。
pause
endlocal & exit /b 0

:dirty
echo 检测到本地改动，已拒绝更新（避免 git pull 覆盖或冲突）。
echo 查看改动了什么：git status --short
echo 处理办法（任选其一，都需要你本人确认）：
echo   1) 提交修改后重新运行本脚本；
echo   2) git stash push -u 暂存后更新，完成后再 git stash pop；
echo   3) 确认改动无用后自行还原（这一步会丢弃改动，本脚本不会替你做）。
echo 不要用强制方式跳过本检查：可能丢失你的代码或配置。
pause
endlocal & exit /b 1

:pull_fail
echo.
echo git pull 失败：可能是本地与远端历史分叉或网络异常。请处理后再运行本脚本。
pause
endlocal & exit /b 1

:deps_fail
echo.
echo 后端依赖安装失败，请检查网络后重试；国内网络可先设置 PIP_INDEX_URL=%MIRROR%
pause
endlocal & exit /b 1

:build_fail
echo.
echo 前端构建失败。可先删掉 web\node_modules\.vite 缓存后重试，或改用发行版 zip：%RELEASE_URL%
pause
endlocal & exit /b 1

:install_deps
set "TARGET_REQ=%~1"
"%VENVPY%" -m pip install --disable-pip-version-check -r "%TARGET_REQ%"
if errorlevel 1 (
    echo 官方源安装失败，改用国内镜像重试一次：%MIRROR%
    "%VENVPY%" -m pip install --disable-pip-version-check -i "%MIRROR%" -r "%TARGET_REQ%"
    if errorlevel 1 exit /b 1
)
exit /b 0
