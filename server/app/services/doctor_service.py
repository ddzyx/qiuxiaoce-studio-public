"""运行自检与事件提醒：把「哪儿坏了 / 有什么新结果」变成界面能直接展示的数据。

两块能力：
- checks()：分层自检（领域库 / 凭据配置 / 引擎凭据 / 数据服务 / 云同步 / 自动结算），
  每项给出 level + 面向用户的处理建议 + 可跳转的设置页锚点；
- notices()：未读事件（自动结算出了新结果、云同步失败），用 wb_settings 里的
  「已读时间戳」比对来源时间得到未读数，不做假红点。

自检默认不探 MCP（网络调用，慢），depth="deep" 时才探活。
"""
from __future__ import annotations

import time
from pathlib import Path

from .. import config as app_config
from . import mcp_client, scheduler_service, settings_service, sync_service

# 未读已读位点（内部键）：记录用户「上次点开提醒」的时间
KEY_SEEN_SETTLE = "notice_seen_settle_at"
KEY_SEEN_SYNC = "notice_seen_sync_at"

KIND_SETTLE = "settle"
KIND_SYNC = "sync"

NOTICE_KINDS = (KIND_SETTLE, KIND_SYNC)


def _seen(key: str) -> int:
    """读已读位点（缺失/脏值按从未读处理）。"""
    raw = (settings_service.get_workbench_settings().get(key) or "").strip()
    return int(raw) if raw.isdigit() else 0


# ---------------------------------------------------------------------------
# 分层自检
# ---------------------------------------------------------------------------

def _check_db() -> dict:
    """领域库可读写（建连接并跑一次轻读）。"""
    try:
        from ..db import db

        with db() as conn:
            conn.execute("SELECT 1 FROM wb_settings LIMIT 1")
        return {"key": "db", "level": "ok", "title": "领域库", "detail": "本地数据库读写正常"}
    except Exception as e:  # noqa: BLE001
        return {
            "key": "db", "level": "error", "title": "领域库不可用",
            "detail": str(e), "action": "",
        }


def _safe_base_url(raw_url: str) -> str:
    """脱敏网关 URL（剥离 userinfo、query 与 fragment，只保留协议/主机端口/路径）。"""
    from urllib.parse import urlsplit

    s = str(raw_url or "").strip()
    if not s:
        return ""
    try:
        p = urlsplit(s)
        host = p.hostname or ""
        if not p.scheme or not host:
            return s.split("?", 1)[0].split("#", 1)[0]
        port = f":{p.port}" if p.port else ""
        return f"{p.scheme}://{host}{port}{p.path}"
    except Exception:  # noqa: BLE001
        return s.split("?", 1)[0].split("#", 1)[0]


def _check_engine_config() -> dict:
    """引擎 LLM 凭据及联网能力自检（缺凭据报错，未开启或不支持联网报警告）。"""
    try:
        from . import llm_presets
        from ..engine.dsh_runner import _load_llm_config

        base_url, _, model = _load_llm_config(settings_service.effective_model())
        safe_url = _safe_base_url(base_url)
        llm_cfg = settings_service.get_llm_config()
        matched = llm_presets.match_preset_by_url(base_url)
        if matched and matched.get("web_search_support") == "none":
            return {
                "key": "engine_config",
                "level": "warn",
                "title": "当前模型不支持联网",
                "detail": (
                    f"已配置 {model} @ {safe_url}，但「{matched['name']}」无实时联网搜索能力，"
                    "临场伤停与赛前最新消息无法核实；正式研究建议切换为支持联网的厂商"
                ),
                "action": "settings",
            }
        if not llm_cfg.get("web_search_enabled"):
            return {
                "key": "engine_config",
                "level": "warn",
                "title": "未开启联网核实",
                "detail": (
                    f"已配置 {model} @ {safe_url}，但当前「联网搜索」开关已关闭；"
                    "赛前分析无法核实临场阵容与伤停资讯，请在模型配置中开启并核对联网参数"
                ),
                "action": "settings",
            }
        return {
            "key": "engine_config", "level": "ok", "title": "模型网关",
            "detail": f"已配置：{model} @ {safe_url}（已开启联网配置）",
        }
    except Exception as e:  # noqa: BLE001
        return {
            "key": "engine_config", "level": "error", "title": "模型网关未配置",
            "detail": f"{e}（在「系统设置 → 模型网关」填入网关密钥后新会话生效）",
            "action": "settings",
        }


def _check_sync() -> dict:
    """云同步最近一次失败（未开启/未登录不算故障，只标注现状）。"""
    status = sync_service.status()
    if status.get("last_error"):
        return {
            "key": "sync", "level": "warn", "title": "云同步上次失败",
            "detail": status["last_error"], "action": "settings",
        }
    if not status["enabled"]:
        return {"key": "sync", "level": "idle", "title": "云同步未开启", "detail": "默认关闭，可在「系统设置」开启"}
    if not status["linked"]:
        return {"key": "sync", "level": "idle", "title": "云同步待登录", "detail": "登录球小策账号后可用"}
    return {"key": "sync", "level": "ok", "title": "云同步", "detail": "开关与登录态正常"}


