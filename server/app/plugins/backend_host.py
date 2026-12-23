"""L3 插件后端宿主：PluginContext、按文件路径加载插件后端、动态挂载与摘除、插件 UI 静态服务。

所属：server/app/plugins。

职责：
1. **PluginContext**：L3 插件 `register(ctx)` 接收的显式受控能力入口，字段固定为
   `plugin_id` / `settings` / `secrets` / `call_tool` / `db` / `logger` / `ok` / `QxcError`
   / `emit_notification`（常规业务只经此访问插件私有库与已声明密钥）。
2. **加载**：按清单 `components.backend {entry, register}` 用 importlib **按文件路径**导模块
   （模块名 `qxc_plugin_<id 下划线>`，这样才能用相对资源、也不与本体模块重名），
   调 `register(ctx)` 拿 APIRouter，再**强制以 QxcRoute 重建**每条路由后塞进一个
   `Router` 作为该插件的子 ASGI 应用。
3. **挂载**：对外路径固定为 `/api/plugins/<id>/x/<插件自己的路径>`（`x/` 是插件自定义端点
   的保留前缀，避免与 `/api/plugins/<id>/settings`、`/secrets`、`/logs` 等管理端点打架）。
   分发由 `app/routers/plugin_host.py` 的 catch-all 路由完成：改写 path 后直接调用子应用，
   这样启停只改内存状态，不必在运行时增删 FastAPI 路由表（最稳妥，也避免路由注册顺序坑）。
4. **生命周期**：安装/更新/回滚/启停/卸载都会走 `mount.mount_all()`，本模块在那一处
   （`sync_all`）跟着重建：启用的 L3 插件加载、停用与卸载的摘除。导入或 register 失败
   只影响该插件（记插件日志，列表里 `backend_status=failed` + 中文 `backend_error`），
   **绝不影响 Studio 启动**。
5. **静态**：`/plugins/<id>/ui/<path>` 服务该插件前端构建产物目录下的文件（防路径穿越）。

安全边界说明：
L3 后端以 Python 模块形式加载并运行于 Studio 主进程内，与宿主共享同一进程内存与权限，
**不做运行时内存隔离承诺**（`PluginContext` 是开发契约边界而非运行时沙箱）。L3 插件的真实安全边界
由商店强制的 Ed25519 官方签名验签、云端静态代码安全扫描（拦截导入 `qxc_credentials` / `app.*` 及敏感路径）
与上架前人工代码审核共同保障；未签名 L3 插件仅在用户显式开启本机开发者模式自担风险时方可加载。

为什么插件端点要 `x/` 前缀与子应用：FastAPI 的 include_router 在 import 期就定死了路由表，
运行时动态增删既容易踩注册顺序（catch-all SPA 兜底会遮蔽后加的路由），也无法在摘除后
保证不再命中；catch-all 分发 + 内存状态检查可以做到「停用立即返回 PLUGIN_DISABLED」。

端点外壳：插件端点与本体同口径——统一 `{code, msg, data, ai_note, request_id}`。
插件开发者可以直接 `return {...}`，也可 `return ctx.ok(data, msg=..., ai_note=...)`；
宿主会给没写 ai_note 的端点补一段说明（哪来的插件、停用/失败各自的错误码、不要缓存）。
"""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import logging
import sqlite3
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

from fastapi import APIRouter
from fastapi.routing import APIRoute
from starlette.responses import FileResponse, Response
from starlette.routing import Match, Router

from ..contract import QxcError, QxcRoute, ok
from ..contract.envelope import Envelope
from . import manifest as manifest_mod
from . import mount, registry
from .errors import PluginError
from .installer import append_log, dev_mode as installer_dev_mode

logger = logging.getLogger("qxc.plugins.l3")

# 插件自定义端点的对外路径前缀：/api/plugins/<id>/x/<插件路径>
X_PREFIX = "x"
# 动态模块名前缀：qxc_plugin_<id 下划线>，与本体模块不会重名
MODULE_PREFIX = "qxc_plugin_"
# 插件私有 SQLite 文件名（落在 <插件运行目录>/data/ 下）
PLUGIN_DB_NAME = "plugin.db"
# 后端状态取值：ok 正常 / disabled 已停用 / failed 导入或注册失败
STATUS_OK = "ok"
STATUS_DISABLED = "disabled"
STATUS_FAILED = "failed"
# backend_error 截断长度（界面上标红用的中文短句）
ERROR_MAX = 200
# 通知队列容量（进程内环形缓冲：够界面轮询展示，不落盘、不占日志）
NOTIFY_MAX = 200


# ---------------------------------------------------------------------------
# 通知队列（PluginContext.emit_notification → 界面轮询 /api/plugin-host/notifications）
# ---------------------------------------------------------------------------

