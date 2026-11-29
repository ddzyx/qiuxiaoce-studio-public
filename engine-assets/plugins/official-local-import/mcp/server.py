"""
球小策 Studio 官方数据源插件：本地数据导入（local，只读用户导入的数据）。

所属：engine-assets/plugins/official-local-import/mcp/server.py（随发行版预装、可卸载的官方插件）。
职责：按 qxc.datasource.v1 标准接口，把用户在「数据 · 数据导入」页导入的数据
（`<插件私有数据目录>/data.db`，标准表 leagues / teams / fixtures / fixture_stats / injuries /
squads / odds）暴露成 12 个数据工具（含从导入库组装的标准数据包 get_match_pack）。

要点：
- 传输 stdio：由 football-data 门面以子进程方式拉起；stdout 只跑 JSON-RPC，日志一律 stderr；
- 只读：不写任何文件、不联网；导入与校验由 Studio 的导入服务负责，本插件只查询；
- 实体 ID 一律带源前缀字符串（local:1001），名称只用于检索与展示；
- 未导入任何数据时各工具返回 coverage=empty + 真实原因（不是故障），
  `get_odds_movements` / `get_standings` / `get_league_topscorers` / `get_league_topassists` 不实现，
  在 unsupported_tools 里如实声明；
  `get_match_pack` 从导入库组装标准数据包（qxc.matchpack.v1，赛前视角，本场比分只放 postmatch）。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastmcp import FastMCP

SOURCE = "local"
PREFIX = "local:"
SPEC_VERSION = "qxc.datasource.v1"

# 插件私有数据目录由门面注入（QXC_PLUGIN_DATA_DIR）；本地直跑时回退插件目录下的 data/
PLUGIN_DIR = os.environ.get("QXC_PLUGIN_DIR") or os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("QXC_PLUGIN_DATA_DIR") or os.path.join(PLUGIN_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "data.db")

mcp = FastMCP("qxc-datasource-local-import")

REQUIRED_TOOLS = [
    "ds_capabilities", "search_teams", "get_team", "search_leagues", "list_fixtures",
    "get_fixture", "get_team_recent_fixtures", "get_h2h",
]
OPTIONAL_TOOLS = ["get_team_injuries", "get_team_squad", "get_fixture_odds", "get_match_pack"]
UNSUPPORTED_TOOLS = [
    "get_odds_movements", "get_standings", "get_league_topscorers", "get_league_topassists",
]

E_NOT_FOUND = "ENTITY_NOT_FOUND"
E_INVALID_ARGUMENT = "INVALID_ARGUMENT"
E_INVALID_DATE = "INVALID_DATE"
E_DATA_BROKEN = "DATASOURCE_DATA_BROKEN"

_VOCAB = (("盘口线", "大小球线"), ("盘口", "大小球线"), ("赔率", "指数"),
          ("庄家", "机构"), ("水位", "指数值"))
_MISSING_POLICY = "数据缺失时如实说明「暂无」，禁止凭训练知识补全。"
_SCOPE = "本地导入数据源只含用户自己导入的记录"


# --- 契约助手（与 plugin-sdk/python/qxc_plugin_sdk/envelope.py 等价，插件自包含） -----------
def _sanitize(text: Any) -> str:
    """措辞合规替换（只改面向人的文案，不改字段名）。"""
    out = str(text if text is not None else "")
    for bad, good in _VOCAB:
        out = out.replace(bad, good)
    return out


def _note(what: str, missing: str, alternative: str, extra: str = "") -> str:
    """组装三段式 ai_note（给什么 / 何时会缺 / 缺了改用）。"""
    lines = [f"给什么：{_sanitize(what)}", f"何时会缺：{_sanitize(missing)}",
             f"缺了改用：{_sanitize(alternative)}"]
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
        return ("partial", f"本次结果达到单次上限 {hit} 条，可能还有更多数据未返回（cap={hit}）",
                f"返回 {hit} 条（已达上限）")
    return "full", "", f"返回 {len(items)} 条"


# --- 实体 ID ---------------------------------------------------------------------
class _BadId(Exception):
    """ID 前缀不合法（内部异常，转成失败外壳）。"""


def _strip(entity_id: Any, kind: str = "实体") -> str:
    """把带前缀的实体 ID 还原成导入数据里的裸 ID（只接受 local: 前缀）。"""
    raw = str(entity_id or "").strip()
    if not raw:
        raise _BadId(f"{kind} ID 不能为空")
    if ":" not in raw:
        raise _BadId(f"{kind} ID 必须是带前缀的字符串（如 {PREFIX}1001），收到的是裸 ID {raw}")
    prefix, _, rest = raw.partition(":")
    if prefix.strip().lower() != SOURCE:
        raise _BadId(f"{kind} ID 的前缀应为 {PREFIX}，实际是 {prefix}:")
    rest = rest.strip()
    if not rest:
        raise _BadId(f"{kind} ID 缺少数值部分")
    return rest


def _pub(short_id: Any) -> Optional[str]:
    """裸 ID → 对外带前缀 ID（空值保持 None）。"""
    if short_id is None or str(short_id).strip() == "":
        return None
    text = str(short_id).strip()
    return text if text.startswith(PREFIX) else f"{PREFIX}{text}"


# --- 数据层（只读 SQLite） ----------------------------------------------------------
def _conn() -> Optional[sqlite3.Connection]:
    """打开导入数据（只读）；库不存在返回 None（未导入任何数据）。"""
    if not os.path.isfile(DB_PATH):
        return None
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.execute("PRAGMA trusted_schema = OFF")
    conn.row_factory = sqlite3.Row
    return conn


def _query(sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    """执行只读查询；库不存在返回空列表（由调用方按 empty 处理）。"""
    conn = _conn()
    if conn is None:
        return []
    try:
        return [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]
    finally:
        conn.close()


def _has_table(name: str) -> bool:
    """导入库里是否存在某张标准表。"""
    return bool(_query("SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)))


def _table_has_column(table: str, column: str) -> bool:
    """只读检查指定表是否包含某列（兼容尚未升级 custom_fields 的旧库）。"""
    if not _has_table(table):
        return False
    return any(str(r.get("name") or "") == column for r in _query(f"PRAGMA table_info({table})"))


def _parse_custom_fields(raw: Any) -> dict[str, Any]:
    """将 SQLite 中的 custom_fields JSON 文本安全反序列化为 dict（空或缺省返回 {}）。"""
    if isinstance(raw, dict):
        return dict(raw)
    if raw is None:
        return {}
    text = str(raw).strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _load_custom_field_defs() -> dict[str, dict[str, str]]:
    """读取 custom_field_defs 全部字段定义，返回 {key: {label, field_type, unit, ai_note, target_table}}。"""
    if not _has_table("custom_field_defs"):
        return {}
    rows = _query(
        "SELECT key, target_table, label, field_type, unit, ai_note FROM custom_field_defs ORDER BY key"
    )
    out: dict[str, dict[str, str]] = {}
    for row in rows:
        key = str(row.get("key") or "").strip()
        if not key:
            continue
        out[key] = {
            "label": str(row.get("label") or key),
            "field_type": str(row.get("field_type") or "text"),
            "unit": str(row.get("unit") or ""),
            "ai_note": str(row.get("ai_note") or ""),
            "target_table": str(row.get("target_table") or "fixtures"),
        }
    return out


def _empty_reason(kind: str) -> str:
    """未导入数据时的真实原因（区分「库不存在」与「表为空」）。"""
    if not os.path.isfile(DB_PATH):
        return (f"还没有导入任何本地数据：{os.path.join(DATA_DIR, 'data.db')} 不存在。"
                "到「数据 · 数据导入」上传 CSV/XLSX/JSON/SQLite 后即可查询")
    if not _has_table(kind):
        return f"本地库里还没有 {kind} 表：先在「数据 · 数据导入」导入对应的表"
    return f"本地库里没有任何{kind}记录（已导入的表为空）"


def _status_of(short: Any) -> str:
    """status_short → 契约 status。"""
    text = str(short or "").strip().upper()
    if not text:
        return "scheduled"
    if text in ("FT", "AET", "PEN", "AWD", "WO"):
        return "finished"
    if text in ("NS", "TBD"):
        return "scheduled"
    if text == "PST":
        return "postponed"
    if text in ("CANC", "ABD"):
        return "cancelled"
    return "live"


def _fixture_summary(row: dict) -> dict:
    """一行 fixtures → 对外比赛摘要（ID 带前缀；未开赛比分为 null，不是 0）。"""
    finished = _status_of(row.get("status")) == "finished"
    home, away = row.get("home_goals"), row.get("away_goals")
    home = home if finished else None
    away = away if finished else None
    return {
        "fixture_id": _pub(row.get("fixture_id")),
        "league_id": _pub(row.get("league_id")),
        "league_name": row.get("league_name"),
        "league_zh": row.get("league_name_zh") or row.get("league_name"),
        "season": row.get("season"),
        "date": row.get("date"),
        "kickoff_ts": row.get("kickoff_ts") or (f"{row.get('date')}T00:00:00+08:00"
                                                if row.get("date") else None),
        "round": row.get("round"),
        "home_team_id": _pub(row.get("home_team_id")),
        "home_team_name": row.get("home_name"),
        "home_zh": row.get("home_name_zh") or row.get("home_name"),
        "away_team_id": _pub(row.get("away_team_id")),
        "away_team_name": row.get("away_name"),
        "away_zh": row.get("away_name_zh") or row.get("away_name"),
        "status": _status_of(row.get("status")),
        "status_short": row.get("status"),
        "home_goals": home,
        "away_goals": away,
        "score_text": f"{home}-{away}" if finished and home is not None and away is not None else None,
        "halftime_home": row.get("halftime_home"),
        "halftime_away": row.get("halftime_away"),
        "venue_name": row.get("venue_name"),
        "referee": row.get("referee"),
        "cn_lottery_code": row.get("lottery_code"),
        "lottery_type": None,
        "custom_fields": _parse_custom_fields(row.get("fixture_custom_fields")),
    }


def _fixture_select_sql() -> str:
    """生成带 custom_fields 兼容探测的赛程查询 SQL。"""
    cf_expr = (
        "f.custom_fields AS fixture_custom_fields"
        if _table_has_column("fixtures", "custom_fields")
        else "NULL AS fixture_custom_fields"
    )
    return f"""
    SELECT f.fixture_id, f.league_id, l.name AS league_name, l.name_zh AS league_name_zh,
           f.season, f.date, f.kickoff_ts, f.round, f.status,
           f.home_team_id, ht.name AS home_name, ht.name_zh AS home_name_zh,
           f.away_team_id, at.name AS away_name, at.name_zh AS away_name_zh,
           f.home_goals, f.away_goals, f.halftime_home, f.halftime_away,
           f.venue_name, f.referee, f.lottery_code, {cf_expr}
    FROM fixtures f
    LEFT JOIN leagues l ON l.league_id = f.league_id
    LEFT JOIN teams ht ON ht.team_id = f.home_team_id
    LEFT JOIN teams at ON at.team_id = f.away_team_id
