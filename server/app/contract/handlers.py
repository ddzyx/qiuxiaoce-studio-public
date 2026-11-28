"""全局异常处理与 request_id 中间件：把所有失败统一成契约失败外壳。

覆盖：QxcError（业务错误）、RequestValidationError（422 参数校验）、StarletteHTTPException
（框架内部 404/405 等）、未捕获异常（500，不暴露堆栈）。
"""
from __future__ import annotations

import logging

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse

from .envelope import REQUEST_ID, error_body, new_request_id
from .errors import ERRORS, QxcError

logger = logging.getLogger("qxc.contract")


def error_response(err: QxcError, headers: dict | None = None) -> JSONResponse:
    """QxcError → 失败外壳 JSONResponse（中间件里也直接调用）。"""
    body = error_body(err.http, err.render("msg"), err.ai_note, err.err_type, err.fix,
                      err.spec.retryable, err.context)
    return JSONResponse(body, status_code=err.http, headers=headers)


def _validation_fields(exc: RequestValidationError) -> list[dict]:
    """把 pydantic 校验错误整理成 AI 能直接照着改的字段清单（不回显提交的值）。"""
    fields = []
    for item in exc.errors():
        loc = [str(p) for p in item.get("loc", ()) if p not in ("body",)]
        fields.append({
            "field": ".".join(loc) or "(请求体)",
            "reason": item.get("msg", ""),
            "type": item.get("type", ""),
            **({"expected": item["ctx"].get("pattern") or item["ctx"].get("expected")}
               if isinstance(item.get("ctx"), dict) and (item["ctx"].get("pattern") or item["ctx"].get("expected")) else {}),
        })
    return fields


_HTTP_MAP = {404: "API_NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}


def install(app: FastAPI) -> None:
    """在应用上注册 request_id 中间件与全部异常处理器。必须在其他中间件之后调用（最外层执行）。"""

    @app.exception_handler(QxcError)
    async def _qxc(_: Request, exc: QxcError):
        return error_response(exc)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        return error_response(QxcError("VALIDATION_FAILED", fields=_validation_fields(exc)))

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        code = _HTTP_MAP.get(exc.status_code)
        if code:
            return error_response(QxcError(code), headers=getattr(exc, "headers", None))
        # 框架层其他 HTTP 错误：按状态归入通用错误码，保留原说明
        fallback = "BAD_REQUEST" if exc.status_code < 500 else "INTERNAL_ERROR"
        err = QxcError(fallback, detail=str(exc.detail))
        body = error_body(exc.status_code, str(exc.detail), err.ai_note, fallback, err.fix,
                          ERRORS[fallback].retryable, {"detail": str(exc.detail)})
        return JSONResponse(body, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        logger.exception("未捕获异常 request_id=%s path=%s", REQUEST_ID.get(), request.url.path)
        return error_response(QxcError("INTERNAL_ERROR"))

    @app.middleware("http")
    async def _request_id(request: Request, call_next):
        rid = new_request_id()
        token = REQUEST_ID.set(rid)
        try:
            try:
                response = await call_next(request)
            except Exception:  # noqa: BLE001
                # 未捕获异常会越过 ExceptionMiddleware 冒泡到这里；在 request_id 仍有效时
                # 就地转成 500 外壳，保证报错里带 request_id 可对日志
                logger.exception("未捕获异常 request_id=%s path=%s", rid, request.url.path)
                response = error_response(QxcError("INTERNAL_ERROR"))
        finally:
            REQUEST_ID.reset(token)
        response.headers["X-Request-Id"] = rid
        return response