_NOTIFY: deque[dict] = deque(maxlen=NOTIFY_MAX)
_NOTIFY_LOCK = threading.Lock()
_NOTIFY_SEQ = 0
_LEVELS = ("info", "success", "warning", "error")


def emit_notification(plugin_id: str, title: str, body: str = "", level: str = "info") -> dict:
    """登记一条插件通知（插件后端主动告知界面用），返回登记项。

    Args:
        plugin_id: 插件 id。
        title: 标题（一句话）。
        body: 补充说明。
        level: info / success / warning / error（其他值按 info 处理）。
    Returns:
        {"seq", "plugin_id", "title", "body", "level", "at"}
    """
    global _NOTIFY_SEQ
    item = {
        "plugin_id": plugin_id,
        "title": str(title or "").strip()[:120] or "插件通知",
        "body": str(body or "").strip()[:500],
        "level": level if level in _LEVELS else "info",
        "at": int(time.time()),
    }
    with _NOTIFY_LOCK:
        _NOTIFY_SEQ += 1
        item["seq"] = _NOTIFY_SEQ
        _NOTIFY.append(item)
    append_log(plugin_id, "notify", f"{item['level']}: {item['title']}")
    return dict(item)


def pending_notifications(cursor: int = 0) -> dict:
    """取游标之后的通知（界面轮询用）。

    Args:
        cursor: 上次拿到的最大 seq；0 表示取当前全部（仅最近 NOTIFY_MAX 条）。
    Returns:
        {"items": [...], "cursor": 当前最大 seq}
    """
    try:
        since = int(cursor or 0)
    except (TypeError, ValueError):
        since = 0
    with _NOTIFY_LOCK:
        items = [dict(x) for x in _NOTIFY if int(x.get("seq") or 0) > since]
        head = _NOTIFY_SEQ
    return {"items": items, "cursor": head}


# ---------------------------------------------------------------------------
# PluginContext 的能力部件
# ---------------------------------------------------------------------------

class PluginSettings(Mapping):
    """插件非机密设置（只读视图，按文件 mtime 缓存后重读）。

    设置由用户在「插件 · 设置」里改，改完插件下一次读就要看到新值——所以不缓存整份字典，
    而是持有文件路径 + mtime，文件变了就重读。文件不存在 = 空设置（用户从没保存过）。
    """

    def __init__(self, plugin_id: str, path: Path):
        self._plugin_id = plugin_id
        self._path = Path(path)
        self._mtime = -1.0
        self._data: dict = {}

    def _load(self) -> dict:
        """按 mtime 重读设置文件；读不到按空设置处理（不让插件因脏文件崩掉）。"""
        try:
            mtime = self._path.stat().st_mtime
        except OSError:
            self._mtime = -1.0
            self._data = {}
            return self._data
        if mtime != self._mtime:
            try:
                import json

                data = json.loads(self._path.read_text(encoding="utf-8"))
                self._data = data if isinstance(data, dict) else {}
            except (OSError, ValueError):
                self._data = {}
            self._mtime = mtime
        return self._data

    def get(self, key: str, default: Any = None) -> Any:
        """取设置值，缺失返回 default（插件一律带默认值取，别假设用户填过）。"""
        return self._load().get(key, default)

    def __getitem__(self, key: str) -> Any:
        return self._load()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._load())

    def __len__(self) -> int:
        return len(self._load())

    def __repr__(self) -> str:
        """只报键名，不回显值（设置里不应有密钥，但没有理由把内容打进日志）。"""
        return f"<PluginSettings plugin={self._plugin_id} keys={sorted(self._load())}>"


class PluginSecrets(Mapping):
    """插件密钥视图：**只含清单 `permissions.secrets` 声明的短名**，值每次现读 B 类凭据文件。

    为什么每次现读而不是加载时快照：用户在插件页补填密钥后不必重启 Studio，
    下一次调用就该拿到新值；也避免把密钥值长期留在内存与插件模块全局里。
    """

    def __init__(self, plugin_id: str, declared: Mapping[str, str]):
        self._plugin_id = plugin_id
        # {短名: 实际键名 QXC_PLUGIN_<ID>_<短名>}
        self._declared = dict(declared)

    def _read(self, short: str) -> str | None:
        """现读一个密钥；未配置返回 None（不抛错，让插件自行决定是否必须）。"""
        import qxc_credentials

        value = qxc_credentials.get_credential(self._declared[short])
        return value or None

    @property
    def names(self) -> list[str]:
        """已声明的密钥短名清单。"""
        return sorted(self._declared)

    def get(self, key: str, default: Any = None) -> Any:
        """取已声明短名的值；未声明或未配置返回 default。"""
        if key not in self._declared:
            return default
        value = self._read(key)
        return default if value is None else value

    def __getitem__(self, key: str) -> str:
        if key not in self._declared:
            raise KeyError(
                f"密钥 {key} 未在清单 permissions.secrets 中声明；"
                f"已声明：{'、'.join(self.names) or '（无）'}"
            )
        value = self._read(key)
        if value is None:
            raise KeyError(f"密钥 {key} 已声明但用户尚未在本机填写（插件页 · 密钥）")
        return value

    def __iter__(self) -> Iterator[str]:
        return iter(self._declared)

    def __len__(self) -> int:
        return len(self._declared)

    def __repr__(self) -> str:
        """只报短名，绝不回显值。"""
        return f"<PluginSecrets plugin={self._plugin_id} declared={self.names}>"


