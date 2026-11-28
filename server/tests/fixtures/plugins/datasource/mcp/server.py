#!/usr/bin/env python3
"""夹具 L2 数据源插件：只实现 ds_capabilities 的最简 stdio MCP 服务（纯标准库）。

所属：server/tests/fixtures/plugins/datasource（插件体系回归夹具）。

职责：
- 按 qxc.datasource.v1 契约暴露 `ds_capabilities`，如实声明其余工具不支持；
- 用途只有一个：验证「数据源类插件不写进引擎 patch」（它由 football-data 门面调用，M4）。
"""
import json
import sys

SERVER_INFO = {"name": "qxc-fixture-datasource", "version": "1.0.0"}
DEFAULT_PROTOCOL = "2024-11-05"


def _send(message: dict) -> None:
    """向 stdout 写一条 JSON-RPC 消息。"""
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _capabilities() -> dict:
    """数据源能力声明（契约要求：不支持的工具如实声明不支持，不做空实现）。"""
    return {
        "data": {
            "spec_version": "qxc.datasource.v1",
            "source_id": "qxc-fixture-datasource",
            "supported": ["ds_capabilities"],
            "unsupported": [
                "search_teams", "get_team", "search_leagues", "list_fixtures", "get_fixture",
                "get_team_recent_fixtures", "get_h2h",
            ],
        },
        "source": "qxc-fixture-datasource",
        "coverage": {"status": "empty", "reason": "夹具数据源不含任何真实数据"},
        "ai_note": "这是插件夹具数据源，只用于验证挂载链路；不要用它做任何真实取数。",
    }


def _handle(msg: dict) -> None:
    """处理一条请求。"""
    method = str(msg.get("method") or "")
    mid = msg.get("id")
    params = msg.get("params") or {}
    if method == "initialize":
        _send({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": str(params.get("protocolVersion") or DEFAULT_PROTOCOL),
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        }})
        return
    if method in ("notifications/initialized", "initialized"):
        return
    if method == "ping":
        _send({"jsonrpc": "2.0", "id": mid, "result": {}})
        return
    if method == "tools/list":
        _send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [{
            "name": "ds_capabilities",
            "description": "夹具数据源的能力声明（只声明支持 ds_capabilities）。",
            "inputSchema": {"type": "object", "properties": {}, "required": []},
        }]}})
        return
    if method == "tools/call":
        if str(params.get("name") or "") != "ds_capabilities":
            if mid is not None:
                _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "夹具未实现该工具"}})
            return
        _send({"jsonrpc": "2.0", "id": mid, "result": {
            "content": [{"type": "text", "text": json.dumps(_capabilities(), ensure_ascii=False)}],
            "isError": False,
        }})
        return
    if mid is not None:
        _send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"未实现的方法：{method}"}})


def main() -> None:
    """主循环。"""
    print("[qxc-fixture-datasource] started (stdio)", file=sys.stderr, flush=True)
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        if isinstance(msg, dict):
            _handle(msg)


if __name__ == "__main__":
    main()
