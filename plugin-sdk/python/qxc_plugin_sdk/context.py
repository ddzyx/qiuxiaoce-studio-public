"""
球小策 Studio 插件 SDK：PluginContext 类型桩

所属：plugin-sdk/python/qxc_plugin_sdk/
职责：只做**类型提示与说明**，不含实现。L3 插件后端 `register(ctx)` 收到的真实对象由
Studio 后端（server/app/plugins/backend_host.py）创建；用本文件做编辑器补全与静态检查，
运行时不 import 本包（插件目录不会自动获得该包路径，写死 import 会让插件在真机上导入失败）。

写出正确签名的标准做法（模板 ui-panel 也是这么写的）：

    from __future__ import annotations

    import typing

    from fastapi import APIRouter

    if typing.TYPE_CHECKING:            # 只在类型检查时可见，运行时不导入
        from qxc_plugin_sdk import PluginContext

    def register(ctx: "PluginContext") -> APIRouter:
        router = APIRouter()

        @router.get("/hello")
        def hello() -> dict:
            return {"greeting": ctx.settings.get("greeting", "你好")}

        return router
"""

from __future__ import annotations

from typing import Any, Callable, Iterator, Mapping, Optional, Protocol

__all__ = ["PluginContext", "PluginLogger", "PluginSettings"]


class PluginSettings(Mapping[str, Any]):
    """插件设置（只读视图）。

    - 键来自 manifest 的 `settings_schema`，值由用户在插件设置页填写，存
      `<插件安装目录>/settings.json`；
    - **不是机密**：密钥不在这里，见 `PluginContext.secrets`；
    - 取值一律带默认值（`ctx.settings.get("greeting", "你好")`），设置项被用户清空时不要崩。
    """

    def get(self, key: str, default: Any = None) -> Any:  # pragma: no cover - 类型桩
        """按 key 取设置值，缺失返回 default。"""
        raise NotImplementedError

    def __getitem__(self, key: str) -> Any:  # pragma: no cover - 类型桩
        raise NotImplementedError

    def __iter__(self) -> Iterator[str]:  # pragma: no cover - 类型桩
        raise NotImplementedError

    def __len__(self) -> int:  # pragma: no cover - 类型桩
        raise NotImplementedError


class PluginLogger(Protocol):
    """插件日志器（写入插件日志，插件页可查看）。

    注意：日志一律走它或 stderr，**禁止 print 到 stdout**（L2 子进程的 stdout 是协议通道）。
    """

    def debug(self, msg: str, *args: Any, **kwargs: Any) -> None:  # pragma: no cover - 类型桩
        ...

    def info(self, msg: str, *args: Any, **kwargs: Any) -> None:  # pragma: no cover - 类型桩
        ...

    def warning(self, msg: str, *args: Any, **kwargs: Any) -> None:  # pragma: no cover - 类型桩
        ...

    def error(self, msg: str, *args: Any, **kwargs: Any) -> None:  # pragma: no cover - 类型桩
        ...


class PluginContext(Protocol):
    """L3 插件后端拿到的上下文（由 backend_host 构造，插件只读不建）。

    能力清单固定为下面几项，**没有**的不要臆造（例如不能直接开数据库连接、不能读别的插件目录）：

    - `plugin_id`：本插件 id（等于 manifest 的 id）。
    - `settings`：非机密设置（settings.json）。
    - `secrets`：**只能读到 manifest `permissions.secrets` 里声明过的键**；未声明的键取不到
      （返回 None / 抛 KeyError），不要用 `os.environ` 绕过。
    - `call_tool(name, arguments)`：经足球数据门面调用 MCP 工具（数据类取数一律走它，
      不要在插件里自己连数据源）。
    - `db`：插件私有 SQLite 连接（`<插件安装目录>/data/`），别的插件与本体的库都碰不到。
    - `logger`：插件日志器。
    - `ok(data, msg=None, ai_note=None)`：包一次 Studio 统一成功外壳；
      `QxcError("错误码", **上下文)` 抛业务错误（自动转成统一失败外壳）。
    - `emit_notification(title, body="", level="info")`：给界面发一条通知。
    """

    plugin_id: str
    settings: PluginSettings
    secrets: Mapping[str, Optional[str]]
    db: Any
    logger: PluginLogger

    def call_tool(self, name: str, arguments: Optional[Mapping[str, Any]] = None) -> Any:  # pragma: no cover - 类型桩
        """经足球数据门面调用 MCP 工具，返回门面已解包的 data；失败抛异常（含 type / fix）。"""
        raise NotImplementedError

    def ok(self, data: Any = None, msg: Optional[str] = None,  # pragma: no cover - 类型桩
           ai_note: Optional[str] = None) -> Any:
        """包一次统一成功外壳（等价于 server/app/contract 的 ok()）。"""
        raise NotImplementedError

    def emit_notification(self, title: str, body: str = "",  # pragma: no cover - 类型桩
                          level: str = "info") -> None:
        """向界面发通知（右下角弹窗 + 提示音 + 历史记录）。"""
        raise NotImplementedError


# `QxcError` 也在上下文说明内：插件抛出它的方式与本体一致，
# 这里给出签名提示，方便静态检查时引用。
QxcErrorFactory = Callable[..., Exception]
