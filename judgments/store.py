#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
球小策工作台：判断冻结存储与结算引擎（H07-C / D08）

职责：
- 冻结：新判断入库（fixture 信息从 ABV2 库取真名，禁止名称拼接充当 ID）
- 版本链：修改已冻结判断 = 追加新版本（parent_id 链），原版本保留
- 撤回：status='withdrawn'，不删除、不参与命中率统计
- 结算：从 abv2_fixtures 取 90 分钟比分（FT/AET/PEN 统一用 fulltime_*，不含加时/点球），
      按结构化 direction 计算 outcome；AWD/WO/延期/取消等非正常完赛一律 void
- 复盘：按方法/时间范围统计命中率，缺快照记录标注「探索分析」

结算口径（direction → 90 分钟比分判定）：
    home_win      主胜           home_goals > away_goals
    draw          平             home_goals = away_goals
    away_win      客胜           home_goals < away_goals
    home_unbeaten 主不败（胜/平） home_goals >= away_goals
    away_unbeaten 客不败         home_goals <= away_goals
    over          大球           总进球 > line（等于为走水 push）
    under         小球           总进球 < line（等于为走水 push）
    custom        自由判断       不自动结算，需用户人工标记结果

实体 ID 口径（2026-10-27 起）：fixture_id / league_id 一律存带数据源前缀的字符串
（demo:1544371 / local:1001 / qxc:12345），与门面对外口径一致；整数 ID 已废弃。

来源关联（2026-10-28 起）：从会话报告一键冻结时写 source_session_id / source_message_id，
用于从判断回溯到"哪份报告冻的"；手工录入保持 NULL。老库由 _ensure_columns 幂等补列。