class PluginDB:
    """插件私有 SQLite（`<插件运行目录>/data/plugin.db`），别的插件与本体的库都碰不到。

    连接按线程惰性建（FastAPI 的同步端点跑在线程池，共享一个连接会踩
    `SQLite objects created in a thread can only be used in that same thread`）。
    插件的 DDL/DML 自己负责；写操作默认立即提交，避免插件忘记 commit 后数据"消失"。
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self._local = threading.local()
        self._conns: list[sqlite3.Connection] = []
        self._lock = threading.Lock()

    def connect(self) -> sqlite3.Connection:
        """当前线程的连接（首次调用时建库目录与连接）。"""
        conn = getattr(self._local, "conn", None)
        if conn is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.path), timeout=10)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA foreign_keys=ON")
            except sqlite3.Error:
                pass  # PRAGMA 失败不影响读写，不因此让插件整个不可用
            self._local.conn = conn
            with self._lock:
                self._conns.append(conn)
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        """`ctx.db.conn` 简写：等同于 `ctx.db.connect()`。"""
        return self.connect()

    def execute(self, sql: str, params: tuple | list = ()) -> sqlite3.Cursor:
        """执行一条写语句并提交，返回游标（`cursor.lastrowid` 可拿到新行 id）。"""
        conn = self.connect()
        cur = conn.execute(sql, params)
        conn.commit()
        return cur

    def query(self, sql: str, params: tuple | list = ()) -> list[dict]:
        """执行查询并把行转成字典列表（插件不用关心 sqlite3.Row 的取值方式）。"""
        cur = self.connect().execute(sql, params)
        return [dict(row) for row in cur.fetchall()]

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """事务块：`with ctx.db.transaction() as conn:`，异常回滚、正常提交。"""
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def close(self) -> None:
        """关闭本插件已建的全部连接（卸载/停用时调用；失败不抛，插件目录可能已被删）。"""
        with self._lock:
            conns, self._conns = self._conns, []
        for conn in conns:
            try:
                conn.close()
            except sqlite3.Error:
                continue
        self._local = threading.local()


class PluginLogger:
    """插件日志器：写插件自己的日志文件（插件页「日志」可看），同时进后端 logging。

    注意：日志一律走它或 stderr——L2 子进程的 stdout 是 JSON-RPC 通道，print 会打断协议；
    L3 是进程内代码，没有这个限制，但也别往日志里写密钥（日志会被用户复制出来排查）。
    """

    def __init__(self, plugin_id: str):
        self._plugin_id = plugin_id
        self._std = logging.getLogger(f"qxc.plugin.{plugin_id}")

    def _write(self, level: str, msg: str, args: tuple) -> None:
        """格式化后同时落插件日志与后端 logging。"""
        text = str(msg)
        if args:
            try:
                text = text % args
            except (TypeError, ValueError):
                text = " ".join([text] + [str(a) for a in args])
        append_log(self._plugin_id, f"l3.{level}", text[:1000])
        getattr(self._std, level if level in ("debug", "info", "warning", "error") else "info")(text)

    def debug(self, msg: str, *args: Any, **kwargs: Any) -> None:
        """调试级日志。"""
        self._write("debug", msg, args)

    def info(self, msg: str, *args: Any, **kwargs: Any) -> None:
        """信息级日志。"""
        self._write("info", msg, args)

    def warning(self, msg: str, *args: Any, **kwargs: Any) -> None:
        """警告级日志。"""
        self._write("warning", msg, args)

    def error(self, msg: str, *args: Any, **kwargs: Any) -> None:
        """错误级日志。"""
        self._write("error", msg, args)


def _run_async(factory: Callable[[], Any]) -> Any:
    """在同步上下文里跑一个协程工厂。

    Args:
        factory: 无参可调用，返回协程（每次调用新建协程，便于必要时重跑）。
    Returns:
        协程结果。
    Raises:
        协程内抛出的异常原样上抛。

    为什么要分两种：插件端点是同步函数（跑在线程池，通常没有事件循环），直接
    `asyncio.run` 即可；但异步端点或插件自己起的线程里可能已经有运行中的循环，
    此时 `asyncio.run` 会抛 "cannot be called from a running event loop"，
    所以另起线程跑一个新循环。
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(factory())

    box: dict[str, Any] = {}

    def runner() -> None:
        """子线程里跑一个新事件循环。"""
        try:
            box["value"] = asyncio.run(factory())
        except BaseException as e:  # noqa: BLE001  原样带回主线程
            box["error"] = e

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box.get("value")