"""


def _date_ok(value: str) -> bool:
    """YYYY-MM-DD 校验（不引入额外依赖，按位数与分隔符判断）。"""
    text = str(value or "").strip()
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        return False
    return text.replace("-", "").isdigit()


# --- 必选工具 1：能力声明 -----------------------------------------------------------
@mcp.tool
def ds_capabilities() -> dict:
    """声明本数据源实现了哪些工具、已导入哪些联赛与时间范围、是否实时、是否计费。

    给什么：`data.tools`、`data.unsupported_tools`、`data.entity_prefix`（local）、`data.leagues`（已导入的联赛）、
    `data.time_range`（已导入赛程的日期区间）、`data.realtime`（false）、`data.metered`（false）。
    何时会缺：还没导入任何数据时 `data.leagues` 为空数组、`time_range` 两端为 null，这是"没导入"而不是故障。
    缺了改用：到「数据 · 数据导入」上传模板格式的数据；不确定格式就先下载模板再看文档。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    leagues = _query("SELECT league_id, name, name_zh, country, season FROM leagues ORDER BY league_id")
    span = _query("SELECT MIN(date) AS d0, MAX(date) AS d1, COUNT(*) AS n FROM fixtures")
    span_row = span[0] if span else {}
    return _ok(
        {
            "spec_version": SPEC_VERSION,
            "source_name": SOURCE,
            "entity_prefix": SOURCE,
            "tools": REQUIRED_TOOLS + OPTIONAL_TOOLS,
            "unsupported_tools": UNSUPPORTED_TOOLS,
            "leagues": [{"league_id": _pub(x.get("league_id")), "name": x.get("name"),
                         "name_zh": x.get("name_zh"), "season": x.get("season"),
                         "country": x.get("country")} for x in leagues],
            "time_range": {"from": span_row.get("d0"), "to": span_row.get("d1")},
            "realtime": False,
            "metered": False,
            "timezone": "Asia/Shanghai",
            "notes": "本地导入数据源：只含用户自己导入的数据；不含指数变动序列与积分榜（标准数据包由本插件组装）。",
        },
        "能力声明 data.tools / data.entity_prefix / data.leagues / data.time_range / data.metered",
        "还没导入数据时 leagues 为空、time_range 两端为 null（这是没导入，不是故障）",
        "到「数据 · 数据导入」上传数据；格式见模板下载",
        extra=f"联赛 {len(leagues)} 个，赛程 {int(span_row.get('n') or 0)} 场",
        status="full",
    )


