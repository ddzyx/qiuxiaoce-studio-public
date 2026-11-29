"""启动/更新链路离线自检（一条命令即可跑通，不联网、不需要真实服务）。

覆盖内容：
1. VERSION 单行且格式合法（发行包与更新脚本都靠它识别版本）；
2. start.sh / update.sh 通过 bash -n 语法检查；
3. start.bat / update.bat 含关键步骤：找 Python（py -3.13 / py -3.12 / python）、
   虚拟环境、依赖指纹、端口探测、健康检查、暂停提示；
4. start.sh / start.bat 支持 QXC_PORT 覆盖端口；
5. 四个脚本里没有针对 data/ 与 .env 的删除/覆盖命令，也没有 git 强制类操作；
6. scripts/launcher_check.py 的关键子命令可用（端口探测、依赖指纹、日志路径）；
7. scripts/build_release_zip.py 在临时目录对当前 HEAD 打包成功，产物含 VERSION、
   含 web/dist/index.html、无禁止路径，且 .sha256 与实际文件一致。

运行方式（与仓库既有测试一致）：
    cd server && QXC_DATA_DIR=$(mktemp -d) .venv/bin/python tests/test_launcher.py
"""
import hashlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
HELPER = SCRIPTS / "launcher_check.py"
BUILDER = SCRIPTS / "build_release_zip.py"
EXPECTED_VERSION = "1.0.3"

# 发行包里绝不允许出现的路径（凭据、运行数据、私有资料、依赖与构建杂物）
FORBIDDEN_DIRS = {"data", "local", "docs", ".dsh", ".zcode", ".agents", ".git", "node_modules",
                  ".venv", "__pycache__", "cloud", "src-tauri", ".githooks"}


def read_text(path: Path) -> str:
    """按 UTF-8 读取脚本内容，并断言没有 BOM（中文脚本被 BOM 破坏会显示乱码）。"""
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), f"{path.name} 带 BOM，需改为 UTF-8 无 BOM"
    return raw.decode("utf-8")


def test_version_file():
    """VERSION 必须单行、无 BOM、内容为约定的版本号。"""
    text = read_text(ROOT / "VERSION")
    lines = [line for line in text.splitlines() if line.strip()]
    assert len(lines) == 1, f"VERSION 必须只有一行，实际 {len(lines)} 行"
    assert lines[0] == EXPECTED_VERSION, f"VERSION 内容不符：{lines[0]!r}"
    assert re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.\-]+)?", lines[0]), lines[0]
    print("VERSION：单行且格式合法", lines[0])


def test_shell_syntax():
    """start.sh / update.sh 必须通过 bash -n（不执行，只校验语法）。"""
    bash = shutil.which("bash")
    assert bash, "缺少 bash，无法校验 shell 脚本语法"
    for name in ("start.sh", "update.sh"):
        path = ROOT / name
        assert path.is_file(), f"缺少 {name}"
        result = subprocess.run([bash, "-n", str(path)], capture_output=True, text=True)
        assert result.returncode == 0, f"{name} 语法错误：{result.stderr.strip()}"
    print("shell 语法：start.sh / update.sh 通过 bash -n")


def test_sh_key_steps():
    """start.sh 必须覆盖：Python 候选顺序、venv、依赖指纹、端口探测、健康检查、浏览器打开。"""
    text = read_text(ROOT / "start.sh")
    for token in ("python3.13", "python3.12", "python3", ".venv", ".qxc-req-hash",
                  "requirements.txt", "pip install", "tuna.tsinghua.edu.cn",
                  "probe --port", "wait-health", "QXC_PORT", "8620",
                  "web/dist/index.html", "npm ci", "npm run build",
                  "server/entry.py", "logs/server-"):
        assert token in text, f"start.sh 缺少关键步骤片段：{token}"
    assert "launcher_check.py" in text, "start.sh 应调用 scripts/launcher_check.py 做跨平台预检"
    assert text.startswith("#!/usr/bin/env bash\n"), "start.sh 需要 bash shebang"
    print("start.sh：关键步骤齐全")


def test_bat_key_steps():
    """start.bat / update.bat 必须含关键步骤（Windows 用户双击路径）。"""
    start = read_text(ROOT / "start.bat")
    for token in ("py -3.13", "py -3.12", "python", ".venv", ".qxc-req-hash",
                  "requirements.txt", "pip install", "tuna.tsinghua.edu.cn",
                  "probe --port", "wait-and-open", "QXC_PORT", "8620",
                  "web\\dist\\index.html", "npm ci", "npm run build",
                  "server\\entry.py", "pause", "chcp 65001"):
        assert token in start, f"start.bat 缺少关键步骤片段：{token}"
    assert "run-with-log" in start, "start.bat 应通过 launcher_check.py 的 run-with-log 同时写日志"

    update = read_text(ROOT / "update.bat")
    for token in ("git pull --ff-only", "git status --porcelain", ".qxc-req-hash",
                  "npm ci", "npm run build", "sha256", "pause"):
        assert token in update, f"update.bat 缺少关键步骤片段：{token}"

    helper = read_text(HELPER)
    for token in ("xdg-open", "startfile", "wait-health", "run-with-log"):
        assert token in helper, f"launcher_check.py 缺少关键实现：{token}"
    print("start.bat / update.bat：关键步骤齐全")


