"""会话 API 路由：CRUD / 历史 / 发消息（SSE 流式）/ 停止 / 断线重连。

发消息按会话 mode 分流：
- mode=agent（默认）：走 dsh 引擎深度推演（支持数据工具、联网检索、报告模板与挂包）；
- mode=direct：走 `services/chat_direct_service` 直连用户配置的模型快速问答/改写，
  事件由该服务作为异步生成器产出，本路由只负责 registry 广播、SSE 帧与落库。

两条通路共用同一套机制：run_registry 事件缓冲（seq 断线重连）、助手消息与事件快照落库、
stop 停止、SSE error 帧的错误码口径。所以前端的断线重连与刷新恢复对两种模式都是同一套代码。

接口契约（M1）：JSON 端点由 QxcRoute 自动套统一外壳，端点只返回业务数据；
业务错误一律 raise QxcError（错误码见 contract/codes/sessions.py）；
SSE 端点不套外壳，但流内 error 事件的 data 统一为
{message, ai_note, error:{type, fix, retryable, context}}，与失败外壳同义。
"""
import asyncio
import json
import time
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import Field

from ..contract import QxcError, QxcRoute, ok
from ..engine.adapter import EngineAdapter
from ..engine.dsh_runner import EngineConfigError, EngineSessionConflict, EngineStopped
from ..engine.events import EngineEvent
from ..engine.ops_dsh_runner import scrub_obj, scrub_secrets
from ..models.schemas import (
    MessageCreate,
    MessageInject as _BaseMessageInject,
    SessionCalibrationUpdate,
    SessionCreate,
    SessionMaterialsUpdate,
    SessionOut,
    SessionUpdate,
)
from ..services import chat_direct_service, context_assembler, credit_log_service, mcp_client, settings_service
from ..services.run_registry import registry
from ..services.session_service import MODES, MODE_AGENT, MODE_DIRECT, SessionService

MAX_INJECT_CONTENT_LENGTH = 20000


class MessageInject(_BaseMessageInject):
    """会话运行中途插入补充指令请求（强制非空且限制最大长度）。"""

    content: str = Field(
        min_length=1,
        max_length=MAX_INJECT_CONTENT_LENGTH,
        description="要中途注入的用户补充内容",
    )

router = APIRouter(prefix="/api/sessions", tags=["sessions"], route_class=QxcRoute)


def _engine(request: Request) -> EngineAdapter:
    """从应用状态取引擎适配器实例。"""
    return request.app.state.engine


def _stream_error_payload(exc: Exception) -> dict:
    """把运行期异常转成 SSE error 事件的 data。

    为什么要按错误码转：SSE 不经过全局异常处理器，若直接把 SDK 的英文原始报错塞给前端，
    调用方既不知道属于哪一类失败、也不知道该怎么处置。这里复用注册表错误码：
    - QxcError（直连通路已经分好类的错误，如 LLM_GATEWAY_AUTH / LLM_NO_OUTPUT_TIMEOUT）：原样透出其错误码；
    - EngineConfigError（网关地址/密钥缺失）：调用方在设置里就能修，映射 LLM_NOT_CONFIGURED；
    - 其余（网关报错、上下文超长、子进程被回收等）：映射 SESSION_RUN_FAILED（502 语义）。

    Args:
        exc: finalize 阶段捕获的异常。

    Returns:
        {"message": 中文结论（兼容既有前端渲染）, "ai_note": 说明,
         "error": {"type", "fix", "retryable", "context"}}
    """
    detail = scrub_secrets(str(exc))[:200]
    if isinstance(exc, QxcError):
        err = exc
    elif isinstance(exc, EngineConfigError):
        err = QxcError("LLM_NOT_CONFIGURED", detail=detail)
    else:
        err = QxcError("SESSION_RUN_FAILED", detail=detail)
    return scrub_obj({
        "message": err.render("msg"),
        "ai_note": err.ai_note,
        "error": {
            "type": err.err_type,
            "fix": err.fix,
            "retryable": err.spec.retryable,
            "context": dict(err.context),
        },
    })