class PluginContext:
    """L3 插件后端受控能力上下文（由宿主构造，插件只读使用，**不要**存到模块级全局）。

    公开能力清单固定为：`plugin_id` / `settings` / `secrets` / `call_tool` / `db` /
    `logger` / `ok` / `QxcError` / `emit_notification`。L3 后端运行于主进程内，
    安全边界由官方 Ed25519 签名、云端静态扫描与人工审核保障，插件代码应仅通过上述受控接口访问资源。
    """

    def __init__(self, plugin_id: str, entry: dict):
        plugin_root = registry.plugin_root(plugin_id)
        self.plugin_id = plugin_id
        self.settings = PluginSettings(plugin_id, plugin_root / "settings.json")
        self.secrets = PluginSecrets(plugin_id, manifest_mod.secret_keys(entry.get("manifest") or {}))
        self.db = PluginDB(plugin_root / "data" / PLUGIN_DB_NAME)
        self.logger = PluginLogger(plugin_id)
        # 契约对象直接引用（与本体完全同口径，插件不用自己拼外壳）
        self.ok = ok
        self.QxcError = QxcError

    def call_tool(self, name: str, arguments: Mapping[str, Any] | None = None) -> Any:
        """经足球数据门面调用 MCP 工具，返回**已解包**的 data。

        Args:
            name: 工具名（如 list_fixtures / get_team / search_teams）。
            arguments: 工具参数。
        Returns:
            门面外壳里的 data（契约 `{data, source, coverage, ai_note}` 的 data 部分）。
        Raises:
            RuntimeError: 门面不可达或工具返回 error（消息为中文 ai_note + 可直接执行的 fix）。
        """
        from ..services import mcp_client

        result = _run_async(lambda: mcp_client.call_tool(name, dict(arguments or {})))
        return mcp_client.unwrap(result)

    def emit_notification(self, title: str, body: str = "", level: str = "info") -> None:
        """向界面发一条通知（界面在插件页轮询后弹出，同时落插件日志）。

        Args:
            title: 标题（一句话）。
            body: 补充说明。
            level: info / success / warning / error。
        """
        emit_notification(self.plugin_id, title, body, level)

    def __repr__(self) -> str:
        """只报插件 id 与声明的密钥短名，不含任何值。"""
        return f"<PluginContext plugin={self.plugin_id} secrets={self.secrets.names}>"


# ---------------------------------------------------------------------------
# 已加载插件登记（进程内状态）
# ---------------------------------------------------------------------------

class LoadedPlugin:
    """一个已加载（或加载失败）的 L3 插件后端。

    Attributes:
        plugin_id: 插件 id。
        status: ok / disabled / failed。
        error: 失败原因（中文短句，界面标红用）；ok 时为空串。
        signature: 加载时用的「版本 + 入口文件 mtime」，用来判断是否需要重载。
        asgi: 子 ASGI 应用（status=ok 且有路由时非 None）。
        route_count: 注册成功的端点数。
        ctx: PluginContext（保留引用，卸载时用来关连接）。
    """

    def __init__(self, plugin_id: str, status: str, error: str = "",
                 signature: tuple | None = None, asgi: Router | None = None,
                 route_count: int = 0, ctx: PluginContext | None = None,
                 module_name: str = ""):
        self.plugin_id = plugin_id
        self.status = status
        self.error = error[:ERROR_MAX]
        self.signature = signature
        self.asgi = asgi
        self.route_count = route_count
        self.ctx = ctx
        self.module_name = module_name

    def __repr__(self) -> str:
        """状态摘要（不含路径以外的敏感信息）。"""
        return f"<LoadedPlugin {self.plugin_id} status={self.status} routes={self.route_count}>"


_STATE: dict[str, LoadedPlugin] = {}
_STATE_LOCK = threading.RLock()


def _signature(entry: dict, root: Path, entry_file: Path) -> tuple:
    """加载签名：版本 + 内容目录 + 入口文件绝对路径与 mtime（开发者模式改文件即重载）。"""
    try:
        mtime = entry_file.stat().st_mtime_ns
    except OSError:
        mtime = 0
    return (str(entry.get("version") or ""), str(root), str(entry_file), mtime)


