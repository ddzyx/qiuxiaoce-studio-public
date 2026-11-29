"""球小策 API 点数消耗日志与会话点数归因离线回归测试。

覆盖：
1. builtin-qxc-cloud 插件对响应头 X-Credits-Charged / X-Dedup-Hit / X-Credits-Refunded /
   meta.billing、免费接口、公开价目表及本地标准库缓存命中（0 点 + 省点）的精准捕获；
2. datasource_router._invoke 弹出 _billing（严格保持对外 4 键契约）并写入 wb_credit_logs，
   同时正确读取上下文回调中的 session_id / caller 与单活跃会话兜底；
3. credit_log_service 与后端 REST 接口：
   - GET /api/settings/credits/summary（today_only & days、by_session、by_tool）
   - GET /api/settings/credits/logs（session_id / caller / paid_only / 分页）
   - GET /api/sessions 与 GET /api/sessions/{id}（credits_used / cloud_calls / cache_hits）
   - GET /api/sessions/{id}/credits（单会话点数汇总与明细）
   - GET /api/system/metrics（today_credits_used / today_credits_saved / today_cloud_calls）
4. rules_loader.effective_patches_for_session 生成会话专属 MCP URL patch，不污染基础 patch。

运行方式（全离线 mock，不产生真实网络或扣费）：
    cd server && QXC_DATA_DIR=$(mktemp -d) .venv/bin/python tests/test_credit_logs.py
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import tempfile
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = ROOT / "server"
DATA_DIR = Path(os.environ.get("QXC_DATA_DIR") or tempfile.mkdtemp(prefix="qxc-credit-logs-"))
os.environ["QXC_DATA_DIR"] = str(DATA_DIR)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SERVER_DIR))

from _iso import isolate

isolate(DATA_DIR)

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录单条断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def _load_module(path: Path, name: str):
    """按文件路径动态载入模块。"""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeHeaders:
    """大小写不敏感的模拟 HTTP 响应头。"""

    def __init__(self, data: dict[str, str] | None = None) -> None:
        self._map = {k.lower(): v for k, v in (data or {}).items()}

    def get(self, name: str, default: str | None = None) -> str | None:
        return self._map.get(name.lower(), default)


class _FakeHttpResp:
    """模拟 urllib.request.urlopen 上下文返回值。"""

    def __init__(self, payload: dict, headers: dict[str, str] | None = None) -> None:
        self._body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.headers = _FakeHeaders(headers)

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def main() -> int:
    """执行全部离线断言。"""
    from fastapi.testclient import TestClient

    import app.main as main_mod
    import qxc_credit_log
    from app.db import init_db
    from app.engine import rules_loader
    from app.services import mcp_client, session_service

    init_db()
    client = TestClient(main_mod.app, base_url="http://127.0.0.1:8620")

    print("== 1. 云端插件捕获真实扣点、去重、退点、免费与缓存省点 ==")
    cloud_mod = _load_module(
        ROOT / "engine-assets" / "plugins" / "builtin-qxc-cloud" / "mcp" / "server.py",
        "qxc_cloud_credit_test",
    )
    cloud_mod._credentials = lambda: ("https://api.example.invalid/v1", "test_dummy_key")

    # 1a. 单场全景数据包：响应头 X-Credits-Charged=50 + 补查 league_name 不在主包时按调用累加
    pack_payload = {
        "success": True,
        "fixture_id": 8801,
        "meta": {"is_full_pack": True, "quality": "complete", "billing": {"charged": 50, "rule": "first_fetch"}},
        "pack": {
            "title": "阿森纳 vs 切尔西",
            "league_name": "英超",
            "home_team_id": 42,
            "away_team_id": 49,
        },
    }
    with mock.patch.object(
        cloud_mod.urllib.request,
        "urlopen",
        return_value=_FakeHttpResp(pack_payload, {"X-Credits-Charged": "50"}),
    ):
        res1 = cloud_mod.get_match_pack.fn("qxc:8801")
    b1 = res1.get("_billing") or {}
    check("首次拉取 match_pack 实扣 50 点且 exact=True",
          b1.get("credits_charged") == 50 and b1.get("exact") is True and b1.get("billing_rule") == "first_fetch",
          str(b1))

    # 1b. 紧接着再调同一场：命中本地标准库缓存，实扣 0 点，省 50 点
    res2 = cloud_mod.get_match_pack.fn("qxc:8801")
    b2 = res2.get("_billing") or {}
    check("命中本地缓存 0 点并记录省 50 点",
          b2.get("credits_charged") == 0 and b2.get("credits_saved") == 50 and b2.get("cache_hit") is True,
          str(b2))

    # 1c. force_refresh=True + 服务端去重头 X-Dedup-Hit=1 & X-Credits-Charged=0
    with mock.patch.object(
        cloud_mod.urllib.request,
        "urlopen",
        return_value=_FakeHttpResp(pack_payload, {"X-Credits-Charged": "0", "X-Dedup-Hit": "1"}),
    ):
        res3 = cloud_mod.get_match_pack.fn("qxc:8801", force_refresh=True)
    b3 = res3.get("_billing") or {}
    check("服务端去重命中计 0 点且标记 dedup_hit",
          b3.get("credits_charged") == 0 and b3.get("dedup_hit") is True and b3.get("billing_rule") == "server_dedup",
          str(b3))

    # 1d. 免费公共赛程接口 public/today-fixtures 计 0 点
    pub_payload = {"success": True, "total": 1, "data": [{"fixture_id": 9001, "date": "2026-11-28", "status": "NS"}]}
    with mock.patch.object(
        cloud_mod.urllib.request,
        "urlopen",
        return_value=_FakeHttpResp(pub_payload),
    ):
        res4 = cloud_mod.list_fixtures.fn(date="2026-11-28", limit=20)
    b4 = res4.get("_billing") or {}
    check("免费公共赛程接口计 0 点且 rule=free_endpoint",
          b4.get("credits_charged") == 0 and b4.get("billing_rule") == "free_endpoint",
          str(b4))

    # 1e. 退点 HTTP 404 + X-Credits-Refunded
    err_exc = urllib.error.HTTPError(
        "https://api.example.invalid/v1/fixtures/999",
        404,
        "Not Found",
        _FakeHeaders({"X-Credits-Refunded": "2"}),
        io.BytesIO(b"{}"),
    )
    with mock.patch.object(cloud_mod.urllib.request, "urlopen", side_effect=err_exc):
        res5 = cloud_mod.get_fixture.fn("qxc:999")
    b5 = res5.get("_billing") or {}
    check("退点失败计 0 点且标记 refunded",
          b5.get("credits_charged") == 0 and b5.get("refunded") is True and res5.get("error"),
          str(b5))

    print("== 2. datasource_router 弹出 _billing 保持 4 键契约并写入 wb_credit_logs ==")
    dsr = _load_module(ROOT / "mcp-football" / "datasource_router.py", "qxc_dsr_credit_test")
    s1 = session_service.SessionService.create("阿森纳 vs 切尔西 赛前研判", None, mode="agent")
    s2 = session_service.SessionService.create("皇马伤停排查", None, mode="direct")

    class _FakeCloudProc:
        plugin_id = "builtin-qxc-cloud"
        state = "ok"
        last_error = ""
        prefix = "qxc"
        capabilities = {"source_name": "qxc_cloud", "metered": True, "free_tools": ["get_standings"]}

        def __init__(self, responses):
            self._responses = list(responses)

        def alive(self):
            return True

        def call_tool(self, name, args):
            return self._responses.pop(0)

    fake_proc = _FakeCloudProc([
        {
            "data": {"title": "阿森纳 vs 切尔西", "fixture_id": "qxc:8801"},
            "source": "qxc_cloud",
            "coverage": {"status": "full", "reason": ""},
            "ai_note": "ok",
            "_billing": {
                "endpoint": "match-pack/8801",
                "credits_charged": 50,
                "credits_saved": 0,
                "cache_hit": False,
                "dedup_hit": False,
                "refunded": False,
                "exact": True,
                "billing_rule": "first_fetch",
                "http_calls": 1,
            },
        },
        {
            "data": {"title": "阿森纳 vs 切尔西", "fixture_id": "qxc:8801"},
            "source": "qxc_cloud",
            "coverage": {"status": "full", "reason": ""},
            "ai_note": "命中本地标准库缓存",
            "_cache": {"hit": True},
            "_billing": {
                "endpoint": "match_pack",
                "credits_charged": 0,
                "credits_saved": 50,
                "cache_hit": True,
                "dedup_hit": False,
                "refunded": False,
                "exact": True,
                "billing_rule": "cache_hit",
                "http_calls": 0,
            },
        },
        {
            "data": {"injuries": [{"player_name": "某某"}], "count": 1},
            "source": "qxc_cloud",
            "coverage": {"status": "full", "reason": ""},
            "ai_note": "ok",
            "_billing": {
                "endpoint": "teams/10/injuries",
                "credits_charged": 5,
                "credits_saved": 0,
                "cache_hit": False,
                "dedup_hit": False,
                "refunded": False,
                "exact": True,
                "billing_rule": "standard_price",
                "http_calls": 1,
            },
        },
    ])

    ctx_box = {"session_id": s1.id, "caller": "session_agent"}
    dsr.set_context_provider(lambda: dict(ctx_box))
    dsr._SET._write_health = lambda: None

    env1 = dsr._invoke(fake_proc, "get_match_pack", {"fixture_id": "qxc:8801"})
    check("router 返回严格只含 4 个标准键（已弹出 _billing/_cache）",
          set(env1.keys()) == {"data", "source", "coverage", "ai_note"},
          str(sorted(env1.keys())))
    env2 = dsr._invoke(fake_proc, "get_match_pack", {"fixture_id": "qxc:8801"})
    check("缓存命中返回也不含 _billing", "_billing" not in env2 and "_cache" not in env2, str(sorted(env2.keys())))

    ctx_box.update({"session_id": s2.id, "caller": "session_direct"})
    dsr._invoke(fake_proc, "get_team_injuries", {"team_id": "qxc:10"})

    # 验证单活跃会话兜底归因
    dsr.set_context_provider(lambda: {})
    dsr.set_active_agent_session(s1.id, True)
    sid_fb, caller_fb = dsr._current_call_context()
    check("无请求头且恰有 1 个活跃会话时正确兜底归因",
          sid_fb == s1.id and caller_fb == "session_agent",
          f"{sid_fb}/{caller_fb}")
    dsr.set_active_agent_session(s1.id, False)

    # 非会话调用源：prefetch
    qxc_credit_log.record_call(
        session_id=None,
        caller="prefetch",
        tool_name="get_match_pack",
        endpoint="match-pack/9900",
        target_id="qxc:9900",
        target_label="拜仁 vs 多特",
        credits_charged=25,
        billing_rule="repeat_half",
        http_calls=1,
    )

    print("== 3. 聚合接口、会话明细与系统指标验证 ==")
    r_sum = client.get("/api/settings/credits/summary", params={"days": 1, "today_only": "true"})
    check("GET /api/settings/credits/summary 返回 200", r_sum.status_code == 200, r_sum.text)
    d_sum = r_sum.json()["data"]
    today_box = d_sum["today"]
    check("今日汇总扣点=80、省点=50、调用=4、涉及会话=2",
          today_box["credits_charged"] == 80
          and today_box["credits_saved"] == 50
          and today_box["total_calls"] == 4
          and today_box["session_count"] == 2,
          str(today_box))
    check("按会话排行包含 s1(50点)、prefetch(25点)、s2(5点)",
          len(d_sum["by_session"]) == 3
          and d_sum["by_session"][0]["credits_charged"] == 50
          and d_sum["by_session"][0]["session_title"] == "阿森纳 vs 切尔西 赛前研判",
          str(d_sum["by_session"]))

    r_logs = client.get("/api/settings/credits/logs", params={"days": 1, "today_only": "true", "paid_only": "true"})
    check("paid_only=true 只返回扣点大于 0 的 3 条记录",
          r_logs.status_code == 200
          and r_logs.json()["data"]["total"] == 3
          and all(x["credits_charged"] > 0 for x in r_logs.json()["data"]["list"]),
          r_logs.text[:200])

    r_logs_s1 = client.get("/api/settings/credits/logs", params={"days": 1, "session_id": s1.id})
    check("按 session_id 筛选返回 s1 的 2 条记录",
          r_logs_s1.status_code == 200 and r_logs_s1.json()["data"]["total"] == 2,
          r_logs_s1.text[:200])

    r_sess_list = client.get("/api/sessions")
    sess_map = {x["id"]: x for x in r_sess_list.json()["data"]}
    check("GET /api/sessions 返回每个会话的 credits_used 与 cloud_calls",
          sess_map[s1.id]["credits_used"] == 50
          and sess_map[s1.id]["cloud_calls"] == 2
          and sess_map[s1.id]["cache_hits"] == 1
          and sess_map[s2.id]["credits_used"] == 5,
          str(sess_map))

    r_sess_c = client.get(f"/api/sessions/{s1.id}/credits")
    check("GET /api/sessions/{id}/credits 返回汇总与明细",
          r_sess_c.status_code == 200
          and r_sess_c.json()["data"]["credits_charged"] == 50
          and len(r_sess_c.json()["data"]["records"]) == 2,
          r_sess_c.text[:200])

    r_sess_404 = client.get("/api/sessions/999999/credits")
    check("不存在的会话返回 404 NOT_FOUND", r_sess_404.status_code == 404, r_sess_404.text[:120])

    r_metrics = client.get("/api/system/metrics")
    m_data = r_metrics.json()["data"]
    check("GET /api/system/metrics 含今日点数消耗与省点指标",
          m_data.get("today_credits_used") == 80
          and m_data.get("today_credits_saved") == 50
          and m_data.get("today_cloud_calls") == 4,
          str(m_data))

    print("== 4. mcp_client 上下文头与会话专属 MCP patch ==")
    with mcp_client.call_context(session_id=s1.id, caller="session_direct"):
        hdrs = mcp_client.current_context_headers()
    check("call_context 正确生成请求头并在退出后清理",
          hdrs == {"X-QXC-Session-Id": str(s1.id), "X-QXC-Caller": "session_direct"}
          and mcp_client.current_context_headers() == {},
          str(hdrs))

    sess_patches = rules_loader.effective_patches_for_session(s1.id)
    patch_txt = Path(sess_patches[0]).read_text(encoding="utf-8")
    check("effective_patches_for_session 注入 qxc_session_id 且不污染基础 patch",
          f"http://127.0.0.1:8601/mcp?qxc_session_id={s1.id}&qxc_caller=session_agent" in patch_txt
          and "qxc_session_id" not in (ROOT / "engine-assets" / "patches" / "qiuxiaoce.patch.yml").read_text(encoding="utf-8"),
          sess_patches[0])

    print(f"\n点数消耗日志回归：通过 {passed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