def _attach_running_state(session: SessionOut) -> SessionOut:
    """为单个会话附加进程内实时运行态（运行中才标 True 与启动时间戳）。"""
    handle = registry.get(session.id)
    if handle is not None and not handle.finished:
        return session.model_copy(update={"running": True, "run_started_at": handle.started_at})
    if session.running or session.run_started_at is not None:
        return session.model_copy(update={"running": False, "run_started_at": None})
    return session


def _attach_running_states(sessions: list[SessionOut]) -> list[SessionOut]:
    """批量为会话列表附加进程内实时运行态。"""
    return [_attach_running_state(s) for s in sessions]


@router.post("", response_model=SessionOut, status_code=201)
def create_session(body: SessionCreate):
    """创建会话（引擎实例惰性拉起，此处只落库；默认 mode=agent 深度推演）。"""
    mode = MODE_AGENT
    if body.mode is not None and body.mode.strip():
        mode = body.mode.strip().lower()
        if mode not in MODES:
            raise QxcError("SESSION_MODE_INVALID", mode=body.mode)
    session = SessionService.create(body.title, body.model_main, mode=mode)
    return ok(session, msg=f"已创建会话 {session.id}")


@router.get("", response_model=list[SessionOut])
def list_sessions():
    """会话列表（按最近活跃倒序）。"""
    sessions = context_assembler.enrich_sessions_calibration(SessionService.list_all())
    return _attach_running_states(credit_log_service.enrich_sessions_credits(sessions))


@router.get("/search")
def search_sessions(q: str = Query("", max_length=100), limit: int = Query(20, ge=1, le=20)):
    """跨会话全文检索（消息正文 + 成果正文），返回按会话聚合的命中片段。

    必须先于 /{session_id} 声明：否则 "search" 会被当作路径参数解析成 422。
    """
    hits = SessionService.search(q, limit)
    return ok(hits, msg=f"命中 {len(hits)} 个会话")


@router.get("/{session_id}", response_model=SessionOut)
def get_session(session_id: int):
    """会话详情。"""
    session = SessionService.get(session_id)
    if not session:
        raise QxcError("NOT_FOUND", resource="会话")
    enriched = credit_log_service.enrich_session_credits(context_assembler.enrich_session_calibration(session))
    return _attach_running_state(enriched)


@router.get("/{session_id}/credits")
def get_session_credits(session_id: int, limit: int = Query(100, ge=1, le=200)):
    """单个推演会话的球小策 API 点数消耗汇总与逐次调用明细。"""
    if not SessionService.get(session_id):
        raise QxcError("NOT_FOUND", resource="会话")
    data = credit_log_service.get_session_credits(session_id, limit=limit)
    return ok(
        data,
        msg=f"该会话累计调用 {data['total_calls']} 次，消耗 {data['credits_charged']} 点（缓存省 {data['credits_saved']} 点）",
    )


@router.patch("/{session_id}", response_model=SessionOut)
def update_session(session_id: int, body: SessionUpdate):
    """更新会话元信息（重命名 / 置顶 / 归档，局部更新）。"""
    if body.title is not None and not body.title.strip():
        raise QxcError("BAD_REQUEST", detail="会话名称不能为空")
    updated = SessionService.update(
        session_id,
        title=body.title,
        pinned=body.pinned,
        archived=body.archived,
    )
    if not updated:
        raise QxcError("NOT_FOUND", resource="会话")
    enriched = credit_log_service.enrich_session_credits(context_assembler.enrich_session_calibration(updated))
    return ok(enriched, msg=f"已更新会话 {session_id}")


@router.get("/{session_id}/materials")
def get_session_materials(session_id: int):
    """读取会话当前绑定的参考材料列表。"""
    if not SessionService.get(session_id):
        raise QxcError("NOT_FOUND", resource="会话")
    items = context_assembler.list_session_materials(session_id)
    return ok(items, msg=f"会话 {session_id} 已绑定 {len(items)} 份材料")