最后更新：2026-10-28
"""

import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Optional


def _coerce_unix_ts(val: Any) -> Optional[int]:
    """把 int/float/数字串/ISO8601 字符串统一规整为 Unix 秒级整数，无法解析返回 None。"""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return int(val)
    text = str(val).strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    try:
        iso = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError:
        return None

HARNESS_HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 运行库落点：显式 QXC_DATA_DIR 时随数据目录迁移（冻结打包与测试隔离必需），
# 未设置维持历史布局（仓库根 judgments/，gitignore）。schema 是随包分发的只读
# 资产，始终按模块位置定位——PyInstaller 收集后 __file__ 相对布局不变，两种
# 环境（源码仓 / 冻结包）同一公式皆可命中。
_DATA_ROOT = (os.environ.get("QXC_DATA_DIR") or "").strip()
DB_PATH = (
    os.path.join(_DATA_ROOT, "judgments", "judgments.db")
    if _DATA_ROOT
    else os.path.join(HARNESS_HOME, "judgments", "judgments.db")
)
SCHEMA_PATH = os.path.join(HARNESS_HOME, "judgments", "schema.sql")

VALID_DIRECTIONS = (
    "home_win", "draw", "away_win",
    "home_unbeaten", "away_unbeaten",
    "over", "under", "custom",
)

# 延期/取消/中断等非正常完赛状态 → outcome='void'
VOID_STATUSES = {"PST", "CANC", "ABD", "AWD", "WO", "SUSP", "INT"}


def get_db() -> sqlite3.Connection:
    """打开判断库并按 schema 初始化（幂等）。

    顺序很重要：**先给老库补列，再执行 schema.sql**。schema.sql 的
    `CREATE INDEX ... ON judgments (source_session_id)` 会引用新列，
    而 `CREATE TABLE IF NOT EXISTS` 对已有表是空操作——顺序反了就会在老库上
    直接 `no such column: source_session_id`（已复现）。
    """
    parent = os.path.dirname(DB_PATH)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA trusted_schema = OFF")
    conn.row_factory = sqlite3.Row
    _ensure_columns(conn)
    with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
        conn.executescript(f.read())
    return conn


# 后加的列（老库补列用）：列名 → 列定义。只在 PRAGMA 里查不到时才 ALTER。
_ADDED_COLUMNS = {
    "source_session_id": "INTEGER",
    "source_message_id": "INTEGER",
}


def _ensure_columns(conn: sqlite3.Connection) -> None:
    """给已有的 judgments 表补齐后加的列（幂等；新库由 schema.sql 直接建好）。"""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(judgments)")}
    if not cols:
        # 表还不存在：交给 schema.sql 建（建表语句已含新列）
        return
    for name, decl in _ADDED_COLUMNS.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE judgments ADD COLUMN {name} {decl}")
    conn.commit()


def freeze(
    fixture_id: str,
    direction: str,
    match_label: str,
    league_id: Optional[str] = None,
    kickoff_ts: Optional[int] = None,
    line: Optional[float] = None,
    confidence: Optional[str] = None,
    note: Optional[str] = None,
    method_name: Optional[str] = None,
    method_version: Optional[str] = None,
    data_snapshot: Optional[dict] = None,
    snapshot_complete: bool = True,
    source_session_id: Optional[int] = None,
    source_message_id: Optional[int] = None,
) -> dict[str, Any]:
    """冻结一条新的独立判断（同一 fixture 允许多条：方向/大小球等各自成链）。

    Args:
        fixture_id: 带数据源前缀的字符串 ID（如 demo:1544371）——跨源 ID 不通用，
            门面按前缀路由，这里只做存储；不接受裸整数。
        league_id: 同上，带前缀的联赛 ID 或 None。
        source_session_id: 来源会话 id（从会话报告一键冻结时写入；手工录入为 None）。
        source_message_id: 来源报告消息 id（同上）。
    """
    if not isinstance(fixture_id, str) or ":" not in str(fixture_id):
        raise ValueError("fixture_id 必须是带数据源前缀的字符串（如 demo:1544371），整数 ID 已废弃")
    if direction not in VALID_DIRECTIONS:
        raise ValueError(f"direction 必须是 {VALID_DIRECTIONS} 之一")
    if direction in ("over", "under") and line is None:
        raise ValueError("over/under 必须提供 line（盘口线）")
    kickoff_ts = _coerce_unix_ts(kickoff_ts)
    if kickoff_ts is not None and kickoff_ts <= int(time.time()):
        raise ValueError("比赛已开赛，禁止补记判断：冻结必须在开赛前完成（防事后诸葛/数据穿越）")
    # 无数据快照的判断只能算探索分析，据此标记（复盘统计默认排除缺快照条目）。
    # 空 dict 与 None 必须同口径：旧实现只在 None 时置 False，而 json 序列化把 {}
    # 写成 NULL，于是"没有快照"的记录被标成完整，混进默认命中率统计（已复现）。
    if not data_snapshot:
        snapshot_complete = False

    conn = get_db()
    with conn:
        cur = conn.execute(
            """INSERT INTO judgments
               (fixture_id, match_label, league_id, kickoff_ts, direction, line,
                confidence, note, method_name, method_version, data_snapshot,
                snapshot_complete, source_session_id, source_message_id, version, parent_id)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,NULL)""",
            (
                fixture_id, match_label, league_id, kickoff_ts, direction, line,
                confidence, note, method_name, method_version,
                json.dumps(data_snapshot, ensure_ascii=False) if data_snapshot else None,
                1 if snapshot_complete else 0,
                source_session_id, source_message_id,
            ),
        )
        new_id = cur.lastrowid
    conn.close()
    return {"id": new_id, "fixture_id": fixture_id, "version": 1,
            "parent_id": None, "status": "active"}


def revise(judgment_id: int, **changes) -> dict[str, Any]:
    """修订已冻结判断：旧版本标记 superseded（保留可查），追加新版本。

    可改字段：direction / line / confidence / note / method_name /
    method_version / data_snapshot / snapshot_complete。
    fixture_id 不可改（改对象等于新判断，请用 freeze）。
    """
    allowed = ("direction", "line", "confidence", "note", "method_name",
               "method_version", "data_snapshot", "snapshot_complete")
    conn = get_db()
    row = conn.execute("SELECT * FROM judgments WHERE id = ?",
                       (judgment_id,)).fetchone()
    if not row:
        conn.close()
        return {"error": f"判断 {judgment_id} 不存在"}
    if row["status"] != "active":
        conn.close()
        return {"error": f"判断 {judgment_id} 状态为 {row['status']}，只能修订活跃版本"}
    if row["outcome"] and row["outcome"] not in (None, "pending"):
        conn.close()
        return {"error": "已结算的判断不可修订（赛后再改等于数据穿越）"}
    if row["kickoff_ts"] and row["kickoff_ts"] <= int(time.time()):
        conn.close()
        return {"error": "比赛已开赛，禁止修订：修订只能在开赛前进行（防数据穿越）"}

    new_vals = {k: changes.get(k, row[k]) for k in allowed}
    if new_vals["direction"] not in VALID_DIRECTIONS:
        conn.close()
        return {"error": f"direction 必须是 {VALID_DIRECTIONS} 之一"}
    # 大小球必须有盘口线，否则新版本永远 pending、自动结算不可达（已复现：
    # home_win 改成 over 且不传 line 会被接受，产生死判断）
    if new_vals["direction"] in ("over", "under") and new_vals["line"] is None:
        conn.close()
        return {"error": "修订为 over/under 时必须提供 line（盘口线），否则该判断无法结算"}
    if not new_vals["data_snapshot"]:
        new_vals["snapshot_complete"] = False
    snapshot = new_vals["data_snapshot"]
    if isinstance(snapshot, dict):
        snapshot = json.dumps(snapshot, ensure_ascii=False)

    with conn:
        conn.execute(
            "UPDATE judgments SET status = 'superseded', "
            "updated_at = datetime('now','localtime') WHERE id = ?",
            (judgment_id,),
        )
        cur = conn.execute(
            """INSERT INTO judgments
               (fixture_id, match_label, league_id, kickoff_ts, direction, line,
                confidence, note, method_name, method_version, data_snapshot,
                snapshot_complete, source_session_id, source_message_id, version, parent_id)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                row["fixture_id"], row["match_label"], row["league_id"],
                row["kickoff_ts"], new_vals["direction"], new_vals["line"],
                new_vals["confidence"], new_vals["note"], new_vals["method_name"],
                new_vals["method_version"], snapshot,
                1 if new_vals["snapshot_complete"] else 0,
                # 来源随版本链继承：修订不改变"这条判断当初由哪份报告冻出来"的事实
                row["source_session_id"], row["source_message_id"],
                row["version"] + 1, judgment_id,
            ),
        )
        new_id = cur.lastrowid
    conn.close()
    return {"id": new_id, "version": row["version"] + 1, "parent_id": judgment_id,
            "status": "active"}


