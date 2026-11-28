"""
球小策 Studio：标准数据包（qxc.matchpack.v1）通用组装助手。

所属：mcp-football/matchpack.py（football-data 门面内部模块，不单独对外注册工具）。
职责：
1. 定义标准数据包的字段集合（以主项目数据包结构为准，另加 Studio 的 `postmatch` 与 `pack_meta`）；
2. 把数据源插件（或门面兜底组装）给出的半成品补齐成统一形状：缺的键保留键名、值为 null，
   实体 ID 一律补成带数据源前缀的字符串；
3. 统计缺失字段（`pack_meta.missing`），按缺失比例给出 coverage（full|partial|empty）与原因；
4. 提供门面兜底组装所需的通用计算助手（近况行、赛季统计、交锋汇总、休息时长、天气、积分榜推算）；
5. 提供 `assemble_with_basic_tools()`：用基础工具（get_fixture / 近况 / 交锋 / 伤停 / 阵容 / 指数）
   给未实现 `get_match_pack` 的数据源拼出标准数据包。

为什么要有这一层：数据源插件各写一套组装必然漂移。门面集中做「补齐 + 前缀 + 缺失统计 + 覆盖度」，
才能在同一个地方保证四条契约成立——字段集合固定、缺失显式（null 而非 0/空串）、ID 带前缀、
覆盖度可读。插件只负责如实给本源能拿到的字段，门面不替任何源编造数值。

口径与底线：
- **赛前视角**：所有赛前字段只用开球时刻之前可得的数据；本场比分只允许出现在 `postmatch`；
- 缺失一律 null，并进 `pack_meta.missing`，禁止用 0 或空串冒充缺失；
- 派生值必须能由本源数据算出来（近况、场均、休息小时数、积分榜名次），口径不明的派生值留空。

最后更新：2026-10-28
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Optional

PACK_SPEC = "qxc.matchpack.v1"
TZ_CN = timezone(timedelta(hours=8))

# 标准数据包字段集合：以主项目数据包为准（顺序即展示顺序），末尾两个是 Studio 扩展。
# 顶层键必须全部出现——拿不到就是 null 并列进 pack_meta.missing。
PACK_FIELDS: tuple[str, ...] = (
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

# 顶层实体 ID 字段（一律 <源前缀>:<源内ID>）
PACK_ID_FIELDS: tuple[str, ...] = ("fixture_id", "league_id", "home_team_id", "away_team_id")

# 列表型字段里需要补前缀的子字段（键 = 顶层字段名，值 = 子字段名）
PACK_LIST_ID_FIELDS: dict[str, tuple[str, ...]] = {
    "home_form": ("fixture_id", "opponent_id", "league_id"),
    "away_form": ("fixture_id", "opponent_id", "league_id"),
    "h2h_lastn_list": ("fixture_id", "opponent_id", "league_id"),
    "h2h_lastn_list_norm": ("fixture_id", "opponent_id", "league_id"),
    "home_future": ("fixture_id", "opponent_id", "league_id"),
    "away_future": ("fixture_id", "opponent_id", "league_id"),
}

# 兜底组装的规模口径（写进文档，与字段说明一致）
FORM_LIMIT = 10        # 近况取开球前最近 N 场
H2H_LASTN = 10         # 交锋近 N 场汇总
FUTURE_LIMIT = 3       # 开球后最近 N 场赛程
RECENT_LIMIT = 50      # 向数据源要近况/交锋时的取数上限（再本地按开球时刻过滤）

# coverage 口径：按「缺失字段数 / 标准字段总数」判断
COVERAGE_EMPTY_RATIO = 0.9   # 缺失 ≥ 90% 视为 empty（几乎没有可用内容）

# 兜底组装时各字段的技术统计子项（本源没有技术统计时留 null，不填 0）
_STATS_TECH_FIELDS: tuple[str, ...] = (
    "shots_pg", "shots_on_target_pg", "possession_pct", "corners_pg", "fouls_pg",
    "yellow_cards_pg", "red_cards_pg", "shots_on_target_ratio_pct", "passes_accuracy_pct",
    "shots_off_target_pg", "blocked_shots_pg", "shots_inside_box_pg",
    "shots_outside_box_pg", "offsides_pg", "saves_pg", "passes_pg", "yellow_cards_total",
)


class PackAssemblyError(RuntimeError):
    """兜底组装无法继续（比赛不存在、数据源整体不可用）。

    Attributes:
        error_type: 稳定错误码（ENTITY_NOT_FOUND / DATASOURCE_UNAVAILABLE …）
        fix: 可直接执行的处置
    """

    def __init__(self, error_type: str, message: str, fix: str) -> None:
        """记录错误码、中文原因与可执行处置。"""
        super().__init__(message)
        self.error_type = error_type
        self.fix = fix


# ---------------------------------------------------------------------------
# 时间与文本
# ---------------------------------------------------------------------------

def now_text() -> str:
    """当前北京时间（RFC 3339，带 +08:00 偏移）。"""
    return datetime.now(TZ_CN).replace(microsecond=0).isoformat()


def kickoff_text(ts: Any) -> Optional[str]:
    """开球时刻（epoch 秒）→ 「YYYY-MM-DD HH:MM:SS」（北京时间，与主项目样本口径一致）。"""
    value = to_ts(ts)
    if value is None:
        return None
    return datetime.fromtimestamp(value, TZ_CN).strftime("%Y-%m-%d %H:%M:%S")


def short_text(ts: Any) -> Optional[str]:
    """开球时刻 → 「YYYY-MM-DD HH:MM」（近况/交锋逐场的时间口径）。"""
    value = to_ts(ts)
    if value is None:
        return None
    return datetime.fromtimestamp(value, TZ_CN).strftime("%Y-%m-%d %H:%M")


def to_ts(value: Any) -> Optional[int]:
    """把各种各样的时间值转成 epoch 秒（无法解析返回 None）。

    支持：整数/数字字符串、RFC 3339（带偏移或 Z）、`YYYY-MM-DD HH:MM[:SS]`、`YYYY-MM-DD`。
    无时区信息的时间按北京时间解释——各数据源的时间字段一律是北京时间口径。
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    probe = text.replace("Z", "+00:00")
    try:
        stamp = datetime.fromisoformat(probe)
    except ValueError:
        for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                stamp = datetime.strptime(text[:19] if "%H" in pattern else text[:10], pattern)
                break
            except ValueError:
                continue
        else:
            return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=TZ_CN)
    return int(stamp.timestamp())


