"""设置 API：隐私四开关、数据源、用量账本（代理 MCP）、工作台设置、壁纸、记忆、LLM 接入。

所属：球小策 Studio 后端（app/routers）。
职责：把设置域服务（settings_service / mcp_client）暴露为统一外壳的 JSON 接口；
服务层异常在这里映射成契约注册表里的具体错误码，不再走框架异常。
所有端点直接返回业务数据，外壳由 QxcRoute 套上。
"""
import json
import re
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..contract import QxcError, QxcRoute, ok
from ..services import credit_log_service, llm_presets, mcp_client, settings_service
from ..services.settings_service import (
    SETTLE_INTERVAL_MAX,
    WALLPAPER_EXTS,
    WALLPAPER_MAX,
    SettingsError,
)

router = APIRouter(prefix="/api/settings", tags=["settings"], route_class=QxcRoute)


def _clip(text: object, limit: int = 200) -> str:
    """把外部/服务层原始报错压成一行并截断（不把长堆栈塞进 error.context）。"""
    one_line = " ".join(str(text).split())
    return one_line[:limit]


def _tail(text: str, marker: str) -> str:
    """取服务层文案中 marker 之后的片段（用于把 reject 的键/值回填进 context）。"""
    return _clip(text.split(marker, 1)[-1].strip(" ：:"))


# ---------------------------------------------------------------------------
# 用量账本：MCP 工具调用与兼容解包
# ---------------------------------------------------------------------------

async def _call(name: str, args: dict) -> dict:
    """调用账本类 MCP 工具并解包返回值。

    失败分两类（数据服务可达性与查询本身是不同问题，处置方式也不同）：
    - 会话/连接层失败（服务未起、超时）→ SETTINGS_LEDGER_UNAVAILABLE(503，可重试)；
    - 服务可达但工具报错 → SETTINGS_LEDGER_QUERY_FAILED(502，按 detail 处置)。
    mcp_client 把两者都抛成 RuntimeError，这里按它的文案前缀区分。

    Returns:
        {"data": 业务数据, "ai_note": 数据服务给的解释或 None, "source": 数据来源或 None}
    """
    try:
        result = await mcp_client.call_tool(name, {k: v for k, v in args.items() if v is not None})
    except RuntimeError as e:
        text = str(e)
        if text.startswith("数据查询失败"):
            raise QxcError("SETTINGS_LEDGER_QUERY_FAILED", detail=_clip(text)) from e
        raise QxcError("SETTINGS_LEDGER_UNAVAILABLE", detail=_clip(text)) from e
    return _unwrap_ledger(result)


def _unwrap_ledger(result) -> dict:
    """兼容解包账本工具返回值。

    数据服务可能返回两种形态：
    1. 新结构 {"data": ..., "source": ..., "coverage": ..., "ai_note": "..."}；
       失败时是 {"data": null, "error": "...", "ai_note": "..."}；
    2. 旧结构：直接是 list/dict（历史错误形态为 [{"error": "..."}]）。
    含 ai_note 键时取 data 并把 ai_note 交给外壳；data 为空且有 error 时转成错误码；
    不含 ai_note 键时原样返回，避免把「恰好带 ai_note 字段的业务数据」误当外壳。
    """
    if isinstance(result, dict) and "ai_note" in result:
        data = result.get("data")
        note = result.get("ai_note") or None
        error = result.get("error")
        if data is None and error:
            # 工具给了稳定错误类型（如 LEDGER_DB_MISSING）时原样对外，保留其专用处置
            from .data import _PASSTHROUGH_ERRORS, _error_from_tool

            if isinstance(error, dict) and error.get("type") in _PASSTHROUGH_ERRORS:
                raise _error_from_tool("ledger", error, note)
            raise QxcError("SETTINGS_LEDGER_QUERY_FAILED", detail=_clip(error))
        coverage = result.get("coverage")
        if coverage:
            note = f"{note or '账本查询已返回。'}（覆盖范围：{_clip(json.dumps(coverage, ensure_ascii=False), 120)}）"
        return {"data": data, "ai_note": note, "source": result.get("source")}
    if (isinstance(result, list) and len(result) == 1 and isinstance(result[0], dict)
            and set(result[0]) == {"error"}):
        # 旧结构里「账本库不存在」就是这样返回的：那是查询失败而不是空数据
        raise QxcError("SETTINGS_LEDGER_QUERY_FAILED", detail=_clip(result[0]["error"]))
    return {"data": result, "ai_note": None, "source": None}