def withdraw(judgment_id: int) -> dict[str, Any]:
    """撤回判断（标记不删除，不参与命中率）。"""
    conn = get_db()
    with conn:
        cur = conn.execute(
            """UPDATE judgments SET status = 'withdrawn',
               updated_at = datetime('now','localtime')
               WHERE id = ? AND status = 'active'""",
            (judgment_id,),
        )
    conn.close()
    if cur.rowcount == 0:
        return {"error": f"判断 {judgment_id} 不存在或已非活跃状态"}
    return {"id": judgment_id, "status": "withdrawn"}


def calc_outcome(direction: str, home: int, away: int,
                 line: Optional[float]) -> str:
    """按 90 分钟比分计算命中结果。"""
    if direction == "home_win":
        return "hit" if home > away else "miss"
    if direction == "draw":
        return "hit" if home == away else "miss"
    if direction == "away_win":
        return "hit" if home < away else "miss"
    if direction == "home_unbeaten":
        return "hit" if home >= away else "miss"
    if direction == "away_unbeaten":
        return "hit" if home <= away else "miss"
    if direction in ("over", "under"):
        total = home + away
        if line is None:
            return "pending"
        if total == line:
            return "push"
        if direction == "over":
            return "hit" if total > line else "miss"
        return "hit" if total < line else "miss"
    return "pending"  # custom 不自动结算


def mark_void(judgment_id: int, source: str, note: str = "") -> dict[str, Any]:
    """把判断标记为 void（延期/取消/中断/判负等非正常完赛，不计命中率）。"""
    conn = get_db()
    with conn:
        cur = conn.execute(
            """UPDATE judgments SET outcome = 'void', result_source = ?,
               settled_at = datetime('now','localtime'),
               updated_at = datetime('now','localtime')
               WHERE id = ? AND (outcome IS NULL OR outcome = 'pending')""",
            (source, judgment_id),
        )
    conn.close()
    if cur.rowcount == 0:
        return {"id": judgment_id, "note": "判断不存在或已结算，未改动"}
    return {"id": judgment_id, "outcome": "void", "note": note or "非正常完赛"}


