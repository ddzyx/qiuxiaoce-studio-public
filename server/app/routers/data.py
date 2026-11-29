"""数据视图 API：经 MCP 足球数据门面取数（前端不直连 MCP）。

端点覆盖：赛程/单场详情/球队检索+详情+近期/联赛检索/交锋/数据源状态/跨源实体关联。

本模块同时是「MCP 工具结果解包」的唯一实现处（review / today 复用）：
- 解包：把门面返回的统一外壳拆成（业务数据, 说明, 来源, 覆盖度）——来源与覆盖度
  写进外壳的 ai_note 首行（`【数据来源】source=…｜覆盖度=…`），不改 data 结构，
  前端需要徽标时读 GET /api/data/sources；
- 错误分类：数据服务不可达（DATA_SERVICE_UNAVAILABLE 503）与查询执行失败
  （DATA_QUERY_FAILED 400）严格分开，避免调用方在服务没起时反复调参数。

实体 ID：一律带数据源前缀的字符串（demo:42 / local:88 / qxc:12345）。
跨源同一实体的映射由用户手工确认，见 wb_entity_links（本模块末尾的 entity-links 端点）。
"""
from __future__ import annotations

from typing import Any, NamedTuple, Optional

from fastapi import APIRouter, Query
from pydantic import BaseModel

from ..contract import QxcError, QxcRoute, ok
from ..services import entity_link_service, football_cache_service, mcp_client

router = APIRouter(prefix="/api/data", tags=["data"], route_class=QxcRoute)

# 工具 error.type 可直接沿用的注册表错误码：它们的 msg/ai_note/fix 只用 {detail}/{tool}
# 占位，能被工具上下文正确填充。其余类型（含未知类型）统一归为 DATA_QUERY_FAILED，
# 避免把工具自造的类型直接当机器码抛给调用方。
_PASSTHROUGH_ERRORS = {
    "DATA_QUERY_FAILED", "DATA_SERVICE_UNAVAILABLE", "BAD_REQUEST",
    # football-data 门面与数据源插件（qxc.datasource.v1）的稳定错误类型，已在 codes/data.py 登记
    "ENTITY_NOT_FOUND", "INVALID_DATE", "INVALID_ARGUMENT", "CAPABILITY_UNSUPPORTED",
    "DATASOURCE_NOT_ENABLED", "DATASOURCE_SOURCE_UNKNOWN", "DATASOURCE_PLUGIN_FAULTED",
    "DATASOURCE_UNAVAILABLE", "DATASOURCE_DATA_BROKEN",
    # 计费源（球小策云端）的错误
    "CLOUD_ONLY", "CLOUD_KEY_MISSING", "CLOUD_KEY_INVALID", "CLOUD_QUOTA_EXCEEDED",
    "CLOUD_RATE_LIMITED", "CLOUD_UNREACHABLE", "CLOUD_REJECTED", "MATCH_PACK_MISSING",
    # 判断库 / 账本
    "FIXTURE_ALREADY_FINISHED", "FIXTURE_KICKED_OFF", "JUDGMENT_NOT_FOUND", "JUDGMENT_NOT_ACTIVE",
    "JUDGMENT_ALREADY_SETTLED", "NO_CHANGES", "LEDGER_DB_MISSING", "LEDGER_UNAVAILABLE",
}


class ToolEnvelope(NamedTuple):
    """MCP 门面返回的统一外壳拆包结果。

    Attributes:
        data: 业务数据（失败时为 None）。
        note: 工具自带的三段式 ai_note。
        source: 数据来源标签（demo / local / qxc_cloud / ledger / judgments），未知时为空串。
        coverage: {"status", "reason"}；旧结构或缺失时为 None。
    """

    data: Any
    note: Optional[str]
    source: str
    coverage: Optional[dict]


def _detail_text(err: Any) -> str:
    """把工具返回的 error 压成一句中文 detail（截断 200 字，不含凭据）。"""
    if isinstance(err, str):
        return err.strip()[:200] or "数据服务返回了错误结果"
    if isinstance(err, dict):
        msg = str(err.get("message") or err.get("detail") or err.get("type") or "").strip()
        fix = str(err.get("fix") or "").strip()
        text = f"{msg}；处置：{fix}" if fix and fix not in msg else msg
        return (text or "数据服务返回了错误结果")[:200]
    return str(err)[:200]


