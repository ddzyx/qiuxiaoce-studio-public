"""会话切换后台持续运行与 /stream 重连运行态回归测试。

运行方式：
    cd server && .venv/bin/python tests/test_session_switch_resume.py
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = ROOT / "server"
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(SERVER_DIR / "tests"))

TMP = Path(tempfile.mkdtemp(prefix="qxc-session-resume-"))
from _iso import isolate  # noqa: E402

isolate(TMP)

from fastapi.testclient import TestClient  # noqa: E402
from app.db import init_db  # noqa: E402
from app.engine.adapter import EngineResult  # noqa: E402
from app.engine.events import EngineEvent  # noqa: E402
from app.main import app  # noqa: E402
from app.services.run_registry import registry  # noqa: E402
from app.services.session_service import SessionService  # noqa: E402

init_db()
client = TestClient(app, base_url="http://127.0.0.1:8620", headers={"Origin": "http://127.0.0.1:8620"})

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录单项断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


async def _run_direct_resume_case() -> None:
    print("== 1. 会话列表/详情实时暴露 running 与 run_started_at，/stream?last_seq=0 完整重放并收尾 ==")
    r = client.post("/api/sessions", json={"title": "", "mode": "direct"})
    sid = r.json()["data"]["id"]

    # 直接往运行注册表注入一个真实未结束运行句柄，再于后台逐步发帧并结束
    handle = registry.try_begin(sid)
    assert handle is not None
    handle.publish({"type": "text_delta", "data": {"text": "上半段"}})
    handle.publish({"type": "text_delta", "data": {"text": "下半段"}})

    r_list = client.get("/api/sessions")
    row = next((x for x in r_list.json()["data"] if x["id"] == sid), None)
    r_one = client.get(f"/api/sessions/{sid}")
    one = r_one.json()["data"]
    check(
        "运行中 GET /api/sessions 与 GET /api/sessions/{id} 返回 running=true 及 run_started_at",
        row is not None and row.get("running") is True and isinstance(row.get("run_started_at"), int)
        and one.get("running") is True and one.get("run_started_at") == row.get("run_started_at"),
        f"list={row}, one={one}",
    )

    from app.routers.sessions import resume_stream  # noqa: E402
    from starlette.requests import Request  # noqa: E402

    scope = {
        "type": "http",
        "method": "GET",
        "path": f"/api/sessions/{sid}/stream",
        "headers": [],
    }
    req = Request(scope)
    resp = await resume_stream(sid, req, last_seq=0)

    async def finish_later() -> None:
        await asyncio.sleep(0.05)
        handle.publish({"type": "text", "data": {"text": "上半段下半段"}})
        handle.publish({"type": "done", "data": {"channel": "direct", "usage": {}}})
        handle.finished = True
        registry.end(sid, handle)

    fin_task = asyncio.create_task(finish_later())
    chunks: list[str] = []
    async for chunk in resp.body_iterator:
        chunks.append(chunk if isinstance(chunk, str) else chunk.decode("utf-8"))
    await fin_task

    joined = "".join(chunks)
    events = []
    for block in joined.strip().split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    types = [ev.get("type") for ev in events]
    check(
        "/stream?last_seq=0 重放历史增量并完整收到 text 与 done 后正常关闭",
        types == ["text_delta", "text_delta", "text", "done"],
        f"types={types}",
    )

    r_after = client.get(f"/api/sessions/{sid}")
    after = r_after.json()["data"]
    r_409 = client.get(f"/api/sessions/{sid}/stream")
    check(
        "运行结束后 running=false、run_started_at=null 且 /stream 返回 409 SESSION_NO_ACTIVE_RUN",
        after.get("running") is False and after.get("run_started_at") is None
        and r_409.status_code == 409 and (r_409.json().get("error") or {}).get("type") == "SESSION_NO_ACTIVE_RUN",
        f"after={after}, r409={r_409.status_code} {r_409.text[:120]}",
    )


async def _run_inject_cases() -> None:
    print("== 2. 运行中途插话 POST /api/sessions/{id}/inject（Agent 注入+落库+广播 / Direct 拒绝 / 空闲拒绝） ==")

    class _FakeInjectEngine:
        def __init__(self) -> None:
            self.injected_calls: list[tuple[str, str]] = []

        async def inject(self, session_id: str, prompt: str) -> bool:
            self.injected_calls.append((session_id, prompt))
            return True

    r_agent = client.post("/api/sessions", json={"title": "", "mode": "agent"})
    sid = r_agent.json()["data"]["id"]
    dsh_sid = SessionService.dsh_session_id(sid) or ""
    handle = registry.try_begin(sid)
    assert handle is not None
    _, q = handle.subscribe(0)
    orig_engine = getattr(app.state, "engine", None)
    fake_engine = _FakeInjectEngine()
    app.state.engine = fake_engine
    try:
        r_ws = client.post(f"/api/sessions/{sid}/inject", json={"content": "   "})
        check(
            "全空白插话内容返回 400 BAD_REQUEST",
            r_ws.status_code == 400 and (r_ws.json().get("error") or {}).get("type") == "BAD_REQUEST",
            f"status={r_ws.status_code} body={r_ws.text[:120]}",
        )

        r_ok = client.post(f"/api/sessions/{sid}/inject", json={"content": "补充检查主队头号射手是否停赛"})
        body = r_ok.json()
        data = body.get("data") or {}
        emitted: list[dict] = []
        while not q.empty():
            emitted.append(q.get_nowait())
        ev_types = [e.get("type") for e in emitted]
        msgs = client.get(f"/api/sessions/{sid}/messages").json()["data"]
        check(
            "Agent 运行中 /inject 返回 200、调用 engine.inject、消息落库并广播 user_injected + notification",
            r_ok.status_code == 200
            and data.get("injected") is True
            and data.get("content") == "补充检查主队头号射手是否停赛"
            and isinstance(data.get("message_id"), int)
            and fake_engine.injected_calls == [(dsh_sid, "补充检查主队头号射手是否停赛")]
            and any(m.get("id") == data.get("message_id") and m.get("role") == "user" for m in msgs)
            and "user_injected" in ev_types and "notification" in ev_types,
            f"resp={body}, calls={fake_engine.injected_calls}, ev_types={ev_types}",
        )
    finally:
        handle.unsubscribe(q)
        handle.finished = True
        registry.end(sid, handle)
        app.state.engine = orig_engine

    r_idle = client.post(f"/api/sessions/{sid}/inject", json={"content": "结束后的插话"})
    check(
        "空闲会话调 /inject 返回 409 SESSION_NO_ACTIVE_RUN",
        r_idle.status_code == 409 and (r_idle.json().get("error") or {}).get("type") == "SESSION_NO_ACTIVE_RUN",
        f"status={r_idle.status_code} body={r_idle.text[:120]}",
    )

    r_dir = client.post("/api/sessions", json={"title": "", "mode": "direct"})
    sid2 = r_dir.json()["data"]["id"]
    h2 = registry.try_begin(sid2)
    assert h2 is not None
    try:
        r_unsup = client.post(f"/api/sessions/{sid2}/inject", json={"content": "直接问答中途插话"})
        check(
            "Direct 模式调 /inject 返回 409 SESSION_INJECT_UNSUPPORTED",
            r_unsup.status_code == 409
            and (r_unsup.json().get("error") or {}).get("type") == "SESSION_INJECT_UNSUPPORTED",
            f"status={r_unsup.status_code} body={r_unsup.text[:120]}",
        )
    finally:
        h2.finished = True
        registry.end(sid2, h2)


def main() -> int:
    asyncio.run(_run_direct_resume_case())
    asyncio.run(_run_inject_cases())
    print(f"\n结果：{passed} 通过，{failed} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