def settle_with_result(judgment_id: int, home: int, away: int,
                       source: str) -> dict[str, Any]:
    """用给定比分结算一条判断（内部函数）。"""
    conn = get_db()
    row = conn.execute("SELECT * FROM judgments WHERE id = ?",
                       (judgment_id,)).fetchone()
    if not row:
        conn.close()
        return {"error": f"判断 {judgment_id} 不存在"}
    if row["outcome"] and row["outcome"] != "pending":
        conn.close()
        return {"id": judgment_id, "outcome": row["outcome"],
                "note": "已结算，不重复"}  # 幂等
    outcome = calc_outcome(row["direction"], home, away, row["line"])
    if outcome == "pending" and row["direction"] == "custom":
        conn.close()
        return {"id": judgment_id, "outcome": "pending",
                "note": "custom 类型需人工标记结果"}
    with conn:
        conn.execute(
            """UPDATE judgments SET result_source = ?, result_score = ?,
               outcome = ?, settled_at = datetime('now','localtime'),
               updated_at = datetime('now','localtime') WHERE id = ?""",
            (source, f"{home}-{away}", outcome, judgment_id),
        )
    conn.close()
    return {"id": judgment_id, "outcome": outcome, "score": f"{home}-{away}"}


def review(method_name: Optional[str] = None,
           include_exploratory: bool = False) -> dict[str, Any]:
    """复盘统计：命中率按方法分组；撤回/被取代版本不计；缺快照默认排除。"""
    conn = get_db()
    where = "status = 'active' AND outcome IN ('hit','miss','push')"
    params: list[Any] = []
    if not include_exploratory:
        where += " AND snapshot_complete = 1"
    if method_name:
        where += " AND method_name = ?"
        params.append(method_name)
    rows = conn.execute(
        f"""SELECT method_name,
                   COUNT(*) AS settled,
                   SUM(outcome = 'hit') AS hits,
                   SUM(outcome = 'miss') AS misses,
                   SUM(outcome = 'push') AS pushes
            FROM judgments WHERE {where}
            GROUP BY method_name""",
        params,
    ).fetchall()
    pending = conn.execute(
        """SELECT COUNT(*) c FROM judgments
           WHERE status = 'active' AND (outcome IS NULL OR outcome = 'pending')"""
        + ("" if include_exploratory else " AND snapshot_complete = 1")
    ).fetchone()["c"]
    conn.close()
    result = []
    for r in rows:
        decisive = r["hits"] + r["misses"]  # 走水不计入命中率分母
        result.append({
            "method_name": r["method_name"] or "(未指定)",
            "settled": r["settled"],
            "hits": r["hits"], "misses": r["misses"], "pushes": r["pushes"],
            "hit_rate": round(r["hits"] / decisive, 4) if decisive else None,
        })
    return {"by_method": result, "pending_count": pending,
            "note": "命中率分母不含走水；撤回与被取代版本不计；"
                    + ("含" if include_exploratory else "不含") + "缺快照的探索分析"}


def list_due_unsettled(now_ts: int, limit: int = 200) -> list[dict]:
    """已过开赛时间且尚未结算的活跃判断，按开赛时间升序（自动结算扫描用）。

    旧实现读 list_judgments(active, 500)：存储层把 limit 硬钳到 200 且按 id DESC，
    未来场次先占满配额，过期未结算的老判断永远扫不到（已复现：1 旧 + 200 新 →
    settled=0，且反复扫描不推进）。改为直接按"已到期未结算"条件查询并按开赛时间升序，
    保证老判断优先被处理。
    """
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT * FROM judgments WHERE status = 'active'"
            " AND (outcome IS NULL OR outcome = '' OR outcome = 'pending')"
            " AND kickoff_ts IS NOT NULL AND kickoff_ts < ?"
            " ORDER BY kickoff_ts ASC, id ASC LIMIT ?",
            (int(now_ts), max(1, min(int(limit), 500))),
        ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def list_judgments(status: Optional[str] = None, limit: int = 50) -> list[dict]:
    """列出判断记录（版本链全部可见）。"""
    conn = get_db()
    sql = "SELECT * FROM judgments"
    params: list[Any] = []
    if status:
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(max(1, min(int(limit or 50), 200)))
    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    conn.close()
    return rows