def _error_from_tool(tool: str, err: Any, note: str | None = None) -> QxcError:
    """把 MCP 工具返回的 error 对象转成注册表中的业务错误。

    Args:
        tool: 工具名（进 context，便于排查是哪个查询失败）。
        err: 工具给出的 error（dict 含 type/fix/message，或直接是字符串）。
        note: 工具同时给出的 ai_note，用作本次错误说明的覆盖文案。

    Returns:
        带上下文（tool/detail）的 QxcError；类型不在白名单时降级为 DATA_QUERY_FAILED。
    """
    etype = str(err.get("type") or "").strip() if isinstance(err, dict) else ""
    code = etype if etype in _PASSTHROUGH_ERRORS else "DATA_QUERY_FAILED"
    context: dict[str, Any] = {"tool": tool, "detail": _detail_text(err)}
    if note:
        context["ai_note"] = note
    return QxcError(code, **context)


def mcp_error(tool: str, message: str) -> QxcError:
    """把 mcp_client 抛出的 RuntimeError 分成「服务不可用」与「查询失败」两类。

    判据是 mcp_client 里两条稳定前缀：连不上/超时抛「数据服务暂不可用：…」，
    工具侧执行出错（isError）抛「数据查询失败：…」。

    Args:
        tool: 工具名。
        message: RuntimeError 文本。

    Returns:
        DATA_SERVICE_UNAVAILABLE（503，可重试）或 DATA_QUERY_FAILED（400）。
    """
    detail = (message or "").strip()[:200]
    if "数据服务暂不可用" in (message or ""):
        return QxcError("DATA_SERVICE_UNAVAILABLE", detail=detail)
    return QxcError("DATA_QUERY_FAILED", tool=tool, detail=detail)


def unwrap_tool_result(tool: str, raw: Any) -> ToolEnvelope:
    """解开 MCP 工具返回值，返回（业务数据, 工具 ai_note, 来源, 覆盖度）。

    判据：dict 且含 "ai_note" 键即为门面信封（旧结构没有这个键）：
    - 成功：{"data", "source", "coverage", "ai_note"} → 四项原样拆出；
    - 失败：{"data": null, "error": {...}, "ai_note"} → 转成业务错误码抛出；
    - 旧结构（list/dict/标量）：data 原样返回，其余为空。

    Args:
        tool: 工具名（错误上下文用）。
        raw: mcp_client.call_tool 的返回。

    Returns:
        ToolEnvelope(data, note, source, coverage)

    Raises:
        QxcError: 新结构里带 error 时。
    """
    if isinstance(raw, dict) and "ai_note" in raw:
        note = str(raw.get("ai_note") or "").strip() or None
        if raw.get("error"):
            raise _error_from_tool(tool, raw["error"], note)
        source = str(raw.get("source") or "").strip()
        coverage = raw.get("coverage") if isinstance(raw.get("coverage"), dict) else None
        return ToolEnvelope(raw.get("data"), note, source, coverage)
    return ToolEnvelope(raw, None, "", None)


async def _call(tool: str, args: dict) -> ToolEnvelope:
    """调用 MCP 工具并解开结果。

    Args:
        tool: 工具名（如 list_fixtures）。
        args: 工具参数；值为 None 的参数被剔除（数据源的默认值语义）。

    Raises:
        QxcError: 数据服务不可用或查询失败。
    """
    try:
        with mcp_client.call_context(caller="data_view"):
            raw = await mcp_client.call_tool(tool, {k: v for k, v in args.items() if v is not None})
    except RuntimeError as e:
        raise mcp_error(tool, str(e)) from e
    return unwrap_tool_result(tool, raw)


def source_banner(envelope: ToolEnvelope) -> str:
    """把来源与覆盖度写成一行可读说明（拼在 ai_note 首行）。

    为什么放 ai_note 而不是塞进 data：data 是业务结构（列表/对象各有形状），
    往里加字段会让前端与 Agent 都要按端点分支判断；ai_note 是「给 AI 的说明」，
    前端需要徽标时另有 GET /api/data/sources（机器可读）。
    """
    if not envelope.source:
        return ""
    coverage = envelope.coverage or {}
    status = str(coverage.get("status") or "")
    reason = str(coverage.get("reason") or "")
    tail = f"｜覆盖度={status}" if status else ""
    if status and status != "full" and reason:
        tail += f"（{reason}）"
    return f"【数据来源】source={envelope.source}{tail}"


def _reply(envelope: ToolEnvelope) -> Any:
    """把拆包结果转成端点返回值（来源说明拼进 ai_note 首行，无来源时按默认说明）。"""
    banner = source_banner(envelope)
    parts = [part for part in (banner, envelope.note) if part]
    note = "\n".join(parts) if parts else None
    return ok(envelope.data, ai_note=note) if note else envelope.data


