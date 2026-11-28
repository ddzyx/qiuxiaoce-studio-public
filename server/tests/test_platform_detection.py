"""多操作系统、WSL 与国产操作系统自动探测及依赖适配回归测试。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "server"
DATA_DIR = Path(tempfile.mkdtemp(prefix="qxc-platform-detect-"))
os.environ["QXC_DATA_DIR"] = str(DATA_DIR)
sys.path[:0] = [str(ROOT), str(SERVER), str(ROOT / "scripts")]

from _iso import isolate  # noqa: E402

isolate(DATA_DIR)

from fastapi.testclient import TestClient  # noqa: E402
import app.main as main_mod  # noqa: E402
import launcher_check  # noqa: E402

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def test_detect_variants() -> None:
    print("== 1. 各操作系统与国产/WSL 架构探测 ==")
    win = launcher_check.detect_environment(ROOT, _sys_platform="win32", _machine="AMD64")
    check(
        "Windows AMD64 识别为 windows / x86_64 且支持 dsh",
        win["os_family"] == "windows" and win["arch"] == "x86_64" and win["dsh_binary_supported"] is True,
        str(win),
    )

    mac = launcher_check.detect_environment(ROOT, _sys_platform="darwin", _machine="arm64")
    check(
        "macOS arm64 识别为 Apple Silicon 且支持 dsh",
        mac["os_family"] == "macos" and "Apple Silicon" in mac["os_label"] and mac["dsh_binary_supported"] is True,
        str(mac),
    )

    wsl = launcher_check.detect_environment(
        ROOT,
        _sys_platform="linux",
        _machine="x86_64",
        _os_release_text='NAME="Debian GNU/Linux"\nID=debian\n',
        _proc_version="Linux version 6.6.87.2-microsoft-standard-WSL2",
        _glibc="2.39",
    )
    check(
        "WSL2 识别为 wsl 且支持 dsh",
        wsl["os_family"] == "wsl" and wsl["is_wsl"] is True and wsl["dsh_binary_supported"] is True,
        str(wsl),
    )

    uos_x86 = launcher_check.detect_environment(
        ROOT,
        _sys_platform="linux",
        _machine="x86_64",
        _os_release_text='PRETTY_NAME="UnionTech OS Desktop 20"\nID=uos\n',
        _proc_version="Linux version 5.10.0-uos",
        _glibc="2.28",
    )
    check(
        "统信 UOS x86_64 (glibc 2.28) 识别为国产系统 linux_cn 且支持 dsh",
        uos_x86["os_family"] == "linux_cn" and uos_x86["is_domestic_os"] is True and uos_x86["dsh_binary_supported"] is True,
        str(uos_x86),
    )

    kylin_loong = launcher_check.detect_environment(
        ROOT,
        _sys_platform="linux",
        _machine="loongarch64",
        _os_release_text='PRETTY_NAME="Kylin Linux Desktop V10"\nID=kylin\n',
        _proc_version="Linux version 5.10.0-kylin",
        _glibc="2.28",
    )
    check(
        "银河麒麟 龙芯 loongarch64 自动切换 requirements-core.txt 纯 Python 模式",
        kylin_loong["os_family"] == "linux_cn"
        and kylin_loong["arch"] == "loongarch64"
        and kylin_loong["dsh_binary_supported"] is False
        and kylin_loong["recommended_req_file"] == "server/requirements-core.txt",
        str(kylin_loong),
    )

    old_glibc = launcher_check.detect_environment(
        ROOT,
        _sys_platform="linux",
        _machine="x86_64",
        _os_release_text='PRETTY_NAME="Kylin V4"\nID=kylin\n',
        _proc_version="Linux version 4.19.0",
        _glibc="2.23",
    )
    check(
        "老版本 glibc (<2.28) 自动降级为 requirements-core.txt",
        old_glibc["dsh_binary_supported"] is False and old_glibc["recommended_req_file"] == "server/requirements-core.txt",
        str(old_glibc),
    )


def test_requirements_core_sync() -> None:
    print("== 2. requirements-core.txt 与 requirements.txt 版本一致性 ==")
    full_lines = {
        ln.strip()
        for ln in (SERVER / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#") and not ln.strip().startswith("deepseek-harness-")
    }
    core_lines = {
        ln.strip()
        for ln in (SERVER / "requirements-core.txt").read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    }
    check("requirements-core.txt 包含全部非 dsh 钉死依赖且无 dsh", full_lines == core_lines, f"diff={full_lines ^ core_lines}")


def test_cli_and_wsl_open() -> None:
    print("== 3. env-detect CLI 与 WSL 浏览器打开 ==")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "launcher_check.py"), "env-detect", "--root", str(ROOT), "--json"],
        capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    data = json.loads(proc.stdout)
    check("env-detect --json CLI 正常返回完整字段", proc.returncode == 0 and "os_family" in data and "recommended_req_file" in data, proc.stdout[:120])

    # WSL 下 cmd_open 优先调用 cmd.exe
    class _Args:
        host = "127.0.0.1"
        port = 8620
        dry_run = False

    with mock.patch("launcher_check._is_wsl_runtime", return_value=True), \
         mock.patch("launcher_check.shutil.which", side_effect=lambda name: "/mnt/c/Windows/System32/cmd.exe" if name == "cmd.exe" else None), \
         mock.patch("launcher_check.subprocess.Popen") as m_popen:
        rc = launcher_check.cmd_open(_Args())
        called_cmd = m_popen.call_args[0][0] if m_popen.called else []
        check("WSL 环境自动调用 cmd.exe 拉起 Windows 默认浏览器", rc == 0 and called_cmd[:4] == ["cmd.exe", "/c", "start", ""], str(called_cmd))


def test_ai_context_platform() -> None:
    print("== 4. /api/system/ai-context 返回 platform ==")
    with TestClient(main_mod.app, base_url="http://127.0.0.1:8620") as client:
        r = client.get("/api/system/ai-context")
        d = r.json()["data"]
        plat = d.get("platform") or {}
        check("ai-context 包含非机密 platform 字段", r.status_code == 200 and bool(plat.get("os_family")) and bool(plat.get("arch")), str(plat))


def main() -> int:
    try:
        test_detect_variants()
        test_requirements_core_sync()
        test_cli_and_wsl_open()
        test_ai_context_platform()
    finally:
        import shutil
        shutil.rmtree(DATA_DIR, ignore_errors=True)
    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
