"""直连通路（报告直出）离线回归：不联网、不碰真实网关与 8601 数据服务。

覆盖（任务清单第 6 条的 7 项）：
1. 菜单点击 + 挂包生成：包 loaded 事件、模板正文进 system、正文流式、落库；
2. 自由输入的意图识别三分支：唯一命中（挂包生成）/ 多候选（match_candidates）/ 未命中（如实说明）；
3. 追问：已挂包会话不再识别，历史与数据包 JSON 都在请求里；
4. extra_body 深合并、联网开关、基础键拒绝（稳定错误码）；
5. 无输出超时 → LLM_NO_OUTPUT_TIMEOUT；
6. stop 取消：句柄置位 + 服务层收尾成 done(stopped=true)；
7. 网关 401/404/500 → LLM_GATEWAY_AUTH / LLM_GATEWAY_MODEL_MISSING / LLM_GATEWAY_ERROR；
8. 用量落账本（channel=direct、model、tokens）；
9. agent 模式仍走引擎（桩），不触发直连 HTTP；
10. 已挂包会话追问里提到另一场对阵 → 本地规则判定后追加挂包（多场数据包逐场标注、
    超过 3 场只带最近 3 场）；同一对/识别回老那一对/多候选/找不到四种分支；
11. 从报告提取研判建议（成功、无倾向、fixture 不在会话、模型返回非 JSON、置信度非法）；
12. 冻结带 session_id/message_id → 透传 source_*、method_name 默认 report:<template>、
    data_snapshot 存 pack_meta + 关键字段摘要。

桩设计：在测试里起一个**真的** OpenAI 兼容小服务（uvicorn 线程，随机端口）返回流式 SSE，
比 MockTransport 更接近真实（httpx 的真实流式读取路径、SSE 逐行解析都被覆盖）。
MCP 数据门面用函数桩替换，避免依赖 8601。

纯本地隔离：`_iso.isolate` 把数据目录与凭据落点全部重定向到临时目录，退出即丢弃。
运行方式：
    cd server && .venv/bin/python tests/test_direct_chat.py
"""
import asyncio
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
STUDIO_ROOT = SERVER_DIR.parent
sys.path[:0] = [str(SERVER_DIR), str(STUDIO_ROOT)]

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


TMP = Path(tempfile.mkdtemp(prefix="qxc-direct-chat-"))
from _iso import isolate  # noqa: E402

isolate(TMP)
# 无输出超时不许被外部环境变量顶掉（员工机器上可能设过大值，会让超时用例挂几分钟）
os.environ.pop("QXC_DIRECT_IDLE_TIMEOUT_SECONDS", None)

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse, StreamingResponse  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.contract import handlers as contract_handlers  # noqa: E402
from app.db import init_db  # noqa: E402
from app.engine import direct_llm  # noqa: E402
from app.engine.adapter import EngineResult  # noqa: E402
from app.engine.events import EngineEvent  # noqa: E402
from app.routers import report as report_router  # noqa: E402
from app.routers import review as review_router  # noqa: E402
from app.routers import sessions as sessions_router  # noqa: E402
from app.routers import settings as settings_router  # noqa: E402
from app.services import chat_direct_service, mcp_client, settings_service  # noqa: E402
from app.services.run_registry import registry  # noqa: E402
from app.services.session_service import SessionService  # noqa: E402

BASE = "http://127.0.0.1:8620"
STUB_KEY = "sk-test-" + "0" * 12  # 运行时生成的假值，与任何真实凭据无关


# ---------------------------------------------------------------------------
# 桩 1：OpenAI 兼容网关（真 HTTP + 真 SSE）
# ---------------------------------------------------------------------------

class StubGateway:
    """可编程的 OpenAI 兼容网关桩：记录请求体，按 mode 决定返回什么。"""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        """回到"正常流式回答"的默认状态。"""
        self.mode = "stream"          # stream / status / hang / sse_error
        self.status = 200
        self.chunks = ["赛前分析第一段。", "第二段结论。"]
        self.reasoning = "先看数据包。"
        self.intent = '{"intent": "chat"}'
        # 研判建议提取（另一类非流式短调用）：默认"报告没有明确倾向"
        self.suggestion = '{"suggestion": null, "reason": "报告没有给出明确研判倾向"}'
        self.delay = 0.0
        self.requests: list[dict] = []
        self.hits = 0


STUB = StubGateway()
gateway_app = FastAPI()


@gateway_app.post("/v1/chat/completions")
async def gateway_completions(request: Request):
    """最小的 OpenAI 兼容端点：流式返回 SSE，非流式返回 JSON。"""
    body = await request.json()
    STUB.requests.append(body)
    STUB.hits += 1
    if STUB.mode == "status":
        return JSONResponse({"error": {"message": "upstream rejected the request"}},
                            status_code=STUB.status)
    if not body.get("stream"):
        # 两类短调用共用一个桩：意图识别 vs 研判建议提取（按 system 里的固定标题区分）
        system_text = " ".join(str(m.get("content") or "") for m in (body.get("messages") or [])
                               if m.get("role") == "system")
        content = STUB.suggestion if "研判建议提取器" in system_text else STUB.intent
        return JSONResponse({
            "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 5, "total_tokens": 16},
        })

    async def gen():
        """按 chunk 产出 SSE 帧；mode=hang 时一个字节都不给。"""
        if STUB.mode == "hang":
            await asyncio.sleep(30)
            return
        if STUB.mode == "sse_error":
            yield 'data: {"error":{"message":"quota exceeded"}}\n\n'
            return
        for index, text in enumerate(STUB.chunks):
            if STUB.delay:
                await asyncio.sleep(STUB.delay)
            delta: dict = {"content": text}
            if index == 0 and STUB.reasoning:
                delta["reasoning_content"] = STUB.reasoning
            payload = {"choices": [{"delta": delta,
                                    "finish_reason": "stop" if index == len(STUB.chunks) - 1 else None}]}
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
        yield 'data: {"usage":{"prompt_tokens":100,"completion_tokens":20,"total_tokens":120}}\n\n'
        yield "data: [DONE]\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


def _free_port() -> int:
    """取一个空闲端口（绑定后立即释放，供桩服务使用）。"""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def start_gateway() -> tuple[str, uvicorn.Server]:
    """在后台线程起桩网关，返回 (base_url, server)。"""
    port = _free_port()
    config = uvicorn.Config(gateway_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}/v1"
    for _ in range(200):
        try:
            httpx.get(f"http://127.0.0.1:{port}/openapi.json", timeout=0.2)
            return base, server
        except Exception:  # noqa: BLE001  还没起来
            time.sleep(0.05)
    raise RuntimeError("桩网关没有按期就绪")


# ---------------------------------------------------------------------------
# 桩 2：数据门面（MCP 工具）
# ---------------------------------------------------------------------------

PACK = {
    "title": "赛前分析：布莱顿 vs 纽卡斯尔",
    "fixture_id": "demo:1208366",
    "kickoff": "2025-05-04 21:00:00",
    "league_name": "英超",
    "home_name": "布莱顿",
    "away_name": "纽卡斯尔",
    "home_xg_per_game": 1.31,
    "away_xg_per_game": 1.44,
    "home_injuries": [],
    "away_injuries": [],
    "pack_meta": {
        "spec": "qxc.matchpack.v1", "source": "demo", "source_plugin": "builtin-demo",
        "fixture_id": "demo:1208366", "built_at": 1761800000, "is_full_pack": True,
        "missing": ["referee"], "notes": ["演示数据源不含当前赛季"],
    },
}

FIXTURE_ROW = {
    "fixture_id": "demo:1208366",
    "date": "2025-05-04",
    "status_short": "FT",
    "league_zh": "英超",
    "home_team_id": "demo:9",
    "away_team_id": "demo:27",
    "home_name": "布莱顿",
    "away_name": "纽卡斯尔",
}
FIXTURE_ROW_2 = dict(FIXTURE_ROW, fixture_id="demo:1208000", date="2024-10-19")
# 第二场（「追问里提到另一场」用例）：未开赛，主客队与第一场完全不同
FIXTURE_ROW_NEW = {
    "fixture_id": "demo:1300000",
    "date": "2026-05-10",
    "status_short": "NS",
    "league_zh": "英超",
    "home_team_id": "demo:11",
    "away_team_id": "demo:14",
    "home_name": "曼城",
    "away_name": "利物浦",
}
# 同一对新对阵的第二条赛程（多候选用例）
FIXTURE_ROW_NEW_2 = dict(FIXTURE_ROW_NEW, fixture_id="demo:1300001", date="2025-11-02")
# 第三对球队（多候选用例）：与已挂包的两场都不同，才能走到「新对阵」分支
FIXTURE_ROW_ARS = {
    "fixture_id": "demo:1400000",
    "date": "2026-05-11",
    "status_short": "NS",
    "league_zh": "英超",
    "home_team_id": "demo:31",
    "away_team_id": "demo:34",
    "home_name": "阿森纳",
    "away_name": "热刺",
}
FIXTURE_ROW_ARS_2 = dict(FIXTURE_ROW_ARS, fixture_id="demo:1400001", date="2025-12-01")


