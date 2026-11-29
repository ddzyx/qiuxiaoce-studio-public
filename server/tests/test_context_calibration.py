"""v2.1 重构回归：领域库 0009 迁移、会话直挂材料、双模上下文统一组装、零 Token 多维回测与校准卡、升级报告模板。

纯本地离线隔离测试：使用 `_iso.isolate` 与 `_iso.isolate_assets` 将运行目录与资产目录全部重定向到临时目录，
直连通路起本地随机端口桩网关，Agent 通路桩掉 `_holder_for`（不启动真实 dsh 子进程）。

运行方式：
    cd server && QXC_DATA_DIR=$(mktemp -d) QXC_ASSETS_DIR=$(pwd)/../engine-assets .venv/bin/python tests/test_context_calibration.py
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import sqlite3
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


TMP = Path(tempfile.mkdtemp(prefix="qxc-ctx-cal-"))
from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)
os.environ.pop("QXC_DIRECT_IDLE_TIMEOUT_SECONDS", None)

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse, StreamingResponse  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.db as dbm  # noqa: E402
from app.contract import handlers as contract_handlers  # noqa: E402
from app.engine.dsh_runner import DshEngineAdapter  # noqa: E402
from app.routers import materials as materials_router  # noqa: E402
from app.routers import report as report_router  # noqa: E402
from app.routers import sessions as sessions_router  # noqa: E402
from app.routers import settings as settings_router  # noqa: E402
from app.services import (  # noqa: E402
    calibration_service,
    context_assembler,
    material_service,
    mcp_client,
    report_prompts_service,
    settings_service,
)
from app.services.session_service import SessionService  # noqa: E402

BASE = "http://127.0.0.1:8620"
STUB_KEY = "sk-test-" + "a" * 12

# 确认业务层没有导入 dsh SDK
SDK_CLEAN_BEFORE = "deepseek_harness" not in sys.modules


# ---------------------------------------------------------------------------
# 桩：OpenAI 兼容网关 & MCP 数据门面
# ---------------------------------------------------------------------------

CAPTURED_REQUESTS: list[dict] = []
gateway_app = FastAPI()


@gateway_app.post("/v1/chat/completions")
async def gateway_completions(request: Request):
    """记录请求体并返回确定性流式或短调用响应。"""
    body = await request.json()
    CAPTURED_REQUESTS.append(body)
    if not body.get("stream"):
        return JSONResponse({
            "choices": [{"message": {"content": '{"intent":"chat"}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        })

    async def gen():
        payload = {"choices": [{"delta": {"content": "报告正文完成。"}, "finish_reason": "stop"}]}
        yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
        yield 'data: {"usage":{"prompt_tokens":80,"completion_tokens":12,"total_tokens":92}}\n\n'
        yield "data: [DONE]\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


def start_gateway() -> tuple[str, uvicorn.Server]:
    """启动本地桩网关。"""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
    config = uvicorn.Config(gateway_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True).start()
    base = f"http://127.0.0.1:{port}/v1"
    for _ in range(200):
        try:
            httpx.get(f"http://127.0.0.1:{port}/openapi.json", timeout=0.2)
            return base, server
        except Exception:  # noqa: BLE001
            time.sleep(0.05)
    raise RuntimeError("桩网关启动超时")


PACK_WITH_CUSTOM = {
    "title": "赛前分析：青松联 vs 蓝湾城",
    "fixture_id": "local:9001",
    "league_id": "local:1",
    "league_name": "星辰甲级联赛",
    "kickoff": "2026-06-15 20:00:00",
    "home_name": "青松联",
    "away_name": "蓝湾城",
    "home_xg_per_game": 1.75,
    "away_xg_per_game": 1.12,
    "custom_fields": {
        "motivation_home": 8.5,
        "pitch_tag": "雨战湿滑",
    },
    "pack_meta": {
        "spec": "qxc.matchpack.v1",
        "source": "local",
        "source_plugin": "official-local-import",
        "fixture_id": "local:9001",
        "built_at": 1762000000,
        "is_full_pack": True,
        "missing": ["referee"],
        "custom_field_defs": {
            "motivation_home": {
                "label": "主队战意分",
                "field_type": "number",
                "unit": "分",
                "ai_note": "0-10 人工评估战意分，≥8 为高战意",
                "target_table": "fixtures",
            },
            "pitch_tag": {
                "label": "场地气候标签",
                "field_type": "tag",
                "unit": "",
                "ai_note": "赛前草皮与天气工况标签",
                "target_table": "fixtures",
            },
        },
    },
}


async def fake_mcp(name: str, arguments: dict | None = None):
    """门面桩：返回带 custom_fields 与 custom_field_defs 的标准数据包。"""
    args = arguments or {}
    if name == "build_match_pack" and args.get("fixture_id") == "local:9001":
        return {"data": dict(PACK_WITH_CUSTOM), "source": "local",
                "coverage": {"status": "full", "reason": ""}, "ai_note": "本地导入包"}
    return {"data": None, "error": {"type": "ENTITY_NOT_FOUND", "fix": "换 ID"}, "ai_note": "不存在"}


def drain_sse(resp) -> list[dict]:
    """读取 SSE 事件列表。"""
    return [json.loads(line[6:]) for line in resp.iter_lines() if line.startswith("data: ")]


def build_app() -> TestClient:
    """装配含 sessions / report / settings / materials 的最小 FastAPI 应用。"""
    app = FastAPI()
    contract_handlers.install(app)
    for mod in (sessions_router, report_router, settings_router, materials_router):
        app.include_router(mod.router)
    return TestClient(app, base_url=BASE)


# ---------------------------------------------------------------------------
# 用例 1：数据库 _MIGRATION_0009 结构验收
# ---------------------------------------------------------------------------

def test_migration_0009() -> None:
    """验证第 9 号迁移全部表、列、索引均已落地。"""
    print("== 1. _MIGRATION_0009 表与列 ==")
    dbm.init_db()
    with dbm.db() as conn:
        versions = [r["version"] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
        check("schema_migrations 含 1..9", set(range(1, 10)) <= set(versions), str(versions))

        sess_cols = {r["name"] for r in conn.execute("PRAGMA table_info(wb_sessions)")}
        check("wb_sessions 含 use_calibration 列", "use_calibration" in sess_cols, str(sess_cols))

        tables = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        expected_tables = {
            "wb_session_materials",
            "wb_import_recipes",
            "wb_calibration_cards",
            "wb_backtest_snapshots",
            "wb_scheduler_logs",
        }
        check("5 张 v2.1 新表全部创建", expected_tables <= tables, str(tables))


# ---------------------------------------------------------------------------
# 用例 2：零 Token 多维回测与个人校准卡 7 个导出函数
# ---------------------------------------------------------------------------

def test_calibration_service() -> None:
    """验证 calibration_service 7 个公开函数及 4 维聚合回测逻辑。"""
    print("== 2. calibration_service 7 个公开函数与零 Token 回测 ==")
    empty_report = calibration_service.compute_backtest_report(refresh=True, trigger_source="manual")
    check("空判断库回测返回 0 场且不报错",
          empty_report["total_settled"] == 0 and empty_report["overall_hit_rate"] is None,
          str(empty_report))

    # 初始化并写入测试用判断库
    from judgments import store as jstore

    jdb = calibration_service.judgments_db_path()
    jdb.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(jdb))
    conn.executescript((STUDIO_ROOT / "judgments" / "schema.sql").read_text(encoding="utf-8"))

    # 造 8 条记录：
    # - 5 条已结算 active（含 hit / miss / push，覆盖多方法、多联赛、多置信度、数值型+标签型 custom_fields）
    # - 1 条 void、1 条 pending、1 条 withdrawn（不计入已结算样本）
    def insert_j(fixture_id, league_id, league_name, method, conf, outcome, cf_dict,
                 status="active", snap_complete=1):
        snap = {
            "pack_meta": {
                "spec": "qxc.matchpack.v1",
                "custom_field_defs": {
                    "motivation_home": {"label": "主队战意分", "field_type": "number", "unit": "分"},
                    "pitch_tag": {"label": "场地气候", "field_type": "tag", "unit": ""},
                },
            },
            "fields": {"league_name": league_name},
            "custom_fields": cf_dict,
        }
        conn.execute(
            "INSERT INTO judgments (fixture_id, match_label, league_id, direction, confidence,"
            " method_name, data_snapshot, snapshot_complete, status, outcome)"
            " VALUES (?, 'A vs B', ?, 'home_win', ?, ?, ?, ?, ?, ?)",
            (fixture_id, league_id, conf, method, json.dumps(snap, ensure_ascii=False),
             snap_complete, status, outcome),
        )

    # 5 条带连续数值 motivation_home（>4 个不同取值，触发中位数分桶）+ 标签 pitch_tag
    insert_j("local:1", "local:1", "星辰甲", "report:prematch", "high", "hit",
             {"motivation_home": 9.0, "pitch_tag": "晴朗"})
    insert_j("local:2", "local:1", "星辰甲", "report:prematch", "高", "hit",
             {"motivation_home": 8.0, "pitch_tag": "晴朗"})
    insert_j("local:3", "local:1", "星辰甲", "report:prematch", "medium", "miss",
             {"motivation_home": 4.0, "pitch_tag": "雨战"})
    insert_j("local:4", "demo:39", "模拟英超", "model-x", "low", "miss",
             {"motivation_home": 3.0, "pitch_tag": "雨战"})
    insert_j("local:5", "demo:39", "模拟英超", "model-x", "中", "push",
             {"motivation_home": 6.0, "pitch_tag": "雨战"})
    insert_j("local:6", "demo:39", "模拟英超", "model-x", "高", "hit",
             {"motivation_home": 7.0, "pitch_tag": "晴朗"})
    # 干扰项：void / pending / withdrawn
    insert_j("local:7", "local:1", "星辰甲", "report:prematch", "高", "void", {})
    insert_j("local:8", "local:1", "星辰甲", "report:prematch", "高", "pending", {})
    insert_j("local:9", "local:1", "星辰甲", "report:prematch", "高", "hit", {}, status="withdrawn")
    conn.commit()
    conn.close()

    report = calibration_service.compute_backtest_report(refresh=True, trigger_source="scheduler")
    check("共结算 6 场（不含 void/pending/withdrawn）", report["total_settled"] == 6, str(report["total_settled"]))
    check("决胜 5 场（3 hit / 2 miss / 1 push），总体命中率 0.6",
          report["hits"] == 3 and report["misses"] == 2 and report["pushes"] == 1
          and report["overall_hit_rate"] == 0.6,
          str(report))
    check("pending_count=1 且 void_count=1",
          report["pending_count"] == 1 and report["void_count"] == 1, str(report))

    by_method = {x["key"]: x for x in report["by_method"]}
    check("按方法聚合命中率正确",
          by_method["report:prematch"]["hit_rate"] == round(2 / 3, 4)
          and by_method["model-x"]["settled"] == 3
          and by_method["model-x"]["hit_rate"] == 0.5,
          str(by_method))

    by_league = {x["key"]: x for x in report["by_league"]}
    check("按联赛聚合含中文联赛名",
          by_league["local:1"]["label"] == "星辰甲"
          and by_league["demo:39"]["label"] == "模拟英超",
          str(by_league))

    by_conf = {x["key"]: x for x in report["by_confidence"]}
    check("按把握度归一聚合（high/高合并）",
          by_conf["高"]["settled"] == 3 and by_conf["高"]["hits"] == 3 and by_conf["高"]["hit_rate"] == 1.0,
          str(by_conf))

    by_cf = report["by_custom_fields"]
    pitch_sunny = next((x for x in by_cf if x["field_key"] == "pitch_tag" and x["bucket"] == "晴朗"), None)
    mot_bins = [x for x in by_cf if x["field_key"] == "motivation_home"]
    check("custom_fields 标签分桶命中率正确",
          pitch_sunny is not None and pitch_sunny["hits"] == 3 and pitch_sunny["hit_rate"] == 1.0,
          str(by_cf))
    check("custom_fields 连续数值中位数分桶生效",
          len(mot_bins) == 2 and all(x["field_label"] == "主队战意分" for x in mot_bins),
          str(mot_bins))

    cached = calibration_service.compute_backtest_report(refresh=False)
    check("refresh=False 命中快照缓存", cached.get("snapshot_id") == report.get("snapshot_id"))

    # 校准卡与建议流转
    bundle0 = calibration_service.get_calibration_bundle()
    check("初始无激活校准卡与建议", bundle0["active"] is None and bundle0["suggestions"] == [])
    check("无激活卡时 get_active_summary 返回空串", calibration_service.get_active_summary() == "")

    sug1 = calibration_service.record_pending_suggestion(
        "雨战高估纠偏", "雨战条件下主队预期进球转换偏低，建议下调一档把握度。", stats={"sample": 3})
    sug2 = calibration_service.record_pending_suggestion(
        "忽略用建议", "一条待忽略的测试建议。")
    check("record_pending_suggestion 返回 pending", sug1["status"] == "pending")

    dismissed = calibration_service.dismiss_suggestion(sug2["id"])
    check("dismiss_suggestion 标为 dismissed", dismissed["status"] == "dismissed")

    applied = calibration_service.apply_suggestion(sug1["id"])
    check("apply_suggestion 激活建议", applied["status"] == "active" and applied["id"] == sug1["id"])

    bundle1 = calibration_service.get_calibration_bundle()
    check("get_calibration_bundle 返回唯一激活卡且 pending 已清空",
          bundle1["active"] is not None and bundle1["active"]["id"] == sug1["id"]
          and bundle1["suggestions"] == [],
          str(bundle1))

    summary = calibration_service.get_active_summary(max_chars=20)
    check("get_active_summary 按 max_chars 裁剪", len(summary) <= 60 and "雨战高估纠偏" in summary, summary)

    auto_card = calibration_service.save_active_calibration(auto_generate=True)
    check("save_active_calibration(auto_generate=True) 零 Token 生成并归档旧卡",
          auto_card["source"] == "auto" and auto_card["status"] == "active"
          and "60.0%" in auto_card["content_md"],
          str(auto_card))

    manual_card = calibration_service.save_active_calibration(
        title="人工校准规则", content_md="低战意客场慎用高置信度；多维缺口达 3 项以上保持低把握度。"
    )
    check("save_active_calibration 手工覆盖生效",
          manual_card["source"] == "manual" and manual_card["title"] == "人工校准规则")

    # 校验 pack_snapshot_summary 保留 custom_fields
    snap_out = report_prompts_service.pack_snapshot_summary(PACK_WITH_CUSTOM)
    check("pack_snapshot_summary 保留 custom_fields 与 defs",
          snap_out.get("custom_fields", {}).get("motivation_home") == 8.5
          and "motivation_home" in (snap_out.get("pack_meta") or {}).get("custom_field_defs", {}),
          str(snap_out))


# ---------------------------------------------------------------------------
# 用例 3：会话材料绑定 / 校准开关 / 双模上下文组装
# ---------------------------------------------------------------------------

def test_session_endpoints_and_dual_mode(client: TestClient) -> None:
    """验证 GET/PUT materials、PUT calibration、POST messages 快捷参数及直连/Agent 双模组装。"""
    print("== 3. 会话材料/校准接口与双模上下文注入 ==")
    sid = client.post("/api/sessions", json={"title": "双模测试"}).json()["data"]["id"]
    detail = client.get(f"/api/sessions/{sid}").json()["data"]
    check("新建会话默认 mode=agent", detail.get("mode") == "agent", str(detail))
    check("新建会话默认 use_calibration=False", detail.get("use_calibration") is False, str(detail))
    check("初始绑定材料列表为空", client.get(f"/api/sessions/{sid}/materials").json()["data"] == [])
    # 本用例前半段验证直连（direct）通道注入，显式切到 direct；后半段验证 DshEngineAdapter（agent）注入
    client.put(f"/api/sessions/{sid}/mode", json={"mode": "direct"})

    m1 = material_service.save_material(
        "tactics_note.md",
        "青松联主帅近期在雨战中偏向三中卫收缩反击，定位球占比显著提升。".encode("utf-8"),
        kind="file",
    )
    m2 = material_service.save_material(
        "injury_memo.txt",
        "蓝湾城主力右后卫预计缺席 2 周，替补边卫转身速度偏慢。".encode("utf-8"),
        kind="paste",
    )

    resp = client.put(f"/api/sessions/{sid}/materials", json={"material_ids": [m1["id"], m2["id"]]})
    check("PUT /materials 返回 200 及绑定清单",
          resp.status_code == 200 and [x["id"] for x in resp.json()["data"]] == [m1["id"], m2["id"]],
          resp.text[:240])
    check("材料项含 preview_excerpt",
          bool(resp.json()["data"][0].get("preview_excerpt")) and "三中卫" in resp.json()["data"][0]["preview_excerpt"])

    resp_bad = client.put(f"/api/sessions/{sid}/materials", json={"material_ids": [999999]})
    check("绑定不存在材料返回 404 SESSION_MATERIAL_NOT_FOUND",
          resp_bad.status_code == 404
          and (resp_bad.json().get("error") or {}).get("type") == "SESSION_MATERIAL_NOT_FOUND",
          resp_bad.text[:200])

    # 开关校准
    cal_resp = client.put(f"/api/sessions/{sid}/calibration", json={"use_calibration": True})
    check("PUT /calibration 开启返回 true",
          cal_resp.status_code == 200 and cal_resp.json()["data"]["use_calibration"] is True)
    check("GET /sessions/{id} 反映 use_calibration=True",
          client.get(f"/api/sessions/{sid}").json()["data"]["use_calibration"] is True)
    check("GET /sessions 列表反映 use_calibration=True",
          next(s for s in client.get("/api/sessions").json()["data"] if s["id"] == sid)["use_calibration"] is True)

    # 挂带 custom_fields 的包，验证 GET /packs summary 暴露 custom_fields
    pack_resp = client.post(f"/api/sessions/{sid}/packs", json={"fixture_id": "local:9001"})
    check("挂带 custom_fields 包 201", pack_resp.status_code == 201, pack_resp.text[:200])
    packs_data = client.get(f"/api/sessions/{sid}/packs").json()["data"]
    first_summary = packs_data["packs"][0]["summary"]
    check("GET /packs summary 含 custom_fields 与 custom_field_defs",
          first_summary.get("custom_fields", {}).get("motivation_home") == 8.5
          and "motivation_home" in first_summary.get("custom_field_defs", {}),
          json.dumps(first_summary, ensure_ascii=False)[:240])

    # 直连模式发消息（携带 material_ids 覆盖为 [m2] + use_calibration=True）
    CAPTURED_REQUESTS.clear()
    with client.stream(
        "POST",
        f"/api/sessions/{sid}/messages",
        json={
            "content": "按赛前模板分析本场",
            "template": "prematch",
            "material_ids": [m2["id"]],
            "use_calibration": True,
        },
        timeout=30,
    ) as r:
        check("直连 SSE 200", r.status_code == 200)
        events = drain_sse(r)
    check("直连生成完成无 error", any(e.get("type") == "done" for e in events) and not any(e.get("type") == "error" for e in events))

    req_on = next((rq for rq in CAPTURED_REQUESTS if rq.get("stream")), {})
    sys_on = "\n".join(str(m.get("content")) for m in (req_on.get("messages") or []) if m.get("role") == "system")
    check("直连上下文含 custom_fields 口径解释",
          "主队战意分" in sys_on and "0-10 人工评估战意分" in sys_on and "8.5" in sys_on,
          sys_on[:400])
    check("直连上下文含新绑定材料 m2 正文且不含被覆盖的 m1",
          "主力右后卫预计缺席" in sys_on and "三中卫收缩反击" not in sys_on)
    check("直连上下文含全局表达规则与校准卡",
          "研判倾向" in sys_on and "人工校准规则" in sys_on and "低战意客场慎用高置信度" in sys_on)
    check("直连上下文含运行取数策略预设",
          "当前环境与取数策略预设" in sys_on and "少反问" in sys_on, sys_on[:300])

    # 关闭校准开关后再次直连请求：校准卡不应注入
    CAPTURED_REQUESTS.clear()
    with client.stream(
        "POST",
        f"/api/sessions/{sid}/messages",
        json={"content": "再追问一句", "use_calibration": False},
        timeout=30,
    ) as r:
        drain_sse(r)
    req_off = next((rq for rq in CAPTURED_REQUESTS if rq.get("stream")), {})
    sys_off = "\n".join(str(m.get("content")) for m in (req_off.get("messages") or []) if m.get("role") == "system")
    check("关闭 use_calibration 后不再注入校准卡", "人工校准规则" not in sys_off)

    # 切回 use_calibration=True 并检验 Agent 模式（dsh_runner.DshEngineAdapter）同样注入四要素
    client.put(f"/api/sessions/{sid}/calibration", json={"use_calibration": True})
    dsh_sid = SessionService.dsh_session_id(sid)
    captured_agent_prompts: list[str] = []

    class FakeHolder:
        model = "stub-agent-model"

        def reserve(self):
            pass

        def release(self):
            pass

        def run(self, prompt: str, session_id: str, on_notice):
            captured_agent_prompts.append(prompt)

            class Res:
                final_response = "Agent 推演完成。"
                finish_reason = "stop"
                events = []
                notifications = []

            return Res()

    adapter = DshEngineAdapter()
    adapter._holder_for = lambda s_id, m=None: FakeHolder()  # type: ignore[method-assign]
    asyncio.run(adapter.run(dsh_sid, "请深度分析青松联这场"))
    check("DshEngineAdapter.run 收到统一组装的上下文（含策略预设与联网核实纪律）",
          len(captured_agent_prompts) == 1
          and "主队战意分" in captured_agent_prompts[0]
          and "主力右后卫预计缺席" in captured_agent_prompts[0]
          and "研判倾向" in captured_agent_prompts[0]
          and "人工校准规则" in captured_agent_prompts[0]
          and "当前环境与取数策略预设" in captured_agent_prompts[0]
          and "联网核实纪律" in captured_agent_prompts[0]
          and "请深度分析青松联这场" in captured_agent_prompts[0],
          (captured_agent_prompts[0][:300] if captured_agent_prompts else "empty"))

    # 非工作台会话（无 wb_sessions 匹配）原样透传 prompt
    captured_agent_prompts.clear()
    asyncio.run(adapter.run("smoke-nonexistent", "原始冒烟指令"))
    check("非工作台会话原样透传 prompt", captured_agent_prompts == ["原始冒烟指令"], str(captured_agent_prompts))

    # 业务层严格不 import dsh SDK
    check("业务层（context_assembler / chat_direct_service）未导入 deepseek_harness",
          SDK_CLEAN_BEFORE and "deepseek_harness" not in sys.modules)


# ---------------------------------------------------------------------------
# 用例 4：4 份升级报告模板质量与禁用词自检
# ---------------------------------------------------------------------------

def test_upgraded_report_templates() -> None:
    """验证 4 份内置报告模板结构化、缺项写暂无、研判倾向免责及零禁用俗称。"""
    print("== 4. 4 份内置报告模板校验 ==")
    intl_terms = [
        re.escape(bytes.fromhex(h).decode("ascii"))
        for h in (
            "78676d696e64",
            "77705f766e5f7374616e64616c6f6e65",
            "656e5f7465726d696e616c",
            "63686f746b656f6169",
            "34332e3137332e3234362e313933",
        )
    ]
    forbidden = re.compile("|".join(["盘口", "赔率", "稳胆", "庄家", "必中", "包赚", *intl_terms]), re.I)
    data = report_prompts_service.list_templates()
    by_key = {t["key"]: t for t in data["templates"]}
    for key in ("prematch", "intel", "postmatch", "plain"):
        tpl = by_key.get(key)
        check(f"{key} 模板存在且只读", tpl is not None and tpl["source"] == "builtin" and tpl["readonly"] is True)
        if not tpl:
            continue
        body = tpl["body"]
        check(f"{key} 含缺项写暂无口径", "暂无" in body)
        check(f"{key} 含研判倾向与免责声明", "研判倾向" in body and "不构成任何决策依据" in body)
        check(f"{key} 零涉彩禁用词与站点红线词", not forbidden.search(body), str(forbidden.findall(body)))


def main() -> int:
    """执行全部回归测试。"""
    dbm.init_db()
    mcp_client.call_tool = fake_mcp
    base_url, server = start_gateway()
    settings_service.save_llm_config(base_url=base_url, api_key=STUB_KEY)
    settings_service.set_workbench_settings({"default_model": "stub-model"})
    client = build_app()
    try:
        test_migration_0009()
        test_calibration_service()
        test_session_endpoints_and_dual_mode(client)
        test_upgraded_report_templates()
    finally:
        server.should_exit = True
        time.sleep(0.2)
    print(f"\n上下文与校准回归：通过 {passed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
