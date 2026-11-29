#!/usr/bin/env bash
# 球小策 Studio 一键启动脚本（Linux / macOS）
#
# 用途：开源用户 git clone 或解压发行版 zip 之后，运行本脚本即可启动工作台；
#       不需要 Tauri 桌面壳、不需要安装包、不需要证书，服务只监听本机回环地址。
#
# 职责（按执行顺序）：
#   1. 定位 Python 3.12 / 3.13（依次尝试 python3.13、python3.12、python3）；
#      找不到时打印中文说明与官方下载地址后退出，绝不自动安装；
#   2. 首次创建 server/.venv 并安装 server/requirements.txt；依赖指纹
#      （requirements.txt 的 sha256，记在 server/.venv/.qxc-req-hash）变化时自动重装；
#      默认走 PyPI 官方源，失败自动换清华镜像重试一次；
#   3. web/dist/index.html 缺失时：本机有 node/npm 就先构建界面，没有就提示改用发行版 zip 并退出；
#   4. 端口被占用时先问 /api/health：是本程序就直接打开浏览器退出 0，否则说明占用并退出非零；
#   5. 前台运行 server/entry.py（含内嵌足球数据 MCP），健康检查通过后打开浏览器，
#      日志同时写 <数据根>/logs/server-YYYYMMDD.log；Ctrl+C 或关闭窗口即停止。
#
# 可选环境变量：
#   QXC_PORT      覆盖端口，默认 8620（端口被占用时可换，例如 QXC_PORT=8630 ./start.sh）
#   QXC_HOST      覆盖监听地址，默认 127.0.0.1（不要改成 0.0.0.0，否则会把本机服务暴露到局域网）
#   QXC_DATA_DIR  覆盖数据根目录，默认仓库根 data/
#
# 本脚本不会创建、修改或删除 server/.env（模型密钥由用户在界面填写或自行配置）。

set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT" || exit 1

PORT="${QXC_PORT:-8620}"
HOST="${QXC_HOST:-127.0.0.1}"
DATA_DIR="${QXC_DATA_DIR:-$ROOT/data}"
HELPER="$ROOT/scripts/launcher_check.py"
VENV="$ROOT/server/.venv"
REQ="$ROOT/server/requirements.txt"
REQ_CORE="$ROOT/server/requirements-core.txt"
HASH_FILE="$VENV/.qxc-req-hash"
MIRROR="https://pypi.tuna.tsinghua.edu.cn/simple"

# macOS Apple Silicon (Homebrew 默认 /opt/homebrew/bin) 与 Intel (/usr/local/bin) 路径自动补全
if [ "$(uname -s 2>/dev/null || true)" = "Darwin" ]; then
  for _p in /opt/homebrew/bin /usr/local/bin; do
    [ -d "$_p" ] && case ":$PATH:" in *":$_p:"*) ;; *) PATH="$_p:$PATH" ;; esac
  done
  export PATH
fi

# 发布页地址：优先取 VERSION 同目录下可选的 RELEASE-URL 文件首行（离线可用，不联网），
# 没有该文件时用内置地址。
RELEASE_URL=""
if [ -f "$ROOT/RELEASE-URL" ]; then
  RELEASE_URL="$(head -n 1 "$ROOT/RELEASE-URL" 2>/dev/null | tr -d '\r')"
fi
[ -n "$RELEASE_URL" ] || RELEASE_URL="https://studio.qiuxiaoce.com/downloads/"

# 探测与打开浏览器都用回环地址（把监听地址设成 0.0.0.0 时浏览器不该访问通配地址）
PROBE_HOST="$HOST"
case "$HOST" in
  ""|0.0.0.0|::|"[::]") PROBE_HOST="127.0.0.1" ;;
esac

say() { printf '%s\n' "$*"; }
show_rescue() {
  [ -f "$ROOT/rescue.html" ] || return 0
  say "提示：可直接在浏览器打开零依赖离线急救页（无需 Python/Node）：$ROOT/rescue.html"
  say "      一键复制脱敏求救指令给 WorkBuddy / 豆包工作台 / 千问工作台 / Codex 协助排查。"
  [ "${QXC_NO_BROWSER:-0}" = "1" ] && return 0
  if grep -qi "microsoft" /proc/version 2>/dev/null && command -v cmd.exe >/dev/null 2>&1; then
    local win_path=""
    if command -v wslpath >/dev/null 2>&1; then
      win_path="$(wslpath -w "$ROOT/rescue.html" 2>/dev/null || true)"
    fi
    [ -n "$win_path" ] && cmd.exe /c start "" "$win_path" >/dev/null 2>&1 || true
  elif [ "$(uname -s 2>/dev/null || true)" = "Darwin" ] && command -v open >/dev/null 2>&1; then
    open "$ROOT/rescue.html" >/dev/null 2>&1 || true
  elif [ -n "${DISPLAY:-}" ] && command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$ROOT/rescue.html" >/dev/null 2>&1 || true
  fi
}
die() { printf '错误：%s\n' "$*" >&2; show_rescue; exit 1; }