def test_update_scripts_scope():
    """更新脚本必须守住 data/ 与 server/.env：给出 zip 指引、不推送、不丢弃本地改动。"""
    sh = read_text(ROOT / "update.sh")
    for token in ("git pull --ff-only", "git status --porcelain", ".qxc-req-hash",
                  "sha256", "解压覆盖到当前目录", "不会被覆盖", "RELEASE_URL"):
        assert token in sh, f"update.sh 缺少关键片段：{token}"
    assert "git push" not in sh, "update.sh 不应推送远端"

    bat = read_text(ROOT / "update.bat")
    for token in ("解压覆盖到当前目录", "不会被覆盖", "RELEASE_URL"):
        assert token in bat, f"update.bat 缺少关键片段：{token}"
    assert "git push" not in bat, "update.bat 不应推送远端"
    print("update.sh / update.bat：更新口径与发布指引齐全")


def test_no_destructive_commands():
    """启动/更新脚本不得删除或覆盖 data/ 与 .env，也不得用 git 强制操作丢弃改动。"""
    dangerous = [
        (re.compile(r"\brm\b[^\n]*\bdata\b"), "出现针对 data 的删除命令"),
        (re.compile(r"\brm\b[^\n]*\.env\b"), "出现针对 .env 的删除命令"),
        (re.compile(r"(?<![0-9])>{1,2}\s*[^\s|&;]*\.env\b"), "出现覆盖 .env 的重定向"),
        (re.compile(r"\bgit\s+clean\b"), "出现 git clean"),
        (re.compile(r"\bgit\s+reset\s+--hard\b"), "出现 git reset --hard"),
        (re.compile(r"\bgit\s+checkout\s+--\s+\."), "出现 git checkout -- ."),
        (re.compile(r"\bgit\s+push\b"), "出现 git push"),
        (re.compile(r"\brm\s+-rf\s+[\"']?\$?\{?(ROOT|DATA_DIR)"), "出现删除仓库或数据根目录"),
    ]
    for name in ("start.sh", "start.bat", "update.sh", "update.bat"):
        text = read_text(ROOT / name)
        for pattern, reason in dangerous:
            match = pattern.search(text)
            assert not match, f"{name} {reason}：{match.group(0)[:80] if match else ''}"
    print("危险命令：四个脚本均未出现针对 data/ 与 .env 的删除或覆盖")


def test_helper_commands():
    """launcher_check.py：端口探测返回码、依赖指纹、日志路径三项离线可用。"""
    python = sys.executable
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        free_port = sock.getsockname()[1]
    probe = subprocess.run(
        [python, str(HELPER), "probe", "--port", str(free_port), "--host", "127.0.0.1"],
        capture_output=True, text=True,
    )
    assert probe.returncode == 3, f"空闲端口应返回 3，实际 {probe.returncode}：{probe.stdout}{probe.stderr}"

    expected = hashlib.sha256((ROOT / "server" / "requirements.txt").read_bytes()).hexdigest()
    hashed = subprocess.run(
        [python, str(HELPER), "req-hash", "--file", str(ROOT / "server" / "requirements.txt")],
        capture_output=True, text=True,
    )
    assert hashed.returncode == 0 and hashed.stdout.strip() == expected, hashed.stdout + hashed.stderr

    with tempfile.TemporaryDirectory(prefix="qxc-logpath-") as name:
        log = subprocess.run(
            [python, str(HELPER), "log-path", "--data-dir", name],
            capture_output=True, text=True,
        )
        assert log.returncode == 0, log.stderr
        log_file = Path(log.stdout.strip())
        assert log_file.parent.is_dir(), "log-path 应创建 logs 目录"
        assert re.fullmatch(r"server-\d{8}\.log", log_file.name), log_file.name
    with tempfile.TemporaryDirectory(prefix="qxc-reqplan-") as td:
        hfile = Path(td) / ".qxc-req-hash"
        plan1 = subprocess.run(
            [python, str(HELPER), "req-plan", "--root", str(ROOT), "--hash-file", str(hfile), "--json"],
            capture_output=True, text=True,
        )
        assert plan1.returncode == 0, plan1.stderr
        import json as _json
        p1 = _json.loads(plan1.stdout)
        assert p1["req_key"].startswith(p1["req_name"] + ":") and p1["up_to_date"] is False, p1

        # 模拟降级为轻量模式写入标准指纹后，再次运行 start/update 的 req-plan 必须保持 core 且 up_to_date=True
        if p1["fallback_key"]:
            hfile.write_text(p1["fallback_key"] + "\n", encoding="utf-8")
            plan2 = subprocess.run(
                [python, str(HELPER), "req-plan", "--root", str(ROOT), "--hash-file", str(hfile), "--json"],
                capture_output=True, text=True,
            )
            assert plan2.returncode == 0, plan2.stderr
            p2 = _json.loads(plan2.stdout)
            assert p2["mode"] == "core" and p2["reason"] == "keep_downgraded_core" and p2["up_to_date"] is True, p2
    print("launcher_check.py：端口探测 / 依赖指纹 / req-plan 降级保持 / 日志路径 通过")


