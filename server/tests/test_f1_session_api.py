"""F1 会话 API 冒烟测试：CRUD / 历史 / SSE 发消息 / 停止。

前置：singleton.py 已在 8620 运行，且 server/.env 已配 CPA_API_KEY（服务端持有凭据）。

模式口径：新会话默认 mode=agent（深度推演），可直接验证引擎通路（tool_call / 引擎事件），
同时验证切换到 direct（直接问答）再切回 agent。直连通路的离线覆盖在 tests/test_direct_chat.py。

用法：
    cd studio/server
    ../.venv/bin/python tests/test_f1_session_api.py
"""
import os
import sys
import time

import httpx

# 基址可覆盖（QXC_TEST_BASE_URL）：本套件会发真实消息并落库，必须指向隔离实例
# （QXC_DATA_DIR=临时目录 的独立 uvicorn），不要打用户正在使用的 8620。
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


def test_crud() -> int:
    """会话 CRUD 与历史消息，返回新建会话 ID（业务数据在统一外壳的 data 里）。"""
    print("== 1. 会话 CRUD ==")
    r = httpx.post(f"{BASE}/api/sessions", json={"title": ""}, timeout=10)
    check("创建会话 201", r.status_code == 201, r.text)
    body = r.json()
    check("外壳字段齐全", {"code", "msg", "data", "ai_note", "request_id"} <= set(body), r.text[:200])
    check("成功说明非空", bool(body.get("ai_note")), r.text[:200])
    sid = body["data"]["id"]
    check("dsh_session_id 不外泄", "dsh_session_id" not in body["data"])
    check("新会话默认 mode=agent", body["data"].get("mode") == "agent", str(body["data"].get("mode")))
    r = httpx.put(f"{BASE}/api/sessions/{sid}/mode", json={"mode": "direct"}, timeout=10)
    check("切到 direct 模式 200", r.status_code == 200 and r.json()["data"]["mode"] == "direct", r.text[:200])
    r = httpx.put(f"{BASE}/api/sessions/{sid}/mode", json={"mode": "agent"}, timeout=10)
    check("切回 agent 模式 200", r.status_code == 200 and r.json()["data"]["mode"] == "agent", r.text[:200])

    r = httpx.get(f"{BASE}/api/sessions", timeout=10)
    check("列表含新会话", any(s["id"] == sid for s in r.json()["data"]))

    r = httpx.get(f"{BASE}/api/sessions/{sid}", timeout=10)
    check("详情 200", r.status_code == 200)

    r = httpx.get(f"{BASE}/api/sessions/{sid}/messages", timeout=10)
    check("空历史 200 且为空", r.status_code == 200 and r.json()["data"] == [])

    r = httpx.get(f"{BASE}/api/sessions/999999", timeout=10)
    check("不存在会话 404", r.status_code == 404)
    err = r.json().get("error") or {}
    check("不存在会话错误码 NOT_FOUND 且带 fix",
          err.get("type") == "NOT_FOUND" and bool(err.get("fix")), r.text[:200])
    return sid


def test_send_message_real(sid: int) -> None:
    """真实引擎一轮：SSE 收流，验证落库与自动命名。"""
    print("== 2. 真实引擎发消息（SSE）==")
    events: list[dict] = []
    t0 = time.time()
    with httpx.stream(
        "POST", f"{BASE}/api/sessions/{sid}/messages",
        json={"content": "用一句话介绍阿森纳足球俱乐部。"}, timeout=300,
    ) as r:
        check("SSE 响应 200", r.status_code == 200, str(r.status_code))
        check("SSE Content-Type", "text/event-stream" in r.headers.get("content-type", ""))
        for line in r.iter_lines():
            if line.startswith("data: "):
                import json
                events.append(json.loads(line[6:]))
    elapsed = time.time() - t0
    types = [e.get("type") for e in events]
    print(f"  事件序列({elapsed:.0f}s): {types}")
    check("收到 done 事件", "done" in types)
    check("收到 text 最终响应", "text" in types)
    check("无 error 事件", "error" not in types,
          next((e["data"]["message"] for e in events if e.get("type") == "error"), ""))

    msgs = httpx.get(f"{BASE}/api/sessions/{sid}/messages", timeout=10).json()["data"]
    check("历史含 user+assistant 两条", len(msgs) == 2, str(len(msgs)))
    if len(msgs) == 2:
        check("assistant 有内容", len(msgs[1]["content"]) > 10)
        check("assistant 事件快照非空", isinstance(msgs[1]["events"], list))
    session = httpx.get(f"{BASE}/api/sessions/{sid}", timeout=10).json()["data"]
    check("首轮自动命名", session["title"].startswith("用一句话介绍"), session["title"])


def test_stop_and_delete(sid: int) -> None:
    """停止端点与删除（删除按契约返回 200 + data=null，不再是 204）。"""
    print("== 3. 停止与删除 ==")
    r = httpx.post(f"{BASE}/api/sessions/{sid}/stop", timeout=10)
    check("stop 202", r.status_code == 202, str(r.status_code))
    check("stop 返回被操作对象状态",
          isinstance(r.json()["data"], dict) and "was_running" in r.json()["data"], r.text[:200])
    r = httpx.delete(f"{BASE}/api/sessions/{sid}", timeout=10)
    check("删除 200 且 data 为 null", r.status_code == 200 and r.json()["data"] is None, r.text[:200])
    r = httpx.get(f"{BASE}/api/sessions/{sid}", timeout=10)
    check("删除后 404", r.status_code == 404)
    r = httpx.post(f"{BASE}/api/sessions/{sid}/messages", json={"content": "x"}, timeout=10)
    check("删除后发消息 404", r.status_code == 404)


def main() -> int:
    """串行执行全部用例并汇总。

    LLM 凭据由服务端 .env 持有（singleton 启动时加载），客户端无需环境变量；
    服务端无凭据的错误路径（SSE error 事件）已于 2026-10-03 无 key 环境实测通过。
    """
    sid = test_crud()
    test_send_message_real(sid)
    test_stop_and_delete(sid)
    print(f"\n结果: {passed} 通过 / {failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