[ -f "$HELPER" ] || die "缺少 scripts/launcher_check.py，安装包不完整，请重新下载。"

# Git 克隆安装时自动启用仓库内置 .githooks 防泄密预检钩子（未自定义 hooksPath 时生效）
if [ -d "$ROOT/.git" ] && [ -d "$ROOT/.githooks" ] && command -v git >/dev/null 2>&1; then
  if [ -z "$(git -C "$ROOT" config --local --get core.hooksPath 2>/dev/null || true)" ]; then
    git -C "$ROOT" config --local core.hooksPath .githooks >/dev/null 2>&1 || true
  fi
fi

run_helper() { "$PY" "$HELPER" "$@"; }

# ---- 1. 定位 Python（只认 3.12 / 3.13，缺失不自动安装）----------------------
PY=""
find_python() {
  local cand
  for cand in python3.13 python3.12 python3 python; do
    command -v "$cand" >/dev/null 2>&1 || continue
    if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] in ((3, 12), (3, 13)) else 1)' >/dev/null 2>&1; then
      PY="$cand"
      return 0
    fi
  done
  return 1
}

if ! find_python; then
  say "未找到 Python 3.12 或 3.13，无法启动球小策 Studio。"
  say "本项目需要 Python 3.12 或 3.13（3.11 及以下不支持）；本脚本不会替你安装系统软件。"
  UNAME_S="$(uname -s 2>/dev/null || true)"
  if [ "$UNAME_S" = "Darwin" ]; then
    say "检测到 macOS：推荐运行 brew install python@3.13（或到 https://www.python.org/downloads/macos/ 安装）"
  elif grep -qi "microsoft" /proc/version 2>/dev/null; then
    say "检测到 Windows WSL：请在 WSL 内运行 sudo apt update && sudo apt install -y python3.13 python3.13-venv（或改在 Windows 双击 start.bat）"
  elif [ -f /etc/os-release ] && grep -qiE "uos|uniontech|kylin|deepin|openeuler" /etc/os-release 2>/dev/null; then
    say "检测到国产操作系统（$(grep -m1 '^PRETTY_NAME=' /etc/os-release | cut -d= -f2- | tr -d '"')）："
    say "  系统自带 Python 若版本低于 3.12，请通过软件商店/包管理器（apt 或 dnf）安装 python3.12/3.13，或从华为镜像源码编译：https://mirrors.huaweicloud.com/python/"
  else
    say "请按你的系统安装 Python 后重新运行本脚本："
    say "  macOS ：brew install python@3.13 或 https://www.python.org/downloads/macos/"
    say "  Linux ：sudo apt install python3.13 python3.13-venv（Debian/Ubuntu）或 dnf install python3.12（RHEL/openEuler）"
    say "  国内镜像：https://mirrors.huaweicloud.com/python/"
  fi
  show_rescue
  exit 1
fi
say "使用 Python：$(command -v "$PY")（$("$PY" -V 2>&1)）"

# ---- 1.5 自动检测操作系统、架构、WSL/国产发行版与依赖兼容模式 -------------
# ---- 1.5 自动检测操作系统与架构，并用统一 req-plan 决定依赖清单与指纹 ----
run_helper env-detect --root "$ROOT" || true

# ---- 2. 虚拟环境与依赖（指纹变化才重装；四脚本统一 <文件名>:<sha256>）--------
if [ ! -x "$VENV/bin/python" ]; then
  say "首次启动：创建虚拟环境 server/.venv …"
  "$PY" -m venv "$VENV" || die "创建虚拟环境失败。Debian/Ubuntu/统信/麒麟系可先安装 venv 模块：sudo apt install python3-venv"
fi
VENV_PY="$VENV/bin/python"

install_deps() {
  local req_file="$1"
  say "安装后端依赖（$req_file）…"
  if "$VENV_PY" -m pip install --disable-pip-version-check -r "$req_file"; then
    return 0
  fi
  say "官方源安装失败，改用国内镜像重试一次：$MIRROR"
  "$VENV_PY" -m pip install --disable-pip-version-check -i "$MIRROR" -r "$req_file"
}

PLAN_MODE=""
PLAN_REASON=""
PLAN_REQ_FILE="$REQ"
PLAN_REQ_KEY=""
PLAN_FALLBACK_FILE=""
PLAN_FALLBACK_KEY=""
PLAN_UP_TO_DATE="0"
while IFS='=' read -r k v; do
  case "$k" in
    MODE) PLAN_MODE="$v" ;;
    REASON) PLAN_REASON="$v" ;;
    REQ_FILE) PLAN_REQ_FILE="$v" ;;
    REQ_KEY) PLAN_REQ_KEY="$v" ;;
    FALLBACK_FILE) PLAN_FALLBACK_FILE="$v" ;;
    FALLBACK_KEY) PLAN_FALLBACK_KEY="$v" ;;
    UP_TO_DATE) PLAN_UP_TO_DATE="$v" ;;
  esac
done < <(run_helper req-plan --root "$ROOT" --hash-file "$HASH_FILE")
[ -n "$PLAN_REQ_KEY" ] || die "无法计算统一依赖指纹（req-plan）：$REQ"

