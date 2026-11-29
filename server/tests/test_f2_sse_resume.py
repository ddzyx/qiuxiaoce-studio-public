"""F2 SSE 事件流测试：事件 seq/id 帧、断线重连重放、结束后 409、断连后落库解耦。

前置：singleton.py 已在 8620 运行，server/.env 已配 CPA_API_KEY，MCP 8601 在跑。

模式口径：新会话默认 mode=agent（深度推演），可直接验证引擎通路的断线重连（tool_call 等引擎事件）。
直连通路的重连与停止由 tests/test_direct_chat.py 与 registry 单元覆盖。

用法：
    cd studio/server
    ../.venv/bin/python tests/test_f2_sse_resume.py
"""
import json
import os
import sys
import time

import httpx

# 基址可覆盖（QXC_TEST_BASE_URL）：会发真实消息，须指向隔离实例
BASE = os.environ.get("QXC_TEST_BASE_URL", "http://127.0.0.1:8620")
passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录一条断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def test_registry_unit() -> None:
    """运行注册表纯内存行为：seq 递增/重放/退订/摘除。"""
    print("== 1. RunRegistry 单元 ==")
    sys.path.insert(0, str(__file__.rsplit("/", 2)[0]))
    from app.services.run_registry import RunRegistry

    reg = RunRegistry()
    h = reg.try_begin(1)
    check("首次抢运行权成功", h is not None)
    # 会话互斥：同一会话第二次抢应当被拒（同会话不并发跑两轮）
    check("同会话重复抢被拒", reg.try_begin(1) is None)
    f1 = h.publish({"type": "tool_call", "data": {"name": "t1"}})
    f2 = h.publish({"type": "notification", "data": {"text": "x"}})
    check("seq 自增", f1["seq"] == 1 and f2["seq"] == 2)

    replay, q = h.subscribe(1)
    check("last_seq=1 重放 1 条", len(replay) == 1 and replay[0]["seq"] == 2)
    f3 = h.publish({"type": "text", "data": {"text": "done"}})
    check("订阅后实时收到", q.get_nowait()["seq"] == 3)

    h.unsubscribe(q)
    h.publish({"type": "raw", "data": {}})
    check("退订后不再收", q.empty())

    check("get 进行中", reg.get(1) is h)
    reg.end(1, h)
    check("end 后摘除", reg.get(1) is None)
    # 句柄感知：旧句柄收尾不该摘掉后来登记的新句柄（同会话连发场景）
    h_new = reg.try_begin(1)
    reg.end(1, h)
    check("旧句柄收尾不影响新句柄", reg.get(1) is h_new)
    reg.end(1, h_new)
    # 运行结束后可再次抢到（停止/完成后允许重新发消息）
    check("结束后可重新开始", reg.try_begin(1) is not None)


def _drain_sse(resp) -> tuple[list[dict], int]:
    """读取 SSE 流到结束，返回（事件列表, 最大 seq）。"""
    events: list[dict] = []
    last_seq = 0
    for line in resp.iter_lines():
        if line.startswith("id: "):
            last_seq = int(line[4:])
        elif line.startswith("data: "):
            events.append(json.loads(line[6:]))
    return events, last_seq


def test_event_classification() -> None:
    """事件分型：descriptor/todo-write/委派工具调用的映射（F2 实测定版）。

    2026-10-05 起 _format_notice 返回事件列表（一条通知可展开多个工具调用），
    断言按首事件取值。
    """
    print("== 1.5 事件分型 ==")
    from app.engine.dsh_runner import _format_notice

    def first(payload):
        events = _format_notice(payload)
        return events[0] if events else None

    ev = first({"event": {"type": "subagent/descriptor", "data": {
        "version": 3, "mode": "one-shot", "provider": "spawn", "label": "采集员"}}})
    check("descriptor→agent_spawn", ev and ev.type == "agent_spawn"
          and ev.data["provider"] == "spawn" and ev.data["descriptor"] is True)

    ev = first({"event": {"type": "todo/write", "data": {"todos": [{"content": "采集"}]}}})
    check("todo/write→plan", ev and ev.type == "plan" and ev.data.get("todos"))

    ev = first({"event": {"type": "tool/call", "data": {"name": "subagent"}}})
    check("subagent 工具→agent_spawn", ev and ev.type == "agent_spawn")

    ev = first({"event": {"type": "tool/call", "data": {"name": "send_message"}}})
    check("send_message→agent_message", ev and ev.type == "agent_message")

    ev = first({"event": {"type": "tool/call", "data": {"name": "mcp__football__team_info"}}})
    check("MCP 工具保持 tool_call", ev and ev.type == "tool_call")

    ev = first({"event": {"type": "subagent/catalog", "data": {
        "childId": "c1", "label": "采集员", "mode": "one-shot", "childCreatedAt": 123}}})
    check("catalog→agent_spawn 带 childId", ev and ev.type == "agent_spawn" and ev.data["child_id"] == "c1")

    # 多工具通知展开（2026-10-05 修复）：此前只取首个，其余被静默丢弃
    events = _format_notice({"event": {"type": "assistant/message", "data": {"tool_calls": [
        {"name": "mcp__football__list_fixtures"}, {"name": "read", "args": {"path": "materials/a.md"}},
    ]}}})
    check("多工具调用逐个展开", [e.type for e in events] == ["tool_call", "tool_call"]
          and events[1].data.get("path") == "materials/a.md",
          str([(e.type, e.data) for e in events]))