# --- 必选工具 2/3/4：球队与联赛 -----------------------------------------------------
@mcp.tool
def search_teams(keyword: str = "", limit: int = 10) -> dict:
    """按名称关键词检索球队，返回带前缀的 team_id（local:88）。

    给什么：`data[].team_id`、`data[].name`、`data[].name_zh`、`data[].country`、`data[].league_ids`。
    何时会缺：关键词无命中时为空数组；keyword 传空串表示列出前 limit 支球队；还没导入 teams 表时为空。
    缺了改用：先到「数据 · 数据导入」导入 teams / fixtures 表，再重试；禁止编造 team_id。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    like = f"%{(keyword or '').strip()}%"
    rows = _query(
        "SELECT team_id, name, name_zh, country, league_id FROM teams"
        " WHERE (? = '%%' OR name LIKE ? OR IFNULL(name_zh,'') LIKE ?) ORDER BY team_id LIMIT ?",
        (like, like, like, eff))
    data = [{"team_id": _pub(r.get("team_id")), "name": r.get("name"),
             "name_zh": r.get("name_zh"), "country": r.get("country"),
             "league_ids": [_pub(r["league_id"])] if r.get("league_id") else []} for r in rows]
    status, reason, extra = _judge(
        data,
        (f"关键词「{keyword}」在本地导入数据里没有命中任何球队") if (keyword or "").strip()
        else _empty_reason("teams"),
        limit=eff, cap=cap)
    return _ok(data, "球队候选 data[].team_id / name / name_zh / country / league_ids",
               "关键词无命中时为空数组；还没导入 teams 表时也为空",
               "先到「数据 · 数据导入」导入数据；仍为空就如实说明未收录，禁止编造 team_id",
               status=status, reason=reason, extra=extra)


@mcp.tool
def get_team(team_id: str) -> dict:
    """按带前缀的 team_id（local:88）取球队详情。

    给什么：`data.team_id` / `name` / `name_zh` / `country` / `league_ids`、`data.custom_fields`（dict），以及从 fixtures 汇总的
    `data.stats`（played / wins / draws / losses / goals_for / goals_against）。
    何时会缺：id 不存在返回 `ENTITY_NOT_FOUND`；裸整数或别的源前缀返回 `INVALID_ARGUMENT`；
    只有未开赛比赛时 `stats.played=0`（说明还没有完赛记录，不是球队不存在）。
    缺了改用：先用 search_teams 拿 ID；逐场数据用 get_team_recent_fixtures。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = "球队详情 data（team_id / name / name_zh / country / league_ids / stats）"
    missing = "team_id 不存在返回 ENTITY_NOT_FOUND；只有未开赛比赛时 stats.played=0"
    alternative = "先 search_teams 拿 ID；逐场数据用 get_team_recent_fixtures"
    try:
        short = _strip(team_id, "球队")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"team_id 需为带前缀的字符串，如 {PREFIX}88；{exc}",
                     what, "参数不合法", alternative)
    team_cf_col = ", custom_fields" if _table_has_column("teams", "custom_fields") else ""
    rows = _query(f"SELECT team_id, name, name_zh, country, league_id{team_cf_col} FROM teams WHERE team_id = ?",
                  (short,))
    if not rows:
        return _fail(E_NOT_FOUND,
                     "用 search_teams(keyword=球队名) 取回带前缀 team_id 后重试；ID 来自数据源，不要用名称当 id",
                     what, f"本地导入数据里没有 team_id={team_id} 的球队",
                     alternative, extra="该 id 在当前数据源不存在")
    team = rows[0]
    played = wins = draws = losses = goals_for = goals_against = 0
    for row in _query("SELECT home_team_id, away_team_id, home_goals, away_goals, status FROM fixtures"
                      " WHERE (home_team_id = ? OR away_team_id = ?) AND status IN ('FT','AET','PEN')",
                      (short, short)):
        if row.get("home_goals") is None or row.get("away_goals") is None:
            continue
        is_home = str(row.get("home_team_id")) == str(short)
        gf = row["home_goals"] if is_home else row["away_goals"]
        ga = row["away_goals"] if is_home else row["home_goals"]
        played += 1
        goals_for += gf
        goals_against += ga
        if gf > ga:
            wins += 1
        elif gf == ga:
            draws += 1
        else:
            losses += 1
    data = {
        "team_id": _pub(team.get("team_id")), "name": team.get("name"),
        "name_zh": team.get("name_zh"), "country": team.get("country"),
        "league_ids": [_pub(team["league_id"])] if team.get("league_id") else [],
        "stats": {"played": played, "wins": wins, "draws": draws, "losses": losses,
                  "goals_for": goals_for, "goals_against": goals_against},
        "custom_fields": _parse_custom_fields(team.get("custom_fields")),
    }
    return _ok(data, what, missing, alternative,
               status="full" if played else "partial",
               reason="" if played else "该队在本地导入数据里还没有已完赛记录（只有未开赛赛程）",
               extra=f"已完赛 {played} 场")


@mcp.tool
def search_leagues(keyword: str = "", limit: int = 10) -> dict:
    """按名称关键词检索联赛/赛事，返回带前缀的 league_id。

    给什么：`data[].league_id`、`data[].name`、`data[].name_zh`、`data[].season`、`data[].country`。
    何时会缺：关键词无命中时为空数组；还没导入 leagues 表时为空。
    缺了改用：到「数据 · 数据导入」导入 leagues 表；仍为空就如实说明未收录。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    like = f"%{(keyword or '').strip()}%"
    rows = _query(
        "SELECT league_id, name, name_zh, season, country FROM leagues"
        " WHERE (? = '%%' OR name LIKE ? OR IFNULL(name_zh,'') LIKE ?) ORDER BY league_id LIMIT ?",
        (like, like, like, eff))
    data = [{"league_id": _pub(r.get("league_id")), "name": r.get("name"),
             "name_zh": r.get("name_zh"), "season": r.get("season"),
             "country": r.get("country")} for r in rows]
    status, reason, extra = _judge(
        data,
        (f"关键词「{keyword}」在本地导入数据里没有命中任何联赛") if (keyword or "").strip()
        else _empty_reason("leagues"),
        limit=eff, cap=cap)
    return _ok(data, "联赛候选 data[].league_id / name / name_zh / season / country",
               "关键词无命中时为空数组；还没导入 leagues 表时也为空",
               "先导入联赛数据；仍为空就如实说明未收录",
               status=status, reason=reason, extra=extra)


# --- 必选工具 5/6/7/8：赛程、单场、近况、交锋 ---------------------------------------
@mcp.tool
def list_fixtures(date: Optional[str] = None, league_id: Optional[str] = None,
                  from_date: Optional[str] = None, to_date: Optional[str] = None,
                  limit: int = 20) -> dict:
    """按日期或联赛列赛程（未开赛比分是 null，不是 0-0）。

    给什么：`data[].fixture_id`、`data[].date` / kickoff_ts、联赛名、双方 ID 与名称、
    `data[].status`（契约状态）与 `status_short`、比分、`data[].custom_fields`（dict）。
    何时会缺：`date` / `from_date` / `to_date` 必须是 YYYY-MM-DD（否则 `INVALID_DATE`）；
    该日期没有比赛为空数组；不传日期时取已导入数据的最近一个比赛日（原因写进 ai_note）。
    缺了改用：用 ds_capabilities 的 time_range 看已导入哪些日期；空结果改用 get_team_recent_fixtures。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 100
    eff = max(1, min(int(limit or 20), cap))
    what = ("赛程 data[]（fixture_id / date / kickoff_ts / status / status_short / league_id / "
            "双方 ID 与名称 / home_goals / away_goals）")
    missing = "该日期没有比赛时为空数组；日期格式不对返回 INVALID_DATE"
    alternative = "用 ds_capabilities 的 time_range 看已导入日期；空结果改用 get_team_recent_fixtures"
    for label, value in (("date", date), ("from_date", from_date), ("to_date", to_date)):
        if (value or "").strip() and not _date_ok(value):
            return _fail(E_INVALID_DATE, "按 YYYY-MM-DD 传日期（例如 2026-05-17）",
                         what, f"{label} 参数「{value}」不是 YYYY-MM-DD 格式，查询未执行", alternative)
    params: list[Any] = []
    sql = _fixture_select_sql() + " WHERE 1 = 1"
    extra_note = ""
    if (date or "").strip():
        sql += " AND f.date = ?"
        params.append(str(date).strip())
    elif (from_date or "").strip() or (to_date or "").strip():
        if (from_date or "").strip():
            sql += " AND f.date >= ?"
            params.append(str(from_date).strip())
        if (to_date or "").strip():
            sql += " AND f.date <= ?"
            params.append(str(to_date).strip())
    else:
        latest = _query("SELECT MAX(date) AS d FROM fixtures")
        last = (latest[0] or {}).get("d") if latest else None
        if not last:
            return _ok([], what, missing, alternative, status="empty",
                       reason=_empty_reason("fixtures"))
        sql += " AND f.date = ?"
        params.append(last)
        extra_note = f"未指定日期，按已导入数据的最近比赛日 {last} 返回"
    if (league_id or "").strip():
        try:
            sql += " AND f.league_id = ?"
            params.append(_strip(league_id, "联赛"))
        except _BadId as exc:
            return _fail(E_INVALID_ARGUMENT, f"league_id 需为带前缀的字符串，如 {PREFIX}SL1；{exc}",
                         what, "参数不合法", "先用 search_leagues 取回带前缀联赛 ID 再重试")
    sql += " ORDER BY f.date, f.fixture_id LIMIT ?"
    params.append(eff)
    rows = _query(sql, tuple(params))
    data = [_fixture_summary(r) for r in rows]
    status, reason, extra = _judge(
        data,
        (f"{date} 在本地导入数据里没有比赛（按导入的 fixtures 表为准，不是「当天没有比赛」）")
        if (date or "").strip() else _empty_reason("fixtures"),
        limit=eff, cap=cap)
    return _ok(data, what, missing, alternative, status=status, reason=reason,
               extra="；".join(x for x in (extra_note, extra) if x))