def row_ts(row: dict) -> Optional[int]:
    """一行赛程的开球时间戳（依次尝试 timestamp / kickoff_ts / kickoff / date）。"""
    for key in ("timestamp", "kickoff_ts", "kickoff", "date"):
        value = to_ts((row or {}).get(key))
        if value is not None:
            return value
    return None


def _text(value: Any) -> Optional[str]:
    """取值并清理成非空字符串；空值返回 None（缺失就是 None，不写空串）。"""
    if value is None:
        return None
    out = str(value).strip()
    return out or None


# ---------------------------------------------------------------------------
# 实体 ID 前缀
# ---------------------------------------------------------------------------

def with_prefix(prefix: str, value: Any) -> Optional[str]:
    """把裸 ID 补成 `<前缀>:<ID>`（已是带前缀字符串则原样返回；空值保持 None）。"""
    text = _text(value)
    if text is None:
        return None
    if ":" in text:
        return text
    if not prefix:
        return text
    return f"{prefix}:{text}"


def prefix_ids(pack: dict, prefix: str) -> dict:
    """把数据包里的实体 ID（顶层 + 已知列表子字段）统一补成带前缀字符串。

    Args:
        pack: 数据包（就地修改并返回）。
        prefix: 数据源实体前缀（demo / local / qxc / 第三方前缀）。
    Returns:
        同一个 dict（便于链式调用）。
    """
    for key in PACK_ID_FIELDS:
        if key in pack:
            pack[key] = with_prefix(prefix, pack[key])
    for key, sub_fields in PACK_LIST_ID_FIELDS.items():
        rows = pack.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            for sub in sub_fields:
                if sub in row:
                    row[sub] = with_prefix(prefix, row[sub])
    for key in ("home_team_squad", "away_team_squad"):
        block = pack.get(key)
        if not isinstance(block, dict):
            continue
        for row in (block.get("future_fixtures") or []):
            if isinstance(row, dict):
                for sub in ("fixture_id", "opponent_id", "league_id"):
                    if sub in row:
                        row[sub] = with_prefix(prefix, row[sub])
    return pack


# ---------------------------------------------------------------------------
# 缺失统计与覆盖度
# ---------------------------------------------------------------------------

def missing_fields(pack: dict) -> list[str]:
    """按标准字段顺序列出值为 null/缺失的字段名（空列表/空对象算「有值」，不列）。"""
    out: list[str] = []
    for key in PACK_FIELDS:
        if (pack or {}).get(key) is None:
            out.append(key)
    return out


def coverage_by_missing(missing: Iterable[str], total: Optional[int] = None) -> tuple[str, str]:
    """按缺失比例给出（status, reason）。

    Raises: 无（比例口径见 COVERAGE_EMPTY_RATIO 注释）。
    """
    names = list(missing or [])
    base = int(total or len(PACK_FIELDS)) or len(PACK_FIELDS)
    if not names:
        return "full", ""
    ratio = len(names) / base
    reason = f"标准数据包共 {base} 个字段，本次缺失 {len(names)} 个（{ratio * 100:.0f}%）：" \
             f"{'、'.join(names[:8])}{' 等' if len(names) > 8 else ''}"
    if ratio >= COVERAGE_EMPTY_RATIO:
        return "empty", reason + "；该数据源对本场几乎没有可用字段，须如实说明「暂无」"
    return "partial", reason


def pack_meta_block(*, source: str, source_plugin: Optional[str], fixture_id: str,
                    built_at: str, is_full_pack: bool, missing: list[str],
                    notes: Optional[Iterable[str]] = None,
                    custom_field_defs: Optional[dict[str, Any]] = None) -> dict:
    """组装 pack_meta（Studio 扩展字段，见 ai-docs 的标准数据包字段说明）。"""
    meta: dict[str, Any] = {
        "spec": PACK_SPEC,
        "source": source,
        "source_plugin": source_plugin or source,
        "fixture_id": fixture_id,
        "built_at": built_at,
        "is_full_pack": bool(is_full_pack),
        "missing": list(missing),
        "notes": [str(x) for x in (notes or []) if str(x or "").strip()],
    }
    if isinstance(custom_field_defs, dict):
        meta["custom_field_defs"] = dict(custom_field_defs)
    return meta


