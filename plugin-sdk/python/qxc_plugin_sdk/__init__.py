"""
球小策 Studio 插件 SDK（Python 助手包，纯标准库）

所属：plugin-sdk/python/qxc_plugin_sdk/
用途：
- `mcp_ok` / `mcp_fail` / `coverage` / `note` / `judge_rows`：构造 MCP 契约返回外壳
  （成功 `{data, source, coverage, ai_note}`，失败 `{data: null, source, error:{type, fix}, ai_note}`）；
- `PluginContext`：L3 插件后端 `register(ctx)` 收到的上下文类型桩（只有类型与说明，无实现）。

导入方式（开发期把本目录加进 PYTHONPATH 即可；插件包内不要把本包当硬依赖）：

    import sys; sys.path.insert(0, "plugin-sdk/python")
    from qxc_plugin_sdk import PluginContext, mcp_fail, mcp_ok

约定变化时，`mcp-football/server.py` 的内置实现要同步改（两边同口径，见根 AGENTS.md 第 5.1 节）。
"""

from __future__ import annotations

from .context import PluginContext, PluginLogger, PluginSettings
from .envelope import MISSING_POLICY, coverage, judge_rows, mcp_fail, mcp_ok, note, sanitize

__all__ = [
    "MISSING_POLICY",
    "PluginContext",
    "PluginLogger",
    "PluginSettings",
    "coverage",
    "judge_rows",
    "mcp_fail",
    "mcp_ok",
    "note",
    "sanitize",
]

__version__ = "1.0.0"