def _ledger_result(result: dict, label: str):
    """账本结果转外壳：数据服务自带说明时透传该说明，否则用路由登记的三段式说明。

    Args:
        result: _call() 的返回值（data / ai_note / source）。
        label: 本次查询的一句话结论（写进 msg）。
    """
    data, note, source = result["data"], result["ai_note"], result["source"]
    if note:
        return ok(data, ai_note=f"{note}（数据来源：{source}）" if source else note)
    if source:
        return ok(data, msg=f"{label}（数据来源：{source}）")
    return ok(data, msg=label)


# ---------------------------------------------------------------------------
# 隐私四开关（D10：默认全关，引擎遥测同源文件）
# ---------------------------------------------------------------------------

class PrivacyBody(BaseModel):
    """隐私开关更新（只接受白名单键）。

    extra="allow"：多余键显式报错（SETTINGS_PRIVACY_KEY_UNKNOWN），而不是被 pydantic
    静默丢弃——静默丢弃会让调用方以为「已改」，实际什么都没改。
    """

    model_config = {"extra": "allow"}

    telemetry_enabled: Optional[bool] = None
    sync_enabled: Optional[bool] = None
    training_consent: Optional[bool] = None
    attachment_sync_enabled: Optional[bool] = None


@router.get("/privacy")
def get_privacy():
    """读隐私设置（四开关 + updated_at；文件缺失按全关默认）。"""
    return settings_service.get_privacy()


@router.put("/privacy")
def put_privacy(body: PrivacyBody, request: Request):
    """更新隐私开关（仅提交的键生效）。

    遥测开关变化时销毁空闲引擎实例，使「下次运行生效」不必等引擎重启；
    在途会话不被回收，结束后自然重建。
    """
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if not updates:
        raise QxcError("SETTINGS_NO_UPDATE")
    before = settings_service.get_privacy()
    try:
        result = settings_service.set_privacy(updates)
    except SettingsError as e:
        raise _settings_error(e) from e
    if result.get("sync_enabled") and not before.get("sync_enabled"):
        # 开启云同步后清理历史残留的「云同步开关未打开」跳过提示
        from ..services import sync_scheduler

        last_skip = (settings_service.get_workbench_settings().get(sync_scheduler.KEY_LAST_AUTO_SKIP) or "").strip()
        if not last_skip or "云同步开关未打开" in last_skip:
            settings_service.set_internal_settings({sync_scheduler.KEY_LAST_AUTO_SKIP: ""})
    engine_reset = False
    if before.get("telemetry_enabled") != result.get("telemetry_enabled"):
        engine = getattr(request.app.state, "engine", None)
        if engine is not None:
            engine.reset_instances()
            engine_reset = True
    changed = [k for k in updates if before.get(k) != result.get(k)]
    msg = f"已更新：{'、'.join(changed)}" if changed else "提交的开关与当前值一致，未发生变化"
    note = None
    if engine_reset:
        note = ("遥测开关已改变，空闲引擎实例已销毁，下次运行即按新开关生效；"
                "在途会话不回收，结束后自然重建。data 是更新后的完整四开关。")
    return ok(result, msg=msg, ai_note=note)


# ---------------------------------------------------------------------------
# 数据源（数据源插件）：启用列表 + 顺序（第一个是主源）+ 回退策略
# ---------------------------------------------------------------------------

