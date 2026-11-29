"""本地标准足球库缓存策略与云端订阅式定时预拉取服务。

所属：server/app/services
职责：
1. 封装 qxc_football_store 的总览统计、TTL 更新频率保存、安全清理接口；
2. 计算订阅式定时预拉取的每日/每月预计点数消耗（明码算账，区分免费与扣点接口）；
3. 执行云端数据订阅预拉取任务（支持每日定点 + 防惊群随机抖动、赛前 N 小时临场补拉、每日点数硬上限保护）。
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import qxc_football_store as fb_store

from . import mcp_client, settings_service

_CN_TZ = timezone(timedelta(hours=8))

KEY_PREFETCH_DATE = "prefetch_credits_date"
KEY_PREFETCH_USED = "prefetch_credits_used"
KEY_PREFETCH_DAILY_DONE = "prefetch_daily_done_date"
KEY_PREFETCH_PREMATCH_LOG = "prefetch_prematch_last_json"


def _today_cn_str(now_ts: int | None = None) -> str:
    """北京时间当天 YYYY-MM-DD。"""
    dt = datetime.fromtimestamp(now_ts if now_ts is not None else int(time.time()), _CN_TZ)
    return dt.strftime("%Y-%m-%d")


def _load_json_dict(raw: str | None) -> dict[str, Any]:
    """安全解析 JSON 字典，失败返回空字典。"""
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        return {}


def prefetch_credit_state(settings: dict[str, str] | None = None) -> tuple[str, int]:
    """读取今日云端定时预拉取已消耗估算点数。"""
    st = settings if settings is not None else settings_service.get_workbench_settings()
    today = _today_cn_str()
    saved_date = str(st.get(KEY_PREFETCH_DATE) or "").strip()
    if saved_date != today:
        return today, 0
    raw_used = str(st.get(KEY_PREFETCH_USED) or "").strip()
    return today, int(raw_used) if raw_used.isdigit() else 0


def _add_prefetch_credits(delta: int) -> int:
    """累加今日预拉取估算点数并持久化到 wb_settings。"""
    today, cur = prefetch_credit_state()
    new_total = max(0, cur + max(0, int(delta)))
    settings_service.set_internal_settings({
        KEY_PREFETCH_DATE: today,
        KEY_PREFETCH_USED: new_total,
    })
    return new_total


def get_cache_overview() -> dict[str, Any]:
    """返回标准足球库统计概览、各表行数、各类缓存命中情况与当前 TTL 配置。"""
    raw = fb_store.get_overview()
    ttl_map = (raw.get("policy") or {}).get("ttl_minutes") or fb_store.DEFAULT_TTL_MINUTES
    by_type = raw.get("cache_by_type") or {}
    types_list: list[dict[str, Any]] = []
    for spec in fb_store.CACHE_TYPE_SPECS:
        key = spec["key"]
        stat = by_type.get(key) or {}
        types_list.append({
            "key": key,
            "label": spec["label"],
            "description": spec["description"],
            "default_minutes": int(spec["default_minutes"]),
            "ttl_minutes": int(ttl_map.get(key, spec["default_minutes"])),
            "credit_cost": int(spec["credit_cost"]),
            "cost_note": spec["cost_note"],
            "entries": int(stat.get("entries") or 0),
            "expired": int(stat.get("expired") or 0),
            "permanent": int(stat.get("permanent") or 0),
            "hits": int(stat.get("hits") or 0),
            "credits_saved": int(stat.get("credits_saved") or 0),
        })
    return {
        "db_name": raw["db_name"],
        "db_size_bytes": raw["db_size_bytes"],
        "tables": raw["tables"],
        "cache_summary": raw["cache_summary"],
        "types": types_list,
        "ttl_minutes": ttl_map,
        "unit_prices": fb_store.OPEN_PLATFORM_UNIT_PRICES,
    }


def update_cache_policy(ttl_minutes: dict[str, Any]) -> dict[str, Any]:
    """保存各数据类型缓存更新频率（TTL 分钟数）并返回最新概览。"""
    fb_store.save_policy(ttl_minutes=ttl_minutes)
    return get_cache_overview()


def clear_cache(*, data_type: str | None = None, expired_only: bool = False) -> dict[str, Any]:
    """按类型或仅过期条目清理云端缓存（绝不删除用户本地导入数据）。"""
    res = fb_store.clear_cache(data_type=data_type, expired_only=expired_only)
    res["overview"] = get_cache_overview()
    return res


def estimate_prefetch_cost(prefetch_cfg: dict[str, Any], *, credits_used_today: int = 0) -> dict[str, Any]:
    """根据订阅范围、拉取内容与赛前补拉设置实时估算每日/每月点数消耗。"""
    include_lottery = bool(prefetch_cfg.get("include_lottery", True))
    league_ids = list(prefetch_cfg.get("league_ids") or [])
    fetch_standings = bool(prefetch_cfg.get("fetch_standings", True))
    fetch_injuries = bool(prefetch_cfg.get("fetch_injuries", True))
    fetch_match_packs = bool(prefetch_cfg.get("fetch_match_packs", True))
    prematch_on = bool(prefetch_cfg.get("prematch_refresh_enabled", False))
    daily_limit = int(prefetch_cfg.get("daily_credit_limit", 300) or 0)
    max_fixtures = int(prefetch_cfg.get("max_fixtures_per_run", 15) or 1)

    est_fixtures = 0
    if include_lottery or league_ids:
        est_fixtures = min(max_fixtures, (8 if include_lottery else 0) + len(league_ids) * 3)

    if fetch_match_packs:
        init_per = fb_store.OPEN_PLATFORM_UNIT_PRICES["get_match_pack_first"]
        prematch_per = fb_store.OPEN_PLATFORM_UNIT_PRICES["get_match_pack_repeat"] if prematch_on else 0
    elif fetch_injuries:
        init_per = fb_store.OPEN_PLATFORM_UNIT_PRICES["get_team_injuries"] * 2
        prematch_per = (
            fb_store.OPEN_PLATFORM_UNIT_PRICES["get_team_injuries"] * 2
            + fb_store.OPEN_PLATFORM_UNIT_PRICES["get_fixture_odds"]
        ) if prematch_on else 0
    else:
        init_per = 0
        prematch_per = 0

    daily_raw = est_fixtures * (init_per + prematch_per)
    effective_daily = min(daily_raw, daily_limit)
    notes: list[str] = [
        "赛程初筛（单日 <=60 场）与订阅联赛积分榜均走 0 点数免费接口。",
    ]
    if fetch_match_packs:
        notes.append("单场全景数据包首拉 50 点/场（已含伤停、交锋、指数与预测首发，不重复扣伤停点数）。")
        if prematch_on:
            notes.append("开启赛前临场补拉后，同日同场复拉按开放平台半价规则计 25 点/场，单日单场封顶 150 点。")
    elif fetch_injuries:
        notes.append("未勾选数据包、仅勾选伤停时按主客双队伤停计 10 点/场。")
    else:
        notes.append("当前未勾选收费明细，仅 0 点数更新赛程与积分榜。")
    if fetch_standings and not league_ids:
        notes.append("提示：暂未添加关注联赛，当前按竞彩当日场次做预拉。")

    return {
        "estimated_fixtures_per_day": est_fixtures,
        "initial_per_fixture_credits": init_per,
        "prematch_per_fixture_credits": prematch_per,
        "daily_estimated_credits": daily_raw,
        "effective_daily_credits": effective_daily,
        "monthly_estimated_credits": effective_daily * 30,
        "daily_credit_limit": daily_limit,
        "credits_used_today": int(credits_used_today),
        "unit_prices": fb_store.OPEN_PLATFORM_UNIT_PRICES,
        "billing_notes": notes,
    }


def get_prefetch_config() -> dict[str, Any]:
    """返回云端订阅定时预拉取配置、明码点数估算及今日已耗额度。"""
    policy = fb_store.load_policy()
    pre = dict(policy["prefetch"])
    _, used = prefetch_credit_state()
    return {
        "config": pre,
        "estimate": estimate_prefetch_cost(pre, credits_used_today=used),
        "today_credits_used": used,
    }


def update_prefetch_config(patch: dict[str, Any]) -> dict[str, Any]:
    """更新订阅定时预拉取配置，并同步调度器 cloud_prefetch 启停开关。"""
    from . import scheduler_service

    saved = fb_store.save_policy(prefetch=patch)
    pre = saved["prefetch"]
    if "enabled" in patch:
        scheduler_service.update_job("cloud_prefetch", enabled=bool(pre["enabled"]), _sync_policy=False)
    _, used = prefetch_credit_state()
    return {
        "config": pre,
        "estimate": estimate_prefetch_cost(pre, credits_used_today=used),
        "today_credits_used": used,
    }


def _daily_jitter_seconds(today_str: str, jitter_minutes: int) -> int:
    """基于日期生成 0～jitter_minutes 的确定性秒级抖动，避免同机反复重算漂移。"""
    if jitter_minutes <= 0:
        return 0
    digest = hashlib.sha256(today_str.encode("utf-8")).digest()
    return (int.from_bytes(digest[:2], "big") % (jitter_minutes * 60 + 1))


def _parse_kickoff_epoch(raw_ts: Any) -> int | None:
    """把 ISO8601 或 Unix 时间字符串解析为 Unix 秒级时间戳。"""
    if raw_ts is None or isinstance(raw_ts, bool):
        return None
    if isinstance(raw_ts, (int, float)):
        return int(raw_ts)
    text = str(raw_ts).strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    try:
        iso = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_CN_TZ)
        return int(dt.timestamp())
    except ValueError:
        return None


def _is_cache_hit_envelope(raw: Any) -> bool:
    """判断 MCP 工具返回是否命中本地标准库缓存（命中为 0 点数）。"""
    return isinstance(raw, dict) and ("命中本地标准库缓存" in str(raw.get("ai_note") or ""))


def _extract_error_msg(raw: Any) -> str:
    """从 MCP 失败外壳中提取中文错误原因。"""
    if isinstance(raw, dict) and isinstance(raw.get("error"), dict):
        err = raw["error"]
        return str(err.get("message") or err.get("fix") or err.get("type") or "接口返回失败")[:200]
    return ""


async def execute_cloud_prefetch(trigger_source: str = "manual") -> tuple[bool, int, str, str, dict[str, Any]]:
    """执行一次云端订阅数据预拉取（支持定时定点 + 赛前 N 小时临场补拉 + 每日点数硬上限）。"""
    policy = fb_store.load_policy()
    pre = dict(policy["prefetch"])
    ds = settings_service.get_datasource()
    enabled_ids = [str(x) for x in (ds.get("enabled") or [])]
    cloud_opt = (ds.get("options") or {}).get("builtin-qxc-cloud") or {}

    if "builtin-qxc-cloud" not in enabled_ids:
        msg = "未启用「球小策云端」数据源，已跳过云端定时预拉取"
        if trigger_source == "auto":
            return True, 0, msg, "", {"skipped": True, "reason": "cloud_disabled"}
        return False, 0, msg, "请先到「系统设置 → 数据源与账号」启用「球小策云端」数据源", {"skipped": True}

    if not cloud_opt.get("ready") and cloud_opt.get("reason"):
        reason = str(cloud_opt.get("reason") or "开放平台密钥未就绪")
        if trigger_source == "auto":
            return True, 0, f"球小策云端未就绪，已跳过预拉取：{reason}", "", {"skipped": True}
        return False, 0, f"无法执行预拉取：{reason}", reason, {"skipped": True}

    now = int(time.time())
    today_cn = _today_cn_str(now)
    settings = settings_service.get_workbench_settings()
    _, used_today = prefetch_credit_state(settings)
    daily_limit = int(pre.get("daily_credit_limit", 300) or 0)

    if daily_limit > 0 and used_today >= daily_limit:
        msg = f"今日预拉取估算消耗已达每日上限（{used_today}/{daily_limit} 点），自动暂停保护额度"
        return True, 0, msg, "", {"skipped": True, "budget_exhausted": True, "credits_used_today": used_today}

    daily_done = str(settings.get(KEY_PREFETCH_DAILY_DONE) or "").strip() == today_cn
    prematch_map = _load_json_dict(settings.get(KEY_PREFETCH_PREMATCH_LOG))

    # 判定当前是否满足日常定点或赛前补拉触发条件
    need_daily = not daily_done
    prematch_candidates: set[str] = set()
    lead_sec = int(pre.get("prematch_lead_hours", 2) or 2) * 3600
    if pre.get("prematch_refresh_enabled"):
        for row in fb_store.list_today_local_fixtures(today_cn, source="qxc"):
            if row.get("is_final"):
                continue
            fid = str(row.get("fixture_id") or "")
            ko = _parse_kickoff_epoch(row.get("kickoff_ts") or row.get("date"))
            if not fid or ko is None:
                continue
            if 0 < (ko - now) <= lead_sec:
                last_refreshed = int(prematch_map.get(fid) or 0)
                if now - last_refreshed >= 5400:
                    prematch_candidates.add(fid)

    if trigger_source == "auto":
        hh, mm = [int(p) for p in str(pre.get("daily_time") or "09:00").split(":")]
        base_dt = datetime.strptime(today_cn, "%Y-%m-%d").replace(tzinfo=_CN_TZ, hour=hh, minute=mm)
        daily_due_ts = int(base_dt.timestamp()) + _daily_jitter_seconds(today_cn, int(pre.get("jitter_minutes") or 0))
        daily_ready = need_daily and (now >= daily_due_ts)
        if not daily_ready and not prematch_candidates:
            return True, 0, "未到今日预定预拉取时段且暂无临场待补拉场次，本次跳过", "", {"skipped": True}

    include_lottery = bool(pre.get("include_lottery", True))
    sub_leagues = [str(x).strip() for x in (pre.get("league_ids") or []) if str(x or "").strip()]
    sub_league_set = set(sub_leagues)
    if not include_lottery and not sub_leagues:
        return True, 0, "尚未勾选当日竞彩场次或关注联赛，跳过预拉取", "", {"skipped": True}

    # 1. 拉取当日赛程（limit=60 优先走 0 点数免费公共赛程接口）
    with mcp_client.call_context(caller="prefetch"):
        raw_fixtures = await mcp_client.call_tool("list_fixtures", {"date": today_cn, "limit": 60})
    if _extract_error_msg(raw_fixtures):
        err_txt = _extract_error_msg(raw_fixtures)
        return False, 0, f"当日赛程拉取失败：{err_txt}", err_txt, {}

    all_rows = mcp_client.unwrap(raw_fixtures) or []
    selected_rows: list[dict[str, Any]] = []
    for row in all_rows if isinstance(all_rows, list) else []:
        if not isinstance(row, dict):
            continue
        fid = str(row.get("fixture_id") or "")
        if not fid.startswith("qxc:"):
            continue
        lid = str(row.get("league_id") or "")
        is_lottery = bool(row.get("cn_lottery_code") or row.get("cn_lottery_code_beidan"))
        if (include_lottery and is_lottery) or (lid and lid in sub_league_set):
            selected_rows.append(row)

    max_fx = int(pre.get("max_fixtures_per_run", 15) or 15)
    selected_rows = selected_rows[:max_fx]

    # 更新临场待补拉集合（纳入刚拿到的赛程）
    if pre.get("prematch_refresh_enabled"):
        for row in selected_rows:
            fid = str(row.get("fixture_id") or "")
            if str(row.get("status_short") or "").upper() in ("FT", "AET", "PEN"):
                continue
            ko = _parse_kickoff_epoch(row.get("kickoff_ts") or row.get("date"))
            if ko is not None and 0 < (ko - now) <= lead_sec:
                if now - int(prematch_map.get(fid) or 0) >= 5400:
                    prematch_candidates.add(fid)

    credits_spent = 0
    cache_hits = 0
    live_fetches = 0
    standings_done = 0
    budget_stopped = False

    # 2. 订阅联赛积分榜（0 点数免费接口，受本地缓存 TTL 控制）
    if pre.get("fetch_standings", True) and sub_leagues:
        with mcp_client.call_context(caller="prefetch"):
            for lid in sub_leagues[:20]:
                try:
                    st_raw = await mcp_client.call_tool("get_standings", {"league_id": lid})
                    if not _extract_error_msg(st_raw):
                        standings_done += 1
                        if _is_cache_hit_envelope(st_raw):
                            cache_hits += 1
                except Exception:  # noqa: BLE001
                    pass

    # 3. 逐场预拉取详情包或伤停（严格受 daily_credit_limit 约束）
    want_packs = bool(pre.get("fetch_match_packs", True))
    want_inj = bool(pre.get("fetch_injuries", True))
    new_prematch_log = dict(prematch_map)

    with mcp_client.call_context(caller="prefetch"):
        for row in selected_rows:
            fid = str(row.get("fixture_id") or "")
            is_prematch = fid in prematch_candidates
            force_ref = bool(is_prematch)

            if want_packs:
                step_cost = (
                    fb_store.OPEN_PLATFORM_UNIT_PRICES["get_match_pack_repeat"]
                    if is_prematch
                    else fb_store.OPEN_PLATFORM_UNIT_PRICES["get_match_pack_first"]
                )
                if used_today + credits_spent + step_cost > daily_limit:
                    budget_stopped = True
                    break
                args: dict[str, Any] = {"fixture_id": fid}
                if force_ref:
                    args["force_refresh"] = True
                raw_pack = await mcp_client.call_tool("get_match_pack", args)
                if _extract_error_msg(raw_pack):
                    continue
                if _is_cache_hit_envelope(raw_pack):
                    cache_hits += 1
                else:
                    live_fetches += 1
                    credits_spent += step_cost
                if is_prematch:
                    new_prematch_log[fid] = now
            elif want_inj:
                for side_key in ("home_team_id", "away_team_id"):
                    tid = str(row.get(side_key) or "")
                    if not tid.startswith("qxc:"):
                        continue
                    step_cost = fb_store.OPEN_PLATFORM_UNIT_PRICES["get_team_injuries"]
                    if used_today + credits_spent + step_cost > daily_limit:
                        budget_stopped = True
                        break
                    inj_args: dict[str, Any] = {"team_id": tid}
                    if force_ref:
                        inj_args["force_refresh"] = True
                    raw_inj = await mcp_client.call_tool("get_team_injuries", inj_args)
                    if _extract_error_msg(raw_inj):
                        continue
                    if _is_cache_hit_envelope(raw_inj):
                        cache_hits += 1
                    else:
                        live_fetches += 1
                        credits_spent += step_cost
                if budget_stopped:
                    break
                if is_prematch:
                    new_prematch_log[fid] = now

    new_used_today = _add_prefetch_credits(credits_spent)
    # 裁剪临场补拉记录只保留最近 200 条
    trimmed_log = dict(sorted(new_prematch_log.items(), key=lambda kv: int(kv[1] or 0), reverse=True)[:200])
    settings_service.set_internal_settings({
        KEY_PREFETCH_DAILY_DONE: today_cn,
        KEY_PREFETCH_PREMATCH_LOG: json.dumps(trimmed_log, ensure_ascii=False),
    })

    affected = len(selected_rows) + standings_done
    summary = (
        f"扫描匹配 {len(selected_rows)} 场，更新积分榜 {standings_done} 项；"
        f"云端新拉 {live_fetches} 次（缓存命中 {cache_hits} 次），"
        f"估算消耗 {credits_spent} 点（今日 {new_used_today}/{daily_limit} 点）"
    )
    if budget_stopped:
        summary += "；已触发每日点数上限暂停"
    return True, affected, summary, "", {
        "matched_fixtures": len(selected_rows),
        "standings_checked": standings_done,
        "live_fetches": live_fetches,
        "cache_hits": cache_hits,
        "credits_spent": credits_spent,
        "credits_used_today": new_used_today,
        "daily_credit_limit": daily_limit,
        "budget_stopped": budget_stopped,
    }
