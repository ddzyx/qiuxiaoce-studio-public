"""球小策开放平台 API 点数消耗日志公共存储与查询模块。

所属：仓库根公共模块（供 mcp-football 8601 门面与 server 8620 后端共用）。
职责：
1. 统一在 `<QXC_DATA_DIR>/workbench.db` 中维护 `wb_credit_logs` 表（WAL + busy_timeout）；
2. 记录每次请求球小策云端数据源（qxc_cloud）的实扣点数、缓存命中省点、归属会话与调用来源；
3. 提供今日统计、按周期汇总、按会话/来源排行、逐次流水与单轮明细查询能力。

纪律：只记录脱敏后的查询对象标识与计费口径，绝不记录 API Key、Token 或敏感查询串。
"""
from __future__ import annotations

import os
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

_ROOT = Path(__file__).resolve().parent
_CN_TZ = timezone(timedelta(hours=8))

WB_CREDIT_LOGS_DDL = """
CREATE TABLE IF NOT EXISTS wb_credit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at INTEGER NOT NULL,
    day_cn TEXT NOT NULL,
    session_id INTEGER,
    caller TEXT NOT NULL DEFAULT 'unknown',
    source TEXT NOT NULL DEFAULT 'qxc_cloud',
    tool_name TEXT NOT NULL DEFAULT '',
    endpoint TEXT NOT NULL DEFAULT '',
    target_id TEXT NOT NULL DEFAULT '',
    target_label TEXT NOT NULL DEFAULT '',
    credits_charged INTEGER NOT NULL DEFAULT 0,
    credits_saved INTEGER NOT NULL DEFAULT 0,
    cache_hit INTEGER NOT NULL DEFAULT 0,
    dedup_hit INTEGER NOT NULL DEFAULT 0,
    refunded INTEGER NOT NULL DEFAULT 0,
    exact INTEGER NOT NULL DEFAULT 1,
    billing_rule TEXT NOT NULL DEFAULT '',
    http_calls INTEGER NOT NULL DEFAULT 0,
    success INTEGER NOT NULL DEFAULT 1,
    error_type TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_wb_credit_logs_day ON wb_credit_logs(day_cn, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_wb_credit_logs_session ON wb_credit_logs(session_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_wb_credit_logs_created ON wb_credit_logs(created_at DESC);
"""

CALLER_LABELS: dict[str, str] = {
    "session_agent": "深度推演会话",
    "session_direct": "直接问答会话",
    "session_pack": "会话挂载数据包",
    "data_view": "数据与情报页",
    "prefetch": "云端定时预拉取",
    "settle": "自动结算核对",
    "unknown": "其他调用",
}

TOOL_LABELS: dict[str, str] = {
    "get_match_pack": "单场全景数据包",
    "build_match_pack": "单场全景数据包",
    "list_fixtures": "查询赛程",
    "get_fixture": "单场详情",
    "search_teams": "检索球队",
    "get_team": "球队详情",
    "search_leagues": "检索联赛",
    "get_team_recent_fixtures": "球队近期战绩",
    "get_h2h": "两队历史交锋",
    "get_team_injuries": "球队伤停",
    "get_team_squad": "球队大名单",
    "get_fixture_odds": "市场参考值快照",
    "get_odds_movements": "市场参考值走势",
    "get_standings": "联赛积分榜",
    "get_league_topscorers": "联赛射手榜",
    "get_league_topassists": "联赛助攻榜",
    "latest_fixture_date": "最近比赛日探测",
}

BILLING_RULE_LABELS: dict[str, str] = {
    "cache_hit": "本地缓存命中（0 点）",
    "free_endpoint": "免费接口（0 点）",
    "first_fetch": "当日首拉实扣",
    "repeat_half": "同日复拉半价",
    "daily_cap": "单场日封顶免扣",
    "server_dedup": "服务端去重（0 点）",
    "refunded": "自动退点（0 点）",
    "bulk_purchased": "已批发免扣（0 点）",
    "server_reported": "服务端实扣",
    "standard_price": "公开价目表核算",
    "http_error": "请求失败（0 点）",
}


