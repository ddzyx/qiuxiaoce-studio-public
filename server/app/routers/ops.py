"""内置 AI 管家（独立运维 dsh + 高优先级知识库 + 快照回滚 + dsh 升级门禁）路由。

所属：球小策 Studio 后端（app/routers）。
设计特点：
1. 本路由模块与足球数据源、mcp-football、workbench.db 解耦——仅依赖有效大模型 Key
   与独立运维组件，保证业务数据或推演挂掉时依然可以排查修复；
2. 对话流（POST /api/ops/sessions/{id}/messages）返回标准 SSE 流（snapshot/reasoning_delta/
   text_delta/tool_call/notification/done/error），且全部文本经过脱敏。
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..contract import QxcError, QxcRoute, ok
from ..engine import ops_dsh_runner
from ..engine.dsh_runner import EngineConfigError, EngineSessionConflict
from ..services import dsh_upgrade_service, ops_kb_service, ops_snapshot_service, remote_config_service, settings_service
import rescue_guard

router = APIRouter(prefix="/api/ops", tags=["ops"], route_class=QxcRoute)


class OpsSettingsBody(BaseModel):
    mode: Optional[str] = None
    auto_snapshot: Optional[bool] = None


class OpsSessionCreateBody(BaseModel):
    title: str = ""
    mode: Optional[str] = None


class OpsMessageBody(BaseModel):
    content: str
    mode: Optional[str] = None
    model: Optional[str] = None


class OpsKbSaveBody(BaseModel):
    name: str
    content: str


class OpsSnapshotCreateBody(BaseModel):
    reason: str = "手动创建源码快照"


class OpsDshUpgradeBody(BaseModel):
    target_version: Optional[str] = None
    dry_run: bool = False


def _ops_engine(request: Request) -> ops_dsh_runner.OpsDshAdapter | None:
    return getattr(request.app.state, "ops_engine", None)


@router.get("/status")
def get_ops_status():
    """获取内置 AI 管家总览状态、模型就绪度与应急救援地址。"""
    settings = ops_dsh_runner.get_ops_settings()
    llm_cfg = settings_service.get_llm_config()
    kb = ops_kb_service.list_kb_docs()
    snaps = ops_snapshot_service.list_snapshots(limit=5)
    dsh = dsh_upgrade_service.get_dsh_status(check_pypi=False)
    engine_model = str(settings_service.effective_model() or llm_cfg.get("model_main") or "")
    engine_configured = bool(llm_cfg.get("has_key") and llm_cfg.get("base_url") and engine_model)
    return {
        "mode": settings["mode"],
        "auto_snapshot": settings["auto_snapshot"],
        "engine_configured": engine_configured,
        "engine_model": engine_model,
        "rescue_url": f"http://127.0.0.1:{rescue_guard._rescue_port()}",
        "kb": {
            "official_count": kb["official_count"],
            "remote_count": kb["remote_count"],
            "user_count": kb["user_count"],
            "remote_meta": kb.get("remote_meta") or {},
        },
        "snapshot_count": len(ops_snapshot_service.list_snapshots(limit=50)),
        "latest_snapshot": snaps[0] if snaps else None,
        "dsh": dsh,
    }


@router.put("/settings")
def update_ops_settings(body: OpsSettingsBody):
    """更新 AI 管家默认模式与自动快照偏好。"""
    try:
        updated = ops_dsh_runner.save_ops_settings(mode=body.mode, auto_snapshot=body.auto_snapshot)
    except ValueError as exc:
        raise QxcError("BAD_REQUEST", detail=str(exc)) from exc
    return ok(updated, msg=f"AI 管家模式已更新为：{'直接自动修复' if updated['mode'] == 'auto_fix' else '仅排查给方案'}")


@router.get("/sessions")
def list_sessions():
    """列出 AI 管家历史会话。"""
    return ops_dsh_runner.list_ops_sessions()


@router.post("/sessions", status_code=201)
def create_session(body: OpsSessionCreateBody):
    """创建一条新的 AI 管家会话。"""
    sess = ops_dsh_runner.create_ops_session(title=body.title, mode=body.mode)
    return ok(sess, msg="已创建 AI 管家对话")


@router.get("/sessions/{session_id}")
def get_session(session_id: str):
    """读取单条 AI 管家会话及完整消息列表。"""
    try:
        return ops_dsh_runner.get_ops_session(session_id)
    except (FileNotFoundError, ValueError) as exc:
        raise QxcError("OPS_SESSION_NOT_FOUND", session_id=session_id) from exc


@router.delete("/sessions/{session_id}")
def remove_session(session_id: str):
    """删除指定 AI 管家会话。"""
    try:
        deleted = ops_dsh_runner.delete_ops_session(session_id)
    except ValueError as exc:
        raise QxcError("OPS_SESSION_NOT_FOUND", session_id=session_id) from exc
    if not deleted:
        raise QxcError("OPS_SESSION_NOT_FOUND", session_id=session_id)
    return ok({"deleted": True, "session_id": session_id}, msg="已删除 AI 管家会话")


@router.post("/sessions/{session_id}/stop")
async def stop_session(session_id: str, request: Request):
    """中止 AI 管家当前会话的运行。"""
    engine = _ops_engine(request)
    if engine is not None:
        await engine.stop(session_id)
    return ok({"stopped": True, "session_id": session_id}, msg="已中止本轮执行")


@router.post("/sessions/{session_id}/messages")
async def send_message(session_id: str, body: OpsMessageBody, request: Request):
    """发送消息并流式返回 AI 管家思考、工具调用、快照回执与正文（SSE）。"""
    content = (body.content or "").strip()
    if not content:
        raise QxcError("BAD_REQUEST", detail="发送内容不能为空")
    try:
        sess = ops_dsh_runner.get_ops_session(session_id)
    except (FileNotFoundError, ValueError) as exc:
        raise QxcError("OPS_SESSION_NOT_FOUND", session_id=session_id) from exc

    engine = _ops_engine(request)
    if engine is None:
        raise QxcError("OPS_ENGINE_UNAVAILABLE", detail="AI 管家适配器尚未初始化")

    eff_mode = body.mode if body.mode in ("auto_fix", "confirm") else (sess.get("mode") or ops_dsh_runner.get_ops_settings()["mode"])
    ops_dsh_runner.append_ops_message(session_id, role="user", content=content)

    queue: asyncio.Queue[dict] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def _on_event(ev):
        loop.call_soon_threadsafe(queue.put_nowait, {"type": ev.type, "data": ops_dsh_runner.scrub_obj(ev.data)})

    async def _runner():
        try:
            try:
                res = await engine.run(
                    session_id,
                    content,
                    mode=eff_mode,
                    on_event=_on_event,
                    model=body.model,
                )
            except EngineSessionConflict:
                # 底层 dsh 实例被回收或重启后无法续跑旧 engine_session_id：
                # ops_dsh_runner 已轮换新的 engine_session_id，自动补注前情摘要重试一次
                await queue.put({
                    "type": "notification",
                    "data": {"text": "检测到底层引擎重启，已自动切换新底层会话并携带前情摘要续接…"},
                })
                hist_msgs = (ops_dsh_runner.get_ops_session(session_id).get("messages") or [])[-8:-1]
                recap = "\n".join(
                    f"- {m.get('role')}: {ops_dsh_runner.scrub_secrets(str(m.get('content') or ''))[:300]}"
                    for m in hist_msgs if m.get("content")
                )
                retry_prompt = (
                    f"【前情对话摘要】\n{recap}\n\n【当前用户新消息】\n{content}"
                    if recap else content
                )
                res = await engine.run(
                    session_id,
                    retry_prompt,
                    mode=eff_mode,
                    on_event=_on_event,
                    model=body.model,
                )
            ops_dsh_runner.append_ops_message(
                session_id,
                role="assistant",
                content=res["final_response"],
                reasoning=res.get("reasoning") or "",
                events=res.get("events") or [],
                snapshot_id=res.get("snapshot_id") or "",
            )
            await queue.put({
                "type": "done",
                "data": {
                    "model": res.get("model") or "",
                    "usage": res.get("usage") or {},
                    "snapshot_id": res.get("snapshot_id") or "",
                    "mode": eff_mode,
                },
            })
        except Exception as exc:  # noqa: BLE001
            detail = ops_dsh_runner.scrub_secrets(str(exc))[:240]
            if isinstance(exc, EngineConfigError):
                err = QxcError("LLM_NOT_CONFIGURED", detail=detail)
            else:
                err = QxcError("OPS_ENGINE_UNAVAILABLE", detail=detail)
            await queue.put({
                "type": "error",
                "data": {
                    "message": err.render("msg"),
                    "ai_note": err.ai_note,
                    "error": {
                        "type": err.err_type,
                        "fix": err.fix,
                        "retryable": err.spec.retryable,
                        "context": dict(err.context),
                    },
                },
            })
        finally:
            await queue.put({"type": "__end__", "data": {}})

    task = asyncio.create_task(_runner())

    async def _sse_gen() -> AsyncGenerator[str, None]:
        try:
            while True:
                item = await queue.get()
                if item["type"] == "__end__":
                    break
                payload = json.dumps(item["data"], ensure_ascii=False)
                yield f"event: {item['type']}\ndata: {payload}\n\n"
        except asyncio.CancelledError:
            await engine.stop(session_id)
            raise
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        _sse_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# 高优先级知识库 CRUD
# ---------------------------------------------------------------------------

@router.get("/kb")
def list_kb(q: str = Query("", max_length=100)):
    """列出官方内置、云端热更与本机补充三层排障知识库。"""
    return ops_kb_service.list_kb_docs(query=q)


@router.post("/kb/sync")
async def sync_remote_kb():
    """手动立即从云端拉取并用 Ed25519 验签更新 AI 管家排障知识库。"""
    sync_res = await remote_config_service.sync_remote_kb()
    kb = ops_kb_service.list_kb_docs()
    data = {
        "sync": sync_res,
        "kb": kb,
    }
    if sync_res.get("ok"):
        ver = (sync_res.get("meta") or {}).get("kb_version", 0)
        return ok(data, msg=f"云端知识库已同步至 v{ver}（共 {kb['remote_count']} 篇）")
    return ok(data, msg=f"云端知识库暂不可用（保留本地现有版本）：{sync_res.get('error') or '离线'}")


@router.get("/kb/{scope}/{name}")
def read_kb(scope: str, name: str):
    """读取单篇知识库文档正文。"""
    try:
        return ops_kb_service.read_kb_doc(scope, name)
    except ValueError as exc:
        raise QxcError("OPS_KB_INVALID", detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise QxcError("OPS_KB_NOT_FOUND", detail=str(exc)) from exc


@router.post("/kb/user")
def save_user_kb(body: OpsKbSaveBody):
    """新建或更新本机补充知识库文档。"""
    try:
        doc = ops_kb_service.save_user_kb_doc(body.name, body.content)
    except ValueError as exc:
        raise QxcError("OPS_KB_INVALID", detail=str(exc)) from exc
    return ok(doc, msg=f"已保存本机知识库条目：{doc['name']}")


@router.delete("/kb/user/{name}")
def delete_user_kb(name: str):
    """删除本机补充知识库文档（官方内置只读库不可删除）。"""
    try:
        deleted = ops_kb_service.delete_user_kb_doc(name)
    except ValueError as exc:
        raise QxcError("OPS_KB_INVALID", detail=str(exc)) from exc
    if not deleted:
        raise QxcError("OPS_KB_NOT_FOUND", detail=name)
    return ok({"deleted": True, "name": name}, msg=f"已删除本机知识库条目：{name}")


# ---------------------------------------------------------------------------
# 源码快照与回滚
# ---------------------------------------------------------------------------

@router.get("/snapshots")
def list_snapshots():
    """列出受控源码恢复快照。"""
    return ops_snapshot_service.list_snapshots(limit=30)


@router.post("/snapshots")
def create_snapshot_endpoint(body: OpsSnapshotCreateBody):
    """手动立即创建一份受控源码快照。"""
    snap = ops_snapshot_service.create_snapshot(reason=body.reason, mode="manual")
    return ok(snap, msg=f"已创建源码快照 {snap['id']}（共 {snap['file_count']} 个文件）")


@router.post("/snapshots/{snapshot_id}/rollback")
def rollback_snapshot_endpoint(snapshot_id: str):
    """精准回滚到指定快照。"""
    try:
        res = ops_snapshot_service.rollback_snapshot(snapshot_id)
    except ValueError as exc:
        raise QxcError("BAD_REQUEST", detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise QxcError("OPS_SNAPSHOT_NOT_FOUND", snapshot_id=snapshot_id) from exc
    return ok(res, msg=f"已回滚到 {snapshot_id}（恢复 {res['restored_files']} 个、清理 {res['deleted_files']} 个文件）")


# ---------------------------------------------------------------------------
# dsh 引擎版本检测与防破坏性更新门禁
# ---------------------------------------------------------------------------

@router.get("/dsh-version")
def get_dsh_version(check_pypi: bool = Query(False), force: bool = Query(False)):
    """读取当前、钉死与 PyPI 官方最新的 dsh 版本状态。"""
    return dsh_upgrade_service.get_dsh_status(check_pypi=check_pypi, force_refresh=force)


@router.post("/dsh-upgrade")
async def upgrade_dsh_endpoint(body: OpsDshUpgradeBody):
    """执行沙箱预检门禁（dry_run=true）或安全升级（破坏性更新直接拦截）。"""
    res = await asyncio.to_thread(
        dsh_upgrade_service.upgrade_dsh,
        target_version=body.target_version,
        dry_run=body.dry_run,
    )
    return ok(res, msg=res.get("message") or "已完成检测")


@router.post("/dsh-rollback")
async def rollback_dsh_endpoint():
    """一键恢复 dsh 到 requirements.txt 钉死的稳定版本。"""
    try:
        res = await asyncio.to_thread(dsh_upgrade_service.rollback_dsh_to_pinned)
    except RuntimeError as exc:
        raise QxcError("BAD_REQUEST", detail=str(exc)) from exc
    return ok(res, msg=res.get("message") or "已恢复稳定版本")
