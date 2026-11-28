# -*- mode: python ; coding: utf-8 -*-
"""球小策工作台后端 PyInstaller 打包配置（onedir，禁 onefile）。

禁止 onefile 的原因：dsh 运行时是 ~275MB 的单文件 Node 可执行体，
onefile 每次启动都要解压到临时目录（启动分钟级 + 双倍磁盘 + 执行位风险）。

冻结布局约定（entry.py 与 app.config 依赖，勿随意改动）：
  <appdir>/qxc-server.exe          主程序（entry.py）
  <appdir>/_internal/app/...       Python 包（config.STUDIO_ROOT = _internal）
  _internal/web/dist               前端构建产物（单端口静态托管）
  _internal/engine-assets          内置资产（skills/patches/rules/隐私/演示包）
  _internal/mcp-football/*.py      内嵌 MCP（entry 以 importlib 从数据文件加载）
  _internal/judgments/schema.sql   判断库 schema（模块位置公式定位）
  _internal/ledger/schema.sql      账本 schema
"""
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# SPECPATH = spec 文件所在目录（server/）；模块搜索必须同时含仓库根
# （judgments/ledger 在仓库根）与 server/（app 包），不依赖构建时 CWD
import os

REPO_ROOT = os.path.dirname(SPECPATH)
pathex = [SPECPATH, REPO_ROOT]

datas = [
    ("../web/dist", "web/dist"),

    ("../mcp-football/server.py", "mcp-football"),
    ("../mcp-football/qxc_cloud.py", "mcp-football"),
    ("../judgments/schema.sql", "judgments"),
    ("../ledger/schema.sql", "ledger"),
    # 凭据契约：qxc_credentials 运行时必读（只有键名，无值）
    ("../config/env-contract.json", "config"),
]
# dsh 运行时：~275MB Node 二进制 + ripgrep 兄弟文件 + 平台清单 json（SDK 靠
# __file__ 相对定位并强制校验 -rg 兄弟文件存在，必须整体落盘为数据文件）
# 仅打包 Git 跟踪的内置资产：个人 Skill/角色/隐私状态/.env 永不进入安装包。
import subprocess

if os.path.isdir(os.path.join(REPO_ROOT, ".git")):
    tracked = subprocess.check_output(["git", "-C", REPO_ROOT, "ls-files", "-z", "engine-assets"]).decode("utf-8").split("\0")
else:
    # Windows 源码导出不复制 .git，白名单由源仓索引生成而非枚举本机文件。
    import json

    with open(os.path.join(REPO_ROOT, "build-asset-manifest.json"), encoding="utf-8") as stream:
        tracked = json.load(stream)
    if not isinstance(tracked, list) or not tracked:
        raise RuntimeError("缺少安装资源白名单，禁止打包")
for name in tracked:
    if not name:
        continue
    if not isinstance(name, str) or not name.startswith("engine-assets/") or ".." in name.split("/"):
        raise RuntimeError("安装资源白名单路径非法")
    source = os.path.join(REPO_ROOT, name)
    if not os.path.isfile(source):
        raise RuntimeError("安装资源白名单文件缺失")
    if os.path.islink(source):
        raise RuntimeError("安装资产不能包含符号链接")
    datas.append((source, os.path.dirname(name)))
datas += collect_data_files("deepseek_harness_runtime")

hiddenimports = [
    # entry 经 importlib 动态加载，静态分析不可见：判断库 / 账本 / 内嵌 MCP 全链
    "judgments.store",
    "ledger.sync",
    "qxc_cloud",
    "qxc_credentials",
    # uvicorn 程序化启动的动态导入面（官方推荐显式列出）
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
] + collect_submodules("fastmcp")

a = Analysis(
    ["entry.py"],
    pathex=pathex,
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        "pymysql",  # 仅构建期生成演示包用，运行时零依赖（requirements 注释明示）
        "tkinter",
        "pytest",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="qxc-server",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,  # 保留控制台便于排障；桌面壳以 CREATE_NO_WINDOW 拉起，不会闪黑框
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="qxc-server",
)
