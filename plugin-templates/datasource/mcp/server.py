"""
球小策 Studio L2 数据源插件样例：qxc.datasource.v1 标准接口（stdio FastMCP 服务）

所属：plugin-templates/datasource/mcp/server.py
职责：演示一个**可直接安装**的数据源插件——实现 qxc.datasource.v1 的全部必选工具，
数据来自本插件自带的 sample_fixtures.csv（虚构球队与比赛，与任何真实俱乐部无关）。

要点：
- 传输 stdio（由足球数据门面以子进程方式拉起），stdout 只跑 JSON-RPC，日志写 stderr；
- 每个工具返回 MCP 契约：成功 {data, source, coverage, ai_note}，失败 {data: null, source, error, ai_note}；
- 实体 ID 一律带源前缀字符串（sample:S01 / sample:S-M01），名称只用于展示与检索；
- 只读：不写任何文件、不联网；可选工具（伤停/阵容/指数/榜单等）本样例不实现，
  在 ds_capabilities.tools 里如实声明，不要做空实现。

契约来源：plugin-sdk/schemas/datasource.v1.json 与 ai-docs 的插件开发任务书。
"""

from __future__ import annotations

import csv
import os
import sys
from typing import Any, Optional

from fastmcp import FastMCP

SOURCE = "sample"
PREFIX = "sample:"
SPEC_VERSION = "qxc.datasource.v1"

# 数据文件：插件目录下 data/sample_fixtures.csv（宿主机注入 QXC_PLUGIN_DIR；本地直跑时回退相对路径）
PLUGIN_DIR = os.environ.get("QXC_PLUGIN_DIR") or os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))
)
DATA_FILE = os.path.join(PLUGIN_DIR, "data", "sample_fixtures.csv")

mcp = FastMCP("qxc-plugin-sample-datasource")

REQUIRED_TOOLS = [
    "ds_capabilities",
    "search_teams",
    "get_team",
    "search_leagues",
    "list_fixtures",
    "get_fixture",
    "get_team_recent_fixtures",
    "get_h2h",
]
UNSUPPORTED_TOOLS = [
    "get_team_injuries",
    "get_team_squad",
    "get_fixture_odds",
    "get_odds_movements",
    "get_match_pack",
    "get_standings",
]

# 稳定错误码（调用方据此分支，不解析文案）
E_NOT_FOUND = "ENTITY_NOT_FOUND"
E_INVALID_ARGUMENT = "INVALID_ARGUMENT"
E_DATA_BROKEN = "DATASOURCE_DATA_BROKEN"
E_UNSUPPORTED = "CAPABILITY_UNSUPPORTED"

# --- 契约助手：与 plugin-sdk/python/qxc_plugin_sdk/envelope.py 等价（模板自包含） ---
_MISSING_POLICY = "数据缺失时如实说明「暂无」，禁止凭训练知识补全。"
# 措辞合规替换表：把上游沿用词换成合规口径
_VOCAB = (("盘口线", "大小球线"), ("盘口", "大小球线"), ("赔率", "指数"),
          ("庄家", "机构"), ("水位", "指数值"))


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


def _ok(data: Any, what: str, missing: str, alternative: str,
        status: str = "full", reason: str = "", extra: str = "") -> dict:
    """成功外壳：数据 + 来源 + 覆盖度 + 三段式说明。"""
    if status not in ("full", "partial", "empty"):
        status = "full"
    return {
        "data": data,
        "source": SOURCE,
        "coverage": {
            "status": status,
            "reason": "" if status == "full" else (_sanitize(reason) or "数据源未标注缺失原因，按缺失处理"),
        },
        "ai_note": _note(what, missing, alternative, extra),
    }


def _fail(error_type: str, fix: str, what: str, missing: str,
          alternative: str, extra: str = "") -> dict:
    """失败外壳：data 固定为 null + 稳定错误码 + 可直接执行的处置。"""
    return {
        "data": None,
        "source": SOURCE,
        "error": {"type": error_type, "fix": _sanitize(fix)},
        "ai_note": _note(what, missing, alternative, extra),
    }


