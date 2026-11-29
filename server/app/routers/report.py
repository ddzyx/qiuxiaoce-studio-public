"""报告直出 API：报告模板（提示词资产）、会话数据包、会话模式。

所属：球小策 Studio 后端（app/routers）。职责：
- 暴露报告模板的读（内置 + 用户自建，含预设菜单定义）与用户自建模板的增删改；
- 会话级「已挂数据包」的挂载/查询/卸下（直连通路的分析输入）；
- 会话通路开关（direct 直连模型 / agent 深度研究）。

为什么模板与包放在同一个路由模块：它们服务同一个场景（一键出报告），
前端也总是在同一屏里串联使用（选模板 → 有包即生成，没包先弹选比赛 → 挂包）。
会话相关的路径仍按 RESTful 挂在 /api/sessions/{id}/... 下，不另造资源名。
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..contract import QxcError, QxcRoute, ok
from ..services import chat_direct_service, credit_log_service, mcp_client, report_prompts_service
from ..services.report_prompts_service import ReportTemplateError
from ..services.session_service import MODES, MODE_DIRECT, SessionService

router = APIRouter(tags=["report"], route_class=QxcRoute)


def _require_session(session_id: int):
    """取会话，不存在直接 404（模板外的所有端点都要先确认会话）。"""
    session = SessionService.get(session_id)
    if not session:
        raise QxcError("NOT_FOUND", resource="会话")
    return session


def _template_error(e: ReportTemplateError, key: str = "") -> QxcError:
    """把模板服务异常映射成注册表错误码（内置只读 / key 未知 / 内容非法 三类分开）。"""
    text = str(e)
    if "内置模板" in text:
        return QxcError("REPORT_TEMPLATE_BUILTIN_READONLY", template=key or "（内置）")
    if "不存在" in text:
        return QxcError("REPORT_TEMPLATE_UNKNOWN", template=key or "（未指定）")
    return QxcError("REPORT_TEMPLATE_INVALID", detail=text[:200])


# ---------------------------------------------------------------------------
# 报告模板（提示词资产）
# ---------------------------------------------------------------------------

class ReportTemplateBody(BaseModel):
    """用户自建模板的写入体。

    body 是提示词正文（不含 frontmatter，frontmatter 由服务层按参数生成）；
    needs_pack=false 表示该模板不需要数据包（如「通俗解读」直接改写会话里的报告）。
    """

    body: str = Field(min_length=1, max_length=20000, description="提示词正文（Markdown）")
    title: Optional[str] = Field(default=None, max_length=60, description="显示名，如「我的赛前分析」")
    description: Optional[str] = Field(default=None, max_length=200, description="一句话说明用途")
    needs_pack: bool = Field(default=True, description="是否需要先挂载比赛数据包")
    pack_kind: Optional[str] = Field(default=None, max_length=20,
                                     description="模板视角：prematch / intel / postmatch / plain")


@router.get("/api/report/templates")
def list_report_templates():
    """报告模板清单（内置 4 份 + 用户自建，含正文）与预设菜单定义。"""
    data = report_prompts_service.list_templates()
    return ok(data, msg=f"已返回 {len(data['templates'])} 份报告模板与 {len(data['menu'])} 个菜单项")


@router.get("/api/report/templates/{key}")
def get_report_template(key: str):
    """单份报告模板（含提示词正文）。"""
    item = report_prompts_service.get_template(key)
    if item is None:
        raise QxcError("REPORT_TEMPLATE_UNKNOWN", template=key)
    return item


@router.put("/api/report/templates/{key}")
def save_report_template(key: str, body: ReportTemplateBody):
    """新建或覆盖一份用户自建模板（内置模板只读，撞名返回 REPORT_TEMPLATE_BUILTIN_READONLY）。"""
    if report_prompts_service.is_builtin(key):
        raise QxcError("REPORT_TEMPLATE_BUILTIN_READONLY", template=key)
    try:
        item = report_prompts_service.save_user_template(
            key, body.body,
            title=body.title or key,
            description=body.description or "",
            needs_pack=bool(body.needs_pack),
            pack_kind=(body.pack_kind or "prematch"),
        )
    except ReportTemplateError as e:
        raise _template_error(e, key) from e
    return ok(item, msg=f"已保存报告模板 {item.get('key')}")


@router.delete("/api/report/templates/{key}")
def delete_report_template(key: str):
    """删除一份用户自建模板（内置模板不可删除）。"""
    if report_prompts_service.is_builtin(key):
        raise QxcError("REPORT_TEMPLATE_BUILTIN_READONLY", template=key)
    try:
        removed = report_prompts_service.delete_user_template(key)
    except ReportTemplateError as e:
        raise _template_error(e, key) from e
    if not removed:
        raise QxcError("REPORT_TEMPLATE_UNKNOWN", template=key)
    return ok({"key": key, "deleted": True}, msg=f"已删除报告模板 {key}")


# ---------------------------------------------------------------------------
# 会话数据包（挂载 / 查询 / 卸下）
# ---------------------------------------------------------------------------

class AttachPackBody(BaseModel):
    """挂包请求：fixture_id 必须是带源前缀的字符串（如 demo:1208366）。"""

    fixture_id: str = Field(min_length=1, max_length=64, description="带源前缀的比赛 ID")


@router.post("/api/sessions/{session_id}/packs", status_code=201)
async def attach_session_pack(session_id: int, body: AttachPackBody):
    """把一场比赛的数据包挂到会话上（经数据门面构建，同一场重复挂载按覆盖处理）。"""
    import time as _time

    _require_session(session_id)
    started_ts = int(_time.time())
    with mcp_client.call_context(session_id=session_id, caller="session_pack"):
        pack = await chat_direct_service.build_pack(body.fixture_id, session_id=session_id)
    summary = report_prompts_service.pack_meta_summary(pack)
    info = SessionService.save_pack(
        session_id, body.fixture_id, pack,
        title=summary.get("title") or body.fixture_id,
        source=summary.get("source") or chat_direct_service.source_from_fixture(body.fixture_id),
        built_at=chat_direct_service.as_int(summary.get("built_at")),
    )
    attached = dict(summary, **info)
    credits_usage = credit_log_service.get_turn_credits(session_id, started_ts)
    # 顶层同时给摘要字段与嵌套 pack：前端「挂包回包」按顶层 fixture_id/title/missing_count 归一化，
    # 兼容两种读法的客户端（前端已有实现在用顶层写法），不必为返回结构改一遍界面。
    return ok({**attached, "session_id": session_id, "pack": attached,
               "packs_total": len(SessionService.list_packs(session_id)),
               "credits_usage": credits_usage if credits_usage.get("total_calls") else None},
              msg=f"已挂载数据包：{info['title'] or body.fixture_id}")


@router.get("/api/sessions/{session_id}/packs")
def list_session_packs(session_id: int):
    """会话已挂的全部数据包（含完整数据包 JSON，供前端展开查看）。"""
    _require_session(session_id)
    packs = SessionService.list_packs(session_id)
    items = []
    for item in packs:
        summary = report_prompts_service.pack_meta_summary(item.get("pack"))
        items.append({**item, "summary": summary})
    return ok({"session_id": session_id, "packs": items, "total": len(items)},
              msg=f"已返回 {len(items)} 份数据包")


@router.delete("/api/sessions/{session_id}/packs/{fixture_id}")
def remove_session_pack(session_id: int, fixture_id: str):
    """卸下会话里指定比赛的数据包。"""
    _require_session(session_id)
    if not SessionService.delete_pack(session_id, fixture_id):
        raise QxcError("REPORT_PACK_NOT_FOUND", fixture_id=fixture_id, session_id=session_id)
    return ok({"session_id": session_id, "fixture_id": fixture_id,
               "packs_total": len(SessionService.list_packs(session_id))},
              msg=f"已卸下数据包 {fixture_id}")


# ---------------------------------------------------------------------------
# 报告 → 研判建议（给「一键冻结赛前判断」用；只做建议，不写判断库）
# ---------------------------------------------------------------------------

class JudgmentSuggestionBody(BaseModel):
    """提取研判建议的请求体（可整条省略：缺省取会话最后一条助手报告）。"""

    message_id: Optional[int] = Field(
        default=None, ge=1, description="要提取的助手消息 id；不传则取会话最后一条助手消息")


@router.post("/api/sessions/{session_id}/judgment-suggestion")
async def judgment_suggestion(session_id: int, body: Optional[JudgmentSuggestionBody] = None):
    """从会话里的报告提取一条「可冻结」的研判建议（不联网、单次短调用、不写判断库）。

    前端拿到 data.suggestion 后弹确认框；用户确认后再用 POST /api/review/judgments/freeze
    带上 session_id / message_id 冻结，判断记录才会关联回这份报告。
    """
    _require_session(session_id)
    return await chat_direct_service.extract_judgment_suggestion(
        session_id, body.message_id if body else None)


# ---------------------------------------------------------------------------
# 会话模式（direct 直连模型 / agent 深度研究）
# ---------------------------------------------------------------------------

class SessionModeBody(BaseModel):
    """会话通路切换请求。"""

    mode: str = Field(min_length=1, max_length=16, description="agent（默认，深度推演）/ direct（直接问答）")


@router.put("/api/sessions/{session_id}/mode")
def set_session_mode(session_id: int, body: SessionModeBody):
    """切换会话通路；默认 agent（深度推演 + 工具与联网核实），direct 用于快速直答或纯文本改写。"""
    _require_session(session_id)
    mode = (body.mode or "").strip().lower()
    if mode not in MODES:
        raise QxcError("SESSION_MODE_INVALID", mode=body.mode)
    try:
        current = SessionService.set_mode(session_id, mode)
    except ValueError as e:  # 理论上不会走到（上面已校验），保留兜底
        raise QxcError("SESSION_MODE_INVALID", mode=body.mode) from e
    if current is None:
        raise QxcError("NOT_FOUND", resource="会话")
    note = None
    if current == MODE_DIRECT:
        note = ("已切到直接问答：本轮起按「模板 + 数据包 + 会话历史」一次直连模型快速出结果，"
                "不启动引擎子进程；已有的引擎会话历史仍保留，切回 agent 可继续用。")
    else:
        note = ("已切到深度 Agent 推演：自动调用足球数据工具与可用联网搜索交叉核实，支持多 Agent 协同与报告模板，"
                "已挂载的数据包与直挂材料仍会注入上下文。")
    return ok({"session_id": session_id, "mode": current}, msg=f"会话模式已切换为 {current}", ai_note=note)