@mcp.tool
def get_fixture(fixture_id: str) -> dict:
    """按带前缀的 fixture_id（local:1001）取单场详情。

    给什么：与赛程列表项相同字段，外加 `data.venue_name` / referee / lottery_code / `data.custom_fields`（dict）。
    何时会缺：id 不存在返回 `ENTITY_NOT_FOUND`；未开赛的场次比分是 null（不要写成 0-0）。
    缺了改用：用 list_fixtures 或 get_team_recent_fixtures 取回带前缀 fixture_id 再试。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = "单场详情 data（fixture_id / date / status / status_short / 双方 ID 与名称 / 比分 / venue_name）"
    missing = "fixture_id 不存在返回 ENTITY_NOT_FOUND；未开赛比分是 null（不是 0-0）"
    alternative = "用 list_fixtures 或 get_team_recent_fixtures 取回带前缀 fixture_id 再试"
    try:
        short = _strip(fixture_id, "比赛")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"fixture_id 需为带前缀的字符串，如 {PREFIX}1001；{exc}",
                     what, "参数不合法", alternative)
    rows = _query(_fixture_select_sql() + " WHERE f.fixture_id = ?", (short,))
    if not rows:
        return _fail(E_NOT_FOUND,
                     "用 list_fixtures(date=...) 或 get_team_recent_fixtures 取回带前缀 fixture_id 再重试",
                     what, f"本地导入数据里没有 fixture_id={fixture_id} 的比赛",
                     alternative, extra="该 id 在当前数据源不存在")
    return _ok(_fixture_summary(rows[0]), what, missing, alternative)


@mcp.tool
def get_team_recent_fixtures(team_id: str, limit: int = 10,
                             before: Optional[str] = None) -> dict:
    """取某队最近若干场已完赛比赛（时间倒序）。

    给什么：`data[]` 每场含 fixture_id、date、联赛名、双方 ID 与名称、比分。
    何时会缺：只含已完赛场次（FT/AET/PEN 统一按端序比分），未开赛的场次不出现；
    该队没有完赛记录时为空数组。
    缺了改用：查未来赛程用 list_fixtures；交锋用 get_h2h。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    what = "近期已完赛场次 data[]（fixture_id / date / 联赛 / 双方 / 比分，时间倒序）"
    missing = "只含已完赛场次；该队没有完赛记录时为空数组"
    alternative = "查未来赛程用 list_fixtures、交锋用 get_h2h"
    try:
        short = _strip(team_id, "球队")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"team_id 需为带前缀的字符串，如 {PREFIX}88；{exc}",
                     what, "参数不合法", alternative)
    if (before or "").strip() and not _date_ok(before):
        return _fail(E_INVALID_DATE, "before 需为 YYYY-MM-DD 格式的日期",
                     what, "参数不合法", alternative)
    sql = (_fixture_select_sql()
           + " WHERE (f.home_team_id = ? OR f.away_team_id = ?)"
             " AND f.status IN ('FT','AET','PEN')")
    params: list[Any] = [short, short]
    if (before or "").strip():
        sql += " AND f.date < ?"
        params.append(str(before).strip())
    sql += " ORDER BY f.date DESC, f.fixture_id DESC LIMIT ?"
    params.append(eff)
    rows = _query(sql, tuple(params))
    data = [_fixture_summary(r) for r in rows]
    status, reason, extra = _judge(
        data, f"本地导入数据里没有该队（team_id={team_id}）的已完赛场次", limit=eff, cap=cap)
    return _ok(data, what, missing, alternative, status=status, reason=reason, extra=extra)


@mcp.tool
def get_h2h(team_a_id: str, team_b_id: str, limit: int = 10) -> dict:
    """取两支球队的历史交锋（汇总 + 逐场，只统计已完赛场次）。

    给什么：`data.summary`（played / team_a_wins / draws / team_b_wins / goals_a / goals_b）
    与 `data.fixtures[]`（逐场摘要，时间倒序）。
    何时会缺：两队没有交锋记录时 summary.played=0 且 coverage=empty；样本很少时不要写趋势。
    缺了改用：先用 get_team_recent_fixtures 看两队各自的近况，再如实说明交锋样本不足。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    what = "交锋汇总 data.summary（played / 胜负 / 进球）与逐场 data.fixtures[]"
    missing = "两队没有已完赛交锋时 played=0 且 coverage=empty；样本很少时不要写趋势"
    alternative = "改用 get_team_recent_fixtures 看各自近况，并如实说明交锋样本不足"
    try:
        short_a = _strip(team_a_id, "球队 A")
        short_b = _strip(team_b_id, "球队 B")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"两个 team_id 都要带前缀，如 {PREFIX}88；{exc}",
                     what, "参数不合法", "先用 search_teams 取回带前缀 ID 再重试")
    if short_a == short_b:
        return _fail(E_INVALID_ARGUMENT, "传两支不同的球队 ID（同一支球队没有交锋记录）",
                     what, "两个参数是同一支球队", alternative)
    teams = {str(r.get("team_id")): r for r in _query(
        "SELECT team_id, name, name_zh FROM teams WHERE team_id IN (?, ?)", (short_a, short_b))}
    if short_a not in teams or short_b not in teams:
        missing_one = short_a if short_a not in teams else short_b
        return _fail(E_NOT_FOUND, "先调 search_teams(keyword=...) 确认两队都存在于本数据源再重试",
                     what, f"本地导入数据里没有 team_id={PREFIX}{missing_one}",
                     alternative)
    rows = _query(
        _fixture_select_sql()
        + " WHERE ((f.home_team_id = ? AND f.away_team_id = ?)"
          " OR (f.home_team_id = ? AND f.away_team_id = ?))"
          " AND f.status IN ('FT','AET','PEN')"
          " ORDER BY f.date DESC, f.fixture_id DESC LIMIT ?",
        (short_a, short_b, short_b, short_a, eff))
    played = wins_a = draws = wins_b = goals_a = goals_b = 0
    for row in rows:
        if row.get("home_goals") is None or row.get("away_goals") is None:
            continue
        played += 1
        is_a_home = str(row.get("home_team_id")) == str(short_a)
        ga = row["home_goals"] if is_a_home else row["away_goals"]
        gb = row["away_goals"] if is_a_home else row["home_goals"]
        goals_a += ga
        goals_b += gb
        if ga > gb:
            wins_a += 1
        elif ga == gb:
            draws += 1
        else:
            wins_b += 1
    data = {
        "team_a": {"team_id": _pub(short_a), "name": teams[short_a].get("name"),
                   "name_zh": teams[short_a].get("name_zh")},
        "team_b": {"team_id": _pub(short_b), "name": teams[short_b].get("name"),
                   "name_zh": teams[short_b].get("name_zh")},
        "summary": {"played": played, "team_a_wins": wins_a, "draws": draws,
                    "team_b_wins": wins_b, "goals_a": goals_a, "goals_b": goals_b},
        "fixtures": [_fixture_summary(r) for r in rows],
    }
    return _ok(data, what, missing, alternative,
               status="full" if played else "empty",
               reason="" if played else "本地导入数据里这两队没有已完赛的交锋记录",
               extra=f"交锋 {played} 场")


# --- 可选工具：伤停 / 名单 / 指数 ---------------------------------------------------
@mcp.tool
def get_team_injuries(team_id: str) -> dict:
    """球队伤停快照（导入的 injuries 表；按 snapshot_date 取最新一天）。

    给什么：`data.matched`、`data.sync_date`、`data.count`、`data.injuries[]`
    （player_name / injury_type / status / expected_return）。
    何时会缺：没导入 injuries 表、或该队没有记录时 `count=0`（数据缺失，不等于"无伤停"）。
    缺了改用：如实写「伤停暂无（本地数据未导入）」，禁止凭印象补球员伤停。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = "伤停名单 data（matched / sync_date / count / injuries[]）"
    missing = "没导入 injuries 表或该队无记录时 count=0（缺失 ≠ 无伤停）"
    alternative = "如实写「伤停暂无（本地数据未导入）」，禁止凭印象补球员"
    try:
        short = _strip(team_id, "球队")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"team_id 需为带前缀的字符串，如 {PREFIX}88；{exc}",
                     what, "参数不合法", alternative)
    latest = _query("SELECT MAX(snapshot_date) AS d FROM injuries WHERE team_id = ?", (short,))
    sync_date = (latest[0] or {}).get("d") if latest else None
    rows = _query(
        "SELECT player_name, injury_type, status, expected_return FROM injuries"
        " WHERE team_id = ? AND IFNULL(snapshot_date,'') = IFNULL(?, '')"
        " ORDER BY player_name", (short, sync_date)) if sync_date else []
    return _ok({"team_id": _pub(short), "matched": True, "sync_date": sync_date,
                "count": len(rows), "injuries": rows, "source": "本地导入 injuries 表"},
               what, missing, alternative,
               status="full" if rows else "empty",
               reason="" if rows else (
                   f"最新快照 {sync_date} 里没有该队伤停记录" if sync_date
                   else _empty_reason("injuries")),
               extra=f"{len(rows)} 条")