def _plugin_note(plugin_id: str, endpoint_name: str) -> str:
    """宿主给插件端点补的默认 ai_note（三段式：给什么 / 何时会缺 / 下一步）。"""
    return (
        f"返回 data：插件 {plugin_id} 的端点 {endpoint_name} 自己的业务数据，字段含义见该插件文档。"
        "何时会缺：插件被停用返回 PLUGIN_DISABLED、插件后端导入或注册失败返回 PLUGIN_BACKEND_FAILED、"
        "插件自身业务错误按它抛出的错误码返回；这些情况都没有 data，不要把它当成空结果。"
        "下一步：先用 GET /api/plugins 看该插件的 backend_status 与 backend_error，"
        "停用就去插件页启用，failed 看插件日志；不要在插件更新后缓存本接口结构，字段可能随版本变化。"
    )


def _wrap_endpoint(func: Callable, plugin_id: str) -> Callable:
    """给插件端点套上「未写 ai_note 就补宿主说明」的包装（Response / Envelope 原样放行）。

    Args:
        func: 插件端点函数。
        plugin_id: 插件 id（写进补的说明里，便于调用方对上插件）。
    Returns:
        包装后的端点（functools.wraps 保留签名，FastAPI 的参数注入不受影响）。
    """

    def _fill(result: Any) -> Any:
        if isinstance(result, (Response, Envelope)):
            return result
        return ok(result, ai_note=_plugin_note(plugin_id, func.__name__))

    import functools
    import inspect

    if inspect.iscoroutinefunction(func):
        @functools.wraps(func)
        async def async_wrapper(*args, **kwargs):
            return _fill(await func(*args, **kwargs))

        return async_wrapper

    @functools.wraps(func)
    def sync_wrapper(*args, **kwargs):
        return _fill(func(*args, **kwargs))

    return sync_wrapper


def _rebuild_router(raw: APIRouter, plugin_id: str) -> tuple[APIRouter, list[str]]:
    """把插件自带的 APIRouter **强制**改造成 QxcRoute 路由表。

    为什么重建而不是给现成路由换类：APIRoute 在构造时就把 dependant/response_field 算好了，
    改 `route.route_class` 只影响后续新增的路由；重建是把同一个 endpoint 交给
    `APIRouter(route_class=QxcRoute)`，保证统一外壳一定生效。

    Args:
        raw: 插件 register() 返回的 APIRouter。
        plugin_id: 插件 id（写进默认 ai_note）。
    Returns:
        (新 APIRouter, 被跳过的非 HTTP 路由说明列表)
    """
    out = APIRouter(route_class=QxcRoute)
    skipped: list[str] = []
    for route in raw.routes:
        if not isinstance(route, APIRoute):
            skipped.append(f"{type(route).__name__}({getattr(route, 'path', '?')})")
            continue
        methods = sorted(m for m in (route.methods or {"GET"}) if m != "HEAD") or ["GET"]
        kwargs: dict[str, Any] = {
            "name": route.name,
            "tags": list(route.tags or []),
            "dependencies": list(route.dependencies or []),
            "summary": route.summary,
            "description": route.description,
            "response_description": route.response_description,
            "responses": route.responses,
            "deprecated": route.deprecated,
            "operation_id": route.operation_id,
            "include_in_schema": route.include_in_schema,
        }
        if route.status_code is not None:
            kwargs["status_code"] = route.status_code
        out.add_api_route(route.path, _wrap_endpoint(route.endpoint, plugin_id), methods=methods, **kwargs)
    return out, skipped


def _unload(plugin_id: str) -> None:
    """摘除一个插件的后端（关库连接、从 sys.modules 里移除模块）。"""
    with _STATE_LOCK:
        loaded = _STATE.pop(plugin_id, None)
    if loaded is None:
        return
    if loaded.ctx is not None:
        try:
            loaded.ctx.db.close()
        except Exception:  # noqa: BLE001  关连接失败不影响摘除
            logger.warning("插件 %s 的私有库连接关闭失败", plugin_id)
    if loaded.module_name:
        sys.modules.pop(loaded.module_name, None)


def _fail(plugin_id: str, message: str) -> LoadedPlugin:
    """记录一次失败（不抛，隔离在该插件内），并写插件日志。"""
    text = (message or "插件后端加载失败").strip()[:ERROR_MAX]
    logger.warning("插件 %s 的后端不可用：%s", plugin_id, text)
    append_log(plugin_id, "l3.failed", text)
    loaded = LoadedPlugin(plugin_id, STATUS_FAILED, text)
    with _STATE_LOCK:
        _STATE[plugin_id] = loaded
    return loaded


_L3_FORBIDDEN_MODULE_PREFIXES = (
    "qxc_credentials",
    "app.auth",
    "app.services.creator_service",
    "app.services.credential_guard",
    "app.engine",
)
_L3_FORBIDDEN_PATH_TOKENS = (
    "credentials.env",
    ".env.build",
    ".env.test",
    "server/.env",
    "server\\.env",
)