def normalize_pack(pack: Any, *, source: str, source_plugin: Optional[str], fixture_id: str,
                   prefix: str = "", is_full_pack: Optional[bool] = None,
                   notes: Optional[Iterable[str]] = None, built_at: Optional[str] = None) -> dict:
    """把插件（或兜底组装）给出的数据包补齐成标准形状并补 pack_meta。

    Args:
        pack: 半成品数据包（可是 dict，也可是含 data 键的外壳被调用方解好后传入）。
        source: 来源标签（demo / qxc_cloud / local / 第三方 source_name）。
        source_plugin: 数据源插件 id（内置为 builtin-demo 等）。
        fixture_id: 带前缀的比赛 ID（以门面入参为准，覆盖包内值）。
        prefix: 实体前缀；给了就统一补前缀（插件已补过也不重复）。
        is_full_pack: 是否完整数据包；None 时沿用包内 pack_meta 的声明，缺省 False。
        notes: 追加说明（会与包内已有 notes 合并）。
        built_at: 生成时刻；缺省取当前北京时间。
    Returns:
        标准数据包（含 pack_meta），顶层键齐全、缺失值为 None。
    """
    raw = pack if isinstance(pack, dict) else {}
    out: dict[str, Any] = {}
    for key in PACK_FIELDS:
        value = raw.get(key)
        out[key] = value
    # 源侧多给的键保留（不额外改写结构），排在标准字段之后
    for key, value in raw.items():
        if key not in out and key != "pack_meta":
            out[key] = value
    meta_in = raw.get("pack_meta") if isinstance(raw.get("pack_meta"), dict) else {}
    if prefix:
        prefix_ids(out, prefix)
    out["fixture_id"] = fixture_id
    missing = missing_fields(out)
    merged_notes: list[str] = []
    for item in list(meta_in.get("notes") or []) + list(notes or []):
        text = str(item or "").strip()
        if text and text not in merged_notes:
            merged_notes.append(text)
    full_flag = bool(meta_in.get("is_full_pack")) if is_full_pack is None else bool(is_full_pack)
    raw_cf_defs = meta_in.get("custom_field_defs")
    cf_defs = dict(raw_cf_defs) if isinstance(raw_cf_defs, dict) else None
    out["pack_meta"] = pack_meta_block(
        source=source, source_plugin=source_plugin, fixture_id=fixture_id,
        built_at=built_at or str(meta_in.get("built_at") or now_text()),
        is_full_pack=full_flag, missing=missing, notes=merged_notes,
        custom_field_defs=cf_defs)
    return out


# ---------------------------------------------------------------------------
# 行级助手（兜底组装用；各数据源的基础工具返回结构不同，这里做保守取值）
# ---------------------------------------------------------------------------

def _side_name(row: dict, side: str) -> Optional[str]:
    """一行赛程里某一侧的中文名优先，其次英文/原语言名。"""
    for key in (f"{side}_zh", f"{side}_team_name", f"{side}_name", f"{side}_team"):
        text = _text(row.get(key))
        if text:
            return text
    return None


def _side_id(row: dict, side: str, prefix: str) -> Optional[str]:
    """一行赛程里某一侧的带前缀球队 ID。"""
    return with_prefix(prefix, row.get(f"{side}_team_id"))


def is_finished(row: dict) -> bool:
    """该行是否已完赛（status 契约值或 status_short 原始值都认）。"""
    status = str(row.get("status") or "").strip().lower()
    short = str(row.get("status_short") or "").strip().upper()
    return status == "finished" or short in ("FT", "AET", "PEN", "AWD", "WO")


_STATUS_MAP = {"FT": "finished", "AET": "finished", "PEN": "finished", "AWD": "finished",
               "WO": "finished", "NS": "scheduled", "TBD": "scheduled", "PST": "postponed",
               "CANC": "cancelled", "ABD": "cancelled"}


def contract_status(row: dict) -> Optional[str]:
    """一行赛程的契约状态（scheduled / live / finished / postponed / cancelled）。

    数据源的 status 可能是契约值，也可能是原始短码（FT/NS/2H…）；两种都认，
    原始状态码另由调用方按需保留。无状态时返回 None（不写「scheduled」冒充）。
    """
    status = str(row.get("status") or "").strip().lower()
    short = str(row.get("status_short") or "").strip().upper()
    if status in ("scheduled", "live", "finished", "postponed", "cancelled"):
        if status == "live" and short in _STATUS_MAP:
            return _STATUS_MAP[short]
        return status
    if not short:
        return None
    return _STATUS_MAP.get(short, "live")


def goals_of(row: dict) -> tuple[Optional[int], Optional[int]]:
    """一行赛程的（主队进球, 客队进球）；未完赛/缺失返回 (None, None)。"""
    if not is_finished(row):
        return None, None
    home, away = row.get("home_goals"), row.get("away_goals")
    if home is None or away is None:
        return None, None
    try:
        return int(home), int(away)
    except (TypeError, ValueError):
        return None, None


def form_entry(row: dict, team_id: str, prefix: str = "") -> Optional[dict]:
    """把一行已完赛赛程转成近况/交锋逐场条目（字段对齐主项目样本）。

    Args:
        row: 数据源返回的比赛摘要（需含双方 ID、比分、开球时间）。
        team_id: 视角球队的带前缀 ID（决定 is_home / goals_for）。
        prefix: 实体前缀（用于补 opponent_id）。
    Returns:
        近况条目；比分缺失返回 None（不编造）。
    """
    home_goals, away_goals = goals_of(row)
    if home_goals is None:
        return None
    home_id = _side_id(row, "home", prefix)
    away_id = _side_id(row, "away", prefix)
    wanted = str(team_id)
    if str(home_id) == wanted:
        is_home, opponent_id = True, away_id
        opponent_name = _side_name(row, "away")
        goals_for, goals_against = home_goals, away_goals
    elif str(away_id) == wanted:
        is_home, opponent_id = False, home_id
        opponent_name = _side_name(row, "home")
        goals_for, goals_against = away_goals, home_goals
    else:
        return None
    if goals_for > goals_against:
        result = "W"
    elif goals_for == goals_against:
        result = "D"
    else:
        result = "L"
    stamp = row_ts(row)
    return {
        "fixture_id": with_prefix(prefix, row.get("fixture_id")),
        "opponent_id": opponent_id,
        "is_home": is_home,
        "goals_for": goals_for,
        "goals_against": goals_against,
        "result": result,
        "timestamp": stamp,
        "league_name": _text(row.get("league_zh")) or _text(row.get("league_name")),
        "xg_for": None,
        "xg_against": None,
        "xgot_for": None,
        "xgot_against": None,
        "big_chance_for": None,
        "big_chance_against": None,
        "big_chance_missed_for": None,
        "big_chance_missed_against": None,
        "opponent_name": opponent_name,
        "time": short_text(stamp),
        "date": short_text(stamp),
        "opponent_rank": None,
        "rank_weight": None,
    }


