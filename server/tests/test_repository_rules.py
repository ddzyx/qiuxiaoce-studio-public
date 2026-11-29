"""公开AI入口与私人目录提交边界回归；临时仓库不触碰真实暂存区。"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main():
    with tempfile.TemporaryDirectory(prefix="qxc-rule-boundary-") as folder:
        repo = Path(folder)
        env = {**os.environ, "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.com",
               "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.com"}

        def git(*args):
            return subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)

        def hook(expected):
            result = subprocess.run(["sh", ".githooks/pre-commit"], cwd=repo, env=env,
                                    capture_output=True, text=True)
            assert (result.returncode == 0) == expected, result.stdout + result.stderr

        def pre_push(remote, url, expected):
            result = subprocess.run(["sh", ".githooks/pre-push", remote, url], cwd=repo, env=env,
                                    input="", capture_output=True, text=True)
            assert (result.returncode == 0) == expected, result.stdout + result.stderr

        git("init", "-q")
        for name in (".githooks/pre-commit", ".githooks/pre-push", "scripts/security_audit.py", "AGENTS.md", ".gitignore"):
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, path)
        # 使用当前虚拟环境，避免测试依赖系统 Python 配置。
        python = repo / "server/.venv/bin/python"
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
        git("add", "AGENTS.md", ".gitignore", ".githooks/pre-commit", ".githooks/pre-push",
            "scripts/security_audit.py")
        hook(True)
        git("commit", "-qm", "公开入口")
        print("通过：没有 .zcode 的新克隆可暂存公开 AGENTS.md 并通过钩子")

        for name in (".zcode/private.txt", ".dsh/private.txt", ".agents/private.txt", "local/private.txt", "data/private.txt", "docs/private.txt", "server/.env", "CODEBUDDY.md"):
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("私人测试文件\n", encoding="utf-8")
            git("add", "-f", name)
            hook(False)
            git("reset", "-q", "--", name)
            path.unlink()
        print("通过：强制暂存私人目录、真实环境文件和过期私人存档均被阻止")

        private = repo / ".zcode/private.txt"
        private.write_text("历史私人文件\n", encoding="utf-8")
        git("add", "-f", ".zcode/private.txt")
        git("-c", "core.hooksPath=/dev/null", "commit", "-qm", "测试旧跟踪项")
        git("rm", "--cached", ".zcode/private.txt")
        hook(True)
        assert private.exists()
        print("通过：停止跟踪旧私人文件时钩子放行，磁盘文件保留")

        pre_push("origin", "git@gitee.com:ddzyx/qiuxiaoce-studio.git", True)
        pre_push("public", "git@gitee.com:ddzyx/qiuxiaoce-studio-public.git", False)
        pre_push("upstream", "https://gitee.com/ddzyx/qiuxiaoce-studio-public.git", False)
        pre_push("github", "https://github.com/ddzyx/qiuxiaoce-studio-public.git", False)
        print("通过：开发仓直接推公开仓被 pre-push 拦截，推私有 origin 放行")

    public = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "local/rules/AGENTS-私有补充.md" in public
    assert "不能削弱" in public and "以后新增或修改" in public
    assert (ROOT / "CONTRIBUTING.md").is_file()
    assert subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", "AGENTS.md"]).returncode == 1
    print("通过：公开入口保留跟踪、私有可选读取与未来归类约束均存在")


if __name__ == "__main__":
    main()