def _check_settle() -> dict:
    """自动结算调度状态与最近一次错误。"""
    st = scheduler_service.status()
    if st.get("last_error"):
        return {
            "key": "settle", "level": "warn", "title": "自动结算上次失败",
            "detail": st["last_error"], "action": "review",
        }
    if not st["enabled"]:
        return {"key": "settle", "level": "idle", "title": "自动结算未开启", "detail": "已在调度中心停用"}
    return {"key": "settle", "level": "ok", "title": "自动结算", "detail": f"每 {st['interval_minutes']} 分钟一次"}


def _check_credentials() -> dict:
    """凭据与配置自检（只看键名与来源，不读出值）：权限过宽、错放类别、冲突、断链。"""
    try:
        import qxc_credentials

        report = qxc_credentials.check()
    except Exception as e:  # noqa: BLE001
        return {"key": "credentials", "level": "error", "title": "凭据文件不可用",
                "detail": str(e), "action": "settings"}
    issues = report["issues"]
    if issues:
        first = issues[0]
        return {
            "key": "credentials", "level": "warn", "title": f"凭据配置有 {len(issues)} 项问题",
            "detail": f"{first.get('key') or first.get('file')}：{first['problem']}（{first['fix']}）",
            "action": "settings",
        }
    try:
        data_dir = Path(app_config.DATA_DIR).resolve()
        studio_root = Path(app_config.STUDIO_ROOT).resolve()
        in_repo = data_dir.is_relative_to(studio_root)
    except OSError:
        in_repo = False
    isolation_hint = (
        "（提示：当前数据目录位于项目根内，使用 AI 管家或二开功能时建议通过 QXC_DATA_DIR 外置隔离）"
        if in_repo
        else "（数据目录已外置隔离）"
    )
    return {"key": "credentials", "level": "ok", "title": "凭据配置",
            "detail": f"存放位置、权限与类别均正常{isolation_hint}"}


async def _check_mcp() -> dict:
    """数据服务（MCP 8601）探活。"""
    try:
        info = await mcp_client.ping()
        return {
            "key": "mcp", "level": "ok", "title": "数据服务",
            "detail": f"连接正常，可用工具 {info['tools']} 个",
        }
    except RuntimeError as e:
        return {
            "key": "mcp", "level": "warn", "title": "数据服务未连接",
            "detail": f"{e}（数据视图与判断结算需要它，请确认 8601 服务已启动）",
            "action": "data",
        }


def _check_datasources() -> dict:
    """数据源自检：读门面写入的数据源健康文件，报告故障/不可用的源（不联网、不拉起插件）。

    门面（football-data）在拉起/重启数据源插件时把状态写进 data/config/datasource-health.json：
    崩溃重启超过上限的源会被标成 faulted——这里把它暴露到自检，用户不必翻日志才知道。
    """
    from . import settings_service

    try:
        cfg = settings_service.get_datasource()
    except Exception as e:  # noqa: BLE001
        return {"key": "datasources", "level": "warn", "title": "数据源配置不可读",
                "detail": f"{type(e).__name__}: {e}", "action": "settings"}
    problems = []
    for pid in cfg.get("enabled") or []:
        opt = (cfg.get("options") or {}).get(pid) or {}
        if opt.get("restarts") and not opt.get("ready"):
            problems.append(f"{opt.get('name') or pid}：{opt.get('reason') or '运行故障'}")
        elif not opt.get("available"):
            problems.append(f"{opt.get('name') or pid}：{opt.get('reason') or '不可用'}")
    if problems:
        return {"key": "datasources", "level": "warn", "title": "数据源有可用性问题",
                "detail": "；".join(problems[:3]), "action": "settings"}
    primary = cfg.get("primary") or "(未启用)"
    return {"key": "datasources", "level": "ok", "title": "数据源",
            "detail": f"主源 {primary}，策略 {cfg.get('strategy')}，启用 {len(cfg.get('enabled') or [])} 个源"}


async def checks(depth: str = "quick") -> dict:
    """自检结果：items + 汇总 level。

    Args:
        depth: "quick" 只查本地（不联网）；"deep" 额外探活数据服务。

    Returns:
        {"level": ok|warn|error, "items": [...], "checked_at": ts, "depth": depth}
    """
    items = [_check_db(), _check_credentials(), _check_engine_config(), _check_settle(), _check_sync(),
             _check_datasources()]
    if depth == "deep":
        items.append(await _check_mcp())

    levels = {i["level"] for i in items}
    overall = "error" if "error" in levels else "warn" if "warn" in levels else "ok"
    return {
        "level": overall,
        "items": items,
        "issues": [i for i in items if i["level"] in ("warn", "error")],
        "checked_at": int(time.time()),
        "depth": depth,
    }