def _judge(rows: list, limit: int, cap: int, empty_reason: str) -> tuple[str, str, str]:
    """列表型结果的覆盖度：空 → empty（带真实原因）；达到上限 → partial。"""
    if not rows:
        return "empty", empty_reason, "0 条"
    if len(rows) >= min(limit, cap):
        hit = min(limit, cap)
        return "partial", f"本次结果达到单次上限 {hit} 条，可能还有更多数据未返回（cap={hit}）", f"返回 {hit} 条（已达上限）"
    return "full", "", f"返回 {len(rows)} 条"


# --- 数据层（只读 CSV，按 mtime 缓存） ----------------------------------------------
_CACHE: dict[str, Any] = {"stamp": None, "rows": []}


class _BadId(Exception):
    """ID 前缀不合法（内部异常，转成失败外壳）。"""


def _strip(entity_id: Any, kind: str = "实体") -> str:
    """把带前缀的实体 ID 还原成 CSV 内的短 ID。

    接受 `sample:S01` 与裸 `S01` 两种写法（返回一律带前缀）；前缀不是本数据源的抛 _BadId。
    """
    raw = str(entity_id or "").strip()
    if not raw:
        raise _BadId(f"{kind} ID 不能为空")
    if ":" in raw:
        prefix, _, rest = raw.partition(":")
        if prefix != SOURCE:
            raise _BadId(f"{kind} ID 的前缀应为 {PREFIX}，实际是 {prefix}:")
        raw = rest.strip()
    if not raw:
        raise _BadId(f"{kind} ID 缺少数值部分")
    return raw


def _pub(short_id: str) -> str:
    """短 ID → 对外带前缀 ID。"""
    return short_id if short_id.startswith(PREFIX) else f"{PREFIX}{short_id}"


def _load_rows() -> list[dict]:
    """读取并规范化赛程 CSV；文件缺失/损坏抛 OSError/ValueError（由调用方转失败外壳）。"""
    try:
        stamp = (os.path.getmtime(DATA_FILE), os.path.getsize(DATA_FILE))
    except OSError:
        raise
    if _CACHE["stamp"] == stamp:
        return _CACHE["rows"]
    rows: list[dict] = []
    with open(DATA_FILE, encoding="utf-8", newline="") as f:
        for raw in csv.DictReader(f):
            home_goals = (raw.get("home_goals") or "").strip()
            away_goals = (raw.get("away_goals") or "").strip()
            rows.append({
                "fixture_id": (raw.get("fixture_id") or "").strip(),
                "league_id": (raw.get("league_id") or "").strip(),
                "league_name": (raw.get("league_name") or "").strip(),
                "season": (raw.get("season") or "").strip(),
                "date": (raw.get("date") or "").strip(),
                "kickoff_ts": (raw.get("kickoff_ts") or "").strip(),
                "home_team_id": (raw.get("home_team_id") or "").strip(),
                "home_team": (raw.get("home_team") or "").strip(),
                "away_team_id": (raw.get("away_team_id") or "").strip(),
                "away_team": (raw.get("away_team") or "").strip(),
                "home_goals": int(home_goals) if home_goals else None,
                "away_goals": int(away_goals) if away_goals else None,
                "status": (raw.get("status") or "").strip(),
            })
    rows.sort(key=lambda r: (r["kickoff_ts"], r["fixture_id"]))
    _CACHE["stamp"] = stamp
    _CACHE["rows"] = rows
    return rows


def _teams(rows: list[dict]) -> dict[str, dict]:
    """从赛程反推球队表：短 ID → {name, league_ids}（本样例不单独维护球队文件）。"""
    teams: dict[str, dict] = {}
    for row in rows:
        for side in ("home", "away"):
            tid = row[f"{side}_team_id"]
            if not tid:
                continue
            item = teams.setdefault(tid, {"team_id": tid, "name": row[f"{side}_team"], "league_ids": []})
            if row["league_id"] and row["league_id"] not in item["league_ids"]:
                item["league_ids"].append(row["league_id"])
    return teams