@router.put("/{session_id}/materials")
def put_session_materials(session_id: int, body: SessionMaterialsUpdate):
    """全量覆盖绑定到会话的参考材料列表。"""
    if not SessionService.get(session_id):
        raise QxcError("NOT_FOUND", resource="会话")
    items = context_assembler.set_session_materials(session_id, body.material_ids)
    return ok(items, msg=f"已更新会话 {session_id} 绑定材料（共 {len(items)} 份）")


@router.put("/{session_id}/calibration")
def put_session_calibration(session_id: int, body: SessionCalibrationUpdate):
    """开关会话的个人复盘校准卡注入。"""
    if not SessionService.get(session_id):
        raise QxcError("NOT_FOUND", resource="会话")
    enabled = context_assembler.set_session_calibration(session_id, body.use_calibration)
    return ok(
        {"session_id": session_id, "use_calibration": enabled},
        msg=f"会话 {session_id} 复盘校准卡注入已{'开启' if enabled else '关闭'}",
    )


@router.delete("/{session_id}", status_code=204)
def delete_session(session_id: int):
    """删除会话（软删+消息级联清除）。"""
    if not SessionService.delete(session_id):
        raise QxcError("NOT_FOUND", resource="会话")


@router.get("/{session_id}/messages")
def list_messages(session_id: int):
    """历史消息+事件快照（刷新恢复用）。"""
    if not SessionService.get(session_id):
        raise QxcError("NOT_FOUND", resource="会话")
    return SessionService.list_messages(session_id)


def _sse(payload: dict) -> str:
    """序列化一条 SSE 帧（发送前递归脱敏）；带 seq 的事件附 id 行（浏览器 EventSource 自动记录重连位点）。"""
    safe_payload = scrub_obj(payload)
    seq = safe_payload.get("seq")
    id_line = f"id: {seq}\n" if seq is not None else ""
    return f"{id_line}data: {json.dumps(safe_payload, ensure_ascii=False)}\n\n"


@router.post("/{session_id}/messages")
async def send_message(session_id: int, body: MessageCreate, request: Request):
    """发消息并 SSE 流式返回本轮过程（按会话 mode 分流：agent 深度推演 / direct 直接问答）。"""
    session = SessionService.get(session_id)
    if not session:
        raise QxcError("NOT_FOUND", resource="会话")
    if SessionService.get_mode(session_id) == MODE_DIRECT:
        return await _send_message_direct(session_id, session, body)
    return await _send_message_agent(session_id, session, body, request)