def form_rows(rows: Iterable[dict], team_id: str, before_ts: Optional[int],
              limit: int = FORM_LIMIT, prefix: str = "") -> list[dict]:
    """筛出某队开球前的最近若干场已完赛比赛，转成近况条目（时间倒序）。"""
    picked: list[dict] = []
    for row in rows or []:
        if not isinstance(row, dict) or not is_finished(row):
            continue
        stamp = row_ts(row)
        if stamp is None or (before_ts is not None and stamp >= before_ts):
            continue
        entry = form_entry(row, team_id, prefix)
        if entry is not None:
            picked.append(entry)
    picked.sort(key=lambda x: x.get("timestamp") or 0, reverse=True)
    return picked[:limit]


def form_payload(entries: list[dict]) -> list[dict]:
    """近况条目列表 → 数据包字段（空列表就是空列表，不代表「没有近况」的原因由门面写说明）。"""
    return list(entries or [])


def stats_block(entries: Iterable[dict]) -> Optional[dict]:
    """近况条目 → 统计块（matches/wins/draws/losses/gf/ga/平均；技术统计子项留 null）。

    Returns:
        统计块；没有任何条目时返回 None（缺失就是 null，不写 0）。
    """
    rows = [e for e in (entries or []) if isinstance(e, dict)]
    if not rows:
        return None
    wins = sum(1 for e in rows if e.get("result") == "W")
    draws = sum(1 for e in rows if e.get("result") == "D")
    losses = sum(1 for e in rows if e.get("result") == "L")
    gf = sum(int(e.get("goals_for") or 0) for e in rows)
    ga = sum(int(e.get("goals_against") or 0) for e in rows)
    played = len(rows)
    block: dict[str, Any] = {
        "matches": played, "wins": wins, "draws": draws, "losses": losses,
        "gf": gf, "ga": ga,
        "avg_gf": round(gf / played, 2), "avg_ga": round(ga / played, 2),
    }
    for key in _STATS_TECH_FIELDS:
        block[key] = None
    return block


def detailed_block(entries: Iterable[dict], team_id: str, league_name: Optional[str]) -> Optional[dict]:
    """近况条目 → 明细块的可算子集（主客场拆分、进球、零封、最大比分、连胜连败）。

    分钟分布 / 牌点 / 阵型等需要事件级数据，本源没有就留 null，不做估算。
    """
    rows = [e for e in (entries or []) if isinstance(e, dict)]
    if not rows:
        return None
    home_rows = [e for e in rows if e.get("is_home")]
    away_rows = [e for e in rows if not e.get("is_home")]

    def split(subset: list[dict], field: str) -> int:
        return sum(1 for e in subset if e.get("result") == field)

    gf = sum(int(e.get("goals_for") or 0) for e in rows)
    ga = sum(int(e.get("goals_against") or 0) for e in rows)
    home_gf = sum(int(e.get("goals_for") or 0) for e in home_rows)
    away_gf = sum(int(e.get("goals_for") or 0) for e in away_rows)
    home_ga = sum(int(e.get("goals_against") or 0) for e in home_rows)
    away_ga = sum(int(e.get("goals_against") or 0) for e in away_rows)
    wins = [e for e in rows if e.get("result") == "W"]
    loses = [e for e in rows if e.get("result") == "L"]
    biggest_win = max(wins, key=lambda e: int(e.get("goals_for") or 0) - int(e.get("goals_against") or 0),
                      default=None)
    biggest_lose = max(loses, key=lambda e: int(e.get("goals_against") or 0) - int(e.get("goals_for") or 0),
                       default=None)
    streak = 0
    streak_kind = None
    for entry in rows:  # rows 已是时间倒序
        kind = entry.get("result")
        if streak_kind is None:
            streak_kind, streak = kind, 1
            continue
        if kind != streak_kind:
            break
        streak += 1
    return {
        "league": {"name": league_name},
        "team": {"team_id": with_prefix("", team_id)},
        "form": "".join(str(e.get("result") or "") for e in rows),
        "fixtures": {
            "played": {"home": len(home_rows), "away": len(away_rows), "total": len(rows)},
            "wins": {"home": split(home_rows, "W"), "away": split(away_rows, "W"),
                     "total": len(wins)},
            "draws": {"home": split(home_rows, "D"), "away": split(away_rows, "D"),
                      "total": len(rows) - len(wins) - len(loses)},
            "loses": {"home": split(home_rows, "L"), "away": split(away_rows, "L"),
                      "total": len(loses)},
        },
        "goals": {
            "for": {"total": {"home": home_gf, "away": away_gf, "total": gf},
                    "average": {"home": round(home_gf / len(home_rows), 2) if home_rows else None,
                                "away": round(away_gf / len(away_rows), 2) if away_rows else None,
                                "total": round(gf / len(rows), 2)},
                    "minute": None, "under_over": None},
            "against": {"total": {"home": home_ga, "away": away_ga, "total": ga},
                        "average": {"home": round(home_ga / len(home_rows), 2) if home_rows else None,
                                    "away": round(away_ga / len(away_rows), 2) if away_rows else None,
                                    "total": round(ga / len(rows), 2)},
                        "minute": None, "under_over": None},
        },
        "biggest": {
            "streak": {"current": streak, "kind": streak_kind},
            "wins": {"best": f"{biggest_win['goals_for']}-{biggest_win['goals_against']}"
                             if biggest_win else None},
            "loses": {"worst": f"{biggest_lose['goals_for']}-{biggest_lose['goals_against']}"
                               if biggest_lose else None},
        },
        "clean_sheet": {"home": sum(1 for e in home_rows if int(e.get("goals_against") or 0) == 0),
                        "away": sum(1 for e in away_rows if int(e.get("goals_against") or 0) == 0),
                        "total": sum(1 for e in rows if int(e.get("goals_against") or 0) == 0)},
        "failed_to_score": {"home": sum(1 for e in home_rows if int(e.get("goals_for") or 0) == 0),
                            "away": sum(1 for e in away_rows if int(e.get("goals_for") or 0) == 0),
                            "total": sum(1 for e in rows if int(e.get("goals_for") or 0) == 0)},
        "penalty": None,
        "lineups": None,
        "cards": None,
    }


