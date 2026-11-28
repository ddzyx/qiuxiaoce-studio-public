"""安全检查器反例：未跟踪文件、暂存blob、凭据分发阻断。"""
import os
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

AUDIT = Path(__file__).resolve().parents[2] / "scripts" / "security_audit.py"


def main():
    with tempfile.TemporaryDirectory(prefix="qxc-security-gate-") as name:
        root = Path(name)
        env = dict(os.environ, GIT_AUTHOR_NAME="test", GIT_AUTHOR_EMAIL="test@example.com",
                   GIT_COMMITTER_NAME="test", GIT_COMMITTER_EMAIL="test@example.com")

        def git(*args):
            subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True)

        def scan(*args):
            return subprocess.run([sys.executable, str(root / "scripts" / "security_audit.py"), *args], cwd=root,
                                  capture_output=True, text=True)

        git("init", "-q")
        audit = root / "scripts" / "security_audit.py"
        audit.parent.mkdir()
        audit.write_bytes(AUDIT.read_bytes())
        value = "sk-" + secrets.token_urlsafe(40)
        file = root / "candidate.py"
        file.write_text(f"API_KEY = '{value}'\n", encoding="utf-8")
        result = scan()
        assert result.returncode == 1 and value not in result.stdout + result.stderr
        git("add", "candidate.py")
        file.write_text("API_KEY = ''\n", encoding="utf-8")
        assert scan("--staged").returncode == 1
        git("add", "candidate.py")
        file.write_text(f"API_KEY = '{value}'\n", encoding="utf-8")
        assert scan("--staged").returncode == 0
        folder = root / "resources"
        folder.mkdir()
        (folder / ".env").write_text("QXC_LLM_API_KEY=\n", encoding="utf-8")
        result = scan("--tree", str(folder))
        assert result.returncode == 1 and value not in result.stdout + result.stderr
        (folder / ".env").unlink()
        (folder / "safe.txt").write_text("普通内容", encoding="utf-8")
        assert scan("--tree", str(folder)).returncode == 0
        print("凭据审计闸门：未跟踪/暂存真实blob/不回显/.env分发阻断 五类反例通过")


if __name__ == "__main__":
    main()
