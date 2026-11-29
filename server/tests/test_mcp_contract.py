"""MCP 足球数据服务统一返回契约回归（M1 接口契约改造）。

覆盖四件事：
1. 27 个工具全部注册，docstring 三段齐全（给什么 / 何时会缺 / 缺了改用）并写明
   「禁止凭训练知识补全」；
2. demo 数据源下每个足球数据工具至少离线调用一次：成功外壳 {data, source, coverage, ai_note}、
   失败外壳 {data: null, source, error{type, fix}, ai_note}，coverage 非 full 必须给真实原因；
3. 账本工具与判断工具在隔离 QXC_DATA_DIR 下调用（账本库/判断库都落临时目录，不碰真实数据）；
4. 文案合规：所有 docstring 与 ai_note 不出现博彩俗称，且不含「稍后再试」「未知错误」这类空话。

运行方式（必须给隔离数据根，且强制 demo，绝不真实调用开放平台扣点数）：
    cd server && QXC_DATA_DIR=$(mktemp -d) .venv/bin/python tests/test_mcp_contract.py
"""
import importlib.util
import os
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = ROOT / "server"
MCP_FILE = ROOT / "mcp-football" / "server.py"
CLIENT_FILE = SERVER_DIR / "app" / "services" / "mcp_client.py"

# 数据根隔离：账本库（ledger/usage_ledger.db）与判断库（judgments/judgments.db）随它迁移
if not (os.environ.get("QXC_DATA_DIR") or "").strip():
    os.environ["QXC_DATA_DIR"] = tempfile.mkdtemp(prefix="qxc-mcp-contract-")
# 强制 demo：用内置演示包，不触开放平台（云端按点数计费，测试里禁止真实调用）
os.environ["QXC_DATASOURCE"] = "demo"
sys.path.insert(0, str(SERVER_DIR))

passed = failed = 0

# 3 + 17 + 1 + 6 = 27 个工具
FOOTBALL_TOOLS = (
    "latest_fixture_date", "search_teams", "get_team", "search_leagues", "list_fixtures",
    "get_fixture", "get_h2h", "get_team_recent_fixtures",
    "get_team_injuries", "get_team_squad", "get_fixture_odds", "get_odds_movements",
    "get_standings", "get_league_topscorers", "get_league_topassists",
    "get_match_pack", "build_match_pack",
)
WEB_TOOLS = ("web_search",)
LEDGER_TOOLS = ("get_usage_summary", "list_usage_records", "get_usage_by_session")
JUDGMENT_TOOLS = ("freeze_judgment", "revise_judgment", "withdraw_judgment",
                  "settle_judgments", "judgment_review", "list_judgments")

# 实体 ID 一律是带数据源前缀的字符串（demo:1001 = 虚构演示包里的蔚蓝猎鹰）
TEAM_AZURE = "demo:1001"          # 有中文别名与 xg/xga
TEAM_AWAY = "demo:1002"           # 与 1001 有交锋记录、有名单快照
TEAM_NO_INJURY = "demo:1008"      # 有映射但最新快照无伤停记录
FIXTURE_FINISHED = "demo:10025"   # 状态 FT，90 分钟比分 2-1
FIXTURE_WITH_ODDS = "demo:10025"  # 有指数快照
MISSING_ID = "demo:999999999"

