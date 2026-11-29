"""复盘归档 API：成果列表/导出 + 判断面板（冻结/修订/撤回/结算/命中率）。

判断逻辑代理 MCP 足球数据服务的判断库工具（judgments.db），不重复实现。

接口契约（M1）：JSON 端点由 QxcRoute 自动套统一外壳；MCP 调用与结果解包复用
data 路由模块的 _call / unwrap_tool_result / mcp_error（新结构透传 ai_note，
旧结构原样返回），判断库返回的错误按冻结/修订/撤回分别映射到
JUDGMENT_FREEZE_REJECTED / JUDGMENT_REVISE_REJECTED / JUDGMENT_WITHDRAW_REJECTED。
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from ..contract import QxcError, QxcRoute, ok
from ..services import (
    calibration_service,
    chat_direct_service,
    prediction_archive_service,
    report_service,
    scheduler_service,
)
from .data import ToolEnvelope, _call, mcp_error, source_banner

router = APIRouter(prefix="/api/review", tags=["review"], route_class=QxcRoute)


def _reply(result: ToolEnvelope, reject_code: str | None = None, **reject_ctx) -> Any:
    """把门面返回的拆包结果转成端点返回值，并把旧结构的 error 字典转成业务错误。

    新结构里的 error 已由 unwrap_tool_result 抛成 QxcError；这里兜住旧结构
    （工具直接返回 {"error": "..."}）的情况，避免把 error 字典当数据返回。

    Args:
        result: _call 的返回值（ToolEnvelope：data/note/source/coverage）。
        reject_code: 旧结构带 error 时使用的错误码。
        **reject_ctx: 该错误码需要的上下文（如 judgment_id）。
    """
    data, note = result.data, result.note
    if reject_code and isinstance(data, dict) and data.get("error"):
        raise QxcError(reject_code, detail=str(data["error"])[:200], **reject_ctx)
    if not note:
        return data
    # 判断库的来源固定是 judgments，拼成与数据视图一致的来源说明，便于前端与 AI 统一解读
    banner = source_banner(result)
    return ok(data, ai_note="\n".join(x for x in (banner, note) if x))


# ---------------------------------------------------------------------------
# 成果归档
# ---------------------------------------------------------------------------

class ReportCreate(BaseModel):
    """成果入库请求（支持同批附带结构化单场/多场预测入库）。"""

    session_id: int
    title: str = Field(..., min_length=1, max_length=200)
    content_md: str = Field(..., min_length=1)
    evidence: Optional[list | dict] = None
    message_id: Optional[int] = None
    predictions: Optional[list[dict[str, Any]]] = None


@router.get("/reports")
def list_reports(limit: int = Query(100, le=500)):
    """成果列表（最新在前）。"""
    return report_service.list_reports(limit)


@router.post("/reports", status_code=201)
def create_report(body: ReportCreate):
    """存入成果归档；若附带 predictions 则同批入库结构化赛事预测卡片。"""
    report = report_service.save_report(body.session_id, body.title, body.content_md, body.evidence)
    saved_preds: list[dict[str, Any]] = []
    if body.predictions:
        saved_preds = prediction_archive_service.save_predictions_batch(
            session_id=body.session_id,
            report_id=report["id"],
            message_id=body.message_id,
            items=body.predictions,
        )
    out = dict(report)
    out["predictions"] = saved_preds
    msg = (
        f"已归档成果 {report['id']}（含 {len(saved_preds)} 场结构化预测）"
        if saved_preds
        else f"已归档成果 {report['id']}"
    )
    return ok(out, msg=msg)


@router.get("/reports/{rid}")
def get_report(rid: int):
    """成果详情（含正文）。"""
    r = report_service.get_report(rid)
    if not r:
        raise QxcError("NOT_FOUND", resource="成果")
    return r


@router.get("/reports/{rid}/export")
def export_report(rid: int):
    """导出 Markdown 下载（Response 子类，QxcRoute 原样放行，不套 JSON 外壳）。"""
    out = report_service.export_markdown(rid)
    if not out:
        raise QxcError("NOT_FOUND", resource="成果")
    filename, content = out
    quoted = __import__("urllib.parse", fromlist=["quote"]).quote(filename)
    return PlainTextResponse(
        content,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"},
    )


@router.delete("/reports/{rid}", status_code=204)
def delete_report(rid: int):
    """删除成果。"""
    if not report_service.delete_report(rid):
        raise QxcError("NOT_FOUND", resource="成果")


# ---------------------------------------------------------------------------
# 判断面板（代理 MCP 判断库工具）
# ---------------------------------------------------------------------------

class FreezeBody(BaseModel):
    """冻结判断请求（冻结后不可覆盖，修改须走修订产生新版本）。"""

    # 带数据源前缀的字符串 ID（如 demo:1544371）：跨源 ID 不通用，门面按前缀路由
    fixture_id: str
    direction: str = Field(..., description="home_win/draw/away_win/home_unbeaten/away_unbeaten/over/under/custom")
    note: Optional[str] = None
    line: Optional[float] = None
    confidence: Optional[str] = None
    method_name: Optional[str] = None
    method_version: Optional[str] = None
    data_snapshot: Optional[dict] = None
    # 来源关联（可选）：从会话报告里一键冻结时带上，判断库记 source_session_id / source_message_id，
    # 并把 method_name 默认成 report:<template>、data_snapshot 默认取该场数据包的摘要快照。
    session_id: Optional[int] = Field(default=None, ge=1, description="来源会话 id（从报告冻结时带上）")
    message_id: Optional[int] = Field(default=None, ge=1, description="来源报告消息 id（助手消息）")


class ReviseBody(BaseModel):
    """修订判断请求：旧版本保留为 superseded，产生新版本。"""

    direction: Optional[str] = None
    note: Optional[str] = None
    line: Optional[float] = None
    confidence: Optional[str] = None


@router.get("/judgments")
async def list_judgments(status: Optional[str] = None, limit: int = Query(50, le=200)):
    """判断列表（含版本链历史）。"""
    return _reply(await _call("list_judgments", {"status": status, "limit": limit}))


@router.post("/judgments/freeze", status_code=201)
async def freeze(body: FreezeBody):
    """冻结赛前判断（已开赛/完赛由 MCP 侧拒绝，防数据穿越）。"""
    payload = body.model_dump()
    session_id = payload.pop("session_id", None)
    message_id = payload.pop("message_id", None)
    if session_id is not None or message_id is not None:
        # 从会话报告一键冻结：把来源派生进 method_name / data_snapshot（显式传了就尊重调用方）
        derived = chat_direct_service.freeze_origin(session_id, body.fixture_id, message_id)
        if not payload.get("method_name"):
            payload["method_name"] = derived.get("method_name")
        if not payload.get("data_snapshot"):
            payload["data_snapshot"] = derived.get("data_snapshot")
    payload["source_session_id"] = session_id
    payload["source_message_id"] = message_id
    return _reply(
        await _call("freeze_judgment", payload),
        reject_code="JUDGMENT_FREEZE_REJECTED", fixture_id=body.fixture_id,
    )


@router.post("/judgments/{jid}/revise")
async def revise(jid: int, body: ReviseBody):
    """修订活跃判断（已结算拒绝）。"""
    return _reply(
        await _call("revise_judgment", {"judgment_id": jid, **body.model_dump()}),
        reject_code="JUDGMENT_REVISE_REJECTED", judgment_id=jid,
    )


@router.post("/judgments/{jid}/withdraw")
async def withdraw(jid: int):
    """撤回判断（不删除，不参与命中率）。"""
    return _reply(
        await _call("withdraw_judgment", {"judgment_id": jid}),
        reject_code="JUDGMENT_WITHDRAW_REJECTED", judgment_id=jid,
    )


@router.post("/judgments/settle")
async def settle(limit: int = Query(50, le=200)):
    """批量结算：已过开赛时间的活跃判断用 90 分钟比分自动结算。

    与后台自动结算共用同一记录点，手动触发同样更新「上次结算」状态。
    数据服务不可用时按 DATA_SERVICE_UNAVAILABLE 返回（可重试），而不是当成结算结果为空。
    """
    outcome = await scheduler_service.settle_once("manual", limit=limit)
    if not outcome["ok"]:
        raise mcp_error("settle_judgments", str(outcome.get("error") or ""))
    return ok(outcome.get("result") or {}, msg="已完成一次手动结算")


@router.get("/judgments/settle/status")
def settle_status():
    """自动结算调度状态（开关/间隔/上次运行时间与结果/下次运行时间）。"""
    return scheduler_service.status()


@router.get("/judgments/review")
async def review(method_name: Optional[str] = None, include_exploratory: bool = False):
    """命中率统计（按方法分组，分母不含走水）。"""
    return _reply(await _call("judgment_review", {
        "method_name": method_name, "include_exploratory": include_exploratory,
    }))


# ---------------------------------------------------------------------------
# 零 Token 多维聚合回测与个人复盘校准卡
# ---------------------------------------------------------------------------

class CalibrationSaveBody(BaseModel):
    """保存或自动生成个人复盘校准卡请求。"""

    title: str = Field("", max_length=200)
    content_md: str = ""
    auto_generate: bool = False


@router.get("/backtest")
def backtest(refresh: int = Query(0, ge=0, le=1)):
    """零 Token 纯 Python 多维聚合回测（方法 / 联赛 / 把握度 / custom_fields）。"""
    return calibration_service.compute_backtest_report(refresh=bool(refresh), trigger_source="manual")


@router.get("/calibration")
def get_calibration():
    """获取当前生效个人校准卡与待确认建议列表。"""
    return calibration_service.get_calibration_bundle()


@router.put("/calibration")
def save_calibration(body: CalibrationSaveBody):
    """保存或基于回测统计自动生成当前生效个人复盘校准卡。"""
    card = calibration_service.save_active_calibration(
        title=body.title,
        content_md=body.content_md,
        auto_generate=body.auto_generate,
    )
    return ok(card, msg=f"已更新个人复盘校准卡：{card.get('title') or '未命名'}")


@router.post("/calibration/suggestions/{card_id}/apply")
def apply_calibration_suggestion(card_id: int):
    """采纳一条待确认校准建议为当前生效校准卡。"""
    card = calibration_service.apply_suggestion(card_id)
    return ok(card, msg=f"已采纳校准建议 #{card_id} 为当前生效校准卡")


@router.post("/calibration/suggestions/{card_id}/dismiss")
def dismiss_calibration_suggestion(card_id: int):
    """忽略一条待确认校准建议。"""
    card = calibration_service.dismiss_suggestion(card_id)
    return ok(card, msg=f"已忽略校准建议 #{card_id}")


# ---------------------------------------------------------------------------
# 结构化赛事预测归档与四维复盘台账（胜平负/比分/进球数/半全场）
# ---------------------------------------------------------------------------

class PredictionExtractBody(BaseModel):
    """从报告正文抽取单场或多场结构化预测的请求体。"""

    content_md: str = Field(..., min_length=1)
    session_id: Optional[int] = None
    use_llm: bool = True


class PredictionBatchCreateBody(BaseModel):
    """批量保存结构化预测卡片的请求体。"""

    session_id: int
    report_id: Optional[int] = None
    message_id: Optional[int] = None
    items: list[dict[str, Any]] = Field(..., min_length=1)


class PredictionManualSettleBody(BaseModel):
    """手录比分完成四维复盘的请求体。"""

    ft_score: str = Field(..., min_length=3, max_length=16)
    ht_score: Optional[str] = Field(None, max_length=16)
    review_note: str = Field("", max_length=500)


@router.post("/predictions/extract")
async def extract_predictions(body: PredictionExtractBody):
    """从单场或多场分析正文中提取标准化比赛预测卡片供确认入库。"""
    return await prediction_archive_service.extract_predictions_from_content(
        body.content_md,
        session_id=body.session_id,
        use_llm=body.use_llm,
    )


@router.get("/predictions")
def list_predictions(
    status: Optional[str] = Query(None),
    session_id: Optional[int] = Query(None),
    report_id: Optional[int] = Query(None),
    limit: int = Query(200, ge=1, le=500),
):
    """列出结构化赛事预测台账及四维命中率统计。"""
    return prediction_archive_service.list_predictions(
        status=status,
        session_id=session_id,
        report_id=report_id,
        limit=limit,
    )


@router.post("/predictions", status_code=201)
def create_predictions(body: PredictionBatchCreateBody):
    """批量保存用户确认后的结构化预测卡片。"""
    saved = prediction_archive_service.save_predictions_batch(
        session_id=body.session_id,
        report_id=body.report_id,
        message_id=body.message_id,
        items=body.items,
    )
    return ok(saved, msg=f"已入库 {len(saved)} 场结构化预测")


@router.delete("/predictions/{prediction_id}")
def delete_prediction(prediction_id: int):
    """删除单条结构化预测记录。"""
    prediction_archive_service.delete_prediction(prediction_id)
    return ok(None, msg=f"已删除预测记录 #{prediction_id}")


@router.post("/predictions/settle-local")
def settle_predictions_local(limit: int = Query(50, ge=1, le=200)):
    """零点数自动复盘：只读取本地缓存已完赛赛果并跳过未缓存场次。"""
    res = prediction_archive_service.settle_from_local_cache(limit=limit)
    return ok(res, msg=f"本地缓存核验完成：复盘 {res['settled']} 场，跳过未缓存 {res['skipped']} 场（0 点数）")


@router.post("/predictions/{prediction_id}/settle-manual")
def settle_prediction_manual(prediction_id: int, body: PredictionManualSettleBody):
    """手录半全场/全场比分并即时完成四维判定。"""
    item = prediction_archive_service.settle_manual(
        prediction_id,
        ft_score=body.ft_score,
        ht_score=body.ht_score,
        review_note=body.review_note,
    )
    return ok(item, msg=f"已手录比分并完成四维复盘：{item['actual_ft_score']}")


@router.post("/predictions/{prediction_id}/settle-cloud")
async def settle_prediction_cloud(prediction_id: int):
    """用户显式触发：从足球数据源接口拉取赛果并完成四维复盘。"""
    item = await prediction_archive_service.settle_via_cloud_api(prediction_id)
    return ok(item, msg=f"已从数据源拉取赛果并完成复盘：{item['actual_ft_score']}")


@router.post("/predictions/{prediction_id}/settle-web")
async def settle_prediction_web(prediction_id: int):
    """用户显式触发：AI 联网检索赛果并完成四维复盘（0 数据点数）。"""
    item = await prediction_archive_service.settle_via_ai_web_search(prediction_id)
    return ok(item, msg=f"AI 联网复盘完成：{item['actual_ft_score']}")