@router.get("/sources")
def list_sources():
    """当前启用的数据源与路由策略（设置页同源口径；给前端显示来源徽标用）。

    data.sources 按路由顺序排列（第一个是主源），每项含 id/source（来源标签）/prefix（实体 ID 前缀）/
    state（ok|faulted|stopped|unavailable）/reason/metered/tools；data.strategy 是回退策略。
    这个接口读的是门面写入的 datasource-health.json 与 data/config/datasource.json，
    不需要数据服务在线——因此"数据服务未起"时它仍能回答"配置了什么"。
    """
    return settings_source_view()


def settings_source_view() -> dict:
    """组装数据源状态视图（供 /sources 与设置页复用，不调用 MCP）。"""
    from ..services import settings_service

    cfg = settings_service.get_datasource()
    return {
        "strategy": cfg["strategy"],
        "primary": cfg["primary"],
        "enabled": cfg["enabled"],
        "sources": [
            {
                "id": pid,
                "name": opt.get("name") or pid,
                "source": opt.get("source_label") or "",
                "prefix": opt.get("prefix") or "",
                "state": "ok" if opt.get("ready") else ("unavailable" if not opt.get("available") else "degraded"),
                "reason": opt.get("reason") or "",
                "metered": bool(opt.get("metered")),
                "restarts": int(opt.get("restarts") or 0),
                "tools": opt.get("tools") or [],
            }
            for pid, opt in ((cid, (cfg["options"] or {}).get(cid) or {}) for cid in cfg["enabled"])
        ],
    }


# ---------------------------------------------------------------------------
# 赛程 / 球队 / 联赛 / 交锋（ID 一律带数据源前缀的字符串）
# ---------------------------------------------------------------------------

@router.get("/fixtures")
async def list_fixtures(
    date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$", description="北京时间日期"),
    league_id: Optional[str] = Query(None, description="带前缀的联赛 ID，如 demo:39"),
    team_id: Optional[str] = Query(None, description="带前缀的球队 ID，如 demo:42"),
    limit: int = Query(50, le=200),
    force_refresh: bool = Query(False, description="是否跳过本地标准库缓存强制重拉云端"),
):
    """按日期查赛程，可按联赛/球队过滤（ID 带数据源前缀）。"""
    args: dict[str, Any] = {"date": date, "league_id": league_id, "team_id": team_id, "limit": limit}
    if force_refresh:
        args["force_refresh"] = True
    return _reply(await _call("list_fixtures", args))


@router.get("/fixtures/{fixture_id}")
async def get_fixture(
    fixture_id: str,
    force_refresh: bool = Query(False, description="是否跳过本地标准库缓存强制重拉云端"),
):
    """单场详情（状态/比分/半场/场馆/竞彩编号）；fixture_id 形如 demo:1544371。"""
    args: dict[str, Any] = {"fixture_id": fixture_id}
    if force_refresh:
        args["force_refresh"] = True
    return _reply(await _call("get_fixture", args))


@router.get("/teams/search")
async def search_teams(keyword: str = Query(..., min_length=1), limit: int = Query(10, le=30)):
    """按中英文关键词检索球队；返回的 team_id 带数据源前缀。"""
    return _reply(await _call("search_teams", {"keyword": keyword, "limit": limit}))


@router.get("/teams/{team_id}")
async def get_team(team_id: str):
    """球队详情（中文名/国家/主场/xG/xGA）；team_id 形如 demo:42。"""
    return _reply(await _call("get_team", {"team_id": team_id}))


@router.get("/teams/{team_id}/recent")
async def team_recent(team_id: str, limit: int = Query(10, le=30)):
    """球队近期已完赛比赛（倒序）。"""
    return _reply(await _call("get_team_recent_fixtures", {"team_id": team_id, "limit": limit}))


@router.get("/leagues/search")
async def search_leagues(keyword: str = Query(..., min_length=1), limit: int = Query(10, le=30)):
    """按中英文关键词检索联赛/杯赛；返回的 league_id 带数据源前缀。"""
    return _reply(await _call("search_leagues", {"keyword": keyword, "limit": limit}))


@router.get("/h2h")
async def h2h(team_id_a: str, team_id_b: str):
    """两队历史交锋汇总（两个 ID 必须属于同一个数据源）。"""
    return _reply(await _call("get_h2h", {"team_id_a": team_id_a, "team_id_b": team_id_b}))


# ---------------------------------------------------------------------------
# 跨源实体关联（wb_entity_links）：同一个实体在两个数据源里各有一个 ID，
# 首期只支持用户手工确认映射（界面入口在数据视图后续版本提供）。
# ---------------------------------------------------------------------------

class EntityLinkBody(BaseModel):
    """手工关联两个数据源里的同一实体。"""

    entity_type: str = "team"
    entity_a_id: str
    entity_b_id: str
    note: Optional[str] = None