def data_root() -> Path:
    """返回当前生效的数据根目录（优先读 QXC_DATA_DIR，否则回退仓库 data/）。"""
    override = (os.environ.get("QXC_DATA_DIR") or "").strip()
    return Path(override).expanduser() if override else (_ROOT / "data")


def workbench_db_path() -> Path:
    """工作台领域库路径：`<数据根>/workbench.db`。"""
    return data_root() / "workbench.db"


def today_cn_str(now_ts: int | None = None) -> str:
    """返回北京时间日期字符串（YYYY-MM-DD）。"""
    ts = int(now_ts) if now_ts is not None else int(time.time())
    return datetime.fromtimestamp(ts, _CN_TZ).strftime("%Y-%m-%d")


def _connect() -> sqlite3.Connection:
    """打开工作台领域库连接（WAL 模式 + busy_timeout=5000）。"""
    db_file = workbench_db_path()
    db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_file), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    """短连接上下文：自动提交/回滚并关闭连接。"""
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_table(conn: sqlite3.Connection) -> None:
    """幂等确保 wb_credit_logs 表与索引存在。"""
    conn.executescript(WB_CREDIT_LOGS_DDL)


def _has_sessions_table(conn: sqlite3.Connection) -> bool:
    """判断 wb_sessions 表是否已初始化（孤立进程/单测早期可能未建）。"""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='wb_sessions'"
    ).fetchone()
    return row is not None


def _normalize_session_id(value: Any) -> int | None:
    """把会话 ID 规范化为正整数；非法或非正数返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        sid = int(str(value).strip())
        return sid if sid > 0 else None
    except (ValueError, TypeError):
        return None


def _caller_label(caller: str) -> str:
    """调用来源枚举转中文可读名称。"""
    key = str(caller or "").strip() or "unknown"
    return CALLER_LABELS.get(key, key)


def _tool_label(tool_name: str) -> str:
    """工具名转中文可读名称。"""
    key = str(tool_name or "").strip()
    return TOOL_LABELS.get(key, key or "云端接口")


def _rule_label(rule: str) -> str:
    """计费口径枚举转中文可读说明。"""
    key = str(rule or "").strip()
    return BILLING_RULE_LABELS.get(key, key or "未标注")


def _format_log_row(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    """把数据库行格式化为带中文标签的统一输出结构。"""
    d = dict(row)
    caller = str(d.get("caller") or "unknown")
    tool_name = str(d.get("tool_name") or "")
    rule = str(d.get("billing_rule") or "")
    sid = d.get("session_id")
    session_title = str(d.get("session_title") or "").strip()
    return {
        "id": int(d["id"]),
        "created_at": int(d["created_at"] or 0),
        "day_cn": str(d.get("day_cn") or ""),
        "session_id": int(sid) if sid is not None else None,
        "session_title": session_title,
        "session_mode": str(d.get("session_mode") or ""),
        "caller": caller,
        "caller_label": _caller_label(caller),
        "source": str(d.get("source") or "qxc_cloud"),
        "tool_name": tool_name,
        "tool_label": _tool_label(tool_name),
        "endpoint": str(d.get("endpoint") or ""),
        "target_id": str(d.get("target_id") or ""),
        "target_label": str(d.get("target_label") or ""),
        "credits_charged": int(d.get("credits_charged") or 0),
        "credits_saved": int(d.get("credits_saved") or 0),
        "cache_hit": bool(d.get("cache_hit")),
        "dedup_hit": bool(d.get("dedup_hit")),
        "refunded": bool(d.get("refunded")),
        "exact": bool(d.get("exact", 1)),
        "billing_rule": rule,
        "billing_rule_label": _rule_label(rule),
        "http_calls": int(d.get("http_calls") or 0),
        "success": bool(d.get("success", 1)),
        "error_type": str(d.get("error_type") or ""),
    }


def record_call(
    *,
    session_id: int | str | None = None,
    caller: str = "unknown",
    source: str = "qxc_cloud",
    tool_name: str = "",
    endpoint: str = "",
    target_id: str = "",
    target_label: str = "",
    credits_charged: int = 0,
    credits_saved: int = 0,
    cache_hit: bool = False,
    dedup_hit: bool = False,
    refunded: bool = False,
    exact: bool = True,
    billing_rule: str = "",
    http_calls: int = 0,
    success: bool = True,
    error_type: str = "",
    created_at: int | None = None,
) -> int:
    """记录一次球小策数据接口调用的点数消耗日志，返回新插入行 ID。"""
    ts = int(created_at) if created_at is not None else int(time.time())
    day_cn = today_cn_str(ts)
    sid = _normalize_session_id(session_id)
    eff_caller = str(caller or "").strip() or "unknown"
    eff_source = str(source or "").strip() or "qxc_cloud"
    eff_tool = str(tool_name or "").strip()[:80]
    eff_endpoint = str(endpoint or "").strip()[:120]
    eff_tid = str(target_id or "").strip()[:120]
    eff_tlabel = " ".join(str(target_label or "").split())[:120]
    eff_rule = str(billing_rule or "").strip()[:60]
    eff_err = str(error_type or "").strip()[:60]
    charged = max(0, int(credits_charged or 0))
    saved = max(0, int(credits_saved or 0))
    calls = max(0, int(http_calls or 0))

    with db() as conn:
        ensure_table(conn)
        cur = conn.execute(
            """
            INSERT INTO wb_credit_logs (
                created_at, day_cn, session_id, caller, source, tool_name, endpoint,
                target_id, target_label, credits_charged, credits_saved, cache_hit,
                dedup_hit, refunded, exact, billing_rule, http_calls, success, error_type
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ts, day_cn, sid, eff_caller, eff_source, eff_tool, eff_endpoint,
                eff_tid, eff_tlabel, charged, saved,
                1 if cache_hit else 0,
                1 if dedup_hit else 0,
                1 if refunded else 0,
                1 if exact else 0,
                eff_rule, calls,
                1 if success else 0,
                eff_err,
            ),
        )
        return int(cur.lastrowid or 0)


