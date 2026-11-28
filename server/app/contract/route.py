"""QxcRoute：给 JSON 端点自动套统一外壳的路由类（球小策 Studio 接口契约）。

工作方式：
1. 包装端点函数：端点返回 `ok(...)`（Envelope）时，把 msg/ai_note/状态码记到本次请求的
   holder 里，只把 data 交给 FastAPI 做 response_model 校验与序列化；
2. 端点返回 Response 子类（SSE、文件下载、重定向、自建 JSONResponse）时原样放行；
3. 其余情况把 FastAPI 生成的 JSON 响应体解析后套上 {code,msg,data,ai_note,request_id}；
   声明为 204 的端点改为 200 + data=null 的外壳（204 不允许有响应体，AI 无从得知结果）。

为什么用可变 holder 而不是直接设 ContextVar：同步端点在线程池里执行，线程内对 ContextVar
的赋值不会回传到外层协程；但 holder 对象是同一个引用，线程内修改对外层可见。
"""
from __future__ import annotations

import functools
import inspect
import json
from contextvars import ContextVar
from typing import Any, Callable

from fastapi.routing import APIRoute
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from .envelope import Envelope, success_body
from .notes import note_for

_HOLDER: ContextVar[dict | None] = ContextVar("qxc_route_holder", default=None)
DEFAULT_MSG = "已完成"


def _default_msg(data: Any) -> str:
    """按数据形态生成默认结论文案。"""
    if isinstance(data, list):
        return f"已返回 {len(data)} 条"
    if isinstance(data, dict) and isinstance(data.get("list"), list):
        total = data.get("total", len(data["list"]))
        return f"已返回 {len(data['list'])} 条（共 {total} 条）"
    if data is None:
        return DEFAULT_MSG
    return "已返回结果"


def _wrap_endpoint(endpoint: Callable) -> Callable:
    """包装端点：识别 Envelope / Response，记录到 holder。签名经 functools.wraps 保留给依赖注入。"""

    def _record(result: Any) -> Any:
        holder = _HOLDER.get()
        if holder is None:
            return result.data if isinstance(result, Envelope) else result
        if isinstance(result, Response):
            holder["raw"] = True
            return result
        if isinstance(result, Envelope):
            holder["envelope"] = result
            return result.data
        return result

    if inspect.iscoroutinefunction(endpoint):
        @functools.wraps(endpoint)
        async def async_wrapper(*args, **kwargs):
            return _record(await endpoint(*args, **kwargs))

        return async_wrapper

    @functools.wraps(endpoint)
    def sync_wrapper(*args, **kwargs):
        return _record(endpoint(*args, **kwargs))

    return sync_wrapper


class QxcRoute(APIRoute):
    """统一外壳路由类：`APIRouter(prefix=..., route_class=QxcRoute)`。"""

    def __init__(self, path: str, endpoint: Callable, **kwargs):
        self.original_endpoint = endpoint
        self.declared_status = kwargs.get("status_code")
        if kwargs.get("status_code") == 204:
            kwargs["status_code"] = 200
        super().__init__(path, _wrap_endpoint(endpoint), **kwargs)

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()
        endpoint = self.original_endpoint
        default_note = note_for(endpoint)

        async def qxc_handler(request: Request) -> Response:
            holder: dict = {}
            token = _HOLDER.set(holder)
            try:
                response = await handler(request)
            finally:
                _HOLDER.reset(token)
            if holder.get("raw"):
                return response
            media = (response.headers.get("content-type") or "").split(";", 1)[0].strip()
            if response.status_code == 204 or not response.body:
                data = None
            elif media == "application/json":
                data = json.loads(response.body)
            else:
                return response
            env: Envelope | None = holder.get("envelope")
            status = env.status_code if env and env.status_code != 200 else response.status_code
            if status == 204:
                status = 200
            body = success_body(
                data,
                (env.msg if env and env.msg else _default_msg(data)),
                (env.ai_note if env and env.ai_note else default_note),
                code=status,
            )
            out = JSONResponse(body, status_code=status)
            for key, value in response.headers.items():
                if key.lower() not in ("content-length", "content-type"):
                    out.headers.append(key, value)
            return out

        return qxc_handler