class DatasourceSource(BaseModel):
    """一个数据源条目：id 是插件 id（builtin-demo / builtin-qxc-cloud / official-local-import …）。"""

    id: str
    enabled: bool = True


class DatasourceBody(BaseModel):
    """数据源设置：启用的源与顺序（第一个启用的是主源）+ 回退策略 + 单轮计费调用上限。"""

    sources: Optional[list[DatasourceSource]] = None
    strategy: Optional[str] = None
    metered_call_limit: Optional[Any] = None


@router.get("/datasource")
def get_datasource():
    """读数据源配置：启用列表与顺序、每个源的就绪状态、回退策略（云端含密钥掩码与点数余量）。"""
    return settings_service.get_datasource()


@router.put("/datasource")
def put_datasource(body: DatasourceBody):
    """保存数据源设置（写 data/config/datasource.json；门面每次调用即时解析，改后即生效）。

    启用计费源（球小策云端）前先确认本机已有账号数据密钥：没有密钥就存成启用，等于让后续
    每次取数都失败。这里明确拒绝并说明「登录后领取密钥」，而不是替用户回退到演示数据
    （回退会让用户以为在看当前赛季数据，实际是历史演示数据）。
    """
    sources = None
    if body.sources is not None:
        sources = [{"id": item.id.strip(), "enabled": bool(item.enabled)} for item in body.sources]
        enabling_metered = [item["id"] for item in sources
                            if item["enabled"] and item["id"] in settings_service.METERED_SOURCE_IDS]
        if enabling_metered and not settings_service.get_datasource()["qxc_cloud_ready"]:
            raise QxcError("SETTINGS_DATASOURCE_CLOUD_NOT_READY")
    try:
        result = settings_service.set_datasource(
            sources, body.strategy, metered_call_limit=body.metered_call_limit
        )
    except SettingsError as e:
        raise _settings_error(e) from e
    notes = []
    if result.get("env_forced"):
        notes.append(f"环境变量 QXC_DATASOURCE={result['env_forced']} 优先于本文件，"
                     "所以当前实际生效的是环境变量指定的数据源；要按界面选择生效，先去掉该环境变量。")
    if result.get("metered_call_limit_env_forced") is not None:
        notes.append(
            f"环境变量 QXC_METERED_CALL_LIMIT={result['metered_call_limit_env_forced']} "
            "优先于界面设置的单轮调用上限；要按界面设置生效，先去掉该环境变量。"
        )
    note = " ".join(notes) if notes else None
    primary = result.get("primary") or "(无)"
    limit_eff = result.get("metered_call_limit_effective", 20)
    msg = f"数据源已保存：主源 {primary}，策略 {result.get('strategy')}，单轮调用上限 {limit_eff} 次，改动即时生效"
    return ok(result, msg=msg, ai_note=note)


# ---------------------------------------------------------------------------
# 用量账本（代理 MCP 账本工具，工作台+harness 共用一本账）
# ---------------------------------------------------------------------------

@router.get("/ledger/summary")
async def ledger_summary(days: int = Query(30, ge=1, le=365)):
    """按模型分组用量汇总。"""
    return _ledger_result(await _call("get_usage_summary", {"days": days}), "已返回按模型分组的用量汇总")


@router.get("/ledger/records")
async def ledger_records(days: int = Query(7, ge=1, le=365), limit: int = Query(50, le=200)):
    """逐次调用流水。"""
    return _ledger_result(await _call("list_usage_records", {"days": days, "limit": limit}),
                          "已返回逐次调用流水")


@router.get("/ledger/by-session")
async def ledger_by_session(days: int = Query(30, ge=1, le=365), limit: int = Query(20, le=100)):
    """按会话聚合用量。"""
    return _ledger_result(await _call("get_usage_by_session", {"days": days, "limit": limit}),
                          "已返回按会话聚合的用量")


