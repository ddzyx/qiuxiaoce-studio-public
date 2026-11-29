#!/usr/bin/env python3
"""球小策 Studio 启动预检辅助（跨平台，仅标准库）。

用途：被仓库根 start.sh / start.bat / update.sh / update.bat 调用，
承担「三个平台都要做、但 shell 与批处理写法差异极大」的那几件事，
避免 sh 与 bat 各写一套容易走样的实现。

职责：
1. probe       —— 探测端口：区分「本程序已在运行」「端口空闲」「被其他程序占用」；
2. wait-health —— 轮询 http://<host>:<port>/api/health，直到本程序就绪或超时；
3. open        —— 在图形环境下用系统默认浏览器打开工作台，无图形环境只打印地址
                  （Linux 用 xdg-open、macOS 用 open、Windows 用 start 等价调用）；
4. run-with-log—— 前台运行子进程，把输出同时写到控制台与日志文件（Windows 无 tee，
                  用它实现「日志同时落 data/logs/」）；
5. req-hash    —— 计算 server/requirements.txt 的 sha256（依赖指纹）；
6. log-path    —— 生成 data/logs/server-YYYYMMDD.log 路径并确保目录存在。

约定：
- 所有输出为简体中文：结论写 stdout，诊断写 stderr；
- 退出码稳定，供脚本按码分支：0 成功/本程序、1 失败、3 端口空闲、4 端口被其他程序占用；
- 除 open 会拉起浏览器、run-with-log 会写日志外不产生副作用，不访问外网，只连本机回环；
- 兼容 Python 3.8+：调用它的可能是用户机器上较老的系统 Python，不能用 3.9+ 语法糖。
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# 本程序在 /api/health 里自报的服务名：用它区分「自己已在跑」与「别人占了端口」
SERVICE_NAME = "qiuxiaoce-studio-server"

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_PORT_FREE = 3
EXIT_PORT_OTHER = 4


def say(message: str) -> None:
    """打印一行中文结论（stdout，立即刷新）。"""
    print(message, flush=True)


def warn(message: str) -> None:
    """打印一行中文诊断（stderr，立即刷新）。"""
    print(message, file=sys.stderr, flush=True)


def health_url(host: str, port: int) -> str:
    """拼出健康检查地址。host 为 0.0.0.0 之类通配地址时调用方应先换成回环。"""
    return f"http://{host}:{port}/api/health"


def fetch_health(host: str, port: int, timeout: float = 2.0) -> tuple:
    """请求 /api/health，返回 (http_status, service_name)。

    接口统一外壳为 {code, msg, data, ai_note, request_id}，服务名在 data.service；
    对旧版/裸返回也兼容（顶层 service）。失败一律返回 (None, None)，不抛异常。
    """
    try:
        with urllib.request.urlopen(health_url(host, port), timeout=timeout) as resp:
            status = resp.status
            raw = resp.read()
    except Exception:  # noqa: BLE001 — 探活失败就是「没就绪」，不该打断脚本
        return None, None
    import json

    try:
        payload = json.loads(raw.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return status, None
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, dict) and data.get("service"):
            return status, str(data["service"])
        if payload.get("service"):
            return status, str(payload["service"])
    return status, None


def port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    """TCP 探测端口是否有进程在监听。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def cmd_probe(args) -> int:
    """探测端口：本程序已在运行返回 0，空闲返回 3，被其他程序占用返回 4。"""
    status, service = fetch_health(args.host, args.port, timeout=args.timeout)
    if service == SERVICE_NAME:
        say(f"端口 {args.port} 上已在运行本程序（health {status}，service={service}）。")
        return EXIT_OK
    if port_open(args.host, args.port):
        say(f"端口 {args.port} 已被其他进程占用（不是本程序）。")
        return EXIT_PORT_OTHER
    say(f"端口 {args.port} 空闲。")
    return EXIT_PORT_FREE


def cmd_wait_health(args) -> int:
    """轮询健康检查，直到就绪（0）或超时（1）；--quiet 只保留最终结论。"""
    deadline = time.monotonic() + args.timeout
    attempt = 0
    while time.monotonic() < deadline:
        attempt += 1
        status, service = fetch_health(args.host, args.port, timeout=2.0)
        if status == 200 and service == SERVICE_NAME:
            say(f"健康检查通过（第 {attempt} 次探测）：http://{args.host}:{args.port}")
            return EXIT_OK
        if not getattr(args, "quiet", False):
            warn(f"等待服务就绪…（第 {attempt} 次，已用 {int(args.timeout - (deadline - time.monotonic()))} 秒）")
        time.sleep(1.0)
    warn(f"健康检查超时（{args.timeout} 秒）：http://{args.host}:{args.port}/api/health 未就绪。")
    return EXIT_FAIL