async def _send_message_direct(session_id: int, session: SessionOut,
                               body: MessageCreate) -> StreamingResponse:
    """直连通路：先做准备（挂包/校验模板，失败即 HTTP 错误），再按 registry 广播 SSE。

    准备阶段刻意放在开流之前：模板需要数据包而会话没挂包时，前端要的是干净的业务错误
    （REPORT_PACK_REQUIRED → 弹「选比赛」），而不是一条 SSE error 帧；同时用户消息此时还没落库，
    用户选完比赛重发不会留下两条重复提问。
    """
    # 先做一次廉价预检查：已有运行在跑就别再去数据门面挂包（白花一次取数/计费）
    if registry.get(session_id) is not None:
        raise QxcError("SESSION_RUNNING", session_id=session_id)
    turn_start_ts = int(time.time())
    await mcp_client.reset_metered_budget()
    if body.material_ids is not None:
        context_assembler.set_session_materials(session_id, body.material_ids)
    if body.use_calibration is not None:
        context_assembler.set_session_calibration(session_id, body.use_calibration)
    with mcp_client.call_context(session_id=session_id, caller="session_direct"):
        prep = await chat_direct_service.prepare(
            session_id, body.content,
            template=body.template, fixture_id=body.fixture_id, model=session.model_main,
            use_calibration=body.use_calibration,
            skill_key=body.skill_key, agent_key=body.agent_key,
        )
    # 再抢会话运行权（并发窗口内被别的请求抢走同样回 409），避免把用户消息落库后才发现重复发送
    handle = registry.try_begin(session_id)
    if handle is None:
        raise QxcError("SESSION_RUNNING", session_id=session_id)
    SessionService.add_message(session_id, "user", body.content)
    SessionService.maybe_auto_title(session_id, body.content)

    collected: list[dict] = []

    async def produce() -> str:
        """跑完一轮直连生成：事件逐条广播进注册表，返回最终正文。"""
        final_text = ""
        with mcp_client.call_context(session_id=session_id, caller="session_direct"):
            async for event in chat_direct_service.stream_turn(prep, stop_event=handle.stop_event):
                safe_event = scrub_obj(event)
                # 与引擎通路同口径：增量碎片只走实时流，不进事件快照（否则 events_json 膨胀数十倍）
                if safe_event.get("type") not in ("text_delta", "reasoning_delta"):
                    collected.append(safe_event)
                if safe_event.get("type") == "text":
                    final_text = scrub_secrets(str((safe_event.get("data") or {}).get("text") or ""))
                handle.publish(safe_event)
        return final_text

    run_task = asyncio.create_task(produce())

    async def finalize() -> None:
        """收尾：助手消息落库、本轮 API 点数摘要广播、错误帧广播、注册表摘除（与客户端连接生命周期解耦）。"""
        try:
            text = await run_task
            try:
                turn_credits = credit_log_service.get_turn_credits(session_id, turn_start_ts)
                if turn_credits.get("total_calls"):
                    credit_ev = {"type": "credits_usage", "data": turn_credits}
                    collected.append(credit_ev)
                    handle.publish(credit_ev)
            except Exception:  # noqa: BLE001
                pass
            SessionService.add_message(session_id, "assistant", text, collected)
        except Exception as e:  # noqa: BLE001
            handle.publish({"type": "error", "data": _stream_error_payload(e)})
        finally:
            handle.finished = True
            registry.end(session_id, handle)

    fin_task = asyncio.create_task(finalize())

    async def stream() -> AsyncGenerator[str, None]:
        """SSE 事件流：重放缓冲 + 续传实时事件（断线重连走 /stream 端点）。"""
        replay, queue = handle.subscribe(0)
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