@mcp.tool
def get_team_squad(team_id: str) -> dict:
    """球队名单（导入的 squads 表）。

    给什么：`data.found`、`data.count`、`data.players[]`（name / number / position / age）。
    何时会缺：没导入 squads 表或该队没有记录时 `found=False`（数据缺失，不等于没有球员）；
    名单≠首发。
    缺了改用：如实写「暂无名单（本地数据未导入）」，不要自行罗列球员。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = "球队名单 data（found / count / players[]）"
    missing = "没导入 squads 表或该队无记录时 found=False（缺失 ≠ 没有球员）；名单≠首发"
    alternative = "如实写「暂无名单」；不要自行罗列球员"
    try:
        short = _strip(team_id, "球队")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"team_id 需为带前缀的字符串，如 {PREFIX}88；{exc}",
                     what, "参数不合法", alternative)
    rows = _query("SELECT player_name, number, position, age FROM squads WHERE team_id = ?"
                  " ORDER BY number", (short,))
    players = [{"id": None, "name": r.get("player_name"), "age": r.get("age"),
                "number": r.get("number"), "position": r.get("position")} for r in rows]
    return _ok({"team_id": _pub(short), "found": bool(players), "count": len(players),
                "players": players, "source": "本地导入 squads 表"},
               what, missing, alternative,
               status="full" if players else "empty",
               reason="" if players else _empty_reason("squads"))


@mcp.tool
def get_fixture_odds(fixture_id: str, market: Optional[str] = None, limit: int = 60) -> dict:
    """单场市场参考值快照（导入的 odds 表）。

    给什么：`data.count`、`data.odds[]`（bookmaker_name / market / selection / odd_value / last_update）。
    何时会缺：`count=0` 表示本地数据没有该场指数记录（缺失 ≠ 指数未动）。
    缺了改用：如实写「暂无市场参考值（本地数据未导入）」，禁止编造指数。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 300
    eff = max(1, min(int(limit or 60), cap))
    what = "单场指数快照 data（count / odds[] / last_update）"
    missing = "没导入 odds 表或该场无记录时 count=0（缺失 ≠ 指数未动）"
    alternative = "如实写「暂无市场参考值」；禁止编造指数"
    try:
        short = _strip(fixture_id, "比赛")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"fixture_id 需为带前缀的字符串，如 {PREFIX}1001；{exc}",
                     what, "参数不合法", alternative)
    sql = ("SELECT bookmaker, market, selection, odd_value, updated_at FROM odds"
           " WHERE fixture_id = ?")
    params: list[Any] = [short]
    if (market or "").strip():
        sql += " AND market = ?"
        params.append(str(market).strip())
    sql += " ORDER BY market, bookmaker, selection LIMIT ?"
    params.append(eff)
    rows = _query(sql, tuple(params))
    odds = [{"bookmaker_name": r.get("bookmaker"), "market": r.get("market"),
             "selection": r.get("selection"), "odd_value": r.get("odd_value"),
             "provider_update_ts": r.get("updated_at"), "last_update": r.get("updated_at")}
            for r in rows]
    return _ok({"fixture_id": _pub(short), "market": market or "全部", "count": len(odds),
                "odds": odds, "last_update": odds[0]["last_update"] if odds else None,
                "source": "本地导入 odds 表"},
               what, missing, alternative,
               status="full" if odds else "empty",
               reason="" if odds else _empty_reason("odds"),
               extra=f"{len(odds)} 条")


# --- 可选工具：标准数据包（qxc.matchpack.v1） ---------------------------------------
#
# 从用户导入的本地库组装「赛前视角」的标准数据包：只用开球时刻之前的数据，
# 本场比分只放 postmatch。导入库没有的表/列一律置 null 并列进 pack_meta.missing。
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
PACK_FORM_LIMIT = 10      # 近况取开球前最近 N 场
PACK_H2H_LASTN = 10       # 交锋近 N 场汇总
PACK_FUTURE_LIMIT = 3     # 开球后最近 N 场赛程
_PACK_TZ = timezone(timedelta(hours=8))
_PACK_TECH_FIELDS = (
    "shots_pg", "shots_on_target_pg", "possession_pct", "corners_pg", "fouls_pg",
    "yellow_cards_pg", "red_cards_pg", "shots_on_target_ratio_pct", "passes_accuracy_pct",
    "shots_off_target_pg", "blocked_shots_pg", "shots_inside_box_pg",
    "shots_outside_box_pg", "offsides_pg", "saves_pg", "passes_pg", "yellow_cards_total",
)
_IMPORT_FINISHED = ("FT", "AET", "PEN", "finished")


def _kickoff_ts(row: dict) -> Optional[int]:
    """一行赛程的开球时间戳（kickoff_ts 优先，其次 date；无时区按北京时间解释）。

    Returns:
        epoch 秒；解析不出来返回 None（调用方按缺失处理，不用 0 顶替）。
    """
    for key in ("kickoff_ts", "date"):
        text = str(row.get(key) or "").strip()
        if not text:
            continue
        probe = text.replace("Z", "+00:00")
        try:
            stamp = datetime.fromisoformat(probe)
        except ValueError:
            for pattern, size in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d %H:%M", 16),
                                  ("%Y-%m-%d", 10)):
                try:
                    stamp = datetime.strptime(text[:size], pattern)
                    break
                except ValueError:
                    continue
            else:
                continue
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=_PACK_TZ)
        return int(stamp.timestamp())
    return None


def _bj(ts: Any, fmt: str = "%Y-%m-%d %H:%M:%S") -> Optional[str]:
    """epoch 秒 → 北京时间文本（无值返回 None）。"""
    try:
        return datetime.fromtimestamp(int(ts), _PACK_TZ).strftime(fmt)
    except (TypeError, ValueError):
        return None


def _is_finished(row: dict) -> bool:
    """该行是否已完赛（导入库 status 可能是 finished 或 FT/AET/PEN）。"""
    return str(row.get("status") or "").strip() in _IMPORT_FINISHED


