"""
球小策 Studio 内置数据源插件：演示数据包（demo，只读 SQLite）。

所属：engine-assets/plugins/builtin-demo/mcp/server.py（随发行版分发的内置插件，运行时只读）。
职责：按 qxc.datasource.v1 标准接口，把随包分发的 100% 虚构演示数据包
engine-assets/data-pack/football_demo.db（2 个虚构联赛、16 支虚构球队、64 场 2025/26 赛季
完整赛程/交锋/伤停/阵容/市场参考值，日期 2025-09～2026-05）暴露成 13 个数据工具。

要点：
- 传输 stdio：由 football-data 门面以子进程方式拉起；stdout 只跑 JSON-RPC，日志一律 stderr；
- 每个工具返回 `{data, source, coverage, ai_note}`（失败 `{data: null, source, error{type,fix}, ai_note}`）；
- 实体 ID 一律带源前缀字符串（demo:1001 / demo:10001 / demo:101），名称只用于检索与展示；
- 只读：不写任何文件、不联网；`get_standings` / `get_league_topscorers` / `get_league_topassists` 不实现，
  在 ds_capabilities.unsupported_tools 里如实声明；`get_match_pack` 由本插件从演示包组装标准数据包（qxc.matchpack.v1，
  赛前视角，本场比分只放 postmatch）。

数据包表名遵循 football_open_schema（无 abv2_ 前缀），SQL 仍按 ABV2 写法书写，
经 `_adapt_demo_sql` 做「表名映射 + 占位符 %s→?」两处适配。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from typing import Any, Optional

from fastmcp import FastMCP

SOURCE = "demo"
PREFIX = "demo:"
SPEC_VERSION = "qxc.datasource.v1"

PLUGIN_DIR = os.environ.get("QXC_PLUGIN_DIR") or os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))
)
# 演示数据包路径：优先显式环境变量，其次随包资产目录，最后插件目录的同级推断
DEMO_DB = (
    (os.environ.get("QXC_DEMO_DB") or "").strip()
    or os.path.join((os.environ.get("QXC_ASSETS_DIR") or "").strip() or
                    os.path.dirname(os.path.dirname(PLUGIN_DIR)),
                    "data-pack", "football_demo.db")
)

mcp = FastMCP("qxc-datasource-demo")

REQUIRED_TOOLS = [
    "ds_capabilities", "search_teams", "get_team", "search_leagues", "list_fixtures",
    "get_fixture", "get_team_recent_fixtures", "get_h2h",
]
OPTIONAL_TOOLS = ["get_team_injuries", "get_team_squad", "get_fixture_odds",
                  "get_odds_movements", "get_match_pack"]
UNSUPPORTED_TOOLS = ["get_standings", "get_league_topscorers", "get_league_topassists"]

# 稳定错误码（调用方据此分支，不解析文案）
E_NOT_FOUND = "ENTITY_NOT_FOUND"
E_INVALID_ARGUMENT = "INVALID_ARGUMENT"
E_INVALID_DATE = "INVALID_DATE"
E_DATA_BROKEN = "DATASOURCE_DATA_BROKEN"

# 措辞合规：对外文案统一用「指数 / 市场参考值 / 研判倾向」
_VOCAB = (("盘口线", "大小球线"), ("盘口", "大小球线"), ("赔率", "指数"),
          ("庄家", "机构"), ("水位", "指数值"))
_MISSING_POLICY = "数据缺失时如实说明「暂无」，禁止凭训练知识补全。"
_DEMO_SCOPE = "演示数据源为 100% 虚构示例数据包（含苍穹超级联赛与北境冠军联赛 2 个虚构联赛、16 支虚构球队、64 场 2025/26 赛季赛程与交锋/伤停/阵容/市场参考值，日期 2025-09～2026-05），不含真实赛事与当前实时赛季"


# --- 契约助手（与 plugin-sdk/python/qxc_plugin_sdk/envelope.py 等价，插件自包含） -----------
def _sanitize(text: Any) -> str:
    """措辞合规替换（只改面向人的文案，不改字段名）。"""
    out = str(text if text is not None else "")
    for bad, good in _VOCAB:
        out = out.replace(bad, good)
    return out


def _note(what: str, missing: str, alternative: str, extra: str = "") -> str:
    """组装三段式 ai_note（给什么 / 何时会缺 / 缺了改用）。"""
    lines = [
        f"给什么：{_sanitize(what)}",
        f"何时会缺：{_sanitize(missing)}",
        f"缺了改用：{_sanitize(alternative)}",
    ]
    if extra:
        lines.append(f"本次：{_sanitize(extra)}")
    lines.append(_MISSING_POLICY)
    return "\n".join(lines)


def _cov(status: str, reason: str = "") -> dict:
    """coverage 段：只允许 full|partial|empty；非 full 必须给真实原因。"""
    if status not in ("full", "partial", "empty"):
        status = "full"
    if status == "full":
        return {"status": "full", "reason": ""}
    return {"status": status,
            "reason": _sanitize(reason) or "数据源未标注缺失原因，按缺失处理"}


def _ok(data: Any, what: str, missing: str, alternative: str,
        status: str = "full", reason: str = "", extra: str = "") -> dict:
    """成功外壳：数据 + 来源 + 覆盖度 + 三段式说明。"""
    return {"data": data, "source": SOURCE, "coverage": _cov(status, reason),
            "ai_note": _note(what, missing, alternative, extra)}


def _fail(error_type: str, fix: str, what: str, missing: str,
          alternative: str, extra: str = "") -> dict:
    """失败外壳：data 固定为 null + 稳定错误码 + 可直接执行的处置。"""
    return {"data": None, "source": SOURCE,
            "error": {"type": error_type, "fix": _sanitize(fix)},
            "ai_note": _note(what, missing, alternative, extra)}


def _judge(rows: Any, empty_reason: str, limit: Optional[int] = None,
           cap: Optional[int] = None) -> tuple[str, str, str]:
    """列表型覆盖度：空 → empty（带真实原因）；达到单次上限 → partial。"""
    items = list(rows or [])
    if not items:
        return "empty", empty_reason, "0 条"
    if limit is not None and cap is not None and len(items) >= min(limit, cap):
        hit = min(limit, cap)
        return ("partial",
                f"本次结果达到单次上限 {hit} 条，可能还有更多数据未返回（cap={hit}）",
                f"返回 {hit} 条（已达上限）")
    return "full", "", f"返回 {len(items)} 条"


# --- 实体 ID（对外一律带 demo: 前缀） ------------------------------------------------
class _BadId(Exception):
    """ID 前缀不合法（内部异常，转成失败外壳）。"""


def _strip(entity_id: Any, kind: str = "实体") -> Any:
    """把带前缀的实体 ID 还原成数据包内的裸 ID。

    只接受本源前缀 `demo:`（整数 ID 已废弃）；前缀不属于本源时抛 _BadId，
    避免把别的数据源的 ID 当成自己的（跨源 ID 不通用）。
    """
    raw = str(entity_id or "").strip()
    if not raw:
        raise _BadId(f"{kind} ID 不能为空")
    if ":" in raw:
        prefix, _, rest = raw.partition(":")
        if prefix.strip().lower() != SOURCE:
            raise _BadId(f"{kind} ID 的前缀应为 {PREFIX}，实际是 {prefix}:")
        raw = rest.strip()
    else:
        raise _BadId(f"{kind} ID 必须是带前缀的字符串（如 {PREFIX}42），收到的是裸 ID {raw}")
    if not raw:
        raise _BadId(f"{kind} ID 缺少数值部分")
    return int(raw) if raw.isdigit() else raw


def _pub(short_id: Any) -> Optional[str]:
    """裸 ID → 对外带前缀 ID（空值保持 None）。"""
    if short_id is None or str(short_id).strip() == "":
        return None
    text = str(short_id).strip()
    return text if text.startswith(PREFIX) else f"{PREFIX}{text}"


# --- 数据包读取（只读 SQLite） ------------------------------------------------------
_DEMO_TABLE_MAP = {
    "abv2_alias_teams": "team_aliases",
    "abv2_alias_leagues": "league_aliases",
    "abv2_team_injuries": "team_injuries",
    "abv2_team_squads": "team_squads",
    "abv2_team_advanced_metrics": "team_advanced_metrics",
    "abv2_external_id_map": "external_id_map",
    "abv2_fixture_odds": "fixture_odds",
    "abv2_odds_movements": "odds_movements",
    "abv2_fixtures": "fixtures",
    "abv2_teams": "teams",
    "abv2_leagues": "leagues",
    "abv2_h2h": "h2h",
    "abv2_open_standings": "open_standings",
}
_ABV2_TABLE_RE = re.compile(r"\babv2_[a-z0-9_]+")


def _adapt_demo_sql(sql: str) -> str:
    """把面向 ABV2(MySQL) 的 SQL 适配到演示 SQLite：表名映射 + 占位符转换。"""
    sql = _ABV2_TABLE_RE.sub(lambda m: _DEMO_TABLE_MAP.get(m.group(0), m.group(0)), sql)
    return sql.replace("%s", "?")


@contextmanager
def get_conn():
    """演示数据包只读连接（SQLite，mode=ro，用完即关）。"""
    conn = sqlite3.connect(f"file:{DEMO_DB}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _query(sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    """在演示数据包（只读 SQLite）上执行查询。"""
    with get_conn() as conn:
        cur = conn.execute(_adapt_demo_sql(sql), tuple(params))
        return [dict(r) for r in cur.fetchall()]


def _data_error(exc: Exception) -> dict:
    """数据包不可读时的统一失败外壳（数据源自身问题，不是调用方参数错）。"""
    return _fail(
        E_DATA_BROKEN,
        "确认 engine-assets/data-pack/football_demo.db 存在且可读（可用 scripts/build_demo_pack.py "
        "重新生成）；或在「设置 · 数据源」改用其他数据源",
        "演示数据包的赛程/球队数据",
        f"内置演示数据包不可读：{type(exc).__name__}（{DEMO_DB}）",
        "数据源不可用时应向用户如实说明，不要切到别的源后假装是本源数据",
    )


def _parse_custom_fields(raw: Any) -> dict[str, Any]:
    """把库里存的 custom_fields JSON 安全反序列化为 dict（缺失或损坏返回 {}）。"""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


# 中文别名子查询（is_primary 不完备，取最优一条）
_ZH_TEAM = (
    "(SELECT alias FROM abv2_alias_teams a WHERE a.team_id = t.team_id "
    "AND a.language_code = 'zh' ORDER BY a.is_primary DESC, a.id ASC LIMIT 1)"
)
_ZH_LEAGUE = (
    "(SELECT alias FROM abv2_alias_leagues a WHERE a.league_id = l.league_id "
    "AND a.language_code = 'zh' ORDER BY a.is_primary DESC, a.id ASC LIMIT 1)"
)

# 数据包 status_short → 契约 status（scheduled/live/finished/postponed/cancelled）
_STATUS_MAP = {
    "FT": "finished", "AET": "finished", "PEN": "finished",
    "NS": "scheduled", "TBD": "scheduled",
    "PST": "postponed", "CANC": "cancelled", "ABD": "cancelled",
    "AWD": "finished", "WO": "finished",
}


def _status_of(short: Any) -> str:
    """把数据包的 status_short 映射成契约 status（未知状态按 live 处理，如 1H/2H/HT）。"""
    text = str(short or "").strip().upper()
    if not text:
        return "scheduled"
    return _STATUS_MAP.get(text, "live")


def _row_summary(row: dict) -> dict:
    """一行 fixtures 记录 → 对外比赛摘要（ID 带前缀；未开赛比分为 null，不是 0）。

    除契约字段外，额外带 status_short / 中英队名 / 竞彩编号 / fulltime_* /
    weather_json 等本源真实字段：门面与前端沿用既有口径，第三方源没有这些字段时
    由门面按契约字段回退，不属于「自造数据」。
    """
    finished = _status_of(row.get("status_short")) == "finished"
    home_goals = row.get("home_goals") if finished else None
    away_goals = row.get("away_goals") if finished else None
    return {
        "fixture_id": _pub(row.get("fixture_id")),
        "league_id": _pub(row.get("league_id")),
        "league_name": row.get("league_name"),
        "league_zh": row.get("league_zh") or row.get("league_name"),
        "season": (str(row.get("season_year") or row.get("season"))
                   if (row.get("season_year") or row.get("season")) is not None else None),
        "date": str(row.get("date") or "")[:10] or None,
        "kickoff_ts": _ts_text(row.get("timestamp")),
        "timestamp": row.get("timestamp"),
        "round": row.get("round"),
        "home_team_id": _pub(row.get("home_team_id")),
        "home_team_name": row.get("home_name"),
        "home_zh": row.get("home_zh") or row.get("home_name"),
        "away_team_id": _pub(row.get("away_team_id")),
        "away_team_name": row.get("away_name"),
        "away_zh": row.get("away_zh") or row.get("away_name"),
        "status": _status_of(row.get("status_short")),
        "status_short": row.get("status_short"),
        "status_long": row.get("status_long"),
        "status_elapsed": row.get("status_elapsed"),
        "home_goals": home_goals,
        "away_goals": away_goals,
        "score_text": f"{home_goals}-{away_goals}" if finished and home_goals is not None else None,
        "halftime_home": row.get("halftime_home"),
        "halftime_away": row.get("halftime_away"),
        "extratime_home": row.get("extratime_home"),
        "extratime_away": row.get("extratime_away"),
        "penalty_home": row.get("penalty_home"),
        "penalty_away": row.get("penalty_away"),
        "fulltime_home": row.get("fulltime_home"),
        "fulltime_away": row.get("fulltime_away"),
        "venue_name": row.get("venue_name"),
        "referee": row.get("referee"),
        "cn_lottery_code": row.get("cn_lottery_code"),
        "lottery_type": row.get("lottery_type"),
        "weather_json": row.get("weather_json"),
        "custom_fields": _parse_custom_fields(row.get("custom_fields")),
    }


def _ts_text(value: Any) -> Optional[str]:
    """UTC 秒 → RFC 3339（带 +08:00 偏移）；非法值返回 None。"""
    try:
        ts = int(value)
    except (TypeError, ValueError):
        return None
    tz_cn = timezone(timedelta(hours=8))
    return datetime.fromtimestamp(ts, tz_cn).isoformat()


# --- 必选工具 1：能力声明 -----------------------------------------------------------
@mcp.tool
def ds_capabilities() -> dict:
    """声明本数据源实现了哪些工具、覆盖哪些联赛与时间范围、是否实时、是否计费。

    给什么：`data.tools`（可调用的工具名）、`data.unsupported_tools`、`data.entity_prefix`（实体 ID 前缀）、
    `data.leagues`、`data.time_range`、`data.realtime`、`data.metered`。
    何时会缺：数据包不可读时返回失败外壳 `DATASOURCE_DATA_BROKEN`；leagues 为空表示不按联赛划分。
    缺了改用：按 `data.tools` 决定调用哪个工具；不支持的能力见 `data.unsupported_tools`。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    try:
        rows = _query("SELECT MIN(date) AS d0, MAX(date) AS d1, COUNT(*) AS n FROM abv2_fixtures")
        leagues = _query(
            f"""SELECT DISTINCT l.league_id, l.name, {_ZH_LEAGUE} AS name_zh, l.country
                FROM abv2_leagues l ORDER BY l.league_id""")
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    span = rows[0] if rows else {}
    return _ok(
        {
            "spec_version": SPEC_VERSION,
            "source_name": SOURCE,
            "entity_prefix": SOURCE,
            "tools": REQUIRED_TOOLS + OPTIONAL_TOOLS,
            "unsupported_tools": UNSUPPORTED_TOOLS,
            "leagues": [{"league_id": _pub(x["league_id"]), "name": x["name"],
                         "name_zh": x.get("name_zh"), "season": None,
                         "country": x.get("country")} for x in leagues],
            "time_range": {"from": str(span.get("d0") or "")[:10] or None,
                           "to": str(span.get("d1") or "")[:10] or None},
            "realtime": False,
            "metered": False,
            "timezone": "Asia/Shanghai",
            "notes": f"{_DEMO_SCOPE}；标准数据包由本插件组装（赛前视角），积分榜工具不提供。",
        },
        "能力声明 data.tools / data.entity_prefix / data.leagues / data.time_range / data.realtime / data.metered",
        "数据包不可读时返回失败外壳；leagues 为空表示不按联赛划分",
        "按 data.tools 决定调用哪个工具；不支持的能力见 data.unsupported_tools",
        extra=f"联赛 {len(leagues)} 个，比赛 {int(span.get('n') or 0)} 场",
    )