def _leagues(rows: list[dict]) -> dict[str, dict]:
    """从赛程反推联赛表：短 ID → {name, season}。"""
    leagues: dict[str, dict] = {}
    for row in rows:
        if not row["league_id"]:
            continue
        leagues.setdefault(row["league_id"], {
            "league_id": row["league_id"],
            "name": row["league_name"],
            "season": row["season"] or None,
        })
    return leagues


def _summary(row: dict) -> dict:
    """行 → 对外比赛摘要（ID 带前缀；未开赛的比分是 null，不是 0）。"""
    finished = row["status"] == "finished" and row["home_goals"] is not None and row["away_goals"] is not None
    return {
        "fixture_id": _pub(row["fixture_id"]),
        "league_id": _pub(row["league_id"]),
        "league_name": row["league_name"] or None,
        "season": row["season"] or None,
        "date": row["date"],
        "kickoff_ts": row["kickoff_ts"],
        "home_team_id": _pub(row["home_team_id"]),
        "home_team_name": row["home_team"] or None,
        "away_team_id": _pub(row["away_team_id"]),
        "away_team_name": row["away_team"] or None,
        "status": row["status"] or "scheduled",
        "home_goals": row["home_goals"] if finished else None,
        "away_goals": row["away_goals"] if finished else None,
        "score_text": f"{row['home_goals']}-{row['away_goals']}" if finished else None,
    }


def _data_error(exc: Exception) -> dict:
    """CSV 不可读时的统一失败外壳（数据源自身问题，不是调用方参数错）。"""
    return _fail(
        E_DATA_BROKEN,
        "确认插件包内 data/sample_fixtures.csv 存在且表头完整（可重新安装插件包，或用 --tree 审计包内容）",
        "赛程数据",
        f"插件自带的示例数据文件不可读：{type(exc).__name__}",
        "数据源不可用时应向用户如实说明，不要切到别的源后假装是本源数据",
        extra=f"文件 {DATA_FILE}",
    )


# --- 必选工具 1：能力声明 -----------------------------------------------------------
@mcp.tool
def ds_capabilities() -> dict:
    """声明本数据源实现了哪些工具、覆盖哪些联赛与时间范围、是否实时、是否计费。

    给什么：`data.tools`（可调用的工具名）、`data.unsupported_tools`（明确不支持的可选工具）、
    `data.leagues`（覆盖的联赛）、`data.time_range`（覆盖区间）、`data.realtime`、`data.metered`。
    何时会缺：数据文件不可读时返回失败外壳 `DATASOURCE_DATA_BROKEN`；联赛为空表示本数据源不按联赛划分。
    缺了改用：先看 `data.tools` 再决定调哪个工具；不支持的可选工具改用其他数据源或如实说明「暂无」。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    try:
        rows = _load_rows()
    except (OSError, ValueError) as exc:
        return _data_error(exc)
    leagues = list(_leagues(rows).values())
    dates = sorted({r["date"] for r in rows if r["date"]})
    return _ok(
        {
            "spec_version": SPEC_VERSION,
            "source_name": SOURCE,
            "entity_prefix": SOURCE,   # 实体 ID 前缀（对外 ID 形如 sample:S01）
            "tools": list(REQUIRED_TOOLS),
            "unsupported_tools": list(UNSUPPORTED_TOOLS),
            "leagues": [
                {"league_id": _pub(item["league_id"]), "name": item["name"],
                 "season": item["season"], "country": None}
                for item in leagues
            ],
            "time_range": {"from": dates[0] if dates else None, "to": dates[-1] if dates else None},
            "realtime": False,
            "metered": False,
            "timezone": "Asia/Shanghai",
            "notes": "样例数据源：虚构球队与比赛，仅演示 qxc.datasource.v1 契约；不含伤停、阵容、指数、榜单。",
        },
        "能力声明 data.tools / data.unsupported_tools / data.leagues / data.time_range / data.realtime / data.metered",
        "数据文件不可读时返回失败外壳；leagues 为空表示不按联赛划分",
        "按 data.tools 决定调用哪个工具；不支持的选项见 data.unsupported_tools",
        extra=f"联赛 {len(leagues)} 个，比赛 {len(rows)} 场",
    )


# --- 必选工具 2：检索球队 -----------------------------------------------------------
@mcp.tool
def search_teams(keyword: str = "", limit: int = 10) -> dict:
    """按名称关键词检索球队，返回 canonical team_id 供后续精确查询。

    给什么：`data[].team_id`（带前缀 ID，后续精确查询都用它）、`data[].name`、`data[].league_ids`。
    何时会缺：关键词无命中时返回空数组（coverage=empty）；keyword 传空串表示列出前 limit 支球队。
    缺了改用：换更短或更常见的关键词重试；仍为空就如实说明「本数据源未收录该球队」，禁止编造 ID。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    try:
        rows = _load_rows()
    except (OSError, ValueError) as exc:
        return _data_error(exc)
    teams = list(_teams(rows).values())
    key = (keyword or "").strip().lower()
    hits = [t for t in teams if not key or key in t["name"].lower() or key in t["team_id"].lower()]
    hits = hits[:eff]
    data = [
        {"team_id": _pub(t["team_id"]), "name": t["name"], "name_zh": t["name"],
         "country": None, "league_ids": [_pub(x) for x in t["league_ids"]]}
        for t in hits
    ]
    status, reason, extra = _judge(
        data, eff, cap,
        f"关键词「{keyword}」在本样例数据源没有命中任何球队（样例只含少量虚构球队）" if key
        else "样例数据源里没有任何球队记录（数据文件为空）",
    )
    return _ok(
        data,
        "球队候选 data[].team_id / name / league_ids",
        "关键词无命中时为空数组；keyword 为空串表示列出前 limit 支球队；本样例只含少量虚构球队",
        "换更短关键词重试；仍为空就如实说明未收录，禁止编造 team_id",
        status=status, reason=reason, extra=extra,
    )


