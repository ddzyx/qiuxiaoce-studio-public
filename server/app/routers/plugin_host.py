"""插件运行时路由：L3 插件自定义端点的 catch-all 分发 + 插件通知轮询。

所属：server/app/routers/plugin_host.py。

对外路径（定版）：
- 插件自己的端点一律挂在 `/api/plugins/<插件 id>/x/<插件声明的路径>`。
  `x/` 是插件自定义端点的保留前缀，与管理端点（`/api/plugins/<id>/settings`、`/secrets`、
  `/logs`、`/enabled`、`/update`、`/rollback`）分开，互不遮蔽；插件在 `register()` 里
  仍写相对路径（`@router.get("/hello")` → `GET /api/plugins/<id>/x/hello`）。
- 插件后端主动发的通知由界面轮询 `GET /api/plugin-host/notifications?cursor=<seq>` 取。

为什么用 catch-all 分发而不是运行时往 FastAPI 上挂路由：路由表在 import 期就固定，
运行时增删既要处理注册顺序（SPA 兜底路由会遮蔽后加的路由），也不方便「停用即失效」。
这里把 path 改写成插件内部路径后直接调用插件的子 ASGI 应用，外壳由插件端点自己的
QxcRoute 套一次（不会双重套壳：外层分发路由拿到的是 Response，QxcRoute 对 Response 原样放行）。
"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request
from starlette.responses import Response
from starlette.routing import Match

from ..contract import QxcError, QxcRoute
from ..plugins import backend_host

router = APIRouter(tags=["plugins"], route_class=QxcRoute)

# 插件端点支持的 HTTP 方法（SSE / WebSocket 不在首期范围：插件端点请返回普通 JSON）
DISPATCH_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]


def _collect_response(messages: list[dict]) -> Response:
    """把子应用产生的 ASGI 消息还原成 Starlette Response。

    Args:
        messages: 子应用 send 收到的消息序列（http.response.start / body）。
    Returns:
        可直接返回给外层服务器的 Response（保留原状态码与响应头，重算 content-length）。
    Raises:
        QxcError: 插件端点没有发送任何响应（INTERNAL_ERROR）。
    """
    start = next((m for m in messages if m.get("type") == "http.response.start"), None)
    if start is None:
        raise QxcError(
            "INTERNAL_ERROR",
            ai_note="插件端点没有返回任何 HTTP 响应（可能直接显式调用了 send 或抛错后被吞掉）。",
        )
    body = b"".join(m.get("body", b"") for m in messages if m.get("type") == "http.response.body")
    headers = [(bytes(k), bytes(v)) for k, v in (start.get("headers") or [])
               if bytes(k).lower() != b"content-length"]
    headers.append((b"content-length", str(len(body)).encode("ascii")))
    response = Response(content=None, status_code=int(start.get("status") or 200))
    response.raw_headers = headers
    response.body = body
    return response


def _match_state(sub, scope) -> str:
    """判断子应用里是否有路由匹配当前路径/方法。

    Returns:
        "full"（路径与方法都匹配）/ "partial"（路径匹配但方法不支持）/ "none"。
    """
    partial = False
    for route in sub.routes:
        match, _ = route.matches(scope)
        if match == Match.FULL:
            return "full"
        if match == Match.PARTIAL:
            partial = True
    return "partial" if partial else "none"


@router.api_route("/api/plugins/{plugin_id}/x/{plugin_path:path}", methods=DISPATCH_METHODS)
async def dispatch_plugin_route(request: Request, plugin_id: str, plugin_path: str):
    """把请求转发到该插件的后端子应用（插件自定义端点统一入口）。

    给什么：插件自己端点的响应，外壳为 `{code, msg, data, ai_note, request_id}`；
    何时会缺：插件未安装 PLUGIN_NOT_FOUND、已停用 PLUGIN_DISABLED、后端导入或注册失败
    PLUGIN_BACKEND_FAILED、插件没声明这个路径 API_NOT_FOUND；这些都没有 data；
    下一步：先 `GET /api/plugins` 看 backend_status，failed 读 `GET /api/plugins/<id>/logs`。
    """
    sub = backend_host.sub_app(plugin_id)
    inner = "/" + (plugin_path or "").lstrip("/")
    scope = dict(request.scope)
    scope["path"] = inner
    scope["raw_path"] = inner.encode("utf-8")
    # 子应用自己复算路由，清掉外层匹配留下的 route 信息
    scope.pop("route", None)
    state = _match_state(sub, scope)
    if state == "none":
        raise QxcError(
            "API_NOT_FOUND",
            ai_note=(
                f"插件 {plugin_id} 的后端已加载，但没有声明 `{inner}` 这个路径。"
                "插件自定义端点的完整路径是 /api/plugins/<插件 id>/x/<插件内相对路径>。"
            ),
            fix=(
                "对照该插件文档或用 GET /openapi.json 确认插件端点路径；"
                "不要凭记忆拼插件接口路径，也不要把管理端点当成插件端点。"
            ),
        )
    if state == "partial":
        raise QxcError(
            "METHOD_NOT_ALLOWED",
            ai_note=(
                f"插件 {plugin_id} 声明了 `{inner}`，但不接受 {request.method} 方法。"
            ),
        )
    messages: list[dict] = []

    async def send(message: dict) -> None:
        """收集子应用的响应消息（不直接写给客户端，以便外层统一处理）。"""
        messages.append(message)

    await sub(scope, request.receive, send)
    return _collect_response(messages)


@router.get("/api/plugin-host/notifications")
def plugin_notifications(cursor: int = Query(0, ge=0)):
    """取插件后端发出的通知（界面轮询用，取游标之后的新通知）。

    给什么：`data.items`（每项 seq / plugin_id / title / body / level / at 秒级时间戳）与
    `data.cursor`（下次轮询传回它即可，避免重复弹）。
    何时会缺：items 为空表示这段时间没有插件发通知，不是故障；通知只存在进程内存里，
    Studio 重启后清空（插件日志里仍有 notify 记录）。
    下一步：界面拿到 items 后逐条弹提示并记住 cursor；不要用本接口当插件日志用，
    要看完整生命周期日志请用 `GET /api/plugins/<id>/logs`。
    """
    return backend_host.pending_notifications(cursor)
