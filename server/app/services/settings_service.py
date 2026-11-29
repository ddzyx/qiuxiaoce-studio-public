"""设置域服务：隐私四开关、工作台设置（wb_settings）、壁纸、数据源、LLM 接入。

隐私设置真实来源 = data/config/privacy.json（运行态用户状态）——
dsh_runner._telemetry_env 读的就是这份，面板改动直接作用于引擎下次运行；
文件缺失按全关默认回退（D10：全部默认关闭）。
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from ..config import ASSETS_DIR, DATA_DIR, PRIVACY_FILE
from ..db import db

# 引擎遥测读取的隐私文件（dsh_runner 同源；2026-10-06 起落数据目录，见 config）
PRIVACY_FILE = PRIVACY_FILE
WALLPAPER_DIR = DATA_DIR / "wallpapers"

# 隐私四开关（D10）：全部默认关闭，开启需用户显式操作
PRIVACY_KEYS = (
    "telemetry_enabled",
    "sync_enabled",
    "training_consent",
    "attachment_sync_enabled",
)
PRIVACY_DEFAULTS = {k: False for k in PRIVACY_KEYS}

# 允许上传的壁纸类型与大小
WALLPAPER_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
WALLPAPER_MAX = 8 * 1024 * 1024

# 用户可写的工作台设置键白名单（wallpaper_path 等内部键禁止经 /workbench 写入，
# 否则可把任意路径写进 wallpaper_path，再由 GET /wallpaper 读走任意文件/路径穿越）。
WORKBENCH_USER_KEYS = {"default_model", "settle_interval_minutes"}
# 允许 org/model 这类带斜杠的标识，但拒绝 .. 与以 / 开头（防畸形值透传到下游）
_MODEL_ID_RE = re.compile(r"^(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}$")
# 自动结算间隔（分钟）：0 = 关闭自动结算，仅手动触发
SETTLE_INTERVAL_MAX = 1440


class SettingsError(Exception):
    """设置域业务错误。"""


def get_privacy() -> dict:
    """读隐私设置（文件缺失/损坏时回退全关默认值）。"""
    try:
        data = json.loads(PRIVACY_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        data = {}
    return {k: bool(data.get(k, False)) for k in PRIVACY_KEYS} | {
        "updated_at": data.get("updated_at"),
    }


def set_privacy(updates: dict) -> dict:
    """更新隐私开关（只接受白名单键，写回引擎同源文件）。"""
    unknown = set(updates) - set(PRIVACY_KEYS)
    if unknown:
        raise SettingsError(f"未知隐私键：{sorted(unknown)}")
    current = get_privacy()
    current.pop("updated_at", None)
    current.update({k: bool(v) for k, v in updates.items()})
    payload = {
        "version": 1,
        **current,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()),
        "_comment": "球小策工作台隐私设置（D10）。全部默认关闭，开启需用户显式操作。",
    }
    PRIVACY_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = PRIVACY_FILE.with_name(PRIVACY_FILE.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, PRIVACY_FILE)
    return get_privacy()


# ---------------------------------------------------------------------------
# 数据源（数据源插件）：启用列表 + 顺序（第一个为主源）+ 回退策略
#
# 配置文件 data/config/datasource.json（非机密）：
#     {"sources": [{"id": "builtin-demo", "enabled": true}], "strategy": "primary_only"}
# 读取方有两处，口径必须一致：
#   - mcp-football/datasource_router.py（门面按它决定拉起哪些数据源插件、按什么顺序路由）；
#   - 本模块（设置页展示与写入）。
# 结构是 2026-10-27 数据源插件改造后的唯一口径，旧的 {"provider": "..."} 已废弃、不做兼容。
# ---------------------------------------------------------------------------
DATASOURCE_FILE = DATA_DIR / "config" / "datasource.json"
# 门面写入的数据源运行状态（故障/重启次数），设置页与自检读它
DATASOURCE_HEALTH_FILE = DATA_DIR / "config" / "datasource-health.json"
STRATEGY_PRIMARY_ONLY = "primary_only"
STRATEGY_FALLBACK = "fallback"
DATASOURCE_STRATEGIES = (STRATEGY_PRIMARY_ONLY, STRATEGY_FALLBACK)
# 默认配置：只启用内置演示源（显式列出 = 显式启用，演示源不作为任何回退兜底）
DEFAULT_METERED_CALL_LIMIT = 20
MIN_METERED_CALL_LIMIT = 1
MAX_METERED_CALL_LIMIT = 200
DEFAULT_DATASOURCE = {"sources": [{"id": "builtin-demo", "enabled": True}],
                      "strategy": STRATEGY_PRIMARY_ONLY,
                      "metered_call_limit": DEFAULT_METERED_CALL_LIMIT}
DEMO_DB_FILE = ASSETS_DIR / "data-pack" / "football_demo.db"
# 计费源（首次启用要让用户确认消费）
METERED_SOURCE_IDS = ("builtin-qxc-cloud",)


def _normalize_datasource(raw: object) -> dict:
    """把任意输入规范成合法配置（未知策略回落 primary_only；去掉重复/空 id；上限夹在合法区间）。"""
    if not isinstance(raw, dict):
        return json.loads(json.dumps(DEFAULT_DATASOURCE))
    strategy = str(raw.get("strategy") or "").strip().lower()
    if strategy not in DATASOURCE_STRATEGIES:
        strategy = STRATEGY_PRIMARY_ONLY
    sources: list[dict] = []
    seen: set[str] = set()
    for item in raw.get("sources") or []:  # type: ignore[union-attr]
        if not isinstance(item, dict):
            continue
        pid = str(item.get("id") or "").strip()
        if not pid or pid in seen:
            continue
        seen.add(pid)
        sources.append({"id": pid, "enabled": bool(item.get("enabled"))})
    if not sources:
        sources = json.loads(json.dumps(DEFAULT_DATASOURCE["sources"]))
    raw_limit = raw.get("metered_call_limit")
    if isinstance(raw_limit, int) and not isinstance(raw_limit, bool) and MIN_METERED_CALL_LIMIT <= raw_limit <= MAX_METERED_CALL_LIMIT:
        limit_val = raw_limit
    else:
        limit_val = DEFAULT_METERED_CALL_LIMIT
    return {"sources": sources, "strategy": strategy, "metered_call_limit": limit_val}


# 内置/官方数据源插件在未启动过健康检查文件时的静态兜底元数据
# 注意：严格对齐各插件 mcp/server.py 的 SOURCE / PREFIX / REQUIRED_TOOLS + OPTIONAL_TOOLS，
# 避免改动 plugin manifest schema。
_BUILTIN_DS_META: dict[str, dict] = {
    "builtin-demo": {
        "source_label": "demo",
        "prefix": "demo:",
        "tools": [
            "ds_capabilities", "search_teams", "get_team", "search_leagues",
            "list_fixtures", "get_fixture", "get_team_recent_fixtures", "get_h2h",
            "get_team_injuries", "get_team_squad", "get_fixture_odds",
            "get_odds_movements", "get_match_pack",
        ],
    },
    "builtin-qxc-cloud": {
        "source_label": "qxc_cloud",
        "prefix": "qxc:",
        "tools": [
            "ds_capabilities", "search_teams", "get_team", "search_leagues",
            "list_fixtures", "get_fixture", "get_team_recent_fixtures", "get_h2h",
            "get_team_injuries", "get_team_squad", "get_fixture_odds",
            "get_odds_movements", "get_match_pack",
            "get_standings", "get_league_topscorers", "get_league_topassists",
        ],
    },
    "official-local-import": {
        "source_label": "local",
        "prefix": "local:",
        "tools": [
            "ds_capabilities", "search_teams", "get_team", "search_leagues",
            "list_fixtures", "get_fixture", "get_team_recent_fixtures", "get_h2h",
            "get_team_injuries", "get_team_squad", "get_fixture_odds",
            "get_match_pack",
        ],
    },
}


def load_datasource_config() -> dict:
    """读数据源配置（文件缺失/损坏时用默认配置）。"""
    try:
        raw = json.loads(DATASOURCE_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        raw = None
    return _normalize_datasource(raw)


def _datasource_health() -> dict:
    """读门面写入的数据源运行状态（未运行过返回空字典）。"""
    try:
        data = json.loads(DATASOURCE_HEALTH_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _source_ready(item: dict, cloud: dict) -> tuple[bool, str]:
    """判断某个数据源能否取数，并给出不能取数的真实原因。

    Args:
        item: 内置/官方/已安装数据源插件的描述（见 plugins.builtin.datasource_plugins）。
        cloud: 开放平台账号状态（含 configured 标记）。
    Returns:
        (是否可用, 原因)；原因为空串表示可用。
    """
    pid = str(item.get("id") or "")
    if item.get("dir") is None:
        return False, "插件内容目录不存在（可能被手工删除），到「插件」页重装"
    if not item.get("enabled", True):
        return False, "该数据源插件在「插件」页被停用，启用后才能取数"
    if pid in METERED_SOURCE_IDS and not bool(cloud.get("configured")):
        return False, "缺配置：还没登录领取开放平台数据密钥（到「系统设置 → 数据源与账号」登录）"
    if pid == "builtin-demo" and not DEMO_DB_FILE.exists():
        return False, "内置演示数据包 football_demo.db 缺失，需重新获取发行包"
    # 本地导入源「还没导入数据」不算不可用，只是查询结果会是 empty（由 ai_note 说明）
    return True, ""


def get_datasource() -> dict:
    """数据源配置 + 每个源的就绪状态 + 门面写入的运行状态。

    2026-10-27 起为「数据源插件」口径：启用列表 + 顺序（第一个是主源）+ 回退策略；
    旧的 provider 二选一字段已废弃（开发期不做兼容），设置页与门面读同一份文件。
    """
    from ..plugins import builtin as builtin_mod
    from ..plugins import registry as plugin_registry

    try:
        builtin_mod.sync_builtins()   # 幂等：确保内置/官方插件已登记（可被设置页与门面识别）
    except Exception:  # noqa: BLE001  登记失败不影响读配置（门面仍能按 engine-assets 目录取数）
        pass
    from . import creator_service  # 延迟导入，避免与 auth 服务的循环依赖

    cloud = creator_service.status()
    cfg = load_datasource_config()
    health = (_datasource_health().get("sources") or {})
    options: dict[str, dict] = {}
    for item in builtin_mod.datasource_plugins():
        pid = str(item["id"])
        available, reason = _source_ready(item, cloud)
        state = (health.get(pid) or {})
        run_state = str(state.get("state") or "")
        fallback_meta = _BUILTIN_DS_META.get(pid) or {}
        options[pid] = {
            "id": pid,
            "name": item.get("name") or pid,
            "kind": item.get("source"),           # builtin / official / store / local / dev
            "available": available,
            "ready": available and run_state in ("", "ok"),
            "reason": reason or ("" if run_state in ("", "ok") else
                                 f"运行状态：{run_state}（{state.get('last_error') or '详见系统自检'}）"),
            "metered": pid in METERED_SOURCE_IDS,
            "restarts": int(state.get("restarts") or 0),
            "source_label": state.get("source") or fallback_meta.get("source_label") or "",
            "prefix": state.get("prefix") or fallback_meta.get("prefix") or "",
            "tools": state.get("tools") or list(fallback_meta.get("tools") or []),
            "installed": bool(item.get("installed")),
        }
    enabled = [item["id"] for item in cfg["sources"] if item["enabled"]]
    env_forced = (os.environ.get("QXC_DATASOURCE") or "").strip().lower()
    env_limit_raw = (os.environ.get("QXC_METERED_CALL_LIMIT") or "").strip()
    env_limit_val: int | None = None
    if env_limit_raw:
        try:
            parsed_env = int(env_limit_raw)
            if parsed_env >= 0:
                env_limit_val = parsed_env
        except ValueError:
            pass
    cfg_limit = int(cfg.get("metered_call_limit") or DEFAULT_METERED_CALL_LIMIT)
    effective_limit = env_limit_val if env_limit_val is not None else cfg_limit
    for item in cfg["sources"]:
        options.setdefault(str(item["id"]), {
            "id": str(item["id"]), "name": str(item["id"]), "kind": None,
            "available": False, "ready": False,
            "reason": "该数据源插件未安装或已被卸载（到「插件」页查看）",
            "metered": str(item["id"]) in METERED_SOURCE_IDS, "restarts": 0,
            "source_label": "", "prefix": "", "tools": [], "installed": False,
        })
    cloud_opts = {
        "available": bool(cloud.get("configured")),
        "api_key_mask": cloud.get("api_key_mask"),
        "credits_remaining": cloud.get("credits_remaining"),
        "credits_expire_at": cloud.get("credits_expire_at"),
        "recharge_url": cloud.get("recharge_url"),
        "portal_url": cloud.get("portal_url"),
    }
    ds_out = {
        "strategy": cfg["strategy"],
        "strategies": list(DATASOURCE_STRATEGIES),
        "sources": cfg["sources"],
        "enabled": enabled,
        "primary": enabled[0] if enabled else None,
        "options": options,
        "env_forced": env_forced or None,
        "metered_call_limit": cfg_limit,
        "metered_call_limit_effective": effective_limit,
        "metered_call_limit_default": DEFAULT_METERED_CALL_LIMIT,
        "metered_call_limit_min": MIN_METERED_CALL_LIMIT,
        "metered_call_limit_max": MAX_METERED_CALL_LIMIT,
        "metered_call_limit_env_forced": env_limit_val,
        "dynamic": True,
        "qxc_cloud_ready": bool(cloud.get("configured")),
        "cloud": cloud_opts,
        "health_updated_at": _datasource_health().get("updated_at"),
        "note": (
            "第一个启用的数据源是主源；fallback 策略下主源没有数据时自动查下一个源并在结果里标注来源。"
            "改动即时生效，无需重启。演示数据源仅含虚构 2025/26 赛季示例赛程（2 个虚构联赛、64 场比赛，日期 2025-09～2026-05）；当前真实赛季需要「球小策云端」或「本地导入」。"
        ),
    }
    from . import prompt_policy_service

    policy = prompt_policy_service.resolve_runtime_policy(datasource_cfg=ds_out)
    ds_out["runtime_policy"] = prompt_policy_service.public_policy_summary(policy)
    return ds_out


def set_datasource(sources: list[dict] | None = None,
                   strategy: str | None = None,
                   metered_call_limit: object = None) -> dict:
    """写数据源配置（启用列表 + 顺序 + 策略 + 单轮计费熔断上限），供门面即时按新配置路由。

    Args:
        sources: [{id, enabled}]，顺序即路由顺序（第一个启用的是主源）；None 表示不改。
        strategy: primary_only / fallback；None 表示不改。
        metered_call_limit: 单轮云端调用硬熔断上限（1~200 整数）；None 表示不改。

    Raises:
        SettingsError: 未知数据源 id、未知策略、一个源都没启用、或上限不在合法整数范围。
    """
    from ..plugins import builtin as builtin_mod

    cfg = load_datasource_config()
    if sources is not None:
        known = {str(item["id"]) for item in builtin_mod.datasource_plugins()}
        known |= {str(item["id"]) for item in cfg["sources"]}
        clean: list[dict] = []
        seen: set[str] = set()
        for item in sources:
            pid = str((item or {}).get("id") or "").strip()
            if not pid:
                raise SettingsError("数据源条目缺少 id")
            if pid not in known:
                raise SettingsError(f"未知数据源：{pid}（可用：{'、'.join(sorted(known)) or '（无）'}）")
            if pid in seen:
                continue
            seen.add(pid)
            clean.append({"id": pid, "enabled": bool((item or {}).get("enabled"))})
        if not clean:
            raise SettingsError("至少要保留一个数据源条目")
        if not any(item["enabled"] for item in clean):
            raise SettingsError("至少要启用一个数据源，否则取数无法进行")
        cfg["sources"] = clean
    if strategy is not None:
        value = str(strategy).strip().lower()
        if value not in DATASOURCE_STRATEGIES:
            raise SettingsError(f"未知回退策略：{value}（可选 {'、'.join(DATASOURCE_STRATEGIES)}）")
        cfg["strategy"] = value
    if metered_call_limit is not None:
        if isinstance(metered_call_limit, bool) or not isinstance(metered_call_limit, int):
            raise SettingsError(
                f"单轮云端调用上限必须是 {MIN_METERED_CALL_LIMIT}～{MAX_METERED_CALL_LIMIT} 的整数"
            )
        if not (MIN_METERED_CALL_LIMIT <= metered_call_limit <= MAX_METERED_CALL_LIMIT):
            raise SettingsError(
                f"单轮云端调用上限必须在 {MIN_METERED_CALL_LIMIT}～{MAX_METERED_CALL_LIMIT} 之间（默认 {DEFAULT_METERED_CALL_LIMIT}）"
            )
        cfg["metered_call_limit"] = metered_call_limit
    payload = {"sources": cfg["sources"], "strategy": cfg["strategy"],
               "metered_call_limit": int(cfg.get("metered_call_limit") or DEFAULT_METERED_CALL_LIMIT),
               "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())}
    DATASOURCE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DATASOURCE_FILE.with_name(DATASOURCE_FILE.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, DATASOURCE_FILE)
    return get_datasource()


def datasource_primary() -> str | None:
    """当前主数据源 id（第一个启用的源；没有则 None）。"""
    enabled = [item["id"] for item in load_datasource_config()["sources"] if item["enabled"]]
    return enabled[0] if enabled else None


def _is_within_wallpaper_dir(path_str: str) -> bool:
    """校验路径确实位于壁纸目录内（防越界读取/删除任意文件）。"""
    try:
        target = Path(path_str).resolve()
        root = WALLPAPER_DIR.resolve()
    except Exception:  # noqa: BLE001
        return False
    return target == root or root in target.parents


def wallpaper_file() -> Path | None:
    """返回当前壁纸文件路径；不存在或越界返回 None。"""
    path = get_workbench_settings().get("wallpaper_path")
    if not path or not _is_within_wallpaper_dir(path):
        return None
    p = Path(path)
    return p if p.exists() else None


def get_workbench_settings() -> dict:
    """工作台键值设置（wb_settings 表）。"""
    with db() as conn:
        return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM wb_settings")}


def _write_workbench(updates: dict) -> None:
    """底层键值写入（调用方负责白名单校验）；每次写入记录 updated_at 供云同步较新者胜判断。"""
    ts = int(time.time())
    with db() as conn:
        for k, v in updates.items():
            conn.execute(
                "INSERT INTO wb_settings (key, value, updated_at) VALUES (?, ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                (k, str(v), ts),
            )
        conn.commit()


def set_internal_settings(updates: dict) -> None:
    """内部状态键写入（不经用户白名单，仅供服务层记录自身状态，如结算调度）。"""
    _write_workbench(updates)


def validate_workbench_updates(updates: dict) -> dict:
    """校验并规范化工作台用户设置（只校验不落库）。

    修复（2026-10-05）：数值 0 此前被 `or ""` 吃成空串误拒——
    `settle_interval_minutes: 0`（关闭自动结算）必须与字符串 "0" 等价可用。

    Raises:
        SettingsError: 未知键或值格式不合法。
    """
    if not updates:
        raise SettingsError("没有可更新的设置项")
    unknown = set(updates) - WORKBENCH_USER_KEYS
    if unknown:
        raise SettingsError(f"不支持的工作台设置键：{sorted(unknown)}")
    validated = dict(updates)
    if "default_model" in validated:
        model = str(validated["default_model"] or "").strip()
        if model and not _MODEL_ID_RE.match(model):
            raise SettingsError("模型标识格式不合法")
        validated["default_model"] = model
    if "settle_interval_minutes" in validated:
        raw = validated["settle_interval_minutes"]
        raw = "" if raw is None else str(raw).strip()
        if not raw.isdigit() or int(raw) > SETTLE_INTERVAL_MAX:
            raise SettingsError(f"结算间隔须为 0-{SETTLE_INTERVAL_MAX} 的整数分钟（0 = 关闭自动结算）")
        validated["settle_interval_minutes"] = str(int(raw))
    return validated


def get_workbench_settings_with_ts() -> dict:
    """工作台设置（键 -> {value, updated_at}），云同步快照构建用。"""
    with db() as conn:
        return {
            r["key"]: {"value": r["value"], "updated_at": int(r["updated_at"] or 0)}
            for r in conn.execute("SELECT key, value, updated_at FROM wb_settings")
        }


def set_workbench_settings(updates: dict) -> dict:
    """写入工作台键值设置（仅白名单键，值先经 validate_workbench_updates 校验）。"""
    validated = validate_workbench_updates(updates)
    _write_workbench(validated)
    return get_workbench_settings()


def save_wallpaper(filename: str, content: bytes) -> dict:
    """保存壁纸文件并在 wb_settings 记录路径。

    Raises:
        SettingsError: 类型/大小不允许。
    """
    ext = Path(filename).suffix.lower()
    if ext not in WALLPAPER_EXTS:
        raise SettingsError(f"不支持的壁纸类型 {ext}，仅支持 {sorted(WALLPAPER_EXTS)}")
    if len(content) > WALLPAPER_MAX:
        raise SettingsError(f"壁纸超过大小限制（{WALLPAPER_MAX // 1024 // 1024}MB）")
    WALLPAPER_DIR.mkdir(parents=True, exist_ok=True)
    path = WALLPAPER_DIR / f"wallpaper{ext}"
    path.write_bytes(content)
    # 历史遗留的其他扩展名壁纸一并清理，避免多份壁纸共存
    for other in WALLPAPER_DIR.glob("wallpaper.*"):
        if other != path:
            other.unlink(missing_ok=True)
    _write_workbench({"wallpaper_path": str(path)})
    return get_workbench_settings()


def clear_wallpaper() -> dict:
    """清除壁纸（删文件+设置项）。"""
    settings = get_workbench_settings()
    old = settings.get("wallpaper_path")
    if old and _is_within_wallpaper_dir(old):
        Path(old).unlink(missing_ok=True)
    with db() as conn:
        conn.execute("DELETE FROM wb_settings WHERE key = 'wallpaper_path'")
        conn.commit()
    return get_workbench_settings()


# ---------------------------------------------------------------------------
# 记忆（2.4 记忆流：MEMORY.md 索引 + 主题文件，用户可查看/清除）
# ---------------------------------------------------------------------------

# 记忆实体目录 = 引擎真实读写位置（dsh_runner 沙箱约定：cwd/memory，E5 实测）；
# engine-assets/memory 只是首次种子，面板必须读运行时目录，否则显示/删除皆错位
MEMORY_DIR = DATA_DIR / "workspace" / "memory"
MEMORY_INDEX = MEMORY_DIR / "MEMORY.md"


def list_memory() -> dict:
    """记忆清单：索引全文 + 主题文件列表（名称/大小/修改时间）。目录未生成时返回空态。"""
    files = []
    if MEMORY_DIR.is_dir():
        for f in sorted(MEMORY_DIR.glob("*.md")):
            if f.name == "MEMORY.md":
                continue
            st = f.stat()
            files.append({"name": f.name, "size": st.st_size, "updated_at": int(st.st_mtime)})
    index = MEMORY_INDEX.read_text(encoding="utf-8") if MEMORY_INDEX.exists() else ""
    return {"index": index, "files": files}


def delete_memory_file(filename: str) -> dict:
    """清除一个记忆主题文件，并从索引中移除对应行（严格防跨平台路径穿越与符号链接删除）。"""
    if (
        not isinstance(filename, str)
        or not filename.endswith(".md")
        or filename == "MEMORY.md"
        or "/" in filename
        or "\\" in filename
        or ".." in filename
        or ":" in filename
        or "\x00" in filename
    ):
        raise SettingsError(f"不允许清除的记忆文件：{filename}")
    target = MEMORY_DIR / filename
    if target.is_symlink():
        raise SettingsError(f"不允许清除的记忆文件：{filename}")
    try:
        mem_root = MEMORY_DIR.resolve()
        resolved_target = target.resolve()
    except OSError as exc:
        raise SettingsError(f"不允许清除的记忆文件：{filename}") from exc
    if resolved_target.parent != mem_root:
        raise SettingsError(f"不允许清除的记忆文件：{filename}")
    if not target.exists():
        raise SettingsError(f"记忆文件不存在：{filename}")
    if not target.is_file():
        raise SettingsError(f"不允许清除的记忆文件：{filename}")
    target.unlink()
    if MEMORY_INDEX.exists():
        lines = MEMORY_INDEX.read_text(encoding="utf-8").splitlines()
        kept = [ln for ln in lines if filename not in ln]
        MEMORY_INDEX.write_text("\n".join(kept) + "\n", encoding="utf-8")
    return list_memory()


def effective_model() -> str | None:
    """用户在工作台设置的默认模型（未设置/为空则返回 None，由引擎回退环境变量默认）。"""
    return (get_workbench_settings().get("default_model") or "").strip() or None


def _engine_api_key() -> str:
    """引擎实际使用的密钥：QXC_LLM_API_KEY → CPA_API_KEY（经 qxc_credentials 现读）。

    与 dsh_runner._load_llm_config 同口径——界面展示/保存/自检都必须指向引擎真正
    读取的那个来源，否则用户在「系统设置 → 模型网关」改了密钥却不生效。
    """
    from ..engine.dsh_runner import _llm_file_config

    return (_llm_file_config().get("api_key") or "").strip()


def get_llm_config() -> dict:
    """当前 LLM 接入配置（key 只回脱敏值，永不回传原文）。

    与 dsh_runner._load_llm_config 同源口径：llm.json 优先，环境变量兜底。
    用 `or` 而非 get 默认值：空串值视为未设置，逐级回退。

    除网关与密钥外，还回直连/推演通路的可编辑项：
    - web_search_enabled：是否启用联网核实（默认开，仅显式保存为 false 时关闭）；
    - extra_body：附加参数（JSON 对象），开启联网时深合并进请求体；
    - max_tokens：单次生成输出上限（默认 16384）。
    """
    from ..engine.direct_llm import DEFAULT_MAX_TOKENS
    from ..engine.dsh_runner import (
        DEFAULT_LLM_BASE_URL,
        DEFAULT_LLM_MODEL,
        _llm_file_config,
    )

    file_cfg = _llm_file_config()
    key = _engine_api_key()
    base_url = file_cfg.get("base_url") or os.environ.get("QXC_LLM_BASE_URL") or DEFAULT_LLM_BASE_URL
    model_main = effective_model() or os.environ.get("QXC_LLM_MODEL_MAIN") or DEFAULT_LLM_MODEL
    extra_body = file_cfg.get("extra_body")
    if not isinstance(extra_body, dict):
        from . import llm_presets

        extra_body = llm_presets.recommend_extra_body_for_model(base_url, model_main)
    try:
        max_tokens = int(file_cfg.get("max_tokens") or DEFAULT_MAX_TOKENS)
    except (TypeError, ValueError):
        max_tokens = DEFAULT_MAX_TOKENS
    return {
        "base_url": base_url,
        "model_main": model_main,
        "model_env_default": os.environ.get("QXC_LLM_MODEL_MAIN") or DEFAULT_LLM_MODEL,
        "api_key_masked": (key[:6] + "…" + key[-4:]) if len(key) > 12 else ("已配置" if key else "未配置"),
        "has_key": bool(key),
        "web_search_enabled": bool(file_cfg.get("web_search_enabled", True)),
        "extra_body": extra_body,
        "max_tokens": max_tokens,
        "config_file": str(__import__("qxc_credentials").credential_file()),
        "settle_interval_minutes": settle_interval_minutes(),
    }


# ---------------------------------------------------------------------------
# LLM 接入配置编辑（写 data/config/llm.json —— 界面保存的唯一落点，0600。
# 冻结打包环境无 server/.env 且安装目录只读，故不再写 .env；
# .env 环境变量口径保留为开发期兜底，文件值优先于环境变量，见 dsh_runner._llm_file_config）
# ---------------------------------------------------------------------------

_BASE_URL_RE = re.compile(r"^https?://[^\s/]+(:\d+)?(/[^\s]*)?$")
LLM_CONFIG_FILE = DATA_DIR / "config" / "llm.json"


def _read_llm_file() -> dict:
    """读 llm.json 现值（缺失/损坏返回空 dict，保存时在其基础上增量更新）。"""
    try:
        data = json.loads(LLM_CONFIG_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.pop("api_key", None)
            return data
        return {}
    except Exception:  # noqa: BLE001
        return {}


def settle_interval_minutes() -> int:
    """生效的自动结算间隔（分钟）：工作台设置优先，缺失回落环境变量，0 = 关闭。

    2026-10-07 起默认 0（关闭）：自动结算在云端源下会对缺失赛果逐场调用开放平台
    （按点数计费），后台默认开启等于隐性消费——用户显式设置间隔后才启用。
    """
    raw = (get_workbench_settings().get("settle_interval_minutes") or "").strip()
    if raw.isdigit():
        return int(raw)
    env = (os.environ.get("QXC_SETTLE_INTERVAL_MINUTES") or "").strip()
    return int(env) if env.isdigit() else 0


# 附加参数（extra_body）里禁止出现的「基础键」：这些键由程序按协议固定生成，
# 用户写进附加参数会覆盖掉模型名/消息/流式开关，直接造成调用失败或行为错乱
# （例如把 stream 改成 false，前端就再也收不到增量）。
EXTRA_BODY_RESERVED_KEYS = frozenset({
    "model", "messages", "stream", "stream_options", "max_tokens", "temperature",
    "top_p", "n", "stop", "frequency_penalty", "presence_penalty", "user", "input", "prompt",
})
MAX_TOKENS_MIN = 256
MAX_TOKENS_MAX = 131072


def validate_extra_body(extra_body: object) -> dict:
    """校验并规范化附加参数（必须是 JSON 对象，且不含协议基础键）。

    Args:
        extra_body: 用户提交的附加参数（dict，或 JSON 字符串）。

    Returns:
        规范化后的 dict（原样深拷贝语义：外层新建）。

    Raises:
        SettingsError: 不是对象、含基础键、体量过大。
    """
    value = extra_body
    if isinstance(value, str):
        try:
            value = json.loads(value or "{}")
        except json.JSONDecodeError as e:
            raise SettingsError(f"附加参数必须是合法 JSON 对象（解析失败：{e.msg}）") from e
    if not isinstance(value, dict):
        raise SettingsError("附加参数必须是 JSON 对象（如 {\"tools\":[{\"google_search\":{}}]}）")
    reserved = sorted(set(value) & EXTRA_BODY_RESERVED_KEYS)
    if reserved:
        raise SettingsError(
            f"附加参数不能包含基础键：{'、'.join(reserved)}（这些键由程序按协议生成）")
    text = json.dumps(value, ensure_ascii=False)
    if len(text) > 20000:
        raise SettingsError(f"附加参数过大（{len(text)} 字符，上限 20000）")
    return value


def save_llm_config(base_url: str | None = None, api_key: str | None = None, *,
                    web_search_enabled: bool | None = None,
                    extra_body: object | None = None,
                    max_tokens: int | None = None) -> dict:
    """保存 LLM 接入配置（密钥写本机凭据文件；其余元数据写 llm.json，即时生效）。

    api_key 为 None/空串表示「不修改」，前端永不回显原文故不会误清空；
    web_search_enabled / extra_body / max_tokens 为 None 表示「不修改」。

    Args:
        base_url: 网关地址（形如 https://网关域名/v1）。
        api_key: 访问密钥（只落凭据文件，不写 JSON）。
        web_search_enabled: 直连请求是否附加联网参数。
        extra_body: 附加参数（JSON 对象，开启联网时深合并进请求体）。
        max_tokens: 单次生成输出上限。

    Raises:
        SettingsError: 取值不合法。
    """
    updates: dict[str, str] = {}
    if base_url is not None:
        url = base_url.strip().rstrip("/")
        if url and not _BASE_URL_RE.match(url):
            raise SettingsError("网关地址必须是 http(s):// 开头的合法 URL")
        updates["QXC_LLM_BASE_URL"] = url
    if api_key:
        key = api_key.strip()
        if len(key) < 8 or len(key) > 512 or any(c in key for c in "\r\n"):
            raise SettingsError("访问密钥格式不合法（长度 8-512，无换行）")
        updates["QXC_LLM_API_KEY"] = key
    extra_value = None
    if extra_body is not None:
        extra_value = validate_extra_body(extra_body)
    if max_tokens is not None:
        try:
            value = int(max_tokens)
        except (TypeError, ValueError) as e:
            raise SettingsError("输出上限 max_tokens 必须是整数") from e
        if not MAX_TOKENS_MIN <= value <= MAX_TOKENS_MAX:
            raise SettingsError(
                f"输出上限 max_tokens 须为 {MAX_TOKENS_MIN}-{MAX_TOKENS_MAX} 的整数（当前 {value}）")
    if (not updates and web_search_enabled is None and extra_value is None
            and max_tokens is None):
        raise SettingsError("没有可更新的配置项")

    payload = _read_llm_file()
    old_base = (
        str(payload.get("base_url") or "")
        or os.environ.get("QXC_LLM_BASE_URL")
        or ""
    ).strip().rstrip("/")
    origin_changed = False
    if "QXC_LLM_BASE_URL" in updates:
        new_base = updates.pop("QXC_LLM_BASE_URL")
        old_origin = _url_origin(old_base)
        new_origin = _url_origin(new_base)
        if old_origin is not None and new_origin != old_origin:
            origin_changed = True
        payload["base_url"] = new_base
    if "QXC_LLM_API_KEY" in updates:
        from qxc_credentials import write_credentials

        write_credentials({"QXC_LLM_API_KEY": updates.pop("QXC_LLM_API_KEY")})
    elif origin_changed:
        # 网关变更到不同 (scheme, host, port) 且未同时传入新密钥：自动清空旧密钥与旧扩展头，
        # 防止两步改 URL（先保存新 URL 留空 key，再触发探测/请求）套取旧网关凭据。
        from qxc_credentials import write_credentials

        write_credentials({"QXC_LLM_API_KEY": ""})
        payload.pop("extra_headers", None)
    if origin_changed and "extra_headers" in payload:
        payload.pop("extra_headers", None)
    if web_search_enabled is not None:
        payload["web_search_enabled"] = bool(web_search_enabled)
    if extra_value is not None:
        payload["extra_body"] = extra_value
    if max_tokens is not None:
        payload["max_tokens"] = int(max_tokens)
    payload.pop("api_key", None)
    payload["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
    LLM_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = LLM_CONFIG_FILE.with_name(LLM_CONFIG_FILE.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, LLM_CONFIG_FILE)
    return get_llm_config()



def _url_origin(url: str) -> tuple[str, str, int] | None:
    """提取 HTTP(S) URL 的 (scheme, hostname, port) 规范同源三元组（拒绝空白与凭据段）。"""
    from urllib.parse import urlsplit

    raw = (url or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return None
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError:
        return None
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return (scheme, host, int(port))


class _CrossOriginRedirectBlocked(Exception):
    """测试模型连接时目标网关返回跨源 30x 重定向，拒绝携带凭据自动跳转。"""


def test_llm_config(
    base_url: str | None = None,
    api_key: str | None = None,
    *,
    preset_id: str | None = None,
) -> dict:
    """连通性自检：请求 {base_url}/models（OpenAI 兼容探测端点），不回显密钥。

    安全约束：
    - 完整接入 llm_presets 的静态 SSRF 校验与 DNS 多记录校验（阻断私网、环回、链路本地、云元数据等非公网单播 IP，
      仅豁免受保护端口之外的本机环回 Ollama）；
    - 仅当测试地址与已保存网关地址完全同源（scheme/host/port 一致）时，才允许复用已保存密钥与
      extra_headers；切换网关地址但留空密钥时明确拒绝，防止误把旧密钥发往其他网关；
    - 禁止 urllib 在 30x 重定向时自动把 Authorization / 自定义头转发到不同源地址；
    - 响应体严格有界读取（上限 2MB），超限立即中止报错防内存耗尽。
    """
    import urllib.error
    import urllib.request

    from . import llm_presets
    from ..engine.direct_llm import provider_extra_headers
    from ..engine.dsh_runner import DEFAULT_LLM_BASE_URL, _llm_file_config, _llm_provider

    file_cfg = _llm_file_config()
    saved_base = (
        str(file_cfg.get("base_url") or "")
        or os.environ.get("QXC_LLM_BASE_URL")
        or DEFAULT_LLM_BASE_URL
    ).strip().rstrip("/")
    base = (base_url or saved_base).strip().rstrip("/")
    if not _BASE_URL_RE.match(base):
        return {"ok": False, "error": "网关地址必须是 http(s):// 开头的合法 URL"}

    target_origin = _url_origin(base)
    saved_origin = _url_origin(saved_base)
    if target_origin is None:
        return {"ok": False, "error": "网关地址格式无效，请检查协议、主机名与端口"}

    is_ollama = llm_presets._is_ollama_target(base, preset_id)
    allow_local_loopback = (
        is_ollama
        if preset_id
        else llm_presets._is_allowed_local_loopback_gateway(base)
    )
    static_err = llm_presets._validate_probe_target_static(base, is_ollama=allow_local_loopback)
    if static_err:
        return {"ok": False, "error": static_err}

    same_origin = bool(saved_origin is not None and target_origin == saved_origin)

    provided_key = (api_key or "").strip()
    if provided_key:
        key = provided_key
    elif same_origin:
        key = _engine_api_key().strip()
    elif is_ollama:
        key = "ollama"
    else:
        return {
            "ok": False,
            "error": "已修改网关地址，请填写新网关的访问密钥后再测试（安全策略禁止向不同源网关复用已保存密钥）",
        }
    if not key:
        if is_ollama:
            key = "ollama"
        else:
            return {"ok": False, "error": "尚未配置访问密钥"}

    # 仅字面量 localhost 允许解析至环回；外部域名若解析至 127.0.0.1 一律按 DNS Rebinding 阻断
    dns_allow_loopback = allow_local_loopback and target_origin[1] == "localhost"
    dns_err = llm_presets._validate_probe_target_dns(base, is_ollama=dns_allow_loopback)
    if dns_err:
        return {"ok": False, "error": dns_err}

    custom_headers = (
        file_cfg.get("extra_headers")
        if same_origin and isinstance(file_cfg.get("extra_headers"), dict)
        else None
    )
    extra = provider_extra_headers(
        base,
        provider=_llm_provider() if same_origin else "",
        custom_headers=custom_headers,
    )
    req = urllib.request.Request(
        f"{base}/models",
        headers={"Authorization": f"Bearer {key}", **extra},
    )

    class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req_obj, fp, code, msg, headers, newurl):
            if _url_origin(newurl) != target_origin:
                raise _CrossOriginRedirectBlocked("跨源重定向已阻断")
            return super().redirect_request(req_obj, fp, code, msg, headers, newurl)

    opener = urllib.request.build_opener(_SameOriginRedirectHandler())
    max_bytes = llm_presets.MAX_PROBE_RESPONSE_BYTES
    try:
        with opener.open(req, timeout=8) as resp:  # noqa: S310 - 已通过同源、静态 SSRF 与 DNS 多记录校验
            raw = resp.read(max_bytes + 1)
            if len(raw) > max_bytes:
                return {"ok": False, "error": "模型探测响应体积超过 2MB 上限，已中止读取"}
            loaded = json.loads(raw.decode("utf-8", "replace") or "{}")
            payload = loaded if isinstance(loaded, dict) else {}
    except _CrossOriginRedirectBlocked:
        return {"ok": False, "error": "目标网关返回跨源重定向，出于安全策略已拒绝携带密钥自动跳转"}
    except urllib.error.HTTPError as e:
        return {"ok": False, "status": e.code, "error": f"网关返回 HTTP {e.code}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"连接失败：{type(e).__name__}"}

    raw_items = [m for m in (payload.get("data") or []) if isinstance(m, dict) and m.get("id")]
    ids = [m.get("id") for m in raw_items]
    if raw_items:
        llm_presets.record_discovered_models(base, raw_items, preset_id=preset_id)
    return {"ok": True, "status": 200, "model_count": len(ids), "models": ids[:20]}


# ---------------------------------------------------------------------------
# 首次合意协议状态（legal-consent.json）与实时数据隐私态势（privacy-status）
# ---------------------------------------------------------------------------

LEGAL_CONSENT_VERSION = "2026.11"


def _legal_consent_file() -> Path:
    """动态解析首次使用协议同意状态落盘路径（随 DATA_DIR 隔离迁移，非机密）。"""
    from .. import config as app_config

    return Path(app_config.DATA_DIR) / "config" / "legal-consent.json"


def get_legal_consent() -> dict:
    """读取首次使用合意协议（使用协议 / 隐私声明 / MIT 开源许可 / 使用限制）确认状态。"""
    fp = _legal_consent_file()
    data: dict = {}
    try:
        if fp.is_file():
            loaded = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
    except Exception:  # noqa: BLE001
        data = {}
    accepted_ver = str(data.get("accepted_version") or "").strip()
    accepted_at = data.get("accepted_at")
    return {
        "accepted": bool(accepted_ver == LEGAL_CONSENT_VERSION and accepted_at),
        "current_version": LEGAL_CONSENT_VERSION,
        "accepted_version": accepted_ver or None,
        "accepted_at": int(accepted_at) if accepted_at else None,
        "license": "MIT",
    }


def accept_legal_consent(version: str | None = None) -> dict:
    """记录用户已阅读并同意合意协议，持久化落盘，确保仅首次弹出一次。"""
    ver = str(version or "").strip() or LEGAL_CONSENT_VERSION
    if ver != LEGAL_CONSENT_VERSION:
        ver = LEGAL_CONSENT_VERSION
    payload = {
        "accepted_version": ver,
        "accepted_at": int(time.time()),
        "license": "MIT",
    }
    fp = _legal_consent_file()
    fp.parent.mkdir(parents=True, exist_ok=True)
    tmp = fp.with_name(f"{fp.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, fp)
    return get_legal_consent()


def get_privacy_status() -> dict:
    """聚合真实配置生成透明的数据隐私与流向态势（绝不含任何凭据原文）。

    模式划分：
    - cloud_sync（amber）：已开启云端备份同步、附件同步、引擎遥测或训练同意中的任意一项；
    - local_with_cloud_data（blue）：全部遥测与云同步关闭，但启用了官方云端计费数据源；
    - pure_local（emerald）：研究数据、判断库、密钥全留本机且未开启云同步或遥测。
    """
    from urllib.parse import urlsplit

    privacy = get_privacy()
    ds = get_datasource()
    llm = get_llm_config()

    sync_on = bool(privacy.get("sync_enabled") or privacy.get("attachment_sync_enabled"))
    telemetry_on = bool(privacy.get("telemetry_enabled") or privacy.get("training_consent"))
    enabled_sources = [s.get("id") for s in (ds.get("sources") or []) if isinstance(s, dict) and s.get("enabled")]
    cloud_ds_on = any(sid in METERED_SOURCE_IDS for sid in enabled_sources)

    base_url = str(llm.get("base_url") or "").strip()
    llm_host = ""
    try:
        llm_host = (urlsplit(base_url).hostname or "").lower()
    except ValueError:
        llm_host = ""
    local_llm = llm_host in ("127.0.0.1", "localhost", "::1")

    if sync_on:
        mode = "cloud_sync"
        label = "已开启云端同步"
        tone = "amber"
        summary = "除本机保存外，你已主动开启云同步，会话与成果摘要会加密备份至云端。"
    elif telemetry_on:
        mode = "cloud_sync"
        label = "本地保存 · 含遥测"
        tone = "amber"
        summary = "研究数据保存在本机，但你开启了引擎遥测或改进样本开关。"
    elif cloud_ds_on:
        mode = "local_with_cloud_data"
        label = "本地保存 · 云端取数"
        tone = "blue"
        summary = "你的会话、研报与密钥仅存在本机；赛事查询按需请求官方云端数据接口。"
    else:
        mode = "pure_local"
        label = "纯本地运行"
        tone = "emerald"
        summary = (
            "所有数据与模型推理均完全离线运行在你的电脑内，无任何外网上传。"
            if local_llm
            else "所有研究会话、判断库、备份与密钥仅保存在你自己的电脑内；仅推演时直连你自配的模型网关，不上传球小策服务器。"
        )

    items = [
        {
            "key": "research_data",
            "title": "会话、研报、判断库与账本",
            "destination": "本机保存 + 云端加密同步" if sync_on else "仅保存在本机 data/",
            "is_cloud": sync_on,
        },
        {
            "key": "credentials",
            "title": "大模型与账号访问密钥",
            "destination": "仅本机凭据文件（永不上传、永不入备份）",
            "is_cloud": False,
        },
        {
            "key": "datasource",
            "title": "赛事数据源",
            "destination": "官方云端接口按需取数" if cloud_ds_on else f"本机数据（{ds.get('primary') or '演示/本地导入'}）",
            "is_cloud": cloud_ds_on,
        },
        {
            "key": "llm_gateway",
            "title": "大模型推理请求",
            "destination": (
                "未配置模型" if not base_url
                else ("本机离线模型（127.0.0.1）" if local_llm else f"直连你自配的网关（{llm_host}）")
            ),
            "is_cloud": bool(base_url and not local_llm),
        },
        {
            "key": "telemetry",
            "title": "引擎遥测与样本同意",
            "destination": "已开启（可在「系统设置 → 备份与隐私」关闭）" if telemetry_on else "已关闭（默认零遥测）",
            "is_cloud": telemetry_on,
        },
    ]

    remote_auto_sync = True
    try:
        from . import remote_config_service as _rc_svc

        remote_auto_sync = _rc_svc.is_auto_sync_enabled()
    except Exception:  # noqa: BLE001
        pass

    return {
        "mode": mode,
        "label": label,
        "tone": tone,
        "summary": summary,
        "sync_enabled": sync_on,
        "cloud_datasource_enabled": cloud_ds_on,
        "telemetry_enabled": telemetry_on,
        "local_llm": local_llm,
        "llm_host": llm_host,
        "remote_auto_sync": remote_auto_sync,
        "remote_sync": {
            "key": "remote_kb_sync",
            "title": "公告与排障知识库热更新",
            "destination": (
                "仅只读拉取 Ed25519 验签公开文档，不上传本机数据"
                if remote_auto_sync
                else "已关闭自动拉取（纯离线，不主动连官网配置接口）"
            ),
            "is_cloud": False,
        },
        "items": items,
    }
