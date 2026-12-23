"""二次开发工作台（独立 dsh 引擎 + 三层规则/预设注入 + 切会话后台续流 + 一键快照恢复）路由。

所属：球小策 Studio 后端（app/routers）。
主要职责：
1. 管理二开独立会话（`DATA_DIR/dev-sessions/`）与多份自定义角色预设/规则模板（`DATA_DIR/user-assets/dev-presets.json`）；
2. 提供 `POST /api/dev/sessions/{id}/messages`、`GET .../stream`、`POST .../inject` 与 `.../stop`，
   基于独立 `dev_registry` 实现切会话后台运行、断线续传与中途插话，全程经过凭据脱敏；
3. 提供一键恢复与源码基线接口（`/api/dev/recovery/*`），覆盖受控源码与 `web/dist`，绝不触碰用户数据与凭据。
"""
from __future__ import annotations

import asyncio
import json
import subprocess
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

import rescue_guard

from .. import config as app_config
from ..contract import QxcError, QxcRoute, ok
from ..engine import dev_dsh_runner, ops_dsh_runner
from ..engine.dsh_runner import EngineConfigError, EngineSessionConflict
from ..engine.events import EngineEvent
from ..services import dev_rules_service, ops_snapshot_service, settings_service
from ..services.run_registry import RunRegistry

router = APIRouter(prefix="/api/dev", tags=["dev"], route_class=QxcRoute)

# 二开工作台独立运行注册表（与足球推演 registry 隔离，支持切会话后台持续运行与 seq 续传）
dev_registry = RunRegistry()
# 每会话正在执行的后台任务表：便于在快照阶段或引擎启动前立即 cancel
_ACTIVE_RUN_TASKS: dict[str, asyncio.Task] = {}


class DevSettingsBody(BaseModel):
    mode: Optional[str] = None
    auto_snapshot: Optional[bool] = None


class DevPresetCreateBody(BaseModel):
    name: str
    kind: str = "role"
    description: str = ""
    default_mode: str = "plan_first"
    rule_packs: list[str] = []
    prompt_text: str
    starter_prompt: str = ""


