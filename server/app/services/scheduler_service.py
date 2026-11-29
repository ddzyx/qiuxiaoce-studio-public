"""轻量定时调度中心。

所属：球小策 Studio 后端（app/services）。
管理 4 个本地后台任务：
1. auto_settle（默认开启，30 分钟）：调用 MCP settle_judgments 结算已过开赛时间的活跃判断；
2. auto_backtest（默认开启，60 分钟）：0 Token 纯 Python 多维回测，调用 calibration_service.compute_backtest_report；
3. auto_backup（默认关闭，1440 分钟）：可选滚动生成本地 .qxcbackup 备份（默认保留 5 份）；
4. miss_reflection（默认关闭，1440 分钟，设日预算上限）：提炼已结算错单，调用 LLM 生成待确认的校准建议卡片。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from typing import Any

from ..db import db
from . import backup_service, mcp_client, settings_service

logger = logging.getLogger(__name__)

FIRST_DELAY_SECONDS = 90
IDLE_POLL_SECONDS = 30
SETTLE_LIMIT = 100
DAILY_MISS_LLM_BUDGET = 3
MIN_INTERVAL_MINUTES = 1
MAX_INTERVAL_MINUTES = 10080

KEY_LAST_RUN = "settle_last_run_at"
KEY_LAST_RESULT = "settle_last_result"
KEY_LAST_ERROR = "settle_last_error"
KEY_LAST_SOURCE = "settle_last_source"
KEY_MISS_BUDGET_DATE = "sched_miss_llm_budget_date"
KEY_MISS_BUDGET_USED = "sched_miss_llm_budget_used"
KEY_MISS_PROCESSED = "sched_miss_processed_ids"

JOB_SPECS: dict[str, dict[str, Any]] = {
    "auto_settle": {
        "title": "自动结算",
        "description": "定期核对已过开赛时间的活跃赛前判断并按 90 分钟比分自动结算。",
        "default_enabled": True,
        "default_interval": 30,
        "zero_token": True,
    },
    "auto_backtest": {
        "title": "0 Token 多维回测",
        "description": "纯 Python 聚合已结算判断（按方法/联赛/把握度/自定义字段），零 Token 消耗。",
        "default_enabled": True,
        "default_interval": 60,
        "zero_token": True,
    },
    "auto_backup": {
        "title": "滚动离线备份",
        "description": "定时导出免登录 .qxcbackup（含领域库/判断/账本/记忆/自建资产，不含凭据），保留最新 5 份。",
        "default_enabled": False,
        "default_interval": 1440,
        "zero_token": True,
    },
    "miss_reflection": {
        "title": "错单经验提炼（LLM）",
        "description": "读取尚未复盘的错单判断，经模型提炼成待确认的复盘校准建议卡；受每日调用预算上限保护。",
        "default_enabled": False,
        "default_interval": 1440,
        "zero_token": False,
        "daily_budget": DAILY_MISS_LLM_BUDGET,
    },
    "cloud_prefetch": {
        "title": "云端数据定时预拉取",
        "description": "按订阅联赛与当日竞彩场次定时把赛程、积分榜、伤停与数据包预拉入本地标准库，支持赛前临场补拉与每日点数上限保护。",
        "default_enabled": False,
        "default_interval": 30,
        "zero_token": True,
        "metered_credits": True,
    },
}

_task: asyncio.Task | None = None
_next_run_map: dict[str, int | None] = {name: None for name in JOB_SPECS}


class SchedulerError(Exception):
    """调度中心业务错误（kind: not_found / invalid）。"""

    def __init__(self, message: str, kind: str = "invalid"):
        super().__init__(message)
        self.kind = kind


def _ensure_log_table() -> None:
    """兜底确保 wb_scheduler_logs 表存在（幂等，与迁移 9 同结构）。"""
    with db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS wb_scheduler_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_name TEXT NOT NULL,
                trigger_source TEXT NOT NULL,
                ok INTEGER NOT NULL,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                affected_count INTEGER NOT NULL DEFAULT 0,
                summary TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL
            )
            """
        )