def test_disconnect_resume() -> None:
    """真实引擎：中途断线→last_seq 重连→收齐终帧；断连期间结果照常落库。"""
    print("== 2. 断线重连（真实引擎）==")
    sid = httpx.post(f"{BASE}/api/sessions", json={"title": ""}, timeout=10).json()["data"]["id"]
    # 新会话已默认 agent，这里显式确认 mode=agent 可正常返回
    r = httpx.put(f"{BASE}/api/sessions/{sid}/mode", json={"mode": "agent"}, timeout=10)
    check("确认 agent 模式 200", r.status_code == 200 and r.json()["data"]["mode"] == "agent", r.text[:200])

    # 首连：收到首个带 id 事件后立即断开（模拟网络中断）
    first_seq = 0
    got_id_line = False
    with httpx.stream(
        "POST", f"{BASE}/api/sessions/{sid}/messages",
        json={"content": "调用工具查一下阿森纳（team_id 42）的球队基本信息，一两句话总结即可。"},
        timeout=300,
    ) as r:
        check("首连 200", r.status_code == 200)
        for line in r.iter_lines():
            if line.startswith("id: "):
                first_seq = int(line[4:])
                got_id_line = True
                break  # 收到首帧即断开
    check("SSE 帧带 id 行", got_id_line)
    check("已收首帧 seq", first_seq >= 1, str(first_seq))

    # 重连：从断点位续传直到 text/error 终帧
    time.sleep(0.2)
    resumed: list[dict] = []
    with httpx.stream(
        "GET", f"{BASE}/api/sessions/{sid}/stream?last_seq={first_seq}", timeout=300,
    ) as r:
        check("重连 200", r.status_code == 200, str(r.status_code))
        if r.status_code == 200:
            resumed, _ = _drain_sse(r)
    seqs = [e["seq"] for e in resumed]
    types = [e["type"] for e in resumed]
    print(f"  重连事件: seq={seqs} types={types}")
    check("重连事件 seq 均大于断点位", all(s > first_seq for s in seqs), str(seqs))
    check("重连 seq 连续无重复", seqs == sorted(set(seqs)), str(seqs))
    check("收到终帧 text/error", types[-1] in ("text", "error") if types else False, str(types))
    check("无 error 终帧", "error" not in types,
          next((e["data"].get("message", "") for e in resumed if e["type"] == "error"), ""))

    # 断连期间 finalize 与连接解耦：assistant 消息照常落库
    msgs = httpx.get(f"{BASE}/api/sessions/{sid}/messages", timeout=10).json()["data"]
    check("断连后 assistant 照常落库", len(msgs) == 2 and msgs[1]["role"] == "assistant",
          str([m["role"] for m in msgs]))

    # 运行结束后重连端点 409 SESSION_NO_ACTIVE_RUN（回退历史快照）
    r = httpx.get(f"{BASE}/api/sessions/{sid}/stream", timeout=10)
    check("结束后重连 409", r.status_code == 409, str(r.status_code))
    check("重连无运行错误码 SESSION_NO_ACTIVE_RUN",
          (r.json().get("error") or {}).get("type") == "SESSION_NO_ACTIVE_RUN", r.text[:200])

    httpx.delete(f"{BASE}/api/sessions/{sid}", timeout=10)


def main() -> int:
    """串行执行并汇总。"""
    test_registry_unit()
    test_event_classification()
    test_disconnect_resume()
    print(f"\n结果: {passed} 通过 / {failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
