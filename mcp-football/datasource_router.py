"""
球小策 Studio：数据源路由（football-data 门面内部模块）。

所属：mcp-football（football-data 门面 MCP 服务）。
职责：
1. 读 `data/config/datasource.json`（`{sources:[{id,enabled}], strategy}`）决定启用哪些数据源插件、
   顺序（第一个为主源）与回退策略（primary_only 默认 / fallback）；
2. 以 **stdio 子进程**方式拉起数据源插件（qxc.datasource.v1 标准的 MCP 服务），子进程常驻复用；
   崩溃自动重启（1 分钟内最多 3 次），超过即标记「故障」，状态写入
   `data/config/datasource-health.json` 供 Studio 自检与设置页展示；
3. 把门面的数据工具调用转发到对应插件：带 `<源前缀>:` 前缀的实体 ID 定向路由，
   其余按「主源 → 补充源」的顺序路由，回退结果在 `source` 与 `ai_note` 里写明来自补充源；
4. 任何数据源都不静默替换：主源报错就如实报错（primary_only），启用 fallback 时才查下一个源并标注。

为什么需要这一层：Agent 只能看到门面那一套工具（避免多套同名工具让模型困惑），
而数据可能来自内置演示包、开放平台或用户自己导入的本地数据。门面负责路由、打来源标签、
统一外壳，插件只负责按 `qxc.datasource.v1` 如实返回本源的数据。

约定（与 plugin-sdk/README.md 一致）：
- 插件 stdout 只跑 JSON-RPC，日志写 stderr（本模块把 stderr 收进环形缓冲供排查）；
- 每个插件返回 `{data, source, coverage, ai_note}` 或 `{data:null, source, error{type,fix}, ai_note}`；
- 实体 ID 一律 `<源前缀>:<源内ID>`，前缀由插件在 `ds_capabilities.data.entity_prefix` 声明。

最后更新：2026-10-27
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from collections import deque
from typing import Any, Optional

# ---------------------------------------------------------------------------
# 路径与常量
# ---------------------------------------------------------------------------
HARNESS_HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DATA_ROOT = (os.environ.get("QXC_DATA_DIR") or "").strip()
DATA_ROOT = _DATA_ROOT or os.path.join(HARNESS_HOME, "data")
CONFIG_PATH = os.path.join(DATA_ROOT, "config", "datasource.json")
HEALTH_PATH = os.path.join(DATA_ROOT, "config", "datasource-health.json")
REGISTRY_PATH = os.path.join(DATA_ROOT, "plugins", "registry.json")
# 内置/官方插件随发行版分发（engine-assets 只读）；已安装插件走 data/plugins/<id>/current。
# QXC_ASSETS_DIR 指资产根（engine-assets），插件根是它下面的 plugins/ 子目录。
ASSETS_PLUGINS_DIR = os.path.join(
    (os.environ.get("QXC_ASSETS_DIR") or "").strip() or os.path.join(HARNESS_HOME, "engine-assets"),
    "plugins")

SPEC_VERSION = "qxc.datasource.v1"
STRATEGY_PRIMARY_ONLY = "primary_only"
STRATEGY_FALLBACK = "fallback"
STRATEGIES = (STRATEGY_PRIMARY_ONLY, STRATEGY_FALLBACK)

# 门面默认配置：新装机器只启用内置演示源（显式列出 = 显式启用，不是「兜底」）。
DEFAULT_CONFIG = {"sources": [{"id": "builtin-demo", "enabled": True}],
                  "strategy": STRATEGY_PRIMARY_ONLY}

# 环境变量强制单源（开发/测试用）：QXC_DATASOURCE=demo|qxc_cloud|local 或直接给插件 id。
ENV_FORCE = "QXC_DATASOURCE"
ENV_ALIASES = {"demo": "builtin-demo", "qxc_cloud": "builtin-qxc-cloud", "local": "official-local-import"}

# 子进程重启策略：1 分钟窗口内最多 3 次，超过即标记故障（方案 6.4 / 7.4）
RESTART_WINDOW = 60.0
RESTART_LIMIT = 3
# 单次工具调用超时（秒）：插件内部有网络超时（云端 60s），这里略放宽
CALL_TIMEOUT = 90.0
INIT_TIMEOUT = 30.0
# 能力声明的缓存时长（秒）：ds_capabilities 只在必要时刷新，避免每次调用都多一次往返
CAPS_TTL = 30.0

# 稳定错误码（门面据此组装失败外壳，调用方据此分支）
E_NO_SOURCE = "DATASOURCE_NOT_ENABLED"      # 一个数据源都没启用
E_SOURCE_UNKNOWN = "DATASOURCE_SOURCE_UNKNOWN"  # 传入的 ID 前缀没有对应的启用源
E_FAULTED = "DATASOURCE_PLUGIN_FAULTED"     # 插件反复崩溃，已标记故障
E_UNAVAILABLE = "DATASOURCE_UNAVAILABLE"    # 插件起不来/调用超时/协议错误
E_UNSUPPORTED = "CAPABILITY_UNSUPPORTED"    # 启用的数据源都不提供该工具
E_METERED_BUDGET = "METERED_BUDGET_EXCEEDED"  # 计费数据源单轮调用次数达到硬熔断上限

# 计费数据源单轮硬熔断配置（防 Agent 循环调用把账号点数刷空）
ENV_METERED_LIMIT = "QXC_METERED_CALL_LIMIT"
DEFAULT_METERED_CALL_LIMIT = 12
ENV_METERED_WINDOW = "QXC_METERED_WINDOW_SECONDS"
DEFAULT_METERED_WINDOW_SECONDS = 180.0

_METERED_LOCK = threading.Lock()
_METERED_TIMESTAMPS: deque[float] = deque()


def metered_call_limit() -> int:
    """读取计费数据源单轮硬熔断上限（QXC_METERED_CALL_LIMIT，默认 12）。"""
    raw = (os.environ.get(ENV_METERED_LIMIT) or "").strip()
    if raw:
        try:
            val = int(raw)
            if val >= 0:
                return val
        except ValueError:
            pass
    return DEFAULT_METERED_CALL_LIMIT


def _metered_window_seconds() -> float:
    """单轮计数窗口秒数（QXC_METERED_WINDOW_SECONDS，默认 180 秒；<=0 表示不自动过期）。"""
    raw = (os.environ.get(ENV_METERED_WINDOW) or "").strip()
    if raw:
        try:
            return float(raw)
        except ValueError:
            pass
    return DEFAULT_METERED_WINDOW_SECONDS


def reset_metered_budget() -> None:
    """清空单轮计费数据源调用计数（新回合或测试重置用）。"""
    with _METERED_LOCK:
        _METERED_TIMESTAMPS.clear()


def metered_budget_status() -> dict:
    """返回当前计费数据源单轮熔断配额状态（used / limit / remaining）。"""
    limit = metered_call_limit()
    window = _metered_window_seconds()
    now = time.time()
    with _METERED_LOCK:
        if window > 0:
            while _METERED_TIMESTAMPS and now - _METERED_TIMESTAMPS[0] > window:
                _METERED_TIMESTAMPS.popleft()
        used = len(_METERED_TIMESTAMPS)
    return {
        "limit": limit,
        "used": used,
        "remaining": max(0, limit - used),
        "window_seconds": window,
    }


# ---------------------------------------------------------------------------
# 配置读写（与 Studio 的 settings_service 同一份文件，结构见方案 6.4）
# ---------------------------------------------------------------------------

def load_config() -> dict:
    """读数据源路由配置；文件缺失/损坏时用默认配置（只启用内置演示源）。

    Returns:
        {"sources": [{"id": str, "enabled": bool}], "strategy": "primary_only"|"fallback"}
    """
    raw: Any = None
    try:
        with open(CONFIG_PATH, encoding="utf-8") as stream:
            raw = json.load(stream)
    except Exception:  # noqa: BLE001  文件缺失/损坏 → 默认配置（设置页会重写）
        raw = None
    return normalize_config(raw)


def normalize_config(raw: Any) -> dict:
    """把任意输入规范成合法配置（未知策略回落 primary_only，丢弃结构不合法的源条目）。"""
    if not isinstance(raw, dict):
        return json.loads(json.dumps(DEFAULT_CONFIG))
    strategy = str(raw.get("strategy") or "").strip().lower()
    if strategy not in STRATEGIES:
        strategy = STRATEGY_PRIMARY_ONLY
    sources: list[dict] = []
    seen: set[str] = set()
    for item in raw.get("sources") or []:
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id") or "").strip()
        if not pid or pid in seen:
            continue
        seen.add(pid)
        sources.append({"id": pid, "enabled": bool(item.get("enabled"))})
    if not sources:
        sources = json.loads(json.dumps(DEFAULT_CONFIG["sources"]))
    return {"sources": sources, "strategy": strategy}


def effective_config() -> dict:
    """实际生效的配置：环境变量 QXC_DATASOURCE 强制单源时覆盖文件（开发/测试用）。"""
    cfg = load_config()
    forced = (os.environ.get(ENV_FORCE) or "").strip().lower()
    if not forced:
        return cfg
    pid = ENV_ALIASES.get(forced, forced)
    known = {item["id"] for item in cfg["sources"]}
    if pid not in known:
        # 环境变量指定的源不在配置里：补一个启用条目（它在首位 = 主源）
        cfg["sources"] = [{"id": pid, "enabled": True}] + cfg["sources"]
        return cfg
    cfg["sources"] = [{"id": pid, "enabled": True}]
    return cfg


def enabled_source_ids() -> list[str]:
    """按配置顺序返回启用的插件 id（第一个是主源）。"""
    return [item["id"] for item in effective_config()["sources"] if item["enabled"]]


def strategy() -> str:
    """当前回退策略。"""
    return effective_config()["strategy"]


# ---------------------------------------------------------------------------
# 插件目录解析（内置/官方随包目录、已安装插件的 current 软链）
# ---------------------------------------------------------------------------

def _read_registry() -> dict:
    """读 Studio 的插件登记表（缺失/损坏返回空字典；门面独立运行时也能工作）。"""
    try:
        with open(REGISTRY_PATH, encoding="utf-8") as stream:
            data = json.load(stream)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def resolve_plugin_dir(plugin_id: str) -> tuple[Optional[str], Optional[dict], str]:
    """解析数据源插件的（内容目录, 规范化清单, 不可用原因）。

    Returns:
        (dir, manifest, reason)；dir 为 None 时 reason 写清真实原因（未安装/已被停用/清单不可用）。
    """
    entry = (_read_registry().get("plugins") or {}).get(plugin_id)
    if isinstance(entry, dict):
        if not entry.get("enabled"):
            return None, None, f"插件 {plugin_id} 已在「插件」页停用"
        if entry.get("builtin_dir"):
            # 内置/官方插件：内容随发行版分发，登记项里的 builtin_dir 就是它的实际目录
            root = str(entry["builtin_dir"])
        elif entry.get("source") == "dev" and entry.get("dev_path"):
            root = str(entry["dev_path"])
        else:
            root = os.path.join(DATA_ROOT, "plugins", plugin_id, "current")
        if not os.path.isdir(root):
            return None, None, f"插件 {plugin_id} 的安装目录不存在（可能是手工删除了 {root}）"
    else:
        root = os.path.join(ASSETS_PLUGINS_DIR, plugin_id)
        if not os.path.isdir(root):
            return None, None, f"数据源插件 {plugin_id} 未安装（既不在 engine-assets/plugins 也不在插件登记表里）"
    manifest_path = os.path.join(root, "qxc-plugin.json")
    try:
        with open(manifest_path, encoding="utf-8") as stream:
            manifest = json.load(stream)
    except Exception:  # noqa: BLE001
        return None, None, f"插件 {plugin_id} 缺可读的 qxc-plugin.json（{manifest_path}）"
    mcp = ((manifest or {}).get("components") or {}).get("mcp") or {}
    if str(mcp.get("kind") or "") != "datasource":
        return None, None, f"插件 {plugin_id} 的 components.mcp.kind 不是 datasource，不能当数据源"
    if str(mcp.get("datasource_spec") or "") != SPEC_VERSION:
        return None, None, f"插件 {plugin_id} 未声明 {SPEC_VERSION}（datasource_spec 缺失或版本不符）"
    entry_rel = str(mcp.get("entry") or "")
    if not entry_rel or not os.path.isfile(os.path.join(root, *entry_rel.split("/"))):
        return None, None, f"插件 {plugin_id} 的 mcp.entry 不存在：{entry_rel or '(空)'}"
    return root, manifest, ""


def plugin_data_dir(plugin_id: str) -> str:
    """插件私有数据目录 `<data root>/plugins/<id>/data`（与 Studio 侧同一路径）。"""
    path = os.path.join(DATA_ROOT, "plugins", plugin_id, "data")
    os.makedirs(path, exist_ok=True)
    return path


def _pick_python(plugin_id: str) -> str:
    """选插件子进程解释器：插件自己的 .venv → 当前解释器 → 仓库 server/.venv。

    冻结打包后 sys.executable 是 exe、不能当 Python 用，故按存在性顺序探测；
    全都不可用时退回 sys.executable（由调用方按启动失败如实报错，不静默降级）。
    """
    candidates = []
    # 安装器给有依赖的插件建的是 <数据根>/plugins/<id>/.venv（不是 current/.venv）
    candidates.append(os.path.join(DATA_ROOT, "plugins", plugin_id, ".venv", "bin", "python"))
    if not getattr(sys, "frozen", False) and sys.executable:
        candidates.append(sys.executable)
    candidates.append(os.path.join(HARNESS_HOME, "server", ".venv", "bin", "python"))
    candidates.append(os.path.join(HARNESS_HOME, ".venv", "bin", "python"))
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return sys.executable


# ---------------------------------------------------------------------------
# 轻量 stdio MCP 客户端（纯标准库：JSON-RPC over stdin/stdout，一行一帧）
# ---------------------------------------------------------------------------

class McpCallError(RuntimeError):
    """JSON-RPC 层失败（进程崩溃、超时、返回 error）。"""


class StdioMcpProcess:
    """常驻的 stdio MCP 子进程客户端。

    负责：拉起子进程 → initialize 握手 → 逐次 tools/call（写一行 JSON、等对应 id 的回包）
    → 结束时 terminate。读取用独立线程，避免管道写满导致子进程阻塞。
    """

    def __init__(self, plugin_id: str, plugin_dir: str, entry_rel: str, source_label: str) -> None:
        """记录插件身份与启动参数（真正拉起在 start()）。"""
        self.plugin_id = plugin_id
        self.plugin_dir = plugin_dir
        self.entry_path = os.path.join(plugin_dir, *entry_rel.split("/"))
        self.source_label = source_label
        self.proc: subprocess.Popen | None = None
        self.prefix = ""
        self.capabilities: dict = {}
        self.state = "idle"            # idle|ok|faulted
        self.last_error = ""
        self.restart_times: deque[float] = deque()
        self.stderr_tail: deque[str] = deque(maxlen=40)
        self._seq = 0
        self._pending: dict[int, dict] = {}
        self._lock = threading.RLock()
        self._reader: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None

    # -- 生命周期 ---------------------------------------------------------
    def start(self) -> bool:
        """拉起子进程并完成握手；成功返回 True（失败把原因记进 last_error）。

        已标记故障（1 分钟内重启超上限）的插件不再自动拉起：反复重启只会把日志刷满，
        用户需要到「插件」页重装或到「系统设置 → 数据源与账号」重新勾选后才会重建进程。
        """
        if self.state == "faulted":
            return False
        if self.proc is not None and self.proc.poll() is None:
            return True
        env = self._child_env()
        py = _pick_python(self.plugin_id)
        try:
            self.proc = subprocess.Popen(
                [py, self.entry_path],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=self.plugin_dir, env=env, text=True, bufsize=1,
                encoding="utf-8", errors="replace",
            )
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"启动数据源插件进程失败：{type(exc).__name__}: {exc}"
            return False
        self._pending.clear()
        self._reader = threading.Thread(target=self._read_stdout, daemon=True,
                                        name=f"ds-{self.plugin_id}-out")
        self._reader.start()
        self._stderr_thread = threading.Thread(target=self._read_stderr, daemon=True,
                                              name=f"ds-{self.plugin_id}-err")
        self._stderr_thread.start()
        try:
            self._request("initialize", {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "qxc-football-facade", "version": "1.0"},
            }, INIT_TIMEOUT)
            self._notify("notifications/initialized", {})
        except McpCallError as exc:
            self.last_error = f"MCP 握手失败：{exc}"
            self.stop()
            return False
        self.state = "ok"
        return True

    def ensure_running(self) -> bool:
        """确保子进程在跑：进程已死时走重启策略（受 1 分钟 3 次上限约束）。

        区分「从没启动过」与「跑过又崩了」：前者直接 start，后者计入重启次数——
        否则 sync() 每次都会把崩溃计数清零，故障标记永远触发不了。
        """
        if self.alive():
            return True
        if self.state == "faulted":
            return False
        if self.capabilities:
            return self.restart()
        return self.start()

    def restart(self) -> bool:
        """按重启策略重启；窗口内超过上限则标记故障（不再重试）。"""
        now = time.time()
        while self.restart_times and now - self.restart_times[0] > RESTART_WINDOW:
            self.restart_times.popleft()
        self.restart_times.append(now)
        self.stop()
        if len(self.restart_times) > RESTART_LIMIT:
            self.state = "faulted"
            self.last_error = (
                f"数据源插件 {self.plugin_id} 在 {int(RESTART_WINDOW)} 秒内崩溃 {len(self.restart_times)} 次，"
                "已标记故障并停止自动重启"
            )
            return False
        return self.start()

    def stop(self) -> None:
        """结束子进程（幂等）。"""
        proc = self.proc
        self.proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            proc.terminate()
        except Exception:  # noqa: BLE001
            pass
        try:
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    def alive(self) -> bool:
        """子进程是否仍在运行。"""
        return self.proc is not None and self.proc.poll() is None

    # -- 协议 -------------------------------------------------------------
    def _child_env(self) -> dict:
        """子进程环境：只带最小集 + 插件身份与声明过的密钥（不继承全部环境）。"""
        passthrough = ("PATH", "HOME", "USER", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL", "TZ",
                       "SYSTEMROOT", "WINDIR", "SystemDrive", "COMSPEC", "PATHEXT", "PYTHONPATH")
        env = {k: v for k, v in os.environ.items() if k in passthrough}
        env.update({
            "QXC_PLUGIN_ID": self.plugin_id,
            "QXC_PLUGIN_DIR": self.plugin_dir,
            "QXC_PLUGIN_DATA_DIR": plugin_data_dir(self.plugin_id),
            "QXC_DATA_DIR": DATA_ROOT,
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        })
        for short, key in _declared_secrets(self.plugin_id).items():
            value = _read_secret(key)
            if value:
                env[short] = value
        return env

    def _read_stdout(self) -> None:
        """读子进程 stdout 的每一行，按 JSON-RPC 派发给等待中的请求。"""
        proc = self.proc
        if proc is None or proc.stdout is None:
            return
        for line in proc.stdout:
            line = (line or "").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                # 非协议输出（插件误把日志写到 stdout）：收进 stderr 缓冲便于排查
                self.stderr_tail.append(f"[stdout 非协议输出] {line[:200]}")
                continue
            if not isinstance(msg, dict):
                continue
            msg_id = msg.get("id")
            if msg_id is None:
                continue  # 通知/服务端主动消息：本模块不需要
            slot = self._pending.get(msg_id)
            if slot is not None:
                slot["msg"] = msg
                slot["event"].set()

    def _read_stderr(self) -> None:
        """把子进程 stderr 收进环形缓冲（日志只能写 stderr，不污染协议帧）。"""
        proc = self.proc
        if proc is None or proc.stderr is None:
            return
        for line in proc.stderr:
            text = (line or "").rstrip()
            if text:
                self.stderr_tail.append(text[:300])

    def _send(self, payload: dict) -> None:
        """写一帧 JSON-RPC（失败即视为进程不可用）。"""
        proc = self.proc
        if proc is None or proc.stdin is None:
            raise McpCallError("数据源插件进程未启动")
        try:
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except Exception as exc:  # noqa: BLE001
            raise McpCallError(f"写入数据源插件进程失败：{type(exc).__name__}") from exc

    def _notify(self, method: str, params: dict) -> None:
        """发通知（无 id、不等回包）。"""
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _request(self, method: str, params: dict, timeout: float) -> dict:
        """发请求并等对应 id 的回包，返回 result（超时/错误抛 McpCallError）。"""
        with self._lock:
            self._seq += 1
            msg_id = self._seq
            slot: dict = {"event": threading.Event(), "msg": None}
            self._pending[msg_id] = slot
            try:
                self._send({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params})
            except McpCallError:
                self._pending.pop(msg_id, None)
                raise
        ok = slot["event"].wait(timeout)
        self._pending.pop(msg_id, None)
        if not ok:
            raise McpCallError(f"等待 {method} 回包超时（{int(timeout)} 秒）")
        msg = slot["msg"] or {}
        if isinstance(msg.get("error"), dict):
            err = msg["error"]
            raise McpCallError(str(err.get("message") or err.get("code") or "插件返回 JSON-RPC 错误"))
        result = msg.get("result")
        return result if isinstance(result, dict) else {}

    # -- 工具 -------------------------------------------------------------
    def list_tools(self) -> list[str]:
        """列出插件声明的工具名。"""
        result = self._request("tools/list", {}, INIT_TIMEOUT)
        return [str((t or {}).get("name")) for t in (result.get("tools") or []) if isinstance(t, dict)]

    def call_tool(self, name: str, arguments: dict, timeout: float = CALL_TIMEOUT) -> dict:
        """调用一个工具并返回信封（结构化优先，退化解析 content 文本）。

        插件把参数校验失败、未实现的工具等抛成 MCP `isError`：这里转成失败信封，
        而不是笼统报「进程不可用」——调用方需要知道是自己参数错了还是插件坏了。
        """
        result = self._request("tools/call", {"name": name, "arguments": arguments}, timeout)
        if result.get("isError"):
            text = ""
            for part in (result.get("content") or []):
                if isinstance(part, dict) and part.get("type") == "text":
                    text = str(part.get("text") or "").strip()
                    break
            low = text.lower()
            is_argument = ("validation error" in low or "input should be" in low
                           or "unexpected keyword" in low or "missing" in low)
            return {
                "data": None,
                "source": self.capabilities.get("source_name") or self.source_label,
                "error": {
                    "type": "INVALID_ARGUMENT" if is_argument else "DATASOURCE_UNAVAILABLE",
                    "fix": ("按 qxc.datasource.v1 的参数名与类型传参（实体 ID 是带前缀的字符串，不是整数），"
                            "改好后重试" if is_argument
                            else "到「插件」页查看该插件日志；该工具可能未实现或插件内部报错"),
                },
                "ai_note": _error_note(name, text),
            }
        content = result.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    try:
                        parsed = json.loads(str(part.get("text") or ""))
                    except ValueError:
                        continue
                    if isinstance(parsed, dict):
                        return parsed
        structured = result.get("structuredContent")
        if isinstance(structured, dict):
            return structured
        raise McpCallError(f"工具 {name} 的返回既不是结构化内容也不是 JSON 文本")

    def ensure_capabilities(self, force: bool = False) -> dict:
        """取（并缓存）ds_capabilities，缓存里带 entity_prefix 与 source_name。"""
        stamp = getattr(self, "_caps_stamp", 0.0)
        if not force and self.capabilities and time.time() - stamp < CAPS_TTL:
            return self.capabilities
        payload = self.call_tool("ds_capabilities", {}, timeout=INIT_TIMEOUT)
        data = payload.get("data") if isinstance(payload, dict) else None
        caps = data if isinstance(data, dict) else {}
        caps.setdefault("source_name", str(payload.get("source") or self.source_label))
        self.capabilities = caps
        # 实体 ID 前缀：优先插件声明的 entity_prefix，未声明时退回 source_name
        # （第三方插件常有 source_name 而未声明 entity_prefix，避免它们永远接不到 ID 路由）
        self.prefix = str(caps.get("entity_prefix") or caps.get("source_name") or "").strip().lower()
        self._caps_stamp = time.time()
        return caps


def _declared_secrets(plugin_id: str) -> dict[str, str]:
    """插件清单声明的密钥：{短名: 实际键名}（键名带 QXC_PLUGIN_<ID>_ 前缀）。"""
    entry = (_read_registry().get("plugins") or {}).get(plugin_id) or {}
    manifest = entry.get("manifest") or {}
    if not manifest:
        root, manifest, _reason = resolve_plugin_dir(plugin_id)
        manifest = manifest or {}
    out: dict[str, str] = {}
    for short in ((manifest.get("permissions") or {}).get("secrets") or []):
        name = str(short or "").strip()
        if name:
            out[name] = f"QXC_PLUGIN_{plugin_id.upper().replace('-', '_')}_{name}"
    return out


def _read_secret(key: str) -> str:
    """从 B 类凭据文件读一个密钥值（只注入给声明它的插件；不落日志）。"""
    try:
        import qxc_credentials

        return qxc_credentials.get_credential(key) or ""
    except Exception:  # noqa: BLE001
        return ""


# ---------------------------------------------------------------------------
# 数据源集合：按配置维护一组常驻插件进程
# ---------------------------------------------------------------------------

class SourceSet:
    """当前启用的数据源集合（顺序即路由顺序，第一个为主源）。"""

    def __init__(self) -> None:
        """初始化空集合与锁。"""
        self._lock = threading.RLock()
        self.processes: dict[str, StdioMcpProcess] = {}
        self.reasons: dict[str, str] = {}
        self.metered: dict[str, bool] = {}
        self.order: list[str] = []

    def sync(self) -> list[str]:
        """按当前配置对齐进程集合（新增即拉起、移除即结束），返回启用的插件 id 顺序。"""
        wanted = enabled_source_ids()
        with self._lock:
            for pid in list(self.processes):
                if pid not in wanted:
                    self.processes.pop(pid).stop()
                    self.reasons.pop(pid, None)
            self.order = []
            for pid in wanted:
                root, manifest, reason = resolve_plugin_dir(pid)
                if root is None:
                    self.reasons[pid] = reason
                    stale = self.processes.pop(pid, None)
                    if stale is not None:
                        stale.stop()
                    continue
                proc = self.processes.get(pid)
                if proc is None or proc.plugin_dir != root:
                    if proc is not None:
                        proc.stop()
                    entry_rel = str(((manifest.get("components") or {}).get("mcp") or {}).get("entry"))
                    proc = StdioMcpProcess(pid, root, entry_rel, pid)
                    self.processes[pid] = proc
                self.reasons.pop(pid, None)
                self.order.append(pid)
        # 启动与能力探测放在锁外：单个插件起得慢时不要拖住其他源的查询
        for pid in list(self.order):
            proc = self.processes.get(pid)
            if proc is None:
                continue
            if proc.state == "faulted":
                self.reasons[pid] = proc.last_error or "数据源插件已被标记故障"
                continue
            if not proc.ensure_running():
                self.reasons[pid] = proc.last_error or "数据源插件进程启动失败"
                continue
            try:
                caps = proc.ensure_capabilities()
            except McpCallError as exc:
                self.reasons[pid] = f"取 ds_capabilities 失败：{exc}"
                proc.stop()
                continue
            self.metered[pid] = bool(caps.get("metered"))
        self._write_health()
        return list(self.order)

    def usable(self) -> list[StdioMcpProcess]:
        """可用（进程在跑、能力已声明、未标记故障）的数据源，按配置顺序。"""
        out: list[StdioMcpProcess] = []
        for pid in self.order:
            proc = self.processes.get(pid)
            if proc is not None and proc.alive() and proc.capabilities and proc.state != "faulted":
                out.append(proc)
        return out

    def by_prefix(self, prefix: str) -> Optional[StdioMcpProcess]:
        """按实体 ID 前缀找数据源（找不到返回 None）。"""
        for pid in self.order:
            proc = self.processes.get(pid)
            if proc is not None and proc.prefix and proc.prefix == prefix.lower():
                return proc
        return None

    def by_id(self, plugin_id: str) -> Optional[StdioMcpProcess]:
        """按插件 id 找数据源。"""
        return self.processes.get(plugin_id)

    def _write_health(self) -> None:
        """把各源状态写进 datasource-health.json（供 Studio 自检与设置页展示）。"""
        sources = {}
        for pid in list(self.processes):
            proc = self.processes[pid]
            sources[pid] = {
                "state": "ok" if (proc.alive() and proc.state != "faulted") else (
                    "faulted" if proc.state == "faulted" else "stopped"),
                "restarts": len(proc.restart_times),
                "last_error": proc.last_error,
                "source": proc.capabilities.get("source_name") or pid,
                "prefix": proc.prefix,
                "tools": sorted(proc.capabilities.get("tools") or []),
            }
        for pid, reason in self.reasons.items():
            sources.setdefault(pid, {"state": "unavailable", "restarts": 0,
                                     "last_error": reason, "source": pid, "prefix": "",
                                     "tools": []})
        payload = {"updated_at": int(time.time()), "sources": sources}
        try:
            os.makedirs(os.path.dirname(HEALTH_PATH), exist_ok=True)
            tmp = HEALTH_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
            os.replace(tmp, HEALTH_PATH)
        except OSError:
            # 健康文件只是展示用，写不进去不影响取数（不静默改行为，只在设置页少一条状态）
            pass

    def shutdown(self) -> None:
        """结束全部子进程（门面退出时调用）。"""
        for proc in list(self.processes.values()):
            proc.stop()
        self.processes.clear()


_SET = SourceSet()


def shutdown() -> None:
    """门面退出时调用（结束所有数据源子进程，不留孤儿）。"""
    _SET.shutdown()


def status() -> dict:
    """当前路由状态（设置页、自检与调试用；不含任何凭据）。"""
    _SET.sync()
    sources = []
    listed = set(_SET.order)
    for pid, reason in _SET.reasons.items():
        if pid in listed:
            continue
        sources.append({"id": pid, "source": "", "prefix": "", "state": "unavailable",
                        "reason": reason, "restarts": 0, "metered": False, "realtime": False,
                        "tools": [], "time_range": {}, "leagues": 0})
    for pid in _SET.order:
        proc = _SET.processes.get(pid)
        if proc is None:
            sources.append({"id": pid, "state": "unavailable",
                            "reason": _SET.reasons.get(pid, ""), "metered": False, "tools": []})
            continue
        sources.append({
            "id": pid,
            "source": proc.capabilities.get("source_name") or pid,
            "prefix": proc.prefix,
            "state": "ok" if (proc.alive() and proc.state != "faulted") else (
                "faulted" if proc.state == "faulted" else "stopped"),
            "reason": proc.last_error or _SET.reasons.get(pid, ""),
            "restarts": len(proc.restart_times),
            "metered": bool(proc.capabilities.get("metered")),
            "realtime": bool(proc.capabilities.get("realtime")),
            "tools": sorted(proc.capabilities.get("tools") or []),
            "time_range": proc.capabilities.get("time_range") or {},
            "leagues": len(proc.capabilities.get("leagues") or []),
        })
    return {
        "strategy": strategy(),
        "primary": _SET.order[0] if _SET.order else None,
        "enabled": list(_SET.order),
        "sources": sources,
        "config_path": CONFIG_PATH,
    }


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------

def _fail(error_type: str, fix: str, source: str, note: str) -> dict:
    """组装失败外壳（键集与门面契约一致：data/source/error/ai_note）。"""
    return {"data": None, "source": source or "datasource",
            "error": {"type": error_type, "fix": fix},
            "ai_note": note}


def _error_note(tool: str, detail: str) -> str:
    """插件 isError 的三段式说明（给什么 / 何时会缺 / 缺了改用）。"""
    return "\n".join([
        f"给什么：{tool} 的返回数据",
        f"何时会缺：数据源插件拒绝了本次调用（{_sanitize_line(detail)}）",
        "缺了改用：按 fix 修正参数或修复插件后重试；不要把插件报错说成「没有这条数据」",
        "数据缺失时如实说明「暂无」，禁止凭训练知识补全。",
    ])


def _sanitize_line(text: Any) -> str:
    """把插件报错压成一句（截断 160 字，去掉换行）。"""
    return " ".join(str(text or "").split())[:160] or "未给出原因"


def _unsupported(tool: str, sources: list, prefix: str = "") -> dict:
    """启用的数据源都没实现该工具时的失败外壳。"""
    labels = "、".join(sorted({str(p.capabilities.get("source_name") or p.plugin_id)
                              for p in sources})) or "（无）"
    scope = f"前缀 {prefix}: 的源" if prefix else f"启用的数据源（{labels}）"
    return _fail(
        E_UNSUPPORTED,
        f"{scope} 不提供 {tool}；到「系统设置 → 数据源与账号」启用支持该能力的数据源（例如球小策云端提供"
        "单场全景包），或改用 get_fixture + list_fixtures + get_team_recent_fixtures + get_h2h 组合取数",
        "datasource",
        f"给什么：{tool} 的数据\n何时会缺：{scope} 未实现 {tool}\n"
        "缺了改用：换能力兼容的工具组合，或如实说明该数据源不提供该能力，禁止编造数据",
    )


def _id_prefix(arguments: dict) -> str:
    """从入参里找出带前缀的实体 ID，返回其前缀（没有则空串）。"""
    for key, value in (arguments or {}).items():
        if not key.endswith("_id") or value is None:
            continue
        text = str(value).strip()
        if ":" in text:
            prefix = text.split(":", 1)[0].strip().lower()
            if prefix:
                return prefix
    return ""


def _annotate_supplement(payload: dict, primary_label: str, reason: str) -> dict:
    """补充源结果加来源说明（写在 ai_note 首行，source 保持补充源标签）。"""
    out = dict(payload)
    note = str(out.get("ai_note") or "")
    banner = (f"来源说明：本次结果来自补充数据源「{out.get('source')}」——"
              f"主源「{primary_label}」{reason}；引用时请写明数据来自「{out.get('source')}」，"
              "不要当成主源数据。")
    out["ai_note"] = banner + ("\n" + note if note else "")
    return out


def _empty_or_error(payload: dict) -> tuple[bool, str]:
    """判断一个返回是否需要回退：返回（是否回退, 给用户看的原因）。"""
    if not isinstance(payload, dict):
        return True, "返回结构异常"
    if payload.get("error"):
        err = payload.get("error") or {}
        return True, f"返回错误 {err.get('type') or '未知'}"
    coverage = payload.get("coverage") or {}
    if str(coverage.get("status") or "") == "empty":
        return True, f"覆盖度 empty（{coverage.get('reason') or '无命中'}）"
    return False, ""


def call_tool(tool: str, arguments: dict, *, allow_fallback: bool = True) -> dict:
    """把门面的数据工具调用路由到数据源插件。

    路由规则：
    1. 入参里有 `<前缀>:<id>` → 只查该前缀对应的源（跨源 ID 不通用，绝不换源）；
    2. 否则按配置顺序找**首个实现该工具**的源（主源），primary_only 直接返回；
    3. `fallback` 策略下主源 empty 或 error 才查下一个能实现该工具的源，
       结果在 source 与 ai_note 里写明来自补充源（绝不静默替换）。

    Args:
        tool: 门面工具名（与 qxc.datasource.v1 同名）。
        arguments: 工具参数（门面已把入参规整成插件参数名）。
        allow_fallback: 是否允许按策略回退（定向路由时传 False）。
    Returns:
        插件信封 `{data, source, coverage, ai_note}` 或失败外壳 `{data:null, source, error, ai_note}`。
    """
    _SET.sync()
    sources = _SET.usable()
    if not sources:
        faulted = [p for p in _SET.processes.values() if p.state == "faulted"]
        if faulted:
            first = faulted[0]
            return _fail(
                E_FAULTED,
                f"数据源插件 {first.plugin_id} 已因反复崩溃被标记故障：{first.last_error}。"
                "到「系统设置 → 数据源与账号」重新勾选该源（或到「插件」页重装）以重建进程后重试",
                first.capabilities.get("source_name") or first.plugin_id,
                f"给什么：{tool} 的数据\n何时会缺：数据源插件崩溃次数超限，已停止自动重启\n"
                "缺了改用：修好插件或换用其他数据源，禁止把插件故障说成「没有这条数据」",
            )
        reason = "；".join(f"{pid}：{why}" for pid, why in _SET.reasons.items()) or "没有任何数据源被启用"
        return _fail(
            E_NO_SOURCE,
            "到「系统设置 → 数据源与账号」启用至少一个数据源（演示数据 / 本地导入 / 球小策云端），再重试本工具",
            "datasource",
            f"给什么：本工具的数据\n何时会缺：当前没有可用的数据源（{reason}）\n"
            "缺了改用：启用数据源后重试；不要把没有数据说成「没有这场比赛」",
        )

    prefix = _id_prefix(arguments)
    if prefix:
        target = _SET.by_prefix(prefix)
        if target is None:
            known = "、".join(sorted({p.prefix for p in sources if p.prefix})) or "（无）"
            return _fail(
                E_SOURCE_UNKNOWN,
                f"该 ID 的前缀 {prefix}: 不属于任何已启用数据源；当前可用前缀：{known}。"
                "用 search_teams / list_fixtures 重新取本数据源的 ID，禁止跨源拼接 ID",
                "datasource",
                f"给什么：本工具的数据\n何时会缺：入参 ID 的前缀 {prefix}: 没有对应的启用数据源\n"
                "缺了改用：重新检索取 ID；跨源同一实体请到「数据视图 · 关联」手工建立映射后再引用",
            )
        if tool not in (target.capabilities.get("tools") or []):
            return _unsupported(tool, [target], prefix=prefix)
        return _invoke(target, tool, arguments)

    capable = [p for p in sources if tool in (p.capabilities.get("tools") or [])]
    if not capable:
        return _unsupported(tool, sources)

    primary = capable[0]
    result = _invoke(primary, tool, arguments)
    if isinstance(result, dict) and (result.get("error") or {}).get("type") == E_METERED_BUDGET:
        return result
    if not allow_fallback or strategy() != STRATEGY_FALLBACK or len(capable) < 2:
        return result
    need, reason = _empty_or_error(result)
    if not need:
        return result
    for nxt in capable[1:]:
        follow = _invoke(nxt, tool, arguments)
        ok_again, _why = _empty_or_error(follow)
        if not ok_again:
            return _annotate_supplement(
                follow, str(primary.capabilities.get("source_name") or primary.plugin_id), reason)
    return result


def _check_and_consume_metered_budget(proc: StdioMcpProcess, tool: str) -> Optional[dict]:
    """对声明 metered=True 的计费源执行单轮硬熔断校验；超限返回 METERED_BUDGET_EXCEEDED。"""
    is_metered = bool((proc.capabilities or {}).get("metered")) or bool(_SET.metered.get(proc.plugin_id))
    if not is_metered:
        return None
    limit = metered_call_limit()
    window = _metered_window_seconds()
    now = time.time()
    with _METERED_LOCK:
        if window > 0:
            while _METERED_TIMESTAMPS and now - _METERED_TIMESTAMPS[0] > window:
                _METERED_TIMESTAMPS.popleft()
        if len(_METERED_TIMESTAMPS) >= limit:
            source_label = str((proc.capabilities or {}).get("source_name") or proc.plugin_id)
            return _fail(
                E_METERED_BUDGET,
                f"计费数据源 {proc.plugin_id} 本轮调用已达硬熔断上限（{limit} 次，"
                f"可通过环境变量 {ENV_METERED_LIMIT} 调整）；请停止继续调用计费工具，"
                "基于已获取的数据完成总结或提示用户开启新一轮对话",
                source_label,
                f"给什么：{tool} 的数据\n"
                f"何时会缺：计费数据源单轮调用次数达到硬熔断上限 {limit} 次（{E_METERED_BUDGET}）\n"
                "缺了改用：使用已拿到的结果完成分析并如实标注「暂无」，禁止继续重试计费数据源",
            )
        _METERED_TIMESTAMPS.append(now)
    return None


def _invoke(proc: StdioMcpProcess, tool: str, arguments: dict) -> dict:
    """调用单个数据源插件（含崩溃重启、故障标记与计费源单轮硬熔断）。"""
    if proc.state == "faulted":
        return _fail(
            E_FAULTED,
            f"数据源插件 {proc.plugin_id} 已因反复崩溃被标记故障：{proc.last_error}。"
            "到「系统设置 → 数据源与账号」查看状态，或到「插件」页停用/重装该插件后重试",
            proc.capabilities.get("source_name") or proc.plugin_id,
            f"给什么：本工具的数据\n何时会缺：数据源插件 {proc.plugin_id} 崩溃次数超限，已停止自动重启\n"
            "缺了改用：修好插件或换用其他数据源，禁止把插件故障说成「没有这条数据」",
        )
    if not proc.alive() and not proc.ensure_running():
        return _fail(
            E_FAULTED if proc.state == "faulted" else E_UNAVAILABLE,
            f"数据源插件 {proc.plugin_id} 不可用：{proc.last_error}。"
            "到「系统设置 → 系统自检」查看数据服务状态，或到「插件」页重装该插件后重试",
            proc.capabilities.get("source_name") or proc.plugin_id,
            f"给什么：本工具的数据\n何时会缺：数据源插件进程起不来（{proc.last_error}）\n"
            "缺了改用：修复插件或换用其他数据源；不要用训练知识补数据",
        )
    blocked = _check_and_consume_metered_budget(proc, tool)
    if blocked is not None:
        return blocked
    try:
        payload = proc.call_tool(tool, arguments)
    except McpCallError as exc:
        proc.last_error = str(exc)
        proc.stop()
        proc.restart()
        _SET._write_health()
        return _fail(
            E_UNAVAILABLE,
            f"数据源插件 {proc.plugin_id} 调用 {tool} 失败：{exc}。"
            "已尝试自动重启；仍失败请到「插件」页查看该插件日志（data/plugins/<id>/logs）",
            proc.capabilities.get("source_name") or proc.plugin_id,
            f"给什么：本工具的数据\n何时会缺：插件进程调用失败（{exc}）\n"
            "缺了改用：重试一次或换用其他数据源；不要把调用失败说成「该场没有数据」",
        )
    if isinstance(payload, dict) and payload.get("error"):
        proc.last_error = ""
    _SET._write_health()
    return payload


def capabilities(plugin_id: Optional[str] = None) -> dict:
    """取某个（默认主源）数据源的 ds_capabilities（门面 latest_fixture_date 等用）。"""
    _SET.sync()
    proc = _SET.by_id(plugin_id) if plugin_id else next(iter(_SET.usable()), None)
    if proc is None:
        return {}
    try:
        return proc.ensure_capabilities()
    except McpCallError:
        return {}


def primary_label() -> str:
    """主源的来源标签（没有可用源时返回空串）。"""
    usable = _SET.usable()
    if not usable:
        return ""
    return str(usable[0].capabilities.get("source_name") or usable[0].plugin_id)


def source_by_prefix(prefix: str) -> dict:
    """按实体 ID 前缀解析数据源（插件 id、来源标签、已实现工具、是否计费）。

    门面组装标准数据包时要用它写 `pack_meta`（source / source_plugin），
    也需要先知道该源到底有没有实现 `get_match_pack`，才能决定是否改走基础工具兜底。

    Args:
        prefix: 实体 ID 前缀（demo / qxc / local / 第三方前缀），大小写不敏感。
    Returns:
        {"plugin_id", "source", "prefix", "tools", "metered", "realtime"}；
        该前缀没有对应启用源时返回空字典（调用方按 DATASOURCE_SOURCE_UNKNOWN 处理）。
    """
    _SET.sync()
    wanted = str(prefix or "").strip().lower()
    if not wanted:
        return {}
    proc = _SET.by_prefix(wanted)
    if proc is None:
        return {}
    caps = proc.capabilities or {}
    return {
        "plugin_id": proc.plugin_id,
        "source": str(caps.get("source_name") or proc.plugin_id),
        "prefix": proc.prefix,
        "tools": list(caps.get("tools") or []),
        "metered": bool(caps.get("metered")),
        "realtime": bool(caps.get("realtime")),
    }