def _load_json(raw: str | None) -> dict | list | None:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None


def _job_config(job_name: str, all_settings: dict[str, str] | None = None) -> dict[str, Any]:
    """读取单个任务的生效配置（wb_settings 覆盖默认）。"""
    spec = JOB_SPECS[job_name]
    settings = all_settings if all_settings is not None else settings_service.get_workbench_settings()
    raw = _load_json(settings.get(f"sched_cfg_{job_name}"))
    enabled = spec["default_enabled"]
    interval = spec["default_interval"]
    if isinstance(raw, dict):
        if "enabled" in raw:
            enabled = bool(raw["enabled"])
        if isinstance(raw.get("interval_minutes"), int) and raw["interval_minutes"] >= 0:
            interval = int(raw["interval_minutes"])
    return {
        "enabled": enabled and interval > 0,
        "interval_minutes": interval if interval > 0 else spec["default_interval"],
    }


def _job_runtime(job_name: str, all_settings: dict[str, str] | None = None) -> dict[str, Any]:
    """读取单个任务的最近一次运行状态。"""
    settings = all_settings if all_settings is not None else settings_service.get_workbench_settings()
    raw = _load_json(settings.get(f"sched_state_{job_name}"))
    if isinstance(raw, dict):
        return raw
    if job_name == "auto_settle":
        last_run = (settings.get(KEY_LAST_RUN) or "").strip()
        last_err = settings.get(KEY_LAST_ERROR) or ""
        return {
            "last_run_at": int(last_run) if last_run.isdigit() else None,
            "last_ok": None if not last_run else (not last_err),
            "last_error": last_err or None,
            "last_summary": "",
            "last_duration_ms": 0,
            "affected_count": 0,
        }
    return {
        "last_run_at": None,
        "last_ok": None,
        "last_error": None,
        "last_summary": "",
        "last_duration_ms": 0,
        "affected_count": 0,
    }


def _miss_budget_state(settings: dict[str, str] | None = None) -> tuple[str, int]:
    """读取今日错单提炼 LLM 已用预算次数。"""
    st = settings if settings is not None else settings_service.get_workbench_settings()
    today = datetime.now().strftime("%Y-%m-%d")
    saved_date = (st.get(KEY_MISS_BUDGET_DATE) or "").strip()
    if saved_date != today:
        return today, 0
    raw_used = (st.get(KEY_MISS_BUDGET_USED) or "").strip()
    return today, int(raw_used) if raw_used.isdigit() else 0


def _describe_job(job_name: str, all_settings: dict[str, str] | None = None) -> dict[str, Any]:
    """组装单个任务的完整状态卡片。"""
    settings = all_settings if all_settings is not None else settings_service.get_workbench_settings()
    spec = JOB_SPECS[job_name]
    cfg = _job_config(job_name, settings)
    rt = _job_runtime(job_name, settings)
    out: dict[str, Any] = {
        "job_name": job_name,
        "title": spec["title"],
        "description": spec["description"],
        "enabled": cfg["enabled"],
        "interval_minutes": cfg["interval_minutes"],
        "zero_token": spec["zero_token"],
        "last_run_at": rt.get("last_run_at"),
        "last_ok": rt.get("last_ok"),
        "last_error": rt.get("last_error") or None,
        "last_summary": rt.get("last_summary") or "",
        "last_duration_ms": int(rt.get("last_duration_ms") or 0),
        "affected_count": int(rt.get("affected_count") or 0),
        "next_run_at": _next_run_map.get(job_name) if cfg["enabled"] else None,
    }
    if not spec["zero_token"]:
        _, used = _miss_budget_state(settings)
        out["daily_budget"] = DAILY_MISS_LLM_BUDGET
        out["budget_used_today"] = used
    if job_name == "cloud_prefetch":
        from . import football_cache_service
        import qxc_football_store

        pre = qxc_football_store.load_policy()["prefetch"]
        _, used_credits = football_cache_service.prefetch_credit_state(settings)
        out["enabled"] = bool(pre.get("enabled")) and cfg["interval_minutes"] > 0
        out["metered_credits"] = True
        out["daily_credit_limit"] = int(pre.get("daily_credit_limit", 300) or 0)
        out["credits_used_today"] = used_credits
        out["daily_time"] = pre.get("daily_time") or "09:00"
        out["prematch_refresh_enabled"] = bool(pre.get("prematch_refresh_enabled"))
        out["prematch_lead_hours"] = int(pre.get("prematch_lead_hours", 2) or 2)
    return out