# --- 必选工具 2：检索球队 -----------------------------------------------------------
@mcp.tool
def search_teams(keyword: str = "", limit: int = 10) -> dict:
    """按名称关键词检索球队（英文名或中文别名），返回带前缀的 team_id 供后续精确查询。

    给什么：`data[].team_id`（demo:1001 这样的带前缀 ID）、`data[].name`、`data[].name_zh`、
    `data[].country`、`data[].xg` / `data[].xga`。
    何时会缺：关键词无命中时返回空数组（coverage=empty）；keyword 传空串表示列出前 limit 支球队；
    演示源只收录 16 支虚构示例球队，真实俱乐部或未收录别名查不到。
    缺了改用：换英文名或更短关键词重试；仍无命中就如实说明「数据源未收录该球队」，
    禁止用名称自行编造 team_id 或球队数据。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    try:
        sql = f"""
            SELECT DISTINCT t.team_id, t.name, {_ZH_TEAM} AS name_zh,
                   t.country, t.national, t.xg, t.xga
            FROM abv2_teams t
            LEFT JOIN abv2_alias_teams al ON al.team_id = t.team_id
            WHERE t.name LIKE %s OR al.alias LIKE %s
            ORDER BY t.team_id
            LIMIT %s
        """
        like = f"%{keyword or ''}%"
        rows = _query(sql, (like, like, eff))
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    data = [{**row, "team_id": _pub(row.get("team_id"))} for row in rows]
    status, reason, extra = _judge(
        data,
        (f"关键词「{keyword}」在演示数据源没有命中任何球队（{_DEMO_SCOPE}；"
         "现役新队或未收录的别名可能查不到，不是故障）") if (keyword or "").strip()
        else "演示数据源里没有任何球队记录（数据包缺失或为空）",
        limit=eff, cap=cap)
    return _ok(data,
               "球队候选 data[].team_id（带 demo: 前缀）/ name / name_zh / country / xg / xga",
               f"关键词无命中时为空数组；{_DEMO_SCOPE}；未收录中文别名的队 name_zh 为空",
               "换英文名或更短关键词重试；仍为空就如实说明未收录，禁止编造 team_id",
               status=status, reason=reason, extra=extra)


# --- 必选工具 3：球队详情 -----------------------------------------------------------
@mcp.tool
def get_team(team_id: str) -> dict:
    """按带前缀的 team_id（demo:1001）获取球队详情（中文名、国家、主场、xG/xGA、custom_fields）。

    给什么：`data` 里的 team_id、name、name_zh、code、country、founded、national、
    venue_name / venue_city / venue_capacity、xg / xga、logo、custom_fields。
    何时会缺：team_id 不存在返回 `ENTITY_NOT_FOUND`；裸整数 ID 或别的源前缀返回 `INVALID_ARGUMENT`；
    若某球队缺少赛季 xG 汇总，xg/xga 为空。
    缺了改用：先用 search_teams 拿到 team_id 再重试；xG 缺失改用 get_team_recent_fixtures
    与 get_h2h 描述状态，并在结论里注明"该源无 xG"。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = "球队详情 data（team_id / name / name_zh / country / founded / venue_* / xg / xga / custom_fields）"
    missing = "team_id 不存在返回 ENTITY_NOT_FOUND；若缺赛季 xG 则 xg/xga 为空"
    alternative = ("用 search_teams 拿到 team_id 后重试；xG 缺失改用 get_team_recent_fixtures "
                   "与 get_h2h 描述状态")
    try:
        short = _strip(team_id, "球队")
        rows = _query(
            f"""SELECT t.team_id, t.name, {_ZH_TEAM} AS name_zh, t.code, t.country,
                       t.founded, t.national, t.venue_name, t.venue_city,
                       t.venue_capacity, t.xg, t.xga, t.logo, t.custom_fields
                FROM abv2_teams t WHERE t.team_id = %s""",
            (short,))
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT,
                     f"team_id 需为带前缀的字符串，如 {PREFIX}1001；{exc}",
                     what, "参数不合法", alternative)
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    if not rows:
        return _fail(E_NOT_FOUND,
                     "用 search_teams(keyword=球队名) 检索出带前缀 team_id 后重试；ID 来自数据源，不要用名称当 id",
                     what, f"演示数据包里没有 team_id={team_id} 的球队（{_DEMO_SCOPE}）",
                     alternative, extra="该 id 在当前数据源不存在")
    row = dict(rows[0])
    row["team_id"] = _pub(row.get("team_id"))
    row["custom_fields"] = _parse_custom_fields(row.get("custom_fields"))
    no_xg = row.get("xg") in (None, "") and row.get("xga") in (None, "")
    row["stats"] = {"xg": row.get("xg"), "xga": row.get("xga")}
    return _ok(row, what, missing, alternative,
               status="partial" if no_xg else "full",
               reason="该队 xg/xga 为空" if no_xg else "")