def _team_matches(team_short: str) -> list[dict]:
    """该队全部赛程（含联赛/球队名、custom_fields 与比分；按开球时间倒序）。"""
    rows = _query(
        _fixture_select_sql() + " WHERE f.home_team_id = ? OR f.away_team_id = ?",
        (team_short, team_short))
    for row in rows:
        row["_ts"] = _kickoff_ts(row)
    rows.sort(key=lambda r: r.get("_ts") or 0, reverse=True)
    return rows


def _pack_entry(row: dict, team_short: str) -> Optional[dict]:
    """一行已完赛赛程 → 近况/交锋条目（视角为给定球队；缺比分返回 None）。"""
    if not _is_finished(row):
        return None
    home, away = row.get("home_goals"), row.get("away_goals")
    if home is None or away is None:
        return None
    if str(row.get("home_team_id")) == str(team_short):
        is_home, opponent = True, row.get("away_team_id")
        opponent_name = row.get("away_name_zh") or row.get("away_name")
        gf, ga = int(home), int(away)
    elif str(row.get("away_team_id")) == str(team_short):
        is_home, opponent = False, row.get("home_team_id")
        opponent_name = row.get("home_name_zh") or row.get("home_name")
        gf, ga = int(away), int(home)
    else:
        return None
    stamp = row.get("_ts")
    return {
        "fixture_id": _pub(row.get("fixture_id")),
        "opponent_id": _pub(opponent),
        "is_home": is_home,
        "goals_for": gf,
        "goals_against": ga,
        "result": "W" if gf > ga else ("D" if gf == ga else "L"),
        "timestamp": stamp,
        "league_name": row.get("league_name_zh") or row.get("league_name"),
        "xg_for": None, "xg_against": None, "xgot_for": None, "xgot_against": None,
        "big_chance_for": None, "big_chance_against": None,
        "big_chance_missed_for": None, "big_chance_missed_against": None,
        "opponent_name": opponent_name,
        "time": _bj(stamp, "%Y-%m-%d %H:%M"),
        "date": _bj(stamp, "%Y-%m-%d %H:%M"),
        "opponent_rank": None,
        "rank_weight": None,
    }


def _stats(entries: list[dict]) -> Optional[dict]:
    """近况条目 → 统计块（技术统计子项导入库没有就 null）。"""
    rows = [e for e in (entries or []) if isinstance(e, dict)]
    if not rows:
        return None
    wins = sum(1 for e in rows if e["result"] == "W")
    draws = sum(1 for e in rows if e["result"] == "D")
    losses = sum(1 for e in rows if e["result"] == "L")
    gf = sum(int(e["goals_for"]) for e in rows)
    ga = sum(int(e["goals_against"]) for e in rows)
    block: dict[str, Any] = {"matches": len(rows), "wins": wins, "draws": draws,
                             "losses": losses, "gf": gf, "ga": ga,
                             "avg_gf": round(gf / len(rows), 2),
                             "avg_ga": round(ga / len(rows), 2)}
    for key in _PACK_TECH_FIELDS:
        block[key] = None  # 导入库的 fixture_stats 只有 xg/射门/控球三项，且按场分散，不做场均估算
    return block


def _h2h_blocks(rows: list[dict], home_short: str, away_short: str) -> dict:
    """交锋逐场 → h2h / h2h_ext / h2h_lastn / h2h_lastn_list / h2h_lastn_ctx（视角为本场主客队）。"""
    games: list[dict] = []
    for row in rows or []:
        entry = _pack_entry(row, home_short)
        if entry is None:
            continue
        games.append({"fixture_id": entry["fixture_id"], "opponent_id": entry["opponent_id"],
                      "league_id": _pub(row.get("league_id")), "is_home": entry["is_home"],
                      "time": entry["time"], "date": entry["date"],
                      "timestamp": entry["timestamp"], "league_name": entry["league_name"],
                      "goals_for": entry["goals_for"], "goals_against": entry["goals_against"],
                      "result": entry["result"]})
    games.sort(key=lambda g: g.get("timestamp") or 0, reverse=True)

    def aggregate(subset: list[dict]) -> dict:
        played = len(subset)
        gh = sum(g["goals_for"] for g in subset)
        ga = sum(g["goals_against"] for g in subset)
        btts = sum(1 for g in subset if g["goals_for"] > 0 and g["goals_against"] > 0)
        over25 = sum(1 for g in subset if g["goals_for"] + g["goals_against"] > 2.5)
        return {"games_played": played,
                "home_wins": sum(1 for g in subset if g["result"] == "W"),
                "away_wins": sum(1 for g in subset if g["result"] == "L"),
                "draws": sum(1 for g in subset if g["result"] == "D"),
                "goals_home": gh, "goals_away": ga,
                "avg_goals_total": round((gh + ga) / played, 2) if played else None,
                "btts_count": btts,
                "btts_rate": round(btts / played * 100, 1) if played else None,
                "over25_count": over25,
                "over25_rate": round(over25 / played * 100, 1) if played else None}

    ext = aggregate(games)
    ext.update({"avg_corners_total": None, "avg_cards_total": None})
    lastn = aggregate(games[:PACK_H2H_LASTN])
    return {
        "h2h": {key: lastn[key] for key in ("games_played", "home_wins", "away_wins", "draws",
                                           "goals_home", "goals_away")},
        "h2h_ext": ext,
        "h2h_ext_note": "按导入库已完赛交锋逐场汇算（只含开球时刻之前的比赛）",
        "h2h_lastn": {key: lastn[key] for key in ("games_played", "home_wins", "away_wins",
                                                  "draws", "avg_goals_total", "btts_count",
                                                  "btts_rate", "over25_count", "over25_rate")},
        "h2h_lastn_list": games[:PACK_H2H_LASTN],
        "h2h_lastn_ctx": {"n": PACK_H2H_LASTN},
    }


def _standings_from_fixtures(league_short: str, season: str, before_ts: Optional[int]) -> dict:
    """按导入库同联赛同赛季开球前的赛程推算积分榜（导入库没有积分榜表，只能推算）。

    Returns:
        {team_short: {rank, points, goals_diff, form, played, wins, draws, losses, gf, ga}}。
    """
    rows = _query(
        "SELECT home_team_id, away_team_id, home_goals, away_goals, kickoff_ts, date"
        " FROM fixtures WHERE league_id = ? AND IFNULL(season,'') = ?", (league_short, season or ""))
    table: dict[str, dict] = {}
    for row in rows:
        stamp = _kickoff_ts(row)
        if before_ts is not None and (stamp is None or stamp >= before_ts):
            continue
        if row.get("home_goals") is None or row.get("away_goals") is None:
            continue
        for side, gf, ga in (("home_team_id", int(row["home_goals"]), int(row["away_goals"])),
                             ("away_team_id", int(row["away_goals"]), int(row["home_goals"]))):
            item = table.setdefault(str(row[side]), {"played": 0, "wins": 0, "draws": 0,
                                                     "losses": 0, "gf": 0, "ga": 0})
            item["played"] += 1
            item["gf"] += gf
            item["ga"] += ga
            if gf > ga:
                item["wins"] += 1
            elif gf == ga:
                item["draws"] += 1
            else:
                item["losses"] += 1
    ordered = sorted(table.items(), key=lambda kv: (-(kv[1]["wins"] * 3 + kv[1]["draws"]),
                                                    -(kv[1]["gf"] - kv[1]["ga"]),
                                                    -kv[1]["gf"], kv[0]))
    return {key: {"rank": idx, "points": item["wins"] * 3 + item["draws"],
                  "goals_diff": item["gf"] - item["ga"], "form": None,
                  "played": item["played"], "wins": item["wins"], "draws": item["draws"],
                  "losses": item["losses"], "goals_for": item["gf"],
                  "goals_against": item["ga"]}
            for idx, (key, item) in enumerate(ordered, start=1)}