if [ "$PLAN_MODE" = "core" ]; then
  if [ "$PLAN_REASON" = "keep_downgraded_core" ]; then
    say "检测到当前环境已启用纯 Python 轻量模式，沿用轻量依赖清单（如需强切完整版可设 QXC_FORCE_FULL_DEPS=1）。"
  else
    say "已自动切换纯 Python 轻量依赖清单（适配当前架构/系统，支持直出报告与数据复盘全部核心功能）。"
  fi
fi

if [ "$PLAN_UP_TO_DATE" != "1" ]; then
  FINAL_KEY="$PLAN_REQ_KEY"
  if ! install_deps "$PLAN_REQ_FILE"; then
    if [ -n "$PLAN_FALLBACK_FILE" ] && [ -f "$PLAN_FALLBACK_FILE" ]; then
      say "提示：完整版 dsh 二进制在当前系统安装失败，自动降级尝试纯 Python 轻量模式（直出报告/数据导入/复盘校准全部可用）…"
      install_deps "$PLAN_FALLBACK_FILE" || die "后端依赖安装失败，请检查网络后重试（国内网络可先 export PIP_INDEX_URL=$MIRROR）。"
      FINAL_KEY="$PLAN_FALLBACK_KEY"
    else
      die "后端依赖安装失败，请检查网络后重试（国内网络可先 export PIP_INDEX_URL=$MIRROR）。"
    fi
  fi
  printf '%s\n' "$FINAL_KEY" > "$HASH_FILE" || die "写入依赖指纹失败：$HASH_FILE"
  say "后端依赖就绪。"
else
  say "后端依赖已是最新（指纹未变），跳过安装。"
fi

# ---- 3. 前端页面（web/dist 缺失时才构建）----------------------------------
if [ ! -f "$ROOT/web/dist/index.html" ]; then
  if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
    say "未找到构建好的页面（web/dist），本机有 Node.js，开始构建（首次约需 1~3 分钟）…"
    ( cd "$ROOT/web" && npm ci && npm run build ) \
      || die "前端构建失败。可先清缓存重试（删掉 web/node_modules/.vite 再跑一次），或直接下载已含页面的发行版 zip：$RELEASE_URL"
  else
    say "未找到构建好的页面（web/dist），且本机没有 Node.js / npm，无法现场构建页面。"
    say "请下载发行版 zip（已含页面）：$RELEASE_URL"
    say "解压后运行本脚本即可，发行版 zip 不需要 Node.js。"
    exit 1
  fi
fi

# ---- 4. 端口占用判定（先问 /api/health，是本程序就只打开浏览器）-------------
say "检查端口 ${PORT} …"
run_helper probe --port "$PORT" --host "$PROBE_HOST"
PROBE_RC=$?
case "$PROBE_RC" in
  0)
    say "球小策 Studio 已在运行，直接打开浏览器：http://${PROBE_HOST}:${PORT}"
    run_helper open --port "$PORT" --host "$PROBE_HOST" || true
    exit 0
    ;;
  3)
    : # 端口空闲，继续启动
    ;;
  4)
    say "端口 ${PORT} 已被其他程序占用，球小策 Studio 无法启动（健康检查不像本程序）。"
    say "查看占用者：ss -tlnp | grep ':${PORT}'（macOS：lsof -nP -iTCP:${PORT} -sTCP:LISTEN）"
    say "处理办法：停掉占用该端口的程序，或换端口启动，例如 QXC_PORT=8630 ./start.sh"
    show_rescue
    exit 1
    ;;
  *)
    die "端口探测失败（退出码 ${PROBE_RC}）。"
    ;;
esac

# ---- 5. 前台启动 + 日志 + 健康检查通过后开浏览器 ---------------------------
LOG_FILE="$(run_helper log-path --data-dir "$DATA_DIR")" || die "无法准备日志目录：$DATA_DIR/logs"
export PYTHONUNBUFFERED=1

say "启动球小策 Studio：http://${PROBE_HOST}:${PORT}"
say "日志同时写入：$LOG_FILE"
say "停止服务：在本窗口按 Ctrl+C，或直接关闭窗口。"

WATCH_PID=""
cleanup() {
  if [ -n "$WATCH_PID" ]; then
    kill "$WATCH_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

# 后台等健康检查通过再开浏览器：主进程占前台，Ctrl+C 直接作用在服务进程上
(
  if run_helper wait-health --port "$PORT" --host "$PROBE_HOST" --timeout 60 --quiet; then
    run_helper open --port "$PORT" --host "$PROBE_HOST"
  else
    say "提示：60 秒内健康检查未通过，未自动打开浏览器，请查看上面的启动日志。"
  fi
) &
WATCH_PID=$!

"$VENV_PY" "$ROOT/server/entry.py" 2>&1 | tee -a "$LOG_FILE"
ENTRY_RC="${PIPESTATUS[0]}"

if [ "$ENTRY_RC" -ne 0 ]; then
  say "服务已退出（退出码 ${ENTRY_RC}）。排障线索见日志：$LOG_FILE"
  show_rescue
fi
exit "$ENTRY_RC"