# --- 必选工具 4：检索联赛 -----------------------------------------------------------
@mcp.tool
def search_leagues(keyword: str = "", limit: int = 10) -> dict:
    """按名称关键词检索联赛/杯赛（英文名或中文别名），返回带前缀的 league_id。

    给什么：`data[].league_id`（demo:101）、`data[].name`、`data[].name_zh`、`data[].type`、`data[].country`。
    何时会缺：关键词无命中时为空数组；keyword 传空串表示列出前 limit 个联赛；演示源只含
    2 个虚构示例联赛（苍穹超级联赛、北境冠军联赛），真实联赛不会收录。
    缺了改用：换英文名或更短关键词重试；仍为空就如实说明「该联赛未收录」，
    直接按日期用 list_fixtures 也可以（结果里带联赛名）。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    try:
        sql = f"""
            SELECT DISTINCT l.league_id, l.name, {_ZH_LEAGUE} AS name_zh,
                   l.type, l.country
            FROM abv2_leagues l
            LEFT JOIN abv2_alias_leagues al ON al.league_id = l.league_id
            WHERE l.name LIKE %s OR al.alias LIKE %s
            ORDER BY l.league_id
            LIMIT %s
        """
        like = f"%{keyword or ''}%"
        rows = _query(sql, (like, like, eff))
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    data = [{**row, "league_id": _pub(row.get("league_id"))} for row in rows]
    status, reason, extra = _judge(
        data,
        (f"关键词「{keyword}」在演示数据源没有命中任何联赛"
         f"（{_DEMO_SCOPE}）") if (keyword or "").strip()
        else "演示数据源里没有任何联赛记录",
        limit=eff, cap=cap)
    return _ok(data, "联赛候选 data[].league_id（带 demo: 前缀）/ name / name_zh / type / country",
               f"关键词无命中时为空列表；{_DEMO_SCOPE}",
               "换英文名或更短关键词重试；仍为空就如实说明未收录",
               status=status, reason=reason, extra=extra)


# --- 必选工具 5：赛程列表 -----------------------------------------------------------
_FIXTURE_SELECT = f"""
    SELECT f.fixture_id, f.date, f.status_short, f.status_long, f.status_elapsed,
           f.league_id, l.name AS league_name, {_ZH_LEAGUE} AS league_zh,
           f.season_year, f.round, f.referee, f.timestamp,
           f.home_team_id, ht.name AS home_name,
           (SELECT alias FROM abv2_alias_teams a WHERE a.team_id = f.home_team_id
            AND a.language_code = 'zh' ORDER BY a.is_primary DESC, a.id ASC LIMIT 1) AS home_zh,
           f.away_team_id, at.name AS away_name,
           (SELECT alias FROM abv2_alias_teams a WHERE a.team_id = f.away_team_id
            AND a.language_code = 'zh' ORDER BY a.is_primary DESC, a.id ASC LIMIT 1) AS away_zh,
           f.home_goals, f.away_goals,
           f.halftime_home, f.halftime_away, f.extratime_home, f.extratime_away,
           f.penalty_home, f.penalty_away, f.fulltime_home, f.fulltime_away,
           f.venue_name, f.weather_json, f.cn_lottery_code, f.lottery_type,
           f.custom_fields
    FROM abv2_fixtures f
    JOIN abv2_leagues l ON l.league_id = f.league_id
    JOIN abv2_teams ht ON ht.team_id = f.home_team_id
    JOIN abv2_teams at ON at.team_id = f.away_team_id
"""


def _parse_date(value: str) -> datetime:
    """校验 YYYY-MM-DD（失败抛 ValueError，由调用方转 INVALID_DATE）。"""
    return datetime.strptime(str(value), "%Y-%m-%d")


@mcp.tool
def list_fixtures(date: Optional[str] = None, league_id: Optional[str] = None,
                  from_date: Optional[str] = None, to_date: Optional[str] = None,
                  limit: int = 20) -> dict:
    """按日期或联赛列赛程（北京时间当日 00:00-24:00；未开赛比分是 null，不是 0-0）。

    给什么：`data[].fixture_id`、`data[].league_id` / league_name / league_zh、
    `data[].kickoff_ts` / timestamp、主客队 ID 与中英文名、`data[].status`（契约状态）
    与 `data[].status_short`（本源原始状态）、比分与半场分段、场馆、竞彩编号。
    何时会缺：`date` 必须是 YYYY-MM-DD，格式不对返回 `INVALID_DATE`；不传日期时取本源
    覆盖范围内最近一个比赛日（原因写进 ai_note）；当天没有比赛返回空数组（正常空态，
    不是故障）；演示源为 100% 虚构示例数据包（64 场，日期 2025-09～2026-05），查真实实时日期可能为空。
    缺了改用：要知道本源哪天有球就调 ds_capabilities 的 time_range；空结果改用
    get_team_recent_fixtures / get_h2h 看历史；禁止凭训练知识列出"今天应该有的比赛"。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 100
    eff = max(1, min(int(limit or 20), cap))
    what = ("赛程 data[]（fixture_id / date / kickoff_ts / status / status_short / league_id / "
            "主客队 ID 与中英文名 / home_goals / away_goals / venue_name / cn_lottery_code / custom_fields）")
    missing = (f"日期当天没有比赛时为空数组（正常空态）；{_DEMO_SCOPE}，未覆盖日期会返回空")
    alternative = ("演示包日期参考 data.time_range.to；空结果改用 get_team_recent_fixtures / get_h2h")
    extra_note = ""
    params: list[Any] = []
    try:
        sql = _FIXTURE_SELECT + " WHERE 1 = 1"
        if (date or "").strip():
            start = _parse_date(date)
            tz_cn = timezone(timedelta(hours=8))
            start_ts = int(start.replace(tzinfo=tz_cn).timestamp())
            sql += " AND f.timestamp >= %s AND f.timestamp <= %s"
            params += [start_ts, start_ts + 86400 - 1]
        elif (from_date or "").strip() or (to_date or "").strip():
            # 数据包的 date 列是带时刻的 ISO 文本（2026-05-16T19:30:00+08:00），
            # 区间比较必须只取日期部分，否则"某月最后一天"会被时间后缀排除掉
            if (from_date or "").strip():
                _parse_date(from_date)
                sql += " AND substr(f.date, 1, 10) >= %s"
                params.append(str(from_date)[:10])
            if (to_date or "").strip():
                _parse_date(to_date)
                sql += " AND substr(f.date, 1, 10) <= %s"
                params.append(str(to_date)[:10])
        else:
            latest = _query("SELECT MAX(date) AS d FROM abv2_fixtures")
            last = str((latest[0] or {}).get("d") or "")[:10]
            if not last:
                return _ok([], what, missing, alternative, status="empty",
                           reason="演示数据源里没有任何赛程记录（数据包缺失或为空）")
            sql += " AND substr(f.date, 1, 10) = %s"
            params.append(last)
            extra_note = f"未指定日期，按本源最新比赛日 {last} 返回"
        if (league_id or "").strip():
            sql += " AND f.league_id = %s"
            params.append(_strip(league_id, "联赛"))
        sql += " ORDER BY f.timestamp LIMIT %s"
        params.append(eff)
        rows = _query(sql, tuple(params))
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"league_id 需为带前缀的字符串，如 {PREFIX}101；{exc}",
                     what, "参数不合法", "先用 search_leagues 取回带前缀联赛 ID 再重试")
    except ValueError as exc:
        return _fail(E_INVALID_DATE,
                     "按 YYYY-MM-DD 传 date / from_date / to_date（北京时间，例如 2026-05-16）",
                     what, f"日期参数不是 YYYY-MM-DD 格式：{exc}", alternative)
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    data = [_row_summary(r) for r in rows]
    status, reason, extra = _judge(
        data,
        (f"{date}（北京时间）在演示数据包里没有比赛：{_DEMO_SCOPE}，"
         "未覆盖日期都会返回空列表，这不是故障") if (date or "").strip()
        else f"该区间/联赛在演示数据源没有比赛（{_DEMO_SCOPE}）",
        limit=eff, cap=cap)
    return _ok(data, what, missing, alternative, status=status, reason=reason,
               extra="；".join(x for x in (extra_note, extra) if x))


# --- 必选工具 6：单场详情 -----------------------------------------------------------
@mcp.tool
def get_fixture(fixture_id: str) -> dict:
    """按带前缀的 fixture_id（demo:10001）获取单场比赛详情。

    给什么：与赛程列表项相同字段（状态、比分、半场/加时/点球分段、场馆、裁判、竞彩编号、
    天气 JSON、custom_fields），其中 `data.status_short` 是本源原始状态（FT/AET/PEN/NS…），
    `data.fulltime_home`/`fulltime_away` 是 90 分钟比分（结算口径）。
    何时会缺：fixture_id 不存在返回 `ENTITY_NOT_FOUND`；裸整数或别的源前缀返回
    `INVALID_ARGUMENT`；未开赛场次比分为 null；部分场次可能无 weather_json。
    缺了改用：用 list_fixtures(date) 或 get_team_recent_fixtures(team_id) 取真实 fixture_id；
    天气缺失如实写「暂无天气数据」。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = ("单场详情 data（status / status_short / 比分 / halftime_* / extratime_* / penalty_* / "
            "fulltime_* / venue_name / referee / cn_lottery_code / weather_json / custom_fields）")
    missing = ("fixture_id 不存在返回 ENTITY_NOT_FOUND；未开赛比分为 null；weather_json 缺值时为 null")
    alternative = "用 list_fixtures(date) 或 get_team_recent_fixtures 拿真实 fixture_id；天气缺失如实写「暂无」"
    try:
        short = _strip(fixture_id, "比赛")
        rows = _query(_FIXTURE_SELECT + " WHERE f.fixture_id = %s", (short,))
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"fixture_id 需为带前缀的字符串，如 {PREFIX}10001；{exc}",
                     what, "参数不合法", alternative)
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    if not rows:
        return _fail(E_NOT_FOUND,
                     "用 list_fixtures(date=比赛日期) 或 get_team_recent_fixtures(team_id) "
                     "查到真实 fixture_id 后重试",
                     what, f"演示数据包里没有 fixture_id={fixture_id} 的比赛（{_DEMO_SCOPE}）",
                     alternative, extra="该 id 在当前数据源不存在")
    row = _row_summary(rows[0])
    no_weather = not row.get("weather_json")
    return _ok(row, what, missing, alternative,
               status="partial" if no_weather else "full",
               reason="weather_json 为空：源侧不提供天气快照，该字段仅少量历史场次有值"
               if no_weather else "")


# --- 必选工具 7：球队近期比赛 -------------------------------------------------------
@mcp.tool
def get_team_recent_fixtures(team_id: str, limit: int = 10,
                             before: Optional[str] = None) -> dict:
    """取某队最近若干场**已完赛**比赛（时间倒序，含主客场与结果）。

    给什么：`data[].fixture_id`、`data[].date`、联赛名、主客队 ID 与中英文名、比分。
    何时会缺：只返回 status_short='FT' 的场次，未开赛/取消的场次不出现；该队没有已完赛
    记录时返回空数组（coverage=empty）；演示源不含当前赛季，近期比赛可能为空。
    缺了改用：查未来赛程用 list_fixtures；需要更多历史用 list_fixtures 按日期查、
    get_h2h 看与特定对手的交锋；禁止用"球队近况常识"补齐包里没有的场次。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    what = ("近期已完赛场次 data[]（fixture_id / date / league_name / 主客队 ID 与中英文名 / "
            "home_goals / away_goals，按时间倒序）")
    missing = f"只返回 status_short='FT' 的场次；{_DEMO_SCOPE}，近期比赛可能为空；单次最多 {cap} 条"
    alternative = "查未来赛程用 list_fixtures、交锋用 get_h2h"
    try:
        short = _strip(team_id, "球队")
        sql = _FIXTURE_SELECT + " WHERE (f.home_team_id = %s OR f.away_team_id = %s) AND f.status_short = 'FT'"
        params: list[Any] = [short, short]
        if (before or "").strip():
            _parse_date(before)
            sql += " AND substr(f.date, 1, 10) < %s"
            params.append(str(before)[:10])
        sql += " ORDER BY f.timestamp DESC LIMIT %s"
        params.append(eff)
        rows = _query(sql, tuple(params))
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"team_id 需为带前缀的字符串，如 {PREFIX}1001；{exc}",
                     what, "参数不合法", alternative)
    except ValueError:
        return _fail(E_INVALID_DATE, "before 需为 YYYY-MM-DD 格式的日期",
                     what, "参数不合法", alternative)
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    data = [_row_summary(r) for r in rows]
    status, reason, extra = _judge(
        data, f"演示数据包里没有该队（team_id={team_id}）的已完赛场次"
              f"（{_DEMO_SCOPE}，且只取 FT 场次）", limit=eff, cap=cap)
    return _ok(data, what, missing, alternative, status=status, reason=reason, extra=extra)