# --- 必选工具 3：球队详情 -----------------------------------------------------------
@mcp.tool
def get_team(team_id: str) -> dict:
    """按 canonical team_id 取球队详情（含所属联赛与已完赛汇总）。

    给什么：`data.team_id`、`data.name`、`data.league_ids`、`data.stats`（场次/胜负/进失球/时间跨度）。
    何时会缺：team_id 不存在返回失败外壳 `ENTITY_NOT_FOUND`；只有未开赛比赛时 `data.stats.played=0`，
    说明本数据源还没有该队的完赛记录，不是"球队不存在"。
    缺了改用：先调 search_teams 拿 ID 再重试；要逐场数据用 `get_team_recent_fixtures`。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    try:
        short = _strip(team_id, "球队")
        rows = _load_rows()
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"team_id 需为带前缀的字符串，如 {PREFIX}S01；{exc}",
                     "球队详情", "参数不合法", "先调 search_teams 取回带前缀 ID 再重试")
    except (OSError, ValueError) as exc:
        return _data_error(exc)
    teams = _teams(rows)
    team = teams.get(short)
    if not team:
        return _fail(E_NOT_FOUND, f"先调 search_teams(keyword=...) 取回带前缀 team_id（如 {PREFIX}S01）再重试",
                     "球队详情", f"本数据源没有 team_id={team_id} 的球队",
                     "用 search_teams 按名称检索；仍无命中就如实说明未收录，禁止编造")
    played = wins = draws = losses = goals_for = goals_against = 0
    dates: list[str] = []
    for row in rows:
        if team["team_id"] not in (row["home_team_id"], row["away_team_id"]):
            continue
        if row["status"] != "finished" or row["home_goals"] is None or row["away_goals"] is None:
            continue
        is_home = row["home_team_id"] == team["team_id"]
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
        dates.append(row["date"])
    return _ok(
        {
            "team_id": _pub(team["team_id"]),
            "name": team["name"],
            "name_zh": team["name"],
            "country": None,
            "league_ids": [_pub(x) for x in team["league_ids"]],
            "venue_name": None,
            "founded": None,
            "stats": {
                "played": played, "wins": wins, "draws": draws, "losses": losses,
                "goals_for": goals_for, "goals_against": goals_against,
                "first_date": min(dates) if dates else None,
                "last_date": max(dates) if dates else None,
            },
        },
        "球队详情 data.team_id / name / league_ids / stats",
        "team_id 不存在返回失败外壳；只有未开赛比赛时 stats.played=0（不是球队不存在）",
        "先 search_teams 拿 ID；逐场数据用 get_team_recent_fixtures",
        status="full" if played else "partial",
        reason="" if played else "该队在本样例数据源还没有已完赛记录（只有未开赛赛程）",
        extra=f"已完赛 {played} 场",
    )


# --- 必选工具 4：检索联赛 -----------------------------------------------------------
@mcp.tool
def search_leagues(keyword: str = "", limit: int = 10) -> dict:
    """按名称关键词检索联赛/赛事，返回 canonical league_id。

    给什么：`data[].league_id`、`data[].name`、`data[].season`。
    何时会缺：关键词无命中时返回空数组；keyword 为空串表示列出前 limit 个联赛。
    缺了改用：换更短关键词重试；本样例只有少量虚构联赛，没有就如实说明「暂无」。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    try:
        rows = _load_rows()
    except (OSError, ValueError) as exc:
        return _data_error(exc)
    leagues = list(_leagues(rows).values())
    key = (keyword or "").strip().lower()
    hits = [x for x in leagues if not key or key in x["name"].lower() or key in x["league_id"].lower()]
    data = [
        {"league_id": _pub(x["league_id"]), "name": x["name"], "season": x["season"], "country": None}
        for x in hits[:eff]
    ]
    status, reason, extra = _judge(
        data, eff, cap,
        f"关键词「{keyword}」在本样例数据源没有命中任何联赛" if key else "样例数据源里没有任何联赛记录",
    )
    return _ok(data, "联赛候选 data[].league_id / name / season",
               "关键词无命中时为空数组；本样例只有少量虚构联赛",
               "换更短关键词重试；仍为空就如实说明未收录",
               status=status, reason=reason, extra=extra)