def test_build_release_zip():
    """在临时目录对当前 HEAD 打包：校验防混版门禁、ref 版本一致性、无禁止路径与 sha256。"""
    python = sys.executable
    # 获取 HEAD 真实版本号，绝不允许把工作树版本贴到旧 ref 源码上
    head_ver_res = subprocess.run(
        ["git", "show", "HEAD:VERSION"], cwd=str(ROOT), capture_output=True, text=True,
    )
    assert head_ver_res.returncode == 0, head_ver_res.stderr
    head_version = head_ver_res.stdout.strip()

    dirty_res = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=no"], cwd=str(ROOT), capture_output=True, text=True,
    )
    with tempfile.TemporaryDirectory(prefix="qxc-release-test-") as out_dir:
        # 1. 若工作树存在未提交改动，严格模式（不带 --allow-worktree）必须直接阻断防止混版
        if dirty_res.stdout.strip():
            strict = subprocess.run(
                [python, str(BUILDER), "--ref", "HEAD", "--dist", "web/dist", "--out-dir", out_dir],
                capture_output=True, text=True,
            )
            assert strict.returncode != 0, "工作树有未提交改动时严格模式应拒绝打包，却意外通过"

        # 2. 本地测试加 --allow-worktree --dist web/dist 时，产出包版本号仍必须严格等于 HEAD:VERSION
        result = subprocess.run(
            [python, str(BUILDER), "--ref", "HEAD", "--dist", "web/dist", "--out-dir", out_dir, "--allow-worktree"],
            capture_output=True, text=True,
        )
        assert result.returncode == 0, f"发行包构建失败：\n{result.stdout}\n{result.stderr}"
        zips = list(Path(out_dir).glob("qiuxiaoce-studio-*.zip"))
        assert len(zips) == 1, f"应产出一个 zip，实际 {len(zips)}"
        zip_path = zips[0]
        assert zip_path.name == f"qiuxiaoce-studio-{head_version}.zip", (
            f"发行包名必须与 ref 版本一致（期望 {head_version}，实际 {zip_path.name}）"
        )

        checksum = zip_path.with_suffix(".zip.sha256")
        assert checksum.is_file(), "缺少 .sha256 校验文件"
        digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
        recorded = checksum.read_text(encoding="utf-8").split()
        assert recorded[0] == digest, "sha256 校验文件与实际文件不一致"
        assert recorded[1] == zip_path.name, recorded

        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
            assert "VERSION" in names, "发行包根层缺少 VERSION"
            assert zf.read("VERSION").decode("utf-8").strip() == head_version
            assert "web/dist/index.html" in names, "发行包缺少已构建页面"
            for required in ("start.sh", "start.bat", "update.sh", "update.bat"):
                assert required in names, f"发行包缺少 {required}"
            bad = []
            tauri_removed_in_worktree = not (ROOT / "src-tauri").exists()
            for name in names:
                parts = name.split("/")
                for part in parts[:-1]:
                    # 工作树已彻底删除 src-tauri/ 但尚未 commit 时，git archive HEAD 仍会带出旧历史目录
                    if part == "src-tauri" and tauri_removed_in_worktree:
                        continue
                    # 插件模板/夹具里的示例 data/ 与预构建 dist/ 以及前端数据工作区组件源码目录是刻意入库的
                    if part in FORBIDDEN_DIRS and not (
                        (part in ("data", "dist")
                         and name.startswith(("plugin-templates/", "server/tests/fixtures/plugins/")))
                        or (part == "data" and name.startswith("web/src/components/data/"))
                    ):
                        bad.append(name)
                        break
                filename = parts[-1]
                if filename.startswith(".env") and not filename.endswith(".example"):
                    bad.append(name)
            assert not bad, f"发行包含禁止路径：{bad[:5]}"
    print("发行包：HEAD 打包成功，含 VERSION 与页面，无禁止路径，sha256 一致")


def main():
    """按顺序跑完全部检查；任一断言失败即抛错退出非零。"""
    test_version_file()
    test_shell_syntax()
    test_sh_key_steps()
    test_bat_key_steps()
    test_update_scripts_scope()
    test_no_destructive_commands()
    test_helper_commands()
    test_build_release_zip()
    print("启动与更新链路自检：全部通过")


if __name__ == "__main__":
    main()
