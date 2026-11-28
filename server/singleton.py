"""球小策 AI 工作台后端单实例启动器（项目规范：禁止 PM2，前台运行）。

用法：
    python singleton.py          # 启动（前台，uvicorn --reload 热更新）
    python singleton.py status   # 查看实例状态
    python singleton.py stop     # 停止运行中的实例

三重验证防重复启动：PID 文件 + 端口健康探测 + 进程存活检查；
自动清理孤立 PID 文件与僵死记录。跨平台（Windows/Linux/macOS）。
"""
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(SERVER_DIR.parent))

# 唯一凭据入口：只把 A 类非机密配置载入环境（子进程经环境继承）；机密键由业务代码按需读文件
import qxc_credentials  # noqa: E402

qxc_credentials.load_into_environ()

from app.config import HOST, PORT, PID_FILE  # noqa: E402

def _venv_python(base: Path) -> Path:
    """给定虚拟环境目录，返回其解释器路径（跨平台）。"""
    return base / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


# 解释器优先级：server/.venv（README 约定）→ 仓库根 .venv（主仓遗留布局）→ 当前解释器。
# 历史上只认仓库根 .venv，与 README 的安装位置不符，新克隆的仓库会静默退回 sys.executable。
VENV_PYTHON = next(
    (p for p in (_venv_python(SERVER_DIR / ".venv"), _venv_python(SERVER_DIR.parent / ".venv")) if p.exists()),
    None,
)
PYTHON = str(VENV_PYTHON) if VENV_PYTHON else sys.executable


def _read_pid() -> int | None:
    """读取 PID 文件；不存在或内容非法返回 None。"""
    try:
        return int(PID_FILE.read_text(encoding="utf-8").strip())
    except (FileNotFoundError, ValueError):
        return None


def _pid_alive(pid: int) -> bool:
    """进程存活检查：os.kill(pid, 0) 跨平台探活（Windows 走 OpenProcess 语义）。"""
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _port_open() -> bool:
    """端口探测：仅判断监听是否存在，不代表服务健康。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((HOST, PORT)) == 0


def _health_ok() -> bool:
    """健康探测：请求 /api/health，验证响应的是本服务而非僵尸端口占用者。"""
    try:
        with urllib.request.urlopen(f"http://{HOST}:{PORT}/api/health", timeout=2) as resp:
            return resp.status == 200 and b"qiuxiaoce-studio-server" in resp.read()
    except Exception:
        return False


def status() -> int:
    """输出实例状态：PID/进程存活/端口/健康四元组。"""
    pid = _read_pid()
    alive = _pid_alive(pid) if pid else False
    print(f"PID 文件   : {pid or '无'}")
    print(f"进程存活   : {'是' if alive else '否'}")
    print(f"端口 {PORT} : {'已监听' if _port_open() else '空闲'}")
    print(f"健康检查   : {'通过' if _health_ok() else '未通过'}")
    return 0


def stop() -> int:
    """停止实例：优先按 PID 文件终止，回退扫描端口占用进程。"""
    pid = _read_pid()
    if not pid:
        print("无 PID 文件，实例未在运行（或未由 singleton 启动）。")
        return 0
    if not _pid_alive(pid):
        print(f"进程 {pid} 已不存在，清理孤立 PID 文件。")
        PID_FILE.unlink(missing_ok=True)
        return 0
    print(f"正在停止进程 {pid} ...")
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        # uvicorn --reload 下 PID 是 reloader 父进程，真正监听端口的是其子 worker。
        # 只给父进程发 SIGTERM 时子进程可能变孤儿继续占端口，故按进程组终止
        # （start() 用 start_new_session=True，子进程组 pgid == pid）。
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except ProcessLookupError:
            pass
        except OSError:
            os.kill(pid, signal.SIGTERM)
    for _ in range(20):
        if not _pid_alive(pid):
            break
        time.sleep(0.5)
    PID_FILE.unlink(missing_ok=True)
    print("已停止。" if not _pid_alive(pid) else "警告：进程未在 10 秒内退出。")
    return 0


def start() -> int:
    """启动实例：三重验证后前台拉起 uvicorn（--reload 热更新）。"""
    pid = _read_pid()
    if pid and _pid_alive(pid):
        if _health_ok():
            print(f"实例已在运行（PID {pid}），http://{HOST}:{PORT} 健康。无需重复启动。")
            return 0
        print(f"PID {pid} 存活但健康检查未通过，可能正在启动或异常。")
        print("请稍后用 status 复查，或先 stop 再启动。")
        return 1
    if pid:
        print(f"清理孤立 PID 文件（进程 {pid} 已退出）。")
        PID_FILE.unlink(missing_ok=True)
    if _port_open():
        print(f"错误：端口 {PORT} 被其他进程占用（无 PID 记录）。请先释放端口。")
        return 1

    PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        PYTHON, "-m", "uvicorn", "app.main:app",
        "--host", HOST, "--port", str(PORT), "--reload", "--no-access-log",
    ]
    print(f"启动球小策工作台后端：http://{HOST}:{PORT}（前台运行，Ctrl+C 停止）")
    print(f"解释器：{PYTHON}{'' if VENV_PYTHON else '（未找到 .venv，使用当前解释器）'}")

    if os.name == "nt":
        # Windows：前台进程即当前进程组，写子进程 PID
        proc = subprocess.Popen(cmd, cwd=str(SERVER_DIR))
        PID_FILE.write_text(str(proc.pid), encoding="utf-8")
        try:
            return proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
            return 0
        finally:
            PID_FILE.unlink(missing_ok=True)
    # Unix：setsid 独立进程组，便于 stop 精确终止且 Ctrl+C 信号直达
    proc = subprocess.Popen(cmd, cwd=str(SERVER_DIR), start_new_session=True)
    PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    try:
        return proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        return 0
    finally:
        PID_FILE.unlink(missing_ok=True)


def main() -> int:
    """命令分发：无参=start，支持 status/stop。"""
    action = sys.argv[1] if len(sys.argv) > 1 else "start"
    if action == "start":
        return start()
    if action == "status":
        return status()
    if action == "stop":
        return stop()
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