# ---------------------------------------------------------------------------
# 球小策 API 点数消耗日志（workbench.db wb_credit_logs）
# ---------------------------------------------------------------------------

@router.get("/credits/summary")
def credits_summary(
    days: int = Query(7, ge=1, le=365),
    today_only: bool = Query(False),
):
    """球小策开放平台 API 点数消耗汇总（今日统计、周期汇总、按会话/来源与接口排行）。"""
    data = credit_log_service.get_summary(days=days, today_only=today_only)
    today_box = data.get("today") or {}
    return ok(
        data,
        msg=(
            f"今日消耗 {today_box.get('credits_charged', 0)} 点，"
            f"缓存省 {today_box.get('credits_saved', 0)} 点（共 {today_box.get('total_calls', 0)} 次调用）"
        ),
    )


@router.get("/credits/logs")
def credits_logs(
    days: int = Query(7, ge=1, le=365),
    today_only: bool = Query(False),
    session_id: Optional[int] = Query(None, ge=1),
    caller: Optional[str] = Query(None, max_length=32),
    paid_only: bool = Query(False),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """分页查询球小策开放平台 API 点数消耗逐次流水。"""
    data = credit_log_service.list_logs(
        days=days,
        today_only=today_only,
        session_id=session_id,
        caller=caller,
        paid_only=paid_only,
        limit=limit,
        offset=offset,
    )
    return ok(data, msg=f"共 {data['total']} 条 API 点数日志，当前返回 {len(data['list'])} 条")


# ---------------------------------------------------------------------------
# 工作台设置与壁纸
# ---------------------------------------------------------------------------

class WorkbenchBody(BaseModel):
    """工作台键值设置更新（仅白名单键：默认模型 / 自动结算间隔）。"""

    settings: dict


@router.get("/workbench")
def get_workbench():
    """读工作台设置。"""
    return settings_service.get_workbench_settings()


@router.put("/workbench")
def put_workbench(body: WorkbenchBody, request: Request):
    """写工作台设置（仅白名单键，wallpaper_path 等内部键不可写）。"""
    try:
        updated = settings_service.set_workbench_settings(body.settings)
    except SettingsError as e:
        raise _settings_error(e) from e
    if isinstance(body.settings, dict) and "default_model" in body.settings:
        for attr in ("engine", "ops_engine", "dev_engine"):
            eng = getattr(request.app.state, attr, None)
            if eng is not None and hasattr(eng, "reset_instances"):
                eng.reset_instances()
    return updated


@router.post("/wallpaper")
async def upload_wallpaper(file: UploadFile):
    """上传壁纸（jpg/png/webp，≤8MB）。

    类型与大小在路由层先用服务层同一份常量校验，好把「允许哪些扩展名、上限多少 MB」
    原样写进错误说明；服务层自身的校验仍然保留（它是最后一道）。
    """
    filename = file.filename or "wallpaper"
    ext = Path(filename).suffix.lower()
    if ext not in WALLPAPER_EXTS:
        raise QxcError("SETTINGS_WALLPAPER_TYPE_UNSUPPORTED", ext=ext or "(无扩展名)",
                       allowed=_allowed_wallpaper_text())
    content = await file.read()
    if len(content) > WALLPAPER_MAX:
        raise QxcError("SETTINGS_WALLPAPER_TOO_LARGE",
                       size_mb=round(len(content) / 1024 / 1024, 2),
                       max_mb=WALLPAPER_MAX // 1024 // 1024)
    try:
        result = settings_service.save_wallpaper(filename, content)
    except SettingsError as e:
        raise _settings_error(e) from e
    return ok(result, msg=f"壁纸已保存（{ext.lstrip('.')}，{round(len(content) / 1024, 1)}KB）")


@router.get("/wallpaper/meta")
def get_wallpaper_meta():
    """查询当前是否已配置可用壁纸（始终 HTTP 200，避免前端探测触发 404）。"""
    path = settings_service.wallpaper_file()
    return {
        "exists": path is not None,
        "url": "/api/settings/wallpaper" if path is not None else None,
    }


@router.get("/wallpaper")
def get_wallpaper():
    """取当前壁纸图片（无则 NOT_FOUND；路径必须位于壁纸目录内）。

    本端点返回图片字节流（FileResponse），属「非 JSON 响应」，按契约原样放行、不套外壳。
    """
    path = settings_service.wallpaper_file()
    if path is None:
        raise QxcError(
            "NOT_FOUND", resource="壁纸",
            ai_note="当前工作台没有可用的壁纸：wb_settings 里没有 wallpaper_path，或该文件已被删除，"
                    "或记录的路径不在壁纸目录内（越界一律当作没有壁纸）。",
            fix="用 POST /api/settings/wallpaper 上传一张图片；前端在此错误下显示默认背景即可，不要弹错误提示。")
    return FileResponse(path)


@router.delete("/wallpaper")
def delete_wallpaper():
    """清除壁纸（无壁纸时同样返回当前设置，不报错）。"""
    result = settings_service.clear_wallpaper()
    return ok(result, msg="壁纸已清除（data 为清除后的工作台设置）")


# ---------------------------------------------------------------------------
# 记忆与 LLM 配置（2.4 记忆流查看/清除；LLM 接入可编辑，密钥只进本机凭据文件）
# ---------------------------------------------------------------------------

@router.get("/memory")
def get_memory():
    """记忆清单（索引 + 主题文件）。"""
    return settings_service.list_memory()


@router.delete("/memory/{filename}")
def delete_memory(filename: str):
    """清除指定记忆主题文件并同步索引。"""
    try:
        result = settings_service.delete_memory_file(filename)
    except SettingsError as e:
        raise _settings_error(e) from e
    return ok(result, msg=f"已清除记忆文件 {filename}（data 为剩余记忆清单）")


class LlmBody(BaseModel):
    """LLM 接入配置更新：api_key 留空表示不修改（前端不回显原文，避免误清空）。

    直连通路（报告直出）额外可编辑三项：
    - web_search_enabled：是否给请求附加联网参数（默认开）；
    - extra_body：附加参数，必须是 JSON 对象且不含协议基础键（见 SETTINGS_LLM_EXTRA_BODY_INVALID）；
    - max_tokens：单次生成输出上限（默认 16384）。
    extra_body 故意声明为 Any（而不是 dict）：类型不合规时由服务层给出稳定错误码
    SETTINGS_LLM_EXTRA_BODY_INVALID 并说明「为什么不能写这些键」，而不是被 pydantic 吃掉成 422。
    """

    base_url: Optional[str] = None
    api_key: Optional[str] = None
    web_search_enabled: Optional[bool] = None
    extra_body: Optional[Any] = None
    max_tokens: Optional[int] = None


@router.get("/llm")
def get_llm():
    """当前 LLM 接入配置（密钥只回脱敏值；含联网开关、附加参数与输出上限）。"""
    return settings_service.get_llm_config()


@router.get("/llm/presets")
def get_llm_presets():
    """内置大模型网关预设清单（供新手引导与网关快速切换使用，不含任何真实密钥）。"""
    return llm_presets.list_presets()


class DiscoverModelsBody(BaseModel):
    """实时探测大模型可用列表的请求参数（支持传入临时网关/密钥或探测本机同源已存密钥）。"""

    base_url: Optional[str] = None
    api_key: Optional[str] = None
    preset_id: Optional[str] = None
    force_refresh: bool = False


@router.post("/llm/discover-models")
def discover_llm_models(body: Optional[DiscoverModelsBody] = None):
    """实时拉取并过滤排序指定厂商网关的最新可用对话/推演模型清单（含 24h 本机缓存与优雅降级）。"""
    req = body or DiscoverModelsBody()
    base_url = (req.base_url or "").strip() or None
    if not base_url and not (req.preset_id or "").strip():
        base_url = (settings_service.get_llm_config().get("base_url") or "").strip() or None
    return llm_presets.discover_models(
        base_url,
        req.api_key,
        preset_id=req.preset_id,
        force_refresh=bool(req.force_refresh),
    )


@router.put("/llm")
def put_llm(body: LlmBody, request: Request):
    """保存网关地址、密钥与直连通路参数（密钥写本机凭据文件；其余写 llm.json，即时生效）。"""
    try:
        result = settings_service.save_llm_config(
            body.base_url, body.api_key,
            web_search_enabled=body.web_search_enabled,
            extra_body=body.extra_body,
            max_tokens=body.max_tokens,
        )
    except SettingsError as e:
        raise _settings_error(e) from e
    for attr in ("engine", "ops_engine", "dev_engine"):
        eng = getattr(request.app.state, attr, None)
        if eng is not None and hasattr(eng, "reset_instances"):
            eng.reset_instances()
    return ok(result, msg="模型接入配置已保存（新轮次即生效）",
              ai_note="密钥只写入本机凭据文件、不写入 JSON，也不会回传原文；data 里的 api_key_masked 是脱敏值。"
                      "web_search_enabled=true 时才会把 extra_body 深合并进请求体（不同网关的联网参数写法不同，"
                      "按你的网关文档填写），max_tokens 是单次生成输出上限；空闲引擎实例已同步重置。")


@router.post("/llm/test")
def test_llm(body: Optional[LlmBody] = None):
    """LLM 网关连通性自检（不传参则用当前生效配置）。

    服务层把失败写进返回值（{"ok": False, "error": ...}）而不是抛异常，这里按原因分类：
    地址格式错 / 没配密钥 / 网关拒绝密钥 / 网关不可达各有独立处置。
    """
    body = body or LlmBody()
    # 服务层的 test_llm_config 只认「入参 > 环境变量 > 内置默认」，不读界面保存的 llm.json；
    # 这里先取生效配置（get_llm_config 与引擎同源：文件优先、环境变量兜底）再传下去，
    # 否则用户在「系统设置 → 模型网关」保存后点自检，测的仍是环境变量里的旧地址。
    effective_base = (settings_service.get_llm_config().get("base_url") or "").strip()
    base_url = (body.base_url or effective_base).strip()
    result = settings_service.test_llm_config(base_url or None, body.api_key)
    if result.get("ok"):
        return ok(result, msg=f"网关连通正常，可用模型 {result.get('model_count', 0)} 个",
                  ai_note="model_count 是该网关 /models 端点返回的模型条数，data.models 只列前 20 个；"
                          "模型清单可用来填「默认模型」（PUT /api/settings/workbench 的 default_model）。")
    error = _clip(result.get("error") or "未知原因")
    status = result.get("status")
    base = base_url.split("?", 1)[0].rstrip("/")
    if not base:
        # 网关地址与密钥都没配：报「未配置」比报「地址格式非法」更接近事实
        raise QxcError("LLM_NOT_CONFIGURED", detail="缺少网关地址与访问密钥（QXC_LLM_BASE_URL / QXC_LLM_API_KEY）")
    if "网关地址" in error:
        raise QxcError("SETTINGS_LLM_BASE_URL_INVALID", detail=error)
    if "访问密钥" in error:
        raise QxcError("LLM_NOT_CONFIGURED", detail="缺少模型网关访问密钥（QXC_LLM_API_KEY）")
    if status in (401, 403):
        raise QxcError("SETTINGS_LLM_KEY_REJECTED", status=status, base_url=base)
    raise QxcError("SETTINGS_LLM_UNREACHABLE", base_url=base,
                   detail=_clip(f"{error}（HTTP {status}）" if status else error))


# ---------------------------------------------------------------------------
# 服务层异常 → 错误码
# ---------------------------------------------------------------------------

def _allowed_wallpaper_text() -> str:
    """壁纸允许扩展名的可读文案（如 jpg/jpeg/png/webp）。"""
    return "/".join(sorted(ext.lstrip(".") for ext in WALLPAPER_EXTS))


def _settings_error(e: SettingsError) -> QxcError:
    """把设置域 SettingsError 映射到具体错误码。

    服务层不提供错误类型枚举（只有一句中文说明），这里按文案判别；判别不到时退回
    BAD_REQUEST 并把原文放进 error.context.detail，绝不把未识别原因吞成 500。
    """
    text = str(e)
    if "未知隐私键" in text:
        return QxcError("SETTINGS_PRIVACY_KEY_UNKNOWN", keys=_tail(text, "未知隐私键"))
    if "未知数据源" in text:
        return QxcError("SETTINGS_DATASOURCE_UNKNOWN", provider=_tail(text, "未知数据源"))
    if "至少要启用一个数据源" in text or "至少要保留一个数据源条目" in text:
        return QxcError("SETTINGS_DATASOURCE_EMPTY")
    if "单轮云端调用上限" in text:
        return QxcError(
            "SETTINGS_DATASOURCE_METERED_LIMIT_INVALID",
            detail=_clip(text),
            min=settings_service.MIN_METERED_CALL_LIMIT,
            max=settings_service.MAX_METERED_CALL_LIMIT,
            default=settings_service.DEFAULT_METERED_CALL_LIMIT,
        )
    if "网关地址" in text:
        return QxcError("SETTINGS_LLM_BASE_URL_INVALID", detail=_clip(text))
    if "访问密钥格式" in text:
        return QxcError("SETTINGS_LLM_KEY_INVALID", detail=_clip(text))
    if "没有可更新的" in text:
        return QxcError("SETTINGS_NO_UPDATE")
    if "不支持的工作台设置键" in text:
        return QxcError("SETTINGS_WORKBENCH_KEY_UNKNOWN", keys=_tail(text, "不支持的工作台设置键"))
    if "模型标识格式" in text:
        return QxcError("SETTINGS_WORKBENCH_MODEL_INVALID", detail=_clip(text))
    if "结算间隔" in text:
        return QxcError("SETTINGS_WORKBENCH_SETTLE_INVALID", detail=_clip(text), max=SETTLE_INTERVAL_MAX)
    if "不支持的壁纸类型" in text:
        return QxcError("SETTINGS_WALLPAPER_TYPE_UNSUPPORTED", ext=_tail(text, "不支持的壁纸类型"),
                        allowed=_allowed_wallpaper_text())
    if "壁纸超过大小限制" in text:
        size = re.search(r"(\d+(?:\.\d+)?)\s*MB", text)
        return QxcError("SETTINGS_WALLPAPER_TOO_LARGE", size_mb=size.group(1) if size else "超过",
                        max_mb=WALLPAPER_MAX // 1024 // 1024)
    if "记忆文件不存在" in text:
        return QxcError("NOT_FOUND", resource="记忆文件",
                        ai_note="data/workspace/memory 下没有这个名字的主题文件：可能已被删除，"
                                "或写错了文件名（大小写与扩展名都要一致）。",
                        fix="先调用 GET /api/settings/memory 取 data.files[].name，用其中的名字重试。")
    if "不允许清除的记忆文件" in text:
        return QxcError("SETTINGS_MEMORY_FILE_FORBIDDEN", filename=_tail(text, "不允许清除的记忆文件"))
    if "附加参数" in text:
        return QxcError("SETTINGS_LLM_EXTRA_BODY_INVALID", detail=_clip(text))
    if "输出上限" in text:
        return QxcError("SETTINGS_LLM_MAX_TOKENS_INVALID", detail=_clip(text),
                        min=settings_service.MAX_TOKENS_MIN, max=settings_service.MAX_TOKENS_MAX)
    return QxcError("BAD_REQUEST", detail=_clip(text))
