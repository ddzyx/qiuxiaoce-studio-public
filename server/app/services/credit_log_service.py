"""球小策 API 点数消耗日志聚合与会话统计服务。

所属：server/app/services
职责：
1. 封装根目录 qxc_credit_log 的汇总、明细、单会话与单轮查询，供 settings/sessions/system 路由调用；
2. 批量为 SessionOut 附加累计消耗点数、云端请求次数与缓存命中次数。
"""
from __future__ import annotations

from typing import Any

import qxc_credit_log

from ..models.schemas import SessionOut


def today_totals() -> dict[str, Any]:
    """返回今日（北京时间）API 点数消耗与缓存省点摘要。"""
    return qxc_credit_log.today_totals()


def get_summary(*, days: int = 7, today_only: bool = False) -> dict[str, Any]:
    """返回今日与所选周期的点数消耗汇总（含按会话/来源聚合、按接口统计与日趋势）。"""
    return qxc_credit_log.query_summary(days=days, today_only=today_only)


def list_logs(
    *,
    days: int = 7,
    today_only: bool = False,
    session_id: int | None = None,
    caller: str | None = None,
    paid_only: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    """分页返回球小策 API 点数消耗流水列表（{list, total}）。"""
    return qxc_credit_log.query_logs(
        days=days,
        today_only=today_only,
        session_id=session_id,
        caller=caller,
        paid_only=paid_only,
        limit=limit,
        offset=offset,
    )


def get_session_credits(session_id: int, *, limit: int = 100) -> dict[str, Any]:
    """返回指定会话的累计点数汇总与逐次请求明细。"""
    return qxc_credit_log.query_session_credits(session_id, limit=limit)


def get_turn_credits(session_id: int, since_ts: int) -> dict[str, Any]:
    """返回指定会话单轮内请求球小策数据的点数汇总与明细。"""
    return qxc_credit_log.query_turn_credits(session_id, since_ts)


def enrich_sessions_credits(sessions: list[SessionOut]) -> list[SessionOut]:
    """批量为会话列表补充累计点数消耗与云端取数次数。"""
    if not sessions:
        return sessions
    try:
        totals = qxc_credit_log.batch_session_totals([s.id for s in sessions])
    except Exception:  # noqa: BLE001
        return sessions
    if not totals:
        return sessions
    out: list[SessionOut] = []
    for s in sessions:
        info = totals.get(s.id)
        if info:
            out.append(s.model_copy(update={
                "credits_used": info["credits_used"],
                "cloud_calls": info["cloud_calls"],
                "cache_hits": info["cache_hits"],
            }))
        else:
            out.append(s)
    return out


def enrich_session_credits(session: SessionOut) -> SessionOut:
    """为单个会话补充累计点数消耗与云端取数次数。"""
    return enrich_sessions_credits([session])[0]