def _xg_block(team_short: str, entries: list[dict]) -> dict:
    """从导入的 fixture_stats 汇总某队开球前的 xG（没有该表/该列就全 None）。"""
    if not _has_table("fixture_stats"):
        return {"total": None, "per_game": None, "matches": None}
    fixture_ids = [str(e["fixture_id"]).replace(PREFIX, "") for e in entries]
    if not fixture_ids:
        return {"total": None, "per_game": None, "matches": None}
    marks = ",".join("?" * len(fixture_ids))
    rows = _query("SELECT xg FROM fixture_stats WHERE team_id = ? AND fixture_id IN (%s)" % marks,
                  tuple([team_short] + fixture_ids))
    values = [r["xg"] for r in rows if r.get("xg") is not None]
    if not values:
        return {"total": None, "per_game": None, "matches": None}
    return {"total": round(sum(values), 2), "per_game": round(sum(values) / len(values), 2),
            "matches": len(values)}


@mcp.tool
def get_match_pack(fixture_id: str) -> dict:
    """从本地导入库组装单场标准数据包（qxc.matchpack.v1，赛前视角）。

    给什么：`data` 是标准数据包（title / fixture_id / kickoff / home_form / away_form / h2h /
    home_stats / home_standings / odds_opening_list / custom_fields / postmatch 等），缺失字段为 null 且列在
    `pack_meta.missing`，`pack_meta.custom_field_defs` 附带自定义字段口径字典；实体 ID 带 local: 前缀；赛前字段只含开球时刻之前的比赛，
    本场比分只出现在 `postmatch`（赛后复盘用）。
    何时会缺：fixture_id 不存在返回 `ENTITY_NOT_FOUND`；裸 ID 或别的源前缀返回 `INVALID_ARGUMENT`；
    还没导入数据时返回 `DATASOURCE_DATA_BROKEN` 或空态；导入库没有的块（技术统计明细、伤停快照、
    教练、天气、指数量变动序列、预测首发）一律为 null——导入库只有 leagues/teams/fixtures/
    fixture_stats/injuries/squads/odds 七张标准表。
    缺了改用：到「数据 · 数据导入」补齐对应表；需要 xG/伤停/全景包请启用「球小策云端」；
    核对某个块用 get_fixture / get_team_recent_fixtures / get_h2h / get_fixture_odds；
    缺块一律写「暂无」，禁止凭训练知识补全。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    what = ("标准数据包 data（pack_meta.spec=qxc.matchpack.v1；title / kickoff / home_form / "
            "away_form / h2h / home_stats / home_standings / postmatch 等）")
    missing = ("导入库没有的块（技术统计明细、伤停快照、教练、天气、指数变动、预测首发）恒为 null；"
               f"{_SCOPE}")
    alternative = ("到「数据 · 数据导入」补齐表；核对数据块用 get_fixture / get_team_recent_fixtures / "
                   "get_h2h / get_fixture_odds")
    if not os.path.isfile(DB_PATH):
        return _fail(E_DATA_BROKEN,
                     "到「数据 · 数据导入」上传赛程与球队数据（CSV/XLSX/JSON/SQLite）后重试",
                     what, f"本地库不存在：{DB_PATH}", alternative)
    try:
        short = _strip(fixture_id, "比赛")
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"fixture_id 需为带前缀的字符串，如 {PREFIX}1001；{exc}",
                     what, "参数不合法", alternative)
    rows = _query(_fixture_select_sql() + " WHERE f.fixture_id = ?", (short,))
    if not rows:
        return _fail(E_NOT_FOUND,
                     "用 list_fixtures(date=...) 或 get_team_recent_fixtures 取回带前缀 fixture_id 后重试",
                     what, f"本地导入数据里没有 fixture_id={fixture_id} 的比赛",
                     alternative, extra="该 id 在当前数据源不存在")
    fixture = rows[0]
    kickoff_ts = _kickoff_ts(fixture)
    home_short, away_short = str(fixture.get("home_team_id")), str(fixture.get("away_team_id"))
    home_name = fixture.get("home_name_zh") or fixture.get("home_name")
    away_name = fixture.get("away_name_zh") or fixture.get("away_name")
    league_short = str(fixture.get("league_id") or "")
    league_name = fixture.get("league_name_zh") or fixture.get("league_name")
    season = str(fixture.get("season") or "")
    finished = _is_finished(fixture)
    notes: list[str] = [f"数据源 local：{_SCOPE}；赛前字段只含开球时刻之前的数据"]

    pack = {key: None for key in PACK_FIELDS}
    pack.update({
        "title": f"赛前分析：{home_name or '主队'} vs {away_name or '客队'}",
        "fixture_id": _pub(fixture.get("fixture_id")),
        "league_id": _pub(league_short) if league_short else None,
        "season_year": int(season) if season.isdigit() else (season or None),
        "kickoff": _bj(kickoff_ts),
        "venue_name": fixture.get("venue_name"),
        "round": fixture.get("round"),
        "home_team_id": _pub(home_short),
        "away_team_id": _pub(away_short),
        "home_name": home_name,
        "away_name": away_name,
        "league_name": league_name,
        "lottery_id": fixture.get("lottery_code") or None,
        "data_source_type": SOURCE,
        "source_meta": (f"来源：本地导入数据源 official-local-import（{_SCOPE}） "
                        f"更新时间：{_bj(datetime.now(_PACK_TZ).timestamp())}"),
        "referee": fixture.get("referee"),
    })

    # ---- 近况与赛季统计（开球前） ----
    per_side: dict[str, dict] = {}
    for side, team_short in (("home", home_short), ("away", away_short)):
        matches = [row for row in _team_matches(team_short)
                   if kickoff_ts is None or (row.get("_ts") and row["_ts"] < kickoff_ts)]
        entries = [e for e in (_pack_entry(row, team_short) for row in matches) if e]
        league_entries = [e for e, row in ((_pack_entry(row, team_short), row) for row in matches)
                          if e and str(row.get("league_id")) == league_short
                          and str(row.get("season") or "") == season]
        per_side[side] = {"entries": entries, "league_entries": league_entries,
                          "team_short": team_short}
        pack[f"{side}_form"] = entries[:PACK_FORM_LIMIT] or None
        pack[f"{side}_stats"] = _stats(league_entries)
        pack[f"{side}_stats_all"] = _stats(entries)
        if not entries:
            notes.append(f"{side}_form 为空：导入库里没有该队开球前的已完赛场次")
        xg = _xg_block(team_short, league_entries)
        pack[f"{side}_xg"] = xg["total"]
        pack[f"{side}_xg_per_game"] = xg["per_game"]
        pack[f"{side}_xg_matches_played"] = xg["matches"]
        if xg["total"] is None:
            notes.append(f"{side}_xg 为空：导入的 fixture_stats 没有该队开球前的 xG 记录")
    pack["xg_status"] = ({"applied": True, "league_id": _pub(league_short) if league_short else None,
                          "season": season or None,
                          "fallback": False, "reason": None}
                         if (pack["home_xg"] is not None or pack["away_xg"] is not None) else None)

    # ---- 积分榜（导入库没有榜单表，按赛程推算） ----
    standings = _standings_from_fixtures(league_short, season, kickoff_ts) if league_short else {}
    for side, team_short in (("home", home_short), ("away", away_short)):
        pack[f"{side}_standings"] = standings.get(team_short)
    if standings:
        notes.append("home_standings/away_standings 按导入库同联赛同赛季开球前赛程推算"
                     "（导入库不含积分榜表）")

    # ---- 交锋（只含开球前） ----
    # 交锋要两个方向都取：home_short 主场 + home_short 客场（只看 away_team_id 会漏掉后一半）
    h2h_rows = [row for row in _team_matches(home_short)
                if {str(row.get("home_team_id")), str(row.get("away_team_id"))} == {home_short, away_short}
                and (kickoff_ts is None or (row.get("_ts") and row["_ts"] < kickoff_ts))]
    pack.update(_h2h_blocks(h2h_rows, home_short, away_short))

    # ---- 休整时长 ----
    def _rest(entries: list[dict]) -> Optional[int]:
        stamps = [int(e["timestamp"]) for e in entries if e.get("timestamp")]
        if not stamps or kickoff_ts is None:
            return None
        return int((kickoff_ts - max(stamps)) // 3600)

    pack["rest_analysis"] = {"home_rest_hours": _rest(per_side["home"]["entries"]),
                             "away_rest_hours": _rest(per_side["away"]["entries"])}

    # ---- 开球后赛程（前瞻） ----
    for side, team_short in (("home", home_short), ("away", away_short)):
        later = [row for row in _team_matches(team_short)
                 if kickoff_ts is not None and row.get("_ts") and row["_ts"] > kickoff_ts]
        later.sort(key=lambda r: r["_ts"])
        pack[f"{side}_future"] = [{
            "fixture_id": _pub(row.get("fixture_id")),
            "league_id": _pub(row.get("league_id")),
            "season_year": row.get("season"),
            "opponent_id": _pub(row.get("away_team_id") if str(row.get("home_team_id")) == team_short
                                else row.get("home_team_id")),
            "is_home": str(row.get("home_team_id")) == team_short,
            "time": _bj(row.get("_ts"), "%Y-%m-%d %H:%M"),
            "status": row.get("status"),
            "opponent_name": (row.get("away_name_zh") or row.get("away_name")
                              if str(row.get("home_team_id")) == team_short
                              else row.get("home_name_zh") or row.get("home_name")),
            "league_name": row.get("league_name_zh") or row.get("league_name"),
        } for row in later[:PACK_FUTURE_LIMIT]] or None

    # ---- 名单与伤停（导入库有表就填） ----
    for side, team_short in (("home", home_short), ("away", away_short)):
        players = _query("SELECT player_name, number, position, age FROM squads"
                         " WHERE team_id = ? ORDER BY number", (team_short,))
        if players:
            groups: dict[str, list[str]] = {}
            for player in players:
                position = str(player.get("position") or "其他")
                number = player.get("number")
                groups.setdefault(position, []).append(
                    f"{player['player_name']}({number})" if number else str(player["player_name"]))
            pack[f"{side}_team_squad"] = {
                "full_list": "; ".join(f"{pos}: {', '.join(names)}" for pos, names in groups.items()),
                "manager": None, "player_count": len(players), "squad_data_as_of": None,
                "ratings": None, "predicted_lineup": None, "injuries_summary": None}
        latest = _query("SELECT MAX(snapshot_date) AS d FROM injuries WHERE team_id = ?",
                        (team_short,))
        snapshot = (latest[0] or {}).get("d") if latest else None
        injuries = _query("SELECT player_name, injury_type, status, expected_return FROM injuries"
                          " WHERE team_id = ? AND IFNULL(snapshot_date,'') = IFNULL(?, '')",
                          (team_short, snapshot)) if snapshot else []
        pack[f"{side}_injuries"] = [{"player_name": r.get("player_name"),
                                      "injury_type": r.get("injury_type"),
                                      "expected_return": r.get("expected_return"),
                                      "is_doubtful": None if r.get("status") is None else r.get("status")}
                                     for r in injuries] or None
        if pack[f"{side}_team_squad"] is None:
            notes.append(f"{side}_team_squad 为空：导入库没有该队名单（squads 表）")
        if pack[f"{side}_injuries"] is None:
            notes.append(f"{side}_injuries 为空：导入库没有该队伤停快照（injuries 表）——缺失不等于无伤停")

    # ---- 市场参考值（导入 odds 表） ----
    odds_rows = _query("SELECT bookmaker, market, selection, odd_value, updated_at FROM odds"
                       " WHERE fixture_id = ? ORDER BY market, bookmaker, selection", (short,))
    by_book: dict[str, dict[str, Any]] = {}
    stamps2: dict[str, Any] = {}
    for row in odds_rows:
        stamp = _kickoff_ts({"kickoff_ts": row.get("updated_at")})
        if stamp is not None and kickoff_ts is not None and stamp >= kickoff_ts:
            continue  # 开球后才写入的报价属赛后信息，赛前视角不采用
        if str(row.get("market") or "").strip().lower() != "1x2":
            continue
        selection = str(row.get("selection") or "").strip().lower()
        key = {"home": "home", "1": "home", "draw": "draw", "x": "draw",
               "away": "away", "2": "away"}.get(selection)
        if key is None or row.get("odd_value") is None:
            continue
        book = str(row.get("bookmaker") or "未标注机构")
        by_book.setdefault(book, {})[key] = row["odd_value"]
        stamps2.setdefault(book, row.get("updated_at"))
    listing = [{"bookmaker_name": book, "home": v["home"], "draw": v["draw"], "away": v["away"],
                "opening_ts": stamps2.get(book)}
               for book, v in sorted(by_book.items()) if {"home", "draw", "away"} <= set(v)]
    if listing:
        pack["odds"] = {"bookmaker": listing[0]["bookmaker_name"], "market": "1x2"}
        pack["odds_opening_list"] = listing
        # 导入库没有变动序列：只按快照给 1x2 当前值，空壳机构一律不输出
        providers = {book: {"id": None, "markets": {
            "1x2": {"current": f"{v['home']}|{v['draw']}|{v['away']}", "history": []}}}
            for book, v in by_book.items() if {"home", "draw", "away"} <= set(v)}
        pack["odds_analysis"] = {"data_source": "本地导入 odds 表（1x2 快照，无变动序列）",
                                 "providers": providers}
    else:
        notes.append("odds/odds_opening_list 为空：导入库没有该场的 1x2 指数记录")

    # ---- 赛后块（唯一允许出现本场比分的字段） ----
    pack["postmatch"] = {
        "status": _status_of(fixture.get("status")),
        "home_goals": int(fixture["home_goals"]) if finished and fixture.get("home_goals") is not None else None,
        "away_goals": int(fixture["away_goals"]) if finished and fixture.get("away_goals") is not None else None,
        "halftime": ({"home": fixture.get("halftime_home"), "away": fixture.get("halftime_away")}
                     if fixture.get("halftime_home") is not None else None),
    }
    # 竞彩字段（导入库这里有 lottery_code 列）
    pack["lottery_info"] = {"source": f"{SOURCE}_import", "handicap": None,
                            "cid": fixture.get("lottery_code") or None}
    notes.append("postmatch 只供赛后复盘：赛前提示词不要引用它")

    final = {key: pack.get(key) for key in PACK_FIELDS}
    for key, value in pack.items():
        if key not in final:
            final[key] = value
    final["custom_fields"] = _parse_custom_fields(fixture.get("fixture_custom_fields"))
    missing_fields = [key for key in PACK_FIELDS if final.get(key) is None]
    final["pack_meta"] = {
        "spec": PACK_SPEC,
        "source": SOURCE,
        "source_plugin": "official-local-import",
        "fixture_id": final.get("fixture_id"),
        "built_at": datetime.now(_PACK_TZ).replace(microsecond=0).isoformat(),
        "is_full_pack": False,
        "missing": missing_fields,
        "notes": [text for text in notes if str(text or "").strip()],
        "custom_field_defs": _load_custom_field_defs(),
    }
    filled = len(PACK_FIELDS) - len(missing_fields)
    return _ok(final, what, missing, alternative, status="full",
               extra=f"字段 {filled}/{len(PACK_FIELDS)} 有值，缺失 {len(missing_fields)} 项")


if __name__ == "__main__":
    sys.stderr.write(f"[{SOURCE}] 数据源插件启动，数据文件 {DB_PATH}\n")
    sys.stderr.flush()
    mcp.run(transport="stdio")
