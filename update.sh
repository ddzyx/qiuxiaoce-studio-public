#!/usr/bin/env bash
# 球小策 Studio 更新脚本（Linux / macOS）
#
# 用途：开源用户在已安装的目录里把球小策 Studio 升级到最新版本，一条命令完成；
#       分两种安装形态——git clone 的仓库（走 git pull）与发行版 zip 解压目录（给出 zip 指引）。
#
# 职责：
#   1. 判断当前目录是不是 git 工作树（.git/）；
#   2. git 形态：有本地改动就拒绝更新并说明怎么处理（不替你丢弃改动）；
#      干净时执行 git pull --ff-only，再按依赖指纹重装后端依赖、本机有 Node 时重建前端页面；
#   3. zip 形态：打印「下载新版 zip 解压覆盖」的指引与发布页地址（地址离线可读，不联网）；
#   4. 全程不碰运行数据 data/ 与凭据 server/.env*：既不读也不改，更不删除。
#
# 可选环境变量：
#   QXC_DATA_DIR  数据根目录（仅用于打印提示，不会被本脚本修改）
#
# 更新完成后需要重启服务（关闭旧窗口，重新运行 start.sh）才会生效。

set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT" || exit 1

HELPER="$ROOT/scripts/launcher_check.py"
VENV="$ROOT/server/.venv"
REQ="$ROOT/server/requirements.txt"
HASH_FILE="$VENV/.qxc-req-hash"
MIRROR="https://pypi.tuna.tsinghua.edu.cn/simple"

# 发布页地址：优先取 VERSION 同目录下可选的 RELEASE-URL 文件首行（离线可用，不联网），
# 没有该文件时用内置地址。
RELEASE_URL=""
if [ -f "$ROOT/RELEASE-URL" ]; then
  RELEASE_URL="$(head -n 1 "$ROOT/RELEASE-URL" 2>/dev/null | tr -d '\r')"
fi
[ -n "$RELEASE_URL" ] || RELEASE_URL="https://studio.qiuxiaoce.com/downloads/"

say() { printf '%s\n' "$*"; }
die() { printf '错误：%s\n' "$*" >&2; exit 1; }

current_version() {
  if [ -f "$ROOT/VERSION" ]; then
    head -n 1 "$ROOT/VERSION" | tr -d '\r'
  else
    echo "未知"
  fi
}

say "球小策 Studio 更新检查（当前版本：$(current_version)）"

# Git 克隆安装时自动启用仓库内置 .githooks 防泄密预检钩子（未自定义 hooksPath 时生效）
if [ -d "$ROOT/.git" ] && [ -d "$ROOT/.githooks" ] && command -v git >/dev/null 2>&1; then
  if [ -z "$(git -C "$ROOT" config --local --get core.hooksPath 2>/dev/null || true)" ]; then
    git -C "$ROOT" config --local core.hooksPath .githooks >/dev/null 2>&1 || true
  fi
fi

# ---- zip 形态：非 git 目录（含 .git 丢失、git 不可用）------------------------
if [ ! -d "$ROOT/.git" ] || ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  say "当前目录不是 git 工作树（属于解压安装的发行版 zip）。"
  say "请从发布页下载新版 zip，解压覆盖到当前目录，data/ 与 server/.env 不会被覆盖。"
  say "发布页：$RELEASE_URL"
  say "操作步骤："
  say "  1) 关闭正在运行的服务窗口；"
  say "  2) 下载 qiuxiaoce-studio-<版本>.zip，并用 sha256 校验文件核对完整性；"
  say "  3) 把 zip 内容解压覆盖到本目录（保留 data/ 与 server/.env 不动）；"
  say "  4) 重新运行 start.sh。"
  say "本次未对任何文件做修改。"
  exit 0
fi

# ---- git 形态：先确认没有本地改动，避免升级把用户的修改冲掉 ------------------
if [ -n "$(git status --porcelain 2>/dev/null)" ]; then
  say "检测到本地改动，已拒绝更新（避免 git pull 覆盖或冲突）。"
  say "查看改动了什么：git status --short"
  say "处理办法（任选其一，都需要你本人确认）："
  say "  1) 提交：git add <文件> && git commit -m \"说明\"，然后重新运行本脚本；"
  say "  2) 暂存后更新：git stash push -u，更新完成后再 git stash pop；"
  say "  3) 确认改动无用后自行还原（注意：这一步会丢弃改动，本脚本不会替你做）。"
  say "不要用强制方式跳过本检查：可能丢失你的代码或配置。"
  exit 1