# --- 必选工具 8：历史交锋 -----------------------------------------------------------
@mcp.tool
def get_h2h(team_a_id: str, team_b_id: str, limit: int = 10) -> dict:
    """取两支球队的历史交锋（汇总 + 逐场，另有按赛季聚合明细）。

    给什么：`data.summary`（played / team_a_wins / draws / team_b_wins / goals_a / goals_b）、
    `data.fixtures[]`（已完赛逐场摘要，时间倒序）与 `data.seasons[]`（本源按赛季聚合的原始行）。
    何时会缺：两队近年没有交手或源侧未收录时 `data.summary.played=0` 且 coverage=empty；
    演示源只含 2 个虚构联赛 2025/26 赛季已完赛场次的交锋；样本很少时不要写趋势。
    缺了改用：空结果改用 get_team_recent_fixtures 看双方近况；禁止凭"历史交锋惯常"编造比分。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    what = ("交锋汇总 data.summary（played / team_a_wins / draws / team_b_wins / goals_a / goals_b）、"
            "逐场 data.fixtures[] 与按赛季聚合 data.seasons[]")
    missing = f"两队没有已完赛交锋或源侧未收录时 summary.played=0；{_DEMO_SCOPE}"
    alternative = "空结果改用 get_team_recent_fixtures 看双方近况、list_fixtures 按队过滤查具体场次"
    try:
        short_a = _strip(team_a_id, "球队 A")
        short_b = _strip(team_b_id, "球队 B")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"两个 team_id 都要带前缀，如 {PREFIX}1001；{exc}",
                     what, "参数不合法", "先用 search_teams 取回带前缀 ID 再重试")
    if short_a == short_b:
        return _fail(E_INVALID_ARGUMENT, "传两支不同的球队 ID（同一支球队没有交锋记录）",
                     what, "两个参数是同一支球队", alternative)
    try:
        names = {r["team_id"]: r for r in _query(
            f"SELECT t.team_id, t.name, {_ZH_TEAM} AS name_zh FROM abv2_teams t WHERE t.team_id IN (%s, %s)",
            (short_a, short_b))}
        seasons = _query(
            """SELECT season_year, team_home_id, team_away_id,
                      home_wins, away_wins, draws, goals_home, goals_away,
                      games_played, last_fixture_id
               FROM abv2_h2h
               WHERE (team_home_id = %s AND team_away_id = %s)
                  OR (team_home_id = %s AND team_away_id = %s)
               ORDER BY season_year DESC""",
            (short_a, short_b, short_b, short_a))
        rows = _query(
            _FIXTURE_SELECT
            + " WHERE ((f.home_team_id = %s AND f.away_team_id = %s)"
              " OR (f.home_team_id = %s AND f.away_team_id = %s))"
              " AND f.status_short = 'FT' ORDER BY f.timestamp DESC LIMIT %s",
            (short_a, short_b, short_b, short_a, eff))
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    for short, original, label in ((short_a, team_a_id, "球队 A"), (short_b, team_b_id, "球队 B")):
        if short not in names:
            return _fail(E_NOT_FOUND, "先调 search_teams(keyword=...) 确认两队都存在于本数据源再重试",
                         what, f"{label} team_id={original} 在本数据源不存在",
                         "用 search_teams 检索；查不到的队如实说明未收录，禁止编造交锋")
    played = wins_a = draws = wins_b = goals_a = goals_b = 0
    for row in seasons:
        games = int(row.get("games_played") or 0)
        played += games
        # h2h 行以 team_home_id 为主队视角，需要按 team_a 的方位归并
        a_is_home = str(row.get("team_home_id")) == str(short_a)
        hw, aw = int(row.get("home_wins") or 0), int(row.get("away_wins") or 0)
        gh, ga = int(row.get("goals_home") or 0), int(row.get("goals_away") or 0)
        wins_a += hw if a_is_home else aw
        wins_b += aw if a_is_home else hw
        draws += int(row.get("draws") or 0)
        goals_a += gh if a_is_home else ga
        goals_b += ga if a_is_home else gh
    data = {
        "team_a": {"team_id": _pub(short_a), "name": names[short_a]["name"],
                   "name_zh": names[short_a].get("name_zh")},
        "team_b": {"team_id": _pub(short_b), "name": names[short_b]["name"],
                   "name_zh": names[short_b].get("name_zh")},
        "summary": {"played": played, "team_a_wins": wins_a, "draws": draws,
                    "team_b_wins": wins_b, "goals_a": goals_a, "goals_b": goals_b},
        "fixtures": [_row_summary(r) for r in rows],
        "seasons": [{**row, "team_home_id": _pub(row.get("team_home_id")),
                     "team_away_id": _pub(row.get("team_away_id")),
                     "last_fixture_id": _pub(row.get("last_fixture_id"))} for row in seasons],
    }
    return _ok(data, what, missing, alternative,
               status="full" if (played or rows) else "empty",
               reason="" if (played or rows) else
               f"演示数据包里没有这两队（{_pub(short_a)} 与 {_pub(short_b)}）的交锋记录"
               f"（可能近年未交手，或{_DEMO_SCOPE}）",
               extra=f"交锋 {played} 场")


# --- 可选工具：伤停 ----------------------------------------------------------------
def _injury_ext_team_ids(team_id: Any) -> list[str]:
    """canonical team_id → 演示伤停外部标识列表（映射缺失返回空列表）。"""
    rows = _query(
        "SELECT source_id FROM abv2_external_id_map"
        " WHERE entity_type = 'team' AND LOWER(source_name) = 'demo_ext' AND canonical_id = %s",
        (team_id,))
    return [str(r["source_id"]) for r in rows if r["source_id"]]


@mcp.tool
def get_team_injuries(team_id: str) -> dict:
    """查询球队最新快照的伤停/停赛名单（按 sync_date 取最新一天）。

    给什么：`data.matched`（是否关联到伤停源）、`data.sync_date`（快照日期）、`data.count`、
    `data.injuries[]`（player_name / injury_type_id / injury_type / expected_return / is_doubtful）。
    何时会缺：`matched=False` 表示该队没有可关联的伤停映射（数据缺失，**不是"无伤停"**）；
    `matched=True` 且 injuries 为空才是最新快照没有记录；
    `injury_type_id` 是原始分类编号，源侧没给伤名时不要自行翻译成具体伤名。
    缺了改用：如实写"伤停暂无"并说明原因，禁止凭印象补某球员伤停。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = ("最新快照伤停名单 data（matched / sync_date / count / injuries[] 的 player_name / "
            "injury_type_id / expected_return / is_doubtful）")
    missing = ("matched=False 表示该队没有可关联的伤停映射（数据缺失 ≠ 无伤停）；matched=True 且 count=0 表示当前快照无伤停")
    alternative = "都没有就如实写「伤停暂无」，禁止凭印象补球员"
    try:
        short = _strip(team_id, "球队")
        fm_ids = _injury_ext_team_ids(short)
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"team_id 需为带前缀的字符串，如 {PREFIX}1001；{exc}",
                     what, "参数不合法", alternative)
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    if not fm_ids:
        return _ok(
            {"team_id": _pub(short), "matched": False, "sync_date": None, "count": 0, "injuries": [],
             "note": "该球队在 external_id_map 中没有伤停源映射，伤停数据无法关联（数据缺失）"},
            what, missing, alternative, status="empty",
            reason="该队没有可关联的伤停映射，属数据缺失（不等于无伤停）")
    try:
        ph = ",".join(["%s"] * len(fm_ids))
        latest = _query(
            f"SELECT MAX(sync_date) AS d FROM abv2_team_injuries WHERE ext_team_id IN ({ph})",
            tuple(fm_ids))
        sync_date = latest[0]["d"] if latest else None
        rows = [] if not sync_date else _query(
            f"""SELECT player_name, injury_type_id, injury_type, expected_return, is_doubtful
                FROM abv2_team_injuries
                WHERE ext_team_id IN ({ph}) AND sync_date = %s
                ORDER BY player_name""",
            tuple(fm_ids) + (sync_date,))
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    return _ok(
        {"team_id": _pub(short), "matched": True, "sync_date": sync_date,
         "count": len(rows), "injuries": rows, "source": "team_injuries（虚构演示快照）"},
        what, missing, alternative,
        status="full" if rows else "empty",
        reason="" if rows else f"最新快照 {sync_date or '（无）'} 里没有该队伤停记录",
        extra=f"{len(rows)} 条（快照 {sync_date or '无'}）")


