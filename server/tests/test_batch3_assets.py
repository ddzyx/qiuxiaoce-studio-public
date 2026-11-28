"""内置资产第三批回归：MCP 只读新工具契约 + 两个新 Skill + 存量口径回填。

不连真实数据库：用桩替换 mcp-football 的 _query/_injury_ext_team_ids 验证逻辑分支
（真实数据已在验收阶段用活库跑过，见开发日志）。
运行方式：
    cd server && ../.venv/bin/python tests/test_batch3_assets.py
"""
import importlib.util
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER_DIR = ROOT / "server"
sys.path.insert(0, str(SERVER_DIR))

# mcp-football/server.py 在 import 期经 qxc_credentials 自行载入配置，此处无需预加载

# 本套件用桩替换 _query 验证内置数据包分支：强制 demo，避免受用户
# 「系统设置 → 数据源与账号」配置（可能已切 qxc_cloud）影响，导致走云端真实扣点或断言失败。
os.environ["QXC_DATASOURCE"] = "demo"

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


# 伤停/阵容/指数这几个工具的 SQL 与实现随数据源插件改造搬进了内置演示源插件；
# 门面（mcp-football/server.py）现在只做路由，不再持有任何 SQL。
FACADE_FILE = ROOT / "mcp-football" / "server.py"
MCP_FILE = ROOT / "engine-assets" / "plugins" / "builtin-demo" / "mcp" / "server.py"
SRC = FACADE_FILE.read_text(encoding="utf-8") + "\n" + MCP_FILE.read_text(encoding="utf-8")

print("== ABV2 只读纪律 ==")
stmts = (
    re.findall(r'["\']\s*((?:SELECT|INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE)\b)', SRC, re.I)
    + re.findall(r'"""\s*((?:SELECT|INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE)\b)', SRC, re.I)
)
kinds = sorted({s.upper() for s in stmts})
check("全部 SQL 语句只以 SELECT 起始", kinds == ["SELECT"], str(kinds))
check("门面里已不再有直连数据库的查询（数据工具全部走数据源路由）",
      "_query(" not in FACADE_FILE.read_text(encoding="utf-8"),
      "门面仍残留 SQL 查询")

print("== 新工具与注册（内置演示源插件） ==")
DEMO_SRC = MCP_FILE.read_text(encoding="utf-8")
for tool in ("get_team_injuries", "get_team_squad", "get_fixture_odds", "get_odds_movements"):
    check(f"{tool} 已定义且挂了 @mcp.tool",
          re.search(rf"@mcp\.tool\s*\ndef {tool}\(", DEMO_SRC) is not None)
    check(f"{tool} 有文档字符串",
          re.search(rf'def {tool}\([^)]*\)[^:]*:\s*\n\s*"""', DEMO_SRC) is not None)

# 载入演示源插件模块（桩掉数据库连接，避免真连 RDS）
spec = importlib.util.spec_from_file_location("qxc_demo_plugin_stub", MCP_FILE)
mcp_mod = importlib.util.module_from_spec(spec)
import types as _types  # noqa: E402

calls: list[tuple[str, tuple]] = []


def fake_query(sql: str, params: tuple = ()):
    """按 SQL 特征返回桩数据，并记录调用用于断言。"""
    calls.append((sql, params))
    if "abv2_external_id_map" in sql:
        return [] if params[0] == 999999 else [{"source_id": "9825"}]
    if "MAX(sync_date)" in sql:
        return [{"d": "2026-10-04"}]
    if "abv2_team_injuries" in sql:
        return [{"player_name": "Declan Rice", "injury_type_id": "130", "injury_type": None,
                 "expected_return": "Doubtful", "is_doubtful": 0}]
    if "abv2_team_squads" in sql:
        return [] if params[0] == 999999 else [
            {"squad_json": '[{"id":1,"name":"Kepa","age":31,"number":13,"position":"Goalkeeper"}]',
             "updated_at": "2026-10-01"}]
    if "abv2_fixture_odds" in sql:
        if "MAX(last_update)" in sql:
            return [{"t": None if params[0] == 999999 else "2026-10-04"}]
        return [] if params[0] == 999999 else [
            {"bookmaker_name": "Bet365", "market": "1x2", "selection": "home",
             "odd_value": 1.17, "provider_update_ts": None, "last_update": "2026-10-04"}]
    if "abv2_odds_movements" in sql:
        return [] if params[0] == 999999 else [
            {"market_type": "1x2", "event_type": "INITIAL", "old_val": "None",
             "new_val": "2.34|2.63|2.75", "velocity": None, "change_time": None,
             "description": "初始录入: 2.34|2.63|2.75"}]
    return []


spec.loader.exec_module(mcp_mod)
mcp_mod._query = fake_query  # 必须在 exec_module 之后覆盖，否则被模块源码重写回真实实现
fn = lambda t: t.fn  # FunctionTool → 原函数

# 实体 ID 一律带数据源前缀（demo:42），裸整数会被插件拒绝
TEAM_OK = "demo:42"
TEAM_MISSING = "demo:999999"
FIXTURE_ODDS = "demo:100"
FIXTURE_NO_ODDS = "demo:999999"