# --- 必选工具 5：赛程列表 -----------------------------------------------------------
@mcp.tool
def list_fixtures(date: Optional[str] = None, league_id: Optional[str] = None,
                  from_date: Optional[str] = None, to_date: Optional[str] = None,
                  limit: int = 20) -> dict:
    """按日期或联赛列赛程（未开赛的场次比分是 null，不是 0-0）。

    给什么：`data[].fixture_id`、`data[].league_id`、`data[].kickoff_ts`、`data[].home_team_id`、
    `data[].away_team_id`、`data[].status`、`data[].score_text`。
    何时会缺：该日期/联赛没有比赛时返回空数组（coverage=empty）；不传日期时取本数据源最新比赛日，
    真实原因是样例数据只覆盖 2026 年的几个比赛日，不是"今天没有比赛"。
    缺了改用：改传 date 或 league_id 缩小/调整范围；要单场细节用 `get_fixture`。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 100
    eff = max(1, min(int(limit or 20), cap))
    try:
        rows = _load_rows()
        league_short = _strip(league_id, "联赛") if league_id else ""
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"league_id 需为带前缀的字符串，如 {PREFIX}SL1；{exc}",
                     "赛程列表", "参数不合法", "先调 search_leagues 取回带前缀联赛 ID 再重试")
    except (OSError, ValueError) as exc:
        return _data_error(exc)
    picked = rows
    extra_note = ""
    if date:
        picked = [r for r in picked if r["date"] == str(date)]
    elif from_date or to_date:
        picked = [r for r in picked
                  if (not from_date or r["date"] >= str(from_date))
                  and (not to_date or r["date"] <= str(to_date))]
    else:
        latest = max((r["date"] for r in rows), default="")
        picked = [r for r in picked if r["date"] == latest] if latest else []
        extra_note = f"未指定日期，按本数据源最新比赛日 {latest or '（无）'} 返回" if latest else ""
    if league_short:
        picked = [r for r in picked if r["league_id"] == league_short]
    data = [_summary(r) for r in picked[:eff]]
    status, reason, extra = _judge(
        data, eff, cap,
        f"日期 {date} 在本样例数据源没有比赛" if date
        else (f"区间 {from_date or ''}~{to_date or ''} 在本样例数据源没有比赛" if (from_date or to_date)
              else "本样例数据源里没有任何赛程记录"),
    )
    return _ok(
        data,
        "赛程列表 data[].fixture_id / kickoff_ts / home_team_id / away_team_id / status / score_text",
        "该日期或联赛没有比赛时为空数组；样例只覆盖 2026 年少数比赛日",
        "改传 date / league_id 调整范围；单场细节用 get_fixture",
        status=status, reason=reason, extra="；".join(x for x in (extra_note, extra) if x),
    )


# --- 必选工具 6：单场详情 -----------------------------------------------------------
@mcp.tool
def get_fixture(fixture_id: str) -> dict:
    """按 fixture_id 取单场比赛详情（含比分与状态）。

    给什么：与赛程列表项相同字段，外加 `data.league_name`、`data.season`。
    何时会缺：fixture_id 不存在返回失败外壳 `ENTITY_NOT_FOUND`；未开赛的场次比分是 null（不要写成 0-0）。
    缺了改用：先调 `list_fixtures` 或 `get_team_recent_fixtures` 取回带前缀 fixture_id 再试。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    try:
        short = _strip(fixture_id, "比赛")
        rows = _load_rows()
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"fixture_id 需为带前缀的字符串，如 {PREFIX}S-M01；{exc}",
                     "单场详情", "参数不合法", "先调 list_fixtures 取回带前缀比赛 ID 再重试")
    except (OSError, ValueError) as exc:
        return _data_error(exc)
    for row in rows:
        if row["fixture_id"] == short:
            return _ok(_summary(row), "单场详情（fixture_id / kickoff_ts / status / score_text / 双方 ID）",
                       "未开赛场次的比分是 null，不是 0-0", "要整日赛程用 list_fixtures",
                       extra=f"{row['home_team']} vs {row['away_team']}")
    return _fail(E_NOT_FOUND, f"先调 list_fixtures(date=...) 或 get_team_recent_fixtures 取回带前缀 fixture_id 再重试",
                 "单场详情", f"本数据源没有 fixture_id={fixture_id} 的比赛",
                 "用 list_fixtures 按日期找；仍无命中就如实说明该场未收录，禁止编造比分")