def _make_pack(fixture_id: str, home: str, away: str, kickoff: str, **extra) -> dict:
    """造一份最小标准数据包（字段名与 qxc.matchpack.v1 一致，供多场用例使用）。"""
    pack = {
        "title": f"赛前分析：{home} vs {away}",
        "fixture_id": fixture_id,
        "kickoff": kickoff,
        "league_name": "英超",
        "home_name": home,
        "away_name": away,
        "home_xg_per_game": 1.31,
        "away_xg_per_game": 1.44,
        "home_stats": {"matches": 33, "wins": 20, "draws": 7, "losses": 6,
                       "gf": 61, "ga": 38, "avg_gf": 1.85, "avg_ga": 1.15},
        "away_stats": {"matches": 33, "wins": 17, "draws": 8, "losses": 8,
                       "gf": 55, "ga": 42, "avg_gf": 1.67, "avg_ga": 1.27},
        "h2h": {"games_played": 22, "home_wins": 8, "draws": 6, "away_wins": 8},
        "home_injuries": [],
        "away_injuries": [],
        "pack_meta": {
            "spec": "qxc.matchpack.v1", "source": "demo", "source_plugin": "builtin-demo",
            "fixture_id": fixture_id, "built_at": 1761800000, "is_full_pack": True,
            "missing": ["referee"], "notes": ["演示数据源不含当前赛季"],
        },
    }
    pack.update(extra)
    return pack


# 多场用例：会话里挂四场，验证「超过 3 场只带最近 3 场完整包」
PACK_NEW = _make_pack("demo:1300000", "曼城", "利物浦", "2026-05-10 22:30:00")
PACK_3 = _make_pack("demo:1400000", "阿森纳", "热刺", "2026-05-11 22:30:00")
PACK_4 = _make_pack("demo:1500000", "切尔西", "埃弗顿", "2026-05-12 22:30:00")
PACKS = {
    "demo:1208366": PACK,
    "demo:1300000": PACK_NEW,
    "demo:1400000": PACK_3,
    "demo:1500000": PACK_4,
}

TEAMS = {
    "布莱顿": [{"team_id": "demo:9", "name_zh": "布莱顿"}],
    "纽卡斯尔": [{"team_id": "demo:27", "name_zh": "纽卡斯尔"}],
    "曼城": [{"team_id": "demo:11", "name_zh": "曼城"}],
    "利物浦": [{"team_id": "demo:14", "name_zh": "利物浦"}],
    "阿森纳": [{"team_id": "demo:31", "name_zh": "阿森纳"}],
    "热刺": [{"team_id": "demo:34", "name_zh": "热刺"}],
    "不存在的队": [],
}
MCP_CALLS: list[tuple[str, dict]] = []
MCP_FAILURES: dict[str, str] = {}
# 「近况」返回哪些行：默认只有一场；多候选用例临时改成两场
MCP_STATE: dict = {"recent": [FIXTURE_ROW]}
# 冻结调用的入参（校验 router 是否把来源透传成 source_session_id/source_message_id）
FROZEN_CALLS: list[dict] = []


async def fake_mcp(name: str, arguments: dict | None = None):
    """门面工具桩（async，与 mcp_client.call_tool 同签名）：返回 MCP 契约外壳。"""
    args = arguments or {}
    MCP_CALLS.append((name, args))
    if name in MCP_FAILURES:
        return {"data": None, "error": {"type": "DATASOURCE_UNAVAILABLE",
                                       "fix": MCP_FAILURES[name]},
                "ai_note": "数据源暂不可用"}
    if name == "build_match_pack":
        pack = PACKS.get(str(args.get("fixture_id") or ""))
        if pack is None:
            return {"data": None, "error": {"type": "ENTITY_NOT_FOUND", "fix": "换真实 fixture_id"},
                    "ai_note": "数据源里没有这场比赛"}
        return {"data": dict(pack), "source": "demo",
                "coverage": {"status": "full", "reason": ""},
                "ai_note": "演示数据包只含 2020/21～2025/26 赛季。"}
    if name == "freeze_judgment":
        FROZEN_CALLS.append(dict(args))
        return {"data": {"id": 501, "fixture_id": args.get("fixture_id"), "version": 1,
                         "parent_id": None, "status": "active",
                         "source_session_id": args.get("source_session_id"),
                         "source_message_id": args.get("source_message_id")},
                "source": "judgments", "coverage": {"status": "full", "reason": ""},
                "ai_note": "已冻结一条赛前判断。"}
    if name == "search_teams":
        return {"data": TEAMS.get(str(args.get("keyword") or ""), []),
                "source": "demo", "coverage": {"status": "full"}, "ai_note": "按关键词检索球队。"}
    if name == "list_fixtures":
        date = str(args.get("date") or "")
        rows = [row for row in (FIXTURE_ROW, FIXTURE_ROW_2, FIXTURE_ROW_NEW, FIXTURE_ROW_NEW_2,
                                FIXTURE_ROW_ARS, FIXTURE_ROW_ARS_2)
                if row["date"] == date]
        return {"data": rows, "source": "demo", "coverage": {"status": "full"}, "ai_note": "按日期取赛程。"}
    if name == "latest_fixture_date":
        return {"data": {"date": FIXTURE_ROW["date"]}, "source": "demo",
                "coverage": {"status": "full"}, "ai_note": "最近有赛程的日期。"}
    if name == "get_team_recent_fixtures":
        return {"data": list(MCP_STATE["recent"]), "source": "demo",
                "coverage": {"status": "full"}, "ai_note": "近况。"}
    return {"data": None, "error": {"type": "unknown_tool_error", "fix": "换工具"},
            "ai_note": "未支持的工具"}


# ---------------------------------------------------------------------------
# 桩 3：引擎（agent 模式分流用）
# ---------------------------------------------------------------------------