fi

say "git 工作树干净，执行 git pull --ff-only（只做快进合并，不产生合并提交）…"
git pull --ff-only || die "git pull 失败：可能是本地与远端历史分叉或网络异常。请处理后再运行本脚本。"

say "代码已更新到：$(git rev-parse --short HEAD)（版本 $(current_version)）"

# ---- 按依赖指纹重装后端依赖（requirements.txt 变了才装）----------------------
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

if [ ! -x "$VENV/bin/python" ]; then
  say "提示：未找到 server/.venv，请先运行一次 start.sh 完成依赖安装。"
elif ! find_python; then
  say "提示：未找到 Python 3.12 / 3.13，跳过依赖重装。请安装 Python 后运行 start.sh。"
elif [ ! -f "$HELPER" ]; then
  say "提示：缺少 scripts/launcher_check.py，跳过依赖重装（请重新下载完整发行包）。"
else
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
  done < <("$PY" "$HELPER" req-plan --root "$ROOT" --hash-file "$HASH_FILE")

  install_update_deps() {
    local req_file="$1"
    if "$VENV/bin/python" -m pip install --disable-pip-version-check -r "$req_file"; then
      return 0
    fi
    say "官方源安装失败，改用国内镜像重试一次：$MIRROR"
    "$VENV/bin/python" -m pip install --disable-pip-version-check -i "$MIRROR" -r "$req_file"
  }

  if [ -z "$PLAN_REQ_KEY" ]; then
    say "提示：无法计算统一依赖指纹，跳过依赖重装。"
  elif [ "$PLAN_UP_TO_DATE" = "1" ]; then
    say "后端依赖无变化（指纹一致），跳过安装。"
  else
    if [ "$PLAN_MODE" = "core" ]; then
      say "轻量依赖清单有变化，重装纯 Python 轻量依赖（$PLAN_REQ_FILE）…"
    else
      say "依赖清单有变化，重装后端依赖（首次约需 2~5 分钟，dsh 引擎运行时约 90MB）…"
    fi
    FINAL_KEY="$PLAN_REQ_KEY"
    if ! install_update_deps "$PLAN_REQ_FILE"; then
      if [ -n "$PLAN_FALLBACK_FILE" ] && [ -f "$PLAN_FALLBACK_FILE" ]; then
        say "提示：完整版 dsh 二进制在当前系统安装失败，自动降级尝试纯 Python 轻量模式…"
        install_update_deps "$PLAN_FALLBACK_FILE" || die "后端依赖安装失败，请检查网络后重试。"
        FINAL_KEY="$PLAN_FALLBACK_KEY"
      else
        die "后端依赖安装失败，请检查网络后重试。"
      fi
    fi
    printf '%s\n' "$FINAL_KEY" > "$HASH_FILE" || die "写入依赖指纹失败：$HASH_FILE"
    say "后端依赖已更新。"
  fi
fi

# ---- 有 Node 就重建前端页面 -------------------------------------------------
if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
  say "重建前端页面（本机有 Node.js，约需 1~3 分钟）…"
  ( cd "$ROOT/web" && npm ci && npm run build ) \
    || die "前端构建失败。可先删掉 web/node_modules/.vite 缓存后重试，或改用发行版 zip。"
  say "前端页面已重建。"
else
  if [ -f "$ROOT/web/dist/index.html" ]; then
    say "提示：本机没有 Node.js / npm，沿用现有 web/dist 页面（未重建）。"
  else
    say "提示：本机没有 Node.js / npm 且 web/dist 缺失，页面无法重建。"
    say "请下载发行版 zip（已含页面）：$RELEASE_URL"
  fi
fi

say "更新完成：当前版本 $(current_version)，代码 $(git rev-parse --short HEAD)。"
say "下一步：关闭正在运行的服务窗口，重新运行 ./start.sh 让新版本生效。"
say "运行数据 data/ 与凭据 server/.env 未被本脚本读取或修改。"