class DevPresetUpdateBody(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    default_mode: Optional[str] = None
    rule_packs: Optional[list[str]] = None
    prompt_text: Optional[str] = None
    starter_prompt: Optional[str] = None


class DevPromptPreviewBody(BaseModel):
    mode: str = "plan_first"
    role_preset_id: str = "architect"
    rule_pack_ids: list[str] = []
    custom_rule_ids: list[str] = []


class DevSessionCreateBody(BaseModel):
    title: str = ""
    mode: Optional[str] = None
    role_preset_id: Optional[str] = None
    rule_pack_ids: Optional[list[str]] = None
    custom_rule_ids: Optional[list[str]] = None


class DevSessionPatchBody(BaseModel):
    title: Optional[str] = None
    pinned: Optional[bool] = None
    archived: Optional[bool] = None
    mode: Optional[str] = None
    role_preset_id: Optional[str] = None
    rule_pack_ids: Optional[list[str]] = None
    custom_rule_ids: Optional[list[str]] = None


class DevMessageBody(BaseModel):
    content: str
    mode: Optional[str] = None
    model: Optional[str] = None


class DevInjectBody(BaseModel):
    content: str


class DevBaselineBody(BaseModel):
    reason: str = "手动保存二次开发安全基线"


class DevRollbackBody(BaseModel):
    snapshot_id: Optional[str] = None
    target: Optional[str] = None  # latest | baseline


def _dev_engine(request: Request) -> dev_dsh_runner.DevDshAdapter | None:
    return getattr(request.app.state, "dev_engine", None)


def _sse(payload: dict) -> str:
    """序列化 SSE 帧，附带自增 id 供断线重连定位。"""
    seq = payload.get("seq")
    id_line = f"id: {seq}\n" if seq is not None else ""
    return f"{id_line}data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _current_git_branch() -> str:
    """只读探测仓库当前 Git 分支；无 Git 环境或非仓库目录返回空串。"""
    try:
        proc = subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=str(Path(app_config.STUDIO_ROOT).resolve()),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=1.5,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def _stream_error_payload(exc: Exception) -> dict:
    """把运行期异常转为标准 SSE error 帧结构。"""
    detail = ops_dsh_runner.scrub_secrets(str(exc))[:240]
    if isinstance(exc, EngineConfigError):
        err = QxcError("LLM_NOT_CONFIGURED", detail=detail)
    else:
        err = QxcError("DEV_ENGINE_UNAVAILABLE", detail=detail)
    return {
        "message": err.render("msg"),
        "ai_note": err.ai_note,
        "error": {
            "type": err.err_type,
            "fix": err.fix,
            "retryable": err.spec.retryable,
            "context": dict(err.context),
        },
    }


def _attach_running(summary: dict) -> dict:
    """为二开会话附加进程内实时 running 标记与启动时间。"""
    sid = summary.get("id")
    handle = dev_registry.get(sid)  # type: ignore[arg-type]
    running = handle is not None and not handle.finished
    return {
        **summary,
        "running": running,
        "run_started_at": handle.started_at if running and handle else None,
    }


@router.get("/status")
def get_dev_status():
    """获取二次开发工作台状态、Git 分支、初始基线与应急救援地址。"""
    settings = dev_rules_service.get_dev_settings()
    llm_cfg = settings_service.get_llm_config()
    engine_model = str(settings_service.effective_model() or llm_cfg.get("model_main") or "")
    engine_configured = bool(llm_cfg.get("has_key") and llm_cfg.get("base_url") and engine_model)
    snaps = ops_snapshot_service.list_snapshots(limit=50)
    baseline = next((s for s in snaps if s.get("pinned")), None)
    sessions = dev_rules_service.list_dev_sessions(limit=100)
    running_ids = [s["id"] for s in sessions if dev_registry.is_running(s["id"])]  # type: ignore[arg-type]
    return {
        "mode": settings["mode"],
        "auto_snapshot": settings["auto_snapshot"],
        "engine_configured": engine_configured,
        "engine_model": engine_model,
        "git_branch": _current_git_branch(),
        "rescue_url": f"http://127.0.0.1:{rescue_guard._rescue_port()}",
        "baseline": baseline,
        "snapshot_count": len(snaps),
        "running_session_ids": running_ids,
    }


@router.put("/settings")
def update_dev_settings(body: DevSettingsBody):
    """更新二次开发工作台默认执行模式与自动快照偏好。"""
    try:
        updated = dev_rules_service.save_dev_settings(mode=body.mode, auto_snapshot=body.auto_snapshot)
    except ValueError as exc:
        raise QxcError("BAD_REQUEST", detail=str(exc)) from exc
    mode_label = "先出方案再动手" if updated["mode"] == "plan_first" else "直接开发"
    return ok(updated, msg=f"二开默认模式已更新为：{mode_label}")


# ---------------------------------------------------------------------------
# 角色预设、规则包与多份自定义规则模板管理
# ---------------------------------------------------------------------------

@router.get("/presets")
def list_dev_presets():
    """列出全部角色预设（内置+自定义）、自定义规则模板与内置规则包。"""
    return dev_rules_service.list_presets()


@router.post("/presets", status_code=201)
def create_dev_preset(body: DevPresetCreateBody):
    """新建用户自定义角色预设或自定义规则模板。"""
    try:
        item = dev_rules_service.create_preset(
            name=body.name,
            kind=body.kind,
            description=body.description,
            default_mode=body.default_mode,
            rule_packs=body.rule_packs,
            prompt_text=body.prompt_text,
            starter_prompt=body.starter_prompt,
        )
    except ValueError as exc:
        raise QxcError("DEV_PRESET_INVALID", detail=str(exc)) from exc
    return ok(item, msg=f"已创建{'角色预设' if item['kind'] == 'role' else '规则模板'}：{item['name']}")


@router.put("/presets/{preset_id}")
def update_dev_preset(preset_id: str, body: DevPresetUpdateBody):
    """更新指定 ID 的用户自定义角色预设或规则模板。"""
    try:
        item = dev_rules_service.update_preset(
            preset_id,
            name=body.name,
            description=body.description,
            default_mode=body.default_mode,
            rule_packs=body.rule_packs,
            prompt_text=body.prompt_text,
            starter_prompt=body.starter_prompt,
        )
    except PermissionError as exc:
        raise QxcError("DEV_PRESET_READONLY", detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise QxcError("DEV_PRESET_NOT_FOUND", preset_id=preset_id) from exc
    except ValueError as exc:
        raise QxcError("DEV_PRESET_INVALID", detail=str(exc)) from exc
    return ok(item, msg=f"已更新预设：{item['name']}")


@router.delete("/presets/{preset_id}")
def delete_dev_preset(preset_id: str):
    """删除用户自定义角色预设或规则模板（内置只读预设不可删除）。"""
    try:
        deleted = dev_rules_service.delete_preset(preset_id)
    except PermissionError as exc:
        raise QxcError("DEV_PRESET_READONLY", detail=str(exc)) from exc
    if not deleted:
        raise QxcError("DEV_PRESET_NOT_FOUND", preset_id=preset_id)
    return ok({"deleted": True, "preset_id": preset_id}, msg="已删除自定义预设")


@router.post("/prompt-preview")
def preview_dev_prompt(body: DevPromptPreviewBody):
    """预览按当前角色预设与勾选规则拼装后的完整系统注入 Prompt。"""
    text = dev_rules_service.build_effective_dev_prompt(
        mode=body.mode,
        role_preset_id=body.role_preset_id,
        rule_pack_ids=body.rule_pack_ids,
        custom_rule_ids=body.custom_rule_ids,
    )
    fp = dev_rules_service.prompt_fingerprint(
        mode=body.mode,
        role_preset_id=body.role_preset_id,
        rule_pack_ids=body.rule_pack_ids,
        custom_rule_ids=body.custom_rule_ids,
    )
    return {"text": text, "char_count": len(text), "fingerprint": fp}


# ---------------------------------------------------------------------------
# 二开独立会话 CRUD、搜索、流式对话、中途插话与断线续流
# ---------------------------------------------------------------------------

@router.get("/sessions")
def list_dev_sessions():
    """列出二次开发历史会话（置顶优先，按更新时间倒序，附带实时运行标记）。"""
    return [_attach_running(s) for s in dev_rules_service.list_dev_sessions()]


@router.get("/sessions/search")
def search_dev_sessions(q: str = Query("", max_length=100), limit: int = Query(20, ge=1, le=50)):
    """按标题与消息正文检索二开会话。"""
    return dev_rules_service.search_dev_sessions(q, limit=limit)


@router.post("/sessions", status_code=201)
def create_dev_session(body: DevSessionCreateBody):
    """新建一条二开独立会话（默认先出方案再动手 plan_first）。"""
    sess = dev_rules_service.create_dev_session(
        title=body.title,
        mode=body.mode,
        role_preset_id=body.role_preset_id,
        rule_pack_ids=body.rule_pack_ids,
        custom_rule_ids=body.custom_rule_ids,
    )
    return ok(_attach_running(sess), msg="已创建二开会话")


@router.get("/sessions/{session_id}")
def get_dev_session(session_id: str):
    """获取单条二开会话完整详情与消息历史。"""
    try:
        sess = dev_rules_service.get_dev_session(session_id)
    except (FileNotFoundError, ValueError) as exc:
        raise QxcError("DEV_SESSION_NOT_FOUND", session_id=session_id) from exc
    return _attach_running(sess)


@router.patch("/sessions/{session_id}")
def patch_dev_session(session_id: str, body: DevSessionPatchBody):
    """更新二开会话标题、置顶/归档、执行模式、角色预设与勾选规则。"""
    try:
        updated = dev_rules_service.update_dev_session(
            session_id,
            title=body.title,
            pinned=body.pinned,
            archived=body.archived,
            mode=body.mode,
            role_preset_id=body.role_preset_id,
            rule_pack_ids=body.rule_pack_ids,
            custom_rule_ids=body.custom_rule_ids,
        )
    except FileNotFoundError as exc:
        raise QxcError("DEV_SESSION_NOT_FOUND", session_id=session_id) from exc
    except ValueError as exc:
        raise QxcError("BAD_REQUEST", detail=str(exc)) from exc
    return ok(_attach_running(updated), msg="已更新二开会话设置")


@router.delete("/sessions/{session_id}")
async def remove_dev_session(session_id: str, request: Request):
    """删除指定二开会话（若运行中会先中止后台任务）。"""
    engine = _dev_engine(request)
    if engine is not None:
        await engine.stop(session_id)
    try:
        deleted = dev_rules_service.delete_dev_session(session_id)
    except ValueError as exc:
        raise QxcError("DEV_SESSION_NOT_FOUND", session_id=session_id) from exc
    if not deleted:
        raise QxcError("DEV_SESSION_NOT_FOUND", session_id=session_id)
    return ok({"deleted": True, "session_id": session_id}, msg="已删除二开会话")


@router.post("/sessions/{session_id}/messages")
async def send_dev_message(session_id: str, body: DevMessageBody, request: Request):
    """发送二开消息并返回带 seq 的 SSE 流（支持切会话后台持续运行与 /stream 续传）。"""
    content = (body.content or "").strip()
    if not content:
        raise QxcError("BAD_REQUEST", detail="发送内容不能为空")
    try:
        sess = dev_rules_service.get_dev_session(session_id)
    except (FileNotFoundError, ValueError) as exc:
        raise QxcError("DEV_SESSION_NOT_FOUND", session_id=session_id) from exc

    engine = _dev_engine(request)
    if engine is None:
        raise QxcError("DEV_ENGINE_UNAVAILABLE", detail="二开助手适配器尚未初始化")

    eff_mode = body.mode if body.mode in ("plan_first", "auto_edit") else (sess.get("mode") or "plan_first")
    if eff_mode != sess.get("mode"):
        dev_rules_service.update_dev_session(session_id, mode=eff_mode)

    handle = dev_registry.try_begin(session_id)  # type: ignore[arg-type]
    if handle is None:
        raise QxcError("DEV_SESSION_BUSY", session_id=session_id)

    dev_rules_service.append_dev_message(session_id, role="user", content=content)

    async def stream() -> AsyncGenerator[str, None]:
        loop = asyncio.get_running_loop()
        replay, queue = handle.subscribe(0)

        def _on_event(ev: EngineEvent) -> None:
            loop.call_soon_threadsafe(handle.publish, ops_dsh_runner.scrub_obj(ev.to_dict()))

        async def _run_with_compensation():
            try:
                return await engine.run(
                    session_id,
                    content,
                    mode=eff_mode,
                    on_event=_on_event,
                    model=body.model,
                )
            except EngineSessionConflict:
                handle.publish({
                    "type": "notification",
                    "data": {"text": "检测到底层引擎实例刷新，已自动切换到新底层会话并携带前情摘要续接…"},
                })
                hist_msgs = (dev_rules_service.get_dev_session(session_id).get("messages") or [])[-8:-1]
                recap = "\n".join(
                    f"- {m.get('role')}: {ops_dsh_runner.scrub_secrets(str(m.get('content') or ''))[:300]}"
                    for m in hist_msgs if m.get("content")
                )
                retry_prompt = (
                    f"【前情对话摘要】\n{recap}\n\n【当前用户新消息】\n{content}"
                    if recap else content
                )
                return await engine.run(
                    session_id,
                    retry_prompt,
                    mode=eff_mode,
                    on_event=_on_event,
                    model=body.model,
                )

        run_task = asyncio.create_task(_run_with_compensation())
        _ACTIVE_RUN_TASKS[session_id] = run_task

        async def finalize() -> None:
            """独立收尾协程：客户端断开/切走页面后依然等待执行完毕并落盘结果。"""
            try:
                res = await run_task
                dev_rules_service.append_dev_message(
                    session_id,
                    role="assistant",
                    content=res["final_response"],
                    reasoning=res.get("reasoning") or "",
                    events=res.get("events") or [],
                    snapshot_id=res.get("snapshot_id") or "",
                )
                handle.publish({
                    "type": "done",
                    "data": {
                        "model": res.get("model") or "",
                        "usage": res.get("usage") or {},
                        "snapshot_id": res.get("snapshot_id") or "",
                        "mode": eff_mode,
                    },
                })
                handle.publish({"type": "text", "data": {"text": res["final_response"]}})
            except asyncio.CancelledError:
                handle.publish({
                    "type": "notification",
                    "data": {"text": "已按你的指令中止本轮二开执行"},
                })
                handle.publish({
                    "type": "done",
                    "data": {"stopped": True, "mode": eff_mode},
                })
            except Exception as exc:  # noqa: BLE001
                handle.publish({"type": "error", "data": _stream_error_payload(exc)})
            finally:
                if _ACTIVE_RUN_TASKS.get(session_id) is run_task:
                    _ACTIVE_RUN_TASKS.pop(session_id, None)
                handle.finished = True
                dev_registry.end(session_id, handle)  # type: ignore[arg-type]

        fin_task = asyncio.create_task(finalize())
        try:
            for framed in replay:
                yield _sse(framed)
            while not fin_task.done():
                try:
                    framed = await asyncio.wait_for(queue.get(), timeout=0.5)
                    yield _sse(framed)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
            while not queue.empty():
                yield _sse(queue.get_nowait())
        finally:
            handle.unsubscribe(queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/sessions/{session_id}/stream")
async def stream_dev_session(session_id: str, request: Request, last_seq: int = 0):
    """断线或切会话后重连：从 last_seq 起重放并续传进行中的二开 SSE 流。"""
    header_seq = request.headers.get("last-event-id")
    if header_seq and header_seq.isdigit():
        last_seq = max(last_seq, int(header_seq))
    handle = dev_registry.get(session_id)  # type: ignore[arg-type]
    if handle is None:
        raise QxcError("DEV_NO_ACTIVE_RUN", session_id=session_id)
    replay, queue = handle.subscribe(last_seq)

    async def stream() -> AsyncGenerator[str, None]:
        try:
            for framed in replay:
                yield _sse(framed)
            while not (handle.finished and queue.empty()):
                try:
                    framed = await asyncio.wait_for(queue.get(), timeout=0.5)
                    yield _sse(framed)
                except asyncio.TimeoutError:
                    if not handle.finished:
                        yield ": keepalive\n\n"
            while not queue.empty():
                yield _sse(queue.get_nowait())
        finally:
            handle.unsubscribe(queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/sessions/{session_id}/inject")
async def inject_dev_message(session_id: str, body: DevInjectBody, request: Request):
    """向进行中的二开会话中途注入一条补充指令，不打断当前推理与执行。"""
    text = (body.content or "").strip()
    if not text:
        raise QxcError("BAD_REQUEST", detail="插话内容不能为空")
    try:
        dev_rules_service.get_dev_session(session_id)
    except (FileNotFoundError, ValueError) as exc:
        raise QxcError("DEV_SESSION_NOT_FOUND", session_id=session_id) from exc

    handle = dev_registry.get(session_id)  # type: ignore[arg-type]
    if handle is None or handle.finished:
        raise QxcError("DEV_NO_ACTIVE_RUN", session_id=session_id)

    engine = _dev_engine(request)
    if engine is None or not await engine.inject(session_id, text):
        raise QxcError("DEV_NO_ACTIVE_RUN", session_id=session_id)

    msg = dev_rules_service.append_dev_message(session_id, role="user", content=text)
    handle.publish({
        "type": "user_injected",
        "data": {"id": msg["id"], "content": msg["content"], "created_at": msg["created_at"]},
    })
    handle.publish({
        "type": "notification",
        "data": {"text": "已中途插入补充要求，二开助手将在下一步纳入处理"},
    })
    return ok(
        {
            "session_id": session_id,
            "message_id": msg["id"],
            "injected": True,
            "content": msg["content"],
            "created_at": msg["created_at"],
        },
        msg="已将补充要求插入当前二开会话",
    )


@router.post("/sessions/{session_id}/stop")
async def stop_dev_session(session_id: str, request: Request):
    """中止指定二开会话的当前运行（覆盖快照阶段与引擎运行阶段，空闲调用幂等返回）。"""
    engine = _dev_engine(request)
    if engine is not None:
        await engine.stop(session_id)
    task = _ACTIVE_RUN_TASKS.get(session_id)
    if task is not None and not task.done():
        task.cancel()
    return ok({"stopped": True, "session_id": session_id}, msg="已中止本轮二开执行")


# ---------------------------------------------------------------------------
# 一键恢复、基线快照与后端重启入口
# ---------------------------------------------------------------------------

@router.get("/recovery/snapshots")
def list_recovery_snapshots():
    """获取二次开发全部可恢复快照时间轴，并自动确保初始安全基线已锁定。"""
    baseline = ops_snapshot_service.ensure_baseline_snapshot("二次开发初始源码基线（自动锁定）")
    snaps = ops_snapshot_service.list_snapshots(limit=50)
    latest_turn = next(
        (s for s in snaps if s.get("kind") in ("dev_turn", "auto_fix") or s.get("mode") in ("dev_turn", "auto_fix")),
        None,
    )
    if latest_turn is None:
        latest_turn = next((s for s in snaps if s["id"] != baseline["id"]), None)
    return {
        "baseline": baseline,
        "latest_turn": latest_turn,
        "snapshots": snaps,
        "rescue_url": f"http://127.0.0.1:{rescue_guard._rescue_port()}",
    }


@router.post("/recovery/baseline")
def create_recovery_baseline(body: DevBaselineBody):
    """立即为当前源码与构建产物创建一份永久置顶的里程碑安全基线。"""
    reason = (body.reason or "").strip()[:120] or "手动保存二次开发安全基线"
    snap = ops_snapshot_service.create_snapshot(
        reason=reason,
        mode="baseline",
        pinned=True,
        kind="baseline",
    )
    return ok(snap, msg=f"已打好安全基线 {snap['id']}（永久保留，共 {snap['file_count']} 个文件）")


@router.post("/recovery/rollback")
def rollback_recovery(body: DevRollbackBody):
    """一键恢复源码到指定快照、最近一次改动前（target=latest）或初始基线（target=baseline）。"""
    sid = (body.snapshot_id or "").strip()
    if not sid:
        snaps = ops_snapshot_service.list_snapshots(limit=50)
        if body.target == "baseline":
            target_snap = next((s for s in snaps if s.get("pinned")), None)
            if not target_snap:
                raise QxcError("DEV_SNAPSHOT_NOT_FOUND", snapshot_id="baseline")
            sid = target_snap["id"]
        else:
            # 默认 target='latest'：优先回退最近一次改代码前的轮次快照，其次回退非 pre_rollback 最新快照
            target_snap = next(
                (s for s in snaps if s.get("kind") in ("dev_turn", "auto_fix")),
                None,
            ) or next(
                (s for s in snaps if s.get("kind") != "pre_rollback"),
                None,
            )
            if not target_snap:
                raise QxcError("DEV_SNAPSHOT_NOT_FOUND", snapshot_id="latest")
            sid = target_snap["id"]

    try:
        res = ops_snapshot_service.rollback_snapshot(sid)
    except ValueError as exc:
        raise QxcError("BAD_REQUEST", detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise QxcError("DEV_SNAPSHOT_NOT_FOUND", snapshot_id=sid) from exc

    return ok(
        res,
        msg=f"已恢复到 {sid}（还原 {res['restored_files']} 个、清理新增 {res['deleted_files']} 个文件）",
    )


@router.post("/recovery/restart-server")
def restart_server_after_recovery():
    """在恢复后端代码后重启主服务以加载旧版 Python 代码。"""
    res = rescue_guard._restart_main_server()
    if not res.get("ok"):
        raise QxcError("BAD_REQUEST", detail=str(res.get("message") or "重启命令拉起失败"))
    return ok(res, msg=res.get("message") or "已拉起主服务重启，请稍候刷新页面")