# ---------------------------------------------------------------------------
# 未读事件提醒
# ---------------------------------------------------------------------------

def notices() -> dict:
    """未读事件清单（按来源时间倒序）。

    两类：自动结算出了新结果、云同步最近一次失败；各自与「已读位点」比对，
    只有来源时间晚于已读位点才算未读。不联网、不写库。
    """
    items: list[dict] = []
    seen_settle = _seen(KEY_SEEN_SETTLE)
    seen_sync = _seen(KEY_SEEN_SYNC)

    settle = scheduler_service.status()
    last_run = settle.get("last_run_at") or 0
    settled = int((settle.get("last_result") or {}).get("settled") or 0)
    if last_run and settled > 0 and last_run > seen_settle:
        source = "手动" if settle.get("last_source") == "manual" else "自动"
        items.append({
            "kind": KIND_SETTLE,
            "at": last_run,
            "title": f"{source}结算完成，{settled} 条判断已出结果",
            "detail": "到「复盘归档」查看命中情况",
            "action": "review",
        })

    sync_status = sync_service.status()
    error_at = sync_status.get("last_error_at") or 0
    if sync_status.get("last_error") and error_at > seen_sync:
        items.append({
            "kind": KIND_SYNC,
            "at": error_at,
            "title": "云同步失败",
            "detail": sync_status["last_error"],
            "action": "settings",
        })

    items.sort(key=lambda i: i["at"], reverse=True)
    return {"items": items, "unread": len(items)}


def mark_seen(kind: str) -> dict:
    """标记某类提醒已读（写入当前时间作为位点）。

    Raises:
        ValueError: 未知的提醒类型。
    """
    keys = {KIND_SETTLE: KEY_SEEN_SETTLE, KIND_SYNC: KEY_SEEN_SYNC}
    if kind not in keys:
        raise ValueError(f"未知提醒类型：{kind}")
    settings_service.set_internal_settings({keys[kind]: int(time.time())})
    return notices()


def metrics() -> dict:
    """顶栏全局核心指标（纯本地读取，零假数字，缺失按 None/0 返回）。"""
    accuracy: str | None = None
    hit_rate: float | None = None
    settled_count = 0
    hits_count = 0
    pending_count = 0
    try:
        from judgments import store as judgment_store

        rev = judgment_store.review()
        pending_count = int(rev.get("pending_count") or 0)
        for item in rev.get("by_method") or []:
            settled_count += int(item.get("settled") or 0)
            hits_count += int(item.get("hits") or 0)
        decisive = sum(int(item.get("hits") or 0) + int(item.get("misses") or 0) for item in rev.get("by_method") or [])
        if decisive > 0:
            hit_rate = round(hits_count / decisive, 4)
            accuracy = f"{round(hit_rate * 100, 1)}%"
    except Exception:  # noqa: BLE001
        pass

    ds = settings_service.get_datasource()
    primary_id = ds.get("primary")
    opt = (ds.get("options") or {}).get(primary_id or "") or {}
    provider_label = str(opt.get("name") or primary_id or "未配置")
    is_cloud = bool(opt.get("metered"))
    cloud = ds.get("cloud") or {}
    credits_remaining = cloud.get("credits_remaining")
    credits_text = str(credits_remaining) if credits_remaining is not None else None

    engine_model: str | None = None
    engine_configured = False
    try:
        from ..engine.dsh_runner import _load_llm_config

        _, _, model = _load_llm_config(settings_service.effective_model())
        engine_model = model or None
        engine_configured = bool(engine_model)
    except Exception:  # noqa: BLE001
        engine_model = settings_service.effective_model() or None
        engine_configured = False

    today_credits_used = 0
    today_credits_saved = 0
    today_cloud_calls = 0
    try:
        from . import credit_log_service

        c_today = credit_log_service.today_totals()
        today_credits_used = int(c_today.get("credits_charged") or 0)
        today_credits_saved = int(c_today.get("credits_saved") or 0)
        today_cloud_calls = int(c_today.get("total_calls") or 0)
    except Exception:  # noqa: BLE001
        pass

    return {
        "accuracy": accuracy,
        "hit_rate": hit_rate,
        "settled_count": settled_count,
        "hits_count": hits_count,
        "pending_count": pending_count,
        "provider_id": primary_id,
        "provider_label": provider_label,
        "is_cloud": is_cloud,
        "metered": is_cloud,
        "credits_remaining": credits_remaining,
        "credits_text": credits_text,
        "today_credits_used": today_credits_used,
        "today_credits_saved": today_credits_saved,
        "today_cloud_calls": today_cloud_calls,
        "engine_model": engine_model,
        "engine_configured": engine_configured,
        "scheduler_running": bool(scheduler_service.status().get("running")),
    }