def h2h_blocks(rows: Iterable[dict], home_id: str, away_id: str, prefix: str = "",
               lastn: int = H2H_LASTN) -> dict:
    """交锋逐场 → （h2h, h2h_ext, h2h_lastn, h2h_lastn_list, h2h_lastn_ctx）。

    视角固定为本场的主队/客队：home_wins 是本场主队的胜场，goals_home 是本场主队的进球。
    Args:
        rows: 两队的已完赛交锋摘要（任何数据源口径）。
        home_id / away_id: 本场主客队的带前缀 ID。
    Returns:
        含 h2h/h2h_ext/h2h_lastn/h2h_lastn_list/h2h_lastn_ctx 的 dict（无交锋时计数为 0，比率为 None）。
    """
    games: list[dict] = []
    for row in rows or []:
        if not isinstance(row, dict) or not is_finished(row):
            continue
        home_goals, away_goals = goals_of(row)
        if home_goals is None:
            continue
        row_home = str(_side_id(row, "home", prefix))
        if row_home == str(home_id):
            ours, theirs = home_goals, away_goals
        elif row_home == str(away_id):
            ours, theirs = away_goals, home_goals
        else:
            continue
        games.append({
            "fixture_id": with_prefix(prefix, row.get("fixture_id")),
            "timestamp": row_ts(row),
            "time": short_text(row_ts(row)),
            "is_home": row_home == str(home_id),
            "goals_for": ours,
            "goals_against": theirs,
            "result": "W" if ours > theirs else ("D" if ours == theirs else "L"),
            "league_name": _text(row.get("league_zh")) or _text(row.get("league_name")),
            "opponent_id": str(away_id) if row_home == str(home_id) else str(home_id),
        })
    games.sort(key=lambda x: x.get("timestamp") or 0, reverse=True)

    def aggregate(subset: list[dict], with_rates: bool) -> dict:
        played = len(subset)
        wins = sum(1 for g in subset if g["result"] == "W")
        draws = sum(1 for g in subset if g["result"] == "D")
        losses = sum(1 for g in subset if g["result"] == "L")
        goals_home = sum(g["goals_for"] for g in subset)
        goals_away = sum(g["goals_against"] for g in subset)
        block: dict[str, Any] = {
            "games_played": played, "home_wins": wins, "away_wins": losses, "draws": draws,
            "goals_home": goals_home, "goals_away": goals_away,
        }
        if with_rates:
            btts = sum(1 for g in subset if g["goals_for"] > 0 and g["goals_against"] > 0)
            over25 = sum(1 for g in subset if g["goals_for"] + g["goals_against"] > 2.5)
            block.update({
                "avg_goals_total": round((goals_home + goals_away) / played, 2) if played else None,
                "btts_count": btts,
                "btts_rate": round(btts / played * 100, 1) if played else None,
                "over25_count": over25,
                "over25_rate": round(over25 / played * 100, 1) if played else None,
                "avg_corners_total": None,
                "avg_cards_total": None,
            })
        else:
            btts = sum(1 for g in subset if g["goals_for"] > 0 and g["goals_against"] > 0)
            over25 = sum(1 for g in subset if g["goals_for"] + g["goals_against"] > 2.5)
            block.update({
                "avg_goals_total": round((goals_home + goals_away) / played, 2) if played else None,
                "btts_count": btts,
                "btts_rate": round(btts / played * 100, 1) if played else None,
                "over25_count": over25,
                "over25_rate": round(over25 / played * 100, 1) if played else None,
            })
        return block

    return {
        "h2h": aggregate(games, with_rates=False),
        "h2h_ext": aggregate(games, with_rates=True),
        "h2h_ext_note": ("按已完赛交锋逐场汇算（只含开球时刻之前的比赛）；"
                         "场均角球/牌数需事件级数据，本源未提供"),
        "h2h_lastn": aggregate(games[:lastn], with_rates=False),
        "h2h_lastn_list": games[:lastn],
        "h2h_lastn_ctx": {"n": lastn},
    }


def weather_block(weather_json: Any) -> Optional[dict]:
    """把 fixtures.weather_json 解析成数据包 weather 块（无值/解析失败返回 None）。"""
    raw = weather_json
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            raw = json.loads(text)
        except ValueError:
            return None
    if not isinstance(raw, dict) or not raw:
        return None
    def pick(*keys: str) -> Any:
        for key in keys:
            if key in raw and raw[key] not in (None, ""):
                return raw[key]
        return None
    block = {
        "time": pick("time", "date", "observed_at"),
        "temp_celsius": pick("temp_celsius", "temp", "temperature"),
        "precip_pct": pick("precip_pct", "precipitation", "rain_pct"),
        "wind_speed": pick("wind_speed", "wind"),
    }
    if not any(v is not None for v in block.values()):
        return None
    return block