# --- 可选工具：名单 ----------------------------------------------------------------
@mcp.tool
def get_team_squad(team_id: str, limit: int = 60) -> dict:
    """查询球队当前名单（team_squads，JSON 数组原样解析）。

    给什么：`data.found`、`data.updated_at`、`data.count`、`data.players[]`
    （id / name / age / number / position）。
    何时会缺：`found=False` 表示该队没有名单快照（数据缺失，不等于"没有球员"）；
    名单≠首发，官方首发要到赛前约 1 小时才公布；演示源含 16 支虚构队名单快照。
    缺了改用：名单缺失如实写"暂无名单"，不要自行罗列球员。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = ("球队名单 data（found / updated_at / count / players[] 的 id / name / age / "
            "number / position）")
    missing = "found=False 表示没有名单快照（数据缺失 ≠ 没有球员）；名单≠首发"
    alternative = "缺失如实写「暂无名单」，不要自行罗列球员"
    try:
        short = _strip(team_id, "球队")
        rows = _query("SELECT squad_json, updated_at FROM abv2_team_squads WHERE team_id = %s", (short,))
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"team_id 需为带前缀的字符串，如 {PREFIX}1001；{exc}",
                     what, "参数不合法", alternative)
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    if not rows or not rows[0].get("squad_json"):
        return _ok({"team_id": _pub(short), "found": False, "count": 0, "players": [],
                    "note": "该球队暂无名单快照（数据缺失）"},
                   what, missing, alternative, status="empty",
                   reason="该队没有名单快照（数据缺失，不等于没有球员）")
    try:
        players = json.loads(rows[0]["squad_json"])
    except (TypeError, ValueError):
        players = None
    if not isinstance(players, list):
        return _ok({"team_id": _pub(short), "found": False, "count": 0, "players": [],
                    "note": "名单快照解析失败（数据异常），请勿据此判断阵容"},
                   what, missing, alternative, status="empty",
                   reason="名单快照 JSON 解析失败（数据异常），不可据此判断阵容")
    trimmed = [{"id": p.get("id"), "name": p.get("name"), "age": p.get("age"),
                "number": p.get("number"), "position": p.get("position")}
               for p in players if isinstance(p, dict)]
    cap = 200
    eff = max(1, min(int(limit or 60), cap))
    return _ok({"team_id": _pub(short), "found": True, "updated_at": rows[0].get("updated_at"),
                "count": len(trimmed), "players": trimmed[:eff], "source": "team_squads"},
               what, missing, alternative,
               status="full" if trimmed else "empty",
               reason="" if trimmed else "名单快照存在但没有球员记录",
               extra=f"{len(trimmed)} 名球员")


# --- 可选工具：指数快照 -------------------------------------------------------------
@mcp.tool
def get_fixture_odds(fixture_id: str, market: Optional[str] = None, limit: int = 60) -> dict:
    """查询单场比赛的当前市场参考值快照（fixture_odds，多机构）。

    给什么：`data.count`、`data.odds[]`（bookmaker_name / market / selection / odd_value /
    provider_update_ts / last_update）、`data.last_update`。
    何时会缺：`data.count=0` 表示该场在当前数据源没有市场参考值记录（数据缺失，不能读成"市场参考值不动"）；
    指定 market 而该市场没有记录时会返回 0 条。
    缺了改用：先看 get_odds_movements 有没有变动记录；两者都空就写"暂无市场参考值"，
    禁止编造市场参考值；研判只写"研判倾向"。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 300
    eff = max(1, min(int(limit or 60), cap))
    what = ("单场市场参考值快照 data（count / odds[] 的 bookmaker_name / market / selection / "
            "odd_value / last_update，以及 data.last_update）")
    missing = ("count=0 表示该场在当前数据源没有市场参考值记录（缺失 ≠ 未变化）；"
               "指定未收录市场会返回 0 条")
    alternative = "先看 get_odds_movements 有无变动记录；都为空就写「暂无市场参考值」，禁止编造"
    try:
        short = _strip(fixture_id, "比赛")
        sql = ("SELECT bookmaker_name, market, selection, odd_value, provider_update_ts, last_update"
               " FROM abv2_fixture_odds WHERE fixture_id = %s")
        params: list[Any] = [short]
        if (market or "").strip():
            sql += " AND market = %s"
            params.append(str(market).strip())
        sql += " ORDER BY market, bookmaker_name, selection LIMIT %s"
        params.append(eff)
        rows = _query(sql, tuple(params))
        latest = _query("SELECT MAX(last_update) AS t FROM abv2_fixture_odds WHERE fixture_id = %s",
                        (short,))
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"fixture_id 需为带前缀的字符串，如 {PREFIX}10001；{exc}",
                     what, "参数不合法", alternative)
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    which = "该市场" if (market or "").strip() else "任何"
    data = {"fixture_id": _pub(short), "market": market or "全部", "count": len(rows),
            "odds": rows, "last_update": latest[0]["t"] if latest else None,
            "source": "fixture_odds"}
    return _ok(data, what, missing, alternative,
               status="full" if rows else "empty",
               reason="" if rows else (
                   f"该场在演示数据包没有{which}市场参考值记录（缺失不等于未变化）"),
               extra=f"{len(rows)} 条")