# --- 必选工具 7：球队近期比赛 -------------------------------------------------------
@mcp.tool
def get_team_recent_fixtures(team_id: str, limit: int = 10,
                             before: Optional[str] = None) -> dict:
    """取某队最近若干场**已完赛**比赛（时间倒序，含主客场与结果）。

    给什么：`data[].fixture_id`、`data[].kickoff_ts`、`data[].home_team_id` / `away_team_id`、
    `data[].score_text`，可直接算近况与主客场拆分。
    何时会缺：该队没有已完赛记录时返回空数组（coverage=empty）；未开赛场次不在本工具范围，
    要查未来赛程请用 `list_fixtures`。
    缺了改用：放宽 before 或去掉该过滤；仍为空就说明该队在本源没有完赛记录。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    try:
        short = _strip(team_id, "球队")
        rows = _load_rows()
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"team_id 需为带前缀的字符串，如 {PREFIX}S01；{exc}",
                     "球队近期比赛", "参数不合法", "先调 search_teams 取回带前缀 ID 再重试")
    except (OSError, ValueError) as exc:
        return _data_error(exc)
    if short not in _teams(rows):
        return _fail(E_NOT_FOUND, f"先调 search_teams(keyword=...) 取回带前缀 team_id 再重试",
                     "球队近期比赛", f"本数据源没有 team_id={team_id} 的球队",
                     "用 search_teams 检索；仍无命中就如实说明未收录")
    picked = [
        r for r in rows
        if short in (r["home_team_id"], r["away_team_id"])
        and r["status"] == "finished"
        and (not before or r["date"] < str(before))
    ]
    picked.sort(key=lambda r: (r["kickoff_ts"], r["fixture_id"]), reverse=True)
    data = [_summary(r) for r in picked[:eff]]
    status, reason, extra = _judge(
        data, eff, cap, "该队在本样例数据源没有已完赛比赛（可能只有未开赛赛程）",
    )
    return _ok(data, "近期比赛 data[].fixture_id / kickoff_ts / 双方 ID / score_text（时间倒序）",
               "只含已完赛场次；该队没有完赛记录时为空数组",
               "查未来赛程用 list_fixtures；仍为空就说明本源没有该队完赛数据",
               status=status, reason=reason, extra=extra)


# --- 必选工具 8：历史交锋 -----------------------------------------------------------
@mcp.tool
def get_h2h(team_a_id: str, team_b_id: str, limit: int = 10) -> dict:
    """取两支球队的历史交锋（汇总 + 逐场，只统计已完赛场次）。

    给什么：`data.summary`（played / team_a_wins / draws / team_b_wins / goals_a / goals_b）
    与 `data.fixtures[]`（逐场摘要，时间倒序）。
    何时会缺：两队没有交锋记录时 `data.summary.played=0` 且 coverage=empty；样本很少时不要写趋势。
    缺了改用：先用 `get_team_recent_fixtures` 看两队各自的近况，再如实说明交锋样本不足。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    cap = 50
    eff = max(1, min(int(limit or 10), cap))
    try:
        short_a = _strip(team_a_id, "球队 A")
        short_b = _strip(team_b_id, "球队 B")
        rows = _load_rows()
    except _BadId as exc:
        return _fail(E_INVALID_ARGUMENT, f"两个 team_id 都要带前缀，如 {PREFIX}S01；{exc}",
                     "历史交锋", "参数不合法", "先调 search_teams 取回带前缀 ID 再重试")
    except (OSError, ValueError) as exc:
        return _data_error(exc)
    teams = _teams(rows)
    for short, label, original in ((short_a, "球队 A", team_a_id), (short_b, "球队 B", team_b_id)):
        if short not in teams:
            return _fail(E_NOT_FOUND, "先调 search_teams(keyword=...) 确认两队都存在于本数据源再重试",
                         "历史交锋", f"{label} team_id={original} 在本数据源不存在",
                         "用 search_teams 检索；查不到的队如实说明未收录，禁止编造交锋")
    if short_a == short_b:
        return _fail(E_INVALID_ARGUMENT, "传两支不同的球队 ID（同一支球队没有交锋记录）",
                     "历史交锋", "两参数是同一支球队", "分别用两个队的 team_id 重试")
    played = wins_a = draws = wins_b = goals_a = goals_b = 0
    picked = []
    for row in rows:
        pair = {row["home_team_id"], row["away_team_id"]}
        if pair != {short_a, short_b}:
            continue
        if row["status"] != "finished" or row["home_goals"] is None or row["away_goals"] is None:
            continue
        played += 1
        is_a_home = row["home_team_id"] == short_a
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
        picked.append(row)
    picked.sort(key=lambda r: (r["kickoff_ts"], r["fixture_id"]), reverse=True)
    data = {
        "team_a": {"team_id": _pub(short_a), "name": teams[short_a]["name"], "name_zh": teams[short_a]["name"]},
        "team_b": {"team_id": _pub(short_b), "name": teams[short_b]["name"], "name_zh": teams[short_b]["name"]},
        "summary": {"played": played, "team_a_wins": wins_a, "draws": draws, "team_b_wins": wins_b,
                    "goals_a": goals_a, "goals_b": goals_b},
        "fixtures": [_summary(r) for r in picked[:eff]],
    }
    return _ok(
        data,
        "交锋汇总 data.summary（played / 胜负 / 进球）与逐场 data.fixtures[]",
        "两队没有已完赛交锋时 played=0 且 coverage=empty；样本很少时不要写趋势",
        "改用 get_team_recent_fixtures 看各自近况，并如实说明交锋样本不足",
        status="full" if played else "empty",
        reason="" if played else "本样例数据源里这两队没有已完赛的交锋记录",
        extra=f"交锋 {played} 场",
    )


if __name__ == "__main__":
    # stdio 传输：由足球数据门面以子进程方式拉起。日志一律 stderr，stdout 只跑 JSON-RPC。
    sys.stderr.write(f"[{SOURCE}] 数据源插件启动，数据文件 {DATA_FILE}\n")
    sys.stderr.flush()
    mcp.run(transport="stdio")