async def _send_message_agent(session_id: int, session: SessionOut,
                              body: MessageCreate, request: Request) -> StreamingResponse:
    """深度推演通路：沿用 dsh 引擎流程（含上下文补偿），同时支持报告模板、挂包与联网状态事件。"""
    dsh_sid = SessionService.dsh_session_id(session_id)
    if not dsh_sid:
        raise QxcError("SESSION_ENGINE_LINK_MISSING", session_id=session_id)

    if registry.get(session_id) is not None:
        raise QxcError("SESSION_RUNNING", session_id=session_id)
    turn_start_ts = int(time.time())
    engine = _engine(request)
    await mcp_client.reset_metered_budget()
    if body.material_ids is not None:
        context_assembler.set_session_materials(session_id, body.material_ids)
    if body.use_calibration is not None:
        context_assembler.set_session_calibration(session_id, body.use_calibration)
    prep = None
    if body.fixture_id or body.template:
        with mcp_client.call_context(session_id=session_id, caller="session_pack"):
            prep = await chat_direct_service.prepare(
                session_id,
                body.content,
                template=body.template,
                fixture_id=body.fixture_id,
                model=session.model_main,
                use_calibration=body.use_calibration,
            )

    engine_prompt = body.content
    tpl_key = ""
    pack_kind = ""
    if prep and prep.template:
        tpl = prep.template
        tpl_key = str(tpl.get("key") or "").strip()
        pack_kind = str(tpl.get("pack_kind") or "").strip()
        tpl_title = str(tpl.get("title") or tpl_key or "研报模板").strip()
        tpl_body = str(tpl.get("body") or "").strip()
        if tpl_body:
            engine_prompt = (
                f"# 本轮报告模板要求：{tpl_title}（template={tpl_key}）\n"
                f"{tpl_body}\n\n---\n【用户本轮指令】\n{body.content}"
            )

    routing_meta: dict = {}
    try:
        from ..services import asset_routing_service

        sel = asset_routing_service.resolve_effective_selection(
            body.skill_key,
            body.agent_key,
            template_key=tpl_key or None,
            pack_kind=pack_kind or None,
        )
        if sel.get("skill_key") or sel.get("agent_key"):
            routing_block, routing_meta = asset_routing_service.build_selection_prompt(
                sel["skill_key"],
                sel["agent_key"],
                mode="agent",
                source=sel["source"],
                scene_id=sel.get("scene_id"),
            )
            if routing_block:
                engine_prompt = f"{routing_block}\n\n---\n{engine_prompt}"
    except Exception:  # noqa: BLE001
        routing_meta = {}

    ws_enabled = bool(settings_service.get_llm_config().get("web_search_enabled", True))

    # 先抢会话运行权，抢不到直接 409，避免把用户消息落库后才发现重复发送
    handle = registry.try_begin(session_id)
    if handle is None:
        raise QxcError("SESSION_RUNNING", session_id=session_id)

    try:
        SessionService.add_message(session_id, "user", body.content)
        SessionService.maybe_auto_title(session_id, body.content)

        loop = asyncio.get_running_loop()
        collected: list[dict] = []
        done_state = {"emitted": False}
        if prep and prep.pack_loaded:
            pack_ev = {"type": "pack_loaded", "data": prep.pack_loaded}
            collected.append(pack_ev)
            handle.publish(pack_ev)
        if routing_meta.get("summary"):
            route_ev = {
                "type": "notification",
                "data": {"kind": "asset_routing", "text": routing_meta["summary"], **routing_meta},
            }
            collected.append(route_ev)
            handle.publish(route_ev)
        ws_ev = {"type": "web_search", "data": {"enabled": ws_enabled, "channel": "agent"}}
        collected.append(ws_ev)
        handle.publish(ws_ev)

        def on_event(ev: EngineEvent) -> None:
            """引擎工作线程回调：递归脱敏后落快照并广播到注册表。

            增量碎片（text_delta / reasoning_delta）只走实时流、不进事件快照：一条长回答
            可能有几十片，存进 events_json 会让历史消息膨胀数十倍；历史正文由终帧 text
            承载，思考过程由适配层汇总的整块 reasoning 事件承载。重连重放仍从注册表缓冲拿得到。
            """
            payload = scrub_obj(ev.to_dict())
            if ev.type == "done":
                done_state["emitted"] = True
                data = dict(payload.get("data") or {})
                data.setdefault("channel", "agent")
                if prep and prep.template and prep.template.get("key"):
                    data["template"] = prep.template["key"]
                payload["data"] = data
            if ev.type not in ("text_delta", "reasoning_delta"):
                collected.append(payload)
            loop.call_soon_threadsafe(handle.publish, payload)

        async def _run_compensated():
            """运行会话；原引擎会话不可续时做「上下文补偿」后重试一次。

            触发条件：引擎实例被 LRU 回收或引擎重启过，原 dsh 会话 id 在新实例上
            无法续接（SDK 报 already exists，适配层转成 EngineSessionConflict）。
            补偿方式：换新的引擎会话 id（写回 wb_sessions）+ 注入此前对话摘要续接；
            若会话已被请求停止（stop_event 已置位），则立即终止，不再拉起新引擎实例。
            """
            if handle.stop_event.is_set():
                raise EngineStopped("该会话的运行已被停止，请重新发送。")
            await mcp_client.notify_agent_session(session_id, True)
            try:
                if handle.stop_event.is_set():
                    raise EngineStopped("该会话的运行已被停止，请重新发送。")
                try:
                    return await engine.run(dsh_sid, engine_prompt, on_event=on_event, model=session.model_main)
                except EngineSessionConflict:
                    if handle.stop_event.is_set():
                        raise EngineStopped("该会话的运行已被停止，不再拉起新引擎实例。") from None
                    new_sid = SessionService.rotate_dsh_session(session_id)
                    if not new_sid:
                        raise
                    digest = SessionService.context_digest(session_id)
                    handle.publish({"type": "notification", "data": {
                        "text": "原引擎实例已回收或引擎重启，已在新的引擎会话中续接（含前情摘要）。"
                    }})
                    preamble = (
                        "【上下文补偿】本会话此前的引擎实例已被回收或引擎重启，现于新的引擎会话续接。"
                        "以下是此前对话的摘要，请据此继续，不要复述本段：\n"
                        + (digest or "（无历史可注入）")
                    )
                    if handle.stop_event.is_set():
                        raise EngineStopped("该会话的运行已被停止，不再拉起新引擎实例。")
                    return await engine.run(
                        new_sid, preamble + "\n\n" + engine_prompt,
                        on_event=on_event, model=session.model_main,
                    )
            finally:
                await mcp_client.notify_agent_session(session_id, False)

        run_task = asyncio.create_task(_run_compensated())

        async def finalize() -> None:
            """运行收尾：结果落库、本轮 API 点数汇总广播、终态帧广播、注册表摘除（不受客户端断连影响）。

            失败时广播 error 帧，data 用注册表错误码组装（见 _stream_error_payload），
            让调用方能按 error.type 处置，而不是拿到一段英文原始报错。
            """
            try:
                result = await run_task
                if not done_state["emitted"] and prep and prep.template and prep.template.get("key"):
                    done_payload = {
                        "type": "done",
                        "data": {
                            "channel": "agent",
                            "template": prep.template["key"],
                            "usage": getattr(result, "usage", None) or {},
                        },
                    }
                    collected.append(done_payload)
                    handle.publish(done_payload)
                try:
                    turn_credits = credit_log_service.get_turn_credits(session_id, turn_start_ts)
                    if turn_credits.get("total_calls"):
                        credit_ev = {"type": "credits_usage", "data": turn_credits}
                        collected.append(credit_ev)
                        handle.publish(credit_ev)
                except Exception:  # noqa: BLE001
                    pass
                clean_final = scrub_secrets(result.final_response)
                SessionService.add_message(session_id, "assistant", clean_final, collected)
                handle.publish({"type": "text", "data": {"text": clean_final}})
            except Exception as e:  # noqa: BLE001
                handle.publish({"type": "error", "data": _stream_error_payload(e)})
            finally:
                handle.finished = True
                registry.end(session_id, handle)

        fin_task = asyncio.create_task(finalize())
    except Exception:
        handle.finished = True
        registry.end(session_id, handle)
        raise

    async def stream() -> AsyncGenerator[str, None]:
        """SSE 事件流：重放缓冲 + 续传实时事件（与后台运行/收尾生命周期完全解耦）。"""
        replay, queue = handle.subscribe(0)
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


