"""
球小策 Studio L3 插件后端样例：register(ctx) -> APIRouter

所属：plugin-templates/ui-panel/backend/plugin.py
职责：演示 L3 插件后端的正确写法——
- 只暴露一个 `register(ctx)` 入口，返回 APIRouter；Studio 把它挂到 `/api/plugins/<插件 id>/x/`
  （插件自定义端点的保留前缀），并自动套用统一外壳 `{code, msg, data, ai_note, request_id}`（端点直接返回业务数据即可）；
- 只使用 PluginContext 提供的能力（settings / secrets / call_tool / db / logger / ok / QxcError）；
- 导入失败不会拖垮 Studio：异常会被后端隔离并记进插件日志，插件页标红。

安全边界：后端代码在 Studio 进程内运行，等同本地代码执行。不要在这里读别的插件目录、
不要用 os.environ 绕过 secrets 读取本插件未声明的密钥。
"""

from __future__ import annotations

import typing

from fastapi import APIRouter

if typing.TYPE_CHECKING:
    # 只在类型检查时可见；运行时插件目录不会自动获得 SDK 包路径，
    # 写死 `from qxc_plugin_sdk import PluginContext` 会让插件在真机上导入失败。
    from qxc_plugin_sdk import PluginContext


def register(ctx: "PluginContext") -> APIRouter:
    """注册本插件的后端路由（Studio 在启用插件时调用）。

    Args:
        ctx: Studio 构造的插件上下文；只读使用，不要 retain 到模块级全局变量。

    Returns:
        绑定了本插件端点的 APIRouter（路径写相对插件根的形式，如 "/hello"）。
    """
    router = APIRouter()
    logger = ctx.logger

    @router.get("/hello")
    def hello() -> dict:
        """返回插件设置里的问候语与插件 id。

        给什么：`data.greeting`（设置页填的问候语，未填时回退「你好」）、`data.plugin_id`。
        何时会缺：设置项被用户清空时 greeting 取回退值；本端点不会失败，除非插件被停用（返回 PLUGIN_DISABLED）。
        缺了改用：到「设置 → 插件 → 界面面板样例插件」填「问候语」后重试。
        """
        greeting = str(ctx.settings.get("greeting") or "").strip() or "你好"
        logger.info("样例面板读取问候语成功")
        return {"greeting": greeting, "plugin_id": ctx.plugin_id}

    return router