def payload(r):
    """取统一返回外壳 {"data", "source", "coverage", "ai_note"} 里的业务数据。

    2026-10-27 数据源插件改造后，插件工具同样返回该外壳；
    本套件只关心业务数据，故统一取 data（结构见 server/tests/test_mcp_contract.py）。
    """
    return r["data"]

print("== 伤停工具：缺失 ≠ 无伤停 ==")
r = payload(fn(mcp_mod.get_team_injuries)(TEAM_MISSING))
check("无映射队 matched=False 且带缺失说明", r["matched"] is False and "映射" in r["note"])
r = payload(fn(mcp_mod.get_team_injuries)(TEAM_OK))
check("有映射队返回快照日期与名单", r["matched"] is True and r["sync_date"] == "2026-10-04" and r["count"] == 1)
check("伤停 SQL 按最新快照过滤", any("sync_date = %s" in s for s, _ in calls))
check("伤停 SQL 用 ext_team_id 映射关联", any("ext_team_id IN" in s for s, _ in calls))

print("== 阵容工具 ==")
r = payload(fn(mcp_mod.get_team_squad)(TEAM_MISSING))
check("无名单队 found=False", r["found"] is False and "数据缺失" in r["note"])
r = payload(fn(mcp_mod.get_team_squad)(TEAM_OK))
check("有名单队解析出球员且裁剪字段", r["found"] is True and r["players"][0]["position"] == "Goalkeeper"
      and set(r["players"][0]) == {"id", "name", "age", "number", "position"})

print("== 指数工具 ==")
r = payload(fn(mcp_mod.get_fixture_odds)(FIXTURE_NO_ODDS))
check("无指数场 count=0 且不伪造记录", r["count"] == 0 and len(r["odds"]) == 0)
r = payload(fn(mcp_mod.get_fixture_odds)(FIXTURE_ODDS))
check("有指数场返回机构报价", r["count"] == 1 and r["odds"][0]["bookmaker_name"] == "Bet365")
r = payload(fn(mcp_mod.get_odds_movements)(FIXTURE_NO_ODDS))
check("无变动记录 count=0", r["count"] == 0)
r = payload(fn(mcp_mod.get_odds_movements)(FIXTURE_ODDS))
check("变动日志保留 INITIAL 初值", r["movements"][0]["event_type"] == "INITIAL"
      and r["movements"][0]["new_val"] == "2.34|2.63|2.75")
# limit 上限护栏
calls.clear()
fn(mcp_mod.get_fixture_odds)(FIXTURE_ODDS, limit=9999)
main_calls = [p for s, p in calls if "ORDER BY market" in s]
check("limit 超限被夹到 300", bool(main_calls) and main_calls[0][-1] == 300, str(main_calls))

print("== 新 Skill 契约 ==")
SKILLS = ROOT / "engine-assets" / "skills"
for key in ("football-injury-watch", "football-market-shift"):
    text = (SKILLS / key / "SKILL.md").read_text(encoding="utf-8")
    fm = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S).group(1)
    fields = dict(l.split(":", 1) for l in fm.splitlines() if ":" in l)
    check(f"{key} name==目录名且有 description/whenToUse",
          fields.get("name", "").strip() == key and fields.get("description") and fields.get("whenToUse"))

inj = (SKILLS / "football-injury-watch" / "SKILL.md").read_text(encoding="utf-8")
check("伤停技能写明 matched=False ≠ 无伤停", "matched=False" in inj and "≠" in inj)
check("伤停技能禁止翻译 injury_type_id 为具体伤名", "injury_type_id" in inj and "伤名" in inj)
mkt = (SKILLS / "football-market-shift" / "SKILL.md").read_text(encoding="utf-8")
check("指数技能写明 velocity=None 不等于无变化", "velocity=None" in mkt)
check("指数技能带免责行与禁投注指令", "不构成任何决策依据" in mkt and "投注指令" in mkt)

print("== 存量口径回填 ==")
intel = (SKILLS / "football-agent-roles" / "roles" / "intel-verifier.md").read_text(encoding="utf-8")
check("情报核查员改用伤停工具且天气口径如实（weather_json 可查但覆盖低）",
      "get_team_injuries" in intel and "weather_json" in intel and "天气暂无专用工具" not in intel)
mkt_role = (SKILLS / "football-agent-roles" / "roles" / "market-observer.md").read_text(encoding="utf-8")
check("市场观察员改用指数工具", "get_fixture_odds" in mkt_role and "尚未接入指数工具" not in mkt_role)
card = (SKILLS / "football-team-card" / "SKILL.md").read_text(encoding="utf-8")
check("球队资料卡伤停改为可查", "get_team_injuries" in card and "名单、伤停、积分榜排名没有工具支撑" not in card)
host = (SKILLS / "football-agent-roles" / "SKILL.md").read_text(encoding="utf-8")
check("角色宿主不再声称无指数工具", "当前 MCP 未提供" not in host)

print(f"\n通过 {passed} / 失败 {failed}")
sys.exit(1 if failed else 0)