def status() -> dict:
    """兼容旧 settle_scheduler.status() 的调度状态，并附带 4 任务 jobs 字典。"""
    settings = settings_service.get_workbench_settings()
    settle_cfg = _job_config("auto_settle", settings)
    last_run = (settings.get(KEY_LAST_RUN) or "").strip()
    last_result = _load_json(settings.get(KEY_LAST_RESULT))
    if not isinstance(last_result, dict):
        last_result = None
    last_settled = int((last_result or {}).get("settled") or 0)
    jobs = {name: _describe_job(name, settings) for name in JOB_SPECS}
    return {
        "enabled": settle_cfg["enabled"],
        "interval_minutes": settle_cfg["interval_minutes"] if settle_cfg["enabled"] else 0,
        "running": bool(_task and not _task.done()),
        "last_run_at": int(last_run) if last_run.isdigit() else None,
        "last_source": settings.get(KEY_LAST_SOURCE) or None,
        "last_result": last_result,
        "last_settled": last_settled,
        "last_error": settings.get(KEY_LAST_ERROR) or None,
        "next_run_at": _next_run_map.get("auto_settle"),
        "jobs": jobs,
    }


def list_jobs_and_logs(limit: int = 20) -> dict:
    """返回全部 4 个调度任务配置/状态与最近执行日志。"""
    _ensure_log_table()
    settings = settings_service.get_workbench_settings()
    jobs = [_describe_job(name, settings) for name in JOB_SPECS]
    safe_limit = max(1, min(int(limit), 200))
    with db() as conn:
        rows = conn.execute(
            "SELECT id, job_name, trigger_source, ok, duration_ms, affected_count, summary, created_at"
            " FROM wb_scheduler_logs ORDER BY id DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
    logs = [
        {
            "id": r["id"],
            "job_name": r["job_name"],
            "trigger_source": r["trigger_source"],
            "ok": bool(r["ok"]),
            "duration_ms": int(r["duration_ms"] or 0),
            "affected_count": int(r["affected_count"] or 0),
            "summary": r["summary"] or "",
            "created_at": int(r["created_at"] or 0),
        }
        for r in rows
    ]
    return {"jobs": jobs, "logs": logs}


def update_job(
    job_name: str,
    enabled: bool | None = None,
    interval_minutes: int | None = None,
    *,
    _sync_policy: bool = True,
) -> dict:
    """更新指定任务的启停或间隔分钟数。"""
    if job_name not in JOB_SPECS:
        raise SchedulerError(f"未知调度任务：{job_name}", kind="not_found")
    cur = _job_config(job_name)
    new_enabled = cur["enabled"] if enabled is None else bool(enabled)
    new_interval = cur["interval_minutes"]
    if interval_minutes is not None:
        if interval_minutes == 0 and enabled is None:
            new_enabled = False
        elif not (MIN_INTERVAL_MINUTES <= int(interval_minutes) <= MAX_INTERVAL_MINUTES):
            raise SchedulerError(
                f"调度间隔必须在 {MIN_INTERVAL_MINUTES}～{MAX_INTERVAL_MINUTES} 分钟之间",
                kind="invalid",
            )
        else:
            new_interval = int(interval_minutes)
    payload = {"enabled": new_enabled, "interval_minutes": new_interval}
    settings_service.set_internal_settings({f"sched_cfg_{job_name}": json.dumps(payload, ensure_ascii=False)})
    if job_name == "cloud_prefetch" and _sync_policy and enabled is not None:
        import qxc_football_store

        qxc_football_store.save_policy(prefetch={"enabled": new_enabled})
    return _describe_job(job_name)


def _record_job_log(
    job_name: str,
    trigger_source: str,
    ok: bool,
    duration_ms: int,
    affected_count: int,
    summary: str,
    error: str = "",
) -> None:
    """把任务运行结果写入 wb_settings 状态键与 wb_scheduler_logs 日志表。"""
    now = int(time.time())
    _ensure_log_table()
    with db() as conn:
        conn.execute(
            "INSERT INTO wb_scheduler_logs"
            " (job_name, trigger_source, ok, duration_ms, affected_count, summary, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (job_name, trigger_source, 1 if ok else 0, int(duration_ms), int(affected_count), summary[:500], now),
        )
    state = {
        "last_run_at": now,
        "last_ok": ok,
        "last_error": error[:500] if error else "",
        "last_summary": summary[:500],
        "last_duration_ms": int(duration_ms),
        "affected_count": int(affected_count),
    }
    settings_service.set_internal_settings({f"sched_state_{job_name}": json.dumps(state, ensure_ascii=False)})


# ---------------------------------------------------------------------------
# 四个具体任务执行器
# ---------------------------------------------------------------------------

async def settle_once(trigger: str = "manual", limit: int = SETTLE_LIMIT) -> dict:
    """执行一次赛后自动结算并记录兼容旧字段与调度日志（同步零点数结算本地缓存结构化预测）。"""
    t0 = time.monotonic()
    local_pred_summary: dict = {"checked": 0, "settled": 0, "skipped": 0}
    try:
        from . import prediction_archive_service

        local_pred_summary = prediction_archive_service.settle_from_local_cache(limit=limit)
    except Exception:  # noqa: BLE001
        pass

    try:
        with mcp_client.call_context(caller="settle"):
            raw = await mcp_client.call_tool("settle_judgments", {"limit": limit})
        result = mcp_client.unwrap(raw)
        error = ""
        summary_dict = result if isinstance(result, dict) else {"raw": result}
    except RuntimeError as exc:
        error = str(exc)
        summary_dict = {}

    if isinstance(summary_dict, dict):
        summary_dict["predictions_local"] = local_pred_summary

    duration_ms = max(1, int((time.monotonic() - t0) * 1000))
    now = int(time.time())
    settled = int(summary_dict.get("settled") or 0) + int(local_pred_summary.get("settled") or 0)
    settings_service.set_internal_settings({
        KEY_LAST_RUN: now,
        KEY_LAST_SOURCE: trigger,
        KEY_LAST_RESULT: json.dumps(summary_dict, ensure_ascii=False)[:4000],
        KEY_LAST_ERROR: error,
    })
    summary_text = (
        f"结算完成：处理 {settled} 条记录" if not error else f"结算失败：{error[:200]}"
    )
    _record_job_log("auto_settle", trigger, not error, duration_ms, settled, summary_text, error)
    return {"ok": not error, "at": now, "source": trigger, "error": error or None, "result": summary_dict}


async def _exec_auto_backtest(trigger_source: str) -> tuple[bool, int, str, str, dict]:
    from . import calibration_service

    report = calibration_service.compute_backtest_report(refresh=True, trigger_source=trigger_source)
    total = int(report.get("total_settled") or 0)
    hit_rate = report.get("overall_hit_rate")
    rate_txt = f"{round(float(hit_rate) * 100, 1)}%" if hit_rate is not None else "暂无"
    summary = f"0 Token 回测完成：已结算 {total} 条，综合命中率 {rate_txt}"
    return True, total, summary, "", report


async def _exec_auto_backup(trigger_source: str) -> tuple[bool, int, str, str, dict]:
    res = backup_service.create_rolling_backup(keep=5)
    summary = f"离线备份已生成：{res['filename']}（{res['size']} 字节）"
    return True, 1, summary, "", res


async def _exec_miss_reflection(trigger_source: str) -> tuple[bool, int, str, str, dict]:
    from judgments import store as judgment_store
    from ..engine.direct_llm import DirectLLM, resolve_config
    from . import calibration_service

    today, used = _miss_budget_state()
    if used >= DAILY_MISS_LLM_BUDGET:
        summary = f"今日错单提炼 LLM 预算已用尽（{used}/{DAILY_MISS_LLM_BUDGET}），本次跳过"
        return True, 0, summary, "", {"skipped": True, "budget_used": used, "daily_budget": DAILY_MISS_LLM_BUDGET}

    all_active = judgment_store.list_judgments(status="active", limit=100)
    settings = settings_service.get_workbench_settings()
    processed_raw = _load_json(settings.get(KEY_MISS_PROCESSED))
    processed_ids = set(processed_raw) if isinstance(processed_raw, list) else set()

    fresh_misses = [
        j for j in all_active
        if j.get("outcome") == "miss" and j.get("id") not in processed_ids
    ][:5]
    if not fresh_misses:
        return True, 0, "暂无未复盘的新增错单判断，跳过 LLM 调用", "", {"skipped": True, "count": 0}

    llm_cfg = resolve_config()
    lines = []
    for j in fresh_misses:
        lines.append(
            f"- 场次：{j.get('match_label')} | 方向：{j.get('direction')} "
            f"| 线：{j.get('line')} | 比分：{j.get('result_score')} "
            f"| 方法：{j.get('method_name') or '未指定'} | 理由：{j.get('note') or '无'}"
        )
    prompt = (
        "以下是近期已结算为未命中的赛事分析判断记录，请严格基于给定事实进行错单复盘：\n\n"
        + "\n".join(lines)
        + "\n\n【复盘拆解与输出要求】\n"
        "1. **三类方差逐条归因**（禁止事后诸葛亮或凭想象编造未记录的赛前信息）：\n"
        "   - 类别 A · 正常运气方差（基础攻防或机会创造占优，但因临门一脚转化失常、门将爆发或偶发红牌/乌龙未能兑现）；\n"
        "   - 类别 B · 逻辑指标盲区（赛前理由忽略了风格克制、防守隐患、低流动性噪音、市场专业分歧或裁判纪律高危特征）；\n"
        "   - 类别 C · 战意/伤停情报滞后（赛前未能捕捉关键轮换留力、荣誉战意分化或临场突发核心缺阵）。\n"
        "2. **提炼 3 条可执行且可检验的校准规则**：\n"
        "   - 每条必须包含「问题模式 → 修正动作 → 适用场景」三要素，动作需具体可检查（如降档置信度、增补某类核验条件、触发观望熔断）；\n"
        "   - 严格合规表达：统一使用「研判倾向」「指数」「让步」「水位」「机构态度」，"
        "严禁出现任何涉彩违禁俗称或投注指令话术。"
    )
    llm = DirectLLM(llm_cfg)
    content = await llm.complete(
        [
            {
                "role": "system",
                "content": (
                    "你是球小策 Studio 的资深足球数据分析复盘顾问。"
                    "只基于给定错单记录中的真实字段做归因，严禁事后诸葛亮或编造赛前事实；"
                    "按「正常运气方差 vs 逻辑指标盲区 vs 战意/伤停情报滞后」拆解并提炼可检验的研判校准规则，"
                    "严禁出现任何涉彩违禁俗称或投注指令。"
                ),
            },
            {"role": "user", "content": prompt},
        ],
        max_tokens=1000,
        web_search=False,
    )
    new_used = used + 1
    new_processed = list(processed_ids | {j["id"] for j in fresh_misses})[-500:]
    settings_service.set_internal_settings({
        KEY_MISS_BUDGET_DATE: today,
        KEY_MISS_BUDGET_USED: new_used,
        KEY_MISS_PROCESSED: json.dumps(new_processed),
    })

    card = calibration_service.record_pending_suggestion(
        title=f"错单复盘建议（{today} · {len(fresh_misses)} 场）",
        content_md=content.strip(),
        stats={"miss_count": len(fresh_misses), "judgment_ids": [j["id"] for j in fresh_misses]},
    )
    summary = f"已提炼 {len(fresh_misses)} 条错单生成待确认建议卡（今日预算 {new_used}/{DAILY_MISS_LLM_BUDGET}）"
    return True, len(fresh_misses), summary, "", {"card": card, "budget_used": new_used}


async def run_job(job_name: str, trigger_source: str = "manual") -> dict:
    """按任务名执行一次调度任务，记录日志与状态。"""
    if job_name not in JOB_SPECS:
        raise SchedulerError(f"未知调度任务：{job_name}", kind="not_found")
    if job_name == "auto_settle":
        res = await settle_once(trigger=trigger_source)
        return {
            "ok": res["ok"],
            "job_name": job_name,
            "trigger_source": trigger_source,
            "duration_ms": _job_runtime(job_name).get("last_duration_ms", 0),
            "affected_count": int((res.get("result") or {}).get("settled") or 0),
            "summary": _job_runtime(job_name).get("last_summary") or "",
            "error": res.get("error"),
            "result": res.get("result"),
        }

    t0 = time.monotonic()
    ok = False
    affected = 0
    summary = ""
    error = ""
    result_data: dict = {}
    try:
        if job_name == "auto_backtest":
            ok, affected, summary, error, result_data = await _exec_auto_backtest(trigger_source)
        elif job_name == "auto_backup":
            ok, affected, summary, error, result_data = await _exec_auto_backup(trigger_source)
        elif job_name == "miss_reflection":
            ok, affected, summary, error, result_data = await _exec_miss_reflection(trigger_source)
        elif job_name == "cloud_prefetch":
            from . import football_cache_service

            ok, affected, summary, error, result_data = await football_cache_service.execute_cloud_prefetch(
                trigger_source
            )
    except Exception as exc:  # noqa: BLE001
        ok = False
        error = str(exc) or type(exc).__name__
        summary = f"执行失败：{error[:200]}"
    duration_ms = max(1, int((time.monotonic() - t0) * 1000))
    _record_job_log(job_name, trigger_source, ok, duration_ms, affected, summary, error)
    return {
        "ok": ok,
        "job_name": job_name,
        "trigger_source": trigger_source,
        "duration_ms": duration_ms,
        "affected_count": affected,
        "summary": summary,
        "error": error or None,
        "result": result_data,
    }


async def _loop() -> None:
    """4 任务统一调度循环：按各自间隔周期触发，配置改动 ≤30s 生效。"""
    await asyncio.sleep(FIRST_DELAY_SECONDS)
    while True:
        now = int(time.time())
        settings = settings_service.get_workbench_settings()
        for name in JOB_SPECS:
            cfg = _job_config(name, settings)
            if not cfg["enabled"]:
                _next_run_map[name] = None
                continue
            due_at = _next_run_map.get(name)
            if due_at is None:
                rt = _job_runtime(name, settings)
                last_at = int(rt.get("last_run_at") or 0)
                due_at = (last_at + cfg["interval_minutes"] * 60) if last_at else now
                _next_run_map[name] = due_at
            if now >= due_at:
                try:
                    await run_job(name, trigger_source="auto")
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    logger.exception("调度任务执行异常：%s", name)
                _next_run_map[name] = int(time.time()) + cfg["interval_minutes"] * 60
        await asyncio.sleep(IDLE_POLL_SECONDS)


def start() -> None:
    """随应用启动轻量调度中心（重复调用安全）。"""
    global _task
    if _task and not _task.done():
        return
    _task = asyncio.create_task(_loop(), name="qxc-scheduler")


async def stop() -> None:
    """应用关闭时取消调度任务。"""
    global _task
    if not _task:
        return
    _task.cancel()
    try:
        await _task
    except asyncio.CancelledError:
        pass
    _task = None
    for name in _next_run_map:
        _next_run_map[name] = None