# --- 可选工具：市场参考值变动 -------------------------------------------------------
@mcp.tool
def get_odds_movements(fixture_id: str, market_type: Optional[str] = None,
                       limit: int = 60) -> dict:
    """查询单场比赛的市场参考值变动记录（odds_movements，按时间倒序）。

    给什么：`data.count`、`data.movements[]`（market_type / event_type / old_val / new_val /
    velocity / change_time / description）。
    何时会缺：`count=0` 只说明该场没有变动记录，**不能推断市场参考值没有变化**；`old_val='None'`
    表示无前值，`velocity=None` 只表示没有速率数值。
    缺了改用：用 get_fixture_odds 取当前快照交叉看；两者都空就如实说明"无记录"，
    禁止用"市场异动"编故事。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 300
    eff = max(1, min(int(limit or 60), cap))
    what = ("市场参考值变动记录 data（count / movements[] 的 market_type / event_type / old_val / "
            "new_val / velocity / change_time / description）")
    missing = "count=0 只表示无记录，不能推断未变化；velocity=None 不是 0"
    alternative = "用 get_fixture_odds 取当前快照交叉看；两者都空就如实说明「无记录」"
    try:
        short = _strip(fixture_id, "比赛")
        sql = ("SELECT market_type, event_type, old_val, new_val, velocity, change_time, description"
               " FROM abv2_odds_movements WHERE fixture_id = %s")
        params: list[Any] = [short]
        if (market_type or "").strip():
            sql += " AND market_type = %s"
            params.append(str(market_type).strip())
        sql += " ORDER BY change_time DESC LIMIT %s"
        params.append(eff)
        rows = _query(sql, tuple(params))
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"fixture_id 需为带前缀的字符串，如 {PREFIX}10001；{exc}",
                     what, "参数不合法", alternative)
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    data = {"fixture_id": _pub(short), "market_type": market_type or "全部",
            "count": len(rows), "movements": rows, "source": "odds_movements"}
    return _ok(data, what, missing, alternative,
               status="full" if rows else "empty",
               reason="" if rows else "该场没有指数变动记录（无记录 ≠ 指数未变化）",
               extra=f"{len(rows)} 条")


# --- 可选工具：标准数据包（qxc.matchpack.v1） ---------------------------------------
#
# 从演示数据包组装一份「赛前视角」的标准数据包：只用开球时刻之前可得的数据，
# 本场比分只放在 postmatch（供赛后复盘），绝不进赛前字段。
# 演示包的口径边界（xG 无来源、无伤停快照、无事件级技术统计、名单快照晚于本场）
# 一律置 null 并写进 pack_meta.missing / notes，不用 0 或空串冒充。
PACK_SPEC = "qxc.matchpack.v1"
PACK_FIELDS = (
    "title", "fixture_id", "league_id", "season_year", "kickoff", "venue_name", "round",
    "home_team_id", "away_team_id", "home_name", "away_name", "league_name",
    "lottery_id", "data_source_type", "source_meta",
    "home_xg", "home_xga", "away_xg", "away_xga",
    "home_xg_per_game", "home_xga_per_game", "away_xg_per_game", "away_xga_per_game",
    "home_xg_matches_played", "away_xg_matches_played",
    "season_fallback_warning", "xg_status",
    "home_form", "away_form", "home_form_weighted", "away_form_weighted",
    "h2h", "h2h_multi", "h2h_ext", "h2h_ext_note", "h2h_lastn", "h2h_lastn_list",
    "h2h_lastn_list_norm", "h2h_lastn_ctx",
    "home_stats", "away_stats", "home_stats_all", "away_stats_all",
    "home_stats_detailed", "away_stats_detailed",
    "home_stats_detailed_all", "away_stats_detailed_all",
    "odds", "odds_opening_list", "weather",
    "home_coach", "away_coach", "home_injuries", "away_injuries",
    "home_future", "away_future", "home_standings", "away_standings", "referee",
    "home_team_squad", "away_team_squad", "home_lineup", "away_lineup",
    "home_injury_priority_checks", "away_injury_priority_checks", "injury_status_meta",
    "rest_analysis", "coach_analysis", "calculated_metrics",
    "odds_analysis", "market_insights", "ou_insights", "lottery_info",
    "postmatch",
)
PACK_FORM_LIMIT = 10      # 近况取开球前最近 N 场（与字段说明文档一致）
PACK_H2H_LASTN = 10       # 交锋近 N 场汇总
PACK_FUTURE_LIMIT = 3     # 开球后最近 N 场赛程
_PACK_TZ = timezone(timedelta(hours=8))
_PACK_TECH_FIELDS = (
    "shots_pg", "shots_on_target_pg", "possession_pct", "corners_pg", "fouls_pg",
    "yellow_cards_pg", "red_cards_pg", "shots_on_target_ratio_pct", "passes_accuracy_pct",
    "shots_off_target_pg", "blocked_shots_pg", "shots_inside_box_pg",
    "shots_outside_box_pg", "offsides_pg", "saves_pg", "passes_pg", "yellow_cards_total",
)


def _bj(ts: Any, fmt: str = "%Y-%m-%d %H:%M:%S") -> Optional[str]:
    """epoch 秒 → 北京时间文本（无值返回 None）。"""
    try:
        stamp = int(ts)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(stamp, _PACK_TZ).strftime(fmt)


def _pack_blank() -> dict:
    """标准数据包的空白骨架（顶层键齐全，值全为 None）。"""
    return {key: None for key in PACK_FIELDS}


def _pack_row(raw: dict) -> dict:
    """一行 fixtures → 数据包内部用的紧凑结构（保留原始数值 ID，便于按联赛/赛季过滤）。"""
    return {
        "fixture_id": raw.get("fixture_id"),
        "league_id": raw.get("league_id"),
        "league_name": raw.get("league_zh") or raw.get("league_name"),
        "season_year": raw.get("season_year"),
        "round": raw.get("round"),
        "timestamp": raw.get("timestamp"),
        "status_short": raw.get("status_short"),
        "referee": raw.get("referee"),
        "venue_name": raw.get("venue_name"),
        "home_team_id": raw.get("home_team_id"),
        "home_name": raw.get("home_zh") or raw.get("home_name"),
        "away_team_id": raw.get("away_team_id"),
        "away_name": raw.get("away_zh") or raw.get("away_name"),
        "home_goals": raw.get("home_goals"),
        "away_goals": raw.get("away_goals"),
        "halftime_home": raw.get("halftime_home"),
        "halftime_away": raw.get("halftime_away"),
        "cn_lottery_code": raw.get("cn_lottery_code"),
        "lottery_type": raw.get("lottery_type"),
        "weather_json": raw.get("weather_json"),
    }


def _pack_team_rows(team_short: Any, kickoff_ts: Optional[int], *, before: bool = True,
                    limit: int = 400) -> list[dict]:
    """某队开球前（或开球后）的赛程行（已完赛优先按时间排序；开球后含未开赛）。"""
    sql = _FIXTURE_SELECT + " WHERE (f.home_team_id = %s OR f.away_team_id = %s)"
    params: list[Any] = [team_short, team_short]
    if kickoff_ts is not None:
        sql += " AND f.timestamp < %s" if before else " AND f.timestamp > %s"
        params.append(kickoff_ts)
    sql += " ORDER BY f.timestamp DESC LIMIT %s" if before else " ORDER BY f.timestamp ASC LIMIT %s"
    params.append(limit)
    return [_pack_row(r) for r in _query(sql, tuple(params))]


def _pack_entry(row: dict, team_short: Any) -> Optional[dict]:
    """一行赛程 → 近况/交锋条目（视角为给定球队；未完赛或缺比分返回 None）。"""
    if str(row.get("status_short") or "").upper() != "FT":
        return None
    home, away = row.get("home_goals"), row.get("away_goals")
    if home is None or away is None:
        return None
    if str(row.get("home_team_id")) == str(team_short):
        is_home, opponent, opponent_name = True, row.get("away_team_id"), row.get("away_name")
        gf, ga = int(home), int(away)
    elif str(row.get("away_team_id")) == str(team_short):
        is_home, opponent, opponent_name = False, row.get("home_team_id"), row.get("home_name")
        gf, ga = int(away), int(home)
    else:
        return None
    result = "W" if gf > ga else ("D" if gf == ga else "L")
    return {
        "fixture_id": _pub(row.get("fixture_id")),
        "opponent_id": _pub(opponent),
        "is_home": is_home,
        "goals_for": gf,
        "goals_against": ga,
        "result": result,
        "timestamp": row.get("timestamp"),
        "league_name": row.get("league_name"),
        "xg_for": None, "xg_against": None, "xgot_for": None, "xgot_against": None,
        "big_chance_for": None, "big_chance_against": None,
        "big_chance_missed_for": None, "big_chance_missed_against": None,
        "opponent_name": opponent_name,
        "time": _bj(row.get("timestamp"), "%Y-%m-%d %H:%M"),
        "date": _bj(row.get("timestamp"), "%Y-%m-%d %H:%M"),
        "opponent_rank": None,   # 名次在 _pack_standings 里补
        "rank_weight": None,     # 主项目的排名权重算法不在本项目口径内，留空
    }


def _pack_stats(entries: list[dict]) -> Optional[dict]:
    """近况条目 → 统计块（场次/胜平负/进失球/场均；技术统计子项演示包没有，置 null）。"""
    rows = [e for e in (entries or []) if isinstance(e, dict)]
    if not rows:
        return None
    wins = sum(1 for e in rows if e["result"] == "W")
    draws = sum(1 for e in rows if e["result"] == "D")
    losses = sum(1 for e in rows if e["result"] == "L")
    gf = sum(int(e["goals_for"]) for e in rows)
    ga = sum(int(e["goals_against"]) for e in rows)
    block: dict[str, Any] = {
        "matches": len(rows), "wins": wins, "draws": draws, "losses": losses,
        "gf": gf, "ga": ga,
        "avg_gf": round(gf / len(rows), 2), "avg_ga": round(ga / len(rows), 2),
    }
    for key in _PACK_TECH_FIELDS:
        block[key] = None
    return block


def _pack_detailed(entries: list[dict], team_short: Any, league_name: Optional[str]) -> Optional[dict]:
    """近况条目 → 明细块的可算子集（主客场拆分、进球分布、零封、最大比分、连续战绩）。

    分钟分布、牌点、阵型等需要事件级数据，演示包不提供，一律置 null。
    """
    rows = [e for e in (entries or []) if isinstance(e, dict)]
    if not rows:
        return None
    home_rows = [e for e in rows if e["is_home"]]
    away_rows = [e for e in rows if not e["is_home"]]

    def count(subset: list[dict], result: str) -> int:
        return sum(1 for e in subset if e["result"] == result)

    def goals(subset: list[dict], key: str) -> int:
        return sum(int(e[key]) for e in subset)

    wins = [e for e in rows if e["result"] == "W"]
    loses = [e for e in rows if e["result"] == "L"]
    best_win = max(wins, key=lambda e: e["goals_for"] - e["goals_against"], default=None)
    worst_lose = max(loses, key=lambda e: e["goals_against"] - e["goals_for"], default=None)
    streak, streak_kind = 0, None
    for entry in rows:  # 已是时间倒序
        if streak_kind is None:
            streak_kind, streak = entry["result"], 1
        elif entry["result"] == streak_kind:
            streak += 1
        else:
            break
    return {
        "league": {"name": league_name},
        "team": {"team_id": _pub(team_short)},
        "form": "".join(e["result"] for e in rows),
        "fixtures": {
            "played": {"home": len(home_rows), "away": len(away_rows), "total": len(rows)},
            "wins": {"home": count(home_rows, "W"), "away": count(away_rows, "W"), "total": len(wins)},
            "draws": {"home": count(home_rows, "D"), "away": count(away_rows, "D"),
                      "total": count(rows, "D")},
            "loses": {"home": count(home_rows, "L"), "away": count(away_rows, "L"), "total": len(loses)},
        },
        "goals": {
            "for": {"total": {"home": goals(home_rows, "goals_for"),
                              "away": goals(away_rows, "goals_for"),
                              "total": goals(rows, "goals_for")},
                    "average": {"home": round(goals(home_rows, "goals_for") / len(home_rows), 2)
                                if home_rows else None,
                                "away": round(goals(away_rows, "goals_for") / len(away_rows), 2)
                                if away_rows else None,
                                "total": round(goals(rows, "goals_for") / len(rows), 2)},
                    "minute": None, "under_over": None},
            "against": {"total": {"home": goals(home_rows, "goals_against"),
                                  "away": goals(away_rows, "goals_against"),
                                  "total": goals(rows, "goals_against")},
                        "average": {"home": round(goals(home_rows, "goals_against") / len(home_rows), 2)
                                    if home_rows else None,
                                    "away": round(goals(away_rows, "goals_against") / len(away_rows), 2)
                                    if away_rows else None,
                                    "total": round(goals(rows, "goals_against") / len(rows), 2)},
                        "minute": None, "under_over": None},
        },
        "biggest": {
            "streak": {"current": streak, "kind": streak_kind},
            "wins": {"best": f"{best_win['goals_for']}-{best_win['goals_against']}" if best_win else None},
            "loses": {"worst": f"{worst_lose['goals_for']}-{worst_lose['goals_against']}"
                               if worst_lose else None},
        },
        "clean_sheet": {"home": sum(1 for e in home_rows if e["goals_against"] == 0),
                        "away": sum(1 for e in away_rows if e["goals_against"] == 0),
                        "total": sum(1 for e in rows if e["goals_against"] == 0)},
        "failed_to_score": {"home": sum(1 for e in home_rows if e["goals_for"] == 0),
                            "away": sum(1 for e in away_rows if e["goals_for"] == 0),
                            "total": sum(1 for e in rows if e["goals_for"] == 0)},
        "penalty": None, "lineups": None, "cards": None,
    }


def _pack_h2h(rows: list[dict], home_short: Any, away_short: Any) -> dict:
    """交锋逐场 → (h2h / h2h_ext / h2h_lastn / h2h_lastn_list / h2h_lastn_ctx)。

    视角固定为本场主客队：home_wins 是本场主队的胜场，goals_home 是本场主队的进球。
    """
    games: list[dict] = []
    for row in rows or []:
        entry = _pack_entry(row, home_short)
        if entry is None:
            continue
        games.append({
            "fixture_id": entry["fixture_id"],
            "opponent_id": entry["opponent_id"],
            "league_id": _pub(row.get("league_id")),
            "is_home": entry["is_home"],
            "time": entry["time"],
            "date": entry["date"],
            "timestamp": entry["timestamp"],
            "league_name": row.get("league_name"),
            "goals_for": entry["goals_for"],
            "goals_against": entry["goals_against"],
            "result": entry["result"],
        })
    games.sort(key=lambda g: g.get("timestamp") or 0, reverse=True)

    def aggregate(subset: list[dict], with_rates: bool) -> dict:
        played = len(subset)
        wins = sum(1 for g in subset if g["result"] == "W")
        draws = sum(1 for g in subset if g["result"] == "D")
        losses = sum(1 for g in subset if g["result"] == "L")
        gh = sum(g["goals_for"] for g in subset)
        ga = sum(g["goals_against"] for g in subset)
        btts = sum(1 for g in subset if g["goals_for"] > 0 and g["goals_against"] > 0)
        over25 = sum(1 for g in subset if g["goals_for"] + g["goals_against"] > 2.5)
        block: dict[str, Any] = {
            "games_played": played, "home_wins": wins, "away_wins": losses, "draws": draws,
            "goals_home": gh, "goals_away": ga,
        }
        if with_rates:
            block.update({"avg_goals_total": round((gh + ga) / played, 2) if played else None,
                          "btts_count": btts,
                          "btts_rate": round(btts / played * 100, 1) if played else None,
                          "over25_count": over25,
                          "over25_rate": round(over25 / played * 100, 1) if played else None,
                          "avg_corners_total": None, "avg_cards_total": None})
        else:
            block.update({"avg_goals_total": round((gh + ga) / played, 2) if played else None,
                          "btts_count": btts,
                          "btts_rate": round(btts / played * 100, 1) if played else None,
                          "over25_count": over25,
                          "over25_rate": round(over25 / played * 100, 1) if played else None})
        return block

    return {
        "h2h": aggregate(games, with_rates=False),
        "h2h_ext": aggregate(games, with_rates=True),
        "h2h_ext_note": "按演示包已完赛交锋逐场汇算（只含开球时刻之前的比赛）；"
                        "场均角球/牌数需事件级数据，本数据源未提供",
        "h2h_lastn": aggregate(games[:PACK_H2H_LASTN], with_rates=False),
        "h2h_lastn_list": games[:PACK_H2H_LASTN],
        "h2h_lastn_ctx": {"n": PACK_H2H_LASTN},
    }


def _pack_standings(league_short: Any, season_year: Any,
                    kickoff_ts: Optional[int]) -> tuple[dict, str]:
    """积分榜：优先 open_standings 表的同赛季数据，没有就按同联赛同赛季赛程推算。

    Returns:
        ({team_short_str: 榜行}, 来源说明)；两种来源都拿不到时返回 ({}, 原因)。
    """
    rows = _query(
        """SELECT rank, team_id, points, matches_played, wins, draws, losses,
                  goals_for, goals_against, goals_diff
           FROM abv2_open_standings WHERE league_id = %s AND season = %s""",
        (league_short, str(season_year)))
    if rows:
        table = {str(r["team_id"]): {"rank": r.get("rank"), "points": r.get("points"),
                                    "goals_diff": r.get("goals_diff"), "form": None,
                                    "played": r.get("matches_played"), "wins": r.get("wins"),
                                    "draws": r.get("draws"), "losses": r.get("losses"),
                                    "goals_for": r.get("goals_for"),
                                    "goals_against": r.get("goals_against")} for r in rows}
        return table, "open_standings（开放平台免费接口，按赛季终榜）"
    if kickoff_ts is None:
        return {}, "该赛季没有积分榜表且开球时刻缺失，无法推算"
    rows = _query(
        """SELECT home_team_id, away_team_id, home_goals, away_goals
           FROM abv2_fixtures
           WHERE league_id = %s AND season_year = %s AND status_short = 'FT'
             AND timestamp < %s AND home_goals IS NOT NULL AND away_goals IS NOT NULL""",
        (league_short, season_year, kickoff_ts))
    table: dict[str, dict] = {}
    for row in rows:
        for side, gf, ga in (("home_team_id", int(row["home_goals"]), int(row["away_goals"])),
                             ("away_team_id", int(row["away_goals"]), int(row["home_goals"]))):
            key = str(row[side])
            item = table.setdefault(key, {"played": 0, "wins": 0, "draws": 0, "losses": 0,
                                          "gf": 0, "ga": 0})
            item["played"] += 1
            item["gf"] += gf
            item["ga"] += ga
            if gf > ga:
                item["wins"] += 1
            elif gf == ga:
                item["draws"] += 1
            else:
                item["losses"] += 1
    if not table:
        return {}, "该赛季既没有积分榜表，也没有完赛记录可推算"
    ordered = sorted(table.items(), key=lambda kv: (-(kv[1]["wins"] * 3 + kv[1]["draws"]),
                                                    -(kv[1]["gf"] - kv[1]["ga"]),
                                                    -kv[1]["gf"], kv[0]))
    out = {key: {"rank": idx, "points": item["wins"] * 3 + item["draws"],
                 "goals_diff": item["gf"] - item["ga"], "form": None,
                 "played": item["played"], "wins": item["wins"], "draws": item["draws"],
                 "losses": item["losses"], "goals_for": item["gf"],
                 "goals_against": item["ga"]}
           for idx, (key, item) in enumerate(ordered, start=1)}
    return out, "按同联赛同赛季开球前赛程推算（演示包 open_standings 不含该赛季）"


def _pack_weather(text: Any) -> Optional[dict]:
    """fixtures.weather_json → weather 块（无值/解析失败返回 None）。"""
    raw = text
    if isinstance(raw, str):
        if not raw.strip():
            return None
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict) or not raw:
        return None
    block = {"time": raw.get("time") or raw.get("date"),
             "temp_celsius": raw.get("temp_celsius", raw.get("temp")),
             "precip_pct": raw.get("precip_pct", raw.get("precipitation")),
             "wind_speed": raw.get("wind_speed", raw.get("wind"))}
    return block if any(v is not None for v in block.values()) else None


def _pack_squad(team_short: Any, kickoff_ts: Optional[int]) -> tuple[Optional[dict], str]:
    """球队名单块：快照时间晚于开球时刻时不采用（那是赛后名单，属未来信息）。

    Returns:
        (名单块或 None, 说明)。
    """
    rows = _query("SELECT squad_json, updated_at FROM abv2_team_squads WHERE team_id = %s", (team_short,))
    if not rows or not rows[0].get("squad_json"):
        return None, "该队没有名单快照"
    updated = str(rows[0].get("updated_at") or "")
    try:
        if kickoff_ts is not None and updated:
            snapshot_ts = int(datetime.strptime(updated[:19], "%Y-%m-%d %H:%M:%S")
                              .replace(tzinfo=_PACK_TZ).timestamp())
            if snapshot_ts > kickoff_ts:
                return None, f"名单快照时间 {updated} 晚于开球时刻，赛前视角不采用"
    except ValueError:
        pass
    try:
        players = json.loads(rows[0]["squad_json"])
    except (TypeError, ValueError):
        return None, "名单快照 JSON 解析失败"
    if not isinstance(players, list) or not players:
        return None, "名单快照里没有球员记录"
    groups: dict[str, list[str]] = {}
    for player in players:
        if not isinstance(player, dict) or not player.get("name"):
            continue
        position = str(player.get("position") or "其他")
        number = player.get("number")
        groups.setdefault(position, []).append(
            f"{player['name']}({number})" if number else str(player["name"]))
    if not groups:
        return None, "名单快照里没有可用球员记录"
    return ({"full_list": "; ".join(f"{pos}: {', '.join(names)}" for pos, names in groups.items()),
             "manager": None,
             "player_count": sum(len(v) for v in groups.values()),
             "squad_data_as_of": updated or None,
             "ratings": None, "predicted_lineup": None, "injuries_summary": None},
            f"名单快照 {updated}")


def _before_kickoff(text: Any, kickoff_ts: Optional[int]) -> bool:
    """源侧时间文本是否早于开球时刻（解析不出来时返回 True：无法判定就不擅自丢弃）。"""
    if kickoff_ts is None or not str(text or "").strip():
        return True
    try:
        stamp = datetime.strptime(str(text)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=_PACK_TZ)
    except ValueError:
        return True
    return int(stamp.timestamp()) < int(kickoff_ts)


def _pack_finalize(pack: dict, notes: list[str]) -> dict:
    """补齐标准字段、补 pack_meta（缺失清单由本函数统一算，不依赖调用方）。"""
    out: dict[str, Any] = {}
    for key in PACK_FIELDS:
        out[key] = pack.get(key)
    for key, value in (pack or {}).items():
        if key not in out and key != "pack_meta":
            out[key] = value
    missing = [key for key in PACK_FIELDS if out.get(key) is None]
    out["pack_meta"] = {
        "spec": PACK_SPEC,
        "source": SOURCE,
        "source_plugin": "builtin-demo",
        "fixture_id": out.get("fixture_id"),
        "built_at": datetime.now(_PACK_TZ).replace(microsecond=0).isoformat(),
        "is_full_pack": False,
        "missing": missing,
        "notes": [text for text in (notes or []) if str(text or "").strip()],
    }
    return out


@mcp.tool
def get_match_pack(fixture_id: str) -> dict:
    """从演示数据包组装单场标准数据包（qxc.matchpack.v1，赛前视角，只用开球前可得数据）。

    给什么：`data` 是标准数据包，顶层字段固定（title / fixture_id / kickoff / home_form /
    away_form / h2h* / home_stats* / odds_opening_list / rest_analysis / home_future /
    home_standings / home_injuries / away_injuries / postmatch / custom_fields 等），
    缺失字段为 null 且列在 `pack_meta.missing`，`pack_meta` 另含 spec / source /
    fixture_id / built_at / is_full_pack / notes；实体 ID 一律带 demo: 前缀；
    **赛前字段只含开球时刻之前的比赛**，本场比分只出现在 `postmatch`。
    何时会缺：fixture_id 不存在返回 `ENTITY_NOT_FOUND`；裸 ID 或别的源前缀返回 `INVALID_ARGUMENT`；
    演示包**不含单场赛前 xG 高级指标、事件级技术统计、教练档案与预测首发**，这些字段恒为 null；
    名单快照晚于开球时刻时不采用（赛后名单属未来信息）。
    缺了改用：要实时赛程或更完整赛前事件数据请启用「球小策云端」或导入本地扩展表；
    要核对某个块用 get_fixture / get_team_recent_fixtures / get_h2h / get_fixture_odds / get_team_injuries；
    缺块一律写「暂无」，禁止凭训练知识补全。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = ("标准数据包 data（pack_meta.spec=qxc.matchpack.v1；title / kickoff / home_form / "
            "away_form / h2h / h2h_lastn / home_stats / away_stats / home_standings / "
            "rest_analysis / home_injuries / away_injuries / postmatch / custom_fields 等）")
    missing = ("演示包不含单场 xG 高级指标、事件级技术统计、教练与预测首发；"
               f"{_DEMO_SCOPE}")
    alternative = ("要实时赛事请启用「球小策云端」；核对数据块用 get_fixture / "
                   "get_team_recent_fixtures / get_h2h / get_fixture_odds / get_team_injuries")
    try:
        short = _strip(fixture_id, "比赛")
        raw_rows = _query(_FIXTURE_SELECT + " WHERE f.fixture_id = %s", (short,))
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"fixture_id 需为带前缀的字符串，如 {PREFIX}10001；{exc}",
                     what, "参数不合法", alternative)
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    if not raw_rows:
        return _fail(E_NOT_FOUND,
                     "用 list_fixtures(date=比赛日期) 或 get_team_recent_fixtures(team_id) "
                     "查到真实 fixture_id 后重试",
                     what, f"演示数据包里没有 fixture_id={fixture_id} 的比赛（{_DEMO_SCOPE}）",
                     alternative, extra="该 id 在当前数据源不存在")
    fx = _pack_row(raw_rows[0])
    kickoff_ts = int(fx["timestamp"]) if fx.get("timestamp") else None
    notes: list[str] = [f"数据源 {SOURCE}：{_DEMO_SCOPE}"]
    pack = _pack_blank()

    home_short, away_short = fx.get("home_team_id"), fx.get("away_team_id")
    league_short, season_year = fx.get("league_id"), fx.get("season_year")
    home_name, away_name = fx.get("home_name"), fx.get("away_name")
    pack.update({
        "title": f"赛前分析：{home_name or '主队'} vs {away_name or '客队'}",
        "fixture_id": _pub(fx.get("fixture_id")),
        "league_id": _pub(league_short),
        "season_year": season_year,
        "kickoff": _bj(kickoff_ts),
        "venue_name": fx.get("venue_name"),
        "round": fx.get("round"),
        "home_team_id": _pub(home_short),
        "away_team_id": _pub(away_short),
        "home_name": home_name,
        "away_name": away_name,
        "league_name": fx.get("league_name"),
        "lottery_id": (fx.get("cn_lottery_code") or None),
        "data_source_type": SOURCE,
        "source_meta": (f"来源：内置演示数据源 builtin-demo（赛前视角，只用开球时刻 {_bj(kickoff_ts)} "
                        f"之前的数据） 更新时间：{_bj(datetime.now(_PACK_TZ).timestamp())}"),
        "referee": fx.get("referee"),
        "custom_fields": _parse_custom_fields(raw_rows[0].get("custom_fields")),
    })

    # ---- 近况 / 赛季统计（开球前已完赛） ----
    try:
        home_rows = _pack_team_rows(home_short, kickoff_ts, before=True)
        away_rows = _pack_team_rows(away_short, kickoff_ts, before=True)
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    standings, standings_note = _pack_standings(league_short, season_year, kickoff_ts)
    form_sides = {"home": (home_short, home_rows), "away": (away_short, away_rows)}
    league_entries: dict[str, list[dict]] = {}
    all_entries: dict[str, list[dict]] = {}
    for side, (team_short, rows) in form_sides.items():
        all_entries[side] = [e for e in (_pack_entry(r, team_short) for r in rows) if e]
        league_entries[side] = [
            e for e, row in ((_pack_entry(r, team_short), r) for r in rows)
            if e and str(row.get("league_id")) == str(league_short)
            and str(row.get("season_year")) == str(season_year)]
        for entry in league_entries[side]:
            entry["league_name"] = fx.get("league_name")
        form = all_entries[side][:PACK_FORM_LIMIT]
        for entry in form:
            rank_row = standings.get(str(entry["opponent_id"] or "").replace(PREFIX, ""))
            if rank_row:
                entry["opponent_rank"] = rank_row.get("rank")
        pack[f"{side}_form"] = form or None
        pack[f"{side}_stats"] = _pack_stats(league_entries[side])
        pack[f"{side}_stats_all"] = _pack_stats(all_entries[side])
        pack[f"{side}_stats_detailed"] = _pack_detailed(league_entries[side], team_short,
                                                        fx.get("league_name"))
        pack[f"{side}_stats_detailed_all"] = _pack_detailed(all_entries[side], team_short, None)
        if not form:
            notes.append(f"{side}_form 为空：该队开球前没有已完赛记录")
        if pack[f"{side}_stats"] is None:
            notes.append(f"{side}_stats 为空：该队本赛季该联赛开球前没有已完赛记录")

    # ---- 积分榜（同赛季表优先，否则由赛程推算） ----
    for side, team_short in (("home", home_short), ("away", away_short)):
        row = standings.get(str(team_short))
        pack[f"{side}_standings"] = row
        if row is None:
            notes.append(f"{side}_standings 为空：{standings_note}")
    if standings:
        notes.append(f"积分榜来源：{standings_note}")

    # ---- 交锋（只含开球前） ----
    try:
        h2h_rows = _query(
            _FIXTURE_SELECT
            + " WHERE ((f.home_team_id = %s AND f.away_team_id = %s)"
              " OR (f.home_team_id = %s AND f.away_team_id = %s))"
              " AND f.status_short = 'FT' AND f.timestamp < %s"
              " ORDER BY f.timestamp DESC LIMIT %s",
            (home_short, away_short, away_short, home_short, kickoff_ts or 0, 100))
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    pack.update(_pack_h2h([_pack_row(r) for r in h2h_rows], home_short, away_short))

    # ---- 休整时长（距上一场已完赛比赛的小时数） ----
    def _rest(entries: list[dict]) -> Optional[int]:
        stamps = [int(e["timestamp"]) for e in entries if e.get("timestamp")]
        if not stamps or kickoff_ts is None:
            return None
        return int((kickoff_ts - max(stamps)) // 3600)

    pack["rest_analysis"] = {"home_rest_hours": _rest(all_entries["home"]),
                             "away_rest_hours": _rest(all_entries["away"])}

    # ---- 开球后赛程（前瞻） ----
    for side, team_short in (("home", home_short), ("away", away_short)):
        try:
            future_rows = _pack_team_rows(team_short, kickoff_ts, before=False,
                                          limit=PACK_FUTURE_LIMIT)
        except (sqlite3.Error, OSError) as exc:
            return _data_error(exc)
        pack[f"{side}_future"] = [{
            "fixture_id": _pub(row.get("fixture_id")),
            "league_id": _pub(row.get("league_id")),
            "season_year": row.get("season_year"),
            "opponent_id": _pub(row.get("away_team_id") if str(row.get("home_team_id")) == str(team_short)
                                else row.get("home_team_id")),
            "is_home": str(row.get("home_team_id")) == str(team_short),
            "time": _bj(row.get("timestamp"), "%Y-%m-%d %H:%M"),
            "status": row.get("status_short"),
            "opponent_name": (row.get("away_name") if str(row.get("home_team_id")) == str(team_short)
                              else row.get("home_name")),
            "league_name": row.get("league_name"),
        } for row in future_rows] or None

    # ---- 名单（快照晚于开球不采用） ----
    for side, team_short in (("home", home_short), ("away", away_short)):
        block, reason = _pack_squad(team_short, kickoff_ts)
        pack[f"{side}_team_squad"] = block
        if block is None:
            notes.append(f"{side}_team_squad 未采用：{reason}")

    # ---- 伤停（按 external_id_map 查最新快照，缺记录时置 null 并注明） ----
    for side, team_short in (("home", home_short), ("away", away_short)):
        fm_ids = _injury_ext_team_ids(team_short)
        if not fm_ids:
            notes.append(f"{side}_injuries 为空：该队没有可关联的伤停映射")
            continue
        ph = ",".join(["%s"] * len(fm_ids))
        latest = _query(
            f"SELECT MAX(sync_date) AS d FROM abv2_team_injuries WHERE ext_team_id IN ({ph})",
            tuple(fm_ids))
        sync_date = latest[0]["d"] if latest else None
        inj_rows = [] if not sync_date else _query(
            f"""SELECT player_name, injury_type_id, injury_type, expected_return, is_doubtful
                FROM abv2_team_injuries
                WHERE ext_team_id IN ({ph}) AND sync_date = %s
                ORDER BY player_name""",
            tuple(fm_ids) + (sync_date,))
        if inj_rows:
            pack[f"{side}_injuries"] = [
                {
                    "player_name": r.get("player_name"),
                    "injury_type_id": r.get("injury_type_id"),
                    "injury_type": r.get("injury_type"),
                    "expected_return": r.get("expected_return"),
                    "is_doubtful": bool(r.get("is_doubtful")),
                }
                for r in inj_rows
            ]
        else:
            notes.append(f"{side}_injuries 为空：最新快照 {sync_date or '（无）'} 没有该队伤停记录")

    # ---- 市场参考值与变动 ----
    try:
        odds_rows = _query(
            "SELECT bookmaker_name, market, selection, odd_value, last_update, provider_update_ts"
            " FROM abv2_fixture_odds WHERE fixture_id = %s ORDER BY market, bookmaker_name, selection",
            (fx.get("fixture_id"),))
        # odds_movements 表没有机构列（变动日志只按市场记录），机构一律写「未标注机构」
        move_rows = _query(
            "SELECT market_type, event_type, old_val, new_val, velocity,"
            " change_time, description FROM abv2_odds_movements WHERE fixture_id = %s"
            " ORDER BY change_time", (fx.get("fixture_id"),))
    except (sqlite3.Error, OSError) as exc:
        return _data_error(exc)
    one_x_two: dict[str, dict[str, Any]] = {}
    stamps: dict[str, Any] = {}
    skipped_late = 0
    for row in odds_rows:
        if not _before_kickoff(row.get("provider_update_ts") or row.get("last_update"), kickoff_ts):
            skipped_late += 1  # 开球后才记录的报价属赛后信息，赛前视角不采用
            continue
        if str(row.get("market") or "").strip().lower() != "1x2":
            continue
        key = {"home": "home", "1": "home", "draw": "draw", "x": "draw",
               "away": "away", "2": "away"}.get(str(row.get("selection") or "").strip().lower())
        if key is None or row.get("odd_value") is None:
            continue
        one_x_two.setdefault(str(row.get("bookmaker_name")), {})[key] = row.get("odd_value")
        stamps.setdefault(str(row.get("bookmaker_name")),
                          row.get("provider_update_ts") or row.get("last_update"))
    listing = [{"bookmaker_name": book, "home": v["home"], "draw": v["draw"], "away": v["away"],
                "opening_ts": stamps.get(book)}
               for book, v in sorted(one_x_two.items()) if {"home", "draw", "away"} <= set(v)]
    if listing:
        pack["odds"] = {"bookmaker": listing[0]["bookmaker_name"], "market": "1x2"}
        pack["odds_opening_list"] = listing
    else:
        notes.append("odds/odds_opening_list 为空：该场在演示包里暂无开球前市场参考值快照"
                     + (f"（另有 {skipped_late} 条记录晚于开球时刻，赛前视角不采用）" if skipped_late else ""))
    # 只保留真有内容的机构块（有当前值或有变动历史），空壳一律不输出
    providers: dict[str, dict] = {}
    for book, values in one_x_two.items():
        if {"home", "draw", "away"} <= set(values):
            providers[book] = {"id": None, "markets": {
                "1x2": {"current": f"{values['home']}|{values['draw']}|{values['away']}",
                        "history": []}}}
    for row in move_rows:
        if not _before_kickoff(row.get("change_time"), kickoff_ts):
            continue
        book = str(row.get("bookmaker_name") or "未标注机构")  # 本源无机构列，统一标注
        market = str(row.get("market_type") or "未标注市场")
        providers.setdefault(book, {"id": None, "markets": {}})
        entry = providers[book]["markets"].setdefault(market, {"current": None, "history": []})
        entry["history"].append({"time": row.get("change_time"), "value": row.get("new_val"),
                                 "event": row.get("event_type"),
                                 "desc": row.get("description"),
                                 "velocity": row.get("velocity")})
    if providers:
        pack["odds_analysis"] = {
            "data_source": "演示包 fixture_odds / odds_movements（1x2 市场参考值及变动记录）",
            "providers": providers}
    else:
        notes.append("odds_analysis 为空：该场没有开球前市场参考值与变动记录")

    # ---- 天气 / 竞彩 / 赛后块 ----
    pack["weather"] = _pack_weather(fx.get("weather_json"))
    if pack["weather"] is None:
        notes.append("weather 为空：演示包 weather_json 列保留但值为空（源侧不提供天气快照）")
    pack["lottery_info"] = {"source": f"{SOURCE}_pack", "handicap": None,
                            "cid": fx.get("cn_lottery_code") or None}
    if not fx.get("cn_lottery_code"):
        notes.append("lottery_id/lottery_info.cid 为空：该场在演示包里没有竞彩编号")
    pack["postmatch"] = {
        # 契约状态（scheduled/live/finished/postponed/cancelled），原始短码在 fixtures 表里
        "status": _status_of(fx.get("status_short")),
        "home_goals": fx.get("home_goals"),
        "away_goals": fx.get("away_goals"),
        "halftime": ({"home": fx.get("halftime_home"), "away": fx.get("halftime_away")}
                     if fx.get("halftime_home") is not None else None),
    }
    notes.append("home_xg 等 xG 字段为空：演示包 teams.xg/xga 是未标赛季口径的汇总值，"
                 "不具备单场（赛前）xG 的统计口径，故不填入")
    notes.append("postmatch 只供赛后复盘：赛前提示词不要引用它")

    final = _pack_finalize(pack, notes)
    filled = len(PACK_FIELDS) - len(final["pack_meta"]["missing"])
    return _ok(final, what, missing, alternative, status="full",
               extra=f"字段 {filled}/{len(PACK_FIELDS)} 有值，缺失 {len(final['pack_meta']['missing'])} 项")


if __name__ == "__main__":
    sys.stderr.write(f"[{SOURCE}] 数据源插件启动，数据包 {DEMO_DB}\n")
    sys.stderr.flush()
    mcp.run(transport="stdio")