@router.get("/{session_id}/stream")
async def resume_stream(session_id: int, request: Request, last_seq: int = 0):
    """断线重连：从 last_seq 起重放进行中运行的事件并续传实时流。

    优先读 Last-Event-ID 头（浏览器 EventSource 原生重连行为），
    其次 ?last_seq= 参数（自实现客户端）。无进行中运行返回 409
    SESSION_NO_ACTIVE_RUN，客户端应回退 GET messages 历史快照。
    """
    header_seq = request.headers.get("last-event-id")
    if header_seq and header_seq.isdigit():
        last_seq = max(last_seq, int(header_seq))
    handle = registry.get(session_id)
    if not handle:
        raise QxcError("SESSION_NO_ACTIVE_RUN", session_id=session_id)
    replay, queue = handle.subscribe(last_seq)

    async def stream() -> AsyncGenerator[str, None]:
        """SSE 事件流：重放缺失事件后续传实时流，直至运行结束且队列排空再关闭。"""
        try:
            for framed in replay:
                yield _sse(framed)
            while not (handle.finished and queue.empty()):
                try:
                    framed = await asyncio.wait_for(queue.get(), timeout=0.5)
                    yield _sse(framed)
                except asyncio.TimeoutError:
                    if not handle.finished:
                        yield ": keepalive" + "\n\n"
            while not queue.empty():
                yield _sse(queue.get_nowait())
        finally:
            handle.unsubscribe(queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{session_id}/inject")
async def inject_message(session_id: int, body: MessageInject, request: Request):
    """向进行中的深度推演会话（agent）中途注入一条补充指令，不打断当前运行。"""
    text = body.content.strip()
    if not text:
        raise QxcError("BAD_REQUEST", detail="插话内容不能为空")
    if len(text) > MAX_INJECT_CONTENT_LENGTH:
        raise QxcError("BAD_REQUEST", detail=f"插话内容不能超过 {MAX_INJECT_CONTENT_LENGTH} 字符")
    if not SessionService.get(session_id):
        raise QxcError("NOT_FOUND", resource="会话")
    mode = SessionService.get_mode(session_id)
    if mode != MODE_AGENT:
        raise QxcError("SESSION_INJECT_UNSUPPORTED", session_id=session_id)
    handle = registry.get(session_id)
    if handle is None or handle.finished:
        raise QxcError("SESSION_NO_ACTIVE_RUN", session_id=session_id)
    dsh_sid = SessionService.dsh_session_id(session_id)
    if not dsh_sid:
        raise QxcError("SESSION_ENGINE_LINK_MISSING", session_id=session_id)

    injected = await _engine(request).inject(dsh_sid, text)
    if not injected:
        raise QxcError("SESSION_NO_ACTIVE_RUN", session_id=session_id)

    msg = SessionService.add_message(session_id, "user", text)
    handle.publish({
        "type": "user_injected",
        "data": {"id": msg.id, "content": text, "created_at": msg.created_at},
    })
    handle.publish({
        "type": "notification",
        "data": {"text": "已中途插入补充指令，Agent 将在下一步纳入处理"},
    })
    return ok(
        {
            "session_id": session_id,
            "message_id": msg.id,
            "injected": True,
            "content": text,
            "created_at": msg.created_at,
        },
        msg="已将补充内容插入当前推演",
    )


@router.post("/{session_id}/stop", status_code=202)
async def stop_session(session_id: int, request: Request):
    """中止会话当前运行（无运行则忽略），两种模式都支持。

    停止手段按通路不同：
    - direct（直连模型）：给运行句柄置取消信号，本轮尽快以「已有正文 + done(stopped=true)」收尾，
      不会继续消耗网关额度；
    - agent（深度研究）：销毁该会话的引擎实例（杀子进程即中止，SDK 无原生取消）。

    返回被操作对象状态而不是 {"ok": true}：was_running=false 表示请求前没有在跑，
    调用方可据此判断是否需要提示用户（不是错误）。
    """
    if not SessionService.get(session_id):
        raise QxcError("NOT_FOUND", resource="会话")
    handle = registry.get(session_id)
    was_running = handle is not None
    if handle is not None:
        handle.stop_event.set()
    mode = SessionService.get_mode(session_id)
    if mode == MODE_AGENT:
        dsh_sid = SessionService.dsh_session_id(session_id)
        if not dsh_sid:
            raise QxcError("SESSION_ENGINE_LINK_MISSING", session_id=session_id)
        await _engine(request).stop(dsh_sid)
    return ok(
        {"session_id": session_id, "was_running": was_running, "status": "stopping", "mode": mode},
        msg="已请求停止当前运行" if was_running else "该会话没有进行中的运行，停止为空操作",
    )