def _match_forbidden_module(name: str) -> bool:
    clean = (name or "").strip()
    return any(clean == prefix or clean.startswith(prefix + ".") for prefix in _L3_FORBIDDEN_MODULE_PREFIXES)


def _audit_l3_backend_ast(root: Path) -> list[str]:
    """对 L3 后端目录做本机 AST 静态安全检查，拦截直连本机凭据模块或敏感凭据路径的代码。"""
    hits: list[str] = []
    try:
        root_resolved = root.resolve()
    except OSError:
        return hits
    for py_file in sorted(root.rglob("*.py")):
        if py_file.is_symlink() or not py_file.is_file():
            continue
        try:
            real = py_file.resolve()
            if real != root_resolved and root_resolved not in real.parents:
                continue
            src = py_file.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(py_file))
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        rel = py_file.relative_to(root).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if _match_forbidden_module(alias.name):
                        hits.append(f"{rel}:{node.lineno} 禁止导入 {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod = (node.module or "").strip()
                if _match_forbidden_module(mod):
                    hits.append(f"{rel}:{node.lineno} 禁止从 {mod} 导入")
                elif mod:
                    for alias in node.names:
                        full = f"{mod}.{alias.name}"
                        if _match_forbidden_module(full):
                            hits.append(f"{rel}:{node.lineno} 禁止导入 {full}")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                for token in _L3_FORBIDDEN_PATH_TOKENS:
                    if token in node.value:
                        hits.append(f"{rel}:{node.lineno} 禁止引用敏感路径 {token}")
                        break
    return hits


def _load(plugin_id: str, entry: dict) -> LoadedPlugin:
    """加载（或按签名复用）一个已启用 L3 插件的后端。

    Args:
        plugin_id: 插件 id。
        entry: 登记项（含 manifest）。
    Returns:
        LoadedPlugin（status=ok 或 failed）。任何异常都收敛成 failed，不向上抛。
    """
    manifest_ = entry.get("manifest") or {}
    spec = (manifest_.get("components") or {}).get("backend")
    if not spec:
        _unload(plugin_id)
        return LoadedPlugin(plugin_id, STATUS_DISABLED, "")

    root = mount.entry_dir(entry)
    if root is None:
        _unload(plugin_id)
        return _fail(plugin_id, "插件内容目录不存在（版本目录被删？重新安装该插件）")

    entry_file = Path(root) / manifest_mod.component_dir(spec["entry"])
    if not entry_file.is_file():
        _unload(plugin_id)
        return _fail(plugin_id, f"后端入口文件不存在：{spec['entry']}")

    signature = _signature(entry, Path(root), entry_file)
    with _STATE_LOCK:
        previous = _STATE.get(plugin_id)
    if previous is not None and previous.signature == signature and previous.status == STATUS_OK:
        return previous

    _unload(plugin_id)
    if not installer_dev_mode():
        hits = _audit_l3_backend_ast(Path(root))
        if hits:
            return _fail(
                plugin_id,
                f"本地安全检查拦截：{'; '.join(hits[:3])}（非开发者模式禁止 L3 插件访问本机凭据模块）",
            )
    module_name = MODULE_PREFIX + plugin_id.replace("-", "_")
    sys.modules.pop(module_name, None)
    ctx = PluginContext(plugin_id, entry)
    # 插件内容目录临时进 sys.path：允许插件用它自己的同目录模块（加载完即摘掉，
    # 避免多个插件的同名文件互相遮蔽）
    sys.path.insert(0, str(root))
    try:
        module_spec = importlib.util.spec_from_file_location(module_name, entry_file)
        if module_spec is None or module_spec.loader is None:
            return _fail(plugin_id, "后端入口文件无法作为 Python 模块加载（检查扩展名与语法）")
        module = importlib.util.module_from_spec(module_spec)
        sys.modules[module_name] = module
        module_spec.loader.exec_module(module)
        register = getattr(module, spec.get("register") or "register", None)
        if not callable(register):
            return _fail(plugin_id, f"后端入口里没有 {spec.get('register') or 'register'}() 函数")
        raw_router = register(ctx)
        if raw_router is None:
            # 约定允许：register() 返回 None = 本插件不挂后端路由（只有前端面板）
            append_log(plugin_id, "l3.loaded", "register 返回 None：未挂载任何端点")
            loaded = LoadedPlugin(plugin_id, STATUS_OK, "", signature, None, 0, ctx, module_name)
            with _STATE_LOCK:
                _STATE[plugin_id] = loaded
            return loaded
        if not isinstance(raw_router, APIRouter):
            return _fail(plugin_id, f"register() 必须返回 APIRouter（当前 {type(raw_router).__name__}）")
        router, skipped = _rebuild_router(raw_router, plugin_id)
        for item in skipped:
            logger.info("插件 %s 的后端路由 %s 不是 HTTP 端点，已跳过", plugin_id, item)
        asgi = Router(routes=router.routes)
        append_log(plugin_id, "l3.loaded", f"routes={len(router.routes)}")
        loaded = LoadedPlugin(plugin_id, STATUS_OK, "", signature, asgi, len(router.routes), ctx, module_name)
        with _STATE_LOCK:
            _STATE[plugin_id] = loaded
        return loaded
    except Exception as e:  # noqa: BLE001  插件代码任何异常都只影响它自己
        sys.modules.pop(module_name, None)
        return _fail(plugin_id, f"{type(e).__name__}: {e}")
    finally:
        try:
            sys.path.remove(str(root))
        except ValueError:
            pass


def _mark_disabled(plugin_id: str) -> None:
    """停用：摘除后端并记录为 disabled（对外表现为 PLUGIN_DISABLED）。"""
    _unload(plugin_id)
    with _STATE_LOCK:
        _STATE[plugin_id] = LoadedPlugin(plugin_id, STATUS_DISABLED, "")


def sync_all(force: bool = False) -> dict:
    """按登记表重建全部 L3 后端（幂等；由 mount.mount_all 在每次生命周期变更后调用）。

    Args:
        force: 忽略签名缓存，全部重新导入（开发者模式改了文件但时间戳没变时用）。
    Returns:
        {"loaded": 成功数, "failed": 失败数, "disabled": 停用数}

    并发注意：插件代码（import + register）在**不持锁**的情况下执行——插件可能在 register 里
    做耗时初始化，持锁会让此刻的插件接口请求一起排队。状态表只在读写的瞬间加锁。
    """
    entries = registry.all_entries()
    loaded = failed = disabled = 0
    for plugin_id, entry in sorted(entries.items()):
        components = (entry.get("manifest") or {}).get("components") or {}
        if not components.get("backend"):
            with _STATE_LOCK:
                _STATE.pop(plugin_id, None)
            continue
        if not entry.get("enabled"):
            with _STATE_LOCK:
                current = _STATE.get(plugin_id)
            if force or current is None or current.status != STATUS_DISABLED:
                _mark_disabled(plugin_id)
            disabled += 1
            continue
        if force:
            _unload(plugin_id)
        result = _load(plugin_id, entry)
        if result.status == STATUS_OK:
            loaded += 1
        else:
            failed += 1
    # 已卸载/已不存在的插件：清掉残留状态，避免 dispatcher 命到旧子应用
    with _STATE_LOCK:
        leftovers = [pid for pid in _STATE if pid not in entries]
    for plugin_id in leftovers:
        _unload(plugin_id)
    return {"loaded": loaded, "failed": failed, "disabled": disabled}


def load_all() -> dict:
    """启动时加载全部已启用 L3 插件（lifespan 调用，失败只记日志）。"""
    try:
        result = sync_all(force=True)
    except Exception:  # noqa: BLE001  插件体系整体异常不得拖垮 Studio 启动
        logger.exception("L3 插件后端加载失败（不影响 Studio 启动，插件页会标红）")
        return {"loaded": 0, "failed": 0, "disabled": 0}
    if result["loaded"] or result["failed"]:
        logger.info("L3 插件后端：成功 %s，失败 %s，停用 %s",
                    result["loaded"], result["failed"], result["disabled"])
    return result


def status(plugin_id: str) -> tuple[str, str]:
    """该插件的后端状态与失败原因（列表/详情接口用）。

    Returns:
        (status, error)：非 L3 后端插件返回 ("", "")——没有后端就没有状态可报。
    """
    entry = registry.get(plugin_id)
    if not entry:
        return ("", "")
    if not (((entry.get("manifest") or {}).get("components") or {}).get("backend")):
        return ("", "")
    with _STATE_LOCK:
        loaded = _STATE.get(plugin_id)
    if loaded is None:
        return (STATUS_DISABLED if not entry.get("enabled") else STATUS_FAILED,
                "" if not entry.get("enabled") else "后端尚未加载（可重启 Studio 或重新启用该插件）")
    return (loaded.status, loaded.error)


def route_count(plugin_id: str) -> int:
    """该插件已注册的端点数（详情接口展示用）。"""
    with _STATE_LOCK:
        loaded = _STATE.get(plugin_id)
    return loaded.route_count if loaded else 0


def sub_app(plugin_id: str) -> Router:
    """取插件的子 ASGI 应用（分发路由用）。

    Raises:
        QxcError: PLUGIN_NOT_FOUND（未安装）/ PLUGIN_DISABLED（已停用）/
                  PLUGIN_BACKEND_FAILED（后端导入或注册失败）。
    """
    entry = registry.get(plugin_id)
    if not entry:
        raise QxcError("PLUGIN_NOT_FOUND", plugin_id=plugin_id)
    has_backend = bool(((entry.get("manifest") or {}).get("components") or {}).get("backend"))
    if not has_backend:
        raise QxcError(
            "PLUGIN_NOT_FOUND",
            plugin_id=plugin_id,
            detail=f"插件 {plugin_id} 没有声明 components.backend，因此没有插件自定义端点",
        )
    if not entry.get("enabled"):
        raise QxcError("PLUGIN_DISABLED", plugin_id=plugin_id)
    with _STATE_LOCK:
        loaded = _STATE.get(plugin_id)
    if loaded is None:
        # 启动后新装/刚启用的插件：这里补一次加载，避免必须重启才可用
        loaded = _load(plugin_id, entry)
    if loaded.status == STATUS_FAILED:
        raise QxcError("PLUGIN_BACKEND_FAILED", plugin_id=plugin_id, detail=loaded.error)
    if loaded.asgi is None:
        raise QxcError(
            "PLUGIN_NOT_FOUND",
            plugin_id=plugin_id,
            detail=f"插件 {plugin_id} 的 register() 没有返回任何端点",
        )
    return loaded.asgi


# ---------------------------------------------------------------------------
# 前端静态资源：/plugins/<id>/ui/<path>
# ---------------------------------------------------------------------------

def ui_root(plugin_id: str, entry: dict | None = None) -> Path | None:
    """插件前端产物的根目录（清单 `components.frontend.entry` 所在目录）。

    安全边界：前端入口必须位于插件子目录下；若 parent 退化为插件根目录（防遗留/手改清单），
    直接返回 None，绝不把 qxc-plugin.json 或 backend.py 暴露给静态路由。

    Returns:
        目录路径；没有前端组件或目录不合规/不存在时返回 None。
    """
    entry = entry or registry.get(plugin_id) or {}
    spec = ((entry.get("manifest") or {}).get("components") or {}).get("frontend")
    if not spec:
        return None
    root = mount.entry_dir(entry)
    if root is None:
        return None
    root_resolved = Path(root).resolve()
    target = Path(root) / manifest_mod.component_dir(spec["entry"])
    parent = target.parent
    try:
        parent_resolved = parent.resolve()
        parent_resolved.relative_to(root_resolved)
    except ValueError:
        return None
    if parent_resolved == root_resolved:
        return None
    return parent if parent.is_dir() else None


def frontend_entry_url(plugin_id: str, manifest_: dict) -> str | None:
    """前端入口的对外 URL（插件由宿主 `import()` 这一个模块）。

    Args:
        plugin_id: 插件 id。
        manifest_: 规范化清单。
    Returns:
        `/plugins/<id>/ui/<入口文件名>`；没有前端组件返回 None。
    """
    spec = (manifest_.get("components") or {}).get("frontend")
    if not spec:
        return None
    name = Path(spec["entry"]).name
    return f"/plugins/{plugin_id}/ui/{name}"


def register_ui_static(app) -> None:
    """在 FastAPI 应用上注册插件前端静态路由（必须在 SPA 兜底路由之前调用）。

    Args:
        app: FastAPI 应用。

    安全：
    - 停用插件立即返回 PLUGIN_DISABLED，不再对外暴露静态前端脚本；
    - 请求路径先 resolve，再校验仍在插件前端产物目录内——`..`、绝对路径、
      符号链接指向包外都会被判 404，不做「拼字符串然后 open」；
    - 响应头附 `X-Content-Type-Options: nosniff`，禁止浏览器 MIME 嗅探。
    """

    @app.get("/plugins/{plugin_id}/ui/{file_path:path}", include_in_schema=False)
    async def plugin_ui_file(plugin_id: str, file_path: str):
        """服务插件前端的构建产物文件（index.js 等）。"""
        entry = registry.get(plugin_id)
        if not entry:
            raise QxcError("PLUGIN_NOT_FOUND", plugin_id=plugin_id)
        if not entry.get("enabled"):
            raise QxcError("PLUGIN_DISABLED", plugin_id=plugin_id)
        root = ui_root(plugin_id, entry)
        if root is None:
            raise QxcError("NOT_FOUND", resource="插件前端产物")
        base = root.resolve()
        candidate = (base / file_path).resolve()
        try:
            candidate.relative_to(base)
        except ValueError:
            raise QxcError("NOT_FOUND", resource="文件")
        if not candidate.is_file():
            raise QxcError("NOT_FOUND", resource="文件")
        # no-cache：插件更新后浏览器必须立刻拿到新产物；nosniff：禁止浏览器 MIME 嗅探
        return FileResponse(
            candidate,
            headers={
                "Cache-Control": "no-cache",
                "X-Content-Type-Options": "nosniff",
            },
        )
