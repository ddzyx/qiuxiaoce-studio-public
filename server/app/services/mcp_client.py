"""MCP 足球数据服务客户端：FastMCP streamable-http 短会话调用封装。

供数据视图等后端路由直接取数（前端不直连 MCP）。
8601 服务由 qiuxiaoce-harness/mcp-football 提供。

返回口径（2026-10-27 起）：
- `call_tool` 原样返回工具结构 `{"data", "source", "coverage", "ai_note"}`（失败时 data=null +
  `error: {type, fix}`），路由层自行解包成 `{code, msg, data, ai_note}` 外壳；
- 后端非路由调用方（结算调度、材料实体验证）用 `unwrap(result)`：含 error 抛 RuntimeError
  （中文 ai_note + fix），否则取 data；不含 ai_note 的旧结构原样返回。
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

logger = logging.getLogger(__name__)

MCP_URL = "http://127.0.0.1:8601/mcp"
# 显式超时：连接 10s、SSE 读 60s、单次调用 60s——MCP 服务卡死时快速失败而非无限挂起
CONNECT_TIMEOUT = timedelta(seconds=10)
SSE_READ_TIMEOUT = timedelta(seconds=60)
CALL_TIMEOUT = timedelta(seconds=60)


async def ping() -> dict:
    """连通性探活：建立短会话并列出工具数（不查任何业务数据）。

    Returns:
        {"ok": True, "tools": n}

    Raises:
        RuntimeError: 服务不可达或初始化失败。
    """
    try:
        async with streamablehttp_client(
            MCP_URL, timeout=CONNECT_TIMEOUT, sse_read_timeout=SSE_READ_TIMEOUT
        ) as (read, write, _):
            async with ClientSession(read, write, read_timeout_seconds=CALL_TIMEOUT) as session:
                await session.initialize()
                tools = await session.list_tools()
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"数据服务暂不可用：{e}") from e
    return {"ok": True, "tools": len(tools.tools)}


async def call_tool(name: str, arguments: dict[str, Any] | None = None) -> Any:
    """调用一个 MCP 工具并返回结构化结果。

    每次调用建立短会话（initialize→call→关闭），无状态直连；
    本地回环开销可忽略，避免长会话生命周期管理。

    Args:
        name: 工具名（如 list_fixtures / get_team / search_teams）
        arguments: 工具参数

    Returns:
        工具返回的结构化内容（list/dict），解析失败时返回原始文本。

    Raises:
        RuntimeError: MCP 服务不可达、超时或工具返回错误。
    """
    try:
        async with streamablehttp_client(
            MCP_URL, timeout=CONNECT_TIMEOUT, sse_read_timeout=SSE_READ_TIMEOUT
        ) as (read, write, _):
            # mcp 1.x 的参数名是 read_timeout_seconds（不是 read_timeout）；
            # 写错会导致每次调用都在初始化处 TypeError，数据/账本面板全不可用。
            async with ClientSession(read, write, read_timeout_seconds=CALL_TIMEOUT) as session:
                await session.initialize()
                result = await session.call_tool(name, arguments or {})
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"数据服务暂不可用：{e}") from e

    if result.isError:
        text = result.content[0].text if result.content else "未知错误"
        raise RuntimeError(f"数据查询失败：{text}")

    # FastMCP 工具返回值经 structuredContent 原样透传
    if result.structuredContent is not None:
        sc = result.structuredContent
        # FastMCP 对非 dict 返回包 {"result": ...} 壳
        if isinstance(sc, dict) and set(sc.keys()) == {"result"}:
            return sc["result"]
        return sc
    if result.content:
        text = result.content[0].text
        try:
            return json.loads(text)
        except (json.JSONDecodeError, TypeError):
            return text
    return None


def unwrap(result: Any) -> Any:
    """解包 MCP 工具的统一返回外壳，供后端非路由调用方使用。

    Args:
        result: `call_tool` 的返回值（新结构 dict 或旧结构 list/dict/text）

    Returns:
        新结构下返回 `result["data"]`；不含 `ai_note` 的旧结构原样返回。

    Raises:
        RuntimeError: 外壳里带 `error`（业务拒绝/数据源不可用），
            消息为中文 ai_note + 可执行处置 fix。
    """
    if isinstance(result, dict) and "ai_note" in result:
        err = result.get("error")
        if isinstance(err, dict):
            kind = str(err.get("type") or "UNKNOWN")
            note = str(result.get("ai_note") or "").strip()
            fix = str(err.get("fix") or "").strip()
            detail = f"数据查询失败（{kind}）：{note}"
            raise RuntimeError(f"{detail}；处置：{fix}" if fix else detail)
        return result.get("data")
    return result


async def reset_metered_budget() -> bool:
    """通知本机 MCP 门面重置单轮计费数据源熔断计数；门面未启动或超时时静默返回 False，不阻断对话。"""
    parts = urlsplit(MCP_URL)
    base_path = parts.path.rstrip("/")
    if base_path.endswith("/mcp"):
        base_path = base_path[:-4]
    target_url = urlunsplit((parts.scheme, parts.netloc, f"{base_path}/internal/reset-metered-budget", "", ""))
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.post(target_url)
        return resp.status_code == 200
    except Exception as exc:  # noqa: BLE001
        logger.debug("重置 MCP 计费单轮计数跳过（%s）：%s", target_url, exc)
        return False