class FakeEngine:
    """引擎适配器桩：记录是否被调用，返回固定正文。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.stopped: list[str] = []

    async def run(self, session_id, prompt, *, on_event=None, model=None):
        """模拟一轮引擎运行：推一条增量 + 返回最终正文。"""
        self.calls.append((session_id, prompt))
        if on_event:
            on_event(EngineEvent(type="text_delta", data={"text": "引擎增量"}))
            on_event(EngineEvent(type="tool_call", data={"name": "mcp__football__search_teams"}))
        return EngineResult(session_id=session_id, final_response="引擎最终回答。", usage={"inputTokens": 5})

    async def stop(self, session_id):
        """记录停止调用。"""
        self.stopped.append(session_id)

    async def close(self):
        """无资源可释放。"""


def build_app(engine) -> TestClient:
    """装配只含 sessions / report / settings / review 的最小应用（契约处理器与真实应用一致）。"""
    app = FastAPI()
    contract_handlers.install(app)
    app.include_router(sessions_router.router)
    app.include_router(report_router.router)
    app.include_router(review_router.router)
    app.include_router(settings_router.router)
    app.state.engine = engine
    return TestClient(app, base_url=BASE)


def drain_sse(resp) -> list[dict]:
    """把一条 SSE 响应读成事件列表。"""
    events: list[dict] = []
    for line in resp.iter_lines():
        if line.startswith("data: "):
            events.append(json.loads(line[6:]))
    return events


def new_direct_session(client: TestClient) -> int:
    """创建一个显式走 direct（直接问答）通路的测试会话。"""
    return client.post("/api/sessions", json={"title": "", "mode": "direct"}).json()["data"]["id"]


def send(client: TestClient, sid: int, content: str, **extra) -> list[dict]:
    """发一条消息并收齐 SSE 事件（有 error 帧时把载荷打出来，便于定位失败原因）。"""
    with client.stream("POST", f"/api/sessions/{sid}/messages",
                       json={"content": content, **extra}, timeout=60) as resp:
        check("SSE 200", resp.status_code == 200, str(resp.status_code))
        events = drain_sse(resp)
    for ev in events:
        if ev.get("type") == "error":
            print("    [error 帧]", json.dumps(ev.get("data"), ensure_ascii=False)[:400])
    return events


def types_of(events: list[dict]) -> list[str]:
    """事件类型列表（断言用）。"""
    return [e.get("type") for e in events]


def first(events: list[dict], kind: str) -> dict | None:
    """取第一个指定类型的事件。"""
    return next((e for e in events if e.get("type") == kind), None)


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------

def test_menu_with_pack(client: TestClient, base_url: str) -> int:
    """菜单点击 + 带 fixture_id：挂包 → 模板正文进 system → 流式正文 → 落库。"""
    print("== 1. 菜单 + 挂包生成 ==")
    STUB.reset()
    STUB.chunks = ["赛前分析第一段。", "第二段结论。"]
    sid = new_direct_session(client)
    events = send(client, sid, "帮我出赛前分析", template="prematch", fixture_id="demo:1208366")
    kinds = types_of(events)
    check("事件含 pack_loaded", "pack_loaded" in kinds, str(kinds))
    check("事件含 web_search", "web_search" in kinds, str(kinds))
    check("事件含增量与终帧", "text_delta" in kinds and "text" in kinds and "done" in kinds, str(kinds))
    check("无 error 事件", "error" not in kinds, str([e for e in events if e.get("type") == "error"]))
    loaded = first(events, "pack_loaded") or {}
    check("pack_loaded 带 fixture_id/title/missing_count",
          loaded.get("data", {}).get("fixture_id") == "demo:1208366"
          and loaded["data"]["title"].startswith("赛前分析")
          and loaded["data"]["missing_count"] == 1, json.dumps(loaded, ensure_ascii=False)[:200])
    done = (first(events, "done") or {}).get("data") or {}
    check("done 标注 channel=direct 与模板", done.get("channel") == "direct"
          and done.get("template") == "prematch", json.dumps(done, ensure_ascii=False))
    check("done 带 usage", (done.get("usage") or {}).get("prompt_tokens") == 100, str(done.get("usage")))

    text = (first(events, "text") or {}).get("data", {}).get("text", "")
    check("终帧正文为增量拼接", text == "赛前分析第一段。第二段结论。", text)

    # 请求体检查：模板正文 + 数据包 JSON 都在 messages 里
    report_req = next((r for r in STUB.requests if r.get("stream")), {})
    msgs = report_req.get("messages") or []
    system_text = msgs[0]["content"] if msgs else ""
    check("system 含模板正文", "赛前分析报告" in system_text, system_text[:120])
    check("system 含表达规则与当前时间", "研判倾向" in system_text and "当前时间" in system_text)
    pack_block = next((m["content"] for m in msgs if "已挂载" in str(m.get("content"))), "")
    check("数据包 JSON 进了 messages", "demo:1208366" in pack_block and "布莱顿" in pack_block)
    check("请求体带 max_tokens 与 stream_options",
          report_req.get("max_tokens") == 16384 and report_req.get("stream_options") == {"include_usage": True},
          json.dumps({k: report_req.get(k) for k in ("max_tokens", "stream_options")}))

    msgs_db = client.get(f"/api/sessions/{sid}/messages").json()["data"]
    check("落库两条消息", [m["role"] for m in msgs_db] == ["user", "assistant"], str([m["role"] for m in msgs_db]))
    if len(msgs_db) == 2:
        check("助手正文 = 终帧正文", msgs_db[1]["content"] == text, msgs_db[1]["content"][:80])
        ev_types = [e.get("type") for e in msgs_db[1]["events"]]
        check("事件快照含 pack_loaded、reasoning 与 done 且不含增量",
              "pack_loaded" in ev_types and "reasoning" in ev_types and "done" in ev_types
              and "text_delta" not in ev_types and "reasoning_delta" not in ev_types, str(ev_types))
        reason_ev = next((e for e in msgs_db[1]["events"] if e.get("type") == "reasoning"), {})
        check("落库 reasoning 汇总内容准确", (reason_ev.get("data") or {}).get("text") == "先看数据包。", str(reason_ev))
    packs = client.get(f"/api/sessions/{sid}/packs").json()["data"]
    check("会话已挂 1 份数据包", packs["total"] == 1, json.dumps(packs, ensure_ascii=False)[:200])
    return sid


def test_pack_required(client: TestClient) -> None:
    """菜单点击但会话没挂包：上报 REPORT_PACK_REQUIRED，且不落库用户消息。"""
    print("== 2. 未挂包时点菜单 → REPORT_PACK_REQUIRED ==")
    sid = new_direct_session(client)
    resp = client.post(f"/api/sessions/{sid}/messages", json={"content": "出报告", "template": "prematch"})
    body = resp.json()
    err = body.get("error") or {}
    check("409 + REPORT_PACK_REQUIRED", resp.status_code == 409 and err.get("type") == "REPORT_PACK_REQUIRED",
          resp.text[:240])
    check("错误说明指出去选比赛", "选比赛" in (body.get("ai_note") or "") or "选比赛" in (err.get("fix") or ""),
          resp.text[:240])
    check("用户消息未落库", client.get(f"/api/sessions/{sid}/messages").json()["data"] == [])

    # plain 模板不需要数据包：不挂包也能直接生成
    STUB.reset()
    events = send(client, sid, "把上面讲通俗点", template="plain")
    kinds = types_of(events)
    check("plain 模板无需数据包即可生成", "text" in kinds and "error" not in kinds, str(kinds))
    check("plain 的 done.template=plain",
          ((first(events, "done") or {}).get("data") or {}).get("template") == "plain")


def test_intent_unique(client: TestClient) -> int:
    """自由输入识别为 analyze 且唯一命中 → 自动挂包并按模板生成。"""
    print("== 3. 意图识别：唯一命中 ==")
    STUB.reset()
    STUB.intent = ('{"intent":"analyze","home":"布莱顿","away":"纽卡斯尔",'
                   '"date":"2025-05-04","template":"prematch"}')
    sid = new_direct_session(client)
    events = send(client, sid, "分析 2025-05-04 布莱顿对纽卡斯尔")
    kinds = types_of(events)
    check("识别唯一命中后挂包", "pack_loaded" in kinds, str(kinds))
    check("按预置模板生成", ((first(events, "done") or {}).get("data") or {}).get("template") == "prematch")
    check("会话挂上了该场数据包",
          [p["fixture_id"] for p in client.get(f"/api/sessions/{sid}/packs").json()["data"]["packs"]]
          == ["demo:1208366"])
    used = [name for name, _ in MCP_CALLS]
    check("调过 search_teams 与 list_fixtures 与 build_match_pack",
          {"search_teams", "list_fixtures", "build_match_pack"} <= set(used), str(used))
    return sid


def test_intent_candidates(client: TestClient) -> None:
    """自由输入识别为 analyze 但多候选 → match_candidates 后结束本轮，不挂包。"""
    print("== 4. 意图识别：多候选 ==")
    STUB.reset()
    STUB.intent = '{"intent":"analyze","home":"布莱顿","away":"纽卡斯尔","date":null,"template":null}'
    MCP_STATE["recent"] = [FIXTURE_ROW, FIXTURE_ROW_2]  # 近况里有两场对纽卡斯尔 → 多候选
    sid = new_direct_session(client)
    try:
        events = send(client, sid, "布莱顿和纽卡斯尔那几场你怎么看")
    finally:
        MCP_STATE["recent"] = [FIXTURE_ROW]
    cand = first(events, "match_candidates")
    check("发出 match_candidates", cand is not None, str(types_of(events)))
    items = (cand or {}).get("data", {}).get("candidates") or []
    check("候选有 2 场", len(items) == 2, json.dumps(items, ensure_ascii=False)[:200])
    check("候选带 fixture_id/日期/联赛",
          items and items[0].get("fixture_id", "").startswith("demo:")
          and items[0].get("date") and items[0].get("league"), json.dumps(items[:1], ensure_ascii=False))
    done = (first(events, "done") or {}).get("data") or {}
    check("done 标 finish_reason=match_candidates", done.get("finish_reason") == "match_candidates", str(done))
    check("没有挂包", client.get(f"/api/sessions/{sid}/packs").json()["data"]["total"] == 0)
    check("本轮没走直连生成", not any(r.get("stream") for r in STUB.requests))


def test_intent_miss(client: TestClient) -> None:
    """自由输入识别为 analyze 但找不到比赛 → 如实说明 + 普通对话。"""
    print("== 5. 意图识别：未命中 ==")
    STUB.reset()
    STUB.intent = '{"intent":"analyze","home":"不存在的队","away":"纽卡斯尔","date":null,"template":null}'
    sid = new_direct_session(client)
    events = send(client, sid, "不存在的队打纽卡斯尔怎么看")
    notices = [e for e in events if e.get("type") == "notification"]
    check("发出如实说明的 notification",
          any("没能" in str(n.get("data", {}).get("text")) for n in notices),
          json.dumps(notices, ensure_ascii=False)[:240])
    check("仍按普通对话回答", "text" in types_of(events) and "error" not in types_of(events))
    report_req = next((r for r in STUB.requests if r.get("stream")), {})
    msgs = report_req.get("messages") or []
    system_text = " ".join(str(m.get("content")) for m in msgs if m.get("role") == "system")
    check("system 要求开头如实说明", chat_direct_service.NOT_FOUND_NOTE[:12] in system_text, system_text[-300:])
    check("没有挂包", client.get(f"/api/sessions/{sid}/packs").json()["data"]["total"] == 0)


def test_follow_up(client: TestClient, sid: int) -> None:
    """已挂包会话的追问：不再识别，历史与数据包同时进请求。"""
    print("== 6. 追问带历史与数据包 ==")
    STUB.reset()
    before = len(STUB.requests)
    events = send(client, sid, "布莱顿近 5 场主场怎么样？")
    check("追问不触发意图识别（无新增非流式请求）",
          all(r.get("stream") for r in STUB.requests[before:]) and len(STUB.requests) > before,
          str([r.get("stream") for r in STUB.requests[before:]]))
    check("追问正常出正文", "text" in types_of(events) and "error" not in types_of(events))
    req = STUB.requests[-1]
    msgs = req.get("messages") or []
    contents = [str(m.get("content")) for m in msgs]
    check("请求含数据包块", any("demo:1208366" in c for c in contents))
    check("请求含上一轮助手正文", any("赛前分析第一段" in c for c in contents[:] ) or
          any("赛前分析第一段" in c for c in contents))
    check("最后一条是本轮提问", msgs[-1]["role"] == "user"
          and msgs[-1]["content"] == "布莱顿近 5 场主场怎么样？", str(msgs[-1])[:120])
    check("历史里没有重复的本轮提问",
          sum(1 for m in msgs if m.get("role") == "user" and "布莱顿近 5 场主场" in str(m.get("content"))) == 1)


def test_extra_body(client: TestClient) -> None:
    """附加参数深合并、联网开关、基础键拒绝。"""
    print("== 7. extra_body 与联网开关 ==")
    body = {"web_search_enabled": True,
            "extra_body": {"tools": [{"google_search": {}}], "safety": {"level": 1}}}
    resp = client.put("/api/settings/llm", json=body)
    check("保存附加参数 200", resp.status_code == 200, resp.text[:200])
    cfg = client.get("/api/settings/llm").json()["data"]
    check("读回联网开关与附加参数",
          cfg["web_search_enabled"] is True and cfg["extra_body"]["tools"][0] == {"google_search": {}},
          json.dumps(cfg, ensure_ascii=False)[:200])

    STUB.reset()
    sid = new_direct_session(client)
    events = send(client, sid, "讲通俗点", template="plain")
    ws = first(events, "web_search")
    check("web_search 事件 enabled=true", (ws or {}).get("data", {}).get("enabled") is True, str(ws))
    req = next((r for r in STUB.requests if r.get("stream")), {})
    check("请求体合并了 tools", req.get("tools") == [{"google_search": {}}], json.dumps(req.get("tools")))
    check("请求体合并了嵌套自定义字段", req.get("safety") == {"level": 1}, json.dumps(req.get("safety")))
    check("合并没有破坏基础键", req.get("model") and req.get("stream") is True
          and isinstance(req.get("messages"), list))

    # 关掉联网：不再带附加参数
    client.put("/api/settings/llm", json={"web_search_enabled": False})
    STUB.reset()
    events = send(client, sid, "再说一遍", template="plain")
    check("web_search 事件 enabled=false",
          ((first(events, "web_search") or {}).get("data") or {}).get("enabled") is False)
    req = next((r for r in STUB.requests if r.get("stream")), {})
    check("关掉后请求体没有附加参数", "tools" not in req and "safety" not in req, json.dumps(sorted(req)))

    # 基础键拒绝
    for bad in ({"model": "x"}, {"messages": []}, {"stream": False}):
        resp = client.put("/api/settings/llm", json={"extra_body": bad})
        err = (resp.json().get("error") or {})
        check(f"基础键 {list(bad)[0]} 被拒", resp.status_code == 400
              and err.get("type") == "SETTINGS_LLM_EXTRA_BODY_INVALID", resp.text[:200])
    resp = client.put("/api/settings/llm", json={"extra_body": [1, 2, 3]})
    check("非 JSON 对象被拒", resp.status_code == 400
          and (resp.json().get("error") or {}).get("type") == "SETTINGS_LLM_EXTRA_BODY_INVALID",
          resp.text[:200])


def test_gateway_errors(client: TestClient) -> None:
    """网关 401/404/500 与 SSE error 载荷 → 各自错误码。"""
    print("== 8. 网关错误码 ==")
    for status, expect in ((401, "LLM_GATEWAY_AUTH"), (404, "LLM_GATEWAY_MODEL_MISSING"),
                           (500, "LLM_GATEWAY_ERROR")):
        STUB.reset()
        STUB.mode = "status"
        STUB.status = status
        sid = new_direct_session(client)
        events = send(client, sid, "讲通俗点", template="plain")
        err_ev = first(events, "error")
        payload = (err_ev or {}).get("data") or {}
        check(f"HTTP {status} → {expect}",
              ((payload.get("error") or {}).get("type")) == expect, json.dumps(payload, ensure_ascii=False)[:240])
        check(f"HTTP {status} 的报错是中文且带 fix",
              bool(payload.get("message")) and not str(payload.get("message")).startswith("Request")
              and bool((payload.get("error") or {}).get("fix")), json.dumps(payload, ensure_ascii=False)[:200])
        check(f"HTTP {status} 未落助手消息",
              len(client.get(f"/api/sessions/{sid}/messages").json()["data"]) == 1)

    # 200 + error 载荷（限流/额度用这种方式报的网关）
    STUB.reset()
    STUB.mode = "sse_error"
    sid = new_direct_session(client)
    events = send(client, sid, "讲通俗点", template="plain")
    payload = ((first(events, "error") or {}).get("data")) or {}
    check("流内 error 载荷 → LLM_GATEWAY_ERROR",
          (payload.get("error") or {}).get("type") == "LLM_GATEWAY_ERROR",
          json.dumps(payload, ensure_ascii=False)[:200])


def test_timeout(client: TestClient) -> None:
    """无输出超时：连续 N 秒没有增量即判卡死。"""
    print("== 9. 无输出超时 ==")
    STUB.reset()
    STUB.mode = "hang"
    old = direct_llm.IDLE_TIMEOUT_SECONDS
    direct_llm.IDLE_TIMEOUT_SECONDS = 0.6  # 测试里把 180 秒压到 0.6 秒
    try:
        sid = new_direct_session(client)
        events = send(client, sid, "讲通俗点", template="plain")
    finally:
        direct_llm.IDLE_TIMEOUT_SECONDS = old
    payload = ((first(events, "error") or {}).get("data")) or {}
    check("超时报 LLM_NO_OUTPUT_TIMEOUT",
          (payload.get("error") or {}).get("type") == "LLM_NO_OUTPUT_TIMEOUT",
          json.dumps(payload, ensure_ascii=False)[:240])
    check("超时说明里写了秒数", "1" in str(payload.get("message")) or "秒" in str(payload.get("message")),
          str(payload.get("message")))


def test_stop(client: TestClient) -> None:
    """stop：端点置取消信号；服务层收尾成 done(stopped=true)。"""
    print("== 10. stop 取消 ==")
    sid = new_direct_session(client)
    handle = registry.try_begin(sid)
    check("占位运行权", handle is not None)
    resp = client.post(f"/api/sessions/{sid}/stop")
    body = resp.json()
    check("stop 202 且 was_running=true", resp.status_code == 202
          and body["data"]["was_running"] is True, resp.text[:200])
    check("stop 置位取消信号", handle.stop_event.is_set())
    check("stop 返回 mode=direct", body["data"].get("mode") == "direct", str(body["data"]))
    registry.end(sid, handle)

    # 服务层：慢速流中途取消 → 部分正文 + done(stopped=true)
    STUB.reset()
    STUB.chunks = [f"第{i}段。" for i in range(8)]
    STUB.delay = 0.05
    prep = chat_direct_service.PrepResult(
        session_id=sid, content="讲通俗点",
        template={"key": "plain", "title": "通俗解读", "needs_pack": False,
                  "pack_kind": "plain", "source": "builtin", "body": "改写测试。"},
    )
    stop_event = threading.Event()

    async def drive() -> list[dict]:
        """跑一遍 stream_turn，收到首个增量后置位取消。"""
        out = []
        async for event in chat_direct_service.stream_turn(prep, stop_event=stop_event):
            out.append(event)
            if event.get("type") == "text_delta" and not stop_event.is_set():
                stop_event.set()
        return out

    events = asyncio.run(drive())
    done = (first(events, "done") or {}).get("data") or {}
    text = (first(events, "text") or {}).get("data", {}).get("text", "")
    check("取消后以 done 收尾且标 stopped", done.get("stopped") is True, json.dumps(done, ensure_ascii=False))
    check("取消后保留已收到的部分正文", bool(text) and "第" in text, text[:80])
    check("取消不产生 error 帧", "error" not in types_of(events), str(types_of(events)))
    check("取消后没有跑完全部片段", len(text) < sum(len(c) for c in STUB.chunks), text)


def test_usage_ledger(sid: int) -> None:
    """用量落账本：channel=direct、model、tokens。"""
    print("== 11. 用量账本 ==")
    path = chat_direct_service.ledger_db_path()
    check("账本库已生成", path.is_file(), str(path))
    import sqlite3

    conn = sqlite3.connect(str(path))
    rows = conn.execute(
        "SELECT channel, model, provider, input_tokens, output_tokens, step FROM usage_ledger"
        " WHERE session_id = ? ORDER BY id", (SessionService.dsh_session_id(sid),),
    ).fetchall()
    conn.close()
    check("该会话有直连用量行", len(rows) >= 1, str(rows))
    if rows:
        channel, model, provider, in_tok, out_tok, step = rows[-1]
        check("channel=direct", channel == "direct", str(rows[-1]))
        check("provider 标注 qxc-direct", provider == "qxc-direct", str(rows[-1]))
        check("记下 model 与 tokens", bool(model) and in_tok > 0 and out_tok > 0, str(rows[-1]))


def test_pack_api(client: TestClient) -> None:
    """挂包/卸包接口与错误码。"""
    print("== 12. 数据包接口 ==")
    sid = new_direct_session(client)
    resp = client.post(f"/api/sessions/{sid}/packs", json={"fixture_id": "demo:1208366"})
    body = resp.json()
    check("挂包 201", resp.status_code == 201, resp.text[:200])
    check("返回包摘要", (body.get("data") or {}).get("pack", {}).get("fixture_id") == "demo:1208366",
          resp.text[:200])
    check("重复挂同一场不产生两条",
          client.post(f"/api/sessions/{sid}/packs", json={"fixture_id": "demo:1208366"}).json()["data"]["packs_total"] == 1)
    resp = client.delete(f"/api/sessions/{sid}/packs/demo:1208366")
    check("卸包 200", resp.status_code == 200, resp.text[:200])
    resp = client.delete(f"/api/sessions/{sid}/packs/demo:1208366")
    check("重复卸包 404 REPORT_PACK_NOT_FOUND",
          resp.status_code == 404
          and (resp.json().get("error") or {}).get("type") == "REPORT_PACK_NOT_FOUND", resp.text[:200])
    MCP_FAILURES["build_match_pack"] = "到「系统设置 → 数据源与账号」确认主源可用"
    try:
        resp = client.post(f"/api/sessions/{sid}/packs", json={"fixture_id": "demo:1208366"})
        check("门面失败 → 502 REPORT_PACK_UNAVAILABLE",
              resp.status_code == 502
              and (resp.json().get("error") or {}).get("type") == "REPORT_PACK_UNAVAILABLE", resp.text[:240])
    finally:
        MCP_FAILURES.pop("build_match_pack", None)


def test_templates_api(client: TestClient) -> None:
    """内置模板清单 / 用户自建模板增删 / 内置只读 / 模式接口。"""
    print("== 13. 模板与会话模式接口 ==")
    data = client.get("/api/report/templates").json()["data"]
    keys = [t["key"] for t in data["templates"]]
    check("内置 4 份模板齐全", {"prematch", "intel", "postmatch", "plain"} <= set(keys), str(keys))
    check("菜单 4 项且带 needs_pack",
          [m["key"] for m in data["menu"]] == ["prematch", "intel", "postmatch", "plain"]
          and data["menu"][0]["needs_pack"] is True and data["menu"][3]["needs_pack"] is False,
          str(data["menu"]))
    check("内置模板满足 needs_pack 口径",
          next(t for t in data["templates"] if t["key"] == "plain")["needs_pack"] is False
          and next(t for t in data["templates"] if t["key"] == "prematch")["needs_pack"] is True)

    resp = client.put("/api/report/templates/my-pre", json={
        "body": "我的自定义赛前提示词正文：只用数据包字段，缺失写暂无，结尾加免责声明。",
        "title": "我的赛前", "needs_pack": True, "pack_kind": "prematch"})
    check("新建用户模板 200", resp.status_code == 200, resp.text[:200])
    item = client.get("/api/report/templates/my-pre")
    check("读回用户模板", item.status_code == 200 and item.json()["data"]["source"] == "user", item.text[:200])
    check("用户模板出现在清单里",
          "my-pre" in [t["key"] for t in client.get("/api/report/templates").json()["data"]["templates"]])
    resp = client.delete("/api/report/templates/my-pre")
    check("删除用户模板 200", resp.status_code == 200, resp.text[:200])
    check("删除后不可读", client.get("/api/report/templates/my-pre").status_code == 404)

    resp = client.put("/api/report/templates/prematch", json={"body": "试图改写内置模板的内容，长度足够二十个字。"})
    check("内置模板只读",
          resp.status_code == 409
          and (resp.json().get("error") or {}).get("type") == "REPORT_TEMPLATE_BUILTIN_READONLY", resp.text[:200])
    resp = client.delete("/api/report/templates/plain")
    check("内置模板不可删", resp.status_code == 409, resp.text[:200])
    resp = client.put("/api/report/templates/Bad Key!", json={"body": "x" * 30})
    check("非法 key 被拒", resp.status_code == 400
          and (resp.json().get("error") or {}).get("type") == "REPORT_TEMPLATE_INVALID", resp.text[:200])

    created_default = client.post("/api/sessions", json={"title": ""}).json()["data"]
    sid = created_default["id"]
    check("新建会话默认 mode=agent", created_default.get("mode") == "agent", str(created_default.get("mode")))
    resp = client.put(f"/api/sessions/{sid}/mode", json={"mode": "direct"})
    check("切换 direct 200", resp.status_code == 200
          and resp.json()["data"]["mode"] == "direct", resp.text[:200])
    check("会话详情带 mode=direct", client.get(f"/api/sessions/{sid}").json()["data"]["mode"] == "direct")
    resp = client.put(f"/api/sessions/{sid}/mode", json={"mode": "turbo"})
    check("非法模式 400 SESSION_MODE_INVALID",
          resp.status_code == 400
          and (resp.json().get("error") or {}).get("type") == "SESSION_MODE_INVALID", resp.text[:200])
    resp_bad_create = client.post("/api/sessions", json={"title": "", "mode": "turbo"})
    check("建会话传非法 mode → 400 SESSION_MODE_INVALID",
          resp_bad_create.status_code == 400
          and (resp_bad_create.json().get("error") or {}).get("type") == "SESSION_MODE_INVALID",
          resp_bad_create.text[:200])
    client.put(f"/api/sessions/{sid}/mode", json={"mode": "agent"})


def test_followup_new_match(client: TestClient) -> int:
    """已挂包会话追问里提到另一场对阵 → 自动追加挂包，本轮两场数据包都进提示词。"""
    print("== 15. 追问提到另一场比赛 → 自动追加挂包 ==")
    STUB.reset()
    sid = new_direct_session(client)
    send(client, sid, "先出这场的赛前分析", template="prematch", fixture_id="demo:1208366")

    STUB.reset()
    STUB.intent = ('{"intent":"analyze","home":"曼城","away":"利物浦",'
                   '"date":null,"template":"prematch"}')
    MCP_STATE["recent"] = [FIXTURE_ROW_NEW]
    before = len(STUB.requests)
    try:
        events = send(client, sid, "顺便分析一下曼城对利物浦")
    finally:
        MCP_STATE["recent"] = [FIXTURE_ROW]
    kinds = types_of(events)
    check("追问提到新对阵 → 发 pack_loaded", "pack_loaded" in kinds, str(kinds))
    loaded = (first(events, "pack_loaded") or {}).get("data") or {}
    check("pack_loaded 指向新那场", loaded.get("fixture_id") == "demo:1300000",
          json.dumps(loaded, ensure_ascii=False)[:200])
    packs = client.get(f"/api/sessions/{sid}/packs").json()["data"]["packs"]
    check("会话现在挂了两场（追加而不是覆盖）",
          [p["fixture_id"] for p in packs] == ["demo:1208366", "demo:1300000"],
          str([p["fixture_id"] for p in packs]))
    streamed = [r for r in STUB.requests[before:] if r.get("stream")]
    contents = " ".join(str(m.get("content")) for m in (streamed[-1].get("messages") if streamed else []))
    check("本轮提示词同时带两场数据包",
          "demo:1208366" in contents and "demo:1300000" in contents, contents[:200])
    check("多场包逐场标注场次（比赛标题 + fixture_id）",
          "数据包 1/2" in contents and "数据包 2/2" in contents, contents[:300])
    done = (first(events, "done") or {}).get("data") or {}
    check("本轮仍按模板出报告", done.get("template") == "prematch", json.dumps(done, ensure_ascii=False))
    probes = [r for r in STUB.requests[before:] if not r.get("stream")]
    check("只多花一次意图识别调用", len(probes) == 1, str(len(probes)))
    check("没有 error 帧", "error" not in kinds, str([e for e in events if e.get("type") == "error"]))
    return sid


def test_followup_same_pair(client: TestClient, sid: int) -> None:
    """追问里提到的就是已挂包那一对 → 本地规则直接放行，不做识别、不重复挂包。"""
    print("== 16. 追问同一对球队 → 不做识别 ==")
    STUB.reset()
    before = len(STUB.requests)
    events = send(client, sid, "布莱顿对纽卡斯尔的边路对位怎么看")
    check("同场追问不触发意图识别（无新增非流式请求）",
          all(r.get("stream") for r in STUB.requests[before:]) and len(STUB.requests) > before,
          str([r.get("stream") for r in STUB.requests[before:]]))
    kinds = types_of(events)
    check("没有 packet_loaded（不重复挂包）", "pack_loaded" not in kinds, str(kinds))
    check("正常出正文", "text" in kinds and "error" not in kinds, str(kinds))
    packs = client.get(f"/api/sessions/{sid}/packs").json()["data"]["packs"]
    check("会话仍是两场", len(packs) == 2, str([p["fixture_id"] for p in packs]))


def test_followup_recognized_same_pair(client: TestClient, sid: int) -> None:
    """本地规则命中但识别结果仍是已挂包那一对 → 不追加挂包，按追问回答。"""
    print("== 17. 识别结果与已挂包同对 → 不挂第二遍 ==")
    STUB.reset()
    STUB.intent = '{"intent":"analyze","home":"布莱顿","away":"纽卡斯尔","date":null,"template":null}'
    build_calls = [c for c in MCP_CALLS if c[0] == "build_match_pack"]
    before_build = len(build_calls)
    events = send(client, sid, "曼城和利物浦那场我更看好谁")  # 本地规则命中（新对手），模型却说回了老那一对
    kinds = types_of(events)
    check("没有 pack_loaded", "pack_loaded" not in kinds, str(kinds))
    check("没有再调 build_match_pack",
          len([c for c in MCP_CALLS if c[0] == "build_match_pack"]) == before_build,
          str(MCP_CALLS[-3:]))
    check("仍按追问出正文", "text" in kinds and "error" not in kinds, str(kinds))


def test_followup_new_match_candidates(client: TestClient, sid: int) -> None:
    """追问里提到的新对阵有多场候选 → match_candidates 后结束本轮，不挂包。"""
    print("== 18. 追问新对阵多候选 ==")
    STUB.reset()
    STUB.intent = '{"intent":"analyze","home":"阿森纳","away":"热刺","date":null,"template":null}'
    MCP_STATE["recent"] = [FIXTURE_ROW_ARS, FIXTURE_ROW_ARS_2]
    try:
        events = send(client, sid, "阿森纳对热刺那几场你怎么看")
    finally:
        MCP_STATE["recent"] = [FIXTURE_ROW]
    cand = first(events, "match_candidates")
    check("发出 match_candidates", cand is not None, str(types_of(events)))
    items = (cand or {}).get("data", {}).get("candidates") or []
    check("候选两场", len(items) == 2, json.dumps(items, ensure_ascii=False)[:200])
    done = (first(events, "done") or {}).get("data") or {}
    check("done 标 finish_reason=match_candidates", done.get("finish_reason") == "match_candidates", str(done))
    check("会话仍是两场（没有挂新包）",
          len(client.get(f"/api/sessions/{sid}/packs").json()["data"]["packs"]) == 2)
    check("本轮没走报告生成", not any(r.get("stream") for r in STUB.requests))


def test_followup_new_match_miss(client: TestClient, sid: int) -> None:
    """追问里提到的新对阵检索不到 → 如实说明后按普通追问回答。"""
    print("== 19. 追问新对阵未命中 ==")
    STUB.reset()
    STUB.intent = '{"intent":"analyze","home":"不存在的队","away":"利物浦","date":null,"template":null}'
    events = send(client, sid, "不存在的队对利物浦怎么看")
    notices = [e for e in events if e.get("type") == "notification"]
    check("发出如实说明的 notification",
          any("没能" in str(n.get("data", {}).get("text")) for n in notices),
          json.dumps(notices, ensure_ascii=False)[:240])
    check("仍按普通追问回答", "text" in types_of(events) and "error" not in types_of(events))
    req = next((r for r in STUB.requests if r.get("stream")), {})
    system_text = " ".join(str(m.get("content")) for m in (req.get("messages") or [])
                           if m.get("role") == "system")
    check("system 要求开头如实说明", chat_direct_service.NOT_FOUND_NOTE[:12] in system_text,
          system_text[-300:])
    check("没有挂新包",
          len(client.get(f"/api/sessions/{sid}/packs").json()["data"]["packs"]) == 2)


def test_multi_pack_trim(client: TestClient) -> None:
    """超过 3 场时只带最近挂的 3 场完整 JSON，其余只给摘要并在 system 里说明。"""
    print("== 20. 多场数据包长度控制 ==")
    STUB.reset()
    sid = new_direct_session(client)
    for fixture in ("demo:1208366", "demo:1300000", "demo:1400000", "demo:1500000"):
        check(f"挂包 {fixture}",
              client.post(f"/api/sessions/{sid}/packs", json={"fixture_id": fixture}).status_code == 201)
    events = send(client, sid, "这四场整体怎么看")  # 无「X 对 Y」片段：不触发识别
    check("四场时不做意图识别（本地规则没命中）",
          all(r.get("stream") for r in STUB.requests), str([r.get("stream") for r in STUB.requests]))
    check("正常出正文", "text" in types_of(events) and "error" not in types_of(events))
    contents = " ".join(str(m.get("content")) for m in (STUB.requests[-1].get("messages") or []))
    check("system 说明只带最近 3 场", "只携带最近挂载的 3 场完整 JSON" in contents, contents[:400])
    check("逐场标注总场次 1/4…4/4",
          all(f"数据包 {i}/4" in contents for i in (1, 2, 3, 4)), contents[:600])
    check("最早的包只给摘要", "（本场只给摘要" in contents, contents[:600])
    check("完整 JSON 只有 3 份", contents.count("```json") == 3, str(contents.count("```json")))
    check("最近挂的那场是完整包", contents.rstrip().endswith("```") or "切尔西" in contents)


def test_judgment_suggestion(client: TestClient, sid: int) -> None:
    """从报告提取研判建议：成功 / 无倾向 / fixture 不在会话 / 模型返回非 JSON。"""
    print("== 21. 从报告提取研判建议 ==")
    messages = client.get(f"/api/sessions/{sid}/messages").json()["data"]
    report_id = next(m["id"] for m in messages if m["role"] == "assistant")

    STUB.reset()
    STUB.suggestion = ('{"fixture_id":"demo:1208366","direction":"home_win",'
                       '"line":null,"confidence":"中","note":"主队近 5 场场均 xG 1.9"}')
    resp = client.post(f"/api/sessions/{sid}/judgment-suggestion", json={"message_id": report_id})
    body = resp.json()
    data = body.get("data") or {}
    check("提取成功 200", resp.status_code == 200, resp.text[:240])
    check("返回 message_id 与模板", data.get("message_id") == report_id
          and data.get("template") == "prematch", json.dumps(data, ensure_ascii=False)[:240])
    sug = data.get("suggestion") or {}
    check("建议含方向/置信度/依据",
          sug.get("direction") == "home_win" and sug.get("direction_label") == "主胜"
          and sug.get("confidence") == "中" and sug.get("note", "").startswith("主队近 5 场"),
          json.dumps(sug, ensure_ascii=False)[:240])
    check("建议带场次信息与 fixture_id", sug.get("fixture_id") == "demo:1208366"
          and sug.get("home_name") == "布莱顿", json.dumps(sug, ensure_ascii=False)[:240])
    check("reason 为空（成功时）", data.get("reason") == "", str(data.get("reason")))
    req = STUB.requests[-1]
    check("建议提取用一次非流式短调用且不联网",
          req.get("stream") is False and req.get("max_tokens") == 400 and "tools" not in req,
          json.dumps({k: req.get(k) for k in ("stream", "max_tokens")}))
    check("建议提取的 system 只给会话已挂的 fixture_id",
          "demo:1300000" in str((req.get("messages") or [{}])[0].get("content")),
          str((req.get("messages") or [{}])[0].get("content"))[:300])

    # 不带请求体：默认取会话最后一条助手消息
    STUB.reset()
    STUB.suggestion = ('{"fixture_id":"demo:1208366","direction":"draw",'
                       '"confidence":"低","note":"两队状态接近"}')
    resp = client.post(f"/api/sessions/{sid}/judgment-suggestion")
    last_assistant = [m["id"] for m in client.get(f"/api/sessions/{sid}/messages").json()["data"]
                      if m["role"] == "assistant"][-1]
    data = resp.json().get("data") or {}
    check("不带 body 时取最后一条助手消息",
          resp.status_code == 200 and data.get("message_id") == last_assistant,
          resp.text[:240])
    check("该轮建议可用", ((data.get("suggestion") or {}).get("direction")) == "draw",
          json.dumps(data.get("suggestion"), ensure_ascii=False)[:200])

    # 大小球方向：必须带 line
    STUB.reset()
    STUB.suggestion = ('{"fixture_id":"demo:1300000","direction":"over","line":2.5,'
                       '"confidence":"高","note":"两队近 5 场场均合计 3.1 球"}')
    resp = client.post(f"/api/sessions/{sid}/judgment-suggestion", json={"message_id": report_id})
    sug = (resp.json().get("data") or {}).get("suggestion") or {}
    check("大小球建议带 line 与中文标签",
          sug.get("line") == 2.5 and sug.get("direction_label") == "大 2.5 球",
          json.dumps(sug, ensure_ascii=False)[:200])

    # 报告无明确倾向
    STUB.reset()
    resp = client.post(f"/api/sessions/{sid}/judgment-suggestion", json={"message_id": report_id})
    data = resp.json().get("data") or {}
    check("无倾向 → suggestion=null 且 reason 说明原因",
          resp.status_code == 200 and data.get("suggestion") is None
          and "明确研判倾向" in str(data.get("reason")), json.dumps(data, ensure_ascii=False)[:240])

    # fixture 不在会话已挂包里
    STUB.reset()
    STUB.suggestion = ('{"fixture_id":"demo:999","direction":"home_win","confidence":"高","note":"x"}')
    data = client.post(f"/api/sessions/{sid}/judgment-suggestion",
                       json={"message_id": report_id}).json().get("data") or {}
    check("fixture 不在会话 → suggestion=null 且 reason 指出不在已挂包",
          data.get("suggestion") is None and "不在本会话已挂数据包" in str(data.get("reason")),
          json.dumps(data, ensure_ascii=False)[:240])

    # 模型返回非 JSON
    STUB.reset()
    STUB.suggestion = "我觉得主队会赢，大概两球优势。"
    data = client.post(f"/api/sessions/{sid}/judgment-suggestion",
                       json={"message_id": report_id}).json().get("data") or {}
    check("非 JSON → suggestion=null 且 reason 说明解析失败",
          data.get("suggestion") is None and "不是可解析的 JSON" in str(data.get("reason")),
          json.dumps(data, ensure_ascii=False)[:240])

    # 置信度不合法
    STUB.reset()
    STUB.suggestion = ('{"fixture_id":"demo:1208366","direction":"主胜","confidence":"很稳","note":"x"}')
    data = client.post(f"/api/sessions/{sid}/judgment-suggestion",
                       json={"message_id": report_id}).json().get("data") or {}
    check("置信度不合法 → suggestion=null 且 reason 指出取值",
          data.get("suggestion") is None and "高/中/低" in str(data.get("reason")),
          json.dumps(data, ensure_ascii=False)[:240])

    # 没挂包 / 消息不存在
    empty = new_direct_session(client)
    resp = client.post(f"/api/sessions/{empty}/judgment-suggestion", json={})
    check("会话没挂包 → 409 JUDGMENT_SUGGESTION_UNAVAILABLE",
          resp.status_code == 409
          and (resp.json().get("error") or {}).get("type") == "JUDGMENT_SUGGESTION_UNAVAILABLE",
          resp.text[:240])
    resp = client.post(f"/api/sessions/{sid}/judgment-suggestion", json={"message_id": 99999999})
    check("message_id 不存在 → 404 NOT_FOUND",
          resp.status_code == 404 and (resp.json().get("error") or {}).get("type") == "NOT_FOUND",
          resp.text[:240])


def test_freeze_with_origin(client: TestClient, sid: int) -> None:
    """冻结带 session_id / message_id：透传来源、method_name 默认 report:<template>、快照是摘要。"""
    print("== 22. 冻结关联报告来源 ==")
    messages = client.get(f"/api/sessions/{sid}/messages").json()["data"]
    report_id = next(m["id"] for m in messages if m["role"] == "assistant")
    FROZEN_CALLS.clear()
    resp = client.post("/api/review/judgments/freeze", json={
        "fixture_id": "demo:1208366", "direction": "home_win", "confidence": "中",
        "note": "报告里给的主胜倾向", "session_id": sid, "message_id": report_id,
    })
    check("冻结 201", resp.status_code == 201, resp.text[:240])
    call = FROZEN_CALLS[-1] if FROZEN_CALLS else {}
    check("透传 source_session_id / source_message_id",
          call.get("source_session_id") == sid and call.get("source_message_id") == report_id,
          json.dumps(call, ensure_ascii=False)[:240])
    check("method_name 默认 report:<template>", call.get("method_name") == "report:prematch",
          str(call.get("method_name")))
    snapshot = call.get("data_snapshot") or {}
    check("data_snapshot 含 pack_meta 与关键字段摘要，不是整包",
          (snapshot.get("pack_meta") or {}).get("spec") == "qxc.matchpack.v1"
          and (snapshot.get("fields") or {}).get("home_name") == "布莱顿"
          and "home_injuries" not in snapshot, json.dumps(snapshot, ensure_ascii=False)[:300])
    check("回包可见来源字段", ((resp.json().get("data") or {}).get("source_session_id")) == sid,
          str(resp.json().get("data")))

    FROZEN_CALLS.clear()
    resp = client.post("/api/review/judgments/freeze", json={
        "fixture_id": "demo:1300000", "direction": "over", "line": 2.5,
        "method_name": "my-method", "data_snapshot": {"manual": True}, "session_id": sid,
    })
    call = FROZEN_CALLS[-1] if FROZEN_CALLS else {}
    check("显式给的 method_name / data_snapshot 优先",
          call.get("method_name") == "my-method" and call.get("data_snapshot") == {"manual": True},
          json.dumps(call, ensure_ascii=False)[:240])
    check("未传 message_id 时为 null",
          call.get("source_session_id") == sid and call.get("source_message_id") is None,
          json.dumps(call, ensure_ascii=False)[:200])


def test_agent_branch(client: TestClient, engine: FakeEngine) -> None:
    """默认新建会话即为 agent 模式，走引擎、支持模板与挂包且不触发直连 HTTP。"""
    print("== 23. agent 模式分流与模板支持 ==")
    created = client.post("/api/sessions", json={"title": ""}).json()["data"]
    sid = created["id"]
    check("新建会话默认即 agent 模式", created.get("mode") == "agent", str(created.get("mode")))
    STUB.reset()
    events = send(client, sid, "深度研究一下英超保级形势")
    check("引擎被调用", len(engine.calls) == 1, str(engine.calls))
    check("直连网关未被调用", STUB.hits == 0, str(STUB.hits))
    kinds = types_of(events)
    check("引擎事件与终帧都在", "text_delta" in kinds and "tool_call" in kinds
          and "web_search" in kinds and "text" in kinds and "done" not in kinds, str(kinds))
    ws_ev = first(events, "web_search") or {}
    check("agent 下发 web_search 事件且 channel=agent",
          (ws_ev.get("data") or {}).get("channel") == "agent" and isinstance((ws_ev.get("data") or {}).get("enabled"), bool),
          str(ws_ev))
    check("终帧正文来自引擎",
          ((first(events, "text") or {}).get("data") or {}).get("text") == "引擎最终回答。")
    check("助手消息落库为引擎正文",
          client.get(f"/api/sessions/{sid}/messages").json()["data"][-1]["content"] == "引擎最终回答。")

    # agent 模式支持报告模板 + 挂包：未挂包时先报 409 REPORT_PACK_REQUIRED（不落库），带 fixture_id 时自动挂包+注入模板+发 done(template)
    tpl_sid = client.post("/api/sessions", json={"title": ""}).json()["data"]["id"]
    resp_req = client.post(f"/api/sessions/{tpl_sid}/messages", json={"content": "出赛前分析", "template": "prematch"})
    check("agent 带需包模板且未挂包 → 409 REPORT_PACK_REQUIRED",
          resp_req.status_code == 409 and (resp_req.json().get("error") or {}).get("type") == "REPORT_PACK_REQUIRED",
          resp_req.text[:200])
    check("409 时未落库用户消息", client.get(f"/api/sessions/{tpl_sid}/messages").json()["data"] == [])

    before_calls = len(engine.calls)
    tpl_events = send(client, tpl_sid, "按赛前模板分析", template="prematch", fixture_id="demo:1208366")
    tpl_kinds = types_of(tpl_events)
    check("agent 带 fixture_id 发出 pack_loaded", "pack_loaded" in tpl_kinds, str(tpl_kinds))
    check("agent 带模板发出 done 且标注 channel=agent 与 template",
          ((first(tpl_events, "done") or {}).get("data") or {}).get("channel") == "agent"
          and ((first(tpl_events, "done") or {}).get("data") or {}).get("template") == "prematch",
          str(first(tpl_events, "done")))
    check("agent 模板正文已注入引擎 prompt",
          len(engine.calls) == before_calls + 1 and "赛前分析报告" in engine.calls[-1][1],
          engine.calls[-1][1][:200] if len(engine.calls) > before_calls else "")


def test_browse_today_candidates(client: TestClient) -> None:
    """未挂包且泛问今日/焦点赛程时：直连自动拉赛程、发 match_candidates 并向 system 注入数据源上下文。"""
    print("== 24. 未挂包泛问自动拉赛程候选 ==")
    sid = new_direct_session(client)
    STUB.reset()
    MCP_CALLS.clear()
    STUB.intent = '{"intent":"chat","home":null,"away":null,"date":null,"template":null}'
    events = send(client, sid, "帮我看看今日焦点赛事的市场参考值有没有明显异动，讲讲变化方向")
    kinds = types_of(events)
    check("自动调用了 list_fixtures 与 latest_fixture_date",
          any(name == "list_fixtures" for name, _ in MCP_CALLS)
          and any(name == "latest_fixture_date" for name, _ in MCP_CALLS),
          str(MCP_CALLS))
    cand = first(events, "match_candidates")
    check("下发 match_candidates 事件", cand is not None, str(kinds))
    items = ((cand or {}).get("data") or {}).get("candidates") or []
    check("候选列表包含赛程比赛且带 fixture_id",
          len(items) >= 1 and all(str(c.get("fixture_id") or "").startswith("demo:") for c in items),
          json.dumps(items, ensure_ascii=False)[:240])
    check("正常产出 text 与 done 事件", "text" in kinds and "done" in kinds and "error" not in kinds, str(kinds))

    stream_req = next((r for r in STUB.requests if r.get("stream")), {})
    system_text = " ".join(str(m.get("content")) for m in (stream_req.get("messages") or []) if m.get("role") == "system")
    check("system 含当前数据源状态与可选赛程清单",
          "当前数据源状态" in system_text and "当前数据源可选赛程" in system_text and "布莱顿" in system_text,
          system_text[-400:])
    check("system 不再含过时的「输入框旁的菜单」",
          "输入框旁的菜单" not in system_text, system_text[:300])

    msgs_db = client.get(f"/api/sessions/{sid}/messages").json()["data"]
    check("落库助手事件包含 match_candidates（刷新不丢）",
          len(msgs_db) == 2 and any(e.get("type") == "match_candidates" for e in (msgs_db[1].get("events") or [])),
          str([e.get("type") for e in (msgs_db[1].get("events") or [])]) if len(msgs_db) == 2 else str(len(msgs_db)))


def test_ipv6_fallback_and_web_search_400() -> None:
    """IPv6 不可达自动识别与联网参数 HTTP 400 优先诊断（不被 stream_options 重试掩盖）。"""
    import asyncio
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    print("== 25. IPv6 不可达判断与联网参数 400 直诊 ==")
    check(
        "_is_ipv6_connect_error 识别 Errno 101 并排除 IPv6 字面量",
        direct_llm._is_ipv6_connect_error(
            httpx.ConnectError("[Errno 101] Network is unreachable"),
            "https://cpa.example.com:8999/v1",
        )
        and not direct_llm._is_ipv6_connect_error(
            httpx.ConnectError("[Errno 101] Network is unreachable"),
            "http://[::1]:8999/v1",
        )
        and not direct_llm._is_ipv6_connect_error(
            httpx.ReadTimeout("read timed out"),
            "https://cpa.example.com:8999/v1",
        ),
    )

    hits: list[dict] = []

    class Handler400(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):  # noqa: N802
            n = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(n) if n > 0 else b"{}"
            hits.append(json.loads(raw.decode("utf-8")))
            payload = json.dumps({
                "error": {
                    "message": "unknown tool type: , currently only function and plugin are supported",
                    "type": "invalid_request_error",
                },
            }).encode("utf-8")
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler400)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        cfg = direct_llm.DirectConfig(
            base_url=f"http://127.0.0.1:{port}/v1",
            api_key=STUB_KEY,
            model="kimi-k3.1-pro",
            web_search_enabled=True,
            extra_body={"tools": [{"google_search": {}}]},
        )
        client = direct_llm.DirectLLM(cfg, session_id=999)

        async def _run():
            async for _ in client.stream([{"role": "user", "content": "hi"}]):
                pass

        caught = None
        try:
            asyncio.run(_run())
        except Exception as e:  # noqa: BLE001
            caught = e

        check(
            "带联网参数遇到 unknown tool type 400 直接抛 LLM_GATEWAY_ERROR，不浪费 stream_options 重试",
            caught is not None
            and getattr(caught, "err_type", None) == "LLM_GATEWAY_ERROR"
            and len(hits) == 1
            and "unknown tool type" in str(getattr(caught, "ai_note", ""))
            and "留空 {}" in str(getattr(caught, "fix", "")),
            f"hits={len(hits)}, caught={caught!r}",
        )
    finally:
        srv.shutdown()
        srv.server_close()


def test_kimi_two_round_web_search() -> None:
    """Kimi $web_search 两轮 tool_calls 自动回传闭环（保留 reasoning_content 与 tool arguments）。"""
    import asyncio
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    print("== 26. Kimi $web_search 两轮自动闭环 ==")
    requests_log: list[dict] = []

    class HandlerKimiSearch(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):  # noqa: N802
            n = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(n) if n > 0 else b"{}"
            req = json.loads(raw.decode("utf-8"))
            requests_log.append(req)
            idx = len(requests_log)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.end_headers()
            if idx == 1:
                chunks = [
                    {"choices": [{"index": 0, "delta": {"reasoning_content": "先搜索赛程"}, "finish_reason": None}]},
                    {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "id": "ws_call_1", "type": "builtin_function", "function": {"name": "$web_search", "arguments": "{\"query\":"}}]}, "finish_reason": None}]},
                    {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": "\"今晚英超\"}"}}]}, "finish_reason": "tool_calls"}]},
                ]
            else:
                chunks = [
                    {"choices": [{"index": 0, "delta": {"content": "已联网检索到"}, "finish_reason": None}]},
                    {"choices": [{"index": 0, "delta": {"content": "今晚焦点战果。"}, "finish_reason": "stop"}]},
                ]
            for c in chunks:
                self.wfile.write(f"data: {json.dumps(c, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.write(b"data: [DONE]\n\n")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), HandlerKimiSearch)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        cfg = direct_llm.DirectConfig(
            base_url=f"http://127.0.0.1:{port}/v1",
            api_key=STUB_KEY,
            model="kimi-k3",
            web_search_enabled=True,
            extra_body={"tools": [{"type": "builtin_function", "function": {"name": "$web_search"}}]},
        )
        client = direct_llm.DirectLLM(cfg, session_id=1001)
        out_events: list[dict] = []

        async def _run():
            async for ev in client.stream([{"role": "user", "content": "查一下今晚比赛"}]):
                out_events.append(ev)

        asyncio.run(_run())
        text_joined = "".join(e["data"]["text"] for e in out_events if e["type"] == "text_delta")
        check("Kimi 两轮触发两次 POST 且完整产出正文", len(requests_log) == 2 and text_joined == "已联网检索到今晚焦点战果。", text_joined)
        if len(requests_log) == 2:
            msgs2 = requests_log[1]["messages"]
            asst = msgs2[-2]
            tool = msgs2[-1]
            check(
                "第 2 轮正确回传 assistant.tool_calls、reasoning_content 与 tool 原样 arguments",
                asst.get("role") == "assistant"
                and asst.get("reasoning_content") == "先搜索赛程"
                and asst.get("tool_calls")[0]["id"] == "ws_call_1"
                and tool.get("role") == "tool"
                and tool.get("name") == "$web_search"
                and tool.get("content") == '{"query":"今晚英超"}',
                json.dumps(msgs2[-2:], ensure_ascii=False),
            )
    finally:
        srv.shutdown()
        srv.server_close()


def test_upcoming_scan_and_smart_disambiguate(client: TestClient) -> None:
    """无日期时优先扫描近期待开 list_fixtures，混合「1未开+1完场」时自动锁定未开赛不反问。"""
    from datetime import datetime, timedelta, timezone

    print("== 27. 无日期未开赛定位与混合候选自动消歧 ==")
    today_str = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    upcoming_row = dict(FIXTURE_ROW_NEW, date=f"{today_str}T20:00:00+08:00", status_short="NS")
    finished_row = dict(FIXTURE_ROW_NEW, fixture_id="demo:1300002", date="2025-11-02T20:00:00+08:00", status_short="FT")

    # 用例 A：get_team_recent_fixtures 返回空（无历史），但今日 list_fixtures 含未开赛 → 仍命中并直接挂包出报告
    orig_call = mcp_client.call_tool

    async def mock_upcoming_only(name: str, arguments: dict | None = None):
        args = arguments or {}
        if name == "list_fixtures" and args.get("date") == today_str:
            return {"data": [upcoming_row], "source": "demo", "coverage": {"status": "full"}, "ai_note": "今日赛程。"}
        if name == "get_team_recent_fixtures":
            return {"data": [], "source": "demo", "coverage": {"status": "empty"}, "ai_note": "无完赛。"}
        return await orig_call(name, arguments)

    mcp_client.call_tool = mock_upcoming_only
    try:
        STUB.reset()
        STUB.intent = '{"intent":"analyze","home":"曼城","away":"利物浦","date":null,"template":null}'
        sid = new_direct_session(client)
        events = send(client, sid, "西甲 周六005 曼城 - 利物浦 给我分析预测这场比赛的结果")
        kinds = types_of(events)
        check("无日期时自动扫描今日赛程命中未开赛并挂包",
              "pack_loaded" in kinds and "match_candidates" not in kinds and "text" in kinds,
              str(kinds))
        loaded = (first(events, "pack_loaded") or {}).get("data") or {}
        check("挂上的数据包为未开赛 demo:1300000", loaded.get("fixture_id") == "demo:1300000", str(loaded))
    finally:
        mcp_client.call_tool = orig_call

    # 用例 B：intent.date 指定日 + 前后日共返回「1未开赛 + 1完场」时，自动选未开赛不反问
    async def mock_mixed(name: str, arguments: dict | None = None):
        args = arguments or {}
        if name == "list_fixtures" and args.get("date") == today_str:
            return {
                "data": [upcoming_row, finished_row],
                "source": "demo",
                "coverage": {"status": "full"},
                "ai_note": "混合赛程。",
            }
        return await orig_call(name, arguments)

    mcp_client.call_tool = mock_mixed
    try:
        STUB.reset()
        STUB.intent = f'{{"intent":"analyze","home":"曼城","away":"利物浦","date":"{today_str}","template":"prematch"}}'
        sid2 = new_direct_session(client)
        events2 = send(client, sid2, "帮我分析曼城 vs 利物浦")
        kinds2 = types_of(events2)
        check("1未开+1完场混合时自动选未开赛（不反问 match_candidates）",
              "pack_loaded" in kinds2 and "match_candidates" not in kinds2
              and ((first(events2, "pack_loaded") or {}).get("data") or {}).get("fixture_id") == "demo:1300000",
              str(kinds2))
    finally:
        mcp_client.call_tool = orig_call


def main() -> int:
    """串行执行全部用例并汇总。"""
    init_db()
    mcp_client.call_tool = fake_mcp
    base_url, server = start_gateway()
    settings_service.save_llm_config(base_url=base_url, api_key=STUB_KEY)
    # 模型名走工作台「默认模型」（与界面同一条读取链），不依赖开发机环境变量
    settings_service.set_workbench_settings({"default_model": "stub-model"})
    engine = FakeEngine()
    client = build_app(engine)
    try:
        sid_menu = test_menu_with_pack(client, base_url)
        test_pack_required(client)
        sid_intent = test_intent_unique(client)
        test_intent_candidates(client)
        test_intent_miss(client)
        test_follow_up(client, sid_intent)
        test_extra_body(client)
        test_gateway_errors(client)
        test_timeout(client)
        test_stop(client)
        test_usage_ledger(sid_menu)
        test_pack_api(client)
        test_templates_api(client)
        sid_multi = test_followup_new_match(client)
        test_followup_same_pair(client, sid_multi)
        test_followup_recognized_same_pair(client, sid_multi)
        test_followup_new_match_candidates(client, sid_multi)
        test_followup_new_match_miss(client, sid_multi)
        test_multi_pack_trim(client)
        test_judgment_suggestion(client, sid_multi)
        test_freeze_with_origin(client, sid_multi)
        test_agent_branch(client, engine)
        test_browse_today_candidates(client)
        test_ipv6_fallback_and_web_search_400()
        test_kimi_two_round_web_search()
        test_upcoming_scan_and_smart_disambiguate(client)
    finally:
        server.should_exit = True
        time.sleep(0.2)
    print(f"\n直连通路：通过 {passed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