def rest_hours(entries: Iterable[dict], kickoff_ts: Optional[int]) -> Optional[int]:
    """距上一场已完赛比赛的小时数（无上场比赛/无开球时刻返回 None，不写 0）。"""
    if kickoff_ts is None:
        return None
    stamps = [int(e.get("timestamp") or 0) for e in (entries or []) if isinstance(e, dict)]
    stamps = [s for s in stamps if s and s < kickoff_ts]
    if not stamps:
        return None
    return int((kickoff_ts - max(stamps)) // 3600)


def standings_from_matches(rows: Iterable[dict], team_id: str) -> Optional[dict]:
    """从某联赛/赛季开球前的赛程推算某队积分榜行（名次、积分、进失球、近期战绩）。

    Args:
        rows: 该联赛该赛季开球前的全部已完赛赛程（用于排整张表）。
        team_id: 目标球队的带前缀 ID。
    Returns:
        {rank, points, goals_diff, form, played, wins, draws, losses, goals_for, goals_against}；
        该队没有已完赛记录时返回 None。
    """
    table: dict[str, dict] = {}
    wanted = str(team_id)
    for row in rows or []:
        if not isinstance(row, dict) or not is_finished(row):
            continue
        home_goals, away_goals = goals_of(row)
        if home_goals is None:
            continue
        for side, gf, ga in (("home", home_goals, away_goals), ("away", away_goals, home_goals)):
            key = str(with_prefix("", row.get(f"{side}_team_id")))
            if not key:
                continue
            item = table.setdefault(key, {"played": 0, "wins": 0, "draws": 0, "losses": 0,
                                          "gf": 0, "ga": 0, "form": []})
            item["played"] += 1
            item["gf"] += gf
            item["ga"] += ga
            if gf > ga:
                item["wins"] += 1
                item["form"].append(("W", row_ts(row) or 0))
            elif gf == ga:
                item["draws"] += 1
                item["form"].append(("D", row_ts(row) or 0))
            else:
                item["losses"] += 1
                item["form"].append(("L", row_ts(row) or 0))
    if wanted not in table:
        return None
    ordered = sorted(table.items(),
                     key=lambda kv: (-(kv[1]["wins"] * 3 + kv[1]["draws"]),
                                     -(kv[1]["gf"] - kv[1]["ga"]), -kv[1]["gf"], kv[0]))
    rank = next(idx for idx, (key, _v) in enumerate(ordered, start=1) if key == wanted)
    item = table[wanted]
    recent = "".join(code for code, _ts in sorted(item["form"], key=lambda x: x[1])[-5:][::-1])
    return {
        "rank": rank,
        "points": item["wins"] * 3 + item["draws"],
        "goals_diff": item["gf"] - item["ga"],
        "form": recent,
        "played": item["played"],
        "wins": item["wins"],
        "draws": item["draws"],
        "losses": item["losses"],
        "goals_for": item["gf"],
        "goals_against": item["ga"],
    }


def squad_block(players: Iterable[dict], updated_at: Any = None) -> Optional[dict]:
    """名单原样转成数据包的球队名单块（列表按位置分组拼成 full_list）。

    Returns:
        名单块；没有任何球员时返回 None（缺失就是 null）。
    """
    rows = [p for p in (players or []) if isinstance(p, dict)]
    if not rows:
        return None
    groups: dict[str, list[str]] = {}
    for player in rows:
        group = _text(player.get("position")) or "其他"
        name = _text(player.get("name"))
        if not name:
            continue
        number = player.get("number")
        groups.setdefault(group, []).append(f"{name}({number})" if number else name)
    full_list = "; ".join(f"{pos}: {', '.join(names)}" for pos, names in groups.items())
    return {
        "full_list": full_list,
        "manager": None,
        "player_count": len(rows),
        "squad_data_as_of": _text(updated_at),
        "ratings": None,
        "predicted_lineup": None,
        "injuries_summary": None,
    }


def injuries_block(injuries: Iterable[dict]) -> Optional[list[dict]]:
    """伤停列表原样归一（字段对齐样本：player_name / injury_type / expected_return / is_doubtful）。

    Returns:
        归一后的列表；空列表说明「本源给了快照但没有记录」，由调用方决定是否置 null。
    """
    out: list[dict] = []
    for item in injuries or []:
        if not isinstance(item, dict):
            continue
        out.append({
            "player_name": _text(item.get("player_name")),
            "injury_type": _text(item.get("injury_type")) or _text(item.get("injury_type_id")),
            "expected_return": _text(item.get("expected_return")),
            "is_doubtful": item.get("is_doubtful"),
        })
    return out


def odds_blocks(rows: Iterable[dict], prefix: str = "") -> tuple[Optional[dict], Optional[list]]:
    """指数快照行 → （odds 摘要, odds_opening_list）。

    `odds` 取 1x2 市场的一家机构作为摘要口径；`odds_opening_list` 按机构列 1x2 三项值。
    Returns:
        (odds, odds_opening_list)；没有 1x2 记录时两者都是 None。
    """
    payload: dict[str, dict[str, float]] = {}
    stamps: dict[str, Any] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        if str(row.get("market") or "").strip().lower() not in ("1x2", "1X2".lower(), "h2h"):
            continue
        book = _text(row.get("bookmaker_name")) or _text(row.get("bookmaker")) or "未知机构"
        selection = str(row.get("selection") or "").strip().lower()
        value = row.get("odd_value")
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        key = {"home": "home", "1": "home", "draw": "draw", "x": "draw",
               "away": "away", "2": "away"}.get(selection)
        if key is None:
            continue
        payload.setdefault(book, {})[key] = number
        stamps.setdefault(book, row.get("provider_update_ts") or row.get("last_update"))
    listing = []
    for book, values in payload.items():
        if {"home", "draw", "away"} <= set(values):
            listing.append({"bookmaker_name": book, "home": values["home"],
                            "draw": values["draw"], "away": values["away"],
                            "opening_ts": _text(stamps.get(book))})
    if not listing:
        return None, None
    listing.sort(key=lambda x: x["bookmaker_name"])
    summary = {"bookmaker": listing[0]["bookmaker_name"], "market": "1x2"}
    return summary, listing


def odds_analysis_block(odds_rows: Iterable[dict], movements: Iterable[dict]) -> Optional[dict]:
    """指数变动记录 → odds_analysis（按机构×市场聚合当前值与历史序列）。

    Returns:
        聚合块；既没有当前值也没有变动记录时返回 None。
    """
    providers: dict[str, dict] = {}
    for row in odds_rows or []:
        if not isinstance(row, dict):
            continue
        book = _text(row.get("bookmaker_name")) or _text(row.get("bookmaker"))
        market = _text(row.get("market"))
        if not book or not market:
            continue
        providers.setdefault(book, {"id": None, "markets": {}})["markets"].setdefault(
            market, {"current": None, "history": []})
    for row in movements or []:
        if not isinstance(row, dict):
            continue
        book = _text(row.get("bookmaker_name")) or _text(row.get("bookmaker")) or "未标注机构"
        market = _text(row.get("market_type")) or "未标注市场"
        entry = providers.setdefault(book, {"id": None, "markets": {}})["markets"].setdefault(
            market, {"current": None, "history": []})
        entry["history"].append({
            "time": _text(row.get("change_time")),
            "value": _text(row.get("new_val")),
            "event": _text(row.get("event_type")),
            "desc": _text(row.get("description")),
            "velocity": row.get("velocity"),
        })
    if not providers:
        return None
    for book in providers.values():
        for market in book["markets"].values():
            market["history"].sort(key=lambda x: str(x.get("time") or ""))
            if market["current"] is None and market["history"]:
                market["current"] = market["history"][-1]["value"]
    return {"data_source": "数据源返回的指数快照与变动记录（1x2/AH/OU 等按市场原样保留）",
            "providers": providers}


# ---------------------------------------------------------------------------
# 兜底组装：用基础工具拼出标准数据包（插件未实现 get_match_pack 时使用）
# ---------------------------------------------------------------------------

def assemble_with_basic_tools(call: Callable[[str, dict], dict], fixture_id: str, *,
                              source: str, source_plugin: Optional[str],
                              prefix: str = "", notes: Optional[Iterable[str]] = None,
                              built_at: Optional[str] = None) -> dict:
    """用 qxc.datasource.v1 的基础工具拼装标准数据包。

    Args:
        call: 调用一个数据源工具并返回插件信封的函数（门面传入 dsr.call_tool 的薄封装）。
        fixture_id: 带前缀的比赛 ID。
        source / source_plugin: 来源标签与插件 id（写进 pack_meta）。
        prefix: 实体前缀（用于把裸 ID 补齐）。
        notes: 追加说明。
        built_at: 生成时刻。
    Returns:
        标准数据包（含 pack_meta）。

    Raises:
        PackAssemblyError: 比赛不存在（ENTITY_NOT_FOUND）或该数据源连单场详情都取不到。
    """
    extra_notes: list[str] = list(notes or [])

    def fetch(tool: str, args: dict) -> Any:
        """调用一个工具并返回 data；插件报错/不支持时返回 None（字段留空）。"""
        try:
            payload = call(tool, args)
        except Exception:  # noqa: BLE001  基础工具失败不阻断整体组装，字段留空并记说明
            return None
        if not isinstance(payload, dict) or payload.get("error"):
            return None
        return payload.get("data")

    # 只调一次 get_fixture：计费源重复调用会重复扣点，失败的处置按第一次的信封决定
    detail = call("get_fixture", {"fixture_id": fixture_id})
    fixture = (detail or {}).get("data") if isinstance(detail, dict) else None
    if not isinstance(fixture, dict) or not fixture:
        # 单场详情取不到：要么确实没有这场，要么数据源整体不可用——交给门面按错误码处理
        err = (detail or {}).get("error") or {}
        if str(err.get("type") or "") == "ENTITY_NOT_FOUND":
            raise PackAssemblyError("ENTITY_NOT_FOUND",
                                    f"该数据源没有 fixture_id={fixture_id} 的比赛",
                                    "用 search_teams / list_fixtures 取回带前缀 fixture_id 后重试"
                                    "（ID 来自数据源，不要用名称当 ID）")
        raise PackAssemblyError(str(err.get("type") or "DATASOURCE_UNAVAILABLE"),
                                "取单场详情失败，无法组装标准数据包",
                                str(err.get("fix") or "先确认该数据源可用（get_fixture 能取到本场）后重试"))

    kickoff_ts = row_ts(fixture)
    home_id = _side_id(fixture, "home", prefix)
    away_id = _side_id(fixture, "away", prefix)
    home_name = _side_name(fixture, "home")
    away_name = _side_name(fixture, "away")
    league_name = _text(fixture.get("league_zh")) or _text(fixture.get("league_name"))
    home_goals, away_goals = goals_of(fixture)

    pack: dict[str, Any] = {}
    pack["title"] = f"赛前分析：{home_name or '主队'} vs {away_name or '客队'}"
    pack["fixture_id"] = with_prefix(prefix, fixture.get("fixture_id")) or fixture_id
    pack["league_id"] = with_prefix(prefix, fixture.get("league_id"))
    pack["season_year"] = fixture.get("season_year") or fixture.get("season")
    pack["kickoff"] = kickoff_text(kickoff_ts)
    pack["venue_name"] = _text(fixture.get("venue_name"))
    pack["round"] = _text(fixture.get("round"))
    pack["home_team_id"] = home_id
    pack["away_team_id"] = away_id
    pack["home_name"] = home_name
    pack["away_name"] = away_name
    pack["league_name"] = league_name
    pack["lottery_id"] = _text(fixture.get("cn_lottery_code")) or _text(fixture.get("lottery_code"))
    pack["data_source_type"] = source
    pack["source_meta"] = f"来源：{source}（门面用基础工具拼装） 更新时间：{built_at or now_text()}"
    pack["referee"] = _text(fixture.get("referee"))
    if isinstance(fixture.get("custom_fields"), dict):
        pack["custom_fields"] = dict(fixture["custom_fields"])

    # ---- 近况（开球前已完赛最近 FORM_LIMIT 场） ----
    recent_map: dict[str, list[dict]] = {}
    for side, team_id in (("home", home_id), ("away", away_id)):
        rows = fetch("get_team_recent_fixtures", {"team_id": team_id, "limit": RECENT_LIMIT})
        rows = rows if isinstance(rows, list) else []
        entries = form_rows(rows, team_id, kickoff_ts, FORM_LIMIT, prefix)
        recent_map[side] = entries
        # 开球前一场都没有就是缺失（null），不是「空列表有值」——报告里要能写出「暂无近况」
        pack[f"{side}_form"] = form_payload(entries) or None
        if not entries:
            extra_notes.append(f"{side}_form 为空：该数据源没有 {team_id} 开球前的已完赛场次")
    pack["home_stats"] = stats_block(recent_map["home"])
    pack["away_stats"] = stats_block(recent_map["away"])
    pack["home_stats_detailed"] = detailed_block(recent_map["home"], home_id, league_name)
    pack["away_stats_detailed"] = detailed_block(recent_map["away"], away_id, league_name)
    if pack["home_stats"] is not None:
        extra_notes.append(f"home_stats/away_stats 按开球前最近 {FORM_LIMIT} 场汇总"
                           "（基础工具不含赛季全量技术统计，技术统计子项为 null）")

    # ---- 交锋（只含开球前） ----
    h2h_rows = fetch("get_h2h", {"team_a_id": home_id, "team_b_id": away_id, "limit": RECENT_LIMIT})
    if isinstance(h2h_rows, dict) and isinstance(h2h_rows.get("fixtures"), list):
        h2h_rows = h2h_rows["fixtures"]
    h2h_rows = [r for r in (h2h_rows if isinstance(h2h_rows, list) else [])
                if row_ts(r) is not None and (kickoff_ts is None or row_ts(r) < kickoff_ts)]
    pack.update(h2h_blocks(h2h_rows, home_id, away_id, prefix))

    # ---- 休整时间 ----
    pack["rest_analysis"] = {"home_rest_hours": rest_hours(recent_map["home"], kickoff_ts),
                             "away_rest_hours": rest_hours(recent_map["away"], kickoff_ts)}

    # ---- 伤停与名单（有快照才填） ----
    for side, team_id in (("home", home_id), ("away", away_id)):
        injured = fetch("get_team_injuries", {"team_id": team_id})
        items = injuries_block((injured or {}).get("injuries") if isinstance(injured, dict) else None)
        pack[f"{side}_injuries"] = items or None
        squad = fetch("get_team_squad", {"team_id": team_id})
        players = (squad or {}).get("players") if isinstance(squad, dict) else None
        pack[f"{side}_team_squad"] = squad_block(players, (squad or {}).get("updated_at"))

    # ---- 市场参考值 ----
    odds_rows = fetch("get_fixture_odds", {"fixture_id": fixture_id})
    odds_rows = (odds_rows or {}).get("odds") if isinstance(odds_rows, dict) else None
    odds_rows = odds_rows if isinstance(odds_rows, list) else []
    # 赛前视角：丢弃晚于开球时刻的报价记录（时间解析不出来时保留，不擅自丢弃）
    odds_rows = [row for row in odds_rows if isinstance(row, dict)
                 and ((to_ts(row.get("provider_update_ts") or row.get("last_update")) is None)
                      or (kickoff_ts is None)
                      or (to_ts(row.get("provider_update_ts") or row.get("last_update")) < kickoff_ts))]
    pack["odds"], pack["odds_opening_list"] = odds_blocks(odds_rows)
    moves = fetch("get_odds_movements", {"fixture_id": fixture_id})
    moves = (moves or {}).get("movements") if isinstance(moves, dict) else None
    pack["odds_analysis"] = odds_analysis_block(odds_rows, moves if isinstance(moves, list) else [])

    # ---- 天气 ----
    pack["weather"] = weather_block(fixture.get("weather_json"))

    # ---- 竞彩字段（竞彩编号是本源真实字段，没有就 null） ----
    pack["lottery_info"] = {
        "source": source,
        "handicap": None,
        "cid": _text(fixture.get("cn_lottery_code")) or _text(fixture.get("lottery_code")),
    }

    # ---- 赛后块（唯一允许出现本场比分的字段） ----
    pack["postmatch"] = {
        "status": contract_status(fixture),
        "home_goals": home_goals,
        "away_goals": away_goals,
        "halftime": {"home": fixture.get("halftime_home"), "away": fixture.get("halftime_away")}
        if fixture.get("halftime_home") is not None else None,
    }

    extra_notes.append("本包由门面用基础工具兜底拼装：不含积分榜、赛程前瞻、教练与预测首发，"
                       "xG 相关字段仅在数据源提供单场 xG 时可填")
    return normalize_pack(pack, source=source, source_plugin=source_plugin, fixture_id=fixture_id,
                          prefix=prefix, is_full_pack=False, notes=extra_notes,
                          built_at=built_at)