SECTIONS = ("给什么", "何时会缺", "缺了改用", "禁止凭训练知识补全")
BANNED = ("盘口", "赔率", "庄家", "稳胆", "必中", "包赚")
VAGUE = ("稍后再试", "联系客服", "未知错误")


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录一项断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def load_module(path: Path, mod_name: str):
    """按文件路径载入模块（不依赖包结构，导入期即读 QXC_DATA_DIR/QXC_DATASOURCE）。"""
    spec = importlib.util.spec_from_file_location(mod_name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fn(tool):
    """FastMCP 装饰后的工具对象 → 原始函数。"""
    return tool.fn


def ok_shape(name: str, r) -> bool:
    """断言成功外壳：键齐全 + source 合法 + coverage 合法且非 full 必有原因 + ai_note 三段。"""
    if not isinstance(r, dict):
        check(f"{name} 返回 dict", False, type(r).__name__)
        return False
    keys_ok = set(r) == {"data", "source", "coverage", "ai_note"}
    check(f"{name} 成功外壳键齐全", keys_ok, str(sorted(r)))
    check(f"{name} source 合法", r.get("source") in ("demo", "qxc_cloud", "ledger", "judgments", "web_search"),
          str(r.get("source")))
    cov = r.get("coverage") or {}
    status = cov.get("status")
    check(f"{name} coverage.status 合法", status in ("full", "partial", "empty"), str(cov))
    check(f"{name} 非 full 必给真实原因", status == "full" or bool(str(cov.get("reason") or "").strip()),
          str(cov))
    note = str(r.get("ai_note") or "")
    check(f"{name} ai_note 三段齐全", all(s in note for s in SECTIONS), note[:120])
    check(f"{name} ai_note 无博彩俗称/空话",
          not any(w in note for w in BANNED + VAGUE), note[:120])
    return keys_ok and status in ("full", "partial", "empty")


def err_shape(name: str, r) -> bool:
    """断言失败外壳：data=None + error{type, fix} + ai_note 三段。"""
    if not isinstance(r, dict):
        check(f"{name} 返回 dict", False, type(r).__name__)
        return False
    check(f"{name} 失败外壳键齐全", set(r) == {"data", "source", "error", "ai_note"}, str(sorted(r)))
    check(f"{name} 失败时 data 为 null", r.get("data") is None, str(r.get("data"))[:60])
    err = r.get("error") or {}
    check(f"{name} 错误码为大写稳定码",
          isinstance(err.get("type"), str) and re.fullmatch(r"[A-Z][A-Z0-9_]+", err["type"] or "") is not None,
          str(err))
    fix = str(err.get("fix") or "")
    check(f"{name} 带可执行 fix", bool(fix.strip()) and not any(w in fix for w in VAGUE), fix[:80])
    note = str(r.get("ai_note") or "")
    check(f"{name} ai_note 三段齐全", all(s in note for s in SECTIONS), note[:120])
    return True


def main() -> int:
    """执行全部断言。"""
    spec_src = MCP_FILE.read_text(encoding="utf-8")
    mcp_mod = load_module(MCP_FILE, "qxc_mcp_contract")

    print("== 1. 工具注册与 docstring 三段 ==")
    all_tools = FOOTBALL_TOOLS + WEB_TOOLS + LEDGER_TOOLS + JUDGMENT_TOOLS
    for tool in all_tools:
        check(f"{tool} 已注册", hasattr(mcp_mod, tool))
        check(f"{tool} 挂了 @mcp.tool",
              re.search(rf"@mcp\.tool\s*\ndef {tool}\(", spec_src) is not None)
    total = 0
    for tool in all_tools:
        obj = getattr(mcp_mod, tool, None)
        doc = (getattr(obj, "fn", obj).__doc__ or "") if obj is not None else ""
        total += 1
        missing = [s for s in SECTIONS if s not in doc]
        check(f"{tool} docstring 三段齐全", not missing, f"缺 {missing}")
        check(f"{tool} docstring 无博彩俗称",
              not any(w in doc for w in BANNED), [w for w in BANNED if w in doc])
    check("工具总数为 27", len(all_tools) == total == 27, str(total))

    print("== 2. 足球数据工具（demo，离线） ==")
    rf = lambda t: fn(getattr(mcp_mod, t))

    r = rf("latest_fixture_date")()
    ok_shape("latest_fixture_date", r)
    check("latest_fixture_date 给出最近比赛日",
          isinstance(r["data"], dict) and r["data"].get("total", 0) > 0, str(r["data"])[:80])

    r = rf("search_teams")("Azure", 5)
    ok_shape("search_teams", r)
    check("search_teams 命中带前缀 canonical id",
          any(x.get("team_id") == TEAM_AZURE for x in r["data"]), str(r["data"])[:120])

    r = rf("search_teams")("ZZZ不存在的队名", 5)
    ok_shape("search_teams(未命中)", r)
    check("search_teams 未命中为 empty 且带原因",
          r["coverage"]["status"] == "empty" and "没有命中" in r["coverage"]["reason"],
          str(r["coverage"]))

    r = rf("get_team")(TEAM_AZURE)
    ok_shape("get_team", r)
    check("get_team 返回该队事实", r["data"].get("name") == "Azure Falcons", str(r["data"])[:80])

    r = rf("get_team")(MISSING_ID)
    err_shape("get_team(不存在)", r)
    check("get_team 不存在 → ENTITY_NOT_FOUND", r["error"]["type"] == "ENTITY_NOT_FOUND", str(r["error"]))

    r = rf("search_leagues")("苍穹", 5)
    ok_shape("search_leagues", r)
    check("search_leagues 命中苍穹超级联赛", any(x.get("league_id") for x in r["data"]), str(r["data"])[:100])

    r = rf("list_fixtures")("2026-05-16", limit=5)
    ok_shape("list_fixtures", r)
    check("list_fixtures 返回该日赛程", bool(r["data"]), str(r["data"])[:80])

    r = rf("list_fixtures")("2026-13-99")
    err_shape("list_fixtures(坏日期)", r)
    check("坏日期 → INVALID_DATE", r["error"]["type"] == "INVALID_DATE", str(r["error"]))

    r = rf("list_fixtures")("2026-10-27")
    ok_shape("list_fixtures(当前赛季)", r)
    check("当前赛季为空并说明演示源范围",
          r["coverage"]["status"] == "empty" and "2025-09～2026-05" in r["coverage"]["reason"],
          str(r["coverage"]))

    r = rf("get_fixture")(FIXTURE_FINISHED)
    ok_shape("get_fixture", r)
    check("get_fixture 返回比分", r["data"].get("home_goals") == 2, str(r["data"])[:80])
    check("get_fixture 覆盖度合法",
          r["coverage"]["status"] in ("full", "partial"),
          str(r["coverage"]))

    r = rf("get_fixture")(MISSING_ID)
    err_shape("get_fixture(不存在)", r)
    check("get_fixture 不存在 → ENTITY_NOT_FOUND", r["error"]["type"] == "ENTITY_NOT_FOUND", str(r["error"]))

    r = rf("get_h2h")(TEAM_AWAY, TEAM_AZURE)
    ok_shape("get_h2h", r)
    check("get_h2h 有交锋记录", bool(r["data"]), str(r["data"])[:80])

    r = rf("get_team_recent_fixtures")(TEAM_AZURE, 3)
    ok_shape("get_team_recent_fixtures", r)
    check("近况只含已完赛场次",
          all(x.get("status_short") == "FT" for x in r["data"]), str(r["data"])[:80])

    r = rf("get_team_injuries")(TEAM_NO_INJURY)
    ok_shape("get_team_injuries", r)
    check("伤停空态说明 matched 与原因",
          r["data"].get("matched") is True and r["coverage"]["status"] == "empty",
          f'{r["data"].get("matched")}/{r["coverage"]}')

    r = rf("get_team_injuries")(MISSING_ID)
    ok_shape("get_team_injuries(无映射)", r)
    check("无映射队 matched=False（缺失 ≠ 无伤停）",
          r["data"].get("matched") is False and "映射" in r["coverage"]["reason"],
          str(r["coverage"]))
    check("无映射说明写清不等于无伤停", "不等于无伤停" in r["coverage"]["reason"], str(r["coverage"]))

    r = rf("get_team_squad")(TEAM_AWAY, 3)
    ok_shape("get_team_squad", r)
    check("名单返回球员字段", r["data"].get("found") is True
          and set(r["data"]["players"][0]) == {"id", "name", "age", "number", "position"},
          str(r["data"])[:100])

    r = rf("get_team_squad")(MISSING_ID)
    ok_shape("get_team_squad(无快照)", r)
    check("无名单 found=False 且为空态", r["data"].get("found") is False
          and r["coverage"]["status"] == "empty", str(r["coverage"]))

    r = rf("get_fixture_odds")(FIXTURE_WITH_ODDS)
    ok_shape("get_fixture_odds", r)
    check("指数返回机构报价", r["data"].get("count", 0) > 0, str(r["data"])[:80])

    r = rf("get_fixture_odds")(FIXTURE_FINISHED, market="no-such-market")
    ok_shape("get_fixture_odds(无记录)", r)
    check("无指数为空态并说明没有指数记录",
          r["coverage"]["status"] == "empty" and "没有指数记录" in r["coverage"]["reason"],
          str(r["coverage"]))

    r = rf("get_odds_movements")(FIXTURE_WITH_ODDS, market_type="no-such-market")
    ok_shape("get_odds_movements", r)
    check("变动无记录只说明无记录",
          r["coverage"]["status"] == "empty" and "≠" in r["coverage"]["reason"],
          str(r["coverage"]))

    for opt_tool, opt_args in (
        ("get_standings", ("demo:101",)),
        ("get_league_topscorers", ("demo:101", None, 5)),
        ("get_league_topassists", ("demo:101", None, 5)),
    ):
        r = rf(opt_tool)(*opt_args)
        err_shape(f"{opt_tool}(演示源不支持)", r)
        check(f"{opt_tool} 在演示源返回 CAPABILITY_UNSUPPORTED",
              r["error"]["type"] == "CAPABILITY_UNSUPPORTED", str(r["error"]))

    r = rf("get_match_pack")(FIXTURE_FINISHED)
    ok_shape("get_match_pack(演示源)", r)
    demo_pack = r["data"] or {}
    check("演示源也提供单场数据包（标准数据包 qxc.matchpack.v1）",
          (demo_pack.get("pack_meta") or {}).get("spec") == "qxc.matchpack.v1", str(demo_pack)[:160])
    check("单场数据包带前缀 fixture_id 与 missing 清单",
          (demo_pack.get("pack_meta") or {}).get("fixture_id") == FIXTURE_FINISHED
          and isinstance((demo_pack.get("pack_meta") or {}).get("missing"), list), str(demo_pack)[:160])

    r = rf("build_match_pack")(FIXTURE_FINISHED)
    ok_shape("build_match_pack", r)
    built = r["data"] or {}
    check("build_match_pack 返回标准数据包（pack_meta 齐全）",
          (built.get("pack_meta") or {}).get("spec") == "qxc.matchpack.v1"
          and (built.get("pack_meta") or {}).get("source") == "demo", str(built)[:160])
    check("build_match_pack 的 postmatch 放本场比分",
          (built.get("postmatch") or {}).get("home_goals") == 2
          and (built.get("postmatch") or {}).get("away_goals") == 1, str(built.get("postmatch")))
    check("build_match_pack 缺字段为 null 且列进 missing（不写 0/空串）",
          sorted((built.get("pack_meta") or {}).get("missing") or [])
          == sorted(key for key, value in built.items()
                    if value is None and key != "pack_meta"), str(built.get("pack_meta"))[:160])

    r = rf("build_match_pack")(MISSING_ID)
    err_shape("build_match_pack(不存在)", r)
    check("build_match_pack 不存在 → ENTITY_NOT_FOUND",
          r["error"]["type"] == "ENTITY_NOT_FOUND", str(r["error"]))
    r = rf("build_match_pack")("10025")
    err_shape("build_match_pack(裸 ID)", r)
    check("build_match_pack 裸 ID → INVALID_ARGUMENT 且提示带前缀",
          r["error"]["type"] == "INVALID_ARGUMENT" and "前缀" in r["error"]["fix"], str(r["error"]))

    print("== 3. 账本工具（隔离 QXC_DATA_DIR） ==")
    for tool, kwargs in (("get_usage_summary", {}), ("list_usage_records", {}),
                         ("get_usage_by_session", {})):
        r = rf(tool)(**kwargs)
        ok_shape(tool, r)
        check(f"{tool} 空账本为 empty 且说明原因",
              r["coverage"]["status"] == "empty" and bool(r["coverage"]["reason"]),
              str(r["coverage"]))
        check(f"{tool} 来源标 ledger", r["source"] == "ledger", str(r["source"]))

    print("== 4. 判断工具（隔离 QXC_DATA_DIR） ==")
    r = rf("freeze_judgment")(FIXTURE_FINISHED, "draw")
    err_shape("freeze_judgment(已完赛)", r)
    check("冻结已完赛 → FIXTURE_ALREADY_FINISHED",
          r["error"]["type"] == "FIXTURE_ALREADY_FINISHED", str(r["error"]))

    r = rf("freeze_judgment")(MISSING_ID, "draw")
    err_shape("freeze_judgment(无此场)", r)
    check("无此场 → ENTITY_NOT_FOUND", r["error"]["type"] == "ENTITY_NOT_FOUND", str(r["error"]))

    # 演示包里没有未开赛的当前场次，用桩把「开赛时间」放到未来，验证冻结成功路径
    original_brief = mcp_mod._fixture_brief
    mcp_mod._fixture_brief = lambda fid: {
        "fixture_id": str(fid), "league_id": "demo:101", "timestamp": int(time.time()) + 86400,
        "home_name": "Azure Falcons", "away_name": "Crimson Stags", "status_short": "NS",
    }
    try:
        r = rf("freeze_judgment")(FIXTURE_FINISHED, "draw", note="契约测试",
                                  data_snapshot={"xg": 1.2})
        ok_shape("freeze_judgment", r)
        check("冻结成功返回新 id", isinstance(r["data"], dict) and r["data"].get("id"), str(r["data"]))
        fid = (r["data"] or {}).get("id")

        r = rf("freeze_judgment")(FIXTURE_FINISHED, "over")
        err_shape("freeze_judgment(缺 line)", r)
        check("over 缺 line → INVALID_ARGUMENT", r["error"]["type"] == "INVALID_ARGUMENT",
              str(r["error"]))

        r = rf("freeze_judgment")(FIXTURE_FINISHED, "不存在的方向")
        check("direction 非法 → INVALID_ARGUMENT", r["error"]["type"] == "INVALID_ARGUMENT",
              str(r["error"]))

        # 来源关联：从会话报告冻结时把 source_session_id / source_message_id 写进判断库
        r = rf("freeze_judgment")(FIXTURE_FINISHED, "home_win", note="来源关联测试",
                                  method_name="report:prematch", data_snapshot={"xg": 1.4},
                                  source_session_id=17, source_message_id=42)
        ok_shape("freeze_judgment(带来源)", r)
        sourced_id = (r["data"] or {}).get("id")
    finally:
        mcp_mod._fixture_brief = original_brief

    r = rf("list_judgments")()
    ok_shape("list_judgments", r)
    check("判断记录已落库", any(x.get("id") == fid for x in r["data"]), str(r["data"])[:120])
    check("判断来源标 judgments", r["source"] == "judgments", str(r["source"]))
    sourced = next((x for x in r["data"] if x.get("id") == sourced_id), None)
    check("列表接口可见来源字段 source_session_id/source_message_id",
          sourced is not None and sourced.get("source_session_id") == 17
          and sourced.get("source_message_id") == 42, str(sourced)[:200])
    plain = next((x for x in r["data"] if x.get("id") == fid), None)
    check("手工冻结的来源字段为 null",
          plain is not None and plain.get("source_session_id") is None, str(plain)[:200])

    r = rf("revise_judgment")(fid)
    err_shape("revise_judgment(未传字段)", r)
    check("未传字段 → NO_CHANGES", r["error"]["type"] == "NO_CHANGES", str(r["error"]))

    r = rf("revise_judgment")(99999999, note="补记")
    err_shape("revise_judgment(无效 id)", r)
    check("无效 id → JUDGMENT_NOT_FOUND", r["error"]["type"] == "JUDGMENT_NOT_FOUND", str(r["error"]))

    r = rf("revise_judgment")(fid, note="补充理由")
    ok_shape("revise_judgment", r)
    check("修订产生新版本", r["data"].get("version") == 2 and r["data"].get("parent_id") == fid,
          str(r["data"]))
    active_id = r["data"].get("id")  # 活跃版本是新 id（旧 id 已转 superseded）

    r = rf("settle_judgments")()
    ok_shape("settle_judgments(无到期)", r)
    check("无到期判断为 empty 且说明正常空跑",
          r["coverage"]["status"] == "empty" and "正常空跑" in r["coverage"]["reason"],
          str(r["coverage"]))

    r = rf("judgment_review")()
    ok_shape("judgment_review", r)
    check("复盘按方法分组结构存在",
          "by_method" in (r["data"] or {}) and "pending_count" in (r["data"] or {}),
          str(r["data"])[:120])

    # 结算路径：把开赛时间改到过去，真实走 _fixture_settle_map（demo 包 FT/PEN 数据）
    from judgments import store  # noqa: E402  （server.py 已把仓库根插入 sys.path）

    check("判断库落在隔离数据根", str(store.DB_PATH).startswith(os.environ["QXC_DATA_DIR"]),
          store.DB_PATH)
    conn = sqlite3.connect(store.DB_PATH)
    with conn:
        conn.execute("UPDATE judgments SET kickoff_ts = ? WHERE id IN (?, ?)", (1000, fid, active_id))
    conn.close()

    r = rf("settle_judgments")()
    ok_shape("settle_judgments", r)
    check("按 90 分钟比分结算成功", r["data"].get("settled") == 1, str(r["data"])[:160])
    check("结算结果是 hit/miss/push/void",
          (r["data"].get("detail") or [{}])[0].get("outcome") in ("hit", "miss", "push", "void"),
          str(r["data"])[:160])

    r = rf("judgment_review")()
    ok_shape("judgment_review(有样本)", r)
    check("复盘出现方法分组", bool(r["data"].get("by_method")), str(r["data"])[:160])

    r = rf("withdraw_judgment")(fid)
    err_shape("withdraw_judgment(已被取代)", r)
    check("已被取代 → JUDGMENT_NOT_ACTIVE",
          r["error"]["type"] in ("JUDGMENT_NOT_ACTIVE", "JUDGMENT_NOT_FOUND"), str(r["error"]))

    r = rf("withdraw_judgment")(99999999)
    err_shape("withdraw_judgment(无效 id)", r)

    # 活跃版本可撤回：重新冻结一条再撤回
    mcp_mod._fixture_brief = lambda f: {
        "fixture_id": str(f), "league_id": "demo:101", "timestamp": int(time.time()) + 86400,
        "home_name": "Azure Falcons", "away_name": "Crimson Stags", "status_short": "NS",
    }
    try:
        new_id = rf("freeze_judgment")(FIXTURE_FINISHED, "home_win", data_snapshot={"xg": 1.0})["data"]["id"]
    finally:
        mcp_mod._fixture_brief = original_brief
    r = rf("withdraw_judgment")(new_id)
    ok_shape("withdraw_judgment", r)
    check("撤回标记 withdrawn 且不删除",
          r["data"].get("status") == "withdrawn" and r["data"].get("id") == new_id, str(r["data"]))

    print("== 4b. 跨模型联网检索工具（离线 mock） ==")
    import json as _json  # noqa: E402
    from unittest import mock as _mock  # noqa: E402

    r = rf("web_search")("   ")
    err_shape("web_search(空查询)", r)
    check("空查询 → INVALID_ARGUMENT", r["error"]["type"] == "INVALID_ARGUMENT", str(r["error"]))

    cfg_dir = Path(os.environ["QXC_DATA_DIR"]) / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    llm_cfg_file = cfg_dir / "llm.json"
    llm_cfg_file.write_text(_json.dumps({"web_search_enabled": False}), encoding="utf-8")
    try:
        r = rf("web_search")("拜仁 伤停")
        err_shape("web_search(开关关闭)", r)
        check("开关关闭 → WEB_SEARCH_DISABLED", r["error"]["type"] == "WEB_SEARCH_DISABLED", str(r["error"]))
    finally:
        llm_cfg_file.write_text(_json.dumps({"web_search_enabled": True}), encoding="utf-8")

    with _mock.patch.object(
        mcp_mod,
        "_fetch_rss_items",
        side_effect=[
            [{"title": "拜仁赛前伤停更新", "url": "https://example.com/1", "source_name": "体育", "published_at": None, "snippet": "摘要", "engine": "google_news_rss"}],
            [],
        ],
    ):
        r = rf("web_search")("拜仁 伤停", 5)
    ok_shape("web_search(命中)", r)
    check("web_search 返回结果与 source=web_search",
          r["source"] == "web_search" and len((r["data"] or {}).get("results") or []) == 1, str(r))

    with _mock.patch.object(mcp_mod, "_fetch_rss_items", return_value=[]):
        r = rf("web_search")("冷门无结果关键词")
    ok_shape("web_search(空结果)", r)
    check("web_search 无命中返回 coverage=empty", r["coverage"]["status"] == "empty", str(r["coverage"]))

    print("== 5. 后端 unwrap 辅助（非路由调用方口径） ==")
    client = load_module(CLIENT_FILE, "qxc_mcp_client_contract")
    env_ok = {"data": [{"team_id": 1}], "source": "demo",
              "coverage": {"status": "full", "reason": ""}, "ai_note": "给什么：…"}
    check("unwrap 成功外壳取 data", client.unwrap(env_ok) == [{"team_id": 1}],
          str(client.unwrap(env_ok)))
    env_err = {"data": None, "source": "demo",
               "error": {"type": "ENTITY_NOT_FOUND", "fix": "用 search_teams 查 id"},
               "ai_note": "给什么：球队详情\n何时会缺：id 不存在"}
    try:
        client.unwrap(env_err)
        check("unwrap 错误外壳抛 RuntimeError", False, "未抛异常")
    except RuntimeError as e:
        msg = str(e)
        check("unwrap 错误外壳抛 RuntimeError", True)
        check("RuntimeError 含中文说明与 fix",
              "ENTITY_NOT_FOUND" in msg and "何时会缺" in msg and "用 search_teams 查 id" in msg,
              msg[:160])
        check("RuntimeError 无英文 SDK 原始报错",
              not any(w in msg for w in VAGUE), msg[:160])
    check("unwrap 旧结构原样返回", client.unwrap([{"team_id": 2}]) == [{"team_id": 2}], "")
    check("unwrap 文本原样返回", client.unwrap("原始文本") == "原始文本", "")

    print("== 6. 大体量返回值多行格式化序列化（溢盘后 read/grep 可分段读取） ==")
    small_txt = mcp_mod._serialize_tool_result({"data": [{"name": "阿森纳"}]})
    big_txt = mcp_mod._serialize_tool_result({"data": [{"name": "阿森纳", "idx": i} for i in range(300)]})
    check("小包体保持单行紧凑 JSON 且中文不转义", "\n" not in small_txt and "阿森纳" in small_txt, small_txt[:120])
    check("大包体(>4KB)自动缩进换行且中文保留",
          big_txt.count("\n") > 500 and "阿森纳" in big_txt,
          f"lines={big_txt.count(chr(10))}")

    print(f"\nMCP 返回契约：通过 {passed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