def _date_cutoff(days: int, today_only: bool, now_ts: int | None = None) -> tuple[str, str, int]:
    """计算统计起止北京时间日期串与起始 Unix 秒级时间戳。"""
    now = int(now_ts) if now_ts is not None else int(time.time())
    today = today_cn_str(now)
    if today_only or days <= 1:
        dt_start = datetime.strptime(today, "%Y-%m-%d").replace(tzinfo=_CN_TZ)
        return today, today, int(dt_start.timestamp())
    eff_days = max(1, min(int(days), 365))
    start_dt = (datetime.fromtimestamp(now, _CN_TZ) - timedelta(days=eff_days - 1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return start_dt.strftime("%Y-%m-%d"), today, int(start_dt.timestamp())


def today_totals(now_ts: int | None = None) -> dict[str, Any]:
    """查询今日（北京时间）API 点数消耗与缓存省点核心摘要。"""
    today = today_cn_str(now_ts)
    with db() as conn:
        ensure_table(conn)
        row = conn.execute(
            """
            SELECT
                COALESCE(SUM(credits_charged), 0) AS credits_charged,
                COALESCE(SUM(credits_saved), 0) AS credits_saved,
                COUNT(*) AS total_calls,
                COALESCE(SUM(CASE WHEN credits_charged > 0 THEN 1 ELSE 0 END), 0) AS paid_calls,
                COALESCE(SUM(CASE WHEN cache_hit = 1 THEN 1 ELSE 0 END), 0) AS cache_hits,
                COALESCE(SUM(CASE WHEN credits_charged = 0 AND cache_hit = 0 THEN 1 ELSE 0 END), 0) AS free_calls,
                COUNT(DISTINCT CASE WHEN session_id IS NOT NULL THEN session_id END) AS session_count
            FROM wb_credit_logs
            WHERE day_cn = ?
            """,
            (today,),
        ).fetchone()
    return {
        "day_cn": today,
        "credits_charged": int(row["credits_charged"] or 0),
        "credits_saved": int(row["credits_saved"] or 0),
        "total_calls": int(row["total_calls"] or 0),
        "paid_calls": int(row["paid_calls"] or 0),
        "cache_hits": int(row["cache_hits"] or 0),
        "free_calls": int(row["free_calls"] or 0),
        "session_count": int(row["session_count"] or 0),
    }


def query_summary(days: int = 7, today_only: bool = False, now_ts: int | None = None) -> dict[str, Any]:
    """查询今日摘要、所选周期汇总、按会话/来源聚合、按工具分布与日趋势。"""
    today_str = today_cn_str(now_ts)
    start_day, end_day, _ = _date_cutoff(days, today_only, now_ts)
    today_box = today_totals(now_ts)

    with db() as conn:
        ensure_table(conn)
        has_sess = _has_sessions_table(conn)

        r_row = conn.execute(
            """
            SELECT
                COALESCE(SUM(credits_charged), 0) AS credits_charged,
                COALESCE(SUM(credits_saved), 0) AS credits_saved,
                COUNT(*) AS total_calls,
                COALESCE(SUM(CASE WHEN credits_charged > 0 THEN 1 ELSE 0 END), 0) AS paid_calls,
                COALESCE(SUM(CASE WHEN cache_hit = 1 THEN 1 ELSE 0 END), 0) AS cache_hits,
                COALESCE(SUM(CASE WHEN credits_charged = 0 AND cache_hit = 0 THEN 1 ELSE 0 END), 0) AS free_calls,
                COUNT(DISTINCT CASE WHEN session_id IS NOT NULL THEN session_id END) AS session_count
            FROM wb_credit_logs
            WHERE day_cn >= ? AND day_cn <= ?
            """,
            (start_day, end_day),
        ).fetchone()

        if has_sess:
            sess_sql = """
                SELECT
                    l.session_id,
                    CASE WHEN l.session_id IS NULL THEN l.caller ELSE 'session' END AS group_caller,
                    COALESCE(MAX(s.title), '') AS session_title,
                    COALESCE(MAX(s.mode), '') AS session_mode,
                    COALESCE(MAX(s.status), '') AS session_status,
                    COALESCE(SUM(l.credits_charged), 0) AS credits_charged,
                    COALESCE(SUM(l.credits_saved), 0) AS credits_saved,
                    COUNT(*) AS total_calls,
                    COALESCE(SUM(CASE WHEN l.credits_charged > 0 THEN 1 ELSE 0 END), 0) AS paid_calls,
                    COALESCE(SUM(CASE WHEN l.cache_hit = 1 THEN 1 ELSE 0 END), 0) AS cache_hits,
                    MAX(l.created_at) AS last_call_at
                FROM wb_credit_logs l
                LEFT JOIN wb_sessions s ON s.id = l.session_id
                WHERE l.day_cn >= ? AND l.day_cn <= ?
                GROUP BY l.session_id, CASE WHEN l.session_id IS NULL THEN l.caller ELSE 'session' END
                ORDER BY credits_charged DESC, last_call_at DESC
                LIMIT 100
            """
        else:
            sess_sql = """
                SELECT
                    l.session_id,
                    CASE WHEN l.session_id IS NULL THEN l.caller ELSE 'session' END AS group_caller,
                    '' AS session_title,
                    '' AS session_mode,
                    '' AS session_status,
                    COALESCE(SUM(l.credits_charged), 0) AS credits_charged,
                    COALESCE(SUM(l.credits_saved), 0) AS credits_saved,
                    COUNT(*) AS total_calls,
                    COALESCE(SUM(CASE WHEN l.credits_charged > 0 THEN 1 ELSE 0 END), 0) AS paid_calls,
                    COALESCE(SUM(CASE WHEN l.cache_hit = 1 THEN 1 ELSE 0 END), 0) AS cache_hits,
                    MAX(l.created_at) AS last_call_at
                FROM wb_credit_logs l
                WHERE l.day_cn >= ? AND l.day_cn <= ?
                GROUP BY l.session_id, CASE WHEN l.session_id IS NULL THEN l.caller ELSE 'session' END
                ORDER BY credits_charged DESC, last_call_at DESC
                LIMIT 100
            """
        by_sess_rows = conn.execute(sess_sql, (start_day, end_day)).fetchall()

        by_tool_rows = conn.execute(
            """
            SELECT
                tool_name,
                COALESCE(SUM(credits_charged), 0) AS credits_charged,
                COALESCE(SUM(credits_saved), 0) AS credits_saved,
                COUNT(*) AS total_calls,
                COALESCE(SUM(CASE WHEN credits_charged > 0 THEN 1 ELSE 0 END), 0) AS paid_calls,
                COALESCE(SUM(CASE WHEN cache_hit = 1 THEN 1 ELSE 0 END), 0) AS cache_hits
            FROM wb_credit_logs
            WHERE day_cn >= ? AND day_cn <= ?
            GROUP BY tool_name
            ORDER BY credits_charged DESC, total_calls DESC
            """,
            (start_day, end_day),
        ).fetchall()

        trend_rows = conn.execute(
            """
            SELECT
                day_cn,
                COALESCE(SUM(credits_charged), 0) AS credits_charged,
                COALESCE(SUM(credits_saved), 0) AS credits_saved,
                COUNT(*) AS total_calls,
                COALESCE(SUM(CASE WHEN credits_charged > 0 THEN 1 ELSE 0 END), 0) AS paid_calls
            FROM wb_credit_logs
            WHERE day_cn >= ? AND day_cn <= ?
            GROUP BY day_cn
            ORDER BY day_cn DESC
            """,
            (start_day, end_day),
        ).fetchall()

    by_session: list[dict[str, Any]] = []
    non_session_callers: set[str] = set()
    for r in by_sess_rows:
        sid = r["session_id"]
        gcaller = str(r["group_caller"] or "unknown")
        if sid is None:
            non_session_callers.add(gcaller)
            display_title = _caller_label(gcaller)
        else:
            raw_title = str(r["session_title"] or "").strip()
            display_title = raw_title or f"推演会话 #{sid}"
            if str(r["session_status"] or "") == "deleted":
                display_title = f"{display_title}（已删除）"
        by_session.append({
            "session_id": int(sid) if sid is not None else None,
            "caller": None if sid is not None else gcaller,
            "caller_label": "推演会话" if sid is not None else _caller_label(gcaller),
            "session_title": display_title,
            "session_mode": str(r["session_mode"] or ""),
            "session_status": str(r["session_status"] or ""),
            "credits_charged": int(r["credits_charged"] or 0),
            "credits_saved": int(r["credits_saved"] or 0),
            "total_calls": int(r["total_calls"] or 0),
            "paid_calls": int(r["paid_calls"] or 0),
            "cache_hits": int(r["cache_hits"] or 0),
            "last_call_at": int(r["last_call_at"] or 0),
        })

    by_tool = [
        {
            "tool_name": str(r["tool_name"] or ""),
            "tool_label": _tool_label(str(r["tool_name"] or "")),
            "credits_charged": int(r["credits_charged"] or 0),
            "credits_saved": int(r["credits_saved"] or 0),
            "total_calls": int(r["total_calls"] or 0),
            "paid_calls": int(r["paid_calls"] or 0),
            "cache_hits": int(r["cache_hits"] or 0),
        }
        for r in by_tool_rows
    ]

    daily_trend = [
        {
            "day_cn": str(r["day_cn"] or ""),
            "credits_charged": int(r["credits_charged"] or 0),
            "credits_saved": int(r["credits_saved"] or 0),
            "total_calls": int(r["total_calls"] or 0),
            "paid_calls": int(r["paid_calls"] or 0),
        }
        for r in trend_rows
    ]

    return {
        "today_cn": today_str,
        "today": today_box,
        "range": {
            "days": 1 if today_only else max(1, min(int(days), 365)),
            "today_only": bool(today_only),
            "start_day": start_day,
            "end_day": end_day,
            "credits_charged": int(r_row["credits_charged"] or 0),
            "credits_saved": int(r_row["credits_saved"] or 0),
            "total_calls": int(r_row["total_calls"] or 0),
            "paid_calls": int(r_row["paid_calls"] or 0),
            "cache_hits": int(r_row["cache_hits"] or 0),
            "free_calls": int(r_row["free_calls"] or 0),
            "session_count": int(r_row["session_count"] or 0),
            "non_session_sources": len(non_session_callers),
        },
        "by_session": by_session,
        "by_tool": by_tool,
        "daily_trend": daily_trend,
    }


def query_logs(
    *,
    days: int = 7,
    today_only: bool = False,
    session_id: int | None = None,
    caller: str | None = None,
    paid_only: bool = False,
    limit: int = 100,
    offset: int = 0,
    now_ts: int | None = None,
) -> dict[str, Any]:
    """分页查询逐次球小策 API 点数消耗流水。"""
    start_day, end_day, _ = _date_cutoff(days, today_only, now_ts)
    clauses = ["l.day_cn >= ?", "l.day_cn <= ?"]
    params: list[Any] = [start_day, end_day]

    if session_id is not None:
        clauses.append("l.session_id = ?")
        params.append(int(session_id))
    if caller is not None and str(caller).strip():
        clauses.append("l.caller = ?")
        params.append(str(caller).strip())
    if paid_only:
        clauses.append("l.credits_charged > 0")

    where_sql = " AND ".join(clauses)
    eff_limit = max(1, min(int(limit or 100), 200))
    eff_offset = max(0, int(offset or 0))

    with db() as conn:
        ensure_table(conn)
        has_sess = _has_sessions_table(conn)
        total_row = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM wb_credit_logs l WHERE {where_sql}",
            tuple(params),
        ).fetchone()
        total = int(total_row["cnt"] or 0) if total_row else 0

        if has_sess:
            sql = f"""
                SELECT l.*, COALESCE(s.title, '') AS session_title, COALESCE(s.mode, '') AS session_mode
                FROM wb_credit_logs l
                LEFT JOIN wb_sessions s ON s.id = l.session_id
                WHERE {where_sql}
                ORDER BY l.created_at DESC, l.id DESC
                LIMIT ? OFFSET ?
            """
        else:
            sql = f"""
                SELECT l.*, '' AS session_title, '' AS session_mode
                FROM wb_credit_logs l
                WHERE {where_sql}
                ORDER BY l.created_at DESC, l.id DESC
                LIMIT ? OFFSET ?
            """
        rows = conn.execute(sql, tuple([*params, eff_limit, eff_offset])).fetchall()

    return {
        "list": [_format_log_row(r) for r in rows],
        "total": total,
    }


def query_session_credits(session_id: int, limit: int = 100) -> dict[str, Any]:
    """查询单个推演会话的累计消耗汇总与最近 API 请求明细。"""
    sid = int(session_id)
    eff_limit = max(1, min(int(limit or 100), 200))
    with db() as conn:
        ensure_table(conn)
        has_sess = _has_sessions_table(conn)
        agg = conn.execute(
            """
            SELECT
                COALESCE(SUM(credits_charged), 0) AS credits_charged,
                COALESCE(SUM(credits_saved), 0) AS credits_saved,
                COUNT(*) AS total_calls,
                COALESCE(SUM(CASE WHEN credits_charged > 0 THEN 1 ELSE 0 END), 0) AS paid_calls,
                COALESCE(SUM(CASE WHEN cache_hit = 1 THEN 1 ELSE 0 END), 0) AS cache_hits,
                COALESCE(SUM(CASE WHEN credits_charged = 0 AND cache_hit = 0 THEN 1 ELSE 0 END), 0) AS free_calls
            FROM wb_credit_logs
            WHERE session_id = ?
            """,
            (sid,),
        ).fetchone()
        if has_sess:
            rows = conn.execute(
                """
                SELECT l.*, COALESCE(s.title, '') AS session_title, COALESCE(s.mode, '') AS session_mode
                FROM wb_credit_logs l
                LEFT JOIN wb_sessions s ON s.id = l.session_id
                WHERE l.session_id = ?
                ORDER BY l.created_at DESC, l.id DESC
                LIMIT ?
                """,
                (sid, eff_limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT l.*, '' AS session_title, '' AS session_mode
                FROM wb_credit_logs l
                WHERE l.session_id = ?
                ORDER BY l.created_at DESC, l.id DESC
                LIMIT ?
                """,
                (sid, eff_limit),
            ).fetchall()

    return {
        "session_id": sid,
        "credits_charged": int(agg["credits_charged"] or 0),
        "credits_saved": int(agg["credits_saved"] or 0),
        "total_calls": int(agg["total_calls"] or 0),
        "paid_calls": int(agg["paid_calls"] or 0),
        "cache_hits": int(agg["cache_hits"] or 0),
        "free_calls": int(agg["free_calls"] or 0),
        "records": [_format_log_row(r) for r in rows],
    }


def query_turn_credits(session_id: int, since_ts: int) -> dict[str, Any]:
    """查询指定会话自 since_ts 起的一轮内请求球小策数据汇总（供消息气泡与 SSE 事件展示）。"""
    sid = int(session_id)
    ts_floor = int(since_ts)
    with db() as conn:
        ensure_table(conn)
        rows = conn.execute(
            """
            SELECT *
            FROM wb_credit_logs
            WHERE session_id = ? AND created_at >= ?
            ORDER BY created_at ASC, id ASC
            LIMIT 100
            """,
            (sid, ts_floor),
        ).fetchall()

    items: list[dict[str, Any]] = []
    charged = 0
    saved = 0
    paid_calls = 0
    cache_hits = 0
    free_calls = 0
    for r in rows:
        item = _format_log_row(r)
        charged += item["credits_charged"]
        saved += item["credits_saved"]
        if item["credits_charged"] > 0:
            paid_calls += 1
        elif item["cache_hit"]:
            cache_hits += 1
        else:
            free_calls += 1
        items.append({
            "id": item["id"],
            "tool_name": item["tool_name"],
            "tool_label": item["tool_label"],
            "target_id": item["target_id"],
            "target_label": item["target_label"],
            "credits_charged": item["credits_charged"],
            "credits_saved": item["credits_saved"],
            "cache_hit": item["cache_hit"],
            "dedup_hit": item["dedup_hit"],
            "refunded": item["refunded"],
            "billing_rule": item["billing_rule"],
            "billing_rule_label": item["billing_rule_label"],
            "created_at": item["created_at"],
        })

    return {
        "session_id": sid,
        "credits_charged": charged,
        "credits_saved": saved,
        "total_calls": len(items),
        "paid_calls": paid_calls,
        "cache_hits": cache_hits,
        "free_calls": free_calls,
        "items": items,
    }


def batch_session_totals(session_ids: list[int]) -> dict[int, dict[str, int]]:
    """批量统计多个会话的累计点数、请求次数与缓存命中次数。"""
    clean_ids = [int(x) for x in dict.fromkeys(session_ids) if x is not None and int(x) > 0]
    if not clean_ids:
        return {}
    placeholders = ",".join("?" for _ in clean_ids)
    with db() as conn:
        ensure_table(conn)
        rows = conn.execute(
            f"""
            SELECT
                session_id,
                COALESCE(SUM(credits_charged), 0) AS credits_used,
                COUNT(*) AS cloud_calls,
                COALESCE(SUM(CASE WHEN cache_hit = 1 THEN 1 ELSE 0 END), 0) AS cache_hits
            FROM wb_credit_logs
            WHERE session_id IN ({placeholders})
            GROUP BY session_id
            """,
            tuple(clean_ids),
        ).fetchall()
    return {
        int(r["session_id"]): {
            "credits_used": int(r["credits_used"] or 0),
            "cloud_calls": int(r["cloud_calls"] or 0),
            "cache_hits": int(r["cache_hits"] or 0),
        }
        for r in rows
    }