def _read_text_safe(path: Path) -> str:
    """安全读取文本文件（失败返回空串，兼容 Python 3.8+）。"""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _parse_os_release(raw_text: str) -> dict:
    """解析 Linux /etc/os-release 键值（不依赖 distro 三方库）。"""
    out = {}
    for line in (raw_text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def _normalize_arch(machine: str) -> str:
    """把各平台 platform.machine() 归一化为通用架构标识。"""
    m = (machine or "").strip().lower()
    if m in ("amd64", "x86_64", "x64"):
        return "x86_64"
    if m in ("arm64", "aarch64", "arm64v8"):
        return "arm64"
    if m in ("loongarch64", "loong64"):
        return "loongarch64"
    if m in ("riscv64",):
        return "riscv64"
    if m in ("i386", "i686", "x86"):
        return "x86"
    return m or "unknown"


def _glibc_tuple(ver: str) -> tuple:
    nums = [int(x) for x in re.findall(r"\d+", ver or "")[:2]]
    return (nums[0], nums[1]) if len(nums) >= 2 else (0, 0)


_DOMESTIC_DISTRO_IDS = (
    "uos",
    "uniontech",
    "kylin",
    "kylinos",
    "openkylin",
    "deepin",
    "openeuler",
    "anolis",
    "opencloudos",
    "loongnix",
    "neokylin",
)

_DOMESTIC_NAME_KW = ("统信", "麒麟", "uniontech", "uos", "kylin", "deepin", "openeuler", "loongnix", "anolis", "opencloud")


def detect_environment(
    repo_root: Path = None,
    *,
    _sys_platform: str = None,
    _machine: str = None,
    _os_release_text: str = None,
    _proc_version: str = None,
    _glibc: str = None,
) -> dict:
    """自动检测当前操作系统、WSL、国产 Linux 发行版、CPU 架构与依赖兼容模式。

    全部基于标准库（兼容 Python 3.8+），支持测试通过模拟入参覆盖全部平台分支。
    """
    plat = (_sys_platform or sys.platform).lower()
    arch = _normalize_arch(_machine or platform.machine())
    os_rel = {}
    proc_ver = _proc_version if _proc_version is not None else ""
    glibc_ver = ""

    if plat.startswith("linux"):
        raw_rel = _os_release_text if _os_release_text is not None else _read_text_safe(Path("/etc/os-release"))
        os_rel = _parse_os_release(raw_rel)
        if _proc_version is None:
            proc_ver = _read_text_safe(Path("/proc/version")) + " " + platform.release()
        if _glibc is not None:
            glibc_ver = _glibc
        else:
            try:
                libc_name, libc_v = platform.libc_ver()
                if "glibc" in (libc_name or "").lower():
                    glibc_ver = libc_v
            except Exception:  # noqa: BLE001
                glibc_ver = ""

    proc_low = proc_ver.lower()
    has_wsl_env = _proc_version is None and bool(os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"))
    is_wsl = bool(
        plat.startswith("linux")
        and (
            "microsoft" in proc_low
            or "wsl" in proc_low
            or has_wsl_env
        )
    )
    wsl_version = 2 if (is_wsl and ("wsl2" in proc_low or (_proc_version is None and bool(os.environ.get("WSL_INTEROP"))))) else (1 if is_wsl else 0)

    distro_id = (os_rel.get("ID") or "").strip().lower()
    distro_like = (os_rel.get("ID_LIKE") or "").strip().lower()
    distro_name = (os_rel.get("PRETTY_NAME") or os_rel.get("NAME") or "").strip()
    is_domestic_os = bool(
        plat.startswith("linux")
        and (
            distro_id in _DOMESTIC_DISTRO_IDS
            or any(k in distro_like for k in ("uos", "kylin", "deepin", "openeuler"))
            or any(k in distro_name.lower() for k in _DOMESTIC_NAME_KW)
        )
    )

    if plat == "win32":
        os_family = "windows"
        os_label = f"Windows ({arch})"
    elif plat == "darwin":
        os_family = "macos"
        chip = "Apple Silicon 芯片" if arch == "arm64" else "Intel 芯片"
        os_label = f"macOS ({chip} / {arch})"
    elif is_wsl:
        os_family = "wsl"
        os_label = f"Windows WSL{wsl_version} ({distro_name or distro_id or 'Linux'} / {arch})"
    elif is_domestic_os:
        os_family = "linux_cn"
        os_label = f"国产系统 · {distro_name or distro_id} ({arch})"
    elif plat.startswith("linux"):
        os_family = "linux"
        os_label = f"Linux · {distro_name or distro_id or 'Generic'} ({arch})"
    else:
        os_family = plat or "unknown"
        os_label = f"{plat} ({arch})"

    # dsh 二进制兼容性判断：Windows/macOS x86_64/arm64 与 Linux x86_64/arm64 (glibc >= 2.28)
    dsh_supported = True
    dsh_reason = "支持完整 dsh 深度研究引擎"
    if os_family == "windows" and arch not in ("x86_64", "arm64"):
        dsh_supported = False
        dsh_reason = f"Windows {arch} 架构暂不支持 dsh 二进制运行时，建议自动降级纯 Python 轻量模式"
    elif plat.startswith("linux"):
        if arch not in ("x86_64", "arm64"):
            dsh_supported = False
            dsh_reason = f"{arch} 架构暂无 dsh 预编译二进制，自动选用纯 Python 轻量模式（直出报告与数据复盘全可用）"
        elif glibc_ver and _glibc_tuple(glibc_ver) < (2, 28):
            dsh_supported = False
            dsh_reason = f"当前 glibc {glibc_ver} 低于 2.28，dsh 二进制可能无法运行，建议自动降级纯 Python 轻量模式"

    recommended_req_file = "server/requirements.txt" if dsh_supported else "server/requirements-core.txt"

    py_ver = ".".join(str(x) for x in sys.version_info[:3])
    py_ok = sys.version_info[:2] in ((3, 12), (3, 13))
    node_ver = ""
    if repo_root is not None or _sys_platform is None:
        node_bin = shutil.which("node")
        if node_bin:
            try:
                p = subprocess.run([node_bin, "-v"], capture_output=True, text=True, timeout=3)
                if p.returncode == 0:
                    node_ver = (p.stdout or "").strip()
            except Exception:  # noqa: BLE001
                pass
    git_ok = bool(shutil.which("git")) if _sys_platform is None else False

    pkg_mgr = ""
    if os_family == "windows":
        pkg_mgr = "winget" if shutil.which("winget") else ("py" if shutil.which("py") else "")
    elif os_family == "macos":
        pkg_mgr = "brew" if (shutil.which("brew") or Path("/opt/homebrew/bin/brew").exists()) else ""
    elif plat.startswith("linux"):
        for cand in ("apt-get", "dnf", "yum", "pacman", "zypper"):
            if shutil.which(cand):
                pkg_mgr = cand
                break

    hints = []
    if not py_ok:
        if os_family == "windows":
            hints.append("请安装 Python 3.12 或 3.13（勾选 Add python.exe to PATH）")
        elif os_family == "macos":
            hints.append("macOS 建议运行 brew install python@3.13（M 系列芯片位于 /opt/homebrew/bin）")
        elif os_family == "linux_cn":
            hints.append("国产系统自带 Python 若偏旧，可用包管理器或从源码/华为镜像安装 Python 3.12/3.13")
        else:
            hints.append("请使用系统包管理器安装 Python 3.12/3.13（Debian/Ubuntu 需同时装 python3-venv）")
    if is_wsl:
        hints.append("检测到 WSL 环境：启动后将自动尝试调用 Windows 浏览器打开，且请避免与 Windows 侧同时抢占 8620 端口")
    if not dsh_supported:
        hints.append(dsh_reason)
    if not node_ver:
        hints.append("未检测到 Node.js：若源码目录无 web/dist，请下载已构建页面的发行版 zip 直接运行")

    return {
        "os_family": os_family,
        "os_label": os_label,
        "distro_id": distro_id,
        "distro_name": distro_name,
        "is_wsl": is_wsl,
        "wsl_version": wsl_version,
        "is_domestic_os": is_domestic_os,
        "arch": arch,
        "glibc_version": glibc_ver,
        "python_version": py_ver,
        "python_ok": py_ok,
        "node_version": node_ver,
        "git_available": git_ok,
        "package_manager": pkg_mgr,
        "dsh_binary_supported": dsh_supported,
        "dsh_support_reason": dsh_reason,
        "recommended_req_file": recommended_req_file,
        "hints": hints,
    }


def _is_wsl_runtime() -> bool:
    """运行期快速判断当前是否处于 WSL。"""
    if not sys.platform.startswith("linux"):
        return False
    if os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"):
        return True
    return "microsoft" in _read_text_safe(Path("/proc/version")).lower()


def cmd_env_detect(args) -> int:
    """自动检测操作系统、WSL/国产发行版、CPU 架构与推荐依赖文件。"""
    root = Path(args.root).resolve() if getattr(args, "root", None) else Path(__file__).resolve().parents[1]
    info = detect_environment(root)
    if getattr(args, "json", False):
        say(json.dumps(info, ensure_ascii=False, indent=2))
        return EXIT_OK
    say(f"系统环境：{info['os_label']}")
    say(f"Python  ：{info['python_version']}（{'符合要求 3.12/3.13' if info['python_ok'] else '建议升级至 3.12/3.13'}）")
    say(f"推荐依赖：{info['recommended_req_file']}（{info['dsh_support_reason']}）")
    if info["hints"]:
        for h in info["hints"]:
            say(f"适配提示：{h}")
    return EXIT_OK


def cmd_open(args) -> int:
    """用系统默认浏览器打开工作台（兼容 Windows / macOS / WSL / 国产桌面 / 无图形环境）。"""
    url = f"http://{args.host}:{args.port}"
    if args.dry_run:
        say(f"工作台地址：{url}")
        return EXIT_OK
    if sys.platform == "win32":
        try:
            os.startfile(url)  # 等价于 cmd 的 start
            say(f"已在默认浏览器打开：{url}")
            return EXIT_OK
        except Exception as exc:  # noqa: BLE001
            warn(f"自动打开浏览器失败（{exc}），请手动访问：{url}")
            return EXIT_OK
    if sys.platform == "darwin":
        openers = [["open", url]]
    elif _is_wsl_runtime():
        # WSL 下优先唤起 Windows 主机默认浏览器，再回退 wslview
        openers = [
            ["cmd.exe", "/c", "start", "", url],
            ["wslview", url],
        ]
    else:
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            say("当前没有图形环境（无 DISPLAY/WAYLAND_DISPLAY），不打开浏览器。")
            say(f"请在同机浏览器或端口转发后访问：{url}")
            return EXIT_OK
        openers = [
            ["xdg-open", url],
            ["dde-open", url],
            ["gio", "open", url],
        ]
    for cmd in openers:
        if not shutil.which(cmd[0]):
            continue
        try:
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            say(f"已调用 {cmd[0]} 打开：{url}")
            return EXIT_OK
        except Exception:  # noqa: BLE001
            continue
    warn(f"未能自动唤起浏览器，请手动在浏览器访问：{url}")
    return EXIT_OK


def cmd_wait_and_open(args) -> int:
    """先等健康检查通过，再打开浏览器（start.bat 用它做后台收尾）。"""
    if cmd_wait_health(args) != EXIT_OK:
        warn("服务未在超时时间内就绪，未打开浏览器；请查看启动日志。")
        return EXIT_FAIL
    return cmd_open(args)


def cmd_run_with_log(args) -> int:
    """前台运行子进程，输出同时写控制台与日志文件，返回子进程退出码。

    为什么需要它：Windows 批处理没有 tee，直接重定向又会把输出从控制台拿走，
    用户在窗口里看不到任何启动过程。这里用 Python 逐行转发两边写。
    """
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        warn("错误：run-with-log 需要给出要执行的命令。")
        return EXIT_FAIL
    log_path = Path(args.log).expanduser()
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_file = log_path.open("a", encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        warn(f"警告：日志文件不可写（{exc}），只输出到控制台。")
        log_file = None
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    header = f"===== {stamp} 启动：{' '.join(command)} =====\n"
    if log_file:
        log_file.write(header)
        log_file.flush()
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    try:
        proc = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
        )
    except Exception as exc:  # noqa: BLE001
        warn(f"错误：无法启动子进程（{exc}）。")
        if log_file:
            log_file.close()
        return EXIT_FAIL
    return_code = EXIT_FAIL
    try:
        for line in proc.stdout:  # type: ignore[union-attr]
            sys.stdout.write(line)
            sys.stdout.flush()
            if log_file:
                log_file.write(line)
                log_file.flush()
    except KeyboardInterrupt:
        # 用户在窗口里按了 Ctrl+C：子进程也会收到同一事件并自行优雅退出
        pass
    finally:
        try:
            if proc.stdout is not None:
                proc.stdout.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            return_code = proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            warn("子进程未在 20 秒内退出，强制结束。")
            proc.terminate()
            try:
                return_code = proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                return_code = proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
            return_code = proc.wait()
        if log_file:
            log_file.write(f"===== 退出码 {return_code} =====\n")
            log_file.close()
    return return_code


def cmd_req_hash(args) -> int:
    """打印依赖文件（默认 server/requirements.txt）的 sha256 指纹。"""
    path = Path(args.file).expanduser()
    if not path.is_file():
        warn(f"错误：找不到依赖文件 {path}")
        return EXIT_FAIL
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    say(digest)
    return EXIT_OK


def resolve_req_plan(
    root: Path,
    hash_file: Path,
    *,
    force_full: bool = False,
    env_info: dict = None,
) -> dict:
    """统一计算四个启动/更新脚本的依赖选型、标准指纹与降级目标。

    规则（start.sh / update.sh / start.bat / update.bat 100% 共用）：
    1. 指纹格式统一为 `<文件名>:<sha256>`（如 `requirements.txt:<hex>` 或 `requirements-core.txt:<hex>`）；
    2. 平台检测推荐轻量模式，或当前已降级为轻量模式（.qxc-req-hash 记录了 requirements-core.txt）
       且未显式设 force_full 时，一律保持轻量模式，不再反复试装完整版；
    3. 仅当目标指纹与已有指纹精确一致时判定 up_to_date=True。
    """
    full_req = (root / "server" / "requirements.txt").resolve()
    core_req = (root / "server" / "requirements-core.txt").resolve()
    if not full_req.is_file():
        raise FileNotFoundError(f"缺少依赖清单：{full_req}")

    full_hash = hashlib.sha256(full_req.read_bytes()).hexdigest()
    full_key = f"{full_req.name}:{full_hash}"

    has_core = core_req.is_file()
    core_hash = hashlib.sha256(core_req.read_bytes()).hexdigest() if has_core else ""
    core_key = f"{core_req.name}:{core_hash}" if has_core else ""

    old_raw = _read_text_safe(hash_file).strip()
    prev_is_core = bool(
        has_core
        and (
            old_raw.startswith(f"{core_req.name}:")
            or (old_raw and old_raw == core_hash)
        )
    )

    info = env_info if isinstance(env_info, dict) else detect_environment(root)
    rec_rel = str(info.get("recommended_req_file") or "server/requirements.txt")

    if has_core and rec_rel == "server/requirements-core.txt":
        target_req, target_key, mode, reason = core_req, core_key, "core", "platform_recommended"
    elif has_core and prev_is_core and not force_full:
        target_req, target_key, mode, reason = core_req, core_key, "core", "keep_downgraded_core"
    else:
        target_req, target_key, mode, reason = full_req, full_key, "full", "default_full"

    fallback_file = str(core_req) if (mode == "full" and has_core) else ""
    fallback_key = core_key if (mode == "full" and has_core) else ""
    up_to_date = bool(old_raw and old_raw == target_key)
    return {
        "mode": mode,
        "reason": reason,
        "req_file": str(target_req),
        "req_name": target_req.name,
        "req_key": target_key,
        "fallback_file": fallback_file,
        "fallback_key": fallback_key,
        "up_to_date": up_to_date,
    }


def cmd_req_plan(args) -> int:
    """输出统一的依赖选型与指纹计划（支持 --json 与行式 kv，供 sh/bat 共用）。"""
    root = Path(args.root).expanduser().resolve()
    hash_file = Path(args.hash_file).expanduser()
    force_full = bool(args.force_full or (os.environ.get("QXC_FORCE_FULL_DEPS") or "").strip() in ("1", "true", "yes"))
    try:
        plan = resolve_req_plan(root, hash_file, force_full=force_full)
    except Exception as exc:  # noqa: BLE001
        warn(f"错误：无法计算依赖安装计划（{exc}）")
        return EXIT_FAIL
    if getattr(args, "json", False):
        say(json.dumps(plan, ensure_ascii=False))
        return EXIT_OK
    say(f"MODE={plan['mode']}")
    say(f"REASON={plan['reason']}")
    say(f"REQ_FILE={plan['req_file']}")
    say(f"REQ_NAME={plan['req_name']}")
    say(f"REQ_KEY={plan['req_key']}")
    say(f"FALLBACK_FILE={plan['fallback_file']}")
    say(f"FALLBACK_KEY={plan['fallback_key']}")
    say(f"UP_TO_DATE={'1' if plan['up_to_date'] else '0'}")
    return EXIT_OK


def cmd_log_path(args) -> int:
    """打印当天日志的绝对路径，并确保其父目录存在。"""
    data_dir = Path(args.data_dir).expanduser()
    log_dir = data_dir / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
    except Exception as exc:  # noqa: BLE001
        warn(f"错误：无法创建日志目录 {log_dir}（{exc}）")
        return EXIT_FAIL
    say(str(log_dir / f"server-{datetime.date.today():%Y%m%d}.log"))
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    """构造命令行解析器（子命令与启动脚本一一对应）。"""
    parser = argparse.ArgumentParser(
        description="球小策 Studio 启动预检辅助（只读、离线、仅标准库）。",
    )
    sub = parser.add_subparsers(dest="command_name", required=True)

    def add_host_port(p, timeout: float = None):
        p.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
        p.add_argument("--port", type=int, default=8620, help="端口（默认 8620）")
        if timeout is not None:
            p.add_argument("--timeout", type=float, default=timeout, help="探测超时秒数")

    probe = sub.add_parser("probe", help="探测端口：0 本程序 / 3 空闲 / 4 被其他程序占用")
    add_host_port(probe, timeout=2.0)
    probe.set_defaults(func=cmd_probe)

    wait = sub.add_parser("wait-health", help="轮询健康检查直到本程序就绪")
    add_host_port(wait)
    wait.add_argument("--timeout", type=float, default=60.0, help="最长等待秒数（默认 60）")
    wait.add_argument("--quiet", action="store_true", help="不打印每次探测的进度，只给结论")
    wait.set_defaults(func=cmd_wait_health)

    open_parser = sub.add_parser("open", help="打开工作台地址（无图形环境只打印地址）")
    add_host_port(open_parser)
    open_parser.add_argument("--dry-run", action="store_true", help="只打印地址，不调用浏览器")
    open_parser.set_defaults(func=cmd_open)

    both = sub.add_parser("wait-and-open", help="等待就绪后打开工作台")
    add_host_port(both)
    both.add_argument("--timeout", type=float, default=60.0, help="最长等待秒数（默认 60）")
    both.add_argument("--dry-run", action="store_true", help="只打印地址，不调用浏览器")
    both.add_argument("--quiet", action="store_true", help="不打印每次探测的进度，只给结论")
    both.set_defaults(func=cmd_wait_and_open)

    runner = sub.add_parser("run-with-log", help="前台运行命令，输出同写控制台与日志")
    runner.add_argument("--log", required=True, help="日志文件路径（追加写入）")
    runner.add_argument("command", nargs=argparse.REMAINDER, help="-- 之后是要执行的命令")
    runner.set_defaults(func=cmd_run_with_log)

    hasher = sub.add_parser("req-hash", help="打印依赖文件 sha256 指纹")
    hasher.add_argument("--file", required=True, help="依赖文件路径，如 server/requirements.txt")
    hasher.set_defaults(func=cmd_req_hash)

    req_plan = sub.add_parser("req-plan", help="计算统一依赖选型、标准指纹与降级目标")
    req_plan.add_argument("--root", required=True, help="项目根目录")
    req_plan.add_argument("--hash-file", required=True, help=".qxc-req-hash 文件路径")
    req_plan.add_argument("--force-full", action="store_true", help="忽略已降级轻量状态，强制尝试完整版")
    req_plan.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    req_plan.set_defaults(func=cmd_req_plan)

    log_path = sub.add_parser("log-path", help="打印当天日志路径并建好目录")
    log_path.add_argument("--data-dir", required=True, help="数据根目录，如 <仓库>/data")
    log_path.set_defaults(func=cmd_log_path)

    env_det = sub.add_parser("env-detect", help="自动检测操作系统、WSL/国产系统、架构与推荐依赖模式")
    env_det.add_argument("--root", default="", help="项目根目录（可选）")
    env_det.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    env_det.set_defaults(func=cmd_env_detect)
    return parser


def main(argv: list = None) -> int:
    """入口：按子命令分发，返回稳定退出码。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
