"""球小策工作台冻结/自托管运行入口（开发期日常仍用 singleton.py）。

与 singleton.py 的差异（打包与服务器部署的前提）：
- 程序化启动 uvicorn：无 --reload、无 venv 探测——冻结环境没有独立解释器可拉；
- 内嵌 mcp-football：同进程后台线程监听 8601，打包产物无需第二个可执行体；
  开发期若已手动启动 mcp(8601)，探测到占用即跳过，两种启动方式可共存；
- 冻结环境自动把数据根默认到系统应用数据目录（QXC_DATA_DIR 未显式给出时），
  保证安装目录只读、用户数据全部落在可写位置；
- Windows 上把自身挂入 Job Object（KILL_ON_JOB_CLOSE）：桌面壳/服务管理器强杀
  本进程时，dsh 引擎等子进程随 Job 级联回收，不留孤儿占用端口。

环境变量：QXC_HOST / QXC_PORT 覆盖监听（默认 127.0.0.1:8620，见 app.config）；
QXC_DATA_DIR / QXC_ASSETS_DIR 语义不变（唯一隔离入口）。
PID 文件仍写 data/server.pid，`python singleton.py stop` 对本入口同样有效。
"""
import os
import secrets
import socket
import sys
import threading
import time
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent
_FROZEN = bool(getattr(sys, "frozen", False))

if not _FROZEN:
    # 源码仓直跑（python entry.py）：与 singleton.py 同样的导入前提；
    # 仓库根进 sys.path 才能导入唯一凭据入口 qxc_credentials
    sys.path.insert(0, str(SERVER_DIR))
    sys.path.insert(0, str(SERVER_DIR.parent))


def _prepare_environment() -> None:
    """导入 app.config 之前完成全部环境定型（DATA_DIR 在导入时求值，次序不可换）。

    先定数据根（它决定 .env 位置），再经 qxc_credentials 载入 A 类非机密配置；
    凭据文件不可用（如断链）时直接失败，不带着缺失的配置继续启动。
    """
    if _FROZEN and not (os.environ.get("QXC_DATA_DIR") or "").strip():
        base = os.environ.get("APPDATA") or os.path.join(
            os.path.expanduser("~"), ".local", "share"
        )
        os.environ["QXC_DATA_DIR"] = os.path.join(base, "qiuxiaoce-studio")
    import qxc_credentials

    qxc_credentials.load_into_environ()


def _enable_windows_job_object() -> None:
    """Windows：当前进程挂入 KILL_ON_JOB_CLOSE 的 Job Object（失败不阻塞启动）。"""
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                (n, ctypes.c_ulonglong)
                for n in (
                    "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
                )
            ]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
        JobObjectExtendedLimitInformation = 9

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(
            job, JobObjectExtendedLimitInformation,
            ctypes.byref(info), ctypes.sizeof(info),
        ):
            return
        kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess())
    except Exception:  # noqa: BLE001
        pass  # 降级不阻塞启动；极端情况下可能残留子进程，由单实例防护兜底


def _mcp_port_open() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", 8601)) == 0


def _start_embedded_mcp() -> threading.Thread | None:
    """内嵌 mcp-football（8601）。已在运行则跳过（开发期手动启动过的场景）。"""
    print("[entry] mcp embed: port probe start, stdout enc=", sys.stdout.encoding, file=sys.stderr, flush=True)
    if _mcp_port_open():
        print("[entry] mcp embed: 8601 busy, skip", file=sys.stderr, flush=True)
        return None
    import importlib.util
    import traceback

    from app.config import STUDIO_ROOT
    from app.services import mcp_client

    mcp_path = STUDIO_ROOT / "mcp-football" / "server.py"
    print(f"[entry] mcp embed: entry exists={mcp_path.is_file()} path={mcp_path}", file=sys.stderr, flush=True)
    if not mcp_path.is_file():
        print("警告：未找到 mcp-football 入口，跳过内嵌启动。", flush=True)
        return None
    try:
        spec = importlib.util.spec_from_file_location("qxc_mcp_football", str(mcp_path))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)  # 只注册工具与 FastMCP 实例；run 有 __main__ 守卫
        print("[entry] mcp embed: module loaded", file=sys.stderr, flush=True)
        tok = secrets.token_urlsafe(32)
        module.set_internal_token(tok)
        mcp_client.set_internal_token(tok)
        mcp_app = module.wrap_http_app(module.mcp.http_app(path="/mcp", transport="http"))
        print("[entry] mcp embed: asgi app ready", file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001
        print("[entry] mcp embed: INIT FAILED\n" + traceback.format_exc(), file=sys.stderr, flush=True)
        return None

    import uvicorn

    server = uvicorn.Server(
        uvicorn.Config(mcp_app, host="127.0.0.1", port=8601, log_level="warning")
    )
    thread = threading.Thread(target=server.run, name="mcp-football", daemon=True)
    thread.start()
    print("[entry] mcp embed: thread started", file=sys.stderr, flush=True)
    # 给端口一小段就绪时间，避免引擎首启即打空（失败不阻塞主服务）
    for _ in range(40):
        if _mcp_port_open():
            print("[entry] mcp embed: 8601 ready", file=sys.stderr, flush=True)
            return thread
        time.sleep(0.25)
    print("警告：内嵌 mcp-football 8601 未在 10 秒内就绪（引擎取数可能暂不可用）。", flush=True)
    return thread


def main() -> int:
    _prepare_environment()
    _enable_windows_job_object()

    from app.config import HOST, PID_FILE, PORT

    # 单实例防护：端口 + 健康身份校验（PID 文件照写，singleton stop/status 通用）
    import urllib.request

    def _health_ok() -> bool:
        try:
            with urllib.request.urlopen(
                f"http://{HOST}:{PORT}/api/health", timeout=2
            ) as resp:
                return resp.status == 200 and b"qiuxiaoce-studio-server" in resp.read()
        except Exception:  # noqa: BLE001
            return False

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        port_busy = s.connect_ex((HOST, PORT)) == 0
    if port_busy and _health_ok():
        print(f"实例已在运行：http://{HOST}:{PORT} 健康。无需重复启动。")
        return 0
    if port_busy:
        print(f"错误：端口 {PORT} 被其他进程占用且健康检查未通过。请先释放端口。")
        return 1

    _start_embedded_mcp()

    if "--no-rescue" not in sys.argv:
        try:
            import rescue_guard

            rescue_thread = rescue_guard.start_background()
            if rescue_thread is not None:
                print(
                    f"球小策应急救援台已就绪：http://127.0.0.1:{rescue_guard._rescue_port()}",
                    flush=True,
                )
        except Exception:  # noqa: BLE001
            pass

    import traceback
    import uvicorn

    try:
        from app.main import app
    except Exception:  # noqa: BLE001
        import rescue_guard

        return rescue_guard.serve_fallback_blocking(HOST, PORT, traceback.format_exc())

    PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    print(f"球小策工作台后端（entry）：http://{HOST}:{PORT}（含内嵌 mcp-football:8601）")
    try:
        uvicorn.run(app, host=HOST, port=PORT, log_level="info", access_log=False)
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception:  # noqa: BLE001
        import rescue_guard

        return rescue_guard.serve_fallback_blocking(HOST, PORT, traceback.format_exc())
    finally:
        PID_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
