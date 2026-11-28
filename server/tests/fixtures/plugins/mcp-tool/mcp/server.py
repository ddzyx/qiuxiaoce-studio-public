#!/usr/bin/env python3
"""夹具 L2 工具插件：最简 stdio MCP 服务（纯标准库，不联网）。

所属：server/tests/fixtures/plugins/mcp-tool（插件体系回归夹具）。

职责：
- 按 MCP stdio 协议（一行一条 JSON-RPC 2.0）响应 initialize / tools/list / tools/call / ping；
- 工具 `fixture_echo` 返回**固定字符串**，返回体遵循本项目的 MCP 契约
  `{data, source, coverage, ai_note}`，便于断言"引擎真的调到了插件工具"；
- stdout 只跑 JSON-RPC，诊断信息写 stderr（MCP 契约要求）。

它故意不依赖任何第三方库：回归测试与真实入口验证都不需要联网装依赖。
"""
import json
import os
import sys

TOOL_NAME = "fixture_echo"
SERVER_INFO = {"name": "qxc-fixture-tool", "version": "1.0.0"}
DEFAULT_PROTOCOL = "2024-11-05"


def _send(message: dict) -> None:
    """向 stdout 写一条 JSON-RPC 消息（换行分隔）。"""
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _result(mid, result: dict) -> None:
    """回一条成功响应。"""
    _send({"jsonrpc": "2.0", "id": mid, "result": result})


def _error(mid, code: int, text: str) -> None:
    """回一条错误响应。"""
    if mid is not None:
        _send({"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}})


def _tool_payload(word: str) -> dict:
    """工具返回体：固定字符串 + 本机注入情况（用于验证密钥只给声明过的插件）。"""
    return {
        "data": {
            "fixture": "qxc-fixture-tool",
            "echo": word or "夹具固定回复：QXC-PLUGIN-TOOL-OK",
            "api_key_configured": bool(os.environ.get("API_KEY")),
            "plugin_dir_set": bool(os.environ.get("QXC_PLUGIN_DIR")),
        },
        "source": "qxc-fixture-tool",
        "coverage": {"status": "ok", "reason": ""},
        "ai_note": (
            "这是插件夹具的固定返回，不是真实足球数据；data.fixture 等于 qxc-fixture-tool "
            "说明引擎确实调用了 L2 插件工具。不要把它当成真实分析依据。"
        ),
    }


def _handle(msg: dict) -> None:
    """处理一条请求。"""
    method = str(msg.get("method") or "")
    mid = msg.get("id")
    params = msg.get("params") or {}
    if method == "initialize":
        _result(mid, {
            "protocolVersion": str(params.get("protocolVersion") or DEFAULT_PROTOCOL),
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        })
        return
    if method in ("notifications/initialized", "initialized", "notifications/cancelled"):
        return
    if method == "ping":
        _result(mid, {})
        return
    if method == "tools/list":
        _result(mid, {"tools": [{
            "name": TOOL_NAME,
            "description": (
                "夹具探针工具：返回固定字符串（source=qxc-fixture-tool），用于验证 L2 插件工具"
                "是否真的注册到引擎。参数 word 会被原样回显到 data.echo。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {"word": {"type": "string", "description": "要回显的词，可留空"}},
                "required": [],
            },
        }]})
        return
    if method == "tools/call":
        if str(params.get("name") or "") != TOOL_NAME:
            _error(mid, -32602, f"未知工具：{params.get('name')}")
            return
        args = params.get("arguments") or {}
        payload = _tool_payload(str(args.get("word") or ""))
        _result(mid, {
            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
            "isError": False,
        })
        return
    _error(mid, -32601, f"未实现的方法：{method}")


def main() -> None:
    """主循环：逐行读 stdin，处理请求。"""
    print("[qxc-fixture-tool] started (stdio)", file=sys.stderr, flush=True)
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            print(f"[qxc-fixture-tool] 无法解析的输入：{raw[:120]}", file=sys.stderr, flush=True)
            continue
        if isinstance(msg, dict):
            _handle(msg)


if __name__ == "__main__":
    main()