@router.get("/entity-links")
def list_entity_links(entity_type: Optional[str] = None,
                      entity_id: Optional[str] = None,
                      limit: int = Query(200, le=500)):
    """列出跨源实体关联（可按实体类型或任一侧 ID 过滤）。

    data 是关联数组（id/entity_type/entity_a_id/entity_b_id/note/created_at），空数组表示还没建过映射。
    """
    return entity_link_service.list_links(entity_type=entity_type, entity_id=entity_id, limit=limit)


@router.post("/entity-links", status_code=201)
def create_entity_link(body: EntityLinkBody):
    """新建一条跨源实体关联（两侧 ID 都必须带 `<源前缀>:`，且不相同）。"""
    link = entity_link_service.create_link(body.entity_type, body.entity_a_id,
                                          body.entity_b_id, body.note)
    return ok(link, msg=f"已关联 {link['entity_a_id']} ↔ {link['entity_b_id']}")


@router.delete("/entity-links/{link_id}")
def delete_entity_link(link_id: int):
    """删除一条跨源实体关联（手工映射可直接撤销）。"""
    entity_link_service.delete_link(link_id)
    return ok({"id": link_id, "deleted": True}, msg=f"已删除关联 {link_id}")


# ---------------------------------------------------------------------------
# 本地标准足球库（data/football.db）缓存策略与云端订阅式定时预拉取
# ---------------------------------------------------------------------------

class CachePolicyBody(BaseModel):
    """缓存更新频率配置体。"""

    ttl_minutes: dict[str, int]


class CacheClearBody(BaseModel):
    """清理云端缓存请求体。"""

    data_type: Optional[str] = None
    expired_only: bool = False


class PrefetchConfigBody(BaseModel):
    """云端订阅定时预拉取配置体。"""

    enabled: Optional[bool] = None
    daily_time: Optional[str] = None
    jitter_minutes: Optional[int] = None
    include_lottery: Optional[bool] = None
    league_ids: Optional[list[str]] = None
    league_labels: Optional[dict[str, str]] = None
    fetch_standings: Optional[bool] = None
    fetch_injuries: Optional[bool] = None
    fetch_match_packs: Optional[bool] = None
    prematch_refresh_enabled: Optional[bool] = None
    prematch_lead_hours: Optional[int] = None
    daily_credit_limit: Optional[int] = None
    max_fixtures_per_run: Optional[int] = None


@router.get("/cache/overview")
def get_cache_overview():
    """读取统一标准足球库体积、各表条数、缓存命中统计与各类数据更新频率（TTL）。"""
    return football_cache_service.get_cache_overview()


@router.put("/cache/policy")
def update_cache_policy(body: CachePolicyBody):
    """修改各数据类型本地缓存有效时长（分钟；0 表示永久有效，仅手动刷新）。"""
    try:
        data = football_cache_service.update_cache_policy(body.ttl_minutes)
    except ValueError as exc:
        raise QxcError("CACHE_POLICY_INVALID", detail=str(exc)) from exc
    return ok(data, msg="已保存缓存更新频率，并同步更新现有缓存有效期")


@router.post("/cache/clear")
def clear_cache(body: CacheClearBody):
    """按类型或仅过期条数清理云端缓存（绝不删除本地导入数据）。"""
    try:
        res = football_cache_service.clear_cache(
            data_type=body.data_type,
            expired_only=bool(body.expired_only),
        )
    except ValueError as exc:
        raise QxcError("CACHE_POLICY_INVALID", detail=str(exc)) from exc
    return ok(
        res,
        msg=f"已清理 {res['removed_cache_entries']} 条缓存索引与 {res['removed_data_rows']} 条云端标准表记录",
    )


@router.get("/prefetch/config")
def get_prefetch_config():
    """获取云端数据订阅式定时预拉取配置、每日点数估算账单与今日已耗额度。"""
    return football_cache_service.get_prefetch_config()


@router.put("/prefetch/config")
def update_prefetch_config(body: PrefetchConfigBody):
    """保存云端订阅定时预拉取范围、时间、赛前补拉与每日点数上限，并返回最新点数估算。"""
    patch = body.model_dump(exclude_none=True)
    try:
        res = football_cache_service.update_prefetch_config(patch)
    except ValueError as exc:
        raise QxcError("PREFETCH_CONFIG_INVALID", detail=str(exc)) from exc
    return ok(res, msg="已保存云端数据订阅预拉取策略")


@router.post("/prefetch/run")
async def run_prefetch_now():
    """立即按订阅范围手动执行一次云端预拉取（受每日点数上限保护）。"""
    from ..services import scheduler_service

    res = await scheduler_service.run_job("cloud_prefetch", trigger_source="manual")
    return ok(res, msg=res.get("summary") or "已执行一次云端预拉取")
