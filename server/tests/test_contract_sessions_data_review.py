"""sessions / data / review 三个路由模块的接口契约回归（M1 统一外壳改造）。

覆盖：
1. 成功外壳：code/msg/data/ai_note/request_id 齐全，ai_note 非空；
2. 失败按注册表错误码：NOT_FOUND / SESSION_RUNNING / SESSION_NO_ACTIVE_RUN /
   DATA_SERVICE_UNAVAILABLE / DATA_QUERY_FAILED / JUDGMENT_FREEZE_REJECTED 等；
3. MCP 工具返回新旧两种结构都能解包：新结构透传 ai_note、error 转业务错误码，
   旧结构原样返回并用路由默认说明；
4. SSE error 事件的 data 为 {message, ai_note, error:{type,fix,retryable}}，
   缺模型配置映射 LLM_NOT_CONFIGURED。

为什么自建最小 FastAPI 应用而不是直接导 app.main：本套件只验证这三个模块的契约，
不随其他路由模块的并行改造而红；真实装配（Host/Origin 门禁、全量路由）由
tests/test_ai_contract.py 覆盖。

纯本地隔离：数据目录重定向到临时目录，MCP 一律桩替换，不访问 8601 与付费接口。
运行方式：
    cd server && .venv/bin/python tests/test_contract_sessions_data_review.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
STUDIO_ROOT = SERVER_DIR.parent
sys.path[:0] = [str(SERVER_DIR), str(STUDIO_ROOT)]

passed = failed = 0

from _iso import isolate  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="qxc-contract-sdr-"))
isolate(TMP)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.contract import handlers as contract_handlers  # noqa: E402
from app.contract.notes import note_for  # noqa: E402
from app.db import init_db  # noqa: E402
from app.engine.dsh_runner import EngineConfigError  # noqa: E402
from app.routers import data as data_router  # noqa: E402
from app.routers import review as review_router  # noqa: E402
from app.routers import sessions as sessions_router  # noqa: E402
from app.services import mcp_client  # noqa: E402
from app.services.run_registry import registry  # noqa: E402
from app.services.session_service import SessionService  # noqa: E402

BASE = "http://127.0.0.1:8620"


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录一条断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


class FakeEngine:
    """引擎适配器桩：只实现路由用到的三个方法，行为由构造参数决定。"""

    def __init__(self, error: Exception | None = None):
        self.error = error
        self.stopped: list[str] = []

    async def run(self, session_id, prompt, *, on_event=None, model=None):
        """不真正跑引擎；配置错误场景直接抛 EngineConfigError。"""
        if self.error:
            raise self.error
        raise AssertionError("本套件不应触达真实引擎运行")

    async def stop(self, session_id):
        """记录停止调用。"""
        self.stopped.append(session_id)

    async def close(self):
        """无资源可释放。"""


def build_app(engine_error: Exception | None = None) -> FastAPI:
    """装配只含本套件三个路由的最小应用（契约处理器与真实应用一致）。"""
    app = FastAPI()
    contract_handlers.install(app)
    for module in (sessions_router, data_router, review_router):
        app.include_router(module.router)
    app.state.engine = FakeEngine(engine_error)
    return app


def use_tool(handler) -> None:
    """把 MCP 客户端换成桩：handler(name, args) 返回裸结果，或抛 RuntimeError。"""
    async def fake_call(name, arguments=None):
        return handler(name, arguments or {})

    mcp_client.call_tool = fake_call


def parse_envelope(label: str, resp, status: int = 200) -> dict:
    """校验统一成功外壳字段并返回响应体。"""
    body = resp.json()
    ok = (resp.status_code == status and body.get("code") == status
          and "data" in body and body.get("ai_note") and body.get("request_id")
          and "error" not in body)
    check(f"{label} → {status} 成功外壳", bool(ok), resp.text[:200])
    return body


def parse_error(label: str, resp, status: int, err_type: str) -> dict:
    """校验统一失败外壳字段并返回响应体。"""
    body = resp.json()
    err = body.get("error") or {}
    ok = (resp.status_code == status and body.get("code") == status and body.get("data") is None
          and err.get("type") == err_type and bool(err.get("fix")) and bool(body.get("ai_note"))
          and bool(body.get("request_id")))
    check(f"{label} → {status} {err_type}", bool(ok), resp.text[:240])
    return body


def drain_sse(resp) -> list[dict]:
    """读取 SSE 流到结束，返回解析后的事件列表。"""
    events: list[dict] = []
    for line in resp.iter_lines():
        if line.startswith("data: "):
            events.append(json.loads(line[6:]))
    return events


# ---------------------------------------------------------------------------
# 1. 会话 CRUD 外壳
# ---------------------------------------------------------------------------
print("== 1. 会话 CRUD ==")
init_db()
client = TestClient(build_app(), base_url=BASE)

resp = client.post("/api/sessions", json={"title": ""})
body = parse_envelope("创建会话", resp, 201)
sid = body["data"]["id"]
check("新建会话 data 带 id 且不下发引擎会话键",
      isinstance(sid, int) and "dsh_session_id" not in body["data"], str(body["data"]))

body = parse_envelope("会话列表", client.get("/api/sessions"))
check("列表含新会话", any(s["id"] == sid for s in body["data"]), str(body["data"])[:200])

parse_envelope("会话详情", client.get(f"/api/sessions/{sid}"))
body = parse_envelope("历史消息（空）", client.get(f"/api/sessions/{sid}/messages"))
check("新会话历史为空数组", body["data"] == [], str(body["data"]))

body = parse_envelope("会话检索", client.get("/api/sessions/search", params={"q": "任意"}))
check("检索无命中为空数组", body["data"] == [], str(body["data"]))

parse_error("不存在的会话", client.get("/api/sessions/987654"), 404, "NOT_FOUND")

# ---------------------------------------------------------------------------
# 2. 会话运行期错误码
# ---------------------------------------------------------------------------
print("== 2. 会话运行错误码 ==")
handle = registry.try_begin(sid)
check("占位运行权成功", handle is not None)
parse_error("同会话并发发送", client.post(f"/api/sessions/{sid}/messages", json={"content": "x"}),
            409, "SESSION_RUNNING")
registry.end(sid, handle)

parse_error("无进行中运行重连", client.get(f"/api/sessions/{sid}/stream"), 409, "SESSION_NO_ACTIVE_RUN")

# 会话引擎关联缺失（dsh_session_id 被清空的落库不完整场景）
# 新会话默认 mode=direct（直连模型），而 SESSION_ENGINE_LINK_MISSING 只属于引擎通路：
# 这里显式把会话切到 agent，保持原有"引擎通路缺关联键"的覆盖不变。
broken = SessionService.create("损坏会话", None)
SessionService.set_mode(broken.id, "agent")
with_broken = __import__("app.db", fromlist=["db"]).db
with with_broken() as conn:
    conn.execute("UPDATE wb_sessions SET dsh_session_id = NULL WHERE id = ?", (broken.id,))
    conn.commit()
parse_error("引擎关联缺失", client.post(f"/api/sessions/{broken.id}/messages", json={"content": "x"}),
            500, "SESSION_ENGINE_LINK_MISSING")

body = parse_envelope("停止无运行会话", client.post(f"/api/sessions/{sid}/stop"), 202)
check("停止返回 was_running=false", body["data"]["was_running"] is False, str(body["data"]))

body = parse_envelope("删除会话", client.delete(f"/api/sessions/{sid}"))
check("删除后 data 为 null", body["data"] is None, str(body["data"]))
parse_error("删除后再取", client.get(f"/api/sessions/{sid}"), 404, "NOT_FOUND")

# ---------------------------------------------------------------------------
# 3. SSE error 事件（缺模型配置 → LLM_NOT_CONFIGURED）
# ---------------------------------------------------------------------------
print("== 3. SSE error 事件 ==")
sse_client = TestClient(
    build_app(EngineConfigError("LLM 网关未配置：请在「我的 · 模型接入」填写网关地址")), base_url=BASE)
sse_sid = sse_client.post("/api/sessions", json={"title": "sse"}).json()["data"]["id"]
# 本段验证的是「引擎通路缺模型配置 → SSE error 帧映射 LLM_NOT_CONFIGURED」，
# 所以显式切到 agent：direct 通路走的是同一个错误码，但失败点在直连网关解析处，覆盖点不同。
SessionService.set_mode(sse_sid, "agent")
with sse_client.stream("POST", f"/api/sessions/{sse_sid}/messages", json={"content": "你好"}) as r:
    check("SSE 响应 200 且为事件流", r.status_code == 200
          and "text/event-stream" in r.headers.get("content-type", ""), str(r.status_code))
    events = drain_sse(r)
err_events = [e for e in events if e.get("type") == "error"]
check("收到 error 事件", len(err_events) == 1, str([e.get("type") for e in events]))
if err_events:
    payload = err_events[0]["data"]
    err = payload.get("error") or {}
    check("error 事件带 message/ai_note/error 三件套",
          bool(payload.get("message")) and bool(payload.get("ai_note"))
          and err.get("type") == "LLM_NOT_CONFIGURED" and bool(err.get("fix")),
          json.dumps(payload, ensure_ascii=False)[:300])
    check("error 事件说明为中文且不泄露原始堆栈",
          "模型网关" in payload.get("message", "") and "Traceback" not in json.dumps(payload),
          payload.get("message", ""))

# ---------------------------------------------------------------------------
# 4. data：新结构 / 旧结构 / 错误分类
# ---------------------------------------------------------------------------
print("== 4. 数据视图 ==")
TOOL_NOTE = "演示数据源只含 2020/21～2025/26 赛季，查当前赛季将返回空列表，这不是故障。"

use_tool(lambda name, args: {
    "data": [{"fixture_id": 1001, "league_zh": "英超"}],
    "source": "demo", "coverage": "2020-2025", "ai_note": TOOL_NOTE,
})
body = parse_envelope("新结构取赛程", client.get("/api/data/fixtures", params={"date": "2024-05-01"}))
check("新结构取 data 并透传工具 ai_note（首行附来源说明）",
      body["data"] == [{"fixture_id": 1001, "league_zh": "英超"}]
      and body["ai_note"].startswith("【数据来源】source=demo")
      and body["ai_note"].endswith(TOOL_NOTE),
      json.dumps(body, ensure_ascii=False)[:300])

use_tool(lambda name, args: [{"team_id": 42, "name_zh": "阿森纳"}])
body = parse_envelope("旧结构检索球队", client.get("/api/data/teams/search", params={"keyword": "阿森纳"}))
check("旧结构原样返回", body["data"] == [{"team_id": 42, "name_zh": "阿森纳"}], str(body["data"]))
check("旧结构用路由默认说明", body["ai_note"] == note_for(data_router.search_teams), body["ai_note"][:80])

use_tool(lambda name, args: {
    "data": None,
    "error": {"type": "unknown_tool_error", "message": "team_id 999999 不存在",
              "fix": "用 search_teams 取真实 ID"},
    "ai_note": "工具侧拒绝：team_id 未在演示数据源中找到。",
})
body = parse_error("新结构 error → 查询失败", client.get("/api/data/teams/999999"),
                   400, "DATA_QUERY_FAILED")
check("工具错误消息进 context.detail 且透传工具 ai_note",
      "999999" in str(body["error"]["context"].get("detail"))
      and body["ai_note"].startswith("工具侧拒绝"), json.dumps(body, ensure_ascii=False)[:300])


def raise_service_down(name, args):
    """模拟数据服务进程未启动。"""
    raise RuntimeError("数据服务暂不可用：Connection refused")


use_tool(raise_service_down)
parse_error("数据服务不可用", client.get("/api/data/h2h", params={"team_id_a": 1, "team_id_b": 2}),
            503, "DATA_SERVICE_UNAVAILABLE")


def raise_query_failed(name, args):
    """模拟工具执行报错（isError）。"""
    raise RuntimeError("数据查询失败：fixture 不存在")


use_tool(raise_query_failed)
parse_error("查询执行失败", client.get("/api/data/fixtures/1"), 400, "DATA_QUERY_FAILED")
parse_error("赛程日期格式非法", client.get("/api/data/fixtures", params={"date": "2024/05/01"}),
            422, "VALIDATION_FAILED")

# ---------------------------------------------------------------------------
# 5. review：成果归档 + 判断库拒绝
# ---------------------------------------------------------------------------
print("== 5. 复盘归档与判断 ==")
body = parse_envelope("存入成果", client.post("/api/review/reports", json={
    "session_id": 1, "title": "阿森纳赛前判断", "content_md": "## 结论\n主胜。", "evidence": {"x": 1},
}), 201)
rid = body["data"]["id"]
parse_envelope("成果列表", client.get("/api/review/reports"))
parse_envelope("成果详情", client.get(f"/api/review/reports/{rid}"))
export_resp = client.get(f"/api/review/reports/{rid}/export")
check("成果导出为 Markdown 附件（不套外壳）",
      export_resp.status_code == 200 and "text/markdown" in export_resp.headers.get("content-type", "")
      and "attachment" in export_resp.headers.get("content-disposition", ""),
      export_resp.text[:120])
parse_error("不存在的成果", client.get("/api/review/reports/987654"), 404, "NOT_FOUND")
body = parse_envelope("删除成果", client.delete(f"/api/review/reports/{rid}"))
check("删除成果 return data=null", body["data"] is None, str(body["data"]))

use_tool(lambda name, args: {"error": "该场比赛已完赛，不能冻结赛前判断（赛后冻结等于数据穿越）"})
parse_error("冻结被拒（旧结构 error）", client.post("/api/review/judgments/freeze", json={
    "fixture_id": "demo:1001", "direction": "home_win",
}), 400, "JUDGMENT_FREEZE_REJECTED")

use_tool(lambda name, args: {"error": "判断 7 状态为 withdrawn，只能修订活跃版本"})
parse_error("修订被拒（旧结构 error）", client.post("/api/review/judgments/7/revise", json={}),
            400, "JUDGMENT_REVISE_REJECTED")

use_tool(lambda name, args: {"error": "判断 7 不存在或已非活跃状态"})
parse_error("撤回被拒（旧结构 error）", client.post("/api/review/judgments/7/withdraw"),
            400, "JUDGMENT_WITHDRAW_REJECTED")

use_tool(lambda name, args: {
    "data": [{"id": 3, "fixture_id": 1001, "direction": "home_win", "status": "active"}],
    "source": "judgments", "coverage": "近 30 天",
    "ai_note": "判断库只返回活跃判断，历史版本在 data[].versions 中。",
})
body = parse_envelope("判断列表（新结构）", client.get("/api/review/judgments", params={"status": "active"}))
check("判断列表透传 data 与工具说明（首行附来源说明）",
      body["data"][0]["id"] == 3 and body["ai_note"].startswith("【数据来源】source=judgments")
      and "判断库只返回" in body["ai_note"], str(body)[:200])

use_tool(raise_service_down)
parse_error("手动结算时数据服务不可用", client.post("/api/review/judgments/settle"),
            503, "DATA_SERVICE_UNAVAILABLE")
parse_envelope("结算调度状态", client.get("/api/review/judgments/settle/status"))

print(f"\n结果：{passed} 通过 / {failed} 失败")
sys.exit(1 if failed else 0)
